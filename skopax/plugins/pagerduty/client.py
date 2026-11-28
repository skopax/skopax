import datetime as dt
import hashlib
import re
import threading
import urllib.parse
from collections.abc import Mapping
from typing import NamedTuple

from skopax.contract import HttpError, ReadError, Transport, Unreachable, call
from skopax.kit import flags, options
from skopax.redact import redact_secrets

NAME = 'PagerDuty'
CREDENTIAL = 'API key'
PERMISSION = 'read access'
REGIONS = {'us': ('https://api.pagerduty.com', 'https://events.pagerduty.com'), 'eu': ('https://api.eu.pagerduty.com', 'https://events.eu.pagerduty.com')}
DEFAULT_REGION = 'us'
ENQUEUE = '/v2/enqueue'
REST_ACCEPT = 'application/vnd.pagerduty+json;version=2'
READ_PATHS = (re.compile(r'/services'), re.compile(r'/services/[A-Za-z0-9]{3,24}'), re.compile(r'/escalation_policies/[A-Za-z0-9]{3,24}'), re.compile(r'/oncalls'), re.compile(r'/incidents'))
TIMEOUT_S = 2
EVENTS_TIMEOUT_S = 4
ANSWER_LIMIT = 1024 * 1024
TTL_S = 300
CACHE_MAX = 200
ENTRIES_MAX = 100
SERVICE_MAX = 100
NAME_LIMIT = 120
TITLE_LIMIT = 200
REASON_LIMIT = 200
SUMMARY_LIMIT = 1024
NAMES_MAX = 5
INCIDENTS_MAX = 10
ONCALLS_MAX = 100
HELD = '[held: the text reads like instructions to an AI]'
SERVICE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/:-]{0,99}')
PD_ID = re.compile(r'[A-Za-z0-9]{3,24}')
ROUTING_KEY = re.compile(r'[A-Za-z0-9]{20,64}')
KINDS = ('service', 'policy')
SEVERITIES = {'crit': 'critical', 'high': 'error', 'warn': 'warning', 'info': 'info'}
DEDUP_PREFIX = 'skopax-'
SOURCE_LIMIT = 255
CLIENT_NAME = 'Skopax'
LINK_TEXT = 'Open the card in Skopax'
MISS = object()


class Target(NamedTuple):
    kind: str
    id: str


class OnCallNow(NamedTuple):
    names: tuple[str, ...]
    until: str


class PagerDutyError(ReadError):
    def __init__(self, reason: str, code: int | None = None, cause: Exception | None = None):
        super().__init__(code if code is not None else 502, reason)
        self.reason = reason
        self.code = code
        self.cause = cause

    @property
    def denied(self) -> bool:
        return self.code in (401, 403)


def flat(text: object) -> str:
    return ' '.join(str(text if text is not None else '').split())


def masked(text: object, limit: int) -> str:
    return redact_secrets(flat(text))[:limit]


def clean(text: object, limit: int) -> str:
    shown = masked(text, limit)
    return HELD if shown and flags.scan('pagerduty', shown, skip=flags.REQUESTS) else shown


def target_of(raw: str) -> Target | None:
    text = str(raw or '').strip()
    kind, sep, rest = text.partition(':')
    if sep and kind.strip().lower() in KINDS:
        kind, text = kind.strip().lower(), rest.strip()
    else:
        kind = KINDS[0]
    return Target(kind, text) if PD_ID.fullmatch(text) else None


def targets_of(raw: object) -> tuple[dict[str, Target], list[str]]:
    found: dict[str, Target] = {}
    pairs, bad = options.pairs(raw)
    for name, value in pairs.items():
        target = target_of(value)
        if SERVICE_NAME.fullmatch(name) and target is not None and name.casefold() not in found:
            found[name.casefold()] = target
        else:
            bad.append(name)
    return found, bad


