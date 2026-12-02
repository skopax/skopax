import json
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import anthropic

from skopax.ai import THINK_OFF, ModelSetting, clients_for, route, wrap
from skopax.config import Setting
from skopax import clock, teamnotices, tracing
from skopax.contract import OrgPack
from skopax.errkind import kind as error_kind
from skopax.investigator import pricing, prompt
from skopax.investigator.gate import GATE_TIMEOUT, language_of
from skopax.redact import redact

log = logging.getLogger('skopax.notice')
READ_MAX_TOKENS = 600
READ_SCHEMA = {'type': 'object', 'additionalProperties': False, 'required': ['summary', 'startsAt', 'endsAt', 'scope', 'language', 'maintenance'],
               'properties': {'summary': {'type': 'string'}, 'startsAt': {'type': 'string', 'description': 'ISO 8601 with a UTC offset, or an empty string'},
                              'endsAt': {'type': 'string', 'description': 'ISO 8601 with a UTC offset, or an empty string'},
                              'scope': {'type': 'array', 'items': {'type': 'string'}}, 'language': {'type': 'string'}, 'maintenance': {'type': 'boolean'}}}


@dataclass(frozen=True)
class Reading:
    summary: str
    starts_at: float
    ends_at: float
    scope: list[str]
    language: str
    maintenance: bool = False
    explicit: bool = False
    usd: float = 0.0


def clean(body, at: float) -> tuple[str, float, float, list[str], str, bool, bool]:
    if not isinstance(body, dict) or not isinstance(body.get('summary'), str) or not isinstance(body.get('scope'), list):
        raise ValueError('summary must be text and scope a list')
    summary = redact(' '.join(body['summary'].split()))[:teamnotices.SUMMARY_MAX].strip()
    if not summary:
        raise ValueError('summary is empty')
    scope = []
    for item in body['scope']:
        text = redact(' '.join(str(item).split()))[:teamnotices.SCOPE_ITEM].strip() if isinstance(item, str) else ''
        if text and text not in scope:
            scope.append(text)
    start, end = teamnotices.window(body.get('startsAt'), body.get('endsAt'), at)
    given_start, given_end = teamnotices.epoch(body.get('startsAt')), teamnotices.epoch(body.get('endsAt'))
    explicit = given_start is not None and given_end is not None and given_end > given_start
    return summary, start, end, scope[:teamnotices.SCOPE_MAX], language_of(body.get('language')), body.get('maintenance') is True, explicit


class NoticeReader:
    provider = Setting('ai_provider')
    model = ModelSetting('investigate_gate_model', 'gate')
    effort = Setting('investigate_gate_effort')

    def __init__(self, store, settings, client=None, clock=time.time, key: Callable[[], str] | None = None, pack: Callable[[], OrgPack | None] | None = None,
                 keys: Mapping[str, Callable[[], str]] | None = None):
        self.store = store
        self.settings = settings
        self.clients = clients_for(settings, key, lambda k: anthropic.Anthropic(api_key=k, timeout=GATE_TIMEOUT, max_retries=0), GATE_TIMEOUT, 0, client, keys)
        self.keyed = lambda: self.clients.keyed(route(self, 'investigate_gate_model', 'gate')[0])
        self.clock = clock
        self.pack = pack or (lambda: None)

    @property
    def enabled(self) -> bool:
        return self.keyed() and pricing.known(self.model)

    def _client(self):
        return self.clients.get(route(self, 'investigate_gate_model', 'gate')[0])

    def read(self, message: str, thread: list[dict], at: float, now: float, by: str | None = None, keys: list[str] | tuple = ()) -> Reading | None:
        if not self.enabled:
            return None
        now_line = f'{clock.local(now).isoformat(timespec="minutes")} ({clock.label(now)})'
        try:
            ai = wrap(self._client())
            if ai is None:
                return None
            model = pricing.in_hand(ai.provider, self.model, 'gate')
            with tracing.opened('notice read', provider=ai.provider, cards=', '.join(keys)):
                resp = ai.once(model, prompt.notice_read_system(), [{'role': 'user', 'content': prompt.notice_read_input(thread, message, now_line)}], READ_MAX_TOKENS, 'low', THINK_OFF, READ_SCHEMA)
        except Exception as e:
            log.warning('notice read call failed: %s', error_kind(e))
            return None
        try:
            usd, priced_as = pricing.charge(model, ai.provider, resp.usage)
        except Exception as e:
            log.warning('notice read usage could not be priced: %s', error_kind(e))
            return None
        day = clock.day(self.clock())
        self.store.add_spend(day, usd)
        self._ledger(day, ai.provider, model, resp.usage, by, keys, priced_as)
        if resp.stop == 'refusal':
            return None
        try:
            summary, start, end, scope, language, maintenance, explicit = clean(json.loads(next(iter(resp.texts))), at)
        except (StopIteration, ValueError, TypeError):
            log.warning('notice read answered with a body that does not fit')
            return None
        return Reading(summary, start, end, scope, language, maintenance, explicit, usd)

    def _ledger(self, day: str, provider: str, model: str, usage, by: str | None, keys, priced_as: str | None = None) -> None:
        try:
            self.store.add_ledger({'source': 'gate', 'use': 'gate', 'gateFor': 'notice', 'day': day, 'provider': provider, 'model': model, 'effort': None if provider == pricing.OPENAI else 'low', 'runId': None, 'actionId': None,
                                   'keys': list(keys), 'by': by, **pricing.split(priced_as or model, usage)} | ({'pricedAs': priced_as} if priced_as else {}))
        except Exception as e:
            log.warning('spend ledger row for a notice read not written: %s', error_kind(e))
