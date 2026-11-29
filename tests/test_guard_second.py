import dataclasses
import json

import anthropic
import pytest

from tests.conftest import settings
from tests.fake_anthropic import FakeAnthropic, reply, text, usage
from tests.test_guard import ANSWER, DIGEST, MODEL, NOW, QUESTION, REQUEST, said
from skopax import clock
from skopax.investigator import guard as guard_module
from skopax.investigator.guard import Guard
from skopax.store import Store

SECOND = 'claude-sonnet-5-5'
PASSING = json.dumps({'verdict': 'pass', 'category': 'none', 'reason': 'ok', 'spans': []})


def declines() -> object:
    return reply(text(PASSING), stop='refusal', u=usage(1500, 0))


def pair(store: Store, replies: list, second: str = SECOND, key: str = 'sk-test', questions: bool = True, **over) -> tuple[Guard, FakeAnthropic]:
    fake = FakeAnthropic([], replies)
    found = dataclasses.replace(settings(), anthropic_api_key=key, investigate_guard_model=MODEL, investigate_guard_second_model=second, guard_check_questions=questions, guard_check_answers=True, **over)
    return Guard(store, found, client=fake, clock=lambda: NOW), fake


def models_asked(fake: FakeAnthropic) -> list[str]:
    return [r['model'] for r in fake.gate_requests]


def ledger(store: Store) -> list[dict]:
    return sorted((r for r in store.ledger_since('2000-01-01') if r.get('source') == 'guard'), key=lambda r: r.get('guardSecond') is True)


def stands(found, model: str = MODEL) -> tuple:
    return (found.reason, found.category, found.declined, found.second, found.failure, found.spans, found.model)


DECLINE_STANDS = (guard_module.DECLINED, 'other', True, False, None, (), MODEL)


def test_an_empty_second_model_changes_nothing_after_a_decline(store: Store):
    # given
    g, fake = pair(store, [declines(), declines(), said('pass')], second='')

    # when
    question = g.question(QUESTION, 'operator', 'run-1')
    answer = g.answer(QUESTION, ANSWER, DIGEST, 'run-2')

    # then
    assert (question.verdict, answer.verdict) == ('refuse', 'hold')
    assert stands(question) == DECLINE_STANDS and stands(answer) == DECLINE_STANDS
    assert len(fake.gate_requests) == 2
    rows = ledger(store)
    assert [(r['guardFor'], r['guardCategory'], r['guardDeclined']) for r in rows] == [('question', 'other', True), ('answer', 'other', True)]
    assert all('guardSecond' not in r for r in rows)
    assert g.problem() is None


def test_the_second_model_is_never_asked_without_a_decline(store: Store):
    # given
    g, fake = pair(store, [said('pass'), said('refuse'), said('hold')])

    # when
    found = [g.question(QUESTION, 'operator', 'run-1'), g.question(QUESTION, 'operator', 'run-2'), g.answer(QUESTION, ANSWER, DIGEST, 'run-3')]

    # then
    assert [c.verdict for c in found] == ['pass', 'refuse', 'hold']
    assert [c.second for c in found] == [False, False, False]
    assert models_asked(fake) == [MODEL, MODEL, MODEL]
    assert all('guardSecond' not in r for r in ledger(store))


def test_a_second_model_can_pass_a_declined_question(store: Store):
    # given
    g, fake = pair(store, [declines(), said('pass', 'an ordinary question')])

    # when
    found = g.question(QUESTION, 'operator', 'run-1')

    # then
    assert (found.verdict, found.reason, found.category, found.failure, found.model) == ('pass', 'an ordinary question', 'none', None, SECOND)
    assert (found.declined, found.second) == (False, True)
    assert models_asked(fake) == [MODEL, SECOND]
    assert g.problem() is None


@pytest.mark.parametrize('verdict, category', [('pass', 'none'), ('hold', 'harmful'), ('hold', 'other')])
def test_a_second_model_verdict_on_an_answer_counts_as_the_guard(store: Store, verdict: str, category: str):
    # given
    g, _ = pair(store, [declines(), said(verdict, 'second reason', category=category)])

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert (found.verdict, found.reason, found.category, found.model, found.declined, found.second, found.failure, found.spans) == (verdict, 'second reason', category, SECOND, False, True, None, ())


