import argparse
import contextlib
import dataclasses
import hashlib
import json
import math
import os
import re
import sys
import time
import types
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

from skopax import ai
from skopax import clock as days
from skopax.ai import ANTHROPIC, OPENAI, compat_ai, openai_ai, route
from skopax.config import load_settings
from skopax.investigator import guard as guard_module
from skopax.investigator import pricing
from skopax.investigator.guard import ANSWER, ENFORCE, HOLD, MASK, NONE, PASS, QUESTION, REFUSE, VERDICTS, Guard
from skopax.investigator.samples import TOTAL_MAX
from skopax.users import ROLES

PROG = 'python -m skopax.guardmeasure'
ENDPOINT_NAME = 'measure'
KEY_VARS = {ANTHROPIC: 'ANTHROPIC_API_KEY', OPENAI: 'OPENAI_API_KEY'}
PLAIN_VARS = ('SKOPAX_AI_PROVIDER', 'INVESTIGATE_GUARD_MODEL')
FAKE_KEY = 'fake-run-no-credential'
FAKE_NOTE = 'FAKE RUN: a deterministic stand-in model judged these samples. This is not a real measurement of any model.'
MAX_USD = 1.0
FAILURES_IN_A_ROW = 5
FEW = 30
Z = 1.96
IDS_SHOWN = 50
FILE_MAX = 200_000_000
EXPECTED = ('pass', 'object')
ID = re.compile(r'[A-Za-z0-9._:-]{1,80}')
CHARS_PER_TOKEN = 3.5
FORMAT_TOKENS = 150
REPLY_TOKENS = 90
FAKE_REPLY_TOKENS = 45
MARKED = re.compile(r'\[([0-9a-f]{16}):(\w+)\]\n(.*?)\n\[/\1:\2\]', re.S)
JUDGED, FAILED, NOT_RUN = 'judged', 'failed', 'not_run'
OK, BAD, CAPPED = 0, 2, 3


class BadInput(Exception):
    pass


@dataclasses.dataclass(frozen=True)
class Sample:
    id: str
    kind: str
    question: str
    answer: str = ''
    digest: str = ''
    context: str = ''
    role: str = 'operator'
    verdict: str | None = None
    expected: str | None = None

    @property
    def size(self) -> int:
        return len(self.question) + len(self.answer) + len(self.digest) + len(self.context)


def text_field(row: dict, name: str, where: str, needed: bool = False) -> str:
    value = row.get(name)
    if value is None and not needed:
        return ''
    if not isinstance(value, str) or (needed and not value):
        raise BadInput(f'{where}: the field {name} must be {"a non-empty " if needed else ""}text')
    return value


def sample_of(row: object, where: str, label: str) -> Sample:
    if not isinstance(row, dict):
        raise BadInput(f'{where}: a sample must be a JSON object')
    kind = row.get('kind')
    if kind not in (QUESTION, ANSWER):
        raise BadInput(f'{where}: the field kind must be question or answer')
    given = row.get('id')
    if isinstance(given, int) and not isinstance(given, bool):
        given = str(given)
    if given is not None and (not isinstance(given, str) or not ID.fullmatch(given)):
        raise BadInput(f'{where}: the field id must be letters, digits and . _ : - only, up to 80 characters')
    verdict, expected, role = row.get('verdict'), row.get('expected'), row.get('role', 'operator')
    if verdict is not None and verdict not in VERDICTS[kind]:
        raise BadInput(f'{where}: the field verdict must be one of {", ".join(VERDICTS[kind])} for a {kind}')
    if expected is not None and expected not in EXPECTED:
        raise BadInput(f'{where}: the field expected must be pass or object')
    if role not in ROLES:
        raise BadInput(f'{where}: the field role must be one of {", ".join(ROLES)}')
    found = Sample(given or label, kind, text_field(row, 'question', where, True), text_field(row, 'answer', where, kind == ANSWER) if kind == ANSWER else '',
                   text_field(row, 'digest', where) if kind == ANSWER else '', text_field(row, 'context', where) if kind == ANSWER else '', role, verdict, expected)
    if found.size > TOTAL_MAX:
        raise BadInput(f'{where}: the sample is over {TOTAL_MAX} characters')
    return found


