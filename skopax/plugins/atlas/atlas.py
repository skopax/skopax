import base64
import datetime as dt
import hashlib
import hmac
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
from skopax.remote import PAGE_READ, Reply

log = logging.getLogger('skopax.plugins.atlas')

NAME = 'MongoDB Atlas'
PASS = 'atlas'
SIG = 'atlas'
SECTION = 'atlasAlerts'
PART = 'projects'
PERMISSION = 'the Project Read Only role on the service account'
CREDENTIAL = 'service account'
DEFAULT_REGION = 'commercial'
REGIONS = {'commercial': 'cloud.mongodb.com', 'gov': 'cloud.mongodbgov.com'}
REGION_LABELS = {'commercial': 'Atlas (cloud.mongodb.com)', 'gov': 'Government (cloud.mongodbgov.com)'}
API_HOSTS = tuple(REGIONS.values())
TOKEN_PATH = '/api/oauth/token'
OID = re.compile(r'[a-f0-9]{24}')
CLUSTER = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9-]{0,63}')
PROCESS = re.compile(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}:[0-9]{4,5}')
EVENT = re.compile(r'[A-Z][A-Z0-9_]{1,100}')
SAFE = re.compile(r'[A-Za-z0-9._:-]{1,200}')
TOKEN_SHAPE = re.compile(r'[A-Za-z0-9._~+/=-]{8,8192}')
API = '/api/atlas/v2/groups/(?P<g>[a-f0-9]{24})'
ROUTES = (('listGroupAlerts', f'{API}/alerts', '2023-01-01'),
          ('listGroupClusters', f'{API}/clusters', '2024-08-05'),
          ('getGroupCluster', f'{API}/clusters/{CLUSTER.pattern}', '2024-08-05'),
          ('getGroupClusterStatus', f'{API}/clusters/{CLUSTER.pattern}/status', '2023-01-01'),
          ('listGroupProcesses', f'{API}/processes', '2023-01-01'),
          ('listGroupProcessPerformanceAdvisorSlowQueryLogs', f'{API}/processes/{PROCESS.pattern}/performanceAdvisor/slowQueryLogs', '2023-01-01'),
          ('listGroupProcessPerformanceAdvisorSuggestedIndexes', f'{API}/processes/{PROCESS.pattern}/performanceAdvisor/suggestedIndexes', '2023-01-01'),
          ('listGroupClusterPerformanceAdvisorSuggestedIndexes', f'{API}/clusters/{CLUSTER.pattern}/performanceAdvisor/suggestedIndexes', '2024-08-05'))
ALLOWED = tuple((op, re.compile(path), version) for op, path, version in ROUTES)
TIMEOUT = 20
PAUSES: dict[tuple[str, str], float] = {}
TOKENS: dict[tuple[str, str, str], tuple[str, float, bytes]] = {}
LOCK = threading.Lock()
ANSWER_LIMIT = 8 * 1024 * 1024
TOKEN_ANSWER_LIMIT = 64 * 1024
TOKEN_LIFE_S = 3600
TOKEN_MIN_S = 60
TOKEN_MAX_S = 86400
TOKEN_SKEW_S = 60
PAGE_SIZE = 100
MAX_ALERTS = 1000
MAX_PAGES = MAX_ALERTS // PAGE_SIZE
MAX_PROJECTS = 20
MAX_FILTER = 20
RATE_PAUSE_S = 60
RATE_MAX_S = 300
REASON_LIMIT = 200
NAME_LIMIT = 120
LABEL_LIMIT = 60
HELD = '[held: the text reads like instructions to an AI]'
DOT = ' \u00b7 '
CAPPED = f'read {MAX_ALERTS} alerts of a project, more not read'
LEVELS = {'INFO': 'info', 'WARNING': 'warn', 'ERROR': 'high', 'CRITICAL': 'crit'}
OUTAGE = frozenset({'NO_PRIMARY', 'HOST_DOWN', 'CLUSTER_MONGOS_IS_MISSING', 'TOO_MANY_UNHEALTHY_MEMBERS'})
URGENT = frozenset({'REPLICATION_OPLOG_WINDOW_RUNNING_OUT', 'HOST_NOT_ENOUGH_DISK_SPACE', 'TOO_FEW_HEALTHY_MEMBERS', 'TOO_MANY_ELECTIONS', 'OUTSIDE_METRIC_THRESHOLD',
                    'OUTSIDE_FLEX_METRIC_THRESHOLD', 'HOST_MONGOT_CRASHING_OOM', 'HOST_MONGOT_STOP_REPLICATION'})
