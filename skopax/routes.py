import contextlib
import dataclasses
import fnmatch
import hashlib
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from skopax import clock, incident, information, severity, tags, workhours
from skopax.assign import plain_email
from skopax.bounded import HOOK_TIMEOUT_S, Bound, TimedOut
from skopax.cardposts import summary_body
from skopax.cardlink import card_url, chat_url
from skopax.contract import ECHO_FIELD
from skopax.engine import ALREADY_ACTIVE, iso as epoch_iso, parent_name, parse_iso
from skopax.errkind import Authored, kind
from skopax.investigator.select import own_findings, rerunnable
from skopax.investigator.tools import draft_problem
from skopax.kit.links import sendable
from skopax.messages import msg
from skopax.outward import outward
from skopax.slack import ENTITY_CUT, SLACK_MARKS, WORD_JOINER, cut, esc, inert as inert_address, thread_why
from skopax.store import NotFound

log = logging.getLogger('skopax.routes')

SEV_RANK = severity.RANK
DEFAULTS: dict[str, object] = {'repeat-days': 7.0, 'min-sev': 'high', 'fixed-posts': False}
TAG_FLOOR = 'warn'
MAX_CARDS = 10
WHAT_LIMIT = 300
WHY_LIMIT = 300
FIXED_HOLD_S = 600
MENTION_MAX = 20
LINK_HASH = 16
FIXED = ':fixed'
ACTIVITY = 'routes'
TRIES = 6
PASS_S = 60
RETRY_CAP_S = 3600
RETRY_KEEP_S = 7 * 86400
WORKER = 'routes'
BUSY = 'busy, an earlier post to it is still running'
GONE = 'it no longer serves'
STOPPED = 'the server stopped before it was posted'
NOT_TRIED = (BUSY, GONE, STOPPED)
ECHO_LINE_MAX = 2900
ECHO_TEXT_MAX = 400
ECHO_TTL_S = 86400
ECHO_PASS_S = 30.0
ECHO_WAIT_S = 300.0
ECHO_WAIT_MAX_S = 21600.0
ECHO_TRIES = 5
BARE_ADDRESS = re.compile(r'(?:https?://|www\.)[^\s<>"\')\]]+', re.I)
MENTION = re.compile(r'(?<![\w.@<])@(?=\w)')
TAG_OPEN = re.compile(r'<(?=/?at>)', re.I)
MD_LINK = re.compile(r'\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\(([^)]*)\)')
REASON_MAX = 300
SLACK_LINK = re.compile(r'<(https?://[^|>\s]+)\|([^>]*)>')
SLACK_URL = re.compile(r'<(https?://[^|>\s]+)>')
SLACK_BOLD = re.compile(r'(?<![\w*])\*([^*\n]+)\*(?![\w*])')
WAIT_MINUTES = 30
INVESTIGATING = 'waiting for the investigation'
WORK_HOURS = 'work hours'
SINCE_SLACK_S = 2 * PASS_S
HELD_MARGIN_S = 3600


def off_routes(card: dict) -> bool:
    return card.get('noRoutes') is True or bool(card.get(ALREADY_ACTIVE))


def came_back_line(card: dict) -> str:
    back = card.get('cameBack')
    if not isinstance(back, dict) or card.get('triage') == 'handled':
        return ''
    ref = str(back.get('ref') or '')
    return msg('routes.came_back', ref=ref) if ref else msg('routes.came_back_plain')


@dataclass(frozen=True)
class Echo:
    post: Callable[[str], dict | None]
    say: Callable[[dict, str], None]
    ready: Callable[[dict], bool] = lambda card: True


class Final(str):
    pass


class Waiting(str):
    pass


