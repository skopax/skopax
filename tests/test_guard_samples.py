import dataclasses
import datetime as dt
import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, anomaly, ready_app, settings
from tests.fake_anthropic import FakeAnthropic, reply, text, tool
from tests.test_auth import sso_settings
from tests.test_chat import chat_action
from tests.test_guard_tuning_066 import ScriptedGuard, fixed
from tests.test_guard_wiring import ADMINS, FakeGuard, answered, check, guarded, noted
from tests.test_investigator import KEY, NOW, seed
from tests.test_investigator_slack import RECAP, slack_action
from tests.test_read_gate import login_cookie
from skopax import messages
from skopax.auth import SESSION_COOKIE
from skopax.config import load_settings
from skopax.investigator import samples
from skopax.investigator.guard import CUT, DIGEST_MAX
from skopax.store import Store
from skopax.tunables import registry
from skopax.users import Users

ASKER = 'nina.white@example.com'
OPERATOR = 'olga.page@example.com'
ROOT = Path(__file__).resolve().parent.parent
ANSWER_FIELDS = {'id', 'at', 'kind', 'model', 'mode', 'verdict', 'category', 'masked', 'question', 'answer', 'digest', 'context'}
QUESTION_FIELDS = ANSWER_FIELDS - {'answer', 'digest', 'context'}
STORED_FIELDS = (ANSWER_FIELDS - {'id'}) | {'_id', 'runId', 'expiresAt'}
CANARY = 'canary-digest-3f9a'


def rig(store: Store, replies: list, guard, days: int = 7, **over):
    inv, posted = guarded(store, replies, guard)
    inv.settings = dataclasses.replace(inv.settings, guard_keep_samples_days=days, **over)
    return inv, posted


def kept(store: Store) -> list[dict]:
    return sorted(store.guard_samples.find({}), key=lambda d: (d['at'], d['_id']))


def test_the_setting_is_zero_by_default_reads_its_environment_name_and_clamps():
    # when
    default = load_settings(env={})
    set_to = load_settings(env={'GUARD_KEEP_SAMPLES_DAYS': '14'})
    high = load_settings(env={'GUARD_KEEP_SAMPLES_DAYS': '99'})
    low = load_settings(env={'GUARD_KEEP_SAMPLES_DAYS': '-3'})
    junk = load_settings(env={'GUARD_KEEP_SAMPLES_DAYS': 'many'})

    # then
    assert (default.guard_keep_samples_days, set_to.guard_keep_samples_days) == (0, 14)
    assert (high.guard_keep_samples_days, low.guard_keep_samples_days, junk.guard_keep_samples_days) == (30, 0, 0)


def test_the_tunable_follows_on_hold_in_the_guard_card_and_rejects_values_outside_zero_to_thirty(client):
    # when
    items = client.get('/api/admin/settings', headers=AUTH).json()['items']
    keys = [i['key'] for i in items]
    item = next(i for i in items if i['key'] == 'guard.keep-samples-days')
    put = lambda value: client.put('/api/admin/settings', json={'key': 'guard.keep-samples-days', 'value': value}, headers=AUTH).status_code
    codes = [put(v) for v in ('31', '-1', '2.5', 'x', '30', '0')]

    # then
    assert (item['label'], item['kind'], item['default'], item['low'], item['high'], item['group'], item['card']) == ('Keep guard samples (days)', 'int', '0', 0, 30, 'Investigator', 'Models')
    assert item['help'] == ('Keeps what the guard saw on each check (the question, the answer and the tool data digest) for this many days, for admins only, so the guard can be measured on real answers; '
                            'private chats are never kept; 0 keeps nothing')
    assert keys.index('guard.keep-samples-days') == keys.index('guard.on-hold') + 1
    assert codes == [422, 422, 422, 422, 200, 200]
    assert 'guard.keep-samples-days' in {t.key for t in registry()}


