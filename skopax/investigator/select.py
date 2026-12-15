import logging
from collections.abc import Callable, Iterable

from skopax import information, severity
from skopax.engine import ALREADY_ACTIVE, BY_SYSTEM, SEV_RANK, draft_current, parse_iso
from skopax.store import BACK_AT

log = logging.getLogger('skopax.investigator.select')

ANNOUNCE_WINDOW_S = 6 * 3600
EVENT_WINDOW_S = 6 * 3600
CATCH_UP_S = 48 * 3600
RETRY_WAIT_S = 6 * 3600
OWN_FINDINGS = ('pagescan', 'nodes', 'slack-posts', 'browser')
ACCESS_KEY = ':access:'
REFIRE_COOLDOWN_S = 72 * 3600
FOLD_WINDOW_S = 3600
EVENTS = ('new', 'escalated', 'reopened')
MAX_FAILURES = 2
NOT_FAILURES = ('done', 'stopped', 'skipped', 'abandoned')
IDLE = ('skipped', 'abandoned')
SEVERITIES = severity.CARD_LEVELS
NO_SERVICE = (None, '', '-')
PLUGGED: list = [()]


def use_own_findings(extra: Iterable[str] | Callable[[], Iterable[str]]) -> None:
    PLUGGED[0] = extra


def own_findings() -> frozenset[str]:
    plugged = PLUGGED[0]
    try:
        extra = frozenset(plugged() if callable(plugged) else plugged)
    except Exception as e:
        log.warning('plug-in own findings not read, using the core ones (%s)', type(e).__name__)
        extra = frozenset()
    return frozenset(OWN_FINDINGS) | extra


def stamps(history: list[dict]) -> dict[str, str]:
    out = {}
    for e in history:
        if e.get('ev') in EVENTS and e.get('key') not in out:
            out[e['key']] = e['t']
    return out


def kinds(history: list[dict]) -> dict[str, str]:
    out = {}
    for e in history:
        if e.get('ev') in EVENTS and e.get('key') not in out:
            out[e['key']] = e['ev']
    return out


def occurrence(a: dict) -> tuple[str, str] | None:
    marks = [(a.get('firstSeen'), 'reopened', 0), (a.get(BACK_AT), 'reopened', 2)]
    if a.get('pushedSev') in SEV_RANK and a.get('pushedAt') and a['pushedAt'] > str(a.get('firstSeen') or ''):
        marks.append((a['pushedAt'], 'escalated', 1))
    try:
        parsed = [(parse_iso(at), rank, kind, at) for at, kind, rank in marks if at]
    except (ValueError, TypeError):
        log.warning('card %s has an unreadable time, skipped for event picking', a.get('key'))
        return None
    if not parsed:
        return None
    _, _, kind, at = max(parsed)
    return at, kind


def event_times(state: dict) -> dict[str, tuple[str, str]]:
    history = state.get('history') or []
    stamp, kind = stamps(history), kinds(history)
    out = {k: (t, kind[k]) for k, t in stamp.items()}
    for a in state.get('anomalies') or []:
        if isinstance(a, dict) and a.get('key') and a['key'] not in out and a.get('status') == 'open':
            own_event = occurrence(a)
            if own_event:
                out[a['key']] = own_event
    return out


def run_window(cooldown_s: float = REFIRE_COOLDOWN_S) -> float:
    return max(CATCH_UP_S, cooldown_s)


def cooling(a: dict, kind: str | None, runs: list[dict], now: float, cooldown_s: float = REFIRE_COOLDOWN_S) -> bool:
    if kind != 'reopened' or a.get('sev') == 'crit' or a.get('backAfterResolve'):
        return False
    done = [r['startedAt'] for r in runs if a['key'] in (r.get('keys') or []) and r.get('outcome') == 'done' and r.get('trigger') != 'slack' and r.get('startedAt')]
    return bool(done) and now - parse_iso(max(done)) < cooldown_s


def recent_run(a: dict, runs: list[dict], now: float) -> bool:
    return any(a['key'] in (r.get('keys') or []) and r.get('trigger') != 'slack' and r.get('startedAt') and now - parse_iso(r['startedAt']) < FOLD_WINDOW_S for r in runs)


def merged(a: dict, by_key: dict) -> bool:
    host = by_key.get(a.get('parent'))
    return bool(host and host is not a and information.is_card(host) and host.get('status') == 'open')


def underway(x: dict) -> bool:
    auto, draft = x.get('autoSend') or {}, draft_current(x)
    return bool(draft.get('text')) and not draft.get('notAutoSent') and bool(auto.get('at') or auto.get('claimedAt')) and not (auto.get('failedAt') and auto.get('claimedAt'))


