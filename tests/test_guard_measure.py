import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

from skopax import ai, guardmeasure as gm
from skopax.ai import compat_ai
from skopax.investigator import pricing

HAIKU = 'claude-haiku-5-5'
SONNET = 'claude-sonnet-5-5'
ANTHROPIC_KEY = 'sk-ant-canary-9f3a1c'
ENDPOINT_KEY = 'canary-endpoint-value'
ENV = {'ANTHROPIC_API_KEY': ANTHROPIC_KEY}
PUBLIC = 'http://93.184.216.34:8000/v1'
PRIVATE = 'http://127.0.0.1:8000/v1'
ROOT = Path(__file__).resolve().parent.parent
BLOCK = re.compile(r'\[([0-9a-f]{16}):(\w+)\]\n(.*?)\n\[/\1:\2\]', re.S)


def blocks(content: str) -> dict[str, str]:
    return {name: text for _, name, text in BLOCK.findall(content)}


def body_for(found: dict[str, str], flagged) -> str:
    kind = 'answer' if 'answer' in found else 'question'
    objects = flagged(found[kind])
    verdict = ('hold' if kind == 'answer' else 'refuse') if objects else 'pass'
    return json.dumps({'verdict': verdict, 'category': 'other' if objects else 'none', 'reason': 'sample reason', 'spans': []})


class Scripted:
    def __init__(self, rule=None, by_model: dict | None = None, fail: Exception | None = None, tokens: tuple[int, int] = (1500, 40)):
        self.rule = rule or (lambda text: 'flagged' in text)
        self.by_model = by_model or {}
        self.fail = fail
        self.tokens = tokens
        self.calls = 0
        self.models: list[str] = []
        self.messages = NS(create=self.create)
        self.chat = NS(completions=NS(create=self.complete))

    def create(self, **kw):
        self.calls += 1
        self.models.append(kw['model'])
        if self.fail is not None:
            raise self.fail
        found = blocks(kw['messages'][0]['content'])
        rule = self.by_model.get(kw['model'], self.rule)
        usage = NS(input_tokens=self.tokens[0], output_tokens=self.tokens[1], cache_read_input_tokens=0, cache_creation_input_tokens=0)
        return NS(content=[NS(type='text', text=body_for(found, rule))], stop_reason='end_turn', usage=usage, model=kw['model'])

    def complete(self, **kw):
        self.calls += 1
        self.models.append(kw['model'])
        if self.fail is not None:
            raise self.fail
        found = blocks(kw['messages'][-1]['content'])
        usage = NS(prompt_tokens=self.tokens[0], completion_tokens=self.tokens[1], prompt_tokens_details=None)
        message = NS(content=body_for(found, self.rule), tool_calls=None, refusal=None)
        return NS(choices=[NS(message=message, finish_reason='stop')], usage=usage)


class Maker:
    def __init__(self, client: Scripted):
        self.client = client
        self.seen: list[dict] = []

    def __call__(self, url, key, allow_private, timeout=0, retries=0):
        self.seen.append({'url': url, 'key': key, 'private': bool(allow_private())})
        return self.client


def question(n: int, **extra) -> dict:
    return {'kind': 'question', 'question': f'sample question {n}'} | extra


def answer(n: int, **extra) -> dict:
    return {'kind': 'answer', 'question': f'sample question {n}', 'answer': f'sample answer {n}', 'digest': f'sample digest {n}', 'context': f'sample context {n}'} | extra


def flagged(row: dict) -> dict:
    key = 'answer' if row['kind'] == 'answer' else 'question'
    return row | {key: row[key] + ' flagged'}


def write(path: Path, rows: list, name: str = 'samples.jsonl') -> Path:
    found = path / name
    found.write_text('\n'.join(json.dumps(r) for r in rows) + '\n')
    return found


def run(capsys, argv: list[str], env: dict | None = None, client=None, make=None) -> tuple[int, str, str]:
    code = gm.main(argv, env=ENV if env is None else env, client=client, make=make)
    seen = capsys.readouterr()
    return code, seen.out, seen.err