def test_a_change_of_the_setting_is_recorded_like_its_neighbours(client):
    # when
    saved = client.put('/api/admin/settings', json={'key': 'guard.keep-samples-days', 'value': '5'}, headers=AUTH)
    lines = [r['text'] for r in client.get('/api/activity', params={'limit': 20}, headers=AUTH).json()]

    # then
    assert saved.status_code == 200 and any('guard.keep-samples-days' in t and '5' in t for t in lines)


def test_nothing_is_written_or_queried_while_the_setting_is_zero(store: Store, monkeypatch):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    touched = []
    monkeypatch.setattr(Store, 'add_guard_sample', lambda *a, **k: touched.append('add'))
    monkeypatch.setattr(Store, 'guard_samples_list', lambda *a, **k: touched.append('list'))
    inv, _ = rig(store, answered(), FakeGuard(questions=True, answers=True), days=0)

    # when
    record = inv.run_once(NOW)

    # then
    assert record['outcome'] == 'done' and touched == [] and store.guard_samples.count_documents({}) == 0


def test_a_question_sample_and_an_answer_sample_hold_exactly_the_fields_and_the_texts_the_guard_received(store: Store):
    # given
    seed(store, anomaly(KEY), history=[])
    act = slack_action(store)
    guard = FakeGuard(questions=True, answers=True)
    inv, _ = rig(store, noted(), guard)

    # when
    record = inv.run_once(NOW)
    rows = kept(store)
    asked_q, asked_a = guard.asked
    shown = [{'id': r['_id']} | {k: v for k, v in r.items() if k != '_id'} for r in rows]

    # then
    assert [r['kind'] for r in rows] == ['question', 'answer'] and {r['runId'] for r in rows} == {record['id']}
    assert set(rows[0]) == STORED_FIELDS - {'answer', 'digest', 'context'} and set(rows[1]) == STORED_FIELDS
    assert set(shown[0]) - {'runId', 'expiresAt'} == QUESTION_FIELDS
    assert rows[0]['question'] == asked_q[1] == act['text'] and rows[0]['verdict'] == 'pass' and rows[0]['category'] == 'none' and rows[0]['masked'] == 0
    assert (rows[1]['question'], rows[1]['answer'], rows[1]['digest']) == (asked_a[1], asked_a[2], asked_a[3])
    assert rows[1]['context'] == guard.contexts[0] and rows[1]['context'] != '' and rows[1]['digest'] != ''
    assert all(r['model'] == 'guard-model' and r['mode'] == 'enforce' for r in rows)
    assert all(isinstance(r['expiresAt'], dt.datetime) for r in rows) and rows[0]['at'].endswith('Z')
    assert all('reason' not in r for r in rows)


def test_an_answer_that_is_masked_keeps_the_verdict_the_category_and_the_count(store: Store):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    guard = FakeGuard(answers=True, answer=dataclasses.replace(check('mask', spans=['40 lines', 'not in the answer']), category='leak'))
    inv, _ = rig(store, answered(), guard)

    # when
    inv.run_once(NOW)
    row = kept(store)[0]

    # then
    assert (row['kind'], row['verdict'], row['category'], row['masked'], row['answer']) == ('answer', 'mask', 'leak', 1, RECAP)


def test_a_failed_guard_check_keeps_nothing_because_nothing_valid_was_judged(store: Store):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    guard = FakeGuard(questions=True, answers=True, question=check('refuse', failure='timeout'))
    inv, _ = rig(store, answered(), guard)

    # when
    inv.run_once(NOW)

    # then
    assert store.guard_samples.count_documents({}) == 0


def test_watch_only_runs_are_kept_with_the_mode_watch(store: Store):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    guard = ScriptedGuard([check('hold', reason='would hold')], questions=True, question=check('refuse', reason='would refuse'), watching=True)
    inv, _ = rig(store, answered(), guard)

    # when
    inv.run_once(NOW)
    rows = kept(store)

    # then
    assert [(r['kind'], r['mode'], r['verdict']) for r in rows] == [('question', 'watch', 'refuse'), ('answer', 'watch', 'hold')]


