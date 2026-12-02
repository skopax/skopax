import datetime as dt
import math
import re
from collections.abc import Callable, Mapping

from skopax import information, maintenance, severity
from skopax.store import draft_current

BURST_LOOKBACK_S = 2 * 3600
BURST_SPAN_S = 10 * 60
BURST_MAX_SPAN_S = 30 * 60
BURST_LONG_S = 60 * 60
BURST_MIN_CARDS = 5
BURST_MIN_SERVICES = 3
BURST_RELEASE_S = 15 * 60
BURST_CLEARED_SHARE = 0.8
SERVICES_KEPT = 200
SEV_RANK = severity.RANK
NO_SERVICE = (None, '', '-', '?')
PERSON_TRIAGE = ('progress', 'handled', 'investigating')
BURST_SOURCES = ('prom', 'logs', 'logflow', 'apm', 'alert', 'grafana', 'kube')
KEEP_MARKS = ('burst', 'burstIn', 'burstOut', 'burstVia', 'burstAt', 'burstSev')
LOOSE = object()


def epoch(s: object) -> float | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        return dt.datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
    except (ValueError, OverflowError):
        return None


def stamp(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def named_clusters(cards: list[dict], clusters: Mapping[str, tuple[str | None, ...]] | None) -> set[str]:
    names = {c for tup in (clusters or {}).values() for c in tup if isinstance(c, str) and c}
    return names | {a['cluster'] for a in cards if isinstance(a.get('cluster'), str) and a['cluster']}


def free(a: dict) -> bool:
    return bool(a.get('status') == 'open' and information.is_card(a) and not maintenance.is_parent(a) and not information.in_flight(a) and a.get('triage') not in PERSON_TRIAGE
                and not a.get('muted') and not a.get('parent') and not a.get('burst') and not draft_current(a) and not a.get('alreadyActive')
                and a.get('svc') not in NO_SERVICE and a.get('ns') not in NO_SERVICE and a.get('src') in BURST_SOURCES and a.get('burstOut') != a.get('firstSeen') and epoch(a.get('firstSeen')) is not None)


def stem_of(a: dict, ordinal: re.Pattern) -> str:
    return ordinal.sub('', a['svc'])


def where(a: dict, named: set[str]) -> object:
    cluster = a.get('cluster')
    if isinstance(cluster, str) and cluster:
        return cluster
    if len(named) > 1:
        return None
    return next(iter(named)) if named else LOOSE


def started(a: dict) -> float:
    return epoch(a['firstSeen']) or 0.0


def order(a: dict) -> tuple:
    return (-severity.RANK.get(a.get('sev'), 0), started(a), a['key'])


def windows(cards: list[dict], ordinal: re.Pattern) -> list[list[dict]]:
    rows = sorted(cards, key=lambda a: (started(a), a['key']))
    out = []
    floor = lo = 0
    for hi in range(len(rows)):
        lo = max(lo, floor)
        while started(rows[hi]) - started(rows[lo]) > BURST_SPAN_S:
            lo += 1
        inside = rows[lo:hi + 1]
        if len(inside) >= BURST_MIN_CARDS and len({stem_of(a, ordinal) for a in inside}) >= BURST_MIN_SERVICES:
            out.append(inside)
            floor = hi + 1
    return out


def attach(parent: dict, child: dict, burst_id: str, cards: list[dict], now: float) -> None:
    child['parent'] = parent['key']
    child['burstIn'] = burst_id
    child['burstAt'] = stamp(now)
    child['burstSev'] = child.get('sev')
    for x in cards:
        if x.get('parent') == child['key'] and x is not parent:
            x['parent'] = parent['key']
            x['burstVia'] = child['key']


def detach(child: dict, cards: list[dict], host: str, fresh: bool = True) -> None:
    for mark_ in ('parent', 'burstIn', 'burstAt', 'burstSev'):
        child.pop(mark_, None)
    for x in cards:
        if x.get('parent') == host and x.get('burstVia') == child['key']:
            x['parent'] = child['key']
            x.pop('burstVia', None)
    if fresh:
        child['pushedAt'] = child['pushedSev'] = child['pushedPeak'] = None


def release(child: dict, cards: list[dict], host: str, fresh: bool = True) -> None:
    detach(child, cards, host, fresh)
    child['burstOut'] = child.get('firstSeen')


def stems(rows: list[dict], ordinal: re.Pattern) -> list[str]:
    return sorted({stem_of(a, ordinal) for a in rows})[:SERVICES_KEPT]


def mark(burst_id: str, cluster: str | None, rows: list[dict], ordinal: re.Pattern) -> dict:
    starts = [started(a) for a in rows]
    return {'id': burst_id, 'cluster': cluster, 'services': stems(rows, ordinal), 'count': len(rows), 'start': stamp(min(starts)), 'end': stamp(max(starts))}


def refresh(cards: list[dict], ordinal: re.Pattern) -> None:
    for p in [a for a in cards if isinstance(a.get('burst'), dict) and a.get('status') == 'open']:
        burst = p['burst']
        rows = [p] + members_of(burst, cards, p['key'])
        burst['count'] = len(rows)
        burst['services'] = stems(rows, ordinal)
        burst['end'] = stamp(max(started(a) for a in rows))


def members_of(burst: dict, cards: list[dict], host: str) -> list[dict]:
    return [a for a in cards if a.get('parent') == host and a.get('burstIn') == burst.get('id') and a.get('key') != host]


def tidy(cards: list[dict]) -> list[tuple]:
    out = []
    for p in [a for a in cards if isinstance(a.get('burst'), dict) and a.get('status') != 'open']:
        burst = p.pop('burst')
        firing = sorted((a for a in members_of(burst, cards, p['key']) if a.get('status') == 'open'), key=lambda a: (started(a), a['key']))
        if not firing:
            for a in members_of(burst, cards, p['key']):
                a.pop('burstIn', None)
                a.pop('parent', None)
            continue
        lead = firing[0]
        lead['burst'] = burst
        detach(lead, cards, p['key'])
        for a in cards:
            if a.get('parent') == p['key'] and a is not lead and (a.get('burstIn') == burst.get('id') or a.get('burstVia')):
                a['parent'] = lead['key']
        out.append(('promoted', lead['key'], p['key']))
    marked = {a['burst'].get('id'): a['key'] for a in cards if isinstance(a.get('burst'), dict)}
    for a in cards:
        if a.get('burstIn') in marked and a.get('parent') != marked[a['burstIn']]:
            a.pop('burstIn')
            a['burstOut'] = a.get('firstSeen')
        elif a.get('burstIn') and a['burstIn'] not in marked:
            host = a.get('parent')
            if a.get('status') == 'open':
                release(a, cards, host)
                out.append(('released', a['key'], host or ''))
            else:
                a.pop('burstIn', None)
    for p in [a for a in cards if isinstance(a.get('burst'), dict) and a.get('parent')]:
        for a in members_of(p.pop('burst'), cards, p['key']):
            a.pop('burstIn', None)
    for p in [a for a in cards if isinstance(a.get('burst'), dict)]:
        for a in members_of(p['burst'], cards, p['key']):
            if a.get('status') == 'open' and information.in_flight(a):
                release(a, cards, p['key'], False)
                out.append(('taken', a['key'], p['key']))
    return out


def escape(a: dict, head: dict, now: float) -> str | None:
    at = epoch(a.get('burstAt'))
    if at is not None and started(a) > at:
        return 'reopened'
    if at is not None and now - at > BURST_LONG_S:
        return 'long'
    rank = SEV_RANK.get(a.get('sev'), 0)
    if rank > SEV_RANK.get(head.get('sev'), 0) or (a.get('burstSev') in SEV_RANK and rank > SEV_RANK[a['burstSev']]):
        return 'rose'
    return None


def recover(cards: list[dict], now: float, out: list[tuple]) -> None:
    for p in [a for a in cards if isinstance(a.get('burst'), dict) and a.get('status') == 'open']:
        burst = p['burst']
        for a in members_of(burst, cards, p['key']):
            why = escape(a, p, now) if a.get('status') == 'open' else None
            if why:
                release(a, cards, p['key'])
                out.append((why, a['key'], p['key']))
        mine = members_of(burst, cards, p['key'])
        live = [a for a in mine if a.get('status') == 'open']
        spare = max(1, len(mine) - math.ceil(len(mine) * BURST_CLEARED_SHARE - 1e-9))
        if live and len(live) <= spare:
            first = epoch(burst.get('recovered')) or now
            burst['recovered'] = stamp(first)
            if now - first >= BURST_RELEASE_S:
                for a in live:
                    release(a, cards, p['key'])
                    out.append(('recovered', a['key'], p['key']))
                live = []
        else:
            burst.pop('recovered', None)
        if not live:
            p.pop('burst', None)
            for a in members_of(burst, cards, p['key']):
                a.pop('burstIn', None)
                a.pop('parent', None)


def join(cards: list[dict], named: set[str], posted: Callable[[dict], bool], now: float, out: list[tuple]) -> None:
    for p in [a for a in cards if isinstance(a.get('burst'), dict) and a.get('status') == 'open']:
        burst = p['burst']
        begin, end = epoch(burst.get('start')), epoch(burst.get('end'))
        if begin is None or end is None:
            continue
        spot = burst['cluster'] if isinstance(burst.get('cluster'), str) and burst['cluster'] else LOOSE
        late = sorted((a for a in cards if free(a) and not posted(a) and where(a, named) == spot and begin <= started(a)), key=lambda a: (started(a), a['key']))
        for a in late:
            if SEV_RANK.get(a.get('sev'), 0) > SEV_RANK.get(p.get('sev'), 0):
                continue
            if started(a) - end > BURST_SPAN_S or started(a) - begin > BURST_MAX_SPAN_S:
                break
            end = max(end, started(a))
            attach(p, a, burst['id'], cards, now)
            out.append(('grouped', a['key'], p['key']))


def form(cards: list[dict], now: float, named: set[str], ordinal: re.Pattern, posted: Callable[[dict], bool], out: list[tuple]) -> bool:
    formed = False
    pool: dict[object, list[dict]] = {}
    for a in cards:
        if free(a) and now - started(a) <= BURST_LOOKBACK_S:
            spot = where(a, named)
            if spot is not None:
                pool.setdefault(spot, []).append(a)
    for spot, rows in pool.items():
        cluster = spot if isinstance(spot, str) else None
        for found in windows(rows, ordinal)[:1]:
            live = [a for a in found if free(a)]
            if not live:
                continue
            head = sorted(live, key=order)[0]
            kids = [a for a in live if a is not head and not posted(a)]
            if not kids:
                continue
            members = [head] + kids
            burst_id = f"{cluster or '-'}@{stamp(min(started(a) for a in members))}"
            head['burst'] = mark(burst_id, cluster, members, ordinal)
            out.append(('burst', head['key'], ''))
            for a in kids:
                attach(head, a, burst_id, cards, now)
                out.append(('grouped', a['key'], head['key']))
            formed = True
    return formed


def run(state: dict, now: float, ordinal: re.Pattern, posted: Callable[[dict], bool], clusters: Mapping[str, tuple[str | None, ...]] | None = None, first: bool = False) -> list[tuple]:
    cards = state.get('anomalies') or []
    out = tidy(cards)
    recover(cards, now, out)
    if not first:
        named = named_clusters(cards, clusters)
        join(cards, named, posted, now, out)
        while form(cards, now, named, ordinal, posted, out):
            join(cards, named, posted, now, out)
    refresh(cards, ordinal)
    return out
