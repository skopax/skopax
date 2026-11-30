import datetime as dt
import logging
import time
from collections.abc import Callable

from skopax import clock, costalert, costs, messages, partmail
from skopax.errkind import kind as error_kind
from skopax.messages import msg
from skopax.slack import SlackDown, SlackError, esc, never_sent
from skopax.store import LEDGER_ROW_LIMIT, Store

log = logging.getLogger('skopax.weekdigest')

RUN = 'weekly-digest'
SLACK_RUN = 'weekly-digest-slack'
MAIL_WHAT = 'weekly digest'
PERIOD = 300
OFFSET = 195
SEND_HOUR = 10
WEEK_DAYS = 7
TOP_SOURCES = 5


def week_key(first: dt.date, run: str = RUN) -> str:
    year, week, _ = first.isocalendar()
    return f'{run}:{year}-W{week:02d}'


def covered(now: float) -> tuple[dt.date, dt.date] | None:
    local = clock.local(now)
    monday = local.date() - dt.timedelta(days=local.weekday())
    if now < dt.datetime(monday.year, monday.month, monday.day, SEND_HOUR, tzinfo=clock.zone()).timestamp():
        return None
    first = monday - dt.timedelta(days=WEEK_DAYS)
    return first, first + dt.timedelta(days=WEEK_DAYS - 1)


def day_text(day: dt.date, with_month: bool = True) -> str:
    return f'{day.day} {clock.MONTHS[day.month - 1]}' if with_month else str(day.day)


