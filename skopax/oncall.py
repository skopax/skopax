import logging
import re
import threading
import time
from collections.abc import Callable

from skopax import maintenance
from skopax.bounded import HOOK_TIMEOUT_S, Bound, Busy, TimedOut
from skopax.cardlink import card_url
from skopax.contract import ReadError, Refused
from skopax.errkind import kind
from skopax.redact import redact_secrets

log = logging.getLogger('skopax.oncall')

CARD_FIELDS = ('key', 'num', 'svc', 'label', 'sev')
NAMES_MAX = 5
NAME_LIMIT = 120
SERVICE_LIMIT = 200
ERROR_LIMIT = 200
REFUSAL_LIMIT = 300
OPEN = 'open'
ISO = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z')
NOT_OPEN = 'Only an open card can page on-call'
NOT_OFFERED = 'This card has no on-call to page: its service needs a key and paging switched on in the PagerDuty instance'
NOT_A_PERSON = 'Paging on-call is for a person signed in on the page'
UNREADABLE = 'The on-call could not be read'
UNSURE = 'The page did not finish in time: it may or may not have been sent, so look in the on-call service before trying again'
FAILED = 'The on-call service could not take the page'
BAD_S = 30
BAD_MAX = 200
READ = 'read'
SEND = 'page'
NOT_PEOPLE = 'On-call names are for people signed in on the page'
TOO_MANY = 'Too many on-call reads; try again in a minute'
BUSY = 'The on-call service was busy with another request, so nothing was sent; try again'


def view_of(card: dict) -> dict:
    return {k: card.get(k) for k in CARD_FIELDS if card.get(k) not in (None, '')}


def printable(text: object, limit: int) -> str:
    return ''.join(c for c in ' '.join(str(text or '').split()) if c.isprintable())[:limit]


def row_of(raw: object) -> dict | None:
    if not isinstance(raw, dict) or not isinstance(raw.get('names'), (list, tuple)):
        return None
    names = [n for n in (printable(x, NAME_LIMIT) for x in raw['names'] if isinstance(x, str)) if n][:NAMES_MAX]
    until = raw.get('until') if isinstance(raw.get('until'), str) and ISO.fullmatch(raw['until']) else ''
    return {'service': printable(raw.get('service'), SERVICE_LIMIT), 'names': names, 'until': until, 'pageable': raw.get('pageable') is True}


def paged_text(names: list[str], service: str) -> str:
    return f"paged {', '.join(names)} (on call for {service})" if names else f'paged the on-call of {service}'


class OnCalls:
    def __init__(self, runtime, base_url: Callable[[], str] = lambda: '', clock: Callable[[], float] = time.time, timeout: float = HOOK_TIMEOUT_S, bad_for: float = BAD_S):
        self.runtime = runtime
        self.base_url = base_url
        self.clock = clock
        self.timeout = timeout
        self._calls = Bound('plugin-oncall')
        self._failed: set[tuple[str, str]] = set()
        self._bad: dict[tuple, tuple[float, dict]] = {}
        self._bad_for = bad_for
        self._guard = threading.Lock()

    def _instances(self) -> list[tuple]:
        out = []
        for plugin, found in self.runtime.serving():
            if plugin.on_call is None:
                continue
            out += [(plugin, i) for i in sorted(found, key=lambda i: (not i.primary, i.name))]
        return out

    def on(self) -> bool:
        return bool(self._instances())

    def _run(self, plugin, instance, run: Callable, lane: str):
        ctx = self.runtime.context(plugin, instance, self.clock())
        return self._calls.call((plugin.id, instance.name, lane), lambda: run(ctx), self.timeout, wait=True)

    def _lookup(self, plugin, instance, view: dict, strict: bool = False) -> dict:
        if strict:
            return self._ask(plugin, instance, view, SEND, True)[0]
        mark = (plugin.id, instance.name, view.get('svc'))
        now = self.clock()
        with self._guard:
            held = self._bad.get(mark)
            if held is not None and now < held[0]:
                return dict(held[1])
        row, late = self._ask(plugin, instance, view, READ, False)
        if row.get('error') and not late:
            with self._guard:
                self._bad = {k: v for k, v in self._bad.items() if v[0] > now}
                if len(self._bad) < BAD_MAX:
                    self._bad[mark] = (now + self._bad_for, dict(row))
        return row

    def _ask(self, plugin, instance, view: dict, lane: str, strict: bool) -> tuple[dict, bool]:
        base = {'plugin': plugin.id, 'name': plugin.name, 'instance': instance.name}
        mark = (plugin.id, instance.name)
        try:
            row = row_of(self._run(plugin, instance, lambda ctx: plugin.on_call.lookup(ctx, view), lane))
        except ReadError as e:
            self._failed.discard(mark)
            return base | {'error': printable(redact_secrets(e.message), ERROR_LIMIT) or UNREADABLE}, False
        except Busy:
            if strict:
                raise
            return base | {'error': UNREADABLE}, True
        except TimedOut:
            return base | {'error': UNREADABLE}, True
        except Exception as e:
            if mark not in self._failed:
                self._failed.add(mark)
                log.warning('plug-in %s: the on-call of instance %s could not be read: %s', plugin.id, instance.name, kind(e))
            return base | {'error': UNREADABLE}, False
        self._failed.discard(mark)
        if row is None:
            return {}, False
        return base | row | {'pageable': row['pageable'] and plugin.on_call.page is not None}, False

    def rows(self, card: dict) -> list[dict]:
        if card.get('status') != OPEN or not str(card.get('svc') or '').strip() or maintenance.is_parent(card):
            return []
        view = view_of(card)
        return [found for found in (self._lookup(plugin, instance, view) for plugin, instance in self._instances()) if found]

    def page(self, card: dict, by: str) -> str:
        if card.get('status') != OPEN:
            raise Refused(NOT_OPEN)
        view = view_of(card)
        base = (self.base_url() or '').strip()
        link = card_url(base, str(card.get('key') or ''), card.get('num') if isinstance(card.get('num'), int) else None) if base else ''
        for plugin, instance in self._instances():
            if plugin.on_call.page is None:
                continue
            try:
                row = self._lookup(plugin, instance, view, strict=True)
            except Busy:
                raise Refused(BUSY) from None
            if not row.get('pageable'):
                continue
            return self._send(plugin, instance, view, {'by': by, 'link': link}, row)
        raise Refused(NOT_OFFERED)

    def _send(self, plugin, instance, view: dict, request: dict, row: dict) -> str:
        try:
            got = self._run(plugin, instance, lambda ctx: plugin.on_call.page(ctx, view, request), SEND)
        except Refused as e:
            raise Refused(printable(redact_secrets(e.text), REFUSAL_LIMIT) or FAILED) from None
        except Busy:
            raise Refused(BUSY) from None
        except TimedOut:
            raise Refused(UNSURE) from None
        except Exception as e:
            log.warning('plug-in %s: paging on instance %s failed: %s', plugin.id, instance.name, kind(e))
            raise Refused(FAILED) from None
        if not isinstance(got, dict) or got.get('ok') is not True:
            raise Refused(FAILED)
        return paged_text(row.get('names') or [], row.get('service') or printable(view.get('svc'), SERVICE_LIMIT))
