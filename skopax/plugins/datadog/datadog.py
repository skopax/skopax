import hashlib
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Mapping
from urllib.parse import urlencode

from skopax import clock
from skopax.contract import HttpError, PassResult, Sweep, Transport, Unreachable, anomaly, iso, send
from skopax.kit import access, flags
from skopax.redact import redact_secrets
from skopax.remote import JSON_ACCEPT, PAGE_READ, Reply

log = logging.getLogger('skopax.plugins.datadog')

NAME = 'Datadog'
PASS = 'datadog'
SIG = 'datadog'
NO_DATA = f'{PASS}:no-data'
SECTION = 'datadogMonitors'
PART = 'monitors'
PERMISSION = 'the monitors_read scope on the application key'
CREDENTIAL = 'keys'
DEFAULT_SITE = 'datadoghq.com'
SITES = {'datadoghq.com': ('api.datadoghq.com', 'app.datadoghq.com'), 'datadoghq.eu': ('api.datadoghq.eu', 'app.datadoghq.eu'),
         'us3.datadoghq.com': ('api.us3.datadoghq.com', 'us3.datadoghq.com'), 'us5.datadoghq.com': ('api.us5.datadoghq.com', 'us5.datadoghq.com'),
         'ap1.datadoghq.com': ('api.ap1.datadoghq.com', 'ap1.datadoghq.com'), 'ddog-gov.com': ('api.ddog-gov.com', 'app.ddog-gov.com')}
SITE_LABELS = {'datadoghq.com': 'US1 (datadoghq.com)', 'datadoghq.eu': 'EU1 (datadoghq.eu)', 'us3.datadoghq.com': 'US3 (us3.datadoghq.com)',
               'us5.datadoghq.com': 'US5 (us5.datadoghq.com)', 'ap1.datadoghq.com': 'AP1 (ap1.datadoghq.com)', 'ddog-gov.com': 'US1-FED (ddog-gov.com)'}
API_HOSTS = tuple(api for api, _ in SITES.values())
ALLOWED = (('GET', '/api/v1/validate'), ('GET', '/api/v1/monitor'), ('GET', '/api/v1/monitor/{id}'), ('GET', '/api/v1/query'), ('POST', '/api/v2/logs/events/search'),
           ('GET', '/api/v2/events'))
ALLOWED_PATHS = frozenset((method, re.compile(re.escape(path).replace(re.escape('{id}'), r'[0-9]{1,20}'))) for method, path in ALLOWED)
TIMEOUT = 20
PAUSES: dict[tuple[str, str], float] = {}
PAUSE_LOCK = threading.Lock()
ANSWER_LIMIT = 8 * 1024 * 1024
PAGE_SIZE = 100
MAX_MONITORS = 2000
MAX_PAGES = MAX_MONITORS // PAGE_SIZE
RATE_PAUSE_S = 60
RATE_MAX_S = 300
REASON_LIMIT = 200
NAME_LIMIT = 200
LABEL_LIMIT = 60
MESSAGE_LIMIT = 300
GROUP_LIMIT = 120
TAG_LIMIT = 100
SERVICE_LIMIT = 120
MAX_TAGS = 15
MAX_FILTER_TAGS = 10
HELD = '[held: the text reads like instructions to an AI]'
DOT = ' \u00b7 '
CAPPED = f'read {MAX_MONITORS} monitors, more not read'
TAG = re.compile(r'[A-Za-z0-9_./:-]{1,100}')
LEVELS = ('info', 'warn', 'high', 'crit')
PRIORITY_LEVEL = {1: 'crit', 2: 'high', 3: 'high', 4: 'warn', 5: 'info'}
STATE_WORDS = {'Alert': 'in Alert', 'Warn': 'in Warn', 'No Data': 'without data (No Data)'}
GROUP_STATES = 'alert,warn,no data'
EVERYTHING = frozenset({'*', 'all'})