def costs_link(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/#t=costs/7d"


def label(prefix: str, name: str) -> str:
    key = f'{prefix}.{name}'
    return msg(key) if key in messages.MESSAGES else name


def week_summary(rows: list[dict], first: dt.date, last: dt.date) -> dict:
    found = [r for r in rows if first.isoformat() <= str(r.get('day') or '') <= last.isoformat()]
    return costs.summary(found, {}, last.isoformat(), WEEK_DAYS, 0.0, 0.0, False, True, False)


def change_of(total: float, before: float) -> str | None:
    if before <= 0:
        return None
    pct = round((total - before) * 100 / before)
    return f'{pct:+d}' if pct else '0'


def facts(this: dict, before: dict, held: int, first: dt.date, last: dt.date) -> dict:
    total, earlier = this['total']['usd'], before['total']['usd']
    span = {'first': day_text(first, first.month != last.month), 'last': day_text(last)}
    change = change_of(total, earlier)
    activity = [msg('mail.weekdigest.runs', runs=this['total']['runs'])]
    busiest = max(this['perBucket'], key=lambda b: b['total'], default=None)
    if busiest is not None and busiest['total'] > 0:
        activity.append(msg('mail.weekdigest.busiest', day=day_text(dt.date.fromisoformat(busiest['t'])), spent=f"{busiest['total']:.2f}"))
    spending = sorted((s for s in this['sources'] if s['usd']['total'] > 0), key=lambda s: -s['usd']['total'])[:TOP_SOURCES]
    guard = next((s for s in this['sources'] if s['source'] == 'guard'), {})
    categories = guard.get('categories') or {}
    objections = [msg('mail.weekdigest.checks', n=guard.get('calls', 0)), msg('mail.weekdigest.objections', n=sum(categories.values()))]
    objections += [msg('mail.weekdigest.category', label=label('mail.weekdigest.category', c), n=n) for c, n in categories.items()]
    objections.append(msg('mail.weekdigest.held', n=held))
    return {
        'title': msg('mail.weekdigest.title', **span),
        'intro': ' '.join([msg('mail.weekdigest.spend', spent=f'{total:.2f}')] + ([msg('mail.weekdigest.change', change=change)] if change is not None else [])),
        'activity': activity,
        'sources': [msg('mail.weekdigest.line', label=label('mail.weekdigest.source', s['source']), spent=f"{s['usd']['total']:.2f}") for s in spending],
        'guard': objections,
    }


def build_mail(this: dict, before: dict, held: int, first: dt.date, last: dt.date, base_url: str) -> tuple[str, str, str]:
    found = facts(this, before, held, first, last)
    sections = [partmail.Section(esc(msg('mail.weekdigest.h.activity')), rows=tuple(partmail.Row(t) for t in found['activity']))]
    if found['sources']:
        sections.append(partmail.Section(esc(msg('mail.weekdigest.h.sources')), rows=tuple(partmail.Row(t) for t in found['sources'])))
    sections.append(partmail.Section(esc(msg('mail.weekdigest.h.guard')), rows=tuple(partmail.Row(t) for t in found['guard'])))
    return partmail.compose(partmail.product_subject(found['title']), msg('mail.weekdigest.head'), found['title'], sections, intro=found['intro'], board=costs_link(base_url) if base_url else None,
                            why=msg('mail.weekdigest.why'), board_label=msg('mail.weekdigest.open'))


def build_slack(this: dict, before: dict, held: int, first: dt.date, last: dt.date, base_url: str) -> dict:
    found = facts(this, before, held, first, last)
    lines = [esc(found['title']), esc(found['intro']), '', esc(msg('mail.weekdigest.h.activity'))] + [f'- {esc(t)}' for t in found['activity']]
    if found['sources']:
        lines += ['', esc(msg('mail.weekdigest.h.sources'))] + [f'- {esc(t)}' for t in found['sources']]
    lines += ['', esc(msg('mail.weekdigest.h.guard'))] + [f'- {esc(t)}' for t in found['guard']]
    link = costs_link(base_url) if base_url else ''
    if link and costalert.slack_safe(link):
        lines += ['', msg('costalert.link', link=esc(link))]
    return {'text': '\n'.join(lines)}


class WeekDigest:
    def __init__(self, store: Store, on: Callable[[], bool], base_url: str, mail: partmail.PartMail, admins: Callable[[], list[str]] = list, clock: Callable[[], float] = time.time,
                 slack=None, on_slack: Callable[[], bool] = lambda: False, autosend: Callable[[], bool] = lambda: False):
        self.store = store
        self.on = on
        self.base_url = base_url
        self.mail = mail
        self.admins = admins
        self.clock = clock
        self.slack = slack
        self.on_slack = on_slack
        self.autosend = autosend

    @property
    def mailing(self) -> bool:
        return bool(self.on() and self.mail.ready())

    @property
    def posting(self) -> bool:
        return bool(self.slack is not None and self.slack.enabled and self.on_slack() and self.autosend())

    @property
    def scheduled(self) -> bool:
        return self.mailing or self.posting

    def run_once(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        sent = 0
        try:
            sent = self._mail(now)
        except Exception as e:
            log.warning('weekly digest stopped: %s', error_kind(e))
        try:
            self._post(now)
        except Exception as e:
            log.warning('weekly digest post to Slack stopped: %s', error_kind(e))
        return sent

    def _mail(self, now: float) -> int:
        sender = self.mail.sender() if self.on() else None
        week = covered(now) if sender is not None else None
        if sender is None or week is None:
            return 0
        first, last = week
        key = week_key(first)
        if not self.store.claim_run(key):
            return 0
        try:
            to = self.admins()
            built = self._build(first, last, build_mail) if to else None
        except Exception as e:
            self.store.drop_run(key)
            log.warning('weekly digest not built, tried again on the next pass: %s', error_kind(e))
            return 0
        if built is None:
            log.info('weekly digest: no active admin has a mail address, nothing mailed')
            return 0
        sent = self.mail.send(sender, [(address, built) for address in to], MAIL_WHAT)
        self.store.add_activity('mail', 'server', f'Weekly digest mailed \u00b7 {sent} of {len(to)} admin{"" if len(to) == 1 else "s"}')
        log.info('weekly digest mailed to %d of %d admins', sent, len(to))
        return sent

    def _post(self, now: float) -> dict | None:
        week = covered(now) if self.posting else None
        if week is None:
            return None
        first, last = week
        key = week_key(first, SLACK_RUN)
        if not self.store.claim_run(key):
            return None
        try:
            built = self._build(first, last, build_slack)
        except Exception as e:
            self.store.drop_run(key)
            log.warning('weekly digest not built for Slack, tried again on the next pass: %s', error_kind(e))
            return None
        try:
            sent = self.slack.post(built)
        except SlackDown as e:
            if never_sent(e):
                self.store.drop_run(key)
                log.warning('weekly digest: the post did not reach Slack, it is tried again on the next pass this week (%s)', error_kind(e))
            else:
                log.warning('weekly digest: Slack did not answer the post, so it may have gone out; it is not sent again this week (%s)', error_kind(e))
            return None
        except SlackError as e:
            log.warning('weekly digest not posted this week: Slack refused it (%s)', e.code or error_kind(e))
            return None
        except Exception as e:
            log.warning('weekly digest not posted this week: %s', error_kind(e))
            return None
        self.store.add_activity('slack', 'server', 'Weekly digest posted')
        log.info('weekly digest posted to Slack')
        return sent

    def _build(self, first: dt.date, last: dt.date, make: Callable):
        before = first - dt.timedelta(days=WEEK_DAYS)
        rows = self.store.ledger_between(before.isoformat(), last.isoformat())
        if len(rows) >= LEDGER_ROW_LIMIT:
            log.warning('weekly digest: the ledger read hit its %d row cap, so the numbers may be low', LEDGER_ROW_LIMIT)
        return make(week_summary(rows, first, last), week_summary(rows, before, first - dt.timedelta(days=1)), self.store.count_held(), first, last, self.base_url)