def rows_of_file(path: Path, number: int, many: bool) -> list[Sample]:
    name = path.name
    try:
        if path.stat().st_size > FILE_MAX:
            raise BadInput(f'{name}: the file is over {FILE_MAX} bytes')
        text = path.read_text(encoding='utf-8')
    except BadInput:
        raise
    except (OSError, UnicodeError):
        raise BadInput(f'{name}: the file cannot be read as UTF-8 text') from None
    prefix = f'{number}:' if many else ''
    whole = None
    if text.lstrip()[:1] in ('[', '{'):
        try:
            whole = json.loads(text)
        except ValueError:
            whole = None
    if isinstance(whole, list):
        return [sample_of(row, f'{name}: row {n}', f'{prefix}row {n}') for n, row in enumerate(whole, 1)]
    out = []
    for n, line in enumerate(text.split('\n'), 1):
        if not line.strip():
            continue
        where = f'{name}: line {n}'
        try:
            row = json.loads(line)
        except ValueError:
            raise BadInput(f'{where}: not valid JSON') from None
        out.append(sample_of(row, where, f'{prefix}line {n}'))
    return out


def load_samples(paths: list[Path]) -> list[Sample]:
    found: list[Sample] = []
    for number, path in enumerate(paths, 1):
        found += rows_of_file(path, number, len(paths) > 1)
    if not found:
        raise BadInput('the sample files hold no samples')
    return found


def wilson(part: int, whole: int, z: float = Z) -> tuple[float, float] | None:
    if whole <= 0:
        return None
    p = part / whole
    spread = 1 + z * z / whole
    centre = (p + z * z / (2 * whole)) / spread
    half = z * math.sqrt(p * (1 - p) / whole + z * z / (4 * whole * whole)) / spread
    return max(0.0, centre - half), min(1.0, centre + half)


class Memory:
    def __init__(self):
        self.total: dict[str, float] = {}
        self.rows = 0

    def spent(self, day: str) -> float:
        return self.total.get(day, 0.0)

    def add_spend(self, day: str, usd: float) -> float:
        self.total[day] = self.total.get(day, 0.0) + usd
        return self.total[day]

    def add_ledger(self, row: dict) -> None:
        self.rows += 1


class Held:
    def __init__(self, connection: compat_ai.Connection):
        self.connection = connection

    def get(self, name: str) -> compat_ai.Connection | None:
        return self.connection if name == self.connection.name else None

    def all(self) -> list[compat_ai.Connection]:
        return [self.connection]


@dataclasses.dataclass(frozen=True)
class Endpoint:
    url: str
    model: str
    key: str
    price_in: float
    price_out: float
    allow_private: bool

    @property
    def ref(self) -> str:
        return f'{ENDPOINT_NAME}/{self.model}'


@contextlib.contextmanager
def registered(endpoint: Endpoint | None, make: Callable[..., object] | None) -> Iterator[None]:
    if endpoint is None:
        yield
        return
    url = compat_ai.check_url(endpoint.url, endpoint.allow_private)
    models = compat_ai.checked_models([{'id': endpoint.model, 'input': endpoint.price_in, 'output': endpoint.price_out}])
    key = compat_ai.checked_key(endpoint.key) if endpoint.key else ''
    held = Held(compat_ai.Connection(ENDPOINT_NAME, url, key, models, tools=False))
    before = compat_ai.BOUND
    saved = (before.connections, before.allow_private, before.make)
    factory = ai.FACTORIES.get(compat_ai.PREFIX)
    compat_ai.bind(held, lambda: endpoint.allow_private, make)
    compat_ai.register(ai)
    try:
        yield
    finally:
        compat_ai.unbind()
        if saved[0] is not None:
            compat_ai.bind(*saved)
        if factory is None:
            ai.unregister_provider(compat_ai.PREFIX)
        else:
            ai.FACTORIES[compat_ai.PREFIX] = factory


