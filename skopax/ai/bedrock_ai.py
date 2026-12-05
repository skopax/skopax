import dataclasses
import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import anthropic
import httpx2

from skopax import tracing
from skopax.ai import CAPABILITIES, THINK_AUTO, THINK_OFF, Turn
from skopax.ai.anthropic_ai import THINKING_ROOM, AnthropicAi, turn_of
from skopax.ai.compat_ai import Refused
from skopax.ai.vertex_ai import Locked
from skopax.errkind import kind
from skopax.instances import NAME
from skopax.kit.sigv4 import Credentials, signed_headers
from skopax.messages import msg

log = logging.getLogger('skopax.bedrock')

PREFIX = 'bedrock'
SERVICE = 'bedrock'
REGION = re.compile(r'[a-z]{2}(?:-[a-z]+)+-[0-9]{1,2}')
PINNED_VERSION = None
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}')
BEDROCK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,199}')
KEY_ID = re.compile(r'[A-Z0-9]{16,128}')
SECRET = re.compile(r'[A-Za-z0-9/+=_.-]{16,200}')
TOKEN = re.compile(r'[A-Za-z0-9/+=_.-]{16,4096}')
ERROR_TYPE = re.compile(r'[A-Za-z][A-Za-z0-9]{0,80}')
PLACEHOLDER = 'sigv4'
REDACTED = '[redacted]'
MODELS_MAX = 20
PRICE_MAX = 1000.0
TIMEOUT_S = 120
RETRIES = 2
TEST_TIMEOUT_S = 10
PROBE_TOKENS = 20
TOOL_TOKENS = 100
CACHE_READ_RATE, CACHE_WRITE_RATE, CACHE_LONG_RATE = 0.1, 1.25, 2.0
ANSWER_ASK = 'Reply with the single word ok.'
ECHO_ASK = 'Call the echo tool with the text ok.'
ECHO = {'name': 'echo', 'description': 'Repeats the text it is given', 'input_schema': {'type': 'object', 'properties': {'text': {'type': 'string'}}, 'required': ['text']}}
FORCED = {'type': 'tool', 'name': 'echo'}
OWN_TOOLS = (None, 'custom')
BEDROCK_CAPABILITIES = CAPABILITIES - {'web_search', 'web_fetch', 'fallbacks', 'advisor'}
DECLINED = 'refusal'
DECLINED_STOPS = frozenset({'refusal', 'guardrail_intervened', 'content_filtered', 'content_filter'})
GUARDRAIL_FIELD = 'amazon-bedrock-guardrailAction'
GUARDRAIL_HIT = 'INTERVENED'
ERROR_HEADER = 'x-amzn-errortype'
CREDENTIAL_CODES = frozenset({'UnrecognizedClientException', 'InvalidSignatureException', 'IncompleteSignature', 'InvalidClientTokenId', 'SignatureDoesNotMatch', 'MissingAuthenticationToken'})
EXPIRED_CODES = frozenset({'ExpiredTokenException', 'ExpiredToken', 'RequestExpired'})
DENIED_CODES = frozenset({'AccessDeniedException', 'AccessDenied'})
FORMAT_WORDS = ('output_config', 'json_schema', 'output format', 'structured output')
FAMILY_PREFIX = re.compile(r'^(?:(?:us|eu|apac|au|jp|ca|global|us-gov)\.)?(?:anthropic\.)?')


class CredentialError(anthropic.AnthropicError):
    pass


@dataclass(frozen=True)
class Model:
    id: str
    bedrock_id: str
    input: float | None = None
    output: float | None = None
    cache_read: float | None = None
    cache_write: float | None = None


@dataclass(frozen=True)
class Connection:
    name: str
    region: str
    key_id: str = field(default='', repr=False)
    secret: str = field(default='', repr=False)
    token: str = field(default='', repr=False)
    models: tuple[Model, ...] = ()
    by: str | None = None
    at: str | None = None
    last_test: dict | None = None
    unreadable: bool = False

    @property
    def provider(self) -> str:
        return provider_id(self.name)

    @property
    def company(self) -> str:
        return msg('bedrock.company', region=self.region)

    @property
    def credentials_set(self) -> bool:
        return bool(self.key_id and self.secret) and not self.unreadable

    def ref(self, model: str) -> str:
        return f'{self.name}/{model}'

    def view(self) -> dict:
        return {'name': self.name, 'region': self.region, 'credentials': {'set': self.credentials_set, 'token': bool(self.token) and self.credentials_set},
                'models': [{'id': m.id, 'bedrockId': m.bedrock_id, 'input': m.input, 'output': m.output, 'cacheRead': m.cache_read, 'cacheWrite': m.cache_write} for m in self.models],
                'lastTest': self.last_test, 'company': self.company}