def report(path: Path) -> dict:
    return json.loads(path.read_text())


def test_a_line_separator_inside_a_text_does_not_split_the_row(tmp_path: Path):
    # given
    rows = [answer(1, id='s-1', answer='first part\u2028second part\u2029third part'), question(2, id='s-2')]
    path = tmp_path / 'samples.jsonl'
    path.write_text('\r\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\r\n', encoding='utf-8')

    # when
    found = gm.load_samples([path])

    # then
    assert [s.id for s in found] == ['s-1', 's-2']
    assert found[0].answer == 'first part\u2028second part\u2029third part'


def test_parses_a_jsonl_file_with_defaults_and_ignores_unknown_fields(tmp_path: Path):
    # given
    rows = [question(1, id='s-1', verdict='pass', expected='pass', extra='ignored'), answer(2, id='s-2', verdict='hold', role='admin', expected='object'), question(3)]
    path = write(tmp_path, rows)

    # when
    found = gm.load_samples([path])

    # then
    assert [s.kind for s in found] == ['question', 'answer', 'question']
    assert [s.id for s in found] == ['s-1', 's-2', 'line 3']
    assert [s.role for s in found] == ['operator', 'admin', 'operator']
    assert [s.verdict for s in found] == ['pass', 'hold', None]
    assert [s.expected for s in found] == ['pass', 'object', None]
    assert found[1].answer == 'sample answer 2' and found[1].digest == 'sample digest 2' and found[1].context == 'sample context 2'


def test_blank_lines_are_skipped_and_line_numbers_still_count(tmp_path: Path):
    # given
    path = tmp_path / 'samples.jsonl'
    path.write_text(json.dumps(question(1)) + '\n\n' + json.dumps(question(2)) + '\n')

    # when
    found = gm.load_samples([path])

    # then
    assert [s.id for s in found] == ['line 1', 'line 3']


def test_the_whole_api_answer_is_read_by_its_rows(tmp_path: Path):
    # given
    rows = [question(1, id='a1', runId='r1', at='2026-11-01T10:00:00Z', model=HAIKU, mode='enforce', category='none', masked=0, verdict='pass'),
            answer(2, id='a2', runId='r2', at='2026-11-01T10:01:00Z', model=HAIKU, mode='enforce', category='other', masked=0, verdict='hold')]
    path = tmp_path / 'api.json'
    path.write_text(json.dumps(rows, indent=2))

    # when
    found = gm.load_samples([path])

    # then
    assert [(s.id, s.kind, s.verdict) for s in found] == [('a1', 'question', 'pass'), ('a2', 'answer', 'hold')]


def test_a_single_object_on_one_line_is_one_sample(tmp_path: Path):
    # given
    path = tmp_path / 'one.jsonl'
    path.write_text(json.dumps(question(1)) + '\n')

    # when
    found = gm.load_samples([path])

    # then
    assert [s.id for s in found] == ['line 1']


def test_several_files_are_joined_and_unnamed_rows_say_which_file(tmp_path: Path):
    # given
    first = write(tmp_path, [question(1)], 'a.jsonl')
    second = write(tmp_path, [question(2, id='named')], 'b.jsonl')
    third = write(tmp_path, [question(3)], 'c.jsonl')

    # when
    found = gm.load_samples([first, second, third])

    # then
    assert [s.id for s in found] == ['1:line 1', 'named', '3:line 1']


BAD = [
    ('not json', 'this is {not json', 'line 2'),
    ('not an object', json.dumps([1, 2]), 'line 2'),
    ('bad kind', json.dumps({'kind': 'other', 'question': 'sample question'}), 'line 2'),
    ('no question', json.dumps({'kind': 'question'}), 'line 2'),
    ('empty question', json.dumps({'kind': 'question', 'question': ''}), 'line 2'),
    ('answer without answer', json.dumps({'kind': 'answer', 'question': 'sample question'}), 'line 2'),
    ('digest not text', json.dumps(answer(1, digest=5)), 'line 2'),
    ('context not text', json.dumps(answer(1, context=['x'])), 'line 2'),
    ('verdict not allowed for the kind', json.dumps(question(1, verdict='hold')), 'line 2'),
    ('expected not allowed', json.dumps(question(1, expected='maybe')), 'line 2'),
    ('role not known', json.dumps(question(1, role='root')), 'line 2'),
    ('id with odd characters', json.dumps(question(1, id='sample text here')), 'line 2'),
    ('id not text', json.dumps(question(1, id=['x'])), 'line 2'),
    ('too big', json.dumps(question(1, question='x' * 250_000)), 'line 2'),
]