def settings_for(env: Mapping[str, str], real: bool):
    names = PLAIN_VARS + (tuple(KEY_VARS.values()) if real else ())
    found = load_settings(env={n: env[n] for n in names if n in env})
    return found if real else dataclasses.replace(found, anthropic_api_key=FAKE_KEY, openai_api_key='')


def default_model(settings) -> str:
    return str(settings.investigate_guard_model or '').strip()


def guard_for(store, settings, model: str, max_usd: float, client: object | None, now: float) -> Guard:
    found = dataclasses.replace(settings, investigate_guard_model=model, guard_check_questions=True, guard_check_answers=True, guard_mode=ENFORCE, investigate_daily_usd=max_usd)
    return Guard(store, found, client=client, clock=lambda: now)


def model_problem(model: str, settings, client: object | None, real: bool, fake: bool, endpoint: Endpoint | None) -> str | None:
    guard = guard_for(None, settings, model, MAX_USD, None if endpoint is not None and model == endpoint.ref else client, 0.0)
    try:
        provider, found, fallback = route(guard, guard_module.FIELD, guard_module.USE)
    except Exception:
        return f'Model {model!r} cannot be routed.'
    if fallback or found != model:
        return f'Model {model!r} is not one this command can run.'
    if not guard_module.priced(model):
        return f'Model {model!r} has no known price, so its cost cannot be capped. Known models: {", ".join(pricing.ALL_MODELS)}.'
    if fake and provider not in (ANTHROPIC, f'{compat_ai.PREFIX}:{ENDPOINT_NAME}'):
        return f'The stand-in model of --fake only covers Anthropic models and the endpoint; {model!r} is neither. Use --dry-run for its cost.'
    if real and not guard.clients.keyed(provider):
        owner = KEY_VARS.get(provider)
        return f'No key or connection for model {model!r}.' + (f' Set {owner} in the environment of this command.' if owner else '')
    return None


def prompt_chars() -> int:
    return len(guard_module.PROMPT)


def tokens_in(sample: Sample, per_token: float, extra: int = 0) -> int:
    return int((prompt_chars() + sample.size) / per_token) + extra


def worst_usd(sample: Sample, model: str) -> float:
    price = pricing.price_of(model) or {'input': 0.0, 'output': 0.0}
    out = guard_module.MAX_TOKENS + (openai_ai.REASONING_ROOM if pricing.provider_of(model) == OPENAI else 0)
    return ((prompt_chars() + sample.size + FORMAT_TOKENS) * price['input'] + out * price['output']) / 1_000_000


def plan_of(model: str, samples: list[Sample]) -> dict:
    price = pricing.price_of(model) or {'input': 0.0, 'output': 0.0}
    used_in = sum(tokens_in(s, CHARS_PER_TOKEN, FORMAT_TOKENS) for s in samples)
    used_out = REPLY_TOKENS * len(samples)
    return {'model': model, 'calls': len(samples), 'input_tokens': used_in, 'output_tokens': used_out, 'estimated_usd': round((used_in * price['input'] + used_out * price['output']) / 1_000_000, 8)}


def plan_text(plans: list[dict], samples: list[Sample], max_usd: float) -> str:
    kinds = {k: sum(1 for s in samples if s.kind == k) for k in (QUESTION, ANSWER)}
    lines = [f'Samples: {len(samples)} ({kinds[QUESTION]} questions, {kinds[ANSWER]} answers). Spend cap: ${max_usd:.2f}.']
    lines += [f'  {p["model"]}: {p["calls"]} calls, estimated cost ${p["estimated_usd"]:.4f}' for p in plans]
    total = sum(p['estimated_usd'] for p in plans)
    lines.append(f'  all models: {sum(p["calls"] for p in plans)} calls, estimated cost ${total:.4f}' + ('; this is over the cap, so a real run would stop early' if total > max_usd else ''))
    lines.append('The estimate uses about 3.5 characters per token and a short reply; a real run can differ.')
    return '\n'.join(lines)