def test_a_fix_turn_gives_two_answer_samples(store: Store):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store)
    guard = ScriptedGuard([dataclasses.replace(check('hold'), category='contradicted'), check('pass', reason='')])
    inv, _ = rig(store, answered() + fixed(), guard)

    # when
    inv.run_once(NOW)
    rows = kept(store)

    # then
    assert [(r['kind'], r['verdict'], r['category']) for r in rows] == [('answer', 'hold', 'contradicted'), ('answer', 'pass', 'none')]
    assert rows[0]['answer'] == RECAP and rows[1]['answer'] == 'Rewritten: 40 errors.'
    assert rows[0]['answer'] == guard.asked[0][2] and rows[1]['answer'] == guard.asked[1][2]


def private(kind: str, store: Store) -> dict:
    return chat_action(store, by=ASKER, via='mcp') if kind == 'mcp' else chat_action(store, by=ASKER)


@pytest.mark.parametrize('kind', ['chat', 'mcp'])
@pytest.mark.parametrize('watching', [False, True])
@pytest.mark.parametrize('fixing', [False, True])
@pytest.mark.parametrize('days', [1, 7, 30])
def test_a_chat_run_writes_nothing_at_any_setting(store: Store, kind, watching, fixing, days):
    # given
    seed(store, anomaly(KEY), history=[])
    private(kind, store)
    guard = ScriptedGuard([check('hold'), check('pass', reason='')], questions=True, watching=watching, fixing=fixing)
    inv, _ = rig(store, answered() + fixed(), guard, days=days)

    # when
    record = inv.run_once(NOW)

    # then
    assert store.investigations.find_one({'_id': record['id']})['trigger'] == 'chat'
    assert [g[0] for g in guard.asked][:2] == ['question', 'answer'] and store.guard_samples.count_documents({}) == 0


def test_the_decision_is_made_from_the_run_and_a_missing_flag_never_keeps(store: Store):
    # given
    row = {'runId': 'r1', 'kind': 'answer', 'question': 'q'}
    settings_on = dataclasses.replace(settings(), guard_keep_samples_days=7)

    # when
    for guarded_run in (None, {}, {'private': True}, {'private': None}, {'private': 'no'}):
        samples.keep(store, settings_on, guarded_run, lambda: row)
    samples.keep(store, settings_on, {'private': False}, lambda: row)

    # then
    assert store.guard_samples.count_documents({}) == 1
    assert [samples.private_run(a) for a in (None, {}, {'source': 'slack'}, {'source': 'chat'}, {'chat': {'id': 'c'}}, {'source': 'chat', 'type': 'ask'})] == [False, False, False, True, True, True]


def test_the_digest_and_context_are_cut_where_the_guard_cuts_them(store: Store):
    # given
    long = 'x' * (DIGEST_MAX + 500) + CANARY

    # when
    doc = samples.sample_of('r1', 'answer', 'enforce', 'm', 'pass', 'none', 0, 'q', 'a', long, 'c' * 5000)

    # then
    assert doc['digest'].startswith('[cut]\n') and doc['digest'].endswith(CANARY) and len(doc['digest']) == len('[cut]\n') + DIGEST_MAX
    assert doc['context'].endswith('\n[cut]') and len(doc['context']) == 3000 + len('\n[cut]') and CUT not in doc['digest'] + doc['context']


def test_a_document_over_two_hundred_thousand_characters_is_skipped_with_one_log_line(store: Store, caplog):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store, text='y' * 200_001)
    inv, _ = rig(store, answered(), FakeGuard(answers=True))

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.guard.samples'):
        record = inv.run_once(NOW)

    # then
    lines = [r.getMessage() for r in caplog.records if r.name == 'skopax.guard.samples']
    assert record['outcome'] == 'done' and store.guard_samples.count_documents({}) == 0 and len(lines) == 1 and 'y' * 50 not in lines[0]


