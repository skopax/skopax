import logging
import time
from collections.abc import Callable

from skopax import clock, partmail
from skopax.errkind import kind as error_kind
from skopax.mail import address_ok
from skopax.messages import msg
from skopax.slack import LINK_URL_LIMIT, SlackDown, SlackError, esc, never_sent
from skopax.store import Store

log = logging.getLogger('skopax.costalert')

RUN = 'cost-alert'
MAIL_RUN = 'cost-alert-mail'
MAIL_WHAT = 'cost alert'
SCHEMES = ('https://', 'http://')
UNSAFE = ' |<>'
PERIOD = 300
OFFSET = 135


def costs_link(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/#t=costs"


def share_of(spent: float, limit: float) -> int:
    return int(spent * 100 // limit) if limit > 0 else 0


def slack_safe(link: str) -> bool:
    return link.startswith(SCHEMES) and len(link) <= LINK_URL_LIMIT and link.isprintable() and not any(c in link for c in UNSAFE)


def build(spent: float, limit: float, base_url: str) -> dict:
    lines = [msg('costalert.spend', spent=f'{spent:.2f}', limit=f'{limit:.2f}', share=share_of(spent, limit)), msg('costalert.stop')]
    link = costs_link(base_url) if base_url else ''
    if link and slack_safe(link):
        lines.append(msg('costalert.link', link=esc(link)))
    return {'text': '\n'.join(lines)}


def build_mail(spent: float, limit: float, base_url: str, now: float) -> tuple[str, str, str]:
    share = share_of(spent, limit)
    title = msg('mail.costalert.subject', share=share)
    intro = ' '.join([msg('costalert.spend', spent=f'{spent:.2f}', limit=f'{limit:.2f}', share=share), msg('costalert.stop')])
    link = costs_link(base_url) if base_url else None
    return partmail.compose(partmail.product_subject(title), msg('mail.costalert.head', date=clock.date(now, hm=False)), title, [], intro=intro, board=link,
                            why=msg('mail.costalert.why'), board_label=msg('mail.costalert.open'))


def admin_addresses(people: list[dict | None]) -> list[str]:
    found: dict[str, None] = {}
    for u in people:
        if not isinstance(u, dict) or u.get('role') != 'admin' or u.get('disabled'):
            continue
        email = str(u.get('email') or '').strip().lower()
        if address_ok(email):
            found[email] = None
    return list(found)


class CostAlert:
    def __init__(self, store: Store, slack, percent: Callable[[], int], limit: Callable[[], float], on: Callable[[], bool], base_url: str, clock: Callable[[], float] = time.time,
                 mail: partmail.PartMail | None = None, admins: Callable[[], list[str]] = list):
        self.store = store
        self.slack = slack
        self.percent = percent
        self.limit = limit
        self.on = on
        self.base_url = base_url
        self.clock = clock
        self.mail = mail
        self.admins = admins

    @property
    def enabled(self) -> bool:
        return bool(self.slack.enabled and self.on() and self.percent() > 0 and self.limit() > 0)

    @property
    def mailing(self) -> bool:
        return self.mail is not None and bool(self.percent() > 0 and self.limit() > 0 and self.mail.ready())

    @property
    def scheduled(self) -> bool:
        return self.enabled or self.mailing

    def run_once(self, now: float | None = None) -> dict | None:
        now = self.clock() if now is None else now
        out = None
        try:
            out = self._post(now) if self.enabled else None
        except Exception as e:
            log.warning('cost alert stopped: %s', error_kind(e))
        try:
            self._mail(now)
        except Exception as e:
            log.warning('cost alert mails stopped: %s', error_kind(e))
        return out

    def _reached(self, now: float) -> tuple[str, float, float] | None:
        day = clock.day(now)
        limit, percent = self.limit(), self.percent()
        spent = self.store.spent(day)
        return None if spent * 100 < limit * percent else (day, spent, limit)

    def _mail(self, now: float) -> int:
        sender = self.mail.sender() if self.mailing else None
        if sender is None:
            return 0
        reached = self._reached(now)
        if reached is None:
            return 0
        day, spent, limit = reached
        key = f'{MAIL_RUN}:{day}'
        if not self.store.claim_run(key):
            return 0
        try:
            to = self.admins()
            built = build_mail(spent, limit, self.base_url, now) if to else None
        except Exception as e:
            self.store.drop_run(key)
            log.warning('cost alert mails not built, tried again on the next pass: %s', error_kind(e))
            return 0
        if built is None:
            log.info('cost alert: no active admin has a mail address, nothing mailed')
            return 0
        sent = self.mail.send(sender, [(address, built) for address in to], MAIL_WHAT)
        self.store.add_activity('mail', 'server', f'Cost alert mailed \u00b7 {sent} of {len(to)} admin{"" if len(to) == 1 else "s"}')
        log.info('cost alert mailed to %d of %d admins', sent, len(to))
        return sent

    def _post(self, now: float) -> dict | None:
        reached = self._reached(now)
        if reached is None:
            return None
        day, spent, limit = reached
        key = f'{RUN}:{day}'
        if not self.store.claim_run(key):
            return None
        try:
            sent = self.slack.post(build(spent, limit, self.base_url))
        except SlackDown as e:
            if never_sent(e):
                self.store.drop_run(key)
                log.warning('cost alert: the post did not reach Slack, it is tried again on the next pass today (%s)', error_kind(e))
            else:
                log.warning('cost alert: Slack did not answer the post, so it may have gone out; it is not sent again today (%s)', error_kind(e))
            return None
        except SlackError as e:
            log.warning('cost alert not posted today: Slack refused it (%s)', e.code or error_kind(e))
            return None
        except Exception as e:
            log.warning('cost alert not posted today: %s', error_kind(e))
            return None
        self.store.add_activity('slack', 'server', f'Cost alert posted · ${spent:.2f} of ${limit:.2f} ({share_of(spent, limit)} %)')
        log.info('cost alert posted: $%.2f of $%.2f', spent, limit)
        return sent