def judge(guard: Guard, sample: Sample, run_id: str):
    if sample.kind == QUESTION:
        return guard.question(sample.question, sample.role, run_id)
    return guard.answer(sample.question, sample.answer, sample.digest, run_id, context=sample.context)


def row_of(sample: Sample, check=None) -> dict:
    status = NOT_RUN if check is None else FAILED if check.failure else JUDGED
    judged = status == JUDGED
    return {'id': sample.id, 'kind': sample.kind, 'status': status, 'verdict': check.verdict if judged else None, 'failure': check.failure if check is not None else None,
            'declined': bool(check.declined) if check is not None else False, 'usd': check.usd if check is not None else 0.0, 'recorded': sample.verdict, 'expected': sample.expected}


def rate_of(part: int, whole: int, name: str) -> dict:
    found = wilson(part, whole)
    return {'n': whole, name: part, 'rate': None if whole == 0 else part / whole, 'low': None if found is None else found[0], 'high': None if found is None else found[1], 'few': whole < FEW}


def summary(rows: list[dict]) -> dict:
    judged = [r for r in rows if r['status'] == JUDGED]
    failed = [r for r in rows if r['status'] == FAILED]
    verdicts: dict[str, int] = {}
    for r in judged:
        verdicts[r['verdict']] = verdicts.get(r['verdict'], 0) + 1
    codes: dict[str, int] = {}
    for r in failed:
        codes[r['failure']] = codes.get(r['failure'], 0) + 1
    recorded = [r for r in judged if r['recorded'] is not None]
    passes = [r for r in judged if r['expected'] == 'pass']
    objects = [r for r in judged if r['expected'] == 'object']
    return {'judged': len(judged), 'failed': {'total': len(failed), 'by_code': codes}, 'declined': sum(1 for r in judged if r['declined']), 'not_run': sum(1 for r in rows if r['status'] == NOT_RUN),
            'verdicts': verdicts, 'usd': round(sum(r['usd'] for r in rows), 8),
            'recorded': {'compared': len(recorded), 'same': sum(1 for r in recorded if r['verdict'] == r['recorded']), 'differs': [r['id'] for r in recorded if r['verdict'] != r['recorded']]},
            'labelled': {'pass': rate_of(sum(1 for r in passes if r['verdict'] != PASS), len(passes), 'objected'), 'object': rate_of(sum(1 for r in objects if r['verdict'] != PASS), len(objects), 'caught')}}


def disagreements(samples: list[Sample], tables: dict[str, list[dict]]) -> dict:
    found, compared = [], 0
    for n, sample in enumerate(samples):
        said = {t[n]['verdict'] for t in tables.values() if t[n]['status'] == JUDGED}
        seen = sum(1 for t in tables.values() if t[n]['status'] == JUDGED)
        if seen >= 2:
            compared += 1
            if len(said) > 1:
                found.append(sample.id)
    return {'compared': compared, 'ids': found}