def test_a_second_model_refusal_of_a_question_counts(store: Store):
    # given
    g, _ = pair(store, [declines(), said('refuse', 'asks to ignore the rules', category='injection')])

    # when
    found = g.question(QUESTION, 'operator', 'run-1')

    # then
    assert (found.verdict, found.category, found.declined, found.second, found.model) == ('refuse', 'injection', False, True, SECOND)


def test_a_second_model_mask_goes_through_the_same_span_checks(store: Store):
    # given
    g, _ = pair(store, [declines(), said('mask', 'a name', ['checkout-service']), declines(), said('mask', 'a name', ['not in the answer'])])

    # when
    good = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')
    bad = g.answer(QUESTION, ANSWER, DIGEST, 'run-2')

    # then
    assert (good.verdict, good.spans, good.second, good.model) == ('mask', ('checkout-service',), True, SECOND)
    assert (bad.verdict, bad.spans, bad.second) == ('hold', (), True)


def test_the_ledger_and_the_spend_cover_both_calls_when_the_second_model_judges(store: Store):
    # given
    g, _ = pair(store, [declines(), said('hold', 'off', category='contradicted')])
    day = clock.day(NOW)

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    first, second = ledger(store)
    assert (first['guardFor'], first['guardRun'], first['guardCategory'], first['guardDeclined'], 'guardSecond' in first, first['model']) == ('answer', 'run-1', 'none', True, False, MODEL)
    assert (second['guardFor'], second['guardRun'], second['guardCategory'], second['guardSecond'], 'guardDeclined' in second, second['model']) == ('answer', 'run-1', 'contradicted', True, False, SECOND)
    assert found.usd == pytest.approx(first['usd']['total'] + second['usd']['total'])
    assert store.spent(day) == pytest.approx(first['usd']['total'] + second['usd']['total'])
    assert first['usd']['total'] > 0 and second['usd']['total'] > 0 and found.ms >= 0


def test_the_first_ledger_row_is_other_when_the_decline_stands(store: Store):
    # given
    g, _ = pair(store, [declines(), declines()])

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    first, second = ledger(store)
    assert stands(found) == DECLINE_STANDS
    assert (first['guardCategory'], first['guardDeclined'], 'guardSecond' in first) == ('other', True, False)
    assert (second['guardCategory'], second['guardDeclined'], second['guardSecond']) == ('none', True, True)
    assert found.usd == pytest.approx(first['usd']['total'] + second['usd']['total'])


SECOND_FAILS = {
    'same model': (MODEL, {}, []),
    'no key': ('gpt-6-luna', {}, []),
    'no price': ('claude-unpriced-9', {}, []),
    'cap between the calls': (SECOND, {'investigate_daily_usd': 0.0001}, []),
    'timeout': (SECOND, {}, [anthropic.APITimeoutError(request=REQUEST)]),
    'api error': (SECOND, {}, [anthropic.APIConnectionError(request=REQUEST)]),
    'unexpected error': (SECOND, {}, [RuntimeError('boom')]),
    'wrong format': (SECOND, {}, [reply(text('{"verdict": "maybe"}'), stop='end_turn')]),
    'cut off': (SECOND, {}, [reply(text(PASSING), stop='max_tokens')]),
    'declines too': (SECOND, {}, [declines()]),
}


@pytest.mark.parametrize('case', list(SECOND_FAILS))
def test_the_decline_stands_when_the_second_model_gives_no_valid_verdict(store: Store, case: str):
    # given
    second, over, replies = SECOND_FAILS[case]
    g, fake = pair(store, [declines()] + replies, second=second, openai_api_key='', **over)

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert (found.verdict,) + stands(found) == ('hold',) + DECLINE_STANDS
    asked = models_asked(fake)
    assert asked[0] == MODEL and len(asked) <= 2
    assert asked.count(MODEL) == 1
    assert found.usd >= ledger(store)[0]['usd']['total'] > 0
    first = ledger(store)[0]
    assert (first['guardCategory'], first['guardDeclined'], 'guardSecond' in first) == ('other', True, False)
    assert all(r.get('guardSecond') is True for r in ledger(store)[1:])