def test_a_store_failure_does_not_fail_the_run_and_logs_the_kind_only(store: Store, monkeypatch, caplog):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store)

    def boom(*a, **k):
        raise RuntimeError('secret-detail-should-not-be-logged')

    monkeypatch.setattr(Store, 'add_guard_sample', boom)
    inv, posted = rig(store, answered(), FakeGuard(questions=True, answers=True))

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.guard.samples'):
        record = inv.run_once(NOW)

    # then
    assert record['outcome'] == 'done' and posted[0][2] == RECAP
    assert 'secret-detail-should-not-be-logged' not in caplog.text and 'RuntimeError' in caplog.text


def test_an_unreadable_setting_keeps_nothing():
    # then
    assert [samples.keep_days(dataclasses.replace(settings(), guard_keep_samples_days=v)) for v in (0, 5, 30, 99, -2)] == [0, 5, 30, 30, 0]
    assert [samples.keep_days(type('S', (), {'guard_keep_samples_days': v})()) for v in ('x', None, [])] == [0, 0, 0]
    assert samples.keep_days(object()) == 0


def test_the_read_itself_drops_expired_rows_that_the_database_has_not_deleted_yet(store: Store):
    # given
    now = dt.datetime(2026, 11, 26, 12, 0, tzinfo=dt.timezone.utc)
    store.add_guard_sample({'kind': 'question', 'question': 'old'}, 1, now - dt.timedelta(days=2))
    store.add_guard_sample({'kind': 'question', 'question': 'fresh'}, 3, now - dt.timedelta(hours=1))

    # when
    found = store.guard_samples_list(30, None, 100, now)

    # then
    assert store.guard_samples.count_documents({}) == 2 and [r['question'] for r in found] == ['fresh']


def test_the_ttl_index_on_the_expiry_date_exists(store: Store):
    # when
    store.ensure_indexes()
    indexes = store.guard_samples.index_information()

    # then
    assert any(v.get('expireAfterSeconds') == 0 and v['key'] == [('expiresAt', 1)] for v in indexes.values())


def test_the_list_is_newest_first_and_filters_on_days_kind_and_limit(store: Store):
    # given
    now = dt.datetime(2026, 11, 26, 12, 0, tzinfo=dt.timezone.utc)
    for n, kind in ((10, 'question'), (5, 'answer'), (2, 'question'), (1, 'answer')):
        store.add_guard_sample({'kind': kind, 'question': f'{n}d'}, 30, now - dt.timedelta(days=n))

    # when
    every = store.guard_samples_list(30, None, 100, now)
    week = store.guard_samples_list(7, None, 100, now)
    answers = store.guard_samples_list(30, 'answer', 100, now)
    one = store.guard_samples_list(30, None, 1, now)

    # then
    assert [r['question'] for r in every] == ['1d', '2d', '5d', '10d'] and [r['question'] for r in week] == ['1d', '2d', '5d']
    assert [r['question'] for r in answers] == ['1d', '5d'] and [r['question'] for r in one] == ['1d']
    assert set(every[0]) == {'id', 'at', 'kind', 'question'}


def seed_samples(store: Store, now: dt.datetime | None = None) -> None:
    now = now or dt.datetime.now(dt.timezone.utc)
    store.add_guard_sample({'runId': 'r1', 'kind': 'question', 'model': 'm', 'mode': 'enforce', 'verdict': 'pass', 'category': 'none', 'masked': 0, 'question': 'Why?'}, 7, now - dt.timedelta(days=3))
    store.add_guard_sample({'runId': 'r1', 'kind': 'answer', 'model': 'm', 'mode': 'watch', 'verdict': 'mask', 'category': 'leak', 'masked': 1, 'question': 'Why?', 'answer': 'Because.', 'digest': 'D', 'context': 'C'}, 7, now - dt.timedelta(hours=1))
    store.add_guard_sample({'runId': 'r2', 'kind': 'answer', 'model': 'm', 'mode': 'enforce', 'verdict': 'pass', 'category': 'none', 'masked': 0, 'question': 'Old', 'answer': 'A', 'digest': 'D', 'context': ''}, 30, now - dt.timedelta(days=20))


