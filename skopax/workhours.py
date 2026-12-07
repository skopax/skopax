import datetime as dt
import logging
import math
import socket
import time
import uuid
from collections.abc import Callable

from skopax import clock, tags
from skopax.actors import POD_BY, SYSTEM, is_token
from skopax.errkind import kind as error_kind
from skopax.messages import msg

log = logging.getLogger('skopax.workhours')

WEEK = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
WORK_DAYS = ('mon', 'tue', 'wed', 'thu', 'fri')
WORK_START = '09:00'
WORK_END = '18:00'
SERVER_ACTORS: frozenset[str] = frozenset({'server', SYSTEM, 'auto', 'pod', POD_BY, 'Claude', 'investigator', 'jira-links', 'upgrade', 'auto \u00b7 Claude draft',
                                           'auto \u00b7 release settled', 'server \u00b7 numbers', 'Claude (self-review)'})
CLOSING: frozenset[str] = frozenset({'auto-resolved', 'stopped', 'closing', 'resolved', 'cleared'})
KIND = 'notify'
WHO = 'server'
RELEASE_PER_PASS = 10
PASS_S = 60
SENT = 'sent'
GONE = 'gone'
LATER = 'later'
RETRY_FIRST_S = 120
RETRY_MAX_S = 3600
SEARCH_DAYS = 8
GAP_MINUTES = 24 * 60


def days_of(text) -> tuple[str, ...]:
    return tuple(dict.fromkeys(p for p in (part.strip().lower() for part in str(text or '').split(',')) if p))


def unknown_days(days) -> list[str]:
    return [d for d in days if d not in WEEK]


def loaded_days(text) -> tuple[str, ...]:
    days = tuple(d for d in days_of(text) if d in WEEK)
    return days or WORK_DAYS


def time_ok(text) -> bool:
    return tags.report_at_ok(text)


def minutes(text: str) -> int:
    hour, _, minute = text.partition(':')
    return int(hour) * 60 + int(minute)


def window(settings) -> tuple[int, int]:
    start, end = getattr(settings, 'work_start', WORK_START), getattr(settings, 'work_end', WORK_END)
    if not (time_ok(start) and time_ok(end)) or minutes(end) <= minutes(start):
        return minutes(WORK_START), minutes(WORK_END)
    return minutes(start), minutes(end)


def work_days(settings) -> tuple[str, ...]:
    days = tuple(d for d in getattr(settings, 'work_days', WORK_DAYS) or () if d in WEEK)
    return days or WORK_DAYS


def on(settings) -> bool:
    return getattr(settings, 'work_hours', False) is True


def open_now(now: float, settings) -> bool:
    if not on(settings):
        return True
    here = clock.local(now)
    if WEEK[here.weekday()] not in work_days(settings):
        return False
    start, end = window(settings)
    wall = here.hour * 60 + here.minute + here.second / 60 + here.microsecond / 60_000_000
    return start <= wall < end


def instant(day: dt.date, at_minute: int) -> float:
    zone = clock.zone()
    wall = dt.datetime(day.year, day.month, day.day) + dt.timedelta(minutes=at_minute)
    for step in range(GAP_MINUTES):
        tried = wall + dt.timedelta(minutes=step)
        t = tried.replace(tzinfo=zone).timestamp()
        if dt.datetime.fromtimestamp(t, zone).replace(tzinfo=None) == tried:
            return t
    return wall.replace(tzinfo=zone).timestamp()


def next_start(now: float, settings) -> float:
    if open_now(now, settings):
        return now
    today = clock.local(now).date()
    days = work_days(settings)
    start = window(settings)[0]
    for ahead in range(SEARCH_DAYS):
        day = today + dt.timedelta(days=ahead)
        if WEEK[day.weekday()] not in days:
            continue
        t = instant(day, start)
        if t > now:
            return t
    return now


def server(by: str | None) -> bool:
    return by in SERVER_ACTORS or is_token(by)


def holds(card: dict | None, now: float, settings, by: str | None = None, to: str | None = None) -> bool:
    if not on(settings) or card is None or card.get('sev') == 'crit':
        return False
    if by and to and by == to and not server(by):
        return False
    return not open_now(now, settings)


def drops(kind: str, card: dict | None, now: float, settings, by: str | None = None, to: str | None = None) -> bool:
    return kind in CLOSING and holds(card, now, settings, by, to)


def until_text(until: float) -> str:
    return f'{WEEKDAYS[clock.local(until).weekday()]} {clock.date(until)} {clock.label(until)}'


def note_held(store, key: str, until: float) -> None:
    store.add_activity(KIND, WHO, msg('workhours.held', time=until_text(until)), key=key, _id=f'workhours-held:{key}:{until:.0f}')


def retry_delay(fails: int) -> float:
    return min(RETRY_FIRST_S * 2 ** min(max(fails, 0), 16), RETRY_MAX_S)


class Held:
    def __init__(self, store, settings: Callable[[], object], owner: str | None = None, clock: Callable[[], float] = time.monotonic):
        self.store = store
        self.settings = settings
        self.owner = owner or f'{socket.gethostname()}:{uuid.uuid4().hex[:8]}'
        self.clock = clock
        self.sends: dict[str, Callable[[dict], str]] = {}
        self.seen: tuple[float, bool] | None = None

    def register(self, path: str, send: Callable[[dict], str]) -> None:
        self.sends[path] = send

    def enabled(self) -> bool:
        if not self.sends:
            return False
        if on(self.settings()):
            return True
        at = self.clock()
        if self.seen is None or at - self.seen[0] >= PASS_S:
            try:
                self.seen = (at, self.store.has_notices())
            except Exception as e:
                log.warning('held notifications were not looked up: %s', error_kind(e))
                self.seen = (at, True)
        return self.seen[1]

    def run_once(self, now: float) -> int:
        began = self.clock()
        sent = 0
        for path, send in list(self.sends.items()):
            for _ in range(RELEASE_PER_PASS):
                at = now + self.clock() - began
                settings = self.settings()
                if not open_now(at, settings):
                    break
                try:
                    claimed = self.store.claim_notices(path, at, self.owner, 1, upto=at if on(settings) else math.inf)
                except Exception as e:
                    log.warning('held notifications of %s were not read: %s', path, error_kind(e))
                    break
                if not claimed:
                    break
                sent += self.release(path, send, claimed[0], now, began)
        if sent:
            self.store.add_activity(KIND, WHO, msg('workhours.released_one' if sent == 1 else 'workhours.released', n=sent))
        return sent

    def release(self, path: str, send: Callable[[dict], str], row: dict, now: float, began: float) -> int:
        try:
            answer = send(row)
        except Exception as e:
            log.warning('a held %s notification for %s was not sent and is tried again later: %s', path, row.get('key'), error_kind(e))
            answer = LATER
        done = answer in (SENT, GONE)
        try:
            if not done:
                self.store.free_notice(row['_id'], self.owner, retry_at=now + self.clock() - began + retry_delay(int(row.get('fails') or 0)))
            elif not self.store.drop_notice(row['_id'], by=self.owner, rev=row.get('rev')):
                self.store.free_notice(row['_id'], self.owner, retry_at=now + PASS_S / 2, failed=False)
        except Exception as e:
            log.warning('a held %s notification for %s was not updated: %s', path, row.get('key'), error_kind(e))
        return 1 if answer == SENT else 0