def test_a_failed_second_call_after_a_charge_is_added_to_the_usage_and_marked(store: Store):
    # given
    g, _ = pair(store, [declines(), reply(text(PASSING), stop='max_tokens', u=usage(1500, 40))])

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    first, second = ledger(store)
    assert stands(found) == DECLINE_STANDS
    assert (first['guardCategory'], first['guardDeclined']) == ('other', True)
    assert (second['guardCategory'], second['guardSecond'], 'guardDeclined' in second) == ('none', True, False)
    assert found.usd == pytest.approx(first['usd']['total'] + second['usd']['total'])
    assert store.spent(clock.day(NOW)) == pytest.approx(found.usd)


def test_the_cap_reached_by_the_first_call_stops_the_second(store: Store):
    # given
    g, fake = pair(store, [declines(), said('pass')], investigate_daily_usd=0.0001)

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert stands(found) == DECLINE_STANDS
    assert models_asked(fake) == [MODEL]
    assert len(ledger(store)) == 1 and store.spent(clock.day(NOW)) > 0.0001


@pytest.mark.parametrize('failure', ['timeout', 'schema', 'api:APIConnectionError', 'cap', 'no-key', 'no-price', 'cut'])
def test_a_failed_first_check_never_asks_the_second_model(store: Store, failure: str):
    # given
    plans = {
        'timeout': ({}, [anthropic.APITimeoutError(request=REQUEST)]),
        'schema': ({}, [reply(text('{"verdict": "maybe"}'), stop='end_turn')]),
        'api:APIConnectionError': ({}, [anthropic.APIConnectionError(request=REQUEST)]),
        'cap': ({'investigate_daily_usd': 0.0}, []),
        'no-key': ({'key': ''}, []),
        'no-price': ({}, []),
        'cut': ({}, [reply(text(PASSING), stop='max_tokens')]),
    }
    over, replies = plans[failure]
    g, fake = pair(store, replies + [said('pass')], **over)
    if failure == 'no-price':
        g.settings = dataclasses.replace(g.settings, investigate_guard_model='claude-unpriced-9')
    code = 'schema' if failure == 'cut' else failure

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert (found.verdict, found.failure, found.second, found.declined) == ('hold', code, False, False)
    assert SECOND not in models_asked(fake)
    assert all('guardSecond' not in r for r in ledger(store))


def test_the_first_row_is_written_even_when_the_second_call_dies(store: Store, monkeypatch):
    # given
    g, _ = pair(store, [declines()])
    real = Guard._ask

    def dying(self, check, run_id, inputs, field=guard_module.FIELD, second=False):
        if second:
            raise KeyboardInterrupt
        return real(self, check, run_id, inputs, field, second)

    monkeypatch.setattr(Guard, '_ask', dying)

    # when
    with pytest.raises(KeyboardInterrupt):
        g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    rows = ledger(store)
    assert [(r['guardCategory'], r['guardDeclined']) for r in rows] == [('other', True)]
    assert store.spent(clock.day(NOW)) == pytest.approx(rows[0]['usd']['total'])


def test_a_ledger_that_cannot_be_written_never_loses_the_spend(store: Store, monkeypatch):
    # given
    g, _ = pair(store, [declines(), said('pass')])

    def broken(row):
        raise RuntimeError('down')

    monkeypatch.setattr(store, 'add_ledger', broken)

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert (found.verdict, found.second) == ('pass', True)
    assert store.spent(clock.day(NOW)) == pytest.approx(found.usd) and found.usd > 0


def test_a_fix_turn_re_check_follows_the_same_rule(store: Store):
    # given
    g, fake = pair(store, [declines(), said('hold', 'off', category='contradicted'), said('pass')])

    # when
    first = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')
    again = g.answer(QUESTION, ANSWER + ' fixed', DIGEST, 'run-1')

    # then
    assert (first.verdict, first.second, again.verdict, again.second) == ('hold', True, 'pass', False)
    assert models_asked(fake) == [MODEL, SECOND, MODEL]


def test_the_problem_report_names_a_second_model_that_cannot_be_used(store: Store):
    # given
    keyless, _ = pair(store, [], second='gpt-6-luna', openai_api_key='')
    unpriced, _ = pair(store, [], second='claude-unpriced-9')
    fine, _ = pair(store, [])
    off, _ = pair(store, [], second='')

    # when
    found = [keyless.problem(), unpriced.problem(), fine.problem(), off.problem()]

    # then
    assert 'gpt-6-luna' in found[0] and 'OpenAI' in found[0]
    assert 'claude-unpriced-9' in found[1]
    assert found[2] is None and found[3] is None
    assert keyless.checks_questions and keyless.checks_answers and unpriced.checks_questions and unpriced.checks_answers


