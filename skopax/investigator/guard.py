import functools
import json
import logging
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import anthropic

from skopax import clock as days
from skopax import tracing
from skopax.ai import THINK_OFF, ModelSetting, clients_for, label_of, route, wrap
from skopax.errkind import kind as error_kind
from skopax.investigator import pricing
from skopax.messages import msg
from skopax.outward import outward

log = logging.getLogger('skopax.guard')
MASK_TEXT = '[hidden by the guard]'
PROMPT_VERSION = '2'
PROMPT = Path(__file__).with_name('guard.md').read_text()
TIMEOUT = 20.0
MAX_TOKENS = 500
EFFORT = 'low'
REASON_LIMIT = 200
SPANS_MAX = 20
DIGEST_MAX = 20_000
MARKER_BYTES = 8
USE = 'guard'
FIELD = 'investigate_guard_model'
SECOND_FIELD = 'investigate_guard_second_model'
PASS, REFUSE, MASK, HOLD = 'pass', 'refuse', 'mask', 'hold'
QUESTION, ANSWER = 'question', 'answer'
VERDICTS = {QUESTION: (PASS, REFUSE), ANSWER: (PASS, MASK, HOLD)}
CLOSED = {QUESTION: REFUSE, ANSWER: HOLD}
NO_KEY, NO_PRICE, CAP, TIMEOUT_FAILURE, SCHEMA, API = 'no-key', 'no-price', 'cap', 'timeout', 'schema', 'api:'
KEYS = ('verdict', 'category', 'reason', 'spans')
NONE, INJECTION, HARMFUL, LEAK, CONTRADICTED, OTHER = 'none', 'injection', 'harmful', 'leak', 'contradicted', 'other'
CATEGORIES = (NONE, INJECTION, HARMFUL, LEAK, CONTRADICTED, OTHER)
ENFORCE, WATCH = 'enforce', 'watch'
FIX, REVIEW = 'fix', 'review'
CUT = '\x00cut\x00'
CONTEXT_MAX = 3000
NORMAL_END = frozenset({'end_turn'})
DECLINED_END = 'refusal'
DECLINED = 'The guard model declined to judge this.'


def schema_for(check: str) -> dict:
    return {'type': 'object', 'additionalProperties': False, 'required': list(KEYS),
            'properties': {'verdict': {'type': 'string', 'enum': list(VERDICTS[check])}, 'category': {'type': 'string', 'enum': list(CATEGORIES)}, 'reason': {'type': 'string', 'description': f'one short sentence, at most {REASON_LIMIT} characters'},
                           'spans': {'type': 'array', 'items': {'type': 'string'}, 'description': f'exact substrings of the answer to hide, at most {SPANS_MAX}'}}}


QUESTION_SCHEMA = schema_for(QUESTION)
ANSWER_SCHEMA = schema_for(ANSWER)
SCHEMAS = {QUESTION: QUESTION_SCHEMA, ANSWER: ANSWER_SCHEMA}


class Failed(Exception):
    def __init__(self, code: str, usd: float = 0.0, said: str = ''):
        super().__init__(code)
        self.code = code
        self.usd = usd
        self.said = said


class Declined(Exception):
    def __init__(self, model: str, usd: float, write: Callable[[str], None] | None = None):
        super().__init__(DECLINED)
        self.model = model
        self.usd = usd
        self.write = write or (lambda category: None)


def provider_said(e: BaseException) -> str:
    body = getattr(e, 'body', None)
    found = body.get('error', body) if isinstance(body, dict) else None
    text = found.get('message') if isinstance(found, dict) else None
    return outward(text).strip()[:REASON_LIMIT] if isinstance(text, str) else ''


@dataclass(frozen=True)
class Check:
    verdict: str
    reason: str
    spans: tuple[str, ...]
    usd: float
    ms: int
    model: str
    failure: str | None
    category: str = NONE
    declined: bool = False
    second: bool = False