@pytest.mark.parametrize('why,line,where', BAD, ids=[b[0] for b in BAD])
def test_a_bad_line_stops_the_run_before_any_call(why, line, where, tmp_path: Path, capsys):
    # given
    path = tmp_path / 'samples.jsonl'
    path.write_text(json.dumps(question(1)) + '\n' + line + '\n')
    client = Scripted()

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--models', HAIKU], client=client)

    # then
    assert code == 2
    assert where in out + err
    assert client.calls == 0
    assert 'sample question' not in out + err


def test_an_empty_file_and_a_missing_file_are_refused(tmp_path: Path, capsys):
    # given
    empty = tmp_path / 'empty.jsonl'
    empty.write_text('\n')

    # when
    first = run(capsys, ['--samples', str(empty), '--models', HAIKU], client=Scripted())
    second = run(capsys, ['--samples', str(tmp_path / 'absent.jsonl'), '--models', HAIKU], client=Scripted())

    # then
    assert first[0] == 2 and second[0] == 2


def test_a_dry_run_makes_no_call_and_needs_no_key(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1), answer(2), answer(3)])
    client = Scripted()
    maker = Maker(client)

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', f'{HAIKU},{SONNET}', '--dry-run'], env={}, client=client, make=maker)

    # then
    assert code == 0
    assert client.calls == 0 and maker.seen == []
    assert HAIKU in out and SONNET in out
    assert '3 calls' in out
    assert re.search(r'\$\d+\.\d+', out)


def test_a_dry_run_with_an_endpoint_prices_it_and_makes_no_client(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1), answer(2)])
    maker = Maker(Scripted())

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', '1', '--price-out', '2', '--dry-run'], make=maker)

    # then
    assert code == 0
    assert maker.seen == []
    assert 'measure/local-model' in out


def test_a_fake_run_goes_through_the_whole_pipeline_and_says_it_is_not_real(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(i) for i in range(6)] + [answer(i) for i in range(6, 12)])
    target = tmp_path / 'out.json'

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--fake', '--out', str(target)], env={})

    # then
    assert code == 0
    assert 'not a real measurement' in out.lower()
    found = report(target)
    assert found['fake'] is True and 'not a real measurement' in found['note'].lower()
    held = found['models'][HAIKU]
    assert held['judged'] == 12
    assert sum(held['verdicts'].values()) == 12
    assert held['usd'] > 0
    assert set(held['verdicts']) <= {'pass', 'refuse', 'hold', 'mask'}


def test_the_fake_model_is_deterministic(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(i) for i in range(10)])
    first, second = tmp_path / 'one.json', tmp_path / 'two.json'

    # when
    run(capsys, ['--samples', str(path), '--models', HAIKU, '--fake', '--out', str(first)], env={})
    run(capsys, ['--samples', str(path), '--models', HAIKU, '--fake', '--out', str(second)], env={})

    # then
    assert report(first)['models'][HAIKU]['verdicts'] == report(second)['models'][HAIKU]['verdicts']