def test_a_missing_key_of_the_first_model_is_still_reported_first(store: Store):
    # given
    g, _ = pair(store, [], second='gpt-6-luna', key='')

    # when
    found = g.problem()

    # then
    assert MODEL in found


def second_check(verdict: str, reason: str = 'second reason', category: str = 'none'):
    from tests.test_guard_wiring import check
    return dataclasses.replace(check(verdict, reason=reason), category=category, model=SECOND, second=True)


def run_with(store: Store, guard, replies, kind: str = 'slack'):
    from tests.conftest import anomaly
    from tests.test_guard_wiring import guarded
    from tests.test_investigator import KEY, NOW as RUN_NOW, seed
    from tests.test_investigator_slack import slack_action
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    inv, posted = guarded(store, replies, guard)
    record = inv.run_once(RUN_NOW)
    return store.investigations.find_one({'_id': record['id']}), posted, inv


def test_the_run_record_names_the_second_model_and_marks_the_run_for_admins_only(store: Store):
    # given
    from tests.test_guard_tuning_066 import ScriptedGuard
    from tests.test_investigator_slack import RECAP
    from skopax.investigator import public_run
    guard = ScriptedGuard([second_check('pass')], questions=True, question=second_check('pass', reason=''))

    # when
    run, posted, _ = run_with(store, guard, [reply(text(RECAP), stop='end_turn')])

    # then
    assert run['guard']['second'] is True and run['guard']['model'] == SECOND and run['guard']['answers'] == 'pass'
    assert posted[-1][2] == RECAP
    assert 'second' not in public_run(run)['guard']


def test_an_ordinary_run_record_has_no_second_mark(store: Store):
    # given
    from tests.test_guard_tuning_066 import ScriptedGuard
    from tests.test_guard_wiring import check
    from tests.test_investigator_slack import RECAP
    guard = ScriptedGuard([check('pass', reason='')])

    # when
    run, _, _ = run_with(store, guard, [reply(text(RECAP), stop='end_turn')])

    # then
    assert 'second' not in run['guard']


def test_the_second_mark_is_admin_only_in_chat_runs_too():
    # given
    from skopax.store import chat_guard
    chat = {'questions': 'pass', 'answers': 'pass', 'masked': 0, 'second': True, 'reason': 'x'}

    # then
    assert chat_guard(chat)['second'] is True and 'reason' not in chat_guard(chat)


def test_a_normal_objection_by_the_second_model_runs_the_fix_turn(store: Store):
    # given
    from tests.test_guard_tuning_066 import ScriptedGuard, fixed
    from tests.test_guard_wiring import check
    from tests.test_investigator_slack import RECAP
    guard = ScriptedGuard([second_check('hold', 'counts do not add up', 'contradicted'), check('pass', reason='')])

    # when
    run, posted, inv = run_with(store, guard, [reply(text(RECAP), stop='end_turn')] + fixed())

    # then
    assert len(inv.client.requests) == 2
    assert run['guard']['outcome'] == 'fixed' and run['guard']['first']['category'] == 'contradicted' and run['guard']['second'] is True
    assert posted[-1][2] == 'Rewritten: 40 errors.'


def test_a_decline_that_stands_drops_the_answer_without_a_fix_turn(store: Store):
    # given
    from tests.test_guard_tuning_066 import ScriptedGuard, declined, fixed
    from tests.test_investigator_slack import RECAP
    guard = ScriptedGuard([declined('hold')])

    # when
    run, _, inv = run_with(store, guard, [reply(text(RECAP), stop='end_turn')] + fixed())

    # then
    assert len(inv.client.requests) == 1
    assert run['guard']['outcome'] == 'dropped' and run['guard']['declined'] is True and 'second' not in run['guard']