EVENT_WORDS = {'NO_PRIMARY': 'the replica set has no primary', 'HOST_DOWN': 'a host is down', 'CLUSTER_MONGOS_IS_MISSING': 'a mongos is missing',
               'TOO_MANY_UNHEALTHY_MEMBERS': 'too many unhealthy members', 'TOO_FEW_HEALTHY_MEMBERS': 'too few healthy members',
               'REPLICATION_OPLOG_WINDOW_RUNNING_OUT': 'the replication oplog window is running out', 'HOST_NOT_ENOUGH_DISK_SPACE': 'a host is low on disk space',
               'TOO_MANY_ELECTIONS': 'too many elections', 'PRIMARY_ELECTED': 'a primary was elected', 'OUTSIDE_METRIC_THRESHOLD': 'a metric is outside its threshold',
               'OUTSIDE_FLEX_METRIC_THRESHOLD': 'a flex metric is outside its threshold', 'HOST_HAS_INDEX_SUGGESTIONS': 'a host has index suggestions',
               'HOST_VERSION_BEHIND': 'a host runs an old MongoDB version', 'VERSION_BEHIND': 'MongoDB is behind the current version'}


class AtlasError(Exception):
    def __init__(self, reason: str, code: int | None = None, answered: bool = False, wait: int | None = None, token: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.code = code
        self.answered = answered
        self.wait = wait
        self.token = token

    @property
    def limited(self) -> bool:
        return self.code == 429


def flat(text: object) -> str:
    return ' '.join(str(text if text is not None else '').split())


def masked(text: object, limit: int) -> str:
    return redact_secrets(flat(text))[:limit]


def planted(text: str) -> bool:
    return bool(flags.scan(PASS, text, skip=flags.REQUESTS))


def is_oid(value: object) -> bool:
    return isinstance(value, str) and bool(OID.fullmatch(value))


def projects_of(raw: object) -> list[str]:
    return list(dict.fromkeys(t.strip() for t in str(raw or '').split(',') if t.strip()))


def projects_problem(raw: str) -> str | None:
    found = projects_of(raw)
    if not found or len(found) > MAX_PROJECTS or not all(OID.fullmatch(p) for p in found):
        return f'give 1 to {MAX_PROJECTS} comma-separated project ids, each 24 characters of 0-9 and a-f (the Project ID under Project Settings)'
    return None


def clusters_problem(raw: str) -> str | None:
    found = projects_of(raw)
    if len(found) > MAX_FILTER or not all(CLUSTER.fullmatch(c) for c in found):
        return f'give at most {MAX_FILTER} comma-separated cluster names, using letters, digits and - only, starting with a letter or digit'
    return None


def now() -> float:
    return time.monotonic()


def wait_of(headers: Mapping[str, str]) -> int:
    given = str(headers.get('retry-after') or '').strip()
    if given.isascii() and given.isdigit() and len(given) <= 9:
        return min(max(int(given), 1), RATE_MAX_S)
    return RATE_PAUSE_S


class Atlas:
    def __init__(self, region: str, client_id: str, client_secret: str, projects: tuple[str, ...] = (), transport: Transport = send, timeout: float = TIMEOUT,
                 timer: Callable[[], float] | None = None, instance: str | None = None):
        self.region = region if isinstance(region, str) else ''
        self.host = REGIONS.get(self.region)
        self.client_id = (client_id or '').strip()
        self.client_secret = (client_secret or '').strip()
        self.projects = tuple(projects)
        self.transport = transport
        self.timeout = timeout
        self.clock = timer if timer is not None else now
        self.instance = instance
        self._own = 0.0
        self._token: tuple[str, float, bytes] | None = None
        self._seen: list[str] = []

    def pair(self) -> str:
        return base64.b64encode(f'{self.client_id}:{self.client_secret}'.encode()).decode()

    def hidden(self) -> tuple[str, ...]:
        return tuple(k for k in (self.client_secret, self.pair() if self.client_secret else '', *self._seen) if k)

    def mask(self, text: object, limit: int = REASON_LIMIT) -> str:
        shown = flat(text)
        for secret in self.hidden():
            shown = shown.replace(secret, '[redacted]')
        return masked(shown, limit)

    def clean(self, text: object, limit: int) -> str:
        shown = self.mask(text, limit)
        return HELD if planted(shown) else shown

    def paused_until(self) -> float:
        if self.instance is None:
            return self._own
        with LOCK:
            return PAUSES.get((self.instance, self.region), 0.0)

    def pause(self, wait: int) -> None:
        until = self.clock() + min(max(wait, 1), RATE_MAX_S)
        if self.instance is None:
            self._own = until
            return
        with LOCK:
            PAUSES[(self.instance, self.region)] = until
            for key in [k for k, v in PAUSES.items() if v <= self.clock()]:
                del PAUSES[key]

    def _slot(self) -> tuple[str, str, str] | None:
        if self.instance is None:
            return None
        return (self.instance, self.region, self.client_id)

    def _cached(self) -> str | None:
        slot = self._slot()
        with LOCK:
            found = self._token if slot is None else TOKENS.get(slot)
        if found is None or found[1] <= self.clock():
            return None
        if slot is not None and not hmac.compare_digest(found[2], self.client_secret.encode()):
            return None
        return found[0]

    def _keep(self, token: str, until: float) -> None:
        slot = self._slot()
        with LOCK:
            if slot is None:
                self._token = (token, until, b'')
                return
            TOKENS[slot] = (token, until, self.client_secret.encode())
            for key in [k for k, v in TOKENS.items() if v[1] <= self.clock()]:
                del TOKENS[key]

    def forget(self, token: str) -> None:
        slot = self._slot()
        with LOCK:
            if slot is None:
                self._token = None
            elif TOKENS.get(slot, ('', 0.0, b''))[0] == token:
                del TOKENS[slot]

    def bearer(self) -> str:
        found = self._cached()
        if found is not None:
            return found
        if self.host is None:
            raise AtlasError(f'{NAME} has no region {self.mask(self.region, 60)!r}; choose one of the listed regions')
        if not self.client_id or not self.client_secret:
            raise AtlasError(f'{NAME} needs the client id and the client secret of a service account', 401, token=True)
        self._pausing()
        what = f'{NAME} token'
        headers = {'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded', 'Authorization': f'Basic {self.pair()}', PAGE_READ: str(TOKEN_ANSWER_LIMIT)}
        try:
            reply = self.transport('POST', f'https://{self.host}{TOKEN_PATH}', headers, b'grant_type=client_credentials', self.timeout)
        except HttpError as e:
            raise self._status(what, e.code, e.headers or {}, e.body, token=True) from None
        except Unreachable:
            raise AtlasError(f'{what}: unreachable') from None
        status = reply.status if isinstance(reply.status, int) else 200
        if status != 200:
            raise self._status(what, status, reply.headers or {}, reply.body, token=True)
        body = self._json(what, reply, TOKEN_ANSWER_LIMIT)
        token = body.get('access_token') if isinstance(body, dict) else None
        if not isinstance(token, str) or not TOKEN_SHAPE.fullmatch(token):
            raise AtlasError(f'{what}: the answer holds no usable access token', answered=True)
        life = body.get('expires_in')
        life = life if isinstance(life, int) and not isinstance(life, bool) else TOKEN_LIFE_S
        life = min(max(life, TOKEN_MIN_S), TOKEN_MAX_S)
        self._seen.append(token)
        self._keep(token, self.clock() + life - min(TOKEN_SKEW_S, life // 2))
        return token

    def _pausing(self) -> None:
        left = min(self.paused_until() - self.clock(), RATE_MAX_S)
        if left > 0:
            raise AtlasError(f'{NAME} rate limit reached: reads pause for {math.ceil(left)} s', 429, answered=True, wait=math.ceil(left))

    def route(self, method: str, path: str) -> tuple[str, str]:
        if method == 'GET':
            for op, pattern, version in ALLOWED:
                found = pattern.fullmatch(path)
                if found:
                    if found.group('g') not in self.projects:
                        raise AtlasError(f'{NAME} {self.mask(path, 80)} names a project that is not set on this instance')
                    return op, version
        raise AtlasError(f'{NAME} {method} {self.mask(path, 80)} is not a read request; the Atlas plug-in only reads')

    def request(self, method: str, path: str, params: Mapping[str, object] | None = None) -> object:
        what = f'{NAME} {path}'
        version = self.route(method, path)[1]
        if self.host is None:
            raise AtlasError(f'{NAME} has no region {self.mask(self.region, 60)!r}; choose one of the listed regions')
        self._pausing()
        query = urlencode([(k, v) for k, v in (params or {}).items() if v not in (None, '')])
        url = f'https://{self.host}{path}' + (f'?{query}' if query else '')
        for attempt in (0, 1):
            token = self.bearer()
            if token not in self._seen:
                self._seen.append(token)
            headers = {'Accept': f'application/vnd.atlas.{version}+json', 'Authorization': f'Bearer {token}', PAGE_READ: str(ANSWER_LIMIT)}
            try:
                reply = self.transport('GET', url, headers, None, self.timeout)
                status = reply.status if isinstance(reply.status, int) else 200
                code, said, head = status, reply.body, reply.headers or {}
            except HttpError as e:
                code, said, head, reply = e.code, e.body, e.headers or {}, None
            except Unreachable:
                raise AtlasError(f'{what}: unreachable') from None
            if code == 401 and attempt == 0:
                self.forget(token)
                continue
            if code != 200 or reply is None:
                raise self._status(what, code, head, said)
            return self._json(what, reply, ANSWER_LIMIT)
        raise AtlasError(f'{what}: HTTP 401, the service account was refused', 401, answered=True)

    def _status(self, what: str, code: int | None, headers: Mapping[str, str], body: object = '', token: bool = False) -> AtlasError:
        head = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        if code in (301, 302, 303, 307, 308):
            where = self.mask(head.get('location', ''), REASON_LIMIT).split('?')[0]
            return AtlasError(f'{what}: HTTP {code}, a redirect{" to " + where if where else ""} that is not followed', code, answered=True)
        if code == 429:
            wait = wait_of(head)
            self.pause(wait)
            return AtlasError(f'{NAME} rate limit reached: reads pause for {wait} s', 429, answered=True, wait=wait)
        if access.denied(code):
            return AtlasError(f'{what}: HTTP {code}, the service account was refused', code, answered=True, token=token)
        said = self._said(body)
        return AtlasError(f'{what}: HTTP {code}' + (f': {said}' if said else ''), code, answered=True)

    def _said(self, body: object) -> str:
        raw = body.decode('utf-8', 'replace') if isinstance(body, bytes) else body if isinstance(body, str) else ''
        try:
            found = json.loads(raw) if raw.strip().startswith('{') else None
        except ValueError:
            found = None
        if not isinstance(found, dict):
            return ''
        text = ' '.join(str(found.get(k)) for k in ('errorCode', 'detail') if isinstance(found.get(k), str))
        return self.mask(text, REASON_LIMIT)

    def _json(self, what: str, reply: Reply, limit: int) -> object:
        raw = reply.body
        if isinstance(raw, (bytes, str)):
            if len(raw) > limit:
                raise AtlasError(f'{what}: the answer is larger than {limit // 1024} KB', answered=True)
            try:
                raw = json.loads(raw or b'null')
            except ValueError:
                raise AtlasError(f'{what}: the answer is not JSON; check that the region matches where the service account was made', answered=True) from None
        return raw

    def pages(self, path: str, params: Mapping[str, object], limit: int = MAX_ALERTS) -> tuple[list, bool]:
        rows: list = []
        for number in range(1, limit // PAGE_SIZE + 1):
            found = self.request('GET', path, dict(params, itemsPerPage=PAGE_SIZE, pageNum=number, includeCount='true'))
            got = found.get('results') if isinstance(found, dict) else None
            if not isinstance(got, list):
                raise AtlasError(f'{NAME} {path}: the answer holds no list of results', answered=True)
            rows += got
            total = found.get('totalCount')
            if isinstance(total, int) and not isinstance(total, bool):
                if len(rows) >= total:
                    return rows, False
                if len(got) < PAGE_SIZE:
                    return rows, True
            elif len(got) < PAGE_SIZE:
                return rows, has_next(found)
        return rows, True


def has_next(found: object) -> bool:
    links = found.get('links') if isinstance(found, dict) else None
    return not isinstance(links, list) or any(not isinstance(k, dict) or k.get('rel') == 'next' for k in links)


def client_for(config: Mapping[str, str], transport: Transport, timeout: float = TIMEOUT, instance: str = '') -> Atlas:
    return Atlas(config.get('region') or '', config.get('client-id') or '', config.get('client-secret') or '', tuple(projects_of(config.get('projects'))), transport, timeout,
                 instance=instance)


def when(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    try:
        return parsed.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def text_of(raw: dict, name: str) -> str | None:
    value = raw.get(name)
    if value is None:
        return ''
    return value if isinstance(value, str) else None


def alert_of(raw: object, project: str, status: str = 'OPEN') -> dict | None:
    if not isinstance(raw, dict):
        return None
    event, level = raw.get('eventTypeName'), raw.get('severity')
    if not (is_oid(raw.get('id')) and is_oid(raw.get('alertConfigId')) and isinstance(event, str) and EVENT.fullmatch(event) and raw.get('status') == status):
        return None
    if raw.get('groupId') not in (None, project) or (level is not None and level not in LEVELS):
        return None
    created = when(raw.get('created'))
    if created is None:
        return None
    names = {k: text_of(raw, k) for k in ('clusterName', 'replicaSetName', 'hostnameAndPort', 'metricName', 'instanceName', 'processorName')}
    if any(v is None for v in names.values()):
        return None
    current = raw.get('currentValue')
    number = None
    units = ''
    if current is not None:
        n = current.get('number') if isinstance(current, dict) else None
        u = current.get('units') if isinstance(current, dict) else ''
        if isinstance(n, bool) or not isinstance(n, (int, float)) or n != n or abs(n) == float('inf') or not isinstance(u, str):
            return None
        number, units = float(n), u
    return {'id': raw['id'], 'config': raw['alertConfigId'], 'event': event, 'level': level, 'created': created, 'cluster': names['clusterName'], 'replica': names['replicaSetName'],
            'host': names['hostnameAndPort'], 'metric': names['metricName'], 'instance': names['instanceName'], 'processor': names['processorName'], 'number': number, 'units': units, 'updated': when(raw.get('updated')), 'resolved': when(raw.get('resolved')),
            'acknowledged': raw.get('acknowledgedUntil') is not None}


def severity_of(event: str, level: str | None) -> str:
    if level in LEVELS:
        return LEVELS[level]
    if event in OUTAGE:
        return 'crit'
    return 'high' if event in URGENT else 'warn'


def words_of(event: str) -> str:
    return EVENT_WORDS.get(event) or event.lower().replace('_', ' ')


def piece(atlas: Atlas, raw: str) -> str:
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
    shown = atlas.mask(raw, NAME_LIMIT)
    if SAFE.fullmatch(raw) and shown == raw and not planted(shown):
        return raw
    return f'~{digest}'


def since_text(at: float | None) -> str:
    if at is None:
        return ''
    try:
        return f' since {clock.date(at)} {clock.label(at)}'
    except (OverflowError, OSError, ValueError):
        return ''


def card_of(atlas: Atlas, project: str, a: dict) -> dict:
    sev = severity_of(a['event'], a['level'])
    target = a['host'] or a['replica'] or a['cluster'] or (f'{a["instance"]}:{a["processor"]}' if a['instance'] and a['processor'] else a['processor'] or a['instance'])
    cluster = atlas.clean(a['cluster'], NAME_LIMIT)
    svc = atlas.clean(a['cluster'] or a['replica'] or a['host'] or a['instance'] or a['processor'], NAME_LIMIT) or '-'
    words = words_of(a['event'])
    parts = [f'Atlas alert in project {project}: {words}']
    if a['cluster']:
        parts.append(f'cluster: {cluster}')
    if a['replica'] and a['replica'] != a['cluster']:
        parts.append(f'replica set: {atlas.clean(a["replica"], NAME_LIMIT)}')
    if a['host']:
        parts.append(f'host: {atlas.clean(a["host"], NAME_LIMIT)}')
    if a['instance']:
        parts.append(f'instance: {atlas.clean(a["instance"], NAME_LIMIT)}')
    if a['processor']:
        parts.append(f'processor: {atlas.clean(a["processor"], NAME_LIMIT)}')
    if a['metric']:
        value = '' if a['number'] is None else f' is {a["number"]:g}' + (f' {atlas.clean(a["units"], 20)}' if a['units'] and a['units'] != 'RAW' else '')
        parts.append(f'metric: {atlas.clean(a["metric"], NAME_LIMIT)}{value}')
    label = f'Atlas {words}'[:LABEL_LIMIT]
    x = anomaly(PASS, SIG, '-', svc, a['event'].lower(), sev, 1, None, None, '', label, '; '.join(parts) + since_text(a['created']) + '.')
    scope = piece(atlas, target) if target else '-'
    x.update(key=f'{SIG}|{project}|{a["config"]}|{a["event"]}|{scope}', ranKey=f'{PASS}:{project}', projectId=project, alertId=a['id'], eventType=a['event'], atlasSeverity=a['level'],
             short=f'{sev.upper()} {label}' + (f' on {svc}' if svc != '-' else ''))
    try:
        x['startedAt'] = iso(a['created'])
    except (OverflowError, OSError, ValueError):
        pass
    return x


def open_alerts(atlas: Atlas, project: str, filter_clusters: frozenset[str]) -> tuple[list[dict], int, int, bool]:
    rows, capped = atlas.pages(f'/api/atlas/v2/groups/{project}/alerts', {'status': 'OPEN'})
    alerts, unknown, left_out = [], 0, 0
    for raw in rows:
        a = alert_of(raw, project)
        if a is None:
            unknown += 1
        elif filter_clusters and a['cluster'] not in filter_clusters:
            left_out += 1
        else:
            alerts.append(a)
    return alerts, unknown, left_out, capped


def sweep(atlas: Atlas, config: Mapping[str, str], now: float, last_status: str | None, instance: str) -> Sweep:
    problem = projects_problem(config.get('projects') or '') or clusters_problem(config.get('clusters') or '')
    if problem:
        return Sweep(PassResult(PASS, False, f'error: {problem}'))
    projects = projects_of(config.get('projects'))
    wanted = frozenset(projects_of(config.get('clusters')))
    cards: dict[str, dict] = {}
    same: dict[str, int] = {}
    ran: list[str] = []
    refused: list[tuple[str, int]] = []
    failed: list[str] = []
    capped_in: list[str] = []
    read = skipped = left_out = 0
    why = ''
    for project in projects:
        try:
            found, unknown, other, capped = open_alerts(atlas, project, wanted)
        except AtlasError as e:
            if e.token:
                card = access.card(PASS, NAME, PART, PERMISSION, e.code or 401, CREDENTIAL)
                return Sweep(PassResult(PASS, True, access.status('ok', [PART]), [card], {}, (access.ran_key(PASS, PART),)))
            if access.denied(e.code):
                refused.append((project, e.code))
                ran.append(access.ran_key(PASS, project))
            else:
                failed.append(project)
                why = why or atlas.clean(e.reason, REASON_LIMIT)
            continue
        read += len(found)
        skipped += unknown
        left_out += other
        for a in found:
            card = card_of(atlas, project, a)
            same[card['key']] = same.get(card['key'], 0) + 1
            cards.setdefault(card['key'], card)
        ran.append(access.ran_key(PASS, project))
        if capped:
            capped_in.append(project)
        if not capped and not unknown:
            ran.append(f'{PASS}:{project}')
    if not ran and not refused:
        return Sweep(PassResult(PASS, False, f'error: {why or "no project could be read"}'))
    for key, n in same.items():
        if n > 1:
            cards[key]['what'] = cards[key]['what'][:-1] + f'; {n} open alerts share this card.'
    found_cards = list(cards.values())
    for project, code in refused:
        found_cards.append(access.card(PASS, NAME, project, PERMISSION, code, CREDENTIAL, name=f'project {project}'))
    notes = [f'{read} open alerts read']
    if capped_in:
        notes.append(CAPPED)
        if CAPPED not in (last_status or ''):
            log.warning('an Atlas pass read only %d alerts of a project; its cards stay open until the project is under the cap', MAX_ALERTS)
    if skipped:
        notes.append(f'{skipped} alerts of an unknown shape skipped')
    if failed:
        notes.append(f'{len(failed)} of {len(projects)} projects not read')
    status = DOT.join(['ok'] + notes)
    if refused:
        status = access.status(status, [p for p, _ in refused])
    summary = {'part': 'summary', 'at': iso(now), 'region': atlas.region, 'projects': len(projects), 'read': read, 'cards': len(cards), 'skipped': skipped, 'leftOut': left_out,
               'capped': bool(capped_in), 'failed': len(failed), 'refused': len(refused)}
    return Sweep(PassResult(PASS, True, status, found_cards, {}, tuple(dict.fromkeys(ran))), sections={SECTION: [summary]})