def announced_twin(card: dict, cards: list[dict], now: float) -> dict | None:
    if card.get('svc') in NO_SERVICE:
        return None
    for x in cards:
        if x['key'] == card['key'] or x.get('status') != 'open' or x.get('svc') != card.get('svc'):
            continue
        at = (x.get('slackPost') or {}).get('at') or draft_current(x).get('at') if (x.get('slackPost') or {}).get('at') or underway(x) else None
        if at and now - parse_iso(at) < ANNOUNCE_WINDOW_S and SEV_RANK.get(x.get('sev'), 0) >= SEV_RANK.get(card.get('sev'), 0):
            return x
    return None


def announced(card: dict, cards: list[dict], now: float) -> dict | None:
    if (card.get('slackPost') or {}).get('at') or draft_current(card):
        return None
    twin = announced_twin(card, cards, now)
    return {'key': twin['key'], 'svc': card.get('svc'), 'posted': bool((twin.get('slackPost') or {}).get('ts'))} if twin else None


def failures(tried: list[dict]) -> list[dict]:
    return [r for r in tried if r.get('outcome') not in NOT_FAILURES]


def waiting(runs: list[dict], now: float, free: int, stop: int) -> bool:
    if len(runs) < free:
        return False
    last = max((r.get('startedAt') or '' for r in runs), default='')
    return len(runs) >= stop or not last or now - parse_iso(last) < RETRY_WAIT_S


def last_investigated(card: dict) -> float | None:
    note = card.get('note') if isinstance(card.get('note'), dict) else {}
    marks = [card.get('assessedAt')] + ([note.get('at')] if card.get('noteBy') == 'pod' else [])
    seen = []
    for at in marks:
        try:
            seen.append(parse_iso(str(at))) if at else None
        except (TypeError, ValueError):
            continue
    return max(seen) if seen else None


def refired(card: dict) -> bool:
    last = last_investigated(card)
    try:
        return last is not None and last < parse_iso(str(card['firstSeen']))
    except (KeyError, TypeError, ValueError):
        return False


def rerunnable(card: dict) -> bool:
    return refired(card) and not card.get('muted') and (not card.get('triage') or card.get('triagedBy') in (None, '') + BY_SYSTEM)


def claimable(card: dict) -> bool:
    return card.get('triage') in (None, '') or (card.get('triage') == 'dived' and card.get('triagedBy') in (None, '') + BY_SYSTEM)


def plan(state: dict, mode: str, runs: list[dict], now: float, limit: int, cooldown_s: float = REFIRE_COOLDOWN_S, since: float | None = None,
         fold: Callable[[dict], bool] | None = None) -> tuple[list[dict], frozenset[str]]:
    by_key = {a['key']: a for a in state.get('anomalies') or []}
    fresh, late = [], []
    events = event_times(state)
    own = own_findings()
    for key, (t, kind) in events.items():
        a = by_key.get(key)
        if not a or a.get('status') != 'open' or a.get('muted') or a.get('sev') not in SEVERITIES or merged(a, by_key) or a.get('src') in own or ACCESS_KEY in str(a.get('ranKey') or ''):
            continue
        age = now - parse_iso(t)
        catching = age > EVENT_WINDOW_S
        if a.get(ALREADY_ACTIVE) or age > CATCH_UP_S or (catching and (a.get('triage') or (since is not None and parse_iso(t) < since))):
            continue
        if mode == 'live' and a.get('triage') and not (fold is not None and rerunnable(a) and not recent_run(a, runs, now) and fold(a)):
            continue
        if mode == 'live' and not claimable(a):
            continue
        tried = [r for r in runs if key in (r.get('keys') or []) and (r.get('startedAt') or '') >= t and r.get('trigger') != 'slack']
        if any(r.get('outcome') == 'done' for r in tried):
            continue
        failed = failures(tried)
        if not catching and len(failed) >= MAX_FAILURES:
            continue
        idle = [r for r in tried if r.get('outcome') in IDLE]
        if catching and (waiting(failed, now, MAX_FAILURES, MAX_FAILURES + 1) or waiting(idle, now, MAX_FAILURES, 2 * MAX_FAILURES)):
            continue
        if cooling(a, kind, runs, now, cooldown_s) and not (mode == 'live' and not tried and not recent_run(a, runs, now) and fold is not None and rerunnable(a) and fold(a)):
            continue
        (late if catching else fresh).append((a, t))
    fresh.sort(key=lambda x: (-SEV_RANK[x[0]['sev']], x[0].get('firstSeen') or ''))
    late.sort(key=lambda x: (-SEV_RANK[x[0]['sev']], x[1]))
    picked = ([a for a, _ in fresh] + [a for a, _ in late])[:limit]
    return picked, frozenset(a['key'] for a, _ in late) & frozenset(a['key'] for a in picked)


def eligible(state: dict, mode: str, runs: list[dict], now: float, limit: int, cooldown_s: float = REFIRE_COOLDOWN_S, since: float | None = None) -> list[dict]:
    return plan(state, mode, runs, now, limit, cooldown_s, since)[0]