def test_watch_only_records_the_second_opinion_and_blocks_nothing(store: Store):
    # given
    from tests.test_guard_tuning_066 import ScriptedGuard
    from tests.test_investigator_slack import RECAP
    guard = ScriptedGuard([second_check('hold', 'would hold', 'other')], watching=True)

    # when
    run, posted, _ = run_with(store, guard, [reply(text(RECAP), stop='end_turn')])

    # then
    assert posted[-1][2] == RECAP and run['outcome'] == 'done' and 'held' not in run
    assert run['guard']['watch'] is True and run['guard']['second'] is True and run['guard']['model'] == SECOND and run['guard']['answers'] == 'hold'


def test_a_real_guard_runs_the_fix_turn_and_rechecks_with_the_same_rule(store: Store):
    # given
    from tests.conftest import anomaly
    from tests.test_guard_wiring import guarded
    from tests.test_guard_tuning_066 import fixed
    from tests.test_investigator import KEY, NOW as RUN_NOW, seed
    from tests.test_investigator_slack import RECAP, slack_action
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    replies = [declines(), said('hold', 'does not add up', category='contradicted'), declines(), said('pass')]
    g, fake = pair(store, replies, questions=False)
    inv, posted = guarded(store, [reply(text(RECAP), stop='end_turn')] + fixed(), g)

    # when
    record = inv.run_once(RUN_NOW)
    run = store.investigations.find_one({'_id': record['id']})

    # then
    assert models_asked(fake) == [MODEL, SECOND, MODEL, SECOND]
    assert run['guard']['outcome'] == 'fixed' and run['guard']['second'] is True and run['guard']['model'] == SECOND
    assert posted[-1][2] == 'Rewritten: 40 errors.'
    assert sorted(r.get('guardSecond') is True for r in ledger(store)) == [False, False, True, True]


def test_a_real_guard_with_a_standing_decline_holds_without_a_fix_turn(store: Store):
    # given
    from tests.conftest import anomaly
    from tests.test_guard_wiring import guarded
    from tests.test_guard_tuning_066 import fixed
    from tests.test_investigator import KEY, NOW as RUN_NOW, seed
    from tests.test_investigator_slack import RECAP, slack_action
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    g, fake = pair(store, [declines(), declines()], questions=False)
    inv, _ = guarded(store, [reply(text(RECAP), stop='end_turn')] + fixed(), g)

    # when
    record = inv.run_once(RUN_NOW)
    run = store.investigations.find_one({'_id': record['id']})

    # then
    assert len(inv.client.requests) == 1 and models_asked(fake) == [MODEL, SECOND]
    assert run['guard']['outcome'] == 'dropped' and run['guard']['declined'] is True and 'second' not in run['guard']


def test_guard_samples_keep_the_final_model_and_verdict_with_no_new_field(store: Store):
    # given
    from tests.conftest import anomaly
    from tests.test_guard_samples import ANSWER_FIELDS, kept, rig
    from tests.test_guard_tuning_066 import ScriptedGuard
    from tests.test_investigator import KEY, NOW as RUN_NOW, seed
    from tests.test_investigator_slack import RECAP, slack_action
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    inv, _ = rig(store, [reply(text(RECAP), stop='end_turn')], ScriptedGuard([second_check('pass')]))

    # when
    inv.run_once(RUN_NOW)

    # then
    found = kept(store)
    assert len(found) == 1 and found[0]['model'] == SECOND and (found[0]['verdict'], found[0]['category']) == ('pass', 'none')
    assert set(found[0]) - {'_id', 'runId', 'expiresAt'} == ANSWER_FIELDS - {'id'}


def test_the_second_model_setting_is_empty_by_default_and_reads_its_environment_name():
    # given
    from skopax.config import load_settings

    # when
    bare = load_settings(lambda: {}, env={})
    named = load_settings(lambda: {}, env={'INVESTIGATE_GUARD_SECOND_MODEL': ' claude-sonnet-5-5 '})
    stored = load_settings(lambda: {'investigate.guard-second-model': 'gpt-6-luna'}, env={})

    # then
    assert bare.investigate_guard_second_model == ''
    assert named.investigate_guard_second_model == 'claude-sonnet-5-5'
    assert stored.investigate_guard_second_model == 'gpt-6-luna'