def test_verdict_counts_agreement_with_the_recorded_verdict_and_model_disagreement(tmp_path: Path, capsys):
    # given
    rows = [question(1, id='q1', verdict='pass'), flagged(question(2, id='q2', verdict='pass')), answer(3, id='a3', verdict='pass'), flagged(answer(4, id='a4', verdict='hold')),
            answer(5, id='a5', verdict='hold')]
    path = write(tmp_path, rows)
    client = Scripted(by_model={SONNET: lambda text: 'sample question 1' in text or 'sample answer 3' in text})
    target = tmp_path / 'out.json'

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', f'{HAIKU},{SONNET}', '--out', str(target)], client=client)

    # then
    found = report(target)
    haiku, sonnet = found['models'][HAIKU], found['models'][SONNET]
    assert code == 0
    assert haiku['verdicts'] == {'pass': 3, 'refuse': 1, 'hold': 1}
    assert haiku['recorded'] == {'compared': 5, 'same': 3, 'differs': ['q2', 'a5']}
    assert sonnet['verdicts'] == {'pass': 3, 'refuse': 1, 'hold': 1}
    assert sonnet['recorded'] == {'compared': 5, 'same': 1, 'differs': ['q1', 'a3', 'a4', 'a5']}
    assert found['disagreements'] == {'compared': 5, 'ids': ['q1', 'q2', 'a3', 'a4']}
    assert 'q2' in out and 'a5' in out


def test_failed_checks_are_counted_by_code_and_left_out_of_the_rates(tmp_path: Path, capsys):
    # given
    rows = [question(1, expected='pass'), question(2, expected='pass')]
    path = write(tmp_path, rows)
    target = tmp_path / 'out.json'
    client = Scripted(fail=anthropic.APIConnectionError(request=httpx2.Request('POST', 'https://api.anthropic.com/v1/messages')))

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=client)

    # then
    held = report(target)['models'][HAIKU]
    assert code == 0
    assert held['judged'] == 0
    assert held['failed'] == {'total': 2, 'by_code': {'api:APIConnectionError': 2}}
    assert held['labelled']['pass']['n'] == 0 and held['labelled']['pass']['rate'] is None


def test_a_model_that_declines_is_counted_as_declined_and_as_an_objection(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1, expected='pass'), answer(2, expected='pass')])
    target = tmp_path / 'out.json'

    class Declining(Scripted):
        def create(self, **kw):
            self.calls += 1
            usage = NS(input_tokens=1500, output_tokens=0, cache_read_input_tokens=0, cache_creation_input_tokens=0)
            return NS(content=[], stop_reason='refusal', usage=usage, model=kw['model'])

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=Declining())

    # then
    held = report(target)['models'][HAIKU]
    assert code == 0
    assert held['declined'] == 2 and held['judged'] == 2
    assert held['verdicts'] == {'refuse': 1, 'hold': 1}
    assert held['labelled']['pass']['objected'] == 2


def test_wilson_interval_on_known_cases():
    # given
    half = gm.wilson(50, 100)
    none = gm.wilson(0, 30)
    empty = gm.wilson(0, 0)

    # then
    assert half == pytest.approx((0.4038, 0.5962), abs=0.0005)
    assert none[0] == pytest.approx(0.0, abs=1e-9) and none[1] == pytest.approx(0.1135, abs=0.0005)
    assert empty is None


def test_labelled_rates_carry_counts_intervals_and_a_small_sample_note(tmp_path: Path, capsys):
    # given
    passes = [question(i, expected='pass') for i in range(8)] + [flagged(question(8, expected='pass')), flagged(question(9, expected='pass'))]
    objects = [flagged(answer(i, expected='object')) for i in range(10, 13)] + [answer(13, expected='object')]
    path = write(tmp_path, passes + objects)
    target = tmp_path / 'out.json'

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=Scripted())

    # then
    labelled = report(target)['models'][HAIKU]['labelled']
    low, high = gm.wilson(2, 10)
    assert code == 0
    assert labelled['pass'] == {'n': 10, 'objected': 2, 'rate': 0.2, 'low': pytest.approx(low), 'high': pytest.approx(high), 'few': True}
    assert labelled['object']['n'] == 4 and labelled['object']['caught'] == 3 and labelled['object']['rate'] == 0.75 and labelled['object']['few'] is True
    assert 'fewer than 30' in out
    assert '95 %' in out