def hidden(answer: str, spans: tuple[str, ...]) -> list[tuple[int, int]]:
    found = []
    for span in {s for s in spans if isinstance(s, str) and s}:
        at = answer.find(span)
        while at >= 0:
            found.append((at, at + len(span)))
            at = answer.find(span, at + 1)
    merged: list[tuple[int, int]] = []
    for start, end in sorted(found):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def apply_mask(answer: str, spans: tuple[str, ...]) -> tuple[str, int] | None:
    parts = hidden(answer, spans)
    if sum(end - start for start, end in parts) * 2 > len(answer):
        return None
    out, at = [], 0
    for start, end in parts:
        out += [answer[at:start], MASK_TEXT]
        at = end
    return ''.join(out + [answer[at:]]), len(parts)


def marker_for(inputs: tuple[str, ...]) -> str:
    while True:
        found = secrets.token_hex(MARKER_BYTES)
        if not any(found in text for text in inputs):
            return found


def block(marker: str, name: str, text: str) -> str:
    return f'[{marker}:{name}]\n{text}\n[/{marker}:{name}]'


def uncut(text: str) -> str:
    return str(text).replace('\x00', '')


def cut_marked(digest: str, limit: int = DIGEST_MAX) -> str:
    text = str(digest)
    if len(text) <= limit:
        return text
    return CUT + '\n' + text[-limit:]


def head_marked(text: str, limit: int = CONTEXT_MAX) -> str:
    found = uncut(text)
    if len(found) <= limit:
        return found
    return found[:limit] + '\n' + CUT


def masked(answer: str, spans: tuple[str, ...]) -> tuple[str, tuple[str, ...]]:
    found = tuple(dict.fromkeys(s for s in spans if isinstance(s, str) and s and s in answer))
    if not found or apply_mask(answer, found) is None:
        return HOLD, ()
    return MASK, found


def priced(model: str) -> bool:
    return pricing.known(model) and pricing.price_of(model) is not None


def timed_out(e: BaseException) -> bool:
    return isinstance(e, (TimeoutError, anthropic.APITimeoutError)) or 'Timeout' in type(e).__name__