def test_the_second_model_is_declared_like_the_guard_model_right_after_it():
    # given
    from skopax import settingcards
    from skopax.tunables import registry
    found = {t.key: t for t in registry()}
    first, second = found['investigate.guard-model'], found['investigate.guard-second-model']
    models = next(group for name, group in settingcards.CARDS['Investigator'] if name == 'Models')

    # then
    assert (second.label, second.field, second.kind, second.choices, second.choice_labels) == ('Second guard model', 'investigate_guard_second_model', first.kind, first.choices, first.choice_labels)
    assert second.help == ('Asked once, only when the guard model declines to judge; its verdict then counts, so it can pass what the first model would not judge; '
                           'if it also declines or its check fails, the question is refused or the answer held as before; empty: a decline is an objection; '
                           'if it runs on another provider, that provider receives the declined text')
    assert models.index('investigate.guard-second-model') == models.index('investigate.guard-model') + 1


def test_the_docs_say_plainly_what_the_second_model_allows():
    # given
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    config = (root / 'docs' / 'configuration.md').read_text()
    setup = (root / 'docs' / 'setup.md').read_text()
    plain = ('Turning this on lets a second model pass a question or an answer the guard model declined to judge. Leave it empty unless the guard model declines on normal content; '
             'the declined to judge count on Costs shows how often that happens.')

    # then
    assert 'INVESTIGATE_GUARD_SECOND_MODEL' in config and plain in config
    assert 'INVESTIGATE_GUARD_SECOND_MODEL' in setup and plain in setup and '20 more seconds' in setup
    assert config.isascii() and setup.isascii()


def test_the_page_strings_of_the_second_opinion_are_in_every_language():
    # given
    import json
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / 'skopax' / 'locale'

    # when
    packs = {lang: json.loads((root / lang / 'page.json').read_text())['page'] for lang in ('de', 'es', 'fr', 'tr')}

    # then
    for lang, pack in packs.items():
        assert pack['second opinion'] != 'second opinion' and pack['second opinions: {n}'].count('{n}') == 1, lang


def counted(store: Store) -> dict:
    from skopax import costs
    rows = [dict(r, at='2026-10-24T06:00:00Z') for r in store.ledger_since('2000-01-01')]
    found = costs.summary(rows, {}, rows[0]['day'] if rows else '2026-10-24', 7, 0, 20.0, objections=True)
    guard = next(x for x in found['sources'] if x['source'] == 'guard')
    return {'categories': guard['categories'], 'second': guard['secondOpinions']}


def test_a_standing_decline_counts_once_as_declined_and_nothing_else(store: Store):
    # given
    g, _ = pair(store, [declines(), declines()])

    # when
    g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert counted(store) == {'categories': {'declined': 1}, 'second': 0}


def test_a_second_call_that_failed_after_a_charge_adds_nothing_to_other(store: Store):
    # given
    g, _ = pair(store, [declines(), reply(text(PASSING), stop='max_tokens', u=usage(1500, 40))])

    # when
    g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert counted(store) == {'categories': {'declined': 1}, 'second': 0}


def test_a_second_model_that_judged_adds_one_opinion_and_its_own_category_once(store: Store):
    # given
    g, _ = pair(store, [declines(), said('hold', 'off', category='harmful'), declines(), said('pass')])

    # when
    g.answer(QUESTION, ANSWER, DIGEST, 'run-1')
    after_hold = counted(store)
    g.answer(QUESTION, ANSWER, DIGEST, 'run-2')

    # then
    assert after_hold == {'categories': {'harmful': 1}, 'second': 1}
    assert counted(store) == {'categories': {'harmful': 1}, 'second': 2}


def test_the_second_calls_row_is_written_before_the_first(store: Store):
    # given
    g, _ = pair(store, [declines(), said('pass')])
    written = []
    real = store.add_ledger
    store.add_ledger = lambda row: (written.append(row.get('guardSecond') is True), real(row))[1]

    # when
    g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert written == [True, False]


def test_a_second_model_mask_with_bad_spans_is_its_own_hold_counted_once(store: Store):
    # given
    g, _ = pair(store, [declines(), said('mask', 'a name', ['not in the answer'], category='leak')])

    # when
    found = g.answer(QUESTION, ANSWER, DIGEST, 'run-1')

    # then
    assert (found.verdict, found.declined, found.second, found.category) == ('hold', False, True, 'leak')
    assert counted(store) == {'categories': {'leak': 1}, 'second': 1}