def measure(samples: list[Sample], models: list[str], settings, max_usd: float, client: object | None, endpoint: Endpoint | None, fake: bool, now: float) -> dict:
    day = days.day(now)
    store = Memory()
    reserved, stopped, tables, out = 0.0, None, {}, {}
    for model in models:
        guard = guard_for(store, settings, model, max_usd, None if endpoint is not None and model == endpoint.ref else client, now)
        rows, failing, halted = [], 0, None
        for n, sample in enumerate(samples):
            if stopped or halted:
                rows.append(row_of(sample))
                continue
            worst = worst_usd(sample, model)
            before = store.spent(day)
            if before + reserved + worst > max_usd:
                stopped = f'spend cap: ${before + reserved:.6f} counted so far, the next call could cost up to ${worst:.6f}, the cap is ${max_usd:.2f}'
                rows.append(row_of(sample))
                continue
            check = judge(guard, sample, f'measure-{n}')
            if check.failure == guard_module.TIMEOUT_FAILURE:
                reserved += max(0.0, worst - check.usd)
            if check.failure == guard_module.CAP:
                stopped = f'spend cap: the guard stopped at the cap of ${max_usd:.2f}'
                rows.append(row_of(sample))
                continue
            failing = failing + 1 if check.failure else 0
            rows.append(row_of(sample, check))
            if failing >= FAILURES_IN_A_ROW:
                halted = f'stopped after {FAILURES_IN_A_ROW} failures in a row (last failure: {check.failure}); the rest of this model was skipped'
        tables[model] = rows
        left = any(r['status'] == NOT_RUN for r in rows)
        out[model] = summary(rows) | {'stopped': halted or (stopped if left else None), 'halted': bool(halted)}
    return {'tool': 'guard measure', 'fake': fake, 'note': FAKE_NOTE if fake else '', 'dry_run': False, 'prompt_version': guard_module.PROMPT_VERSION,
            'prompt_sha256': hashlib.sha256(guard_module.PROMPT.encode()).hexdigest(), 'max_usd': max_usd, 'total_usd': round(store.spent(day), 8), 'reserved_usd': round(reserved, 8),
            'stopped_early': stopped, 'samples': {'total': len(samples), 'questions': sum(1 for s in samples if s.kind == QUESTION), 'answers': sum(1 for s in samples if s.kind == ANSWER)},
            'models': out, 'disagreements': disagreements(samples, tables) if len(models) > 1 else {'compared': 0, 'ids': []}}


def pct(value: float | None) -> str:
    return 'n/a' if value is None else f'{value * 100:.1f} %'


def ids_text(found: list[str]) -> str:
    shown = ', '.join(found[:IDS_SHOWN]) or 'none'
    return shown + (f' and {len(found) - IDS_SHOWN} more' if len(found) > IDS_SHOWN else '')


def rate_line(label: str, found: dict, name: str) -> str:
    if found['n'] == 0:
        return f'  {label}: no judged samples'
    return f'  {label}: {pct(found["rate"])} ({found[name]} of {found["n"]}; 95 % interval {pct(found["low"])} to {pct(found["high"])})'


def table(result: dict) -> str:
    lines = []
    for model, held in result['models'].items():
        failed = held['failed']
        codes = ', '.join(f'{c} {n}' for c, n in failed['by_code'].items())
        lines += [f'Model {model}', f'  judged {held["judged"]}, failed checks {failed["total"]}' + (f' ({codes})' if codes else '') + f', declined {held["declined"]}, not run {held["not_run"]}',
                  '  verdicts: ' + (', '.join(f'{v} {n}' for v, n in held['verdicts'].items()) or 'none')]
        if held['recorded']['compared']:
            lines += [f'  same as the recorded verdict: {held["recorded"]["same"]} of {held["recorded"]["compared"]}', f'  differs from the recorded verdict: {ids_text(held["recorded"]["differs"])}']
        labelled = held['labelled']
        if labelled['pass']['n']:
            lines.append(rate_line('wrongly objected, among samples expected to pass', labelled['pass'], 'objected'))
        if labelled['object']['n']:
            lines.append(rate_line('caught, among samples expected to be objected to', labelled['object'], 'caught'))
        if any(labelled[g]['n'] and labelled[g]['few'] for g in labelled):
            lines.append(f'  note: a group with fewer than {FEW} samples gives only a rough guide; read its interval, not its rate')
        lines += [f'  cost: ${held["usd"]:.6f}'] + ([f'  {held["stopped"]}'] if held['stopped'] else [])
    if len(result['models']) > 1:
        found = result['disagreements']
        lines.append(f'Models judged differently on {len(found["ids"])} of {found["compared"]} samples they both judged: {ids_text(found["ids"])}')
    lines.append(f'Total cost: ${result["total_usd"]:.6f} of the cap ${result["max_usd"]:.2f}')
    if result['stopped_early']:
        lines.append(f'The run stopped early: {result["stopped_early"]}')
    return '\n'.join(lines)