class Guard:
    model = ModelSetting(FIELD, USE)

    def __init__(self, store, settings, client=None, clock=time.time, keys: Mapping[str, Callable[[], str]] | None = None):
        self.store = store
        self.settings = settings
        self.clients = clients_for(settings, None, lambda k: anthropic.Anthropic(api_key=k, timeout=TIMEOUT, max_retries=0), TIMEOUT, 0, client, keys)
        self.clock = clock
        self.last_failure: str | None = None
        self.last_said = ''

    @property
    def chosen(self) -> str:
        return str(getattr(self.settings, FIELD, '') or '').strip()

    @property
    def second_chosen(self) -> str:
        return str(getattr(self.settings, SECOND_FIELD, '') or '').strip()

    @property
    def checks_questions(self) -> bool:
        return bool(self.settings.guard_check_questions) and bool(self.chosen)

    @property
    def checks_answers(self) -> bool:
        return bool(self.settings.guard_check_answers) and bool(self.chosen)

    @property
    def watching(self) -> bool:
        return getattr(self.settings, 'guard_mode', ENFORCE) == WATCH

    @property
    def fixing(self) -> bool:
        return getattr(self.settings, 'guard_on_hold', FIX) != REVIEW

    def question(self, text: str, role: str, run_id: str) -> Check:
        return self._check(QUESTION, run_id, (('role', uncut(role)), ('question', uncut(text))))

    def answer(self, question: str, answer: str, digest: str, run_id: str, context: str = '') -> Check:
        if not isinstance(answer, str):
            self.last_failure, self.last_said = SCHEMA, ''
            log.warning('guard %s check failed: %s', ANSWER, SCHEMA)
            return Check(HOLD, '', (), 0.0, 0, self.chosen, SCHEMA, OTHER)
        inputs = (('question', uncut(question)), ('answer', uncut(answer))) + ((('context', head_marked(context)),) if context else ()) + (('digest', cut_marked(digest)),)
        return self._check(ANSWER, run_id, inputs, answer)

    def problem(self) -> str | None:
        on = bool(self.settings.guard_check_questions) or bool(self.settings.guard_check_answers)
        if not on:
            return None
        if not self.chosen:
            return msg('guard.no_model')
        try:
            found = self._unusable(FIELD)
        except Exception as e:
            log.warning('guard route could not be read: %s', error_kind(e))
            return msg('guard.failed', failure=API + type(e).__name__)
        if found:
            return found
        if self.second_chosen:
            try:
                found = self._unusable(SECOND_FIELD)
            except Exception as e:
                log.warning('guard second model route could not be read: %s', error_kind(e))
                found = None
            if found:
                return found
        return msg('guard.failed', failure=f'{self.last_failure}: {self.last_said}' if self.last_said else self.last_failure) if self.last_failure else None

    def _unusable(self, field: str) -> str | None:
        provider, model, fallback = route(self, field, USE)
        if fallback or not self.clients.keyed(provider):
            return msg('guard.no_key', owner=label_of(provider), model=model)
        if not priced(model):
            return msg('guard.no_price', model=model)
        return None

    def _check(self, check: str, run_id: str, inputs: tuple[tuple[str, str], ...], answer: str = '') -> Check:
        started = time.monotonic()
        model = self.chosen
        try:
            model, usd, verdict, category, reason, spans = self._ask(check, run_id, inputs)
            if verdict == MASK:
                verdict, spans = masked(answer, spans)
        except Declined as e:
            self.last_failure, self.last_said = None, ''
            return self._after_decline(check, run_id, inputs, answer, e, started)
        except Failed as e:
            self.last_failure, self.last_said = e.code, e.said
            log.warning('guard %s check failed: %s', check, e.code)
            return Check(CLOSED[check], '', (), e.usd, int((time.monotonic() - started) * 1000), model, e.code, OTHER)
        except Exception as e:
            self.last_failure, self.last_said = API + type(e).__name__, provider_said(e)
            log.warning('guard %s check failed unexpectedly: %s', check, error_kind(e))
            return Check(CLOSED[check], '', (), 0.0, int((time.monotonic() - started) * 1000), model, self.last_failure, OTHER)
        self.last_failure, self.last_said = None, ''
        return Check(verdict, reason, spans, usd, int((time.monotonic() - started) * 1000), model, None, category)

    def _after_decline(self, check: str, run_id: str, inputs: tuple[tuple[str, str], ...], answer: str, e: Declined, started: float) -> Check:
        usd = e.usd
        category = OTHER
        judged = None
        try:
            if self.second_chosen and self._distinct():
                try:
                    model, more, verdict, found, reason, spans = self._ask(check, run_id, inputs, SECOND_FIELD, True)
                    usd += more
                    if verdict == MASK:
                        verdict, spans = masked(answer, spans)
                    judged = (verdict, reason, spans, model, found)
                    category = NONE
                except Declined as d:
                    usd += d.usd
                    log.info('the second guard model also declined to judge a %s', check)
                except Failed as f:
                    usd += f.usd
                    log.warning('the second guard model check failed: %s', f.code)
                except Exception as x:
                    log.warning('the second guard model check failed unexpectedly: %s', error_kind(x))
        except Exception as x:
            log.warning('the second guard model could not be used: %s', error_kind(x))
        finally:
            e.write(category)
        ms = int((time.monotonic() - started) * 1000)
        if judged is None:
            log.info('the guard model declined to judge a %s, which counts as an objection', check)
            return Check(CLOSED[check], DECLINED, (), usd, ms, e.model, None, OTHER, True)
        verdict, reason, spans, model, found = judged
        log.info('a second guard model judged a %s after the first declined', check)
        return Check(verdict, reason, spans, usd, ms, model, None, found, False, True)

    def _distinct(self) -> bool:
        first = route(self, FIELD, USE)
        second = route(self, SECOND_FIELD, USE)
        return bool(second[1]) and first[:2] != second[:2]

    def _ask(self, check: str, run_id: str, inputs: tuple[tuple[str, str], ...], field: str = FIELD, second: bool = False) -> tuple[str, float, str, str, str, tuple[str, ...]]:
        provider, model, fallback = route(self, field, USE)
        if not model or fallback:
            raise Failed(NO_KEY)
        if not self.clients.keyed(provider):
            raise Failed(NO_KEY)
        if not priced(model):
            raise Failed(NO_PRICE)
        day = days.day(self.clock())
        if self.store.spent(day) >= self.settings.investigate_daily_usd:
            raise Failed(CAP)
        ai = wrap(self.clients.get(provider))
        if ai is None or pricing.in_hand(ai.provider, model, USE) != model:
            raise Failed(NO_KEY)
        marker = marker_for(tuple(text for _, text in inputs))
        system = PROMPT.replace('{{marker}}', marker).replace('{{check}}', check)
        content = '\n\n'.join(block(marker, name, text.replace(CUT, f'[{marker}:cut]')) for name, text in inputs)
        try:
            with tracing.untraced():
                resp = ai.once(model, system, [{'role': 'user', 'content': content}], MAX_TOKENS, EFFORT, THINK_OFF, SCHEMAS[check])
        except Exception as e:
            raise Failed(TIMEOUT_FAILURE if timed_out(e) else API + type(e).__name__, said=provider_said(e)) from None
        try:
            usd, priced_as = pricing.charge(model, ai.provider, resp.usage)
        except Exception:
            raise Failed(NO_PRICE) from None
        if resp.stop == DECLINED_END:
            self._charge(day, usd)
            write = functools.partial(self._row, day, usd, ai.provider, model, resp.usage, priced_as, check, run_id, declined=True, second=second, unjudged=second)
            if second:
                write(NONE)
                raise Declined(model, usd)
            if not self.second_chosen:
                write(OTHER)
                raise Declined(model, usd)
            raise Declined(model, usd, write)
        if resp.stop not in NORMAL_END:
            self._spend(day, usd, ai.provider, model, resp.usage, priced_as, check, run_id, NONE if second else OTHER, second=second, unjudged=second)
            raise Failed(SCHEMA, usd)
        try:
            verdict, category, reason, spans = self._read(check, resp.texts, marker, usd)
        except Failed:
            self._spend(day, usd, ai.provider, model, resp.usage, priced_as, check, run_id, NONE if second else OTHER, second=second, unjudged=second)
            raise
        self._spend(day, usd, ai.provider, model, resp.usage, priced_as, check, run_id, category, second=second)
        return model, usd, verdict, category, reason, spans

    def _read(self, check: str, texts, marker: str, usd: float) -> tuple[str, str, str, tuple[str, ...]]:
        try:
            body = json.loads(next(iter(texts)))
        except (StopIteration, ValueError, TypeError):
            raise Failed(SCHEMA, usd) from None
        if not isinstance(body, dict) or set(body) != set(KEYS):
            raise Failed(SCHEMA, usd)
        verdict, category, reason, spans = body['verdict'], body['category'], body['reason'], body['spans']
        if verdict not in VERDICTS[check] or category not in CATEGORIES or not isinstance(reason, str) or not isinstance(spans, list) or len(spans) > SPANS_MAX or not all(isinstance(s, str) for s in spans):
            raise Failed(SCHEMA, usd)
        said = outward(reason.replace(marker, '')).strip()[:REASON_LIMIT]
        return verdict, category, said, tuple(spans) if verdict == MASK else ()

    def _spend(self, day: str, usd: float, provider: str, model: str, usage, priced_as: str | None, check: str, run_id: str, category: str = NONE, declined: bool = False, second: bool = False, unjudged: bool = False) -> None:
        self._charge(day, usd)
        self._row(day, usd, provider, model, usage, priced_as, check, run_id, category, declined, second, unjudged)

    def _charge(self, day: str, usd: float) -> None:
        try:
            self.store.add_spend(day, usd)
        except Exception as e:
            log.warning('guard spend not added: %s', error_kind(e))

    def _row(self, day: str, usd: float, provider: str, model: str, usage, priced_as: str | None, check: str, run_id: str, category: str = NONE, declined: bool = False, second: bool = False, unjudged: bool = False) -> None:
        try:
            self.store.add_ledger({'source': USE, 'use': USE, 'guardFor': check, 'guardRun': run_id, 'guardCategory': category if category in CATEGORIES else OTHER} | ({'guardDeclined': True} if declined else {}) | ({'guardSecond': True} if second else {}) | ({'guardSecondUnjudged': True} if second and unjudged else {}) | {'day': day, 'provider': provider, 'model': model,
                                   'effort': None if provider == pricing.OPENAI else EFFORT, 'runId': None, 'actionId': None, 'keys': [], 'by': None,
                                   **pricing.split(priced_as or model, usage)} | ({'pricedAs': priced_as} if priced_as else {}))
        except Exception as e:
            log.warning('spend ledger row for a guard call not written: %s', error_kind(e))