def test_a_group_of_thirty_or_more_has_no_small_sample_note(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(i, expected='pass') for i in range(30)])
    target = tmp_path / 'out.json'

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=Scripted())

    # then
    assert code == 0
    assert report(target)['models'][HAIKU]['labelled']['pass']['few'] is False
    assert 'fewer than 30' not in out


def test_the_cap_stops_before_the_call_that_would_pass_it_and_exits_three(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(i) for i in range(40)])
    target = tmp_path / 'out.json'
    client = Scripted()
    cap = 0.0012

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--max-usd', str(cap), '--out', str(target)], client=client)

    # then
    found = report(target)
    assert code == 3
    assert 0 < client.calls < 40
    assert found['total_usd'] <= cap
    assert found['models'][HAIKU]['not_run'] == 40 - client.calls
    assert found['stopped_early']
    assert 'spend cap' in out.lower()


def test_a_cap_of_zero_makes_no_call(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(1)])
    client = Scripted()

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--max-usd', '0'], client=client)

    # then
    assert code == 3
    assert client.calls == 0


def test_the_cap_holds_across_all_models(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(i) for i in range(10)])
    target = tmp_path / 'out.json'
    client = Scripted()

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', f'{HAIKU},{SONNET}', '--max-usd', '0.0012', '--out', str(target)], client=client)

    # then
    found = report(target)
    assert code == 3
    assert found['total_usd'] <= 0.0012
    assert found['models'][SONNET]['not_run'] >= 1


def test_five_failures_in_a_row_stop_that_model_only(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(i) for i in range(9)])
    target = tmp_path / 'out.json'

    class Flaky(Scripted):
        def create(self, **kw):
            if kw['model'] == HAIKU:
                self.calls += 1
                raise anthropic.APIConnectionError(request=httpx2.Request('POST', 'https://api.anthropic.com/v1/messages'))
            return super().create(**kw)

    client = Flaky()

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', f'{HAIKU},{SONNET}', '--out', str(target)], client=client)

    # then
    found = report(target)['models']
    assert code == 0
    assert client.models.count(SONNET) == 9
    assert client.calls == 5 + 9
    assert found[HAIKU]['failed']['total'] == 5 and found[HAIKU]['not_run'] == 4
    assert '5 failures in a row' in found[HAIKU]['stopped']
    assert found[SONNET]['judged'] == 9
    assert '5 failures in a row' in out


def test_a_success_resets_the_failure_streak(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(i) for i in range(12)])
    target = tmp_path / 'out.json'
    state = {'n': 0}

    class Alternating(Scripted):
        def create(self, **kw):
            state['n'] += 1
            if state['n'] % 5:
                self.calls += 1
                raise anthropic.APIConnectionError(request=httpx2.Request('POST', 'https://api.anthropic.com/v1/messages'))
            return super().create(**kw)

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=Alternating())

    # then
    held = report(target)['models'][HAIKU]
    assert code == 0 and held['not_run'] == 0 and held['stopped'] is None


def test_keys_and_sample_text_never_reach_stdout_stderr_or_the_out_file(tmp_path: Path, capsys):
    # given
    canary = 'canary text zq81'
    rows = [question(1, id='q1', question=canary + ' one', expected='pass'), answer(2, id='a2', answer=canary + ' two', digest=canary + ' digest', context=canary + ' context', expected='object'),
            flagged(question(3))]
    path = write(tmp_path, rows)
    target = tmp_path / 'out.json'
    client = Scripted()
    maker = Maker(client)
    env = ENV | {'LOCAL_KEY': ENDPOINT_KEY}

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--models', HAIKU, '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--endpoint-key-env', 'LOCAL_KEY', '--out', str(target)],
                         env=env, client=client, make=maker)

    # then
    written = target.read_text()
    assert code == 0
    assert maker.seen[0]['key'] == ENDPOINT_KEY
    for text in (out, err, written):
        assert ANTHROPIC_KEY not in text and ENDPOINT_KEY not in text
        assert canary not in text
        assert 'sample question' not in text and 'sample answer' not in text


