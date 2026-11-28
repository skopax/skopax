import logging
import time
from collections.abc import Callable

from skopax import clock
from skopax.errkind import kind as error_kind
from skopax.messages import msg
from skopax.slack import SlackDown, SlackError, never_sent
from skopax.store import Store

log = logging.getLogger('skopax.costalert')

RUN = 'cost-alert'
PERIOD = 300
OFFSET = 135


def costs_link(base_url: str) -> str:
    return f"{base_url.rstrip('/')}/#t=costs"


def share_of(spent: float, limit: float) -> int:
    return int(spent * 100 // limit) if limit > 0 else 0


def build(spent: float, limit: float, base_url: str) -> dict:
    lines = [msg('costalert.spend', spent=f'{spent:.2f}', limit=f'{limit:.2f}', share=share_of(spent, limit)), msg('costalert.stop')]
    if base_url:
        lines.append(msg('costalert.link', link=costs_link(base_url)))
    return {'text': '\n'.join(lines)}


class CostAlert:
    def __init__(self, store: Store, slack, percent: Callable[[], int], limit: Callable[[], float], on: Callable[[], bool], base_url: str, clock: Callable[[], float] = time.time):
        self.store = store
        self.slack = slack
        self.percent = percent
        self.limit = limit
        self.on = on
        self.base_url = base_url
        self.clock = clock

    @property
    def enabled(self) -> bool:
        return bool(self.slack.enabled and self.on() and self.percent() > 0 and self.limit() > 0)

    @property
    def scheduled(self) -> bool:
        return self.enabled

    def run_once(self, now: float | None = None) -> dict | None:
        try:
            return self._post(self.clock() if now is None else now) if self.enabled else None
        except Exception as e:
            log.warning('cost alert stopped: %s', error_kind(e))
            return None

    def _post(self, now: float) -> dict | None:
        day = clock.day(now)
        limit, percent = self.limit(), self.percent()
        spent = self.store.spent(day)
        if spent * 100 < limit * percent:
            return None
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