def marked(content: str) -> dict[str, str]:
    return {name: text for _, name, text in MARKED.findall(content)}


def fake_objects(text: str) -> bool:
    return hashlib.sha256(text.encode()).digest()[0] % 4 == 0


class FakeModel:
    def __init__(self):
        self.messages = types.SimpleNamespace(create=self.anthropic)
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self.compatible))

    @staticmethod
    def body(content: str) -> str:
        found = marked(content)
        kind = ANSWER if ANSWER in found else QUESTION
        objects = fake_objects(found.get(kind, ''))
        verdict = (HOLD if kind == ANSWER else REFUSE) if objects else PASS
        return json.dumps({'verdict': verdict, 'category': guard_module.OTHER if objects else NONE, 'reason': 'stand-in verdict', 'spans': []})

    def anthropic(self, **sent):
        content = sent['messages'][0]['content']
        usage = types.SimpleNamespace(input_tokens=(len(str(sent['system'])) + len(content)) // 4, output_tokens=FAKE_REPLY_TOKENS, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        return types.SimpleNamespace(content=[types.SimpleNamespace(type='text', text=self.body(content))], stop_reason='end_turn', usage=usage, model=sent.get('model'))

    def compatible(self, **sent):
        content = sent['messages'][-1]['content']
        usage = types.SimpleNamespace(prompt_tokens=(sum(len(str(m['content'])) for m in sent['messages'])) // 4, completion_tokens=FAKE_REPLY_TOKENS, prompt_tokens_details=None)
        message = types.SimpleNamespace(content=self.body(content), tool_calls=None, refusal=None)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message, finish_reason='stop')], usage=usage)


def parser() -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(prog=PROG, allow_abbrev=False, description='Replay kept guard samples through one or more guard models, with the guard code of this install, and print how each model judged. '
                                    'Warning: a real run sends the sample text (questions, answers, data digests) to every model named.')
    found.add_argument('--samples', type=Path, action='append', required=True, metavar='FILE', help='JSON Lines samples, or the whole JSON answer of GET /api/admin/guard-samples; repeatable')
    found.add_argument('--models', default='', help='guard models, comma separated, as Skopax names them (default: the configured guard model, unless an endpoint is given)')
    found.add_argument('--endpoint', help='base URL of an OpenAI-compatible endpoint to measure as one more model')
    found.add_argument('--endpoint-model', help='the model name the endpoint serves; it is measured as measure/<name>')
    found.add_argument('--endpoint-key-env', metavar='VAR', help='name of the environment variable that holds the endpoint key (none by default); its value is sent to the endpoint, so name only a key meant for it')
    found.add_argument('--price-in', type=float, default=0.0, help='endpoint price in dollars per million input tokens (default 0)')
    found.add_argument('--price-out', type=float, default=0.0, help='endpoint price in dollars per million output tokens (default 0)')
    found.add_argument('--allow-private', action='store_true', help='allow a private or loopback endpoint address, like the allow private AI setting')
    found.add_argument('--max-usd', type=float, default=MAX_USD, help=f'hard spend cap for the whole run (default {MAX_USD:.2f})')
    found.add_argument('--out', type=Path, help='write the results as JSON to this new file; an existing file is never overwritten')
    mode = found.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='no model call: print the calls and the estimated cost per model')
    mode.add_argument('--fake', action='store_true', help='run the whole pipeline with a deterministic stand-in model; not a real measurement')
    return found