class Refused(Authored, Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status


def joined(*parts: dict[str, list[str]]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in parts:
        for route_id, keys in part.items():
            out[route_id] = list(dict.fromkeys(out.get(route_id, []) + list(keys)))
    return out


def grouped(card: dict, by_key: dict | None) -> bool:
    return bool(card.get('parent')) and not information.under_information(card, by_key or {})


def said(card: dict) -> str:
    return str((card.get('business') or {}).get('text') or '').strip()


def when_text(at: float) -> str:
    return f'{clock.date(at)} {clock.label(at)}'


def earlier_line(card: dict) -> dict | None:
    if not tags.earlier_sentence(card):
        return None
    since, at = stamp_of(card.get('firstSeen')), stamp_of(card['business'].get('at'))
    until = stamp_of(card.get('clearedAt')) if card.get('status') == 'cleared' else None
    text = (msg('routes.earlier_text', since=when_text(since), at=when_text(at)) if until is None
            else msg('routes.earlier_text_stopped', since=when_text(since), until=when_text(until), at=when_text(at)))
    return {'role': 'earlier', 'label': msg('routes.earlier'), 'text': text}


def earlier_text(card: dict) -> dict[str, str]:
    line = earlier_line(card)
    return {'earlier': f"{line['label']}: {line['text']}"} if line else {}


class Unread(dict):
    pass


def stamp_of(value: object) -> float | None:
    try:
        return parse_iso(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def finished(card: dict) -> bool:
    note = card.get('note') if isinstance(card.get('note'), dict) else {}
    at, since = stamp_of(note.get('at')), stamp_of(card.get('firstSeen'))
    return card.get('noteBy') == 'pod' and bool(str(note.get('text') or '').strip()) and at is not None and (since is None or at >= since)


def sent_texts(message: dict) -> dict[str, str]:
    kind_ = message.get('kind')
    if kind_ in ('action', 'info'):
        key = (message.get('card') or {}).get('key')
        lines = [(f"{line.get('label')}: " if line.get('role') == 'earlier' else '') + str(line.get('text') or '').strip() for line in message.get('lines') or [] if isinstance(line, dict)]
        text = '\n'.join(line for line in lines if line)
        return {key: text} if key and text else {}
    if kind_ == 'card':
        return {row['key']: str(row['finding']).strip() for row in message.get('cards') or [] if isinstance(row, dict) and row.get('key') and str(row.get('finding') or '').strip()}
    return {}


def signature(route: 'Route') -> str:
    given = [route.plugin, route.instance, sorted(route.tags), list(route.keys), route.min_sev, route.link or '']
    return hashlib.sha256(repr(given).encode()).hexdigest()[:LINK_HASH]


def unslacked(text: str) -> str:
    return SLACK_BOLD.sub(r'\1', SLACK_URL.sub(r'\1', SLACK_LINK.sub(r'\2 (\1)', text)))


def defused(text):
    if not isinstance(text, str):
        return text
    shown = BARE_ADDRESS.sub(lambda m: inert_address(m.group()), text)
    shown = MENTION.sub('@' + WORD_JOINER, shown)
    return TAG_OPEN.sub('<' + WORD_JOINER, shown)


def unlinked(text: str) -> str:
    return defused(MD_LINK.sub(r'\1 (\2)', text).replace('](', '] ('))


def closed(card: dict, now: float) -> bool:
    try:
        return card.get('status') == 'cleared' and not card.get('expired') and now - parse_iso(card['clearedAt']) >= FIXED_HOLD_S
    except (KeyError, TypeError, ValueError):
        return False


def ours(post: object, names, plugin: str) -> bool:
    return isinstance(post, dict) and post.get('route') in names and post.get('plugin') in (plugin, None)


def last_told(posts: list, names, plugin: str) -> dict | None:
    mine = [p for p in posts if ours(p, names, plugin)]
    told = max((i for i, p in enumerate(mine) if not p.get('fixed')), default=-1)
    return mine[told] if told > max((i for i, p in enumerate(mine) if p.get('fixed')), default=-1) else None


def wait_after(tries: int) -> float:
    return 0.0 if tries <= 1 else float(min(PASS_S * 2 ** (tries - 1), RETRY_CAP_S))


def held(records: dict, route_id: str, link: str | None, key: str, now: float) -> bool:
    row = records.get((route_id, key))
    return row is not None and row.get('link') == link and (bool(row.get('gaveUp')) or float(row.get('due') or 0) > now)


def link_of(raw: str) -> str:
    return hashlib.sha256(raw.strip().encode()).hexdigest()[:LINK_HASH]


def target_of(raw: object) -> str:
    return ' '.join(sorted(set(str(raw or '').lower().replace(',', ' ').split())))


def covers_of(message: dict) -> list[str]:
    if message.get('kind') == 'card':
        keys = [r.get('key') for r in message.get('cards') or [] if isinstance(r, dict)]
    else:
        keys = [(message.get('card') or {}).get('key')]
    return [k for k in keys if isinstance(k, str) and k]


def reason_of(answer: dict) -> str | None:
    given = answer.get('reason')
    if not isinstance(given, str):
        return None
    text = ''.join(ch for ch in ' '.join(given.split()) if ch.isprintable())[:REASON_MAX]
    return text or None


def base_id(route_id: str) -> str:
    return route_id[:-len(FIXED)] if route_id.endswith(FIXED) else route_id


def ordered(ids: Iterable[str]) -> list[str]:
    known = list(tags.all_tags())
    return sorted(set(ids), key=lambda t: (known.index(t) if t in known else len(known), t))


def teams_of(card: dict, route_tags: Iterable[str]) -> list[str]:
    mine = tags.ids(card)
    return [tags.label(t) for t in route_tags if t in mine]


def split(raw: object) -> list[str]:
    return [p.strip() for p in str(raw or '').split(',') if p.strip()]


def tag_id(term: str) -> str:
    return tags.term_of(term)


def number(card: dict) -> int | None:
    n = card.get('num')
    return n if isinstance(n, int) and not isinstance(n, bool) else None


def shown(card: dict) -> str:
    return f'#{number(card)}' if number(card) else str(card.get('key') or '')


def page_of(card: dict) -> str:
    url = str(card.get('url') or '')
    return url if url.startswith('https://') else ''


@dataclass(frozen=True)
class Route:
    id: str
    name: str
    plugin: str
    instance: str
    tags: frozenset[str]
    mentions: tuple[str, ...]
    link: str | None
    keys: tuple[str, ...] = ()
    min_sev: str = ''
    echo: str = ''

    @property
    def tagged(self) -> bool:
        return bool(self.tags) and not self.keys

    @property
    def business(self) -> bool:
        return self.tagged and not any(t in tags.TECHNICAL for t in self.tags)

    @property
    def title(self) -> str | None:
        return ', '.join(tags.label(t) for t in ordered(self.tags)) if self.tagged else None

    @property
    def label(self) -> str:
        return tags.label(next(iter(self.tags))) if len(self.tags) == 1 else self.name

    def hit(self, card: dict) -> bool:
        mine = tags.ids(card)
        key = str(card.get('key') or '')
        return any(t in mine for t in self.tags) or any(fnmatch.fnmatchcase(key, k) for k in self.keys)

    def takes(self, card: dict) -> bool:
        if card.get('sev') not in information.CARD_SEVS:
            return False
        if self.business and card.get(information.MARK) is True:
            return self.hit(card)
        return SEV_RANK.get(card.get('sev'), 0) >= SEV_RANK.get(self.min_sev, SEV_RANK[str(DEFAULTS['min-sev'])]) and self.hit(card)

    def due(self, card: dict, by_key: dict | None = None) -> bool:
        if card.get('status') != 'open' or card.get('muted') or card.get('triage') == 'handled' or grouped(card, by_key) or off_routes(card):
            return False
        if (self.business and not said(card)) or not self.takes(card):
            return False
        since = str(card.get('firstSeen') or '')
        return not any(ours(p, {self.instance}, self.plugin) and str(p.get('at') or '') >= since for p in card.get('teamsPosts') or [])

    def fixed_due(self, card: dict, now: float, by_key: dict | None = None) -> bool:
        said_it = card.get('business') or {}
        return (self.business and said_it.get('kind') == tags.INFO and bool(said(card)) and not card.get('muted') and not grouped(card, by_key) and not off_routes(card) and self.takes(card)
                and closed(card, now))


@dataclass(frozen=True)
class Parsed:
    route: Route | None
    problem: str | None
    unknown: tuple[str, ...]
    dropped: int


def route_of(plugin, item) -> Parsed:
    hook = plugin.outbound
    values = item.info().config
    link = None
    if hook.link_field:
        raw = hook.link_value(values)
        if not sendable(raw):
            return Parsed(None, msg('integrations.route_link'), (), 0)
        link = link_of(raw)
    elif hook.target_field:
        target = target_of(values.get(hook.target_field))
        if not target:
            return Parsed(None, msg('integrations.route_target'), (), 0)
        link = link_of(target)
    known = tags.all_tags()
    resolved = [(tag_id(t), tags.resolve(t, known)) for t in split(values.get(hook.tags_field))]
    unknown = tuple(dict.fromkeys(t for t, r in resolved if r is None))
    kept = frozenset(r for _, r in resolved if r is not None)
    keys = tuple(dict.fromkeys(split(values.get(hook.keys_field)))) if hook.keys_field else ()
    given = split(values.get(hook.mentions_field)) if hook.mentions_field else []
    mentions = tuple(dict.fromkeys(e.lower() for e in given if plain_email(e)))[:MENTION_MAX]
    dropped = sum(1 for e in given if not plain_email(e))
    if not kept and not keys:
        return Parsed(None, msg('integrations.route_empty'), unknown, dropped)
    sev = str(values.get(hook.sev_field) or '') if hook.sev_field else ''
    echo = str(values.get(ECHO_FIELD) or '')
    route = Route(f'{plugin.id}/{item.name}', item.name, plugin.id, item.name, kept, mentions, link, keys, sev if sev in SEV_RANK else '', echo if echo in ('on', 'off') else '')
    return Parsed(route, None, unknown, dropped)


def thread_of(card: dict) -> dict:
    summary = card.get('threadSummary') if isinstance(card.get('threadSummary'), dict) else {}
    bullets = [defused(str(b)) for b in summary.get('bullets') or [] if isinstance(b, str) and b.strip()]
    return {'threadSummary': {'bullets': bullets}} if bullets else {}


class Routes:
    def __init__(self, store, runtime, settings, clock: Callable[[], float] = time.time, attribution: Callable[[], dict | None] = lambda: None,
                 timeout: float = HOOK_TIMEOUT_S, base: Callable[[], str] | None = None, autostart: bool = False, only_new: bool = False):
        self.store = store
        self.runtime = runtime
        self.settings = settings
        self.base = base
        self.clock = clock
        self.attribution = attribution
        self.timeout = timeout
        self._bound = Bound('outbound')
        self._sent_lock = threading.Lock()
        self._sent_text: dict[tuple[str, str], str] = {}
        self._collect = threading.local()
        self._sent = threading.local()
        self.autostart = autostart
        self.echo: Echo | None = None
        self.echo_budget = ECHO_PASS_S
        self.holder = uuid.uuid4().hex[:8]
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self._queued: dict[str, tuple[dict[str, dict], dict[str, dict]]] = {}
        self._queued_at = 0.0
        self._running = False
        self._flying: dict[str, tuple[float, list[dict]]] = {}
        self.investigating: Callable[[], bool] = lambda: False
        self.awaiting: Callable[[dict, float], bool] = lambda card, now: False
        self.only_new = only_new
        self.check: Callable[[], Callable[[str], str | None]] = lambda: draft_problem

    def setting(self, plugin_id: str, key: str) -> object:
        default = DEFAULTS[key]
        try:
            value = self.runtime.setting(plugin_id, key)
        except KeyError:
            return default
        except Exception as e:
            log.warning('route setting %s of plug-in %s not read, using its default: %s', key, plugin_id, kind(e))
            return default
        if key == 'min-sev':
            return value if value in SEV_RANK else default
        if key == 'fixed-posts':
            return value if isinstance(value, bool) else default
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

    def floor(self, plugin_id: str, tagged: bool) -> str:
        value = str(self.setting(plugin_id, 'min-sev'))
        if not tagged:
            return value
        try:
            given = self.runtime.setting_given(plugin_id, 'min-sev')
        except Exception as e:
            log.warning('route setting min-sev of plug-in %s not read, using its default: %s', plugin_id, kind(e))
            given = False
        return value if given else TAG_FLOOR

    def routes(self) -> list[Route]:
        return [r if r.min_sev else dataclasses.replace(r, min_sev=self.floor(r.plugin, bool(r.tags))) for r in self.runtime.routes()]

    @property
    def enabled(self) -> bool:
        return bool(self.runtime.routes())

    def info(self) -> list[dict]:
        return [{'id': r.id, 'name': r.name, 'tags': ordered(r.tags), 'tagged': r.tagged, 'business': r.business, 'plugin': self.runtime.plugin_name(r.plugin)}
                for r in self.runtime.routes()]

    def echoing(self, route: Route) -> bool:
        return route.echo == 'on' or (route.echo != 'off' and getattr(self.settings, 'routes_slack_echo', False) is True)

    def marks(self, live: list[Route], now: float, cards: Iterable[dict] = ()) -> dict[str, float] | None:
        if not self.only_new:
            return None
        mark = epoch_iso(now - SINCE_SLACK_S)
        try:
            rows = self.store.route_since()
            for route in live:
                row = rows.get(route.id) or {}
                sig = signature(route)
                if row.get('sig') != sig or row.get('gone'):
                    self.store.route_since_set(route.id, sig, mark)
            ids = {r.id for r in live}
            for route_id, row in rows.items():
                if route_id not in ids and not row.get('gone'):
                    self.store.route_retry_done([route_id, route_id + FIXED])
                    self.store.route_since_gone(route_id)
            rows = self.store.route_since()
        except Exception as e:
            log.warning('the moments routes were set up were not read, so this pass routes only new pushes and held cards: %s', kind(e))
            return Unread()
        return {route_id: at for route_id, row in rows.items() if not row.get('gone') and (at := stamp_of(row.get('since'))) is not None}

    def fresh(self, since: dict[str, float] | None, route: Route, card: dict) -> bool:
        if since is None:
            return True
        if isinstance(since, Unread):
            return False
        if route.business and card.get(information.MARK) is True:
            return True
        pushed, begun = stamp_of(card.get('pushedAt')), since.get(route.id)
        return pushed is not None and begun is not None and pushed >= begun

    def holding(self, records: dict, route: Route, card: dict, now: float) -> bool:
        row = records.get((route.id, card['key'])) or {}
        return row.get('reason') == INVESTIGATING and self.young(row, now)

    def young(self, row: dict, now: float) -> bool:
        at = stamp_of(row.get('at'))
        return at is not None and at >= now - self.wait_s() - HELD_MARGIN_S

    def stopped(self, card: dict) -> bool:
        return card.get('status') == 'cleared' and not card.get('muted') and not card.get('expired') and card.get('triage') != 'handled'

    def wait_s(self) -> float:
        value = getattr(self.settings, 'routes_wait_minutes', WAIT_MINUTES)
        return 60.0 * (value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else WAIT_MINUTES)

    def at_once(self, card: dict) -> bool:
        floor = getattr(self.settings, 'slack_post_sev', '')
        return floor in SEV_RANK and SEV_RANK.get(card.get('sev'), -1) >= SEV_RANK[floor]

    def live(self) -> bool:
        try:
            return self.investigating() is True
        except Exception as e:
            log.warning('the investigator state was not read, so route posts do not wait for it: %s', kind(e))
            return False

    def ready(self, card: dict, now: float) -> bool:
        if self.at_once(card) or finished(card) or card.get('triage') == 'progress' or card.get('src') in own_findings() or not self.live():
            return True
        begun = stamp_of(card.get('pushedAt') or card.get('firstSeen'))
        return begun is None or now - begun >= self.wait_s()

    def finding(self, card: dict) -> str:
        if not finished(card):
            return ''
        try:
            check = self.check()
        except Exception as e:
            log.warning('the link rules for route findings could not be read: %s', kind(e))
            return ''
        body = summary_body(card, check) or {}
        return unlinked(unslacked('\n'.join(t for t in (str(body.get('headline') or '').strip(), str(body.get('text') or '').strip()) if t)))

    def inert(self, text: object) -> str:
        return esc(text).translate(SLACK_MARKS)

    def echo_entry(self, card: dict, route: Route, now: float, text: str = '') -> dict:
        mine = tags.ids(card)
        said_text = cut(outward(text.strip()), ECHO_TEXT_MAX) if text.strip() else ''
        return ({'id': route.id, 'route': route.name, 'plugin': self.runtime.plugin_name(route.plugin), 'tags': [t for t in ordered(route.tags) if t in mine], 'at': epoch_iso(now)}
                | ({'text': said_text} if said_text else {}))

    def quote(self, text: object) -> str:
        found = cut(str(text or '').strip(), ECHO_TEXT_MAX)
        return '\n'.join('> ' + self.inert(line) for line in found.splitlines() if line.strip())

    def echo_text(self, entries: list[dict]) -> str:
        items = []
        for e in sorted(entries, key=lambda e: str(e.get('id'))):
            named = [self.inert(t) for t in e.get('tags') or []]
            suffix = msg('routes.echo_tag' if len(named) == 1 else 'routes.echo_tags', tags=', '.join(named)) if named else ''
            items.append(msg('routes.echo_item', route=self.inert(e.get('route')), plugin=self.inert(e.get('plugin')), tags=suffix))
        quotes: dict[str, list[str]] = {}
        for e in sorted(entries, key=lambda e: str(e.get('id'))):
            if quoted := self.quote(e.get('text')):
                quotes.setdefault(quoted, []).append(self.inert(e.get('route')))
        covered = sum(len(names) for names in quotes.values()) == len(entries)
        blocks = [(msg('routes.echo_for', names=', '.join(names)) + '\n' if len(quotes) > 1 or not covered else '') + quoted for quoted, names in quotes.items()]
        return ENTITY_CUT.sub('\u2026', cut('\n'.join([msg('routes.echo_line', routes='; '.join(items))] + blocks), ECHO_LINE_MAX))

    def placed_text(self, card: dict, post: dict, text: str) -> str:
        host_key = str(post.get('threadOf') or '')
        if not host_key and not post.get('digest'):
            return text
        name = f"<{card_url(self._base(), card['key'], card.get('num'))}|{self.inert(parent_name(card)).replace('|', '\u01c0')}>"
        try:
            host = self.store.anomaly(host_key) if host_key else None
        except Exception as e:
            log.info('the card %s that holds the thread of %s was not read for the Slack echo: %s', host_key, card['key'], kind(e))
            host = None
        why = thread_why(card, host, host_key, post.get('threadWhy')) if host_key else ''
        return msg('routes.echo_placed', card=name, why=why, line=text) if why else msg('routes.echo_named', card=name, line=text)

    def _pend(self, sent: dict[str, list[str]], live: list[Route], now: float) -> None:
        try:
            self._pend_sent(sent, live, now)
        finally:
            with self._sent_lock:
                self._sent_text.clear()

    def _pend_sent(self, sent: dict[str, list[str]], live: list[Route], now: float) -> None:
        if self.echo is None or not sent:
            return
        known = {r.id: r for r in live}
        told: dict[str, list[Route]] = {}
        for route_id, keys in sent.items():
            route = known.get(route_id)
            if route is None or not self.echoing(route):
                continue
            for key in keys:
                told.setdefault(key, []).append(route)
        for key, group in told.items():
            try:
                card = self.store.anomaly(key)
                with self._sent_lock:
                    lines = {r.id: self._sent_text.get((r.id, key), '') for r in group}
                self.store.route_echo_pend(key, [self.echo_entry(card, r, now, lines[r.id]) for r in group])
            except Exception as e:
                log.warning('route post of %s not queued for the Slack echo: %s', key, kind(e))

    def nudge(self) -> None:
        if self.autostart:
            self.later([], self.clock())

    def _drain_echo(self, now: float) -> None:
        if self.echo is None:
            return
        try:
            keys = self.store.route_echo_keys()
        except Exception as e:
            log.warning('route echoes to Slack not read: %s', kind(e))
            return
        deadline = time.monotonic() + self.echo_budget
        for key in keys:
            if time.monotonic() >= deadline:
                break
            try:
                self._echo_one(key, now)
            except Exception as e:
                log.warning('route echo of %s to Slack skipped: %s', key, kind(e))

    def _expired(self, entry: dict, now: float, released: list[float]) -> bool:
        try:
            at = parse_iso(str(entry.get('at') or ''))
        except (TypeError, ValueError):
            return True
        return now - min((r for r in released if r >= at), default=at) > ECHO_TTL_S

    def _echo_failed(self, key: str, ids: list[str], e: BaseException, kind_: str = 'post') -> None:
        fails = self.store.route_echo_fail(key, self.clock(), kind_)
        log.warning('route echo of %s to Slack failed: %s', key, kind(e))
        if fails >= ECHO_TRIES and ids:
            self.store.route_echo_drop(key, ids, reset=True)
            log.info('route echo of %s for %s dropped after %d failed tries', key, ', '.join(ids), fails)
            return
        try:
            self.store.add_activity(ACTIVITY, 'server', msg('routes.echo_failed', tries=fails, limit=ECHO_TRIES), keys=[key])
        except Exception as err:
            log.warning('the failed Slack echo of %s was not recorded: %s', key, kind(err))

    def _echo_post(self, key: str, ids: list[str], now: float) -> dict | None:
        echo = self.echo
        if not self.store.route_echo_claim(key, self.holder, self.clock(), 2 * self.timeout):
            return None
        try:
            post = self.store.anomaly(key).get('slackPost') or {}
            if not (post.get('ts') and post.get('channel')):
                post = self._bound.call(('echo', key), lambda: echo.post(key), self.timeout)
        except TimedOut as e:
            self._echo_failed(key, ids, e)
            return None
        except Exception as e:
            self.store.route_echo_release(key, self.holder)
            self._echo_failed(key, ids, e)
            return None
        self.store.route_echo_release(key, self.holder)
        return post if isinstance(post, dict) and post.get('ts') and post.get('channel') else None

    def _echo_one(self, key: str, now: float) -> None:
        echo = self.echo
        card = self.store.anomaly(key)
        state = card.get('routeEcho') or {}
        entries = [p for p in state.get('pending') or [] if isinstance(p, dict) and p.get('id')]
        if entries and workhours.holds(card, now, self.settings):
            until = workhours.next_start(now, self.settings)
            if self.store.route_echo_held(key, until):
                workhours.note_held(self.store, key, until)
            return
        released = [float(r) for r in state.get('released') or [] if isinstance(r, (int, float))]
        if 'heldUntil' in state:
            self.store.route_echo_opened(key, now)
            released.append(now)
        stale = [p['id'] for p in entries if self._expired(p, now, released)]
        if stale:
            log.info('route echo of %s for %s was not told to Slack within a day', key, ', '.join(stale))
            self.store.route_echo_drop(key, stale)
            entries = [p for p in entries if p['id'] not in stale]
        if not entries:
            return
        ids = [p['id'] for p in entries]
        post = card.get('slackPost') or {}
        fails = int(state.get('fails') or 0)
        if fails and (state.get('failKind') == 'line' or not (post.get('ts') and post.get('channel'))) and self.clock() < float(state.get('failedAt') or 0) + min(ECHO_WAIT_S * 2 ** (fails - 1), ECHO_WAIT_MAX_S):
            return
        if not (post.get('ts') and post.get('channel')):
            if not echo.ready(card):
                return
            post = self._echo_post(key, ids, now)
            if post is None:
                return
        if not self._bound.free(('echo', key)):
            return
        fresh = self.store.route_echo_name(key, post['ts'], ids)
        if not fresh:
            return
        text = self.placed_text(card, post, self.echo_text(fresh))
        try:
            self._bound.call(('echo', key), lambda: echo.say(post, text), self.timeout)
        except Exception as e:
            self._echo_failed(key, [], e, 'line')

    def _base(self) -> str:
        return str((self.base() if self.base is not None else getattr(self.settings, 'base_url', '')) or '').rstrip('/')

    def _attribution(self) -> dict | None:
        try:
            line = self.attribution()
        except Exception as e:
            log.warning('the attribution line is left out of route posts: %s', kind(e))
            return None
        if not isinstance(line, dict) or not isinstance(line.get('text'), str) or not line['text'].strip():
            return None
        return {'text': line['text'], 'href': line['href'] if isinstance(line.get('href'), str) else ''}

    def _card(self, card: dict) -> dict:
        return {'key': card.get('key'), 'svc': defused(str(card.get('svc') or '')), 'ns': defused(str(card.get('ns') or '')), 'sev': card['sev'] if card.get('sev') in severity.LEVELS else severity.INFO, 'label': defused(str(card.get('label') or '')),
                'short': defused(str(card.get('short') or '')), 'number': number(card)} | ({'cameBack': came_back_line(card)} if came_back_line(card) else {}) | thread_of(card)

    def _message(self, kind_: str, title: str, card: dict, mention: Iterable[str], **extra) -> dict:
        base = self._base()
        out = {'kind': kind_, 'title': title, 'text': '', 'why': '', 'urgent': False, 'link': card_url(base, card['key'], number(card)), 'page': page_of(card),
               'chat': chat_url(base, card['key'], number(card)), 'mentions': list(mention), 'card': self._card(card), 'teams': [], 'kids': [], 'cards': [], 'more': 0,
               'board': f'{base}/#t=anoms', 'attribution': self._attribution()}
        return out | extra

    def business_message(self, card: dict, label: str, mention: Iterable[str], kids: Iterable[dict] = (), teams: Iterable[str] = ()) -> dict:
        base = self._base()
        given = card.get('business') or {}
        why = tags.clip(unlinked(str(given.get('why') or '')), WHY_LIMIT)
        info = given.get('kind') == tags.INFO
        why_line = [{'role': 'why', 'label': msg('routes.why'), 'text': why}] if why else []
        said_line = [{'role': 'info' if info else 'recommended', 'label': msg('routes.info' if info else 'routes.recommended'), 'text': unlinked(said(card))}]
        rows = [{'key': k.get('key'), 'text': unlinked(said(k)), 'page': page_of(k), 'number': number(k), 'link': card_url(base, k['key'], number(k)) if number(k) else ''} for k in list(kids)[:MAX_CARDS]]
        earlier = earlier_line(card)
        return self._message('info' if info else 'action', msg('routes.title', label=label), card, mention, text=unlinked(said(card)), why=why,
                             urgent=card.get('sev') == 'crit', teams=list(teams), kids=rows,
                             lines=([earlier] if earlier else []) + (said_line + why_line if info else why_line + said_line), **earlier_text(card))

    def cards_message(self, cards: list[dict], mention: Iterable[str], label: str | None) -> dict:
        base = self._base()
        shown = cards[:MAX_CARDS]
        rows = [self._card(a) | {'what': defused(tags.clip(a.get('what'), WHAT_LIMIT)), 'link': card_url(base, a['key'], number(a)), 'chat': chat_url(base, a['key'], number(a))}
                | ({'finding': found} if (found := self.finding(a)) else {}) for a in shown]
        title = msg('routes.title', label=label) if label else msg('routes.title_one') if len(cards) == 1 else msg('routes.title_many', count=len(cards))
        return self._message('card', title, shown[0], mention, text=rows[0]['what'], cards=rows, more=max(0, len(cards) - MAX_CARDS))

    def fixed_message(self, card: dict, label: str) -> dict:
        return self._message('fixed', msg('routes.title_fixed', label=label), card, (), text=unlinked(said(card)), **earlier_text(card))

    def _target(self, route: Route):
        plugin = next((p for p in self.runtime.active() if p.id == route.plugin and p.outbound is not None), None)
        found = next((i for i in self.runtime.instances_of(route.plugin) if i.name == route.instance), None) if plugin is not None else None
        return None if found is None else (plugin, found)

    def post(self, route: Route, message: dict) -> bool:
        return self.attempt(route, message) is None

    def attempt(self, route: Route, message: dict, covers: list[str] | None = None) -> str | None:
        target = self._target(route)
        if target is None:
            log.warning('route %s post skipped: %s', route.id, GONE)
            return GONE
        plugin, found = target
        self._sent.ref = None
        self._sent.covers = None
        ctx = self.runtime.context(plugin, found, self.clock())
        started = time.monotonic()
        try:
            answer = self._bound.call((route.plugin, route.instance), lambda: plugin.outbound.post(ctx, message), self.timeout)
        except TimedOut as e:
            if time.monotonic() - started < self.timeout:
                log.warning('route %s post failed: %s', route.id, BUSY)
                return BUSY
            return self._failed(route, kind(e))
        except Exception as e:
            return self._failed(route, kind(e))
        if isinstance(answer, dict) and answer.get('ok') is True:
            self._sent.ref = answer.get('ref')
            self._sent.covers = covers if covers is not None else covers_of(message)
            self._outcome(route, reason_of(answer))
            self._remember(route.id, message)
            return None
        status = answer.get('status') if isinstance(answer, dict) else None
        reason = (reason_of(answer) if isinstance(answer, dict) else None) or (f'HTTP {status}' if isinstance(status, int) and not isinstance(status, bool) and status > 0 else 'no usable answer')
        if isinstance(answer, dict) and answer.get('retry') is False:
            return self._failed(route, Final(reason))
        return self._failed(route, Waiting(reason) if isinstance(answer, dict) and answer.get('progress') is True else reason)

    def hook(self, route: Route, name: str, *args, within: float | None = None) -> dict:
        target = self._target(route)
        if target is None:
            return {'ok': False, 'status': 0, 'reason': GONE, 'retry': False}
        plugin, found = target
        call = getattr(plugin.outbound, name, None) or getattr(plugin.outbound.inbound, name, None)
        if call is None:
            return {'ok': False, 'status': 0, 'reason': GONE, 'retry': False}
        ctx = self.runtime.context(plugin, found, self.clock())
        started = time.monotonic()
        try:
            answer = self._bound.call((route.plugin, route.instance), lambda: call(ctx, *args), within or self.timeout)
        except TimedOut as e:
            return {'ok': False, 'status': 0, 'reason': BUSY if time.monotonic() - started < (within or self.timeout) else kind(e)}
        except Exception as e:
            return {'ok': False, 'status': 0, 'reason': kind(e)}
        return answer if isinstance(answer, dict) else {'ok': False, 'status': 0, 'reason': 'no usable answer'}

    def can_follow(self, route: Route) -> bool:
        target = self._target(route)
        return target is not None and target[0].outbound.update is not None and target[0].outbound.reply is not None

    def buttons_on(self, route: Route) -> bool:
        target = self._target(route)
        inbound = target[0].outbound.inbound if target is not None else None
        return inbound is not None and bool(inbound.listening(target[1].info().config))

    def card_mark(self, card: dict) -> str:
        n = number(card)
        return f'[#{n}]({card_url(self._base(), card["key"], n)})' if n else f'[{msg("routes.bot_card_word")}]({card_url(self._base(), card["key"], None)})'

    def redraw_message(self, route: Route, key: str, with_keys: list[str], line_of, buttons=None) -> dict | None:
        try:
            card = self.store.anomaly(key)
        except NotFound:
            return None
        if route.business:
            found = teams_of(card, route.tags)
            kids = self.kids(card, [])
            out = self.business_message(card, ', '.join(found) or route.label, route.mentions, kids, found) | {'quiet': True}
            out['status'] = line_of(card, True)
            for row in out['kids']:
                mine = next((k for k in kids if k.get('key') == row.get('key')), None)
                line = line_of(mine, False) if mine is not None else ''
                if line:
                    row['status'] = line
            return out | self._buttons(buttons, card)
        cards = []
        for k in dict.fromkeys(with_keys or [key]):
            try:
                cards.append(card if k == key else self.store.anomaly(k))
            except NotFound:
                continue
        label = (', '.join(teams_of(card, route.tags)) or route.label) if route.tagged else route.title
        out = self.cards_message(cards, route.mentions, label) | {'quiet': True}
        for row in out['cards']:
            mine = next((c for c in cards if c.get('key') == row.get('key')), None)
            line = line_of(mine, mine is card) if mine is not None else ''
            if line:
                row['status'] = line
        return out | (self._buttons(buttons, card) if len(dict.fromkeys(with_keys or [key])) == 1 and len(cards) == 1 else {})

    @staticmethod
    def _buttons(buttons, card: dict) -> dict:
        found = buttons(card) if buttons is not None else None
        return {'buttons': found} if found else {}

    def fixed_reply(self, route: Route, card: dict, message: dict) -> str | None:
        if not self.can_follow(route):
            return self.attempt(route, message)
        held = [p for p in self.store.teams_refs(card['key']) if p.get('route') == route.instance and not p.get('fixed') and card['key'] in (p.get('with') or [card['key']])]
        if not held:
            return self.attempt(route, message)
        text = msg('routes.bot_fixed_reply', text=message.get('text') or '', card=self.card_mark(card))
        if message.get('earlier'):
            text = f"{message['earlier']}\n\n{text}"
        answer = self.hook(route, 'reply', held[-1]['ref'], text)
        if answer.get('ok') is True:
            self._outcome(route, reason_of(answer))
            self._sent.ref = None
            self._sent.covers = None
            return None
        status = answer.get('status')
        reason = reason_of(answer) or (f'HTTP {status}' if isinstance(status, int) and not isinstance(status, bool) and status > 0 else 'no usable answer')
        if answer.get('retry') is False:
            return self._failed(route, Final(reason))
        return self._failed(route, reason)

    @contextlib.contextmanager
    def _collecting(self):
        self._collect.on = True
        try:
            yield
        finally:
            self._collect.on = False
            with self._sent_lock:
                self._sent_text.clear()

    def _remember(self, route_id: str, message: dict) -> None:
        found = sent_texts(message) if getattr(self._collect, 'on', False) else {}
        if found:
            with self._sent_lock:
                self._sent_text.update({(route_id, key): text for key, text in found.items()})

    def _copy_sent(self, source: str, key: str, targets: Iterable[str]) -> None:
        with self._sent_lock:
            text = self._sent_text.get((source, key))
            if text:
                self._sent_text.update({(target, key): text for target in targets})

    def _failed(self, route: Route, reason: str) -> str:
        log.warning('route %s post failed: %s', route.id, reason)
        self._outcome(route, str(reason))
        return reason

    def _outcome(self, route: Route, reason: str | None) -> None:
        try:
            self.store.route_outcome(route.id, reason, route.link, epoch_iso(self.clock()))
        except Exception as e:
            log.warning('the outcome of route %s was not recorded: %s', route.id, kind(e))

    def _records(self, now: float) -> dict[tuple[str, str], dict]:
        try:
            self.store.route_retries_before(epoch_iso(now - RETRY_KEEP_S))
            rows = self.store.route_retries()
        except Exception as e:
            log.warning('route retries not read: %s', kind(e))
            return {}
        return {(r['route'], r['key']): r for r in rows if isinstance(r, dict) and isinstance(r.get('route'), str) and isinstance(r.get('key'), str)}

    def _save(self, records: dict, row: dict) -> None:
        records[(row['route'], row['key'])] = row
        try:
            self.store.route_retry(row)
        except Exception as e:
            log.warning('the retry of route %s for %s was not recorded: %s', row['route'], row['key'], kind(e))

    @staticmethod
    def kept_mark(row: dict | None) -> dict:
        return {'earlier': True} if row and row.get('earlier') is True else {}

    def _missed(self, records: dict, route_id: str, link: str | None, key: str, reason: str, now: float) -> None:
        row = records.get((route_id, key))
        tries = (int(row.get('tries') or 0) if row and row.get('link') == link else 0) + 1
        gave_up = tries >= TRIES or isinstance(reason, Final)
        self._save(records, {'route': route_id, 'key': key, 'link': link, 'tries': tries, 'due': now + wait_after(tries), 'reason': str(reason), 'at': epoch_iso(now), 'gaveUp': gave_up} | self.kept_mark(row))
        if gave_up:
            log.warning('route %s gave up on %s after %d tries: %s', route_id, key, tries, reason)

    def _waits(self, records: dict, route_id: str, link: str | None, key: str, now: float, reason: str = BUSY, due: float | None = None, mark: dict | None = None) -> None:
        row = records.get((route_id, key))
        tries = int(row.get('tries') or 0) if row and row.get('link') == link else 0
        self._save(records, {'route': route_id, 'key': key, 'link': link, 'tries': tries, 'due': now if due is None else due, 'reason': reason, 'at': epoch_iso(now), 'gaveUp': False}
                   | self.kept_mark(row) | (mark or {}))

    def wait_for_work(self, records: dict, route_id: str, link: str | None, card: dict, now: float, stopped: bool = False) -> bool:
        if not workhours.holds(card, now, self.settings):
            return False
        until = workhours.next_start(now, self.settings)
        self._waits(records, route_id, link, card['key'], now, WORK_HOURS, until, {'stopped': True} if stopped else None)
        try:
            workhours.note_held(self.store, card['key'], until)
        except Exception as e:
            log.warning('the hold of route post %s outside work hours was not noted: %s', card['key'], kind(e))
        return True

    def resting(self, row: dict, now: float) -> bool:
        try:
            due = float(row.get('due') or 0)
        except (TypeError, ValueError):
            due = 0.0
        return due > now and (row.get('reason') != WORK_HOURS or workhours.on(self.settings))

    def kept_back(self, records: dict, route_id: str, link: str | None, card: dict, now: float) -> bool:
        row = records.get((route_id, card['key']))
        if row is not None and row.get('reason') == WORK_HOURS and row.get('link') == link:
            return self.resting(row, now) and workhours.holds(card, now, self.settings)
        return held(records, route_id, link, card['key'], now)

    def releasing(self, row: dict, link: str | None, now: float) -> bool:
        return row.get('reason') == WORK_HOURS and not (row.get('link') == link and self.resting(row, now))

    def allowed(self, records: dict, links: dict[str, str | None], limit: int, now: float) -> dict[str, set[str]]:
        found: dict[str, list[dict]] = {route_id: [] for route_id in links}
        for (route_id, _), row in records.items():
            if route_id in found and self.releasing(row, links[route_id], now):
                found[route_id].append(row)
        return {route_id: {r['key'] for r in sorted(rows, key=lambda r: (str(r.get('at') or ''), str(r.get('key'))))[:limit]} for route_id, rows in found.items()}

    def capped(self, allowed: dict[str, set[str]], route_id: str, link: str | None, row: dict, key: str, now: float) -> bool:
        return self.releasing(row, link, now) and key not in allowed.get(route_id, set())

    @staticmethod
    def carried(row: dict) -> bool:
        return row.get('reason') == WORK_HOURS and row.get('stopped') is True

    def _done(self, records: dict | None, route_ids: list[str], key: str) -> None:
        if records is not None and not any((r, key) in records for r in route_ids):
            return
        for r in route_ids:
            (records or {}).pop((r, key), None)
        try:
            self.store.route_retry_done(route_ids, key)
        except Exception as e:
            log.warning('the retry record of %s was not cleared: %s', key, kind(e))

    def _changed(self) -> None:
        try:
            self.store.teams_told()
        except Exception as e:
            log.warning('route posts were stored but the state rev was not moved: %s', kind(e))

    def gave_up(self) -> list[dict]:
        live = {r.id: r for r in self.runtime.routes()}
        try:
            rows = self.store.route_retries()
        except Exception as e:
            log.warning('route retries not read: %s', kind(e))
            return []
        out: dict[str, dict] = {}
        for row in rows:
            route = live.get(base_id(str(row.get('route') or '')))
            if route is None or not row.get('gaveUp') or row.get('link') != route.link:
                continue
            item = out.setdefault(route.id, {'id': route.id, 'plugin': self.runtime.plugin_name(route.plugin), 'route': route.name, 'count': 0, 'reason': '', 'tries': 0})
            item['count'] += 1
            item['tries'] = max(item['tries'], int(row.get('tries') or 0))
            item['reason'] = str(row.get('reason') or '')
        return list(out.values())

    def failure(self, plugin_id: str, instance: str) -> str | None:
        route_id = f'{plugin_id}/{instance}'
        route = next((r for r in self.runtime.routes() if r.id == route_id), None)
        if route is None:
            return None
        try:
            row = self.store.route_outcomes().get(route_id)
        except Exception as e:
            log.warning('the outcome of route %s was not read: %s', route_id, kind(e))
            return None
        if not row or not row.get('reason') or row.get('link') != route.link:
            return None
        return msg('routes.post_failed', route=instance, reason=row['reason'])

    def reset(self, plugin_id: str, instance: str, given_link: str | None = None) -> None:
        route_id = f'{plugin_id}/{instance}'
        if given_link is not None and not any(r.id == route_id and r.link == link_of(given_link) for r in self.runtime.routes()):
            return
        try:
            self.store.route_retry_again([route_id, route_id + FIXED])
            self.store.route_outcome_done(route_id)
        except Exception as e:
            log.warning('the retries of route %s were not cleared: %s', route_id, kind(e))

    def _stamp(self, route: Route, by: str, now: float, fixed: bool = False) -> dict:
        return {'route': route.instance, 'plugin': route.plugin, 'at': epoch_iso(now), 'by': by} | ({'fixed': True} if fixed else {})

    def noted(self, route: Route, cards: list[dict], by: str) -> list[str]:
        keys = [a['key'] for a in cards]
        self.store.add_activity(ACTIVITY, by, msg('integrations.route_posted', plugin=self.runtime.plugin_name(route.plugin), route=route.name, count=len(cards)), keys=keys)
        return keys

    def kids(self, card: dict, cards: list[dict]) -> list[dict]:
        try:
            found = self.store.children(card['key'])
        except Exception as e:
            log.warning('merged cards of %s not read for its route post: %s', card['key'], kind(e))
            found = [c for c in cards if c.get('parent') == card['key']]
        return [k for k in found if k.get('status') == 'open' and said(k)]

    def claim(self, card: dict, route: Route, post: dict) -> bool:
        try:
            return self.store.teams_claim(card['key'], route.instance, str(card.get('firstSeen') or ''), post, plugin=route.plugin, rev=False)
        except Exception as e:
            log.warning('route post of %s to %s not claimed: %s', card['key'], route.id, kind(e))
            return False

    def claim_since(self, card: dict, route: Route, since: str, post: dict) -> bool:
        try:
            return self.store.teams_claim(card['key'], route.instance, since, post, plugin=route.plugin, rev=False)
        except Exception as e:
            log.warning('route post of %s to %s not claimed: %s', card['key'], route.id, kind(e))
            return False

    def claim_push(self, card: dict, route: Route, post: dict) -> bool:
        if self.claim_since(card, route, str(card.get('pushedAt') or card.get('firstSeen') or ''), post):
            return True
        try:
            self.store.anomaly(card['key'])
        except NotFound:
            return True
        except Exception as e:
            log.warning('route post of %s to %s not claimed: %s', card['key'], route.id, kind(e))
        return False

    def last_ref(self) -> object:
        return getattr(self._sent, 'ref', None)

    def last_cover(self) -> list[str] | None:
        return getattr(self._sent, 'covers', None)

    def delivered(self, card: dict, post: dict, ref: object = None, covers: list[str] | None = None) -> None:
        if ref is not None and card.get('key') not in (covers or ()):
            ref, covers = None, None
        try:
            self.store.teams_delivered(card['key'], post) if ref is None else self.store.teams_delivered(card['key'], post, ref, covers)
        except Exception as e:
            log.warning('route post of %s not marked as delivered: %s', card['key'], kind(e))

    def unclaim(self, card: dict, post: dict) -> None:
        try:
            self.store.teams_unclaim(card['key'], post, rev=False)
        except Exception as e:
            log.warning('route claim of %s not taken back: %s', card['key'], kind(e))

    def claim_fixed(self, card: dict, route: Route, post: dict) -> bool:
        try:
            return self.store.teams_claim(card['key'], route.instance, str((self.told(card, {route.instance}, route.plugin) or {}).get('at') or ''), post, fixed=True,
                                          plugin=route.plugin, rev=False)
        except Exception as e:
            log.warning('route fixed post of %s to %s not claimed: %s', card['key'], route.id, kind(e))
            return False

    def past(self, card: dict) -> list[dict]:
        if not card.get('firstSeen'):
            return []
        try:
            return self.store.past_teams_posts(card['key'], str(card['firstSeen']))
        except Exception as e:
            log.warning('earlier route posts of %s not read: %s', card['key'], kind(e))
            return []

    def told(self, card: dict, names, plugin: str, folded: bool = True) -> dict | None:
        own = [p for p in card.get('teamsPosts') or [] if ours(p, names, plugin) and (folded or not p.get('into'))]
        found = own or [p for p in self.past(card) if folded or not (isinstance(p, dict) and p.get('into'))]
        return last_told(found, names, plugin)

    def closed_after_told(self, card: dict, route: Route) -> bool:
        told = self.told(card, {route.instance}, route.plugin)
        try:
            return told is not None and not told.get('into') and parse_iso(card['clearedAt']) > parse_iso(str(told.get('at') or ''))
        except (KeyError, TypeError, ValueError):
            return False

    def recent(self, group: list[Route], route: Route, card: dict, now: float, days: float) -> bool:
        if days <= 0:
            return False
        told = self.told(card, {r.instance for r in group if r.business == route.business}, route.plugin, folded=False)
        return told is not None and str(told.get('at') or '') >= epoch_iso(now - days * 86400)

    def crowd(self, host: str, pool: dict | None = None) -> int:
        counts = pool.setdefault('crowd', {}) if pool is not None else {}
        if host not in counts:
            try:
                counts[host] = len([c for c in self.store.open_naming(host) if incident.term_in(host, incident.source_text(c))])
            except Exception:
                counts[host] = None
        if counts[host] is None:
            raise LookupError('the open cards naming a host could not be counted')
        return counts[host]

    def pooled(self, pool: dict, now: float) -> list[dict]:
        if 'cards' not in pool:
            try:
                pool['cards'] = self.store.posted_since(epoch_iso(now - incident.WINDOW_S))
            except Exception as e:
                log.warning('earlier route posts not read for the one-post-per-incident check: %s', kind(e))
                pool['cards'] = []
        return pool['cards']

    def posts_of(self, route: Route, host: dict, now: float) -> list[dict]:
        since, upto = epoch_iso(now - incident.WINDOW_S), epoch_iso(now)
        posted = host.get('teamsPosts')
        return [p for p in posted if ours(p, {route.instance}, route.plugin) and not p.get('fixed') and not p.get('into') and p.get('ok') is True
                and since <= str(p.get('at') or '') <= upto] if isinstance(posted, list) else []

    def earlier(self, route: Route, card: dict, now: float, pool: dict) -> dict | None:
        for host in self.pooled(pool, now):
            if not isinstance(host, dict) or host.get('key') == card['key'] or host.get('status') != 'open' or host.get('muted'):
                continue
            posts = self.posts_of(route, host, now)
            if posts and not incident.urgent_after(card, posts[-1]) and incident.shares(card, host, lambda h: self.crowd(h, pool), incident.own_hosts(self._base())):
                return host
        return None

    def after_post(self, route: Route, card: dict, now: float, pool: dict) -> bool:
        for host in self.pooled(pool, now):
            if isinstance(host, dict) and host.get('key') != card['key'] and host.get('status') == 'open' and not host.get('muted'):
                posts = self.posts_of(route, host, now)
                if posts and not incident.urgent_after(card, posts[-1]):
                    return True
        return False

    def refolds(self, card: dict, now: float, pool: dict | None = None) -> bool:
        pool = {} if pool is None else pool
        try:
            return rerunnable(card) and any(r.business and r.due(card) and self.after_post(r, card, now, pool) for r in self.routes())
        except Exception as e:
            log.warning('a refired card was not checked against the earlier route posts: %s', kind(e))
            return False

    def pending(self, card: dict, now: float) -> bool:
        try:
            return self.awaiting(card, now) is True
        except Exception as e:
            log.warning('the investigator was not asked about a refired card, so it posts: %s', kind(e))
            return False

    def refiring(self, route: Route, card: dict, now: float, pool: dict) -> bool:
        begun = stamp_of(card.get('firstSeen'))
        return (self.live() and not self.at_once(card) and not finished(card) and rerunnable(card) and begun is not None and now - begun < self.wait_s()
                and self.after_post(route, card, now, pool) and self.pending(card, now))

    def awaits_sentence(self, card: dict, now: float) -> bool:
        if not tags.earlier_sentence(card) or card['business'].get('by') != tags.POD or not self.live():
            return False
        return now - stamp_of(card.get('firstSeen')) < self.wait_s() and self.pending(card, now)

    def fold(self, route: Route, card: dict, now: float, pool: dict, by: str) -> bool:
        host = self.earlier(route, card, now, pool) if route.business else None
        return host is not None and self.fold_into(route, card, host, now, by)

    def fold_into(self, route: Route, card: dict, host: dict, now: float, by: str) -> bool:
        try:
            claimed = self.store.teams_claim(card['key'], route.instance, str(card.get('firstSeen') or ''), self._stamp(route, by, now) | {'ok': True, 'into': host['key']},
                                             plugin=route.plugin, rev=False)
        except Exception as e:
            log.warning('route record of %s told with %s not kept, so it is posted: %s', card['key'], host['key'], kind(e))
            return False
        if not claimed:
            return False
        self.store.add_activity(ACTIVITY, by, msg('routes.also_affected', ref=shown(card), text=defused(tags.clip(said(card), 200)), into=shown(host), plugin=self.runtime.plugin_name(route.plugin),
                                                  route=route.name), keys=[host['key'], card['key']])
        self._changed()
        return True

    def same_pass(self, route: Route, card: dict, batch: list[dict], pool: dict | None = None) -> dict | None:
        own = incident.own_hosts(self._base())
        return next((x for x in batch if not incident.urgent_after(card, x) and incident.shares(card, x, lambda h: self.crowd(h, pool), own)), None)

    def shared(self, live: list[Route]) -> list[list[Route]]:
        groups: dict[tuple, list[Route]] = {}
        for route in live:
            if route.tagged:
                groups.setdefault((route.plugin, route.link or route.id), []).append(route)
        return list(groups.values())

    def together(self, group: list[Route], cards: list[dict], by: str, now: float, due, claim, fixed: bool) -> tuple[list[dict], dict[str, list[dict]], list[tuple[dict, dict, Route]]]:
        taken: dict[str, list[dict]] = {}
        claims = []
        for route in group:
            for a in cards:
                post = self._stamp(route, by, now, fixed) | ({} if fixed or not a.get('sev') else {'sev': a['sev']})
                if due(route, a) and claim(a, route, post):
                    taken.setdefault(route.id, []).append(a)
                    claims.append((a, post, route))
        seen, out = set(), []
        for a in cards:
            if a['key'] not in seen and any(a in mine for mine in taken.values()):
                seen.add(a['key'])
                out.append(a)
        return out, taken, claims

    def one_by_one(self, group: list[Route], cards: list[dict], taken: dict[str, list[dict]], claims: list[tuple[dict, dict, Route]], build, by: str, records: dict, now: float,
                   suffix: str = '') -> dict[str, list[str]]:
        posted = set()
        for a in cards:
            mine = [(card, post, r) for card, post, r in claims if card['key'] == a['key']]
            failed = self.fixed_reply(group[0], a, build(a)) if suffix == FIXED else self.attempt(group[0], build(a))
            ref, covers = self.last_ref(), self.last_cover()
            if failed is None:
                posted.add(a['key'])
                self._copy_sent(group[0].id, a['key'], [r.id + suffix for _, _, r in mine])
                self._done(records, [r.id + suffix for _, _, r in mine], a['key'])
                for card, post, _ in mine:
                    self.delivered(card, post, ref, covers)
                continue
            for card, post, r in mine:
                self.unclaim(card, post)
                if isinstance(failed, Waiting):
                    self._waits(records, r.id + suffix, r.link, a['key'], now, str(failed))
                elif failed not in NOT_TRIED:
                    self._missed(records, r.id + suffix, r.link, a['key'], failed, now)
        if posted:
            self._changed()
        out = {}
        for r in group:
            mine = [a for a in taken.get(r.id, []) if a['key'] in posted]
            if mine:
                out[r.id + suffix] = self.noted(r, mine, by)
        return out

    def tagged(self, cards: list[dict], by: str = 'server', now: float | None = None, live: list[Route] | None = None, records: dict | None = None,
               since: dict[str, float] | None = None) -> dict[str, list[str]]:
        now = self.clock() if now is None else now
        records = self._records(now) if records is None else records
        sent: dict[str, list[str]] = {}
        by_key = {c.get('key'): c for c in cards}
        live = self.routes() if live is None else live
        since = self.marks(live, now, cards) if since is None else since
        for group in self.shared(live):
            plugin = group[0].plugin
            floor = SEV_RANK[self.floor(plugin, True)]
            days = self.setting(plugin, 'repeat-days')
            label = ', '.join(dict.fromkeys(r.label for r in group))
            team_tags = ordered(t for r in group for t in r.tags)
            tech_tags = ordered(t for r in group if not r.business for t in r.tags)
            mention = tuple(dict.fromkeys(m for r in group for m in r.mentions))

            def loud(a: dict) -> bool:
                return SEV_RANK.get(a.get('sev'), 0) >= floor

            def named(a: dict, among: list[str]) -> str:
                return ', '.join(teams_of(a, among)) or label

            allowed = self.allowed(records, {r.id + suffix: r.link for r in group for suffix in ('', FIXED)}, workhours.RELEASE_PER_PASS, now)
            if self.setting(plugin, 'fixed-posts'):
                done, cleared, claims = self.together(group, cards, by, now, lambda r, a: loud(a) and r.fixed_due(a, now, by_key) and self.closed_after_told(a, r)
                                                      and not self.kept_back(records, r.id + FIXED, r.link, a, now)
                                                      and not self.capped(allowed, r.id + FIXED, r.link, records.get((r.id + FIXED, a['key'])) or {}, a['key'], now)
                                                      and not self.wait_for_work(records, r.id + FIXED, r.link, a, now), self.claim_fixed, True)
                sent.update(self.one_by_one(group, done, cleared, claims, lambda a: self.fixed_message(a, named(a, team_tags)), by, records, now, FIXED))
                for r in group:
                    for a in cards:
                        row = records.get((r.id + FIXED, a['key'])) or {}
                        if row.get('reason') == WORK_HOURS and not (loud(a) and r.fixed_due(a, now, by_key) and self.closed_after_told(a, r)):
                            self._done(records, [r.id + FIXED], a['key'])
            pool: dict = {}
            batch: dict[str, list[dict]] = {}
            deferred: list[tuple[Route, dict, dict]] = []

            def due_now(r: Route, a: dict) -> bool:
                kept = not r.business and self.holding(records, r, a, now)
                row = records.get((r.id, a['key'])) or {}
                retrying = bool(row) and not row.get('gaveUp') and row.get('reason') != INVESTIGATING
                awaited = r.business and bool(row) and not row.get('gaveUp') and row.get('reason') == INVESTIGATING
                sentence = r.business and row.get('earlier') is True and not row.get('gaveUp') and (row.get('reason') != INVESTIGATING or self.young(row, now))
                if (kept or sentence or self.carried(row)) and self.stopped(a):
                    return (loud(a) and r.due(a | {'status': 'open'}, by_key) and not self.recent(group, r, a, now, days) and not self.kept_back(records, r.id, r.link, a, now)
                            and not self.capped(allowed, r.id, r.link, row, a['key'], now) and not self.wait_for_work(records, r.id, r.link, a, now, True))
                if not (loud(a) and r.due(a, by_key) and (kept or retrying or awaited or self.fresh(since, r, a)) and not self.recent(group, r, a, now, days)
                        and not self.kept_back(records, r.id, r.link, a, now) and not self.capped(allowed, r.id, r.link, row, a['key'], now)):
                    return False
                if r.business:
                    if self.wait_for_work(records, r.id, r.link, a, now):
                        return False
                    if self.fold(r, a, now, pool, by):
                        return False
                    if self.refiring(r, a, now, pool):
                        self._waits(records, r.id, r.link, a['key'], now, INVESTIGATING)
                        return False
                    if self.awaits_sentence(a, now):
                        self._waits(records, r.id, r.link, a['key'], now, INVESTIGATING, mark={'earlier': True})
                        return False
                    first = self.same_pass(r, a, batch.get(r.id, []), pool)
                    if first is not None:
                        deferred.append((r, a, first))
                        return False
                    batch.setdefault(r.id, []).append(a)
                    return True
                if self.ready(a, now):
                    return not self.wait_for_work(records, r.id, r.link, a, now)
                if not kept and not retrying:
                    self._waits(records, r.id, r.link, a['key'], now, INVESTIGATING)
                return False

            due, taken, claims = self.together(group, cards, by, now, due_now, self.claim, False)
            for r in group:
                for a in cards:
                    row = records.get((r.id, a['key'])) or {}
                    if row.get('reason') == INVESTIGATING and (not self.young(row, now) or a.get('muted') or a.get('triage') == 'handled' or a.get('status') not in ('open', 'cleared') or a.get('expired')):
                        self._done(records, [r.id], a['key'])
                    elif row and row.get('reason') != INVESTIGATING and not row.get('gaveUp') and not r.due(a | {'status': 'open'} if (self.carried(row) or row.get('earlier') is True) and self.stopped(a) else a, by_key):
                        self._done(records, [r.id], a['key'])
            def build(plain: set[str]):
                return lambda a: (self.business_message(a, named(a, team_tags), mention, self.kids(a, cards), teams_of(a, team_tags)) if a['key'] in plain
                                  else self.cards_message([a], mention, named(a, tech_tags)))

            plain = {a['key'] for r in group if r.business for a in taken.get(r.id, [])}
            round_one = self.one_by_one(group, due, taken, claims, build(plain), by, records, now)
            sent.update(round_one)
            posted = {k for keys in round_one.values() for k in keys}
            redo = {(r.id, a['key']) for r, a, first in deferred if not (first['key'] in posted and self.fold_into(r, a, first, now, by))}
            if redo:
                more, taken2, claims2 = self.together(group, cards, by, now, lambda r, a: (r.id, a['key']) in redo, self.claim, False)
                plain2 = {a['key'] for r in group if r.business for a in taken2.get(r.id, [])}
                sent = joined(sent, self.one_by_one(group, more, taken2, claims2, build(plain2), by, records, now))
        return sent

    def push(self, items: list[dict], routes: list[Route] | None = None, by: str = 'server', now: float | None = None, live: list[Route] | None = None,
             records: dict | None = None, failed: dict[str, str] | None = None, since: dict[str, float] | None = None) -> dict[str, list[str]]:
        now = self.clock() if now is None else now
        sent = {}
        chosen = [r for r in (self.routes() if live is None else live) if not r.tagged] if routes is None else list(routes)
        if routes is None and records is None:
            records = self._records(now)
        since = (self.marks(self.routes() if live is None else live, now, items) if since is None else since) if routes is None else None
        since = None if isinstance(since, Unread) else since
        for route in chosen:
            refs = None
            cards = [a for a in items if not a.get('muted') and route.takes(a) and not self.kept_back(records, route.id, route.link, a, now)] if routes is None else list(items)
            if routes is None:
                cards = [a for a in cards if self.fresh(since, route, a)]
            if routes is None and not route.business:
                later = {a['key'] for a in cards if not self.ready(a, now)}
                for key in later:
                    self._waits(records, route.id, route.link, key, now, INVESTIGATING)
                cards = [a for a in cards if a['key'] not in later]
            if routes is None:
                cards = [a for a in cards if not self.wait_for_work(records, route.id, route.link, a, now)]
            if route.business:
                among = ordered(route.tags)
                answers, refs = [], {}
                for a in cards:
                    kids = self.kids(a, items)
                    answers.append((a, self.attempt(route, self.business_message(a, ', '.join(teams_of(a, among)) or route.label, route.mentions, kids, teams_of(a, among)),
                                                    [a['key']] + [k['key'] for k in kids if k.get('key')])))
                    refs[a['key']] = (self.last_ref(), self.last_cover())
                cards = [a for a, why in answers if why is None]
                missed = next((why for _, why in answers if why is not None), None)
            elif cards and routes is None:
                post = self._stamp(route, by, now)
                cards = [a for a in cards if self.claim_push(a, route, post)]
                missed = self.attempt(route, self.cards_message(cards, route.mentions, route.title)) if cards else None
                ref, covers = self.last_ref(), self.last_cover()
                for a in cards:
                    if missed is None:
                        self.delivered(a, post, ref, covers)
                    else:
                        self.unclaim(a, post)
                if missed is not None:
                    self._retry_later(records, route, cards, missed, now)
                    cards = []
                elif cards:
                    self._changed()
                    sent[route.id] = self.noted(route, cards, by)
                    for a in cards:
                        self._done(records, [route.id], a['key'])
                    cards = []
            elif cards:
                missed = self.attempt(route, self.cards_message(cards, route.mentions, route.title))
                if missed is not None:
                    self._retry_later(None, route, cards, missed, now)
                    cards = []
            else:
                missed = None
            if missed is not None and failed is not None:
                failed[route.id] = missed
            if cards:
                sent[route.id] = self._posted(route, cards, by, now, refs)
                for a in cards:
                    self._done(records if routes is None else None, [route.id], a['key'])
        return sent

    def _retry_later(self, records: dict | None, route: Route, cards: list[dict], failed: str, now: float) -> None:
        if records is None or failed == GONE:
            return
        for a in cards:
            if failed == BUSY or isinstance(failed, Waiting):
                self._waits(records, route.id, route.link, a['key'], now, str(failed))
            else:
                self._missed(records, route.id, route.link, a['key'], failed, now)

    def _posted(self, route: Route, cards: list[dict], by: str, now: float, refs: dict | None = None) -> list[str]:
        for a in cards:
            ref, covers = (self.last_ref(), self.last_cover()) if refs is None else refs.get(a['key'], (None, None))
            if ref is not None and a['key'] not in (covers or ()):
                ref, covers = None, None
            try:
                stamp = self._stamp(route, by, now) | {'ok': True}
                self.store.teams_posted(a['key'], stamp) if ref is None else self.store.teams_posted(a['key'], stamp, ref, covers)
            except Exception as e:
                log.warning('route post of %s not recorded on the card: %s', a['key'], kind(e))
        return self.noted(route, cards, by)

    def told_since(self, card: dict, route: Route, since: str) -> bool:
        return any(ours(p, {route.instance}, route.plugin) and not p.get('fixed') and str(p.get('at') or '') >= since for p in card.get('teamsPosts') or [])

    def _again(self, live: list[Route], by: str, now: float, records: dict, since: dict[str, float] | None = None) -> dict[str, list[str]]:
        known = {r.id: r for r in live if not r.tagged}
        waiting: dict[str, list[dict]] = {}
        allowed = self.allowed(records, {route_id: route.link for route_id, route in known.items()}, MAX_CARDS, now)
        for (route_id, key), row in list(records.items()):
            route = known.get(route_id)
            work = row.get('reason') == WORK_HOURS
            if route is None or (row.get('link') == route.link and (row.get('gaveUp') or (self.resting(row, now) and not work))):
                continue
            resting = work and row.get('link') == route.link and self.resting(row, now)
            if self.capped(allowed, route_id, route.link, row, key, now):
                continue
            try:
                card = self.store.anomaly(key)
            except NotFound as e:
                log.warning('route post of %s not tried again: %s', key, kind(e))
                self._done(records, [route_id], key)
                continue
            except Exception as e:
                log.warning('route post of %s not tried again: %s', key, kind(e))
                if getattr(e, 'status', None) == 404:
                    self._done(records, [route_id], key)
                continue
            if resting and workhours.holds(card, now, self.settings):
                continue
            waited = row.get('reason') == INVESTIGATING
            if waited and not self.young(row, now) and isinstance(since, Unread):
                continue
            stopped = (waited or self.carried(row)) and self.stopped(card)
            if ((card.get('status') != 'open' and not stopped) or card.get('muted') or card.get('triage') == 'handled' or grouped(card, None) or off_routes(card)
                    or not route.takes(card) or (waited and not self.young(row, now) and not self.fresh(since, route, card))
                    or self.told_since(card, route, str(row.get('at') or ''))):
                self._done(records, [route_id], key)
                continue
            if not stopped and not self.ready(card, now):
                continue
            if self.wait_for_work(records, route_id, route.link, card, now, stopped):
                continue
            post = self._stamp(route, by, now)
            if not self.claim_since(card, route, str(row.get('at') or ''), post):
                continue
            waiting.setdefault(route_id, []).append((card, post))
        sent = {}
        for route_id, claimed in waiting.items():
            route = known[route_id]
            cards = [card for card, _ in claimed]
            failed = self.attempt(route, self.cards_message(cards, route.mentions, route.title))
            ref, covers = self.last_ref(), self.last_cover()
            if failed is None:
                for card, post in claimed:
                    self.delivered(card, post, ref, covers)
                    self._done(records, [route_id], card['key'])
                self._changed()
                sent[route_id] = self.noted(route, cards, by)
                continue
            for card, post in claimed:
                self.unclaim(card, post)
            self._retry_later(records, route, cards, failed, now)
        return sent

    def deliver(self, changed: list[dict], now: float, pushed: list[dict] = (), by: str = 'server') -> int:
        sent = self._deliver(changed, now, pushed, by)
        self._drain_echo(now)
        return sent

    def _deliver(self, changed: list[dict], now: float, pushed: list[dict], by: str) -> int:
        try:
            with self._collecting():
                sent = self._deliver_cards(changed, now, pushed, by)
        except Exception as e:
            log.warning('route delivery skipped: %s', kind(e))
            return 0
        return sum(len(keys) for keys in sent.values())

    def _deliver_cards(self, changed: list[dict], now: float, pushed: list[dict], by: str) -> dict[str, list[str]]:
        live = self.routes()
        if not live:
            self.marks(live, now)
            return {}
        records = self._records(now)
        since = self.marks(live, now, list(changed) + list(pushed))
        sent = joined(self._again(live, by, now, records, since), self.push(list(pushed), by=by, now=now, live=live, records=records, since=since) if pushed else {},
                      self.tagged(list(changed) + self.held_rows(live, list(changed), records, now), by, now, live, records, since))
        self._pend(sent, live, now)
        return sent

    def release(self, now: float) -> int:
        try:
            live = self.routes()
            ids, keyed = {r.id for r in live}, {r.id for r in live if not r.tagged}
            if not any(self.serves(rid, row, ids) and (self.row_open(row, now) or (row.get('reason') == WORK_HOURS and rid in keyed)) for (rid, _), row in self._records(now).items()):
                return 0
        except Exception as e:
            log.warning('held route cards were not looked for: %s', kind(e))
            return 0
        if self.autostart:
            self.later([], now)
            return 0
        return self.deliver([], now)

    def row_open(self, row: dict, now: float) -> bool:
        if row.get('gaveUp'):
            return False
        if row.get('reason') == INVESTIGATING:
            return True
        if row.get('reason') == WORK_HOURS:
            return not self.resting(row, now)
        try:
            return float(row.get('due') or 0) <= now
        except (TypeError, ValueError):
            return False

    @staticmethod
    def serves(route_id: str, row: dict, ids: set[str]) -> bool:
        return route_id in ids or (row.get('reason') == WORK_HOURS and base_id(route_id) in ids)

    def held_rows(self, live: list[Route], changed: list[dict], records: dict, now: float) -> list[dict]:
        ids, seen, out = {r.id for r in live if r.tagged}, {a.get('key') for a in changed}, []
        for (route_id, key), row in list(records.items()):
            if not self.serves(route_id, row, ids) or key in seen or not self.row_open(row, now):
                continue
            try:
                out.append(self.store.anomaly(key))
            except NotFound:
                self._done(records, [route_id], key)
            except Exception as e:
                log.warning('a held route card %s was not read: %s', key, kind(e))
            seen.add(key)
        return out

    def later(self, changed: list[dict], now: float, pushed: list[dict] = (), by: str = 'server') -> None:
        if not self.autostart:
            self.deliver(list(changed), now, list(pushed), by)
            return
        with self._lock:
            cards, pushes = self._queued.setdefault(by, ({}, {}))
            for a in changed:
                cards[a['key']] = a
            for a in pushed:
                pushes[a['key']] = a
            self._queued_at = max(self._queued_at, now)
            start = not self._running
            self._running = True
        if start:
            threading.Thread(target=self._work, name=WORKER, daemon=True).start()

    def drain(self, timeout: float = 5.0) -> bool:
        with self._idle:
            return self._idle.wait_for(lambda: not self._running, timeout)

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._queued:
                    self._running = False
                    self._idle.notify_all()
                    return
                batches, now = self._queued, self._queued_at
                self._queued, self._queued_at = {}, 0.0
                self._flying = {by: (now, list(pushes.values())) for by, (_, pushes) in batches.items()}
            for by, (cards, pushes) in batches.items():
                with self._lock:
                    if by not in self._flying:
                        continue
                try:
                    self.deliver(list(cards.values()), now, list(pushes.values()), by)
                except Exception as e:
                    log.warning('route delivery failed: %s', kind(e))
                finally:
                    with self._lock:
                        self._flying.pop(by, None)

    def stop(self, timeout: float) -> int:
        drained = self.drain(timeout)
        with self._lock:
            queued, at = self._queued, self._queued_at
            self._queued, self._queued_at = {}, 0.0
            flying, self._flying = list(self._flying.values()), {}
            left = [(at, list(pushes.values())) for _, pushes in queued.values()] + ([] if drained else flying)
        left = [(now, pushes) for now, pushes in left if pushes]
        if not left:
            return 0
        try:
            live = [r for r in self.routes() if not r.tagged]
            records = self._records(self.clock())
            kept = 0
            for now, pushes in left:
                for route in live:
                    for a in pushes:
                        if a.get('muted') or not route.takes(a) or (route.id, a['key']) in records:
                            continue
                        self._waits(records, route.id, route.link, a['key'], now, STOPPED)
                        kept += 1
        except Exception as e:
            log.warning('route posts queued at shutdown were not kept for a retry: %s', kind(e))
            return 0
        if kept:
            log.warning('route posts not sent before shutdown were kept for a retry: %d', kept)
        return kept

    def send(self, key: str, route_id: str | None, by: str) -> dict:
        card = self.store.anomaly(key)
        live = self.routes()
        if route_id:
            chosen = next((r for r in live if r.id == route_id), None)
            if chosen is None:
                raise Refused(404, msg('integrations.route_unknown', route=route_id))
            if chosen.tagged and not chosen.hit(card):
                raise Refused(422, msg('integrations.route_untagged', tags=chosen.title))
            if chosen.business and not said(card):
                raise Refused(422, msg('integrations.route_unsaid', route=chosen.label))
            picked = [chosen]
        else:
            picked = [r for r in live if r.takes(card) and (not r.business or said(card))]
            if not picked:
                raise Refused(422, msg('integrations.route_none'))
        failed: dict[str, str] = {}
        with self._collecting():
            sent = self.push([card], picked, by, failed=failed)
            for route_id in sent:
                self._done(None, [route_id], key)
            self._pend(sent, picked, self.clock())
        if sent:
            self.nudge()
        if not sent:
            route = picked[0]
            raise Refused(502, msg('integrations.route_failed', plugin=self.runtime.plugin_name(route.plugin), reason=failed.get(route.id) or GONE))
        return {'ok': True, 'sent': sorted(sent)}