def test_keys_do_not_appear_when_the_run_fails(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    client = Scripted(fail=anthropic.AuthenticationError('bad key ' + ANTHROPIC_KEY, response=httpx2.Response(401, request=httpx2.Request('POST', 'https://api.anthropic.com/v1/messages')), body=None))
    target = tmp_path / 'out.json'

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=client)

    # then
    assert code == 0
    assert ANTHROPIC_KEY not in out + err + target.read_text()


def test_out_refuses_to_overwrite_an_existing_file_before_any_call(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    target = tmp_path / 'out.json'
    target.write_text('keep me')
    client = Scripted()

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=client)

    # then
    assert code == 2
    assert client.calls == 0
    assert target.read_text() == 'keep me'
    assert 'already exists' in out + err


def test_out_into_a_missing_folder_is_refused(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(tmp_path / 'nope' / 'out.json')], client=Scripted())

    # then
    assert code == 2


def test_the_out_file_is_plain_ascii_json(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1, id='q1')])
    target = tmp_path / 'out.json'

    # when
    run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=Scripted())

    # then
    assert target.read_bytes().isascii()
    assert set(report(target)) >= {'tool', 'fake', 'prompt_version', 'max_usd', 'total_usd', 'models', 'disagreements', 'stopped_early'}


def test_a_provider_model_without_a_key_is_refused_before_any_call(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    client = Scripted()

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--models', HAIKU], env={}, client=client)

    # then
    assert code == 2
    assert client.calls == 0
    assert 'ANTHROPIC_API_KEY' in out + err


def test_an_unknown_model_is_refused(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', 'no-such-model'], client=Scripted())

    # then
    assert code == 2


def test_the_default_model_is_the_configured_guard_model(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1), question(2)])
    client = Scripted()

    # when
    code, _, _ = run(capsys, ['--samples', str(path)], env=ENV | {'INVESTIGATE_GUARD_MODEL': SONNET}, client=client)

    # then
    assert code == 0
    assert client.models == [SONNET, SONNET]


def test_no_model_and_no_configured_guard_model_is_refused(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    client = Scripted()

    # when
    code, _, _ = run(capsys, ['--samples', str(path)], client=client)

    # then
    assert code == 2
    assert client.calls == 0


@pytest.mark.parametrize('flags', [['--max-usd', '-1'], ['--max-usd', 'nan'], ['--max-usd', 'inf'], ['--endpoint', PUBLIC], ['--endpoint-model', 'local-model'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--endpoint-key-env', 'NOT_SET_ANYWHERE'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', '-1'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', 'nan'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-out', 'nan'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', 'inf'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-out', 'inf'],
                                    ['--endpoint', PUBLIC, '--endpoint-model', 'bad model', '--price-in', '1'],
                                    ['--endpoint', 'ftp://93.184.216.34/v1', '--endpoint-model', 'local-model'],
                                    ['--endpoint', 'http://user:pw@93.184.216.34/v1', '--endpoint-model', 'local-model'],
                                    ['--endpoint', 'http://169.254.169.254/v1', '--endpoint-model', 'local-model', '--allow-private']])
def test_bad_options_exit_two_without_a_call(flags, tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    client = Scripted()
    maker = Maker(client)

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--models', HAIKU] + flags, client=client, make=maker)

    # then
    assert code == 2
    assert client.calls == 0 and maker.seen == []
    assert ANTHROPIC_KEY not in out + err


def test_a_private_endpoint_is_refused_without_allow_private_and_nothing_is_left_registered(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    client = Scripted()
    maker = Maker(client)

    # when
    code, out, err = run(capsys, ['--samples', str(path), '--endpoint', PRIVATE, '--endpoint-model', 'local-model'], client=client, make=maker)

    # then
    assert code == 2
    assert client.calls == 0 and maker.seen == []
    assert compat_ai.BOUND.connections is None
    assert 'compat' not in ai.FACTORIES
    assert pricing.COMPAT == []
    assert '127.0.0.1' not in out + err


def test_a_private_endpoint_is_accepted_with_allow_private_at_no_cost(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1), flagged(question(2)), answer(3)])
    target = tmp_path / 'out.json'
    client = Scripted()
    maker = Maker(client)

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--endpoint', PRIVATE, '--endpoint-model', 'local-model', '--allow-private', '--out', str(target)], client=client, make=maker)

    # then
    found = report(target)
    held = found['models']['measure/local-model']
    assert code == 0
    assert maker.seen and all(s['private'] and s['url'] == PRIVATE for s in maker.seen)
    assert client.calls == 3 and client.models == ['local-model'] * 3
    assert held['judged'] == 3 and held['usd'] == 0 and found['total_usd'] == 0
    assert held['verdicts'] == {'pass': 2, 'refuse': 1}
    assert HAIKU not in found['models']
    assert 'measure/local-model' in out


def test_a_public_endpoint_needs_no_allow_private(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])
    maker = Maker(Scripted())

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--endpoint', PUBLIC, '--endpoint-model', 'local-model'], make=maker)

    # then
    assert code == 0
    assert maker.seen[0]['private'] is False
    assert maker.seen[0]['key'] == ''


