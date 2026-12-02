import datetime as dt
import math
import re

from skopax import severity
from skopax.messages import ENGLISH, msg, speaking

SRC = 'maintenance'
SVC = 'maintenance'
KIND = 'maintenance'
KEY_HEAD = 'maintenance|'
MARK = 'maintenance'
JOINED = 'maintenanceId'
SEEN = 'maintenanceAt'
LIMIT_S = 12 * 3600
GRACE_S = 30 * 60
SUMMARY_MAX = 200
LINK_MAX = 500
WINDOWS_MAX = 20
AHEAD_S = 24 * 3600
LONG_S = 2 * 3600
FREEZE_S = 15 * 60
UNKNOWN = 'unknownSince'
SINCE = 'maintenanceSince'
JOIN_SEV = 'maintenanceSev'
MARKUP = re.compile(r'<[!@#][^<>]*>|<[^<>]*\|[^<>]*>|<https?:[^<>]*>')
ID_OK = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,63}')
LINK_OK = re.compile(r'https?://[^\s<>"\'|]+')
NO_SUMMARY = 'Planned maintenance'
LINK_LABEL = 'Planned maintenance notice'


def moment(value) -> float | None:
    if isinstance(value, dt.datetime):
        at = value if value.tzinfo is not None else value.replace(tzinfo=dt.timezone.utc)
    elif isinstance(value, str) and value.strip():
        try:
            at = dt.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
        if at.tzinfo is None:
            return None
    else:
        return None
    try:
        stamp = at.timestamp()
    except (OverflowError, OSError, ValueError):
        return None
    return stamp if math.isfinite(stamp) and stamp > 0 else None


def flat(text, limit: int) -> str:
    kept = ''.join(ch if ch.isprintable() else ' ' for ch in MARKUP.sub(' ', str(text or '')))
    return ' '.join(kept.split())[:limit].strip()


def one(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    ident = raw.get('id')
    if not isinstance(ident, str) or not ID_OK.fullmatch(ident):
        return None
    start, end = moment(raw.get('startsAt')), moment(raw.get('endsAt'))
    if start is None or end is None or end <= start:
        return None
    last = min(end, start + LIMIT_S)
    link = str(raw.get('permalink') or '').strip()
    return {'id': ident, 'start': start, 'end': last, 'until': last + GRACE_S, 'summary': flat(raw.get('summary'), SUMMARY_MAX) or NO_SUMMARY,
            'permalink': link if len(link) <= LINK_MAX and LINK_OK.fullmatch(link) else '', 'by': flat(raw.get('by'), 120)}


def windows_of(raw, now: float) -> list[dict] | None:
    if not isinstance(raw, (list, tuple)):
        return None
    found, seen = [], set()
    for entry in raw[:WINDOWS_MAX * 20]:
        one_window = one(entry)
        if one_window is None or one_window['id'] in seen or one_window['until'] < now or one_window['start'] > now + AHEAD_S:
            continue
        seen.add(one_window['id'])
        found.append(one_window)
    found.sort(key=lambda w: (0 if w['start'] <= now <= w['until'] else min(abs(w['start'] - now), abs(now - w['until'])), w['start'], w['id']))
    return found[:WINDOWS_MAX]


def parent_key(ident: str) -> str:
    return KEY_HEAD + ident


def is_parent(a) -> bool:
    return isinstance(a, dict) and a.get('src') == SRC and str(a.get('key') or '').startswith(KEY_HEAD)


def mark_of(w: dict) -> dict:
    return {'id': w['id'], 'summary': w['summary'], 'permalink': w['permalink'], 'by': w['by'], 'startsAt': dt.datetime.fromtimestamp(w['start'], dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'endsAt': dt.datetime.fromtimestamp(w['end'], dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'until': dt.datetime.fromtimestamp(w['until'], dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}


def links_of(mark: dict) -> list[dict]:
    link = str((mark or {}).get('permalink') or '')
    return [{'label': LINK_LABEL, 'url': link}] if link and LINK_OK.fullmatch(link) else []


def texts(summary: str, total: int, stopped: int) -> dict:
    with speaking(ENGLISH):
        count = msg('engine.maintenance.counts', total=total, stopped=stopped, firing=max(total - stopped, 0))
    return {'label': summary, 'what': f'{summary} ({count})', 'short': f'INFO {SVC} {summary} ({count})'}


def parent_card(w: dict, now_iso: str, total: int = 0, stopped: int = 0) -> dict:
    return {'key': parent_key(w['id']), 'src': SRC, 'sig': SRC, 'ns': '-', 'svc': SVC, 'sub': '', 'sev': severity.INFO, 'now': 0, 'd1': None, 'd7': None, 'unit': '', 'slack': 1,
            'status': 'open', 'firstSeen': now_iso, 'peak': 0, 'pushedAt': None, 'pushedSev': None, 'pushedPeak': None, 'note': None, 'noHealth': True, 'links': links_of(w), MARK: mark_of(w)} | texts(w['summary'], total, stopped)