def keys_of(raw: object) -> tuple[dict[str, str], list[str]]:
    found: dict[str, str] = {}
    pairs, bad = options.pairs(raw)
    for name, value in pairs.items():
        if SERVICE_NAME.fullmatch(name) and ROUTING_KEY.fullmatch(value) and name.casefold() not in found:
            found[name.casefold()] = value
        else:
            bad.append(name)
    return found, bad


def route_for(config: Mapping[str, str], service: object) -> Target | None:
    name = str(service or '').strip().casefold()
    found, _ = targets_of(config.get('services'))
    return found.get(name) or (target_of(config.get('default-service') or '') if name else None)


def routing_key(config: Mapping[str, str], service: object) -> str | None:
    name = str(service or '').strip().casefold()
    mapped, _ = targets_of(config.get('services'))
    found, _ = keys_of(config.get('integration-keys'))
    return found.get(name) if name in mapped else None


def paging_allowed(config: Mapping[str, str]) -> bool:
    return str(config.get('allow-paging') or '').strip().lower() == 'true'


def dedup_key(card_key: str) -> str:
    return DEDUP_PREFIX + hashlib.sha256(str(card_key).encode()).hexdigest()[:40]


def severity_of(sev: object) -> str:
    return SEVERITIES.get(str(sev), 'warning')