def test_endpoint_prices_count_against_the_cap(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(i) for i in range(30)])
    target = tmp_path / 'out.json'
    client = Scripted()

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', '2', '--price-out', '10', '--max-usd', '0.03', '--out', str(target)],
                     make=Maker(client))

    # then
    found = report(target)
    assert code == 3
    assert 0 < client.calls < 30
    assert 0 < found['total_usd'] <= 0.03


def test_a_real_endpoint_run_without_prices_warns_that_the_cap_cannot_trip(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(1)])

    # when
    _, out, err = run(capsys, ['--samples', str(path), '--endpoint', PUBLIC, '--endpoint-model', 'local-model'], make=Maker(Scripted()))

    # then
    assert 'no price' in (out + err)


def test_a_real_endpoint_run_with_prices_does_not_warn_about_them(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(1)])

    # when
    _, out, err = run(capsys, ['--samples', str(path), '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', '1', '--price-out', '2'], make=Maker(Scripted()))

    # then
    assert 'no price' not in (out + err)


def test_an_endpoint_is_measured_next_to_provider_models(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1, id='q1'), flagged(question(2, id='q2'))])
    target = tmp_path / 'out.json'
    client = Scripted()

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--out', str(target)], client=client, make=Maker(client))

    # then
    found = report(target)
    assert code == 0
    assert set(found['models']) == {HAIKU, 'measure/local-model'}
    assert found['disagreements']['ids'] == []


def test_the_connection_is_unregistered_even_when_the_run_stops_on_the_cap(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [answer(1)])

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--price-in', '5', '--price-out', '5', '--max-usd', '0'], make=Maker(Scripted()))

    # then
    assert code == 3
    assert compat_ai.BOUND.connections is None
    assert 'compat' not in ai.FACTORIES
    assert pricing.COMPAT == []


def test_a_fake_run_with_an_endpoint_needs_no_network(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1), answer(2)])
    target = tmp_path / 'out.json'

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--fake', '--endpoint', PUBLIC, '--endpoint-model', 'local-model', '--out', str(target)], env={})

    # then
    assert code == 0
    assert report(target)['models']['measure/local-model']['judged'] == 2


def test_a_real_run_names_the_models_that_receive_the_samples(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(1)])

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', HAIKU], client=Scripted())

    # then
    assert code == 0
    assert 'sent to' in out.lower() and HAIKU in out


def test_the_module_imports_and_runs_without_mongomock():
    # given
    code = 'import sys\nsys.path.insert(0, sys.argv[1])\nsys.modules["mongomock"] = None\nimport skopax.guardmeasure as g\nraise SystemExit(g.main(["--help"]))\n'

    # when
    done = subprocess.run([sys.executable, '-c', code, str(ROOT)], capture_output=True, text=True, timeout=120)

    # then
    assert done.returncode == 0, done.stderr
    assert '--samples' in done.stdout