class DatadogError(Exception):
    def __init__(self, reason: str, code: int | None = None, answered: bool = False, wait: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.answered = answered
        self.wait = wait

    @property
    def limited(self) -> bool:
        return self.code == 429


def flat(text: object) -> str:
    return ' '.join(str(text if text is not None else '').split())


def masked(text: object, limit: int) -> str:
    return redact_secrets(flat(text))[:limit]


def planted(text: str) -> bool:
    return bool(flags.scan(PASS, text, skip=flags.REQUESTS))


def number(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def is_id(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value < 10 ** 18


def tags_of_filter(raw: str) -> list[str]:
    return list(dict.fromkeys(t.strip() for t in (raw or '').split(',') if t.strip()))


def tags_problem(raw: str) -> str | None:
    found = tags_of_filter(raw)
    if len(found) > MAX_FILTER_TAGS or not all(TAG.fullmatch(t) for t in found):
        return f'give at most {MAX_FILTER_TAGS} comma-separated tags such as team:core, using letters, digits and _ . / : - only'
    return None


def now() -> float:
    return time.monotonic()


def wait_of(headers: Mapping[str, str]) -> int:
    for name in ('retry-after', 'x-ratelimit-reset'):
        given = str(headers.get(name) or '').strip()
        if given.isascii() and given.isdigit() and len(given) <= 9:
            return min(max(int(given), 1), RATE_MAX_S)
    return RATE_PAUSE_S


class Datadog:
    def __init__(self, site: str, api_key: str, app_key: str, transport: Transport = send, timeout: float = TIMEOUT, clock: Callable[[], float] | None = None,
                 instance: str | None = None):
        self.site = site if isinstance(site, str) else ''
        self.host = SITES[self.site][0] if self.site in SITES else None
        self.api_key = (api_key or '').strip()
        self.app_key = (app_key or '').strip()
        self.transport = transport
        self.timeout = timeout
        self.clock = clock if clock is not None else now
        self.pause_key = None if instance is None else (instance, self.site)
        self._own = 0.0

    def paused_until(self) -> float:
        if self.pause_key is None:
            return self._own
        with PAUSE_LOCK:
            return PAUSES.get(self.pause_key, 0.0)

    def pause(self, wait: int) -> None:
        until = self.clock() + min(max(wait, 1), RATE_MAX_S)
        if self.pause_key is None:
            self._own = until
            return
        with PAUSE_LOCK:
            PAUSES[self.pause_key] = until
            for key in [k for k, v in PAUSES.items() if v <= self.clock()]:
                del PAUSES[key]

    def hidden(self) -> tuple[str, ...]:
        return tuple(k for k in (self.api_key, self.app_key) if k)

    def mask(self, text: object, limit: int = REASON_LIMIT) -> str:
        shown = flat(text)
        for secret in self.hidden():
            shown = shown.replace(secret, '[redacted]')
        return masked(shown, limit)

    def clean(self, text: object, limit: int) -> str:
        shown = self.mask(text, limit)
        return HELD if planted(shown) else shown

    def request(self, method: str, path: str, params: Mapping[str, object] | None = None, body: object = None) -> object:
        what = f'{NAME} {path}'
        if not any(m == method and p.fullmatch(path) for m, p in ALLOWED_PATHS):
            raise DatadogError(f'{NAME} {method} {self.mask(path, 80)} is not a read request; the Datadog plug-in only reads')
        if self.host is None:
            raise DatadogError(f'{NAME} has no site {self.mask(self.site, 60)!r}; choose one of the listed sites')
        left = min(self.paused_until() - self.clock(), RATE_MAX_S)
        if left > 0:
            raise DatadogError(f'{NAME} rate limit reached: reads pause for {math.ceil(left)} s', 429, answered=True, wait=math.ceil(left))
        query = urlencode([(k, v) for k, v in (params or {}).items() if v not in (None, '')])
        url = f'https://{self.host}{path}' + (f'?{query}' if query else '')
        headers = {'Accept': JSON_ACCEPT, 'DD-API-KEY': self.api_key, 'DD-APPLICATION-KEY': self.app_key, PAGE_READ: str(ANSWER_LIMIT)}
        data = None
        if body is not None:
            headers['Content-Type'] = 'application/json'
            data = json.dumps(body).encode()
        try:
            reply = self.transport(method, url, headers, data, self.timeout)
        except HttpError as e:
            raise self._status(what, e.code, e.headers or {}, e.body) from None
        except Unreachable:
            raise DatadogError(f'{what}: unreachable') from None
        return self._read(what, reply)

    def _status(self, what: str, code: int | None, headers: Mapping[str, str], body: object = '') -> DatadogError:
        head = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        if code in (301, 302, 303, 307, 308):
            where = self.mask(head.get('location', ''), REASON_LIMIT).split('?')[0]
            return DatadogError(f'{what}: HTTP {code}, a redirect{" to " + where if where else ""} that is not followed', code, answered=True)
        if code == 429:
            wait = wait_of(head)
            self.pause(wait)
            return DatadogError(f'{NAME} rate limit reached: reads pause for {wait} s', 429, answered=True, wait=wait)
        if access.denied(code):
            return DatadogError(f'{what}: HTTP {code}, the keys were refused', code, answered=True)
        said = self._said(body)
        return DatadogError(f'{what}: HTTP {code}' + (f': {said}' if said else ''), code, answered=True)

    def _said(self, body: object) -> str:
        raw = body.decode('utf-8', 'replace') if isinstance(body, bytes) else body if isinstance(body, str) else ''
        try:
            found = json.loads(raw) if raw.strip().startswith('{') else None
        except ValueError:
            found = None
        errors = found.get('errors') if isinstance(found, dict) else None
        text = '; '.join(str(e) for e in errors[:3]) if isinstance(errors, list) else ''
        return self.mask(text, REASON_LIMIT)

    def _read(self, what: str, reply: Reply) -> object:
        status = reply.status if isinstance(reply.status, int) else 200
        if status != 200:
            raise self._status(what, status, reply.headers or {}, reply.body)
        raw = reply.body
        if isinstance(raw, (bytes, str)):
            if len(raw) > ANSWER_LIMIT:
                raise DatadogError(f'{what}: the answer is larger than {ANSWER_LIMIT // (1024 * 1024)} MB', answered=True)
            try:
                raw = json.loads(raw or b'null')
            except ValueError:
                raise DatadogError(f'{what}: the answer is not JSON; check that the site matches where the keys were made', answered=True) from None
        return raw


def client_for(config: Mapping[str, str], transport: Transport, timeout: float = TIMEOUT, instance: str = '') -> Datadog:
    return Datadog(config.get('site') or '', config.get('api-key') or '', config.get('app-key') or '', transport, timeout, instance=instance)


def severity_of(state: str, priority: int | None) -> str:
    base = PRIORITY_LEVEL.get(priority) if isinstance(priority, int) and not isinstance(priority, bool) else None
    if state == 'Alert':
        return base or 'high'
    if base is None:
        return 'warn'
    if state == 'Warn':
        return {'crit': 'high', 'high': 'warn'}.get(base, base)
    return LEVELS[min(LEVELS.index(base), LEVELS.index('warn'))]


def stamp(value: object) -> int | None:
    found = number(value, 0)
    if found <= 0:
        return None
    return found // 1000 if found > 10 ** 11 else found


def group_tags(group: str) -> set[str]:
    return set() if group in EVERYTHING else {t.strip().lower() for t in group.split(',') if t.strip()}


def covers(scope: object, tags: set[str]) -> bool:
    scoped = [str(s).strip().lower() for s in scope] if isinstance(scope, list) else [str(scope).strip().lower()]
    if any(s in EVERYTHING for s in scoped):
        return True
    return bool(scoped) and all(s in tags for s in scoped)


def muted(m: dict, group: str, now: float) -> bool:
    tags = group_tags(group)
    options = m.get('options') if isinstance(m.get('options'), dict) else {}
    silenced = options.get('silenced') if isinstance(options.get('silenced'), dict) else {}
    for scope, until in silenced.items():
        live = until is None or (isinstance(until, (int, float)) and not isinstance(until, bool) and until > now)
        if live and covers([k for k in str(scope).split(',') if k.strip()] or ['*'], tags):
            return True
    for d in m.get('matching_downtimes') or []:
        if not isinstance(d, dict):
            continue
        start, end = d.get('start'), d.get('end')
        began = not isinstance(start, (int, float)) or isinstance(start, bool) or start <= now
        ongoing = end is None or (isinstance(end, (int, float)) and not isinstance(end, bool) and end > now)
        if began and ongoing and covers(d.get('scope') or ['*'], tags):
            return True
    return False


def groups_of(m: dict, watched: frozenset[str]) -> list[tuple[str, str, int | None]]:
    state = m.get('state') if isinstance(m.get('state'), dict) else {}
    groups = state.get('groups') if isinstance(state.get('groups'), dict) else {}
    if not groups:
        overall = str(m.get('overall_state') or '')
        return [('*', overall, None)] if overall in watched else []
    out = []
    for name, g in groups.items():
        if not isinstance(g, dict):
            continue
        status = str(g.get('status') or '')
        if status in watched:
            at = stamp(g.get('last_nodata_ts' if status == 'No Data' else 'last_triggered_ts'))
            out.append((str(name), status, at))
    return out


def group_key(dd: Datadog, raw: str) -> str:
    shown = dd.mask(raw, GROUP_LIMIT)
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
    if planted(shown):
        return f'group {digest}'
    if shown != flat(raw) or len(flat(raw)) > GROUP_LIMIT or flat(raw) != raw:
        return f'{shown[:100]}~{digest}'
    return shown


def tags_view(dd: Datadog, m: dict) -> list[str]:
    out = []
    for t in m.get('tags') or []:
        if isinstance(t, str) and t.strip():
            out.append(dd.clean(t, TAG_LIMIT))
    return out[:MAX_TAGS]


def service_of(dd: Datadog, group: str, tags: list[str]) -> str:
    for source in (sorted(group_tags(group)), tags):
        for t in source:
            name, sep, value = t.partition(':')
            if sep and name.lower() == 'service' and value and value != HELD:
                return dd.clean(value, SERVICE_LIMIT)
    return '-'


def since_text(at: int | None) -> str:
    if at is None:
        return ''
    try:
        return f' since {clock.date(at)} {clock.label(at)}'
    except (OverflowError, OSError, ValueError):
        return ''


def card_of(dd: Datadog, m: dict, group: str, status: str, at: int | None) -> dict:
    mid = int(m['id'])
    priority = m.get('priority') if isinstance(m.get('priority'), int) and not isinstance(m.get('priority'), bool) and 1 <= m['priority'] <= 5 else None
    sev = severity_of(status, priority)
    name = dd.clean(m.get('name'), NAME_LIMIT)
    message = dd.clean(m.get('message') or '', MESSAGE_LIMIT)
    tags = tags_view(dd, m)
    svc = service_of(dd, group, tags)
    shown_group = dd.clean(group, GROUP_LIMIT)
    parts = [f'Datadog monitor {name} is {STATE_WORDS.get(status, status)}{since_text(at)}']
    if group != '*':
        parts.append(f'group: {shown_group}')
    if priority:
        parts.append(f'priority P{priority}')
    if message:
        parts.append(f'message: {message}')
    if tags:
        parts.append('tags: ' + ', '.join(tags))
    label = name[:LABEL_LIMIT]
    x = anomaly(PASS, SIG, '-', svc, str(mid), sev, 1, None, None, '', label, '; '.join(parts) + '.')
    x.update(key=f'{SIG}|{mid}|{group_key(dd, group)}', ranKey=PASS, monitorId=str(mid), group=shown_group, datadogState=status, priority=priority, tags=tags,
             short=f'{sev.upper()} Datadog {label}' + (f' ({shown_group})' if group != '*' else '') + (f' on {svc}' if svc != '-' else ''))
    if at:
        try:
            x['startedAt'] = iso(at)
        except (OverflowError, OSError, ValueError):
            pass
    return x


def monitors(dd: Datadog, filter_tags: list[str]) -> tuple[list[dict], bool]:
    rows: list[dict] = []
    wanted = {t.lower() for t in filter_tags}
    for page in range(MAX_PAGES):
        params = {'group_states': GROUP_STATES, 'with_downtimes': 'true', 'page': page, 'page_size': PAGE_SIZE, 'monitor_tags': ','.join(filter_tags)}
        found = dd.request('GET', '/api/v1/monitor', params)
        if not isinstance(found, list):
            raise DatadogError(f'{NAME} /api/v1/monitor: the answer is not a list', answered=True)
        rows += [m for m in found if isinstance(m, dict) and is_id(m.get('id'))]
        if len(found) < PAGE_SIZE:
            return [m for m in rows if wanted <= {str(t).lower() for t in m.get('tags') or []}], False
    return [m for m in rows if wanted <= {str(t).lower() for t in m.get('tags') or []}], True


def sweep(dd: Datadog, config: Mapping[str, str], now: float, last_status: str | None, instance: str) -> Sweep:
    problem = tags_problem(config.get('monitor-tags') or '')
    if problem:
        return Sweep(PassResult(PASS, False, f'error: Monitor tags: {problem}'))
    watched = frozenset({'Alert', 'Warn'} | ({'No Data'} if (config.get('no-data') or '') == 'true' else set()))
    try:
        rows, capped = monitors(dd, tags_of_filter(config.get('monitor-tags') or ''))
    except DatadogError as e:
        if access.denied(e.code):
            card = access.card(PASS, NAME, PART, PERMISSION, e.code, CREDENTIAL, plural=True)
            return Sweep(PassResult(PASS, True, access.status('ok', [PART]), [card], {}, (access.ran_key(PASS, PART),)))
        return Sweep(PassResult(PASS, False, f'error: {dd.clean(e.reason, REASON_LIMIT)}'))
    cards: dict[str, dict] = {}
    skipped = 0
    for m in rows:
        for group, status, at in groups_of(m, watched):
            if muted(m, group, now):
                skipped += 1
                continue
            card = card_of(dd, m, group, status, at)
            cards.setdefault(card['key'], card)
    tails = []
    if capped:
        tails.append(CAPPED)
        if CAPPED not in (last_status or ''):
            log.warning('a Datadog pass read only %d monitors; the other monitors keep their cards and none clear until it is under the cap', MAX_MONITORS)
    status = DOT.join(['ok'] + tails)
    summary = {'part': 'summary', 'at': iso(now), 'site': dd.site, 'monitors': len(rows), 'cards': len(cards), 'muted': skipped, 'capped': capped, 'noData': 'No Data' in watched}
    keys = ((NO_DATA,) if capped else (PASS,)) + (access.ran_key(PASS, PART),)
    return Sweep(PassResult(PASS, True, status, list(cards.values()), {}, keys), sections={SECTION: [summary]})


def link_for(card: dict, site: str) -> list[dict] | None:
    if card.get('src') != PASS or card.get('sig') == access.SIG or site not in SITES:
        return None
    mid = str(card.get('monitorId') or '')
    if not (mid.isascii() and mid.isdigit() and len(mid) <= 18):
        return None
    return [dict(label='Monitor in Datadog', url=f'https://{SITES[site][1]}/monitors/{mid}')]