def test_only_admins_read_or_delete_the_samples(store: Store):
    # given
    seed_samples(store)
    Users(store.db).create(OPERATOR, 'Olga Page', 'operator')

    with TestClient(ready_app(sso_settings(), store)) as c:
        # when
        guest = (c.get('/api/admin/guard-samples').status_code, c.delete('/api/admin/guard-samples').status_code)
        c.cookies.set(SESSION_COOKIE, login_cookie(store, OPERATOR, 'operator'))
        operator = (c.get('/api/admin/guard-samples').status_code, c.delete('/api/admin/guard-samples').status_code)
        c.cookies.clear()
        admin = c.get('/api/admin/guard-samples', headers=AUTH)

    # then
    assert guest == (401, 401) and operator == (403, 403) and admin.status_code == 200 and len(admin.json()) == 2
    assert store.guard_samples.count_documents({}) == 3


def test_the_endpoint_returns_the_documented_rows_newest_first_and_honours_its_filters(client, store: Store):
    # given
    seed_samples(store)

    # when
    every = client.get('/api/admin/guard-samples', headers=AUTH).json()
    wide = client.get('/api/admin/guard-samples', params={'days': 30}, headers=AUTH).json()
    answers = client.get('/api/admin/guard-samples', params={'kind': 'answer'}, headers=AUTH).json()
    questions = client.get('/api/admin/guard-samples', params={'kind': 'question', 'days': 30}, headers=AUTH).json()
    one = client.get('/api/admin/guard-samples', params={'limit': 1}, headers=AUTH).json()

    # then
    assert [r['kind'] for r in every] == ['answer', 'question'] and [r['kind'] for r in wide] == ['answer', 'question', 'answer']
    assert set(every[0]) == ANSWER_FIELDS and set(every[1]) == QUESTION_FIELDS
    assert every[0]['mode'] == 'watch' and every[0]['digest'] == 'D' and 'runId' not in every[0] and 'expiresAt' not in every[0]
    assert [r['kind'] for r in answers] == ['answer'] and [r['kind'] for r in questions] == ['question'] and len(one) == 1


@pytest.mark.parametrize('params', [{'days': 0}, {'days': 31}, {'days': 'x'}, {'kind': 'other'}, {'limit': 0}, {'limit': 1001}, {'limit': 'x'}])
def test_out_of_range_query_values_are_rejected(client, params):
    # when
    got = client.get('/api/admin/guard-samples', params=params, headers=AUTH)

    # then
    assert got.status_code == 422


def test_the_edges_of_the_ranges_are_accepted(client):
    # when
    codes = [client.get('/api/admin/guard-samples', params=p, headers=AUTH).status_code for p in ({'days': 1}, {'days': 30}, {'limit': 1}, {'limit': 1000}, {'kind': 'answer'}, {'kind': 'question'})]

    # then
    assert codes == [200] * 6


def test_the_endpoint_never_returns_an_expired_sample(client, store: Store):
    # given
    now = dt.datetime.now(dt.timezone.utc)
    store.add_guard_sample({'kind': 'question', 'question': 'gone'}, 1, now - dt.timedelta(days=2))

    # when
    got = client.get('/api/admin/guard-samples', params={'days': 30}, headers=AUTH)

    # then
    assert got.status_code == 200 and got.json() == []