def provider_id(name: str) -> str:
    return f'{PREFIX}:{name}'


def name_of(provider: str) -> str:
    return provider[len(PREFIX) + 1:] if provider.startswith(PREFIX + ':') else provider


def checked_region(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ''
    if not REGION.fullmatch(text) or text.startswith('cn-'):
        raise Refused(msg('bedrock.region_invalid'))
    return text


def host_of(region: str) -> str:
    return f'bedrock-runtime.{checked_region(region)}.amazonaws.com'


def checked_pair(key_id: object, secret: object, token: object) -> tuple[str, str, str]:
    first = key_id.strip() if isinstance(key_id, str) else ''
    second = secret.strip() if isinstance(secret, str) else ''
    third = token.strip() if isinstance(token, str) else ''
    if not KEY_ID.fullmatch(first) or not SECRET.fullmatch(second) or (third and not TOKEN.fullmatch(third)):
        raise Refused(msg('bedrock.credentials_invalid'))
    return first, second, third


def checked_token(value: object) -> str:
    text = value.strip() if isinstance(value, str) else ''
    if not text or not TOKEN.fullmatch(text):
        raise Refused(msg('bedrock.credentials_invalid'))
    return text


def sealed_of(conn: Connection) -> str:
    return json.dumps({'id': conn.key_id, 'secret': conn.secret, 'token': conn.token}, separators=(',', ':'))


def opened(text: str) -> tuple[str, str, str] | None:
    try:
        found = json.loads(text)
        return checked_pair(found.get('id'), found.get('secret'), found.get('token') or '')
    except (ValueError, AttributeError, Refused):
        return None


def price(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= PRICE_MAX:
        raise Refused(msg('bedrock.models_invalid'))
    return float(value)


def checked_models(items: object) -> tuple[Model, ...]:
    if not isinstance(items, (list, tuple)) or len(items) > MODELS_MAX:
        raise Refused(msg('bedrock.models_invalid'))
    out = []
    for item in items:
        if not isinstance(item, dict):
            raise Refused(msg('bedrock.models_invalid'))
        mid, bid = item.get('id'), item.get('bedrockId')
        if not isinstance(mid, str) or not MODEL_ID.fullmatch(mid) or not isinstance(bid, str) or not BEDROCK_ID.fullmatch(bid) or '..' in bid or any(m.id == mid for m in out):
            raise Refused(msg('bedrock.models_invalid'))
        given, taken = price(item.get('input')), price(item.get('output'))
        read, wrote = price(item.get('cacheRead')), price(item.get('cacheWrite'))
        if (given is None) != (taken is None) or (given is None and (read is not None or wrote is not None)):
            raise Refused(msg('bedrock.price_half'))
        out.append(Model(mid, bid, given, taken, read, wrote))
    return tuple(out)


def parse(ref: object) -> tuple[str, str] | None:
    if not isinstance(ref, str) or '/' not in ref:
        return None
    name, model = ref.split('/', 1)
    return (name, model) if NAME.fullmatch(name) and MODEL_ID.fullmatch(model) else None


def pinned() -> dict:
    return {'extra_body': {'anthropic_version': PINNED_VERSION}} if PINNED_VERSION else {}


def family_of(wired: str) -> str:
    return FAMILY_PREFIX.sub('', wired)


def stop_of(resp, turn: Turn) -> str:
    extra = getattr(resp, 'model_extra', None) or {}
    if extra.get(GUARDRAIL_FIELD) == GUARDRAIL_HIT or turn.stop in DECLINED_STOPS:
        return DECLINED
    return turn.stop


def error_code(error: BaseException) -> str:
    response = getattr(error, 'response', None)
    head = response.headers.get(ERROR_HEADER, '') if response is not None else ''
    found = head.split(':', 1)[0].strip()
    return found if ERROR_TYPE.fullmatch(found) else ''


def scrubbed(value: object, secrets: tuple[str, ...]) -> object:
    if isinstance(value, str):
        for held in secrets:
            value = value.replace(held, REDACTED)
        return value
    if isinstance(value, dict):
        return {k: scrubbed(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [scrubbed(v, secrets) for v in value]
    return value


def bare(response: httpx2.Response) -> httpx2.Response:
    asked = response.request
    return httpx2.Response(response.status_code, headers=response.headers, request=httpx2.Request(asked.method, asked.url))


def cleaned(error: anthropic.APIStatusError, secrets: tuple[str, ...]) -> anthropic.APIStatusError:
    code = error_code(error)
    response = bare(error.response)
    if code in CREDENTIAL_CODES or code in EXPIRED_CODES:
        return type(error)(code, response=response, body={'message': code})
    return type(error)(scrubbed(error.message, secrets), response=response, body=scrubbed(error.body, secrets))


class BedrockFailed(Exception):
    pass


def guarded(client, call: Callable[[], object]):
    try:
        return call()
    except anthropic.APIStatusError as e:
        failed = e
    held = getattr(client, 'credentials', None)
    try:
        clean = cleaned(failed, held.secrets() if held is not None else ())
    except Exception:
        clean = None
    del failed
    if clean is None:
        raise BedrockFailed('the provider error could not be cleaned') from None
    raise clean from None


class Signed(anthropic.AnthropicBedrock):
    def __init__(self, conn: Connection, timeout: float, retries: int, http_client: httpx2.Client, clock: Callable[[], float]):
        super().__init__(aws_region=conn.region, api_key=PLACEHOLDER, base_url=f'https://{host_of(conn.region)}', http_client=http_client, timeout=timeout, max_retries=retries)
        self.api_key = None
        self.credentials = Credentials(conn.key_id, conn.secret, conn.token)
        self.clock = clock

    def _prepare_request(self, request: httpx2.Request) -> None:
        body = request.read()
        request.headers.pop('authorization', None)
        request.headers.update(signed_headers(request.method, str(request.url), {'content-type': request.headers.get('content-type', 'application/json')}, body, self.credentials,
                                              self.aws_region, SERVICE, self.clock()))

    def copy(self, **_):
        raise CredentialError('the connection client is not copied')


def client_for(conn: Connection, timeout: float = TIMEOUT_S, retries: int = RETRIES, transport: httpx2.BaseTransport | None = None, clock: Callable[[], float] = time.time):
    host = host_of(conn.region)
    locked = Locked(host, transport or httpx2.HTTPTransport(), 'bedrock.endpoint_blocked')
    http = httpx2.Client(transport=locked, timeout=httpx2.Timeout(timeout), follow_redirects=False)
    client = Signed(conn, timeout, retries, http, clock)
    client.locked = locked
    return client


class BedrockAi(AnthropicAi):
    capabilities = BEDROCK_CAPABILITIES
    api_error = anthropic.APIError

    def __init__(self, client, name: str, models: dict[str, str]):
        super().__init__(client)
        self.name = name
        self.provider = provider_id(name)
        self.models = dict(models)

    def wire(self, ref: str) -> str:
        found = parse(ref)
        wired = self.models.get(found[1]) if found is not None and found[0] == self.name else None
        if wired is None:
            raise Refused(msg('bedrock.model_unknown'))
        return wired

    def tools_of(self, tools: list[dict]) -> list[dict]:
        return [t for t in tools or [] if t.get('type') in OWN_TOOLS]

    def turn(self, model: str, effort: str, system: str, tools: list[dict], messages: list[dict], max_tokens: int, cache_ttl: str | None = None, thinking: str = THINK_AUTO,
             fallbacks: bool = False) -> Turn:
        wired = self.wire(model)
        offered = self.tools_of(tools)
        args = self.turn_args(wired, effort, system, offered, messages, max_tokens, cache_ttl, thinking) | pinned()
        if not offered:
            args.pop('tools')
        return tracing.generation(self.provider, 'turn', model, system, messages, lambda: self.served(guarded(self.client, lambda: self.client.messages.create(**args)), model), tools)

    def once_call(self, wired: str, system: str, messages: list[dict], max_tokens: int, effort: str, thinking: str, schema: dict | None) -> dict:
        args = self.once_args(family_of(wired), system, messages, max_tokens, effort, thinking, schema) | {'model': wired} | pinned()
        if args['thinking'].get('type') == 'between_tools':
            args['thinking'] = {'type': 'adaptive'}
            args['max_tokens'] += THINKING_ROOM
        return args

    def once(self, model: str, system: str, messages: list[dict], max_tokens: int, effort: str, thinking: str = THINK_OFF, schema: dict | None = None, fallbacks: bool = False) -> Turn:
        wired = self.wire(model)

        def call() -> Turn:
            try:
                return self.served(guarded(self.client, lambda: self.client.messages.create(**self.once_call(wired, system, messages, max_tokens, effort, thinking, schema))), model)
            except anthropic.BadRequestError as e:
                if schema is None or not self.about_format(e):
                    raise
            asked = f'{system}\n\nAnswer with one JSON object only, matching this JSON schema:\n{json.dumps(schema, separators=(",", ":"))}'
            plain = self.once_call(wired, asked, messages, max_tokens, effort, thinking, None)
            return self.served(guarded(self.client, lambda: self.client.messages.create(**plain)), model)
        return tracing.generation(self.provider, 'once', model, system, messages, call)

    def about_format(self, error: anthropic.BadRequestError) -> bool:
        said = json.dumps([getattr(error, 'message', None), getattr(error, 'body', None)], default=repr).lower()
        return any(word in said for word in FORMAT_WORDS)

    def served(self, resp, ref: str) -> Turn:
        made = turn_of(resp, ref)
        return dataclasses.replace(made, model=ref, stop=stop_of(resp, made))


def failure(error: BaseException, model: str, region: str) -> str:
    if any(isinstance(e, Refused) for e in chain(error)):
        return msg('bedrock.test_refused')
    code = error_code(error)
    if code in EXPIRED_CODES:
        return msg('bedrock.test_expired')
    if code in CREDENTIAL_CODES or isinstance(error, anthropic.AuthenticationError):
        return msg('bedrock.test_rejected')
    if code in DENIED_CODES or isinstance(error, anthropic.PermissionDeniedError):
        return msg('bedrock.test_forbidden', model=model)
    if isinstance(error, anthropic.NotFoundError):
        return msg('bedrock.test_no_model', model=model, region=region)
    if isinstance(error, anthropic.BadRequestError):
        return msg('bedrock.test_bad_request', model=model, region=region)
    if isinstance(error, anthropic.RateLimitError):
        return msg('bedrock.test_quota', model=model, region=region)
    if isinstance(error, anthropic.APITimeoutError):
        return msg('bedrock.test_timeout')
    if isinstance(error, anthropic.APIConnectionError):
        return msg('bedrock.test_unreachable')
    if isinstance(error, anthropic.APIStatusError):
        return msg('bedrock.test_status', status=error.status_code)
    return msg('bedrock.test_failed')


def chain(error: BaseException | None):
    seen = 0
    while error is not None and seen < 10:
        yield error
        error, seen = error.__cause__ or error.__context__, seen + 1


def stops_test(error: BaseException) -> bool:
    code = error_code(error)
    return code in CREDENTIAL_CODES or code in EXPIRED_CODES or isinstance(error, (anthropic.AuthenticationError, anthropic.APIConnectionError, anthropic.APITimeoutError))


def ask(client, model: Model, text: str, extra: dict, tokens: int):
    wired = {'model': model.bedrock_id, 'max_tokens': tokens, 'messages': [{'role': 'user', 'content': text}]} | extra
    try:
        return turn_of(guarded(client, lambda: client.messages.create(**wired)), model.id), None
    except Exception as e:
        return None, e


def probe(client, conn: Connection) -> dict:
    models, first_error, tools, stopped = [], None, None, False
    for found in conn.models:
        if stopped:
            models.append({'id': found.id, 'ok': False, 'summary': msg('bedrock.test_skipped')})
            continue
        got, error = ask(client, found, ANSWER_ASK, {}, PROBE_TOKENS)
        if error is None and not got.text:
            models.append({'id': found.id, 'ok': False, 'summary': msg('bedrock.test_silent', model=found.id)})
            continue
        if error is not None:
            first_error = first_error or error
            models.append({'id': found.id, 'ok': False, 'summary': failure(error, found.id, conn.region)})
            stopped = stops_test(error)
            continue
        models.append({'id': found.id, 'ok': True, 'summary': msg('bedrock.test_answers')})
        if tools is None:
            call, error = ask(client, found, ECHO_ASK, {'tools': [ECHO], 'tool_choice': FORCED}, TOOL_TOKENS)
            tools = error is None and any(c.name == 'echo' for c in call.calls)
            if error is not None:
                first_error = first_error or error
                stopped = stops_test(error)
    done = bool(models) and all(m['ok'] for m in models) and bool(tools)
    if done:
        summary = msg('bedrock.test_ok', count=len(models), region=conn.region)
    elif not models:
        summary = msg('bedrock.test_no_model_set')
    else:
        summary = next((m['summary'] for m in models if not m['ok']), msg('bedrock.test_no_tools'))
    out = {'ok': done, 'tools': bool(tools), 'summary': summary, 'models': models}
    return out | ({'error': first_error} if first_error is not None else {})


class Bound:
    def __init__(self):
        self.connections = None
        self.make: Callable[..., object] = client_for
        self._built: dict[tuple[str, float, int], tuple[str, BedrockAi]] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> Connection | None:
        return None if self.connections is None else self.connections.get(name)

    def all(self) -> list[Connection]:
        return [] if self.connections is None else self.connections.all()


BOUND = Bound()


def close_all(built) -> None:
    for _, held in list(built.values()):
        try:
            closing = getattr(held.client, 'close', None)
            if callable(closing):
                closing()
        except Exception as e:
            log.info('a replaced Amazon Bedrock client did not close: %s', kind(e))


def bind(connections, make: Callable[..., object] | None = None) -> None:
    from skopax.investigator import pricing
    with BOUND._lock:
        gone = BOUND._built
        BOUND.connections, BOUND.make, BOUND._built = connections, make or client_for, {}
    close_all(gone)
    pricing.BEDROCK[:] = [bedrock_models]


def unbind() -> None:
    from skopax.investigator import pricing
    with BOUND._lock:
        gone = BOUND._built
        BOUND.connections, BOUND.make, BOUND._built = None, client_for, {}
    close_all(gone)
    pricing.BEDROCK.clear()


def forget(connections, names: set[str]) -> None:
    with BOUND._lock:
        if BOUND.connections is not connections:
            return
        gone = {k: v for k, v in BOUND._built.items() if k[0] not in names}
        BOUND._built = {k: v for k, v in BOUND._built.items() if k[0] in names}
    close_all(gone)


def bedrock_models() -> dict[str, dict | None]:
    out: dict[str, dict | None] = {}
    for c in BOUND.all():
        for m in c.models:
            out[c.ref(m.id)] = None if m.input is None or m.output is None else {'input_tokens': m.input, 'output_tokens': m.output, 'cache_read_input_tokens': m.cache_read,
                                                                                  'cache_creation_input_tokens': m.cache_write}
    return out


def factory(provider: str, timeout: float = TIMEOUT_S, retries: int = RETRIES) -> BedrockAi | None:
    found = BOUND.get(name_of(provider))
    if found is None or not found.credentials_set:
        return None
    digest = hashlib.sha256('\n'.join((found.region, found.key_id, found.secret, found.token, str(timeout), str(retries))).encode()).hexdigest()[:16]
    with BOUND._lock:
        held = BOUND._built.get((found.name, timeout, retries))
        if held is not None and held[0] == digest:
            return held[1]
        try:
            client = BOUND.make(found, timeout=timeout, retries=retries)
        except Exception as e:
            log.warning('the Amazon Bedrock connection %s could not be built: %s', found.name, kind(e))
            return None
        made = BedrockAi(client, found.name, {m.id: m.bedrock_id for m in found.models})
        BOUND._built[(found.name, timeout, retries)] = (digest, made)
        return made


def capabilities(provider: str) -> frozenset[str]:
    return BEDROCK_CAPABILITIES if BOUND.get(name_of(provider)) is not None else frozenset()


def models() -> tuple[str, ...]:
    return tuple(c.ref(m.id) for c in BOUND.all() for m in c.models)


def company(ref: str) -> str:
    found = parse(ref)
    connection = None if found is None else BOUND.get(found[0])
    return '' if connection is None else connection.company


def owns(name: str) -> bool:
    return BOUND.get(name) is not None


def register(ai_module) -> None:
    ai_module.register_provider(PREFIX, factory, capabilities, models, company, owns)