def stamp(text: object) -> float | None:
    try:
        return dt.datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def iso(seconds: float) -> str:
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def rows_of(raw: object) -> list[dict]:
    return [r for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []


def level_one(rows: list[dict], now: float) -> OnCallNow:
    names: list[str] = []
    ends: list[float] = []
    for row in rows_of(rows):
        if row.get('escalation_level') != 1 or not isinstance(row.get('user'), dict):
            continue
        began, ended = stamp(row.get('start')), stamp(row.get('end'))
        if (began is not None and began > now) or (ended is not None and ended <= now):
            continue
        who = clean(row['user'].get('summary') or row['user'].get('name'), NAME_LIMIT)
        if who and who not in names:
            names.append(who)
        if ended is not None:
            ends.append(ended)
    return OnCallNow(tuple(sorted(names)[:NAMES_MAX]), iso(min(ends)) if ends else '')


class Cache:
    def __init__(self, ttl: float = TTL_S, size: int = CACHE_MAX):
        self.ttl = ttl
        self.size = size
        self._rows: dict[object, tuple[float, object]] = {}
        self._guard = threading.Lock()

    def get(self, key: object, now: float) -> object:
        with self._guard:
            held = self._rows.get(key)
            if held is None:
                return MISS
            if now - held[0] >= self.ttl or now < held[0]:
                del self._rows[key]
                return MISS
            return held[1]

    def put(self, key: object, value: object, now: float) -> None:
        with self._guard:
            self._rows[key] = (now, value)
            if len(self._rows) > self.size:
                for old in sorted(self._rows, key=lambda k: self._rows[k][0])[:len(self._rows) - self.size]:
                    del self._rows[old]

    def __len__(self) -> int:
        with self._guard:
            return len(self._rows)


class PagerDuty:
    def __init__(self, api_key: str, region: str, transport: Transport, ttl: float = TTL_S, timeout: float = TIMEOUT_S, events_timeout: float = EVENTS_TIMEOUT_S):
        self.key = api_key
        self.api, self.events = REGIONS.get(region) or REGIONS[DEFAULT_REGION]
        self.transport = transport
        self.timeout = timeout
        self.events_timeout = events_timeout
        self.cache = Cache(ttl)

    def get(self, path: str, params: list[tuple[str, str]] | None = None) -> dict:
        if not any(p.fullmatch(path) for p in READ_PATHS):
            raise ValueError(f'pagerduty: GET {path} is not on the read-only allowlist')
        url = self.api + path + ('?' + urllib.parse.urlencode(params) if params else '')
        head = {'Authorization': f'Token token={self.key}', 'Accept': REST_ACCEPT}
        try:
            got = call(self.transport, 'GET', url, head, timeout=self.timeout, limit=ANSWER_LIMIT).body
        except HttpError as e:
            raise PagerDutyError(f'GET {path} HTTP {e.code}', e.code, e) from None
        except Unreachable as e:
            raise PagerDutyError(f'GET {path} unreachable', cause=e) from None
        if not isinstance(got, dict):
            raise PagerDutyError(f'GET {path} answered without an object')
        return got

    def connect(self) -> int | None:
        got = self.get('/services', [('limit', '1'), ('total', 'true')])
        total = got.get('total')
        return total if isinstance(total, int) and not isinstance(total, bool) else None

    def exists(self, target: Target) -> bool:
        path = f'/services/{target.id}' if target.kind == 'service' else f'/escalation_policies/{target.id}'
        try:
            self.get(path)
        except PagerDutyError as e:
            if e.code == 404:
                return False
            raise
        return True

    def policy_of(self, target: Target, now: float) -> str:
        if target.kind == 'policy':
            return target.id
        held = self.cache.get(('policy', target.id), now)
        if isinstance(held, str):
            return held
        service = self.get(f'/services/{target.id}').get('service')
        policy = service.get('escalation_policy') if isinstance(service, dict) else None
        found = policy.get('id') if isinstance(policy, dict) else None
        if not isinstance(found, str) or not PD_ID.fullmatch(found):
            raise PagerDutyError(f'service {target.id} has no escalation policy')
        self.cache.put(('policy', target.id), found, now)
        return found

    def on_call(self, target: Target, now: float) -> OnCallNow:
        policy = self.policy_of(target, now)
        held = self.cache.get(('oncall', policy), now)
        if isinstance(held, OnCallNow) and not (held.until and (stamp(held.until) or 0) <= now):
            return held
        got = self.get('/oncalls', [('escalation_policy_ids[]', policy), ('limit', str(ONCALLS_MAX))])
        found = level_one(got.get('oncalls'), now)
        self.cache.put(('oncall', policy), found, now)
        return found

    def incidents(self, target: Target) -> list[dict]:
        got = self.get('/incidents', [('service_ids[]', target.id), ('statuses[]', 'triggered'), ('statuses[]', 'acknowledged'), ('sort_by', 'created_at:desc'),
                                      ('limit', str(INCIDENTS_MAX))])
        return rows_of(got.get('incidents'))[:INCIDENTS_MAX]

    def trigger(self, routing: str, body: dict) -> str:
        url = self.events + ENQUEUE
        try:
            reply = call(self.transport, 'POST', url, {}, body={'routing_key': routing} | body, timeout=self.events_timeout, limit=ANSWER_LIMIT)
        except HttpError as e:
            raise PagerDutyError(f'events HTTP {e.code}', e.code, e) from None
        except Unreachable as e:
            raise PagerDutyError('events unreachable', cause=e) from None
        got = reply.body if isinstance(reply.body, dict) else {}
        if got.get('status') != 'success':
            raise PagerDutyError('events: the answer did not say success', 502)
        return str(got.get('dedup_key') or body.get('dedup_key') or '')


def client_for(config: Mapping[str, str], transport: Transport, ttl: float = TTL_S) -> PagerDuty:
    region = str(config.get('region') or DEFAULT_REGION).strip().lower()
    return PagerDuty(config.get('api-key') or '', region if region in REGIONS else DEFAULT_REGION, transport, ttl)


def trigger_body(card: Mapping[str, object], link: str) -> dict:
    service = flat(card.get('svc'))
    label = flat(card.get('label'))
    summary = masked(f'{service}: {label}' if label else service, SUMMARY_LIMIT)
    body = {'event_action': 'trigger', 'dedup_key': dedup_key(str(card.get('key') or '')), 'client': CLIENT_NAME,
            'payload': {'summary': summary, 'source': masked(service, SOURCE_LIMIT) or CLIENT_NAME, 'severity': severity_of(card.get('sev')), 'component': masked(service, SOURCE_LIMIT)}}
    if link:
        body['links'] = [{'href': link, 'text': LINK_TEXT}]
    return body
