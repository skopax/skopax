import datetime as dt
import re
from zoneinfo import ZoneInfo

ITEM_MAX = 500
FAILED_KEEP = 100
LISTING_S = 8
JOB_HOURS = 24
GRACE_S = 300
LOOKBACK_DAYS = 8
COUNT_MAX = 1_000_000
NAME_LIMIT = 253
SCHEDULE_LIMIT = 100
REASON_LIMIT = 60
LIST_ARG_LIMIT = 200
DNS = re.compile(r'[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?')
REASON = re.compile(r'[A-Za-z0-9_.-]{1,60}')
STATUSES = ('failed', 'missed', 'ok', 'suspended')
STATUS_ORDER = {name: i for i, name in enumerate(STATUSES)}
CRON_KEYS = ('namespace', 'name', 'schedule', 'suspend', 'lastSchedule', 'lastSuccess', 'active', 'status')
JOB_KEYS = ('namespace', 'name', 'owner', 'started', 'completed', 'succeeded', 'failed', 'active', 'reason')
MACROS = {'@yearly': '0 0 1 1 *', '@annually': '0 0 1 1 *', '@monthly': '0 0 1 * *', '@weekly': '0 0 * * 0', '@daily': '0 0 * * *', '@midnight': '0 0 * * *', '@hourly': '0 * * * *'}
MONTH_NAMES = {name: i + 1 for i, name in enumerate(('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'))}
DAY_NAMES = {name: i for i, name in enumerate(('sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'))}
RANGES = ((0, 59, {}), (0, 23, {}), (1, 31, {}), (1, 12, MONTH_NAMES), (0, 7, DAY_NAMES))
MINUTE = dt.timedelta(minutes=1)


def moment(value: object) -> float | None:
    if not isinstance(value, str) or len(value) > 40:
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


def stamp(value: object) -> str | None:
    at = moment(value)
    if at is None:
        return None
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, min(value, COUNT_MAX))


def dns(value: object) -> str | None:
    return value if isinstance(value, str) and DNS.fullmatch(value) else None


def names(value: object) -> frozenset[str]:
    if not isinstance(value, str):
        return frozenset()
    return frozenset(part for part in (p.strip() for p in value[:LIST_ARG_LIMIT].split(',')) if DNS.fullmatch(part))


def list_problem(value: str) -> str | None:
    text = (value or '').strip()
    if not text:
        return None
    if len(text) > LIST_ARG_LIMIT:
        return f'at most {LIST_ARG_LIMIT} characters'
    if any(not DNS.fullmatch(part.strip()) for part in text.split(',')):
        return 'comma separated namespace names, such as shop,checkout'
    return None


def allowed(namespace: str, include: frozenset[str], skip: frozenset[str]) -> bool:
    return (not include or namespace in include) and namespace not in skip


def field_set(text: str, low: int, high: int, aliases: dict[str, int]) -> frozenset[int] | None:
    out: set[int] = set()
    for part in text.lower().split(','):
        base, _, step_text = part.partition('/')
        if step_text and not step_text.isdigit():
            return None
        step = int(step_text) if step_text else 1
        if step < 1:
            return None
        if base in ('*', '?'):
            start, end = low, high
        else:
            first, dash, last = base.partition('-')
            try:
                start = aliases[first] if first in aliases else int(first)
                end = (aliases[last] if last in aliases else int(last)) if dash else (high if step_text else start)
            except ValueError:
                return None
        if start < low or end > high or start > end:
            return None
        out.update(range(start, end + 1, step))
    return frozenset(out)


def parse(schedule: object) -> tuple | None:
    if not isinstance(schedule, str):
        return None
    text = MACROS.get(schedule.strip().lower(), schedule.strip())
    parts = text.split()
    if len(parts) != 5:
        return None
    sets = [field_set(part, *spec) for part, spec in zip(parts, RANGES)]
    if any(s is None for s in sets):
        return None
    minutes, hours, days, months, weekdays = sets
    weekdays = frozenset(d % 7 for d in weekdays)
    both = not (parts[2][0] in '*?' or parts[4][0] in '*?')
    return minutes, hours, days, months, weekdays, both