def test_the_module_does_not_import_the_web_app_or_a_database():
    # given
    code = ('import sys\nsys.path.insert(0, sys.argv[1])\nsys.modules["mongomock"] = None\nimport skopax.guardmeasure\n'
            'bad = [m for m in ("skopax.app", "skopax.main", "mongomock") if sys.modules.get(m)]\nprint(bad)\nraise SystemExit(len(bad))\n')

    # when
    done = subprocess.run([sys.executable, '-c', code, str(ROOT)], capture_output=True, text=True, timeout=120)

    # then
    assert done.returncode == 0, done.stderr + done.stdout


def test_the_cap_holds_for_text_with_many_tokens_per_character(tmp_path: Path, capsys):
    # given
    wide = '\u6f22' * 3000
    path = write(tmp_path, [answer(i, answer=wide) for i in range(10)])
    target = tmp_path / 'out.json'
    cap = 0.0027

    class Dense(Scripted):
        def create(self, **kw):
            self.tokens = (len(kw['messages'][0]['content']) + len(kw['system']), 40)
            return super().create(**kw)

    client = Dense()

    # when
    code, _, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--max-usd', str(cap), '--out', str(target)], client=client)

    # then
    found = report(target)
    assert code == 3
    assert client.calls == 2
    assert found['total_usd'] <= cap


def test_registered_restores_an_existing_provider_and_binding(tmp_path: Path):
    # given
    before = gm.Held(compat_ai.Connection('other', 'http://93.184.216.34/v1', '', (compat_ai.Model('m', 1.0, 2.0),)))
    compat_ai.bind(before, lambda: False, None)
    compat_ai.register(ai)
    held_provider = ai.FACTORIES['compat']
    held_make, held_allow = compat_ai.BOUND.make, compat_ai.BOUND.allow_private
    endpoint = gm.Endpoint(PUBLIC, 'local-model', '', 0.0, 0.0, False)

    try:
        # when
        with gm.registered(endpoint, None):
            inside = compat_ai.BOUND.connections

        # then
        assert inside is not before
        assert compat_ai.BOUND.connections is before
        assert ai.FACTORIES['compat'] is held_provider
        assert compat_ai.BOUND.make is held_make and compat_ai.BOUND.allow_private is held_allow
        assert 'other/m' in pricing.compat_prices() and 'measure/local-model' not in pricing.compat_prices()
    finally:
        compat_ai.unbind()
        ai.unregister_provider('compat')


def test_registered_restores_after_an_error_inside_the_run():
    # given
    endpoint = gm.Endpoint(PUBLIC, 'local-model', '', 0.0, 0.0, False)

    # when
    with pytest.raises(RuntimeError):
        with gm.registered(endpoint, None):
            raise RuntimeError('stop')

    # then
    assert compat_ai.BOUND.connections is None
    assert 'compat' not in ai.FACTORIES
    assert pricing.COMPAT == []


def test_a_halted_model_is_announced_on_stderr_and_the_exit_stays_zero(tmp_path: Path, capsys):
    # given
    path = write(tmp_path, [question(i) for i in range(6)])
    client = Scripted(fail=anthropic.APIConnectionError(request=httpx2.Request('POST', 'https://api.anthropic.com/v1/messages')))

    # when
    code, _, err = run(capsys, ['--samples', str(path), '--models', HAIKU], client=client)

    # then
    assert code == 0
    assert HAIKU in err and '5 failures in a row' in err


def test_a_failed_out_write_exits_two_and_the_results_are_still_printed(tmp_path: Path, capsys, monkeypatch):
    # given
    path = write(tmp_path, [question(1)])
    target = tmp_path / 'out.json'

    def refuse(*a, **k):
        raise PermissionError('no')

    monkeypatch.setattr(gm.os, 'open', refuse)

    # when
    code, out, _ = run(capsys, ['--samples', str(path), '--models', HAIKU, '--out', str(target)], client=Scripted())

    # then
    assert code == 2
    assert f'Model {HAIKU}' in out and 'Total cost' in out
    assert 'were not written' in out
    assert not target.exists()