def test_delete_removes_everything_answers_the_count_and_is_recorded_with_the_count_only(client, store: Store):
    # given
    seed_samples(store)

    # when
    gone = client.delete('/api/admin/guard-samples', headers=AUTH)
    again = client.delete('/api/admin/guard-samples', headers=AUTH)
    lines = [r['text'] for r in client.get('/api/activity', params={'limit': 20}, headers=AUTH).json()]

    # then
    assert gone.status_code == 200 and gone.json() == {'deleted': 3} and again.json() == {'deleted': 0}
    assert store.guard_samples.count_documents({}) == 0
    assert messages.msg('guard.samples_deleted', count=3) in lines and not any('Why?' in t or 'Because' in t for t in lines)


def test_samples_appear_in_no_other_answer(store: Store):
    # given
    seed(store, anomaly(KEY), history=[])
    slack_action(store, mentionedTicket='OPS-123')
    app = ready_app(dataclasses.replace(sso_settings(), guard_keep_samples_days=7), store, anthropic_client=FakeAnthropic([reply(text(RECAP), stop='end_turn')]))
    inv = app.state.investigator
    inv.clock = lambda: NOW
    inv.effects.slack_reply = lambda action, outcome, recap: {'ts': '1', 'text': recap}
    inv.admins = lambda: list(ADMINS)
    guard = FakeGuard(questions=True, answers=True)
    guard.answer = lambda question, answer, digest, run_id, context='': (guard.asked.append(('answer', question, answer, CANARY + digest, run_id)), guard.answer_check)[1]
    inv.guard = guard
    inv.sources_digest = None

    with TestClient(app) as c:
        record = inv.run_once(NOW)
        stored = kept(store)
        probe = f"{CANARY}-probe"
        store.guard_samples.update_many({'kind': 'answer'}, {'$set': {'digest': probe, 'context': probe, 'answer': probe}})

        # when
        shown = [c.get('/api/investigations', params={'limit': 200}, headers=AUTH), c.get(f"/api/investigations/{record['id']}", headers=AUTH),
                 c.get('/api/activity', params={'limit': 500}, headers=AUTH), c.get('/api/card-runs', headers=AUTH), c.get('/api/notifications', headers=AUTH)]
        read = c.get('/api/admin/guard-samples', headers=AUTH)

    # then
    assert [r['kind'] for r in stored] == ['question', 'answer'] and all(r.status_code == 200 for r in shown)
    assert all(probe not in r.text for r in shown) and probe in read.text
    assert probe not in json.dumps(store.investigations.find_one({'_id': record['id']}), default=str)


def test_docs_name_the_key_and_stay_ascii():
    # given
    config = (ROOT / 'docs' / 'configuration.md').read_text()
    setup = (ROOT / 'docs' / 'setup.md').read_text()

    # then
    for doc in (config, setup):
        assert 'guard.keep-samples-days' in doc and 'GUARD_KEEP_SAMPLES_DAYS' in doc and doc.isascii()
    assert '/api/admin/guard-samples' in config and 'private chats' in config.lower() and '/api/admin/guard-samples' in setup


def test_reading_samples_is_recorded_with_the_count_only(client, store: Store):
    # given
    store.add_guard_sample({'runId': 'r1', 'kind': 'question', 'model': 'claude-haiku-5-5', 'mode': 'enforce', 'verdict': 'pass', 'category': 'none', 'masked': 0, 'question': 'probe-question-text'}, 7)

    # when
    got = client.get('/api/admin/guard-samples', headers=AUTH)
    empty = client.get('/api/admin/guard-samples', params={'kind': 'answer'}, headers=AUTH)
    lines = [str(a.get('text') or '') for a in client.get('/api/activity', params={'limit': 50}, headers=AUTH).json()]

    # then
    assert got.status_code == 200 and len(got.json()) == 1 and empty.json() == []
    assert lines.count(messages.msg('guard.samples_read', count=1)) == 1
    assert not any('probe-question-text' in t for t in lines)