def day_matches(spec: tuple, at: dt.datetime) -> bool:
    _, _, days, _, weekdays, both = spec
    by_date, by_week = at.day in days, (at.weekday() + 1) % 7 in weekdays
    return (by_date or by_week) if both else (by_date and by_week)


def previous(spec: tuple, at: dt.datetime) -> dt.datetime | None:
    minutes, hours, _, months, _, _ = spec
    t = at.replace(second=0, microsecond=0)
    floor = t - dt.timedelta(days=LOOKBACK_DAYS)
    while t > floor:
        if t.month not in months:
            t = t.replace(day=1, hour=0, minute=0) - MINUTE
        elif not day_matches(spec, t):
            t = t.replace(hour=0, minute=0) - MINUTE
        elif t.hour not in hours:
            t = t.replace(minute=0) - MINUTE
        elif t.minute in minutes:
            return t
        else:
            t -= MINUTE
    return None


def zone(name: object) -> dt.tzinfo:
    if isinstance(name, str) and name:
        try:
            return ZoneInfo(name)
        except (ValueError, OSError, KeyError):
            return dt.timezone.utc
    return dt.timezone.utc


def due_at(schedule: object, tz_name: object, now: float) -> float | None:
    spec = parse(schedule)
    if spec is None:
        return None
    try:
        found = previous(spec, dt.datetime.fromtimestamp(now - GRACE_S - 1, zone(tz_name)))
        return None if found is None else found.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def cron_status(suspend: bool, active: int, last: float | None, success: float | None, created: float | None, schedule: object, tz_name: object, now: float) -> str:
    if suspend:
        return 'suspended'
    if active:
        return 'ok'
    if last is not None and (success is None or success < last):
        return 'failed'
    due = due_at(schedule, tz_name, now)
    reference = last if last is not None else created
    if due is not None and reference is not None and due > reference:
        return 'missed'
    return 'ok'


def cron_row(item: dict, include: frozenset[str], skip: frozenset[str], now: float) -> dict | None:
    meta, spec, st = item.get('metadata') or {}, item.get('spec') or {}, item.get('status') or {}
    namespace, name = dns(meta.get('namespace')), dns(meta.get('name'))
    if namespace is None or name is None or not allowed(namespace, include, skip):
        return None
    schedule = spec.get('schedule')
    schedule = schedule[:SCHEDULE_LIMIT] if isinstance(schedule, str) else ''
    suspend = spec.get('suspend') is True
    active = len(st.get('active') or []) if isinstance(st.get('active'), list) else 0
    last, success = moment(st.get('lastScheduleTime')), moment(st.get('lastSuccessfulTime'))
    return {'namespace': namespace, 'name': name, 'schedule': schedule, 'suspend': suspend, 'lastSchedule': stamp(st.get('lastScheduleTime')),
            'lastSuccess': stamp(st.get('lastSuccessfulTime')), 'active': min(active, COUNT_MAX),
            'status': cron_status(suspend, active, last, success, moment(meta.get('creationTimestamp')), schedule, spec.get('timeZone'), now)}


def failure_reason(st: dict) -> str | None:
    for c in st.get('conditions') or []:
        if isinstance(c, dict) and c.get('type') == 'Failed' and c.get('status') == 'True':
            reason = c.get('reason')
            return reason if isinstance(reason, str) and REASON.fullmatch(reason) else 'Failed'
    return None


def owner_cron(meta: dict) -> str | None:
    for ref in meta.get('ownerReferences') or []:
        if isinstance(ref, dict) and ref.get('kind') == 'CronJob':
            return dns(ref.get('name'))
    return None