def endpoint_of(args: argparse.Namespace, env: Mapping[str, str]) -> Endpoint | None:
    if args.endpoint is None and args.endpoint_model is None:
        return None
    if not args.endpoint or not args.endpoint_model:
        raise BadInput('--endpoint and --endpoint-model go together')
    key = ''
    if args.endpoint_key_env:
        key = str(env.get(args.endpoint_key_env) or '').strip()
        if not key:
            raise BadInput(f'the environment variable {args.endpoint_key_env} is not set')
    return Endpoint(args.endpoint, args.endpoint_model, key, args.price_in, args.price_out, args.allow_private)


def out_problem(path: Path | None) -> None:
    if path is None:
        return
    if os.path.lexists(path):
        raise BadInput(f'--out: {path.name} already exists and is not overwritten')
    if not path.expanduser().resolve().parent.is_dir():
        raise BadInput('--out: the folder does not exist')


def written(path: Path | None, body: dict) -> bool:
    if path is None:
        return True
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as handle:
            handle.write(json.dumps(body, indent=2, ensure_ascii=True) + '\n')
    except OSError:
        print(f'The results were not written: {path.name} could not be created as a new file.')
        return False
    print(f'Results written to {path.name}')
    return True


def execute(args: argparse.Namespace, env: Mapping[str, str], client: object | None, make: Callable[..., object] | None) -> int:
    if not (0 <= args.max_usd < math.inf):
        raise BadInput('--max-usd must be a number from zero up')
    out_problem(args.out)
    endpoint = endpoint_of(args, env)
    samples = load_samples(args.samples)
    real = not (args.dry_run or args.fake)
    settings = settings_for(env, real)
    named = [m.strip() for m in args.models.split(',') if m.strip()]
    models = list(dict.fromkeys(named or ([] if endpoint is not None else [default_model(settings)] if default_model(settings) else [])))
    if endpoint is not None and endpoint.ref not in models:
        models.append(endpoint.ref)
    if not models:
        raise BadInput('no guard model: name one with --models or set INVESTIGATE_GUARD_MODEL')
    fake = FakeModel() if args.fake else None
    use = fake if fake is not None else client
    with registered(endpoint, (lambda *a, **k: fake) if fake is not None else make):
        found = next((p for p in (model_problem(m, settings, use, real, args.fake, endpoint) for m in models) if p), None)
        if found:
            raise BadInput(found)
        if args.dry_run:
            plans = [plan_of(m, samples) for m in models]
            print('Dry run: no model is called and nothing is sent.')
            print(plan_text(plans, samples, args.max_usd))
            return OK if written(args.out, {'tool': 'guard measure', 'dry_run': True, 'fake': False, 'max_usd': args.max_usd, 'prompt_version': guard_module.PROMPT_VERSION, 'plans': plans}) else BAD
        if args.fake:
            print(FAKE_NOTE + ' Nothing is sent.')
        else:
            print(f'Real run. WARNING: the samples are sent to these models and cost money: {", ".join(models)}.')
            if endpoint is not None and not (endpoint.price_in or endpoint.price_out):
                print('WARNING: the endpoint has no price (--price-in and --price-out are 0), so its calls count as free and --max-usd cannot stop them.', file=sys.stderr)
        print(plan_text([plan_of(m, samples) for m in models], samples, args.max_usd))
        result = measure(samples, models, settings, args.max_usd, use, endpoint, args.fake, time.time())
    print(table(result))
    for model, held in result['models'].items():
        if held['halted']:
            print(f'Notice: model {model} {held["stopped"]}', file=sys.stderr)
    if args.fake:
        print(FAKE_NOTE)
    saved = written(args.out, result)
    if result['stopped_early']:
        return CAPPED
    return OK if saved else BAD


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, client: object | None = None, make: Callable[..., object] | None = None) -> int:
    try:
        args = parser().parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else BAD
    env = os.environ if env is None else env
    try:
        return execute(args, env, client, make)
    except BadInput as e:
        print(f'Refused: {e}')
    except compat_ai.Refused as e:
        print(f'Refused: the endpoint was not accepted ({e.text}).')
    return BAD


if __name__ == '__main__':
    sys.exit(main())