def job_row(item: dict, include: frozenset[str], skip: frozenset[str], cutoff: float) -> dict | None:
    meta, st = item.get('metadata') or {}, item.get('status') or {}
    namespace, name = dns(meta.get('namespace')), dns(meta.get('name'))
    if namespace is None or name is None or not allowed(namespace, include, skip):
        return None
    started_at = st.get('startTime') or meta.get('creationTimestamp')
    started, done = moment(started_at), moment(st.get('completionTime'))
    newest = max(t for t in (started, done, 0.0) if t is not None)
    if newest < cutoff:
        return None
    return {'namespace': namespace, 'name': name, 'owner': owner_cron(meta), 'started': stamp(started_at), 'completed': stamp(st.get('completionTime')),
            'succeeded': count(st.get('succeeded')), 'failed': count(st.get('failed')), 'active': count(st.get('active')), 'reason': failure_reason(st)}


def failed(job: dict) -> bool:
    return bool(job.get('reason'))


def newest_first(job: dict) -> float:
    return -(moment(job.get('started')) or 0.0)


def capped(crons: list[dict], jobs: list[dict]) -> dict:
    crons = sorted(crons, key=lambda c: (STATUS_ORDER.get(c.get('status'), len(STATUSES)), c['namespace'], c['name']))
    jobs = sorted(jobs, key=lambda j: (not failed(j), newest_first(j), j['namespace'], j['name']))
    reserve = min(sum(1 for j in jobs if failed(j)), FAILED_KEEP)
    keep_crons = crons[:ITEM_MAX - reserve]
    keep_jobs = jobs[:ITEM_MAX - len(keep_crons)]
    return {'cronJobs': keep_crons, 'jobs': keep_jobs, 'capped': len(keep_crons) < len(crons) or len(keep_jobs) < len(jobs)}


def shape(cron_items: list, job_items: list, include: frozenset[str], skip: frozenset[str], now: float, more: bool = False, partial: bool = False) -> dict:
    cutoff = now - JOB_HOURS * 3600
    crons = [r for r in (cron_row(i, include, skip, now) for i in cron_items if isinstance(i, dict)) if r is not None]
    jobs = [r for r in (job_row(i, include, skip, cutoff) for i in job_items if isinstance(i, dict)) if r is not None]
    out = capped(crons, jobs)
    out['capped'] = out['capped'] or more
    out['partial'] = partial
    return out


def text_of(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def clean_cron(row: object) -> dict | None:
    if not isinstance(row, dict):
        return None
    namespace, name = dns(row.get('namespace')), dns(row.get('name'))
    status = row.get('status')
    if namespace is None or name is None or status not in STATUS_ORDER:
        return None
    return {'namespace': namespace, 'name': name, 'schedule': text_of(row.get('schedule'), SCHEDULE_LIMIT) or '', 'suspend': row.get('suspend') is True,
            'lastSchedule': stamp(row.get('lastSchedule')), 'lastSuccess': stamp(row.get('lastSuccess')), 'active': count(row.get('active')), 'status': status}


def clean_job(row: object) -> dict | None:
    if not isinstance(row, dict):
        return None
    namespace, name = dns(row.get('namespace')), dns(row.get('name'))
    if namespace is None or name is None:
        return None
    reason = row.get('reason')
    return {'namespace': namespace, 'name': name, 'owner': dns(row.get('owner')), 'started': stamp(row.get('started')), 'completed': stamp(row.get('completed')),
            'succeeded': count(row.get('succeeded')), 'failed': count(row.get('failed')), 'active': count(row.get('active')),
            'reason': reason if isinstance(reason, str) and REASON.fullmatch(reason) else None}


def bounded(answer: object) -> dict | None:
    if not isinstance(answer, dict) or not isinstance(answer.get('cronJobs'), list) or not isinstance(answer.get('jobs'), list):
        return None
    crons = [r for r in (clean_cron(i) for i in answer['cronJobs'][:ITEM_MAX]) if r is not None]
    jobs = [r for r in (clean_job(i) for i in answer['jobs'][:ITEM_MAX]) if r is not None]
    out = capped(crons, jobs)
    out['capped'] = out['capped'] or answer.get('capped') is True or len(answer['cronJobs']) > ITEM_MAX or len(answer['jobs']) > ITEM_MAX
    out['partial'] = answer.get('partial') is True
    return out
