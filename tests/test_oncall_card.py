import dataclasses
import json
import logging
import threading
import time
from contextlib import contextmanager

import pytest
import regex
from fastapi import HTTPException
from fastapi.testclient import TestClient

from skopax import history, locales
from skopax.actors import is_token
from skopax.app import CARD_ACTION_TYPES, ONCALL_READS, create_app
from skopax.contract import OnCall, ReadError, Refused
from skopax.instances import Instances, PluginState
from skopax.investigator.toolset import CORE
from skopax.models import ActionIn
from skopax.oncall import BUSY, FAILED, NOT_A_PERSON, NOT_OFFERED, NOT_OPEN, NOT_PEOPLE, TOO_MANY, UNREADABLE, UNSURE, OnCalls, paged_text, row_of, view_of
from skopax.mcpserver import VERB
from skopax.plugins import pagerduty
from skopax.registry import Registry, _on_call_ok
from skopax.remote import HttpError, Unreachable
from skopax.runtime import Runtime
from skopax.sealer import Sealer
from skopax.store import Store
from skopax.slack import Slack
from skopax.users import Users
from tests.conftest import AUTH, anomaly, settings, state
from tests.fake_slack import FakeSlackApi
from tests.plugin_kit import add_instance
from tests.plugins.base import minimal
from tests.test_pagerduty_plugin import API_KEY, BASE, CANARY, PAY_KEY, SHOP_KEY, Pd, shift
from tests.test_slack import FakeSlack

HOURS = 3600
SEAL = 'a test sealing phrase'
PASSWORD = 'a long test password'
KEY = 'log|shop|ERROR|boom'
CARD = anomaly(KEY, sev='high', svc='shop', label='ERROR lines', num=12, note={'text': CANARY}, recommend=CANARY, suspects=[CANARY], business={'text': CANARY, 'kind': 'info'},
               investigator={'summary': CANARY}, firstSeen='2026-10-17T07:00:00Z')


def stamped(seconds: float) -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(seconds))


def live() -> list[dict]:
    now = int(time.time())
    return [shift(1, 'Alice Example', stamped(now - 24 * HOURS), stamped(now + 24 * HOURS)), shift(2, 'Bob Example', stamped(now - 24 * HOURS), stamped(now + 24 * HOURS))]


def add_user(store, email: str, role: str) -> None:
    Users(store.db).create(email, email, role, PASSWORD)


@contextmanager
def served(store, pd: Pd | None = None, values: dict | None = None, cards: tuple = (CARD,), slack=None, **over):
    store.save({**state(*cards), 'initialized': True}, None)
    for i, card in enumerate(cards):
        store.card_ids.replace_one({'_id': card['key']}, {'_id': card['key'], 'n': card.get('num') or 100 + i}, upsert=True)
    add_instance(store, pagerduty.PLUGIN, 'main', sealer_key=SEAL, primary=True, enabled=True, **(BASE | (values or {})))
    pd = pd or Pd(live())
    app = create_app(dataclasses.replace(settings(), secret_key=SEAL, **over), store, registry=Registry.of(pagerduty.PLUGIN), transport=pd, slack=slack)
    with TestClient(app, base_url='https://testserver', follow_redirects=False) as c:
        c.pd = pd
        yield c


def signed_in(c: TestClient, store, role: str) -> TestClient:
    email = f'{role}-person@example.com'
    add_user(store, email, role)
    assert c.post('/login', data={'email': email, 'password': PASSWORD}).status_code == 303
    return c


def page(c: TestClient, key: str = KEY, **extra):
    return c.post('/api/actions', json={'type': 'oncall', 'key': key, 'target': key, 'label': 'Page on-call: shop'} | extra)


def fake_runtime(store, plugin, **values):
    registry = Registry.of(plugin)
    runtime = Runtime(registry, PluginState(store.db), Instances(store.db, registry, lambda: Sealer(SEAL)))
    add_instance(store, plugin, 'main', sealer_key=SEAL, primary=True, **values)
    runtime.refresh()
    return runtime


def fixture_plugin(lookup, page=None, **over):
    return dataclasses.replace(minimal('oncallfix', 'On-call fixture'), on_call=OnCall(lookup, page), **over)


OPEN = {'status': 'open', 'svc': 'shop', 'key': KEY, 'label': 'ERROR lines', 'sev': 'high', 'num': 12}


def test_the_on_call_contract_is_a_pair_of_functions_and_anything_else_breaks_the_plugin():
    # given
    ok = OnCall(lambda ctx, card: None, lambda ctx, card, request: {})

    # then
    assert _on_call_ok(ok) and _on_call_ok(OnCall(lambda ctx, card: None)) and not _on_call_ok(None) and not _on_call_ok(OnCall('x')) and not _on_call_ok(OnCall(lambda c, d: 1, 'y'))
    broken = Registry.of(dataclasses.replace(minimal('oncallbad', 'Bad'), on_call=OnCall('nope')))
    assert broken.get('oncallbad').state == 'broken' and 'on_call' in broken.get('oncallbad').reason


def test_the_core_keeps_a_row_only_when_it_is_shaped_and_cuts_and_cleans_it():
    # then
    assert row_of({'service': 'shop', 'names': ['A' * 500, 'B', 3, '', 'C', 'D', 'E', 'F'], 'until': '2026-10-17T20:00:00Z', 'pageable': True}) == {
        'service': 'shop', 'names': ['A' * 120, 'B', 'C', 'D', 'E'], 'until': '2026-10-17T20:00:00Z', 'pageable': True}
    assert row_of({'names': ['Ann\x00 Lee'], 'until': 'tomorrow', 'pageable': 'yes'}) == {'service': '', 'names': ['Ann Lee'], 'until': '', 'pageable': False}
    assert row_of(None) is None and row_of('x') is None and row_of({'names': 'Ann'}) is None


def test_the_core_gives_a_plugin_only_the_card_fields_and_only_for_an_open_card_with_a_service(store):
    # given
    seen = []

    def lookup(ctx, card):
        seen.append(dict(card))
        return {'service': card['svc'], 'names': ['Ann'], 'until': '', 'pageable': False}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup)))

    # when
    rows = calls.rows(OPEN | {'note': CANARY, 'recommend': CANARY})
    none = [calls.rows(OPEN | {'status': 'cleared'}), calls.rows(OPEN | {'svc': ''}), calls.rows({'status': 'open'})]

    # then
    assert seen == [{'key': KEY, 'num': 12, 'svc': 'shop', 'label': 'ERROR lines', 'sev': 'high'}] and none == [[], [], []]
    assert rows == [{'plugin': 'oncallfix', 'name': 'On-call fixture', 'instance': 'main', 'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': False}]
    assert view_of(OPEN | {'note': CANARY}) == {'key': KEY, 'num': 12, 'svc': 'shop', 'label': 'ERROR lines', 'sev': 'high'}


def test_a_plugin_that_does_not_answer_a_row_adds_nothing_and_one_that_cannot_read_shows_a_masked_sentence(store, caplog):
    # given
    def refusing(ctx, card):
        raise ReadError(403, 'PagerDuty cannot read on-calls: the API key lacks read access, token=abcdef0123456789abcdef')

    def breaking(ctx, card):
        raise RuntimeError('boom secret-in-message-9f2')

    def silent(ctx, card):
        return None

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.oncall'):
        refused = OnCalls(fake_runtime(store, fixture_plugin(refusing))).rows(OPEN)
        broke = OnCalls(fake_runtime(Store(store.db.client['b']), fixture_plugin(breaking))).rows(OPEN)
        nothing = OnCalls(fake_runtime(Store(store.db.client['s']), fixture_plugin(silent))).rows(OPEN)

    # then
    assert nothing == [] and broke[0]['error'] == UNREADABLE and 'secret-in-message' not in json.dumps(broke) + caplog.text and 'RuntimeError' in caplog.text
    assert 'lacks read access' in refused[0]['error'] and 'abcdef0123456789abcdef' not in refused[0]['error']


def test_a_late_lookup_is_an_unreadable_row_and_never_holds_the_page(store):
    # given
    def slow(ctx, card):
        time.sleep(0.5)
        return {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': True}

    calls = OnCalls(fake_runtime(store, fixture_plugin(slow)), timeout=0.05)

    # when
    rows = calls.rows(OPEN)

    # then
    assert rows[0]['error'] == UNREADABLE and 'names' not in rows[0]


def test_paging_picks_the_first_instance_that_can_page_and_composes_the_result_from_the_answer(store):
    # given
    sent = []

    def lookup(ctx, card):
        return {'service': 'shop', 'names': ['Ann Example', 'Bo Example'], 'until': '', 'pageable': True}

    def send(ctx, card, request):
        sent.append((dict(card), dict(request)))
        return {'ok': True}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup, send)), base_url=lambda: 'https://skopax.example.com')

    # when
    done = calls.page(OPEN | {'note': CANARY}, 'alice@example.com')

    # then
    assert done == 'paged Ann Example, Bo Example (on call for shop)' == paged_text(['Ann Example', 'Bo Example'], 'shop')
    assert sent == [({'key': KEY, 'num': 12, 'svc': 'shop', 'label': 'ERROR lines', 'sev': 'high'}, {'by': 'alice@example.com', 'link': 'https://skopax.example.com/c/12'})]
    assert paged_text([], 'shop') == 'paged the on-call of shop'


@pytest.mark.parametrize('lookup_row, error, said', [({'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': False}, None, NOT_OFFERED), (None, None, NOT_OFFERED)])
def test_paging_is_refused_when_no_instance_offers_it(store, lookup_row, error, said):
    # given
    sent = []
    calls = OnCalls(fake_runtime(store, fixture_plugin(lambda ctx, card: lookup_row, lambda ctx, card, request: sent.append(1) or {'ok': True})))

    # when
    with pytest.raises(Refused) as refused:
        calls.page(OPEN, 'alice@example.com')

    # then
    assert refused.value.text == said and sent == []
    with pytest.raises(Refused) as closed:
        calls.page(OPEN | {'status': 'cleared'}, 'alice@example.com')
    assert closed.value.text == NOT_OPEN


@pytest.mark.parametrize('how, said', [('refuse', 'Paging is switched off on this instance'), ('break', FAILED), ('late', UNSURE), ('empty', FAILED), ('notok', FAILED)])
def test_a_page_that_fails_is_refused_with_a_fixed_or_cleaned_sentence(store, caplog, how, said):
    # given
    def lookup(ctx, card):
        return {'service': 'shop', 'names': [], 'until': '', 'pageable': True}

    def send(ctx, card, request):
        if how == 'refuse':
            raise Refused('Paging is switched off on this instance password=hunter2hunter2')
        if how == 'break':
            raise RuntimeError('boom secret-in-message-9f2')
        if how == 'late':
            time.sleep(0.5)
        return None if how == 'empty' else {'ok': False} if how == 'notok' else {'ok': True}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup, send)), timeout=0.1 if how == 'late' else 5)

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.oncall'):
        with pytest.raises(Refused) as refused:
            calls.page(OPEN, 'alice@example.com')

    # then
    assert refused.value.text.startswith(said) and 'hunter2' not in refused.value.text and 'secret-in-message' not in refused.value.text + caplog.text


def test_the_on_call_api_shows_a_logged_in_reader_the_on_call_and_nobody_else(store):
    # given
    with served(store, public_read=True) as c:
        # when
        anonymous = c.get('/api/oncall', params={'key': KEY})
        signed_in(c, store, 'viewer')
        got = c.get('/api/oncall', params={'key': KEY})
        bearer = c.get('/api/oncall', params={'key': KEY}, headers=AUTH)

    # then
    assert anonymous.status_code == 401 and 'Alice' not in anonymous.text
    assert got.status_code == 200 and bearer.status_code == 403 and bearer.json()['detail'] == NOT_PEOPLE
    row = got.json()['rows'][0]
    assert row == {'plugin': 'pagerduty', 'name': 'PagerDuty', 'instance': 'main', 'service': 'shop', 'names': ['Alice Example'], 'until': row['until'], 'pageable': True}
    assert row['until'] > stamped(time.time())
    assert [w for w in (API_KEY, SHOP_KEY, PAY_KEY) if w in got.text] == []


def test_the_on_call_api_has_no_row_for_an_unmapped_or_closed_card_or_one_that_is_not_a_card(store):
    # given
    other = anomaly('log|billing|ERROR|x', svc='billing', num=13)
    closed = anomaly('log|shop|ERROR|old', svc='shop', status='cleared', num=14)
    with served(store, cards=(CARD, other, closed)) as c:
        signed_in(c, store, 'viewer')

        # when
        rows = {k: c.get('/api/oncall', params={'key': k}).json()['rows'] for k in (other['key'], closed['key'], 'no|such|card')}

    # then
    assert rows == {other['key']: [], closed['key']: [], 'no|such|card': []}


def test_the_on_call_is_never_stored_on_the_card_or_the_slack_post(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'viewer')
        before = store.anomaly(KEY)

        # when
        c.get('/api/oncall', params={'key': KEY})
        after = store.anomaly(KEY)

    # then
    assert before == after and 'Alice' not in json.dumps(after) and pagerduty.PLUGIN.outbound is None
    assert 'slack-echo' not in {f.key for f in pagerduty.PLUGIN.fields}


def test_the_me_answer_says_on_call_is_on_only_for_a_signed_in_person_with_a_serving_instance(store):
    # given
    with served(store, public_read=True) as c:
        # when
        anonymous = c.get('/api/me').json()
        signed_in(c, store, 'viewer')
        viewer = c.get('/api/me').json()

    # then
    assert 'onCall' not in anonymous and viewer['onCall'] is True


def test_the_me_answer_has_no_flag_without_a_serving_instance(store):
    # given
    store.save({**state(CARD), 'initialized': True}, None)
    with TestClient(create_app(dataclasses.replace(settings(), secret_key=SEAL), store, registry=Registry.of(pagerduty.PLUGIN), transport=Pd()), base_url='https://testserver', follow_redirects=False) as c:
        signed_in(c, store, 'viewer')

        # when
        out = c.get('/api/me').json()

    # then
    assert 'onCall' not in out


def test_an_operator_pages_after_which_the_action_the_history_and_the_activity_log_say_who(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'operator')

        # when
        res = page(c)
        sent = c.pd.of('POST', '/v2/enqueue')
        actions = c.get('/api/actions').json()
        activity = [a for a in c.get('/api/activity').json() if a.get('kind') == 'oncall']
        rows = history.card_rows(store.anomaly(KEY), store.card_actions(KEY, 50), store.card_activity(KEY, 50), [], None)

    # then
    assert res.status_code == 201 and res.json()['status'] == 'done' and res.json()['result'] == 'paged Alice Example (on call for shop)'
    assert res.json()['requestedBy'] == 'operator-person@example.com' and res.json()['type'] == 'oncall'
    assert len(sent) == 1 and sent[0]['host'] == 'events.pagerduty.com' and sent[0]['body']['routing_key'] == SHOP_KEY
    assert sent[0]['body']['links'] == [{'href': 'https://skopax.example.com/c/12', 'text': 'Open the card in Skopax'}]
    assert [a['type'] for a in actions] == ['oncall']
    assert len(activity) == 1 and activity[0]['who'] == 'operator-person@example.com' and activity[0]['key'] == KEY and activity[0]['text'].startswith('paged Alice Example (on call for shop)')
    paged = [r for r in rows if r['label'] == 'Paged on-call']
    assert len(paged) == 1 and paged[0]['who'] and paged[0]['data'] == 'paged Alice Example (on call for shop)' and [r for r in rows if r.get('kind') == 'oncall'] == []


def test_the_trigger_carries_the_card_fields_and_never_the_investigator_text_end_to_end(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'operator')

        # when
        page(c)
        body = c.pd.of('POST', '/v2/enqueue')[0]['body']

    # then
    assert CANARY not in json.dumps(c.pd.calls)
    assert body['payload'] == {'summary': 'shop: ERROR lines', 'source': 'shop', 'severity': 'error', 'component': 'shop'} and 'operator-person' not in json.dumps(c.pd.calls)
    assert set(body) == {'routing_key', 'event_action', 'dedup_key', 'client', 'payload', 'links'} and body['event_action'] == 'trigger'


@pytest.mark.parametrize('role, allowed', [('viewer', False), ('operator', True), ('admin', True)])
def test_only_operators_and_admins_can_page(store, role, allowed):
    # given
    with served(store) as c:
        signed_in(c, store, role)

        # when
        res = page(c)

    # then
    assert (res.status_code == 201) is allowed and (len(c.pd.of('POST')) == 1) is allowed and (res.status_code == 403) is (not allowed)


def test_a_token_and_an_anonymous_caller_cannot_page(store):
    # given
    with served(store) as c:
        # when
        token = c.post('/api/actions', json={'type': 'oncall', 'key': KEY}, headers=AUTH)
        anonymous = c.post('/api/actions', json={'type': 'oncall', 'key': KEY})

    # then
    assert token.status_code == 403 and anonymous.status_code == 401 and c.pd.of('POST') == []
    assert store.list_actions(None, 10) == []


def test_a_second_press_sends_the_same_dedup_key_so_pagerduty_keeps_one_incident(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'operator')

        # when
        page(c)
        page(c)
        keys = [s['body']['dedup_key'] for s in c.pd.of('POST', '/v2/enqueue')]

    # then
    assert len(keys) == 2 and keys[0] == keys[1] and keys[0].startswith('skopax-')


def test_paging_is_refused_with_the_setting_off_and_the_card_shows_no_offer(store):
    # given
    with served(store, values={'allow-paging': 'false'}) as c:
        signed_in(c, store, 'operator')

        # when
        offer = c.get('/api/oncall', params={'key': KEY}).json()['rows'][0]['pageable']
        res = page(c)
        activity = [a for a in c.get('/api/activity').json() if a.get('kind') == 'oncall']

    # then
    assert offer is False and res.status_code == 201 and res.json()['status'] == 'failed' and res.json()['result'] == NOT_OFFERED
    assert c.pd.of('POST') == [] and activity == []


def test_a_service_without_a_key_offers_no_paging_and_refuses_it(store):
    # given
    with served(store, values={'integration-keys': f'payments={PAY_KEY}'}) as c:
        signed_in(c, store, 'operator')

        # when
        offer = c.get('/api/oncall', params={'key': KEY}).json()['rows'][0]['pageable']
        res = page(c)

    # then
    assert offer is False and res.json()['status'] == 'failed' and c.pd.of('POST') == []


@pytest.mark.parametrize('failure, said', [(HttpError(400, '/v2/enqueue'), pagerduty.KEY_REFUSED), (HttpError(429, '/v2/enqueue'), pagerduty.RATE_LIMITED),
                                           (Unreachable('events.pagerduty.com unreachable (gaierror)'), pagerduty.UNSURE)])
def test_a_failed_page_shows_the_error_and_records_nothing_as_paged(store, failure, said):
    # given
    with served(store, pd=Pd(live(), fail={'/v2/enqueue': failure})) as c:
        signed_in(c, store, 'operator')

        # when
        res = page(c)
        activity = [a for a in c.get('/api/activity').json() if a.get('kind') == 'oncall']
        rows = history.card_rows(store.anomaly(KEY), store.card_actions(KEY, 50), store.card_activity(KEY, 50), [], None)

    # then
    assert res.status_code == 201 and res.json()['status'] == 'failed' and res.json()['result'] == said and 'doneAt' not in res.json()
    assert activity == [] and not [r for r in rows if r['label'] == 'Paged on-call']
    assert [r['label'] for r in rows if r.get('kind') == 'action'] == ['Page on-call failed'] and [r['data'] for r in rows if r.get('kind') == 'action'] == [said]
    assert SHOP_KEY not in res.text and API_KEY not in res.text


def test_a_closed_card_cannot_be_paged(store):
    # given
    old = anomaly('log|shop|ERROR|old', svc='shop', status='cleared', num=14)
    with served(store, cards=(CARD, old)) as c:
        signed_in(c, store, 'operator')

        # when
        res = page(c, old['key'])

    # then
    assert res.json()['status'] == 'failed' and res.json()['result'] == NOT_OPEN and c.pd.of('POST') == []


def test_an_unknown_card_cannot_be_paged(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'operator')

        # when
        res = page(c, 'no|such|card')

    # then
    assert res.json()['status'] == 'failed' and c.pd.of('POST') == []


def test_the_investigator_has_no_way_to_page(store):
    # given
    tools = pagerduty.PLUGIN.tools

    # then
    assert {t.kind for t in tools} == {'read'} and all(t.confirm is None for t in tools)
    assert not [name for name in CORE if 'oncall' in name or 'page_on' in name or 'trigger' in name]


def test_two_people_opening_cards_at_once_both_get_the_on_call(store):
    # given

    def slow(ctx, card):
        time.sleep(0.2)
        return {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': False}

    calls = OnCalls(fake_runtime(store, fixture_plugin(slow)), timeout=3)
    got = []

    # when
    threads = [threading.Thread(target=lambda: got.append(calls.rows(OPEN))) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    # then
    assert [r[0].get('names') for r in got] == [['Ann'], ['Ann'], ['Ann']]


def test_a_page_pressed_while_a_lookup_runs_waits_for_it_and_a_page_that_never_started_says_so(store):
    # given
    started = threading.Event()
    release = threading.Event()
    sent = []

    def lookup(ctx, card):
        started.set()
        release.wait(2)
        return {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': True}

    def send(ctx, card, request):
        sent.append(1)
        return {'ok': True}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup, send)), timeout=3)
    first = threading.Thread(target=lambda: calls.rows(OPEN))

    # when
    first.start()
    started.wait(2)
    threading.Timer(0.1, release.set).start()
    done = calls.page(OPEN, 'alice@example.com')
    first.join()

    # then
    assert done == 'paged Ann (on call for shop)' and sent == [1]


def test_a_page_that_could_not_start_in_time_says_nothing_was_sent(store):
    # given
    release = threading.Event()

    def lookup(ctx, card):
        return {'service': 'shop', 'names': [], 'until': '', 'pageable': True}

    def send(ctx, card, request):
        release.wait(2)
        return {'ok': True}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup, send)), timeout=0.3)
    def hold():
        with pytest.raises(Refused):
            calls.page(OPEN, 'a@example.com')

    first = threading.Thread(target=hold)
    first.start()
    time.sleep(0.1)

    # when
    with pytest.raises(Refused) as refused:
        calls.page(OPEN, 'b@example.com')
    release.set()
    first.join()

    # then
    assert refused.value.text == BUSY


SENTENCES = (NOT_PEOPLE, TOO_MANY, 'On call:', 'until', 'nobody found', 'Page on-call', 'Page on-call?', 'Page now', 'Paged on-call', 'Page on-call failed', 'Page on-call cancelled', 'Paged', 'Paging\u2026', 'The page was not sent',
             NOT_OFFERED, NOT_OPEN, NOT_A_PERSON, UNREADABLE, UNSURE, FAILED, BUSY, 'Paging on-call is not set up on this service', pagerduty.PAGING_OFF, pagerduty.NO_KEY, pagerduty.KEY_REFUSED,
             pagerduty.RATE_LIMITED, pagerduty.UNSURE, pagerduty.FAILED, 'Page the on-call of this service in PagerDuty; you are asked to confirm first')
SHOWN = {'This pages Alice Example, who is on call for shop, about #12 ERROR lines. They are alerted at once.': 3, 'This pages the on-call of shop, about #12 ERROR lines. They are alerted at once.': 2,
         'paged Alice Example (on call for shop)': 2, 'paged the on-call of shop': 1}


@pytest.mark.parametrize('lang', ['de', 'es', 'fr', 'tr'])
def test_every_sentence_the_page_shows_for_paging_has_a_translation_in_each_core_pack(lang):
    # given
    pack = next(p for p in locales.packs() if p.lang == lang)

    # when
    missing = [s for s in SENTENCES if not pack.page.get(s)]
    translated = {}
    for text in SHOWN:
        for pattern, replacement in pack.rules:
            found = regex.search(pattern, text)
            if found:
                translated[text] = regex.sub(r'\$(\d)', lambda m: found.group(int(m.group(1))), replacement)
                break

    # then
    assert missing == [] and set(translated) == set(SHOWN)
    assert all(v != k and '$' not in v for k, v in translated.items()) and 'Alice Example' in translated['paged Alice Example (on call for shop)']


def test_paging_posts_nothing_to_slack_not_even_to_the_thread_of_a_card_that_has_a_post(store):
    # given
    post, api = FakeSlack(), FakeSlackApi({'U1': 'operator-person@example.com'})
    posted = CARD | {'slackPost': {'ts': '1791900000.000100', 'channel': 'C123', 'by': 'server', 'at': '2026-10-17T07:05:00Z'}}
    with served(store, cards=(posted,), slack=Slack('xoxb-test', '#ops', post, api)) as c:
        signed_in(c, store, 'operator')
        before = (len(post.calls), len(api.calls))

        # when
        c.get('/api/oncall', params={'key': KEY})
        res = page(c)

    # then
    assert res.json()['status'] == 'done' and (len(post.calls), len(api.calls)) == before
    assert 'Alice' not in json.dumps(post.calls) + json.dumps(api.calls)


def test_a_session_post_from_another_origin_is_refused_and_pages_nobody(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'operator')

        # when
        res = c.post('/api/actions', json={'type': 'oncall', 'key': KEY, 'target': KEY}, headers={'Origin': 'https://evil.example'})

    # then
    assert res.status_code == 403 and c.pd.of('POST') == [] and store.card_actions(KEY, 10) == []


def test_no_other_way_in_can_carry_an_oncall_action(store):
    # given
    body = ActionIn(type='oncall', key=KEY, target=KEY)
    with served(store) as c:
        signed_in(c, store, 'operator')

        # when
        with pytest.raises(HTTPException) as mcp:
            c.app.state.mcp_bridge.act(body, 'operator-person@example.com')

    # then
    assert mcp.value.status_code == 403 and c.pd.of('POST') == [] and store.card_actions(KEY, 10) == []
    assert 'oncall' not in CARD_ACTION_TYPES.values() and 'oncall' not in VERB


def test_a_user_whose_email_looks_like_a_token_is_refused_paging_and_on_call_names(store):
    # given
    email = 'token:x@example.com'
    Users(store.db).create(email, 'Someone', 'operator', PASSWORD)
    with served(store) as c:
        assert c.post('/login', data={'email': email, 'password': PASSWORD}).status_code == 303

        # when
        read = c.get('/api/oncall', params={'key': KEY})
        paged = page(c)

    # then
    assert is_token(email) and read.status_code == 403 and paged.status_code == 403 and c.pd.calls == [] and store.card_actions(KEY, 10) == []


def test_a_display_name_that_looks_like_a_token_changes_nothing_because_the_person_is_their_email(store):
    # given
    Users(store.db).create('real-person@example.com', 'token:x', 'operator', PASSWORD)
    with served(store) as c:
        assert c.post('/login', data={'email': 'real-person@example.com', 'password': PASSWORD}).status_code == 303

        # when
        read = c.get('/api/oncall', params={'key': KEY})
        paged = page(c)

    # then
    assert read.status_code == 200 and paged.status_code == 201 and paged.json()['status'] == 'done' and paged.json()['requestedBy'] == 'real-person@example.com'


def test_a_token_cannot_read_the_on_call_names(store):
    # given
    with served(store) as c:
        # when
        res = c.get('/api/oncall', params={'key': KEY}, headers=AUTH)

    # then
    assert res.status_code == 403 and res.json()['detail'] == NOT_PEOPLE and c.pd.calls == []


def test_a_signed_in_person_who_reads_on_calls_in_a_loop_is_limited_per_user(store):
    # given
    with served(store) as c:
        signed_in(c, store, 'viewer')

        # when
        codes = [c.get('/api/oncall', params={'key': KEY}).status_code for _ in range(ONCALL_READS + 3)]
        before = len(c.pd.calls)
        signed_in_other = TestClient(c.app, base_url='https://testserver', follow_redirects=False)
        add_user(store, 'second-person@example.com', 'viewer')
        signed_in_other.post('/login', data={'email': 'second-person@example.com', 'password': PASSWORD})
        other = signed_in_other.get('/api/oncall', params={'key': KEY})

    # then
    assert codes[:ONCALL_READS] == [200] * ONCALL_READS and codes[ONCALL_READS:] == [429, 429, 429] and other.status_code == 200
    assert before <= 4 and TOO_MANY


def test_a_failed_read_is_remembered_briefly_so_a_loop_does_not_reach_the_plugin_each_time(store):
    # given
    now = [1000.0]
    asked = []

    def lookup(ctx, card):
        asked.append(1)
        raise ReadError(502, 'PagerDuty is down')

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup)), clock=lambda: now[0])

    # when
    first = [calls.rows(OPEN) for _ in range(5)]
    now[0] += 29
    still = calls.rows(OPEN)
    other_service = calls.rows(OPEN | {'svc': 'checkout'})
    now[0] += 2
    later = calls.rows(OPEN)

    # then
    assert len(asked) == 3 and all(r[0]['error'] == 'PagerDuty is down' for r in first + [still, other_service, later])


def test_a_good_answer_is_not_held_back_by_the_negative_memory(store):
    # given
    answers = [ReadError(502, 'down'), {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': False}]
    now = [1000.0]

    def lookup(ctx, card):
        got = answers.pop(0) if len(answers) > 1 or isinstance(answers[0], Exception) else answers[0]
        if isinstance(got, Exception):
            raise got
        return got

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup)), clock=lambda: now[0])

    # when
    bad = calls.rows(OPEN)
    now[0] += 31
    good = calls.rows(OPEN)
    again = calls.rows(OPEN)

    # then
    assert bad[0]['error'] and good[0]['names'] == ['Ann'] and again[0]['names'] == ['Ann']


def test_a_page_never_waits_behind_reads_that_are_queued_on_the_same_instance(store):
    # given
    started = threading.Event()
    release = threading.Event()
    state_ = {'n': 0}

    def lookup(ctx, card):
        state_['n'] += 1
        if state_['n'] == 1:
            started.set()
            release.wait(3)
        return {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': True}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup, lambda ctx, card, request: {'ok': True})), timeout=3)
    readers = [threading.Thread(target=lambda: calls.rows(OPEN | {'svc': f'shop{i}'})) for i in range(3)]

    # when
    readers[0].start()
    started.wait(2)
    [r.start() for r in readers[1:]]
    began = time.monotonic()
    done = calls.page(OPEN, 'alice@example.com')
    took = time.monotonic() - began
    release.set()
    [r.join() for r in readers]

    # then
    assert done == 'paged Ann (on call for shop)' and took < 1


def test_a_row_is_pageable_only_when_the_instance_has_a_page_hook(store):
    # given
    row = {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': True}
    without = OnCalls(fake_runtime(store, fixture_plugin(lambda ctx, card: row)))
    with_hook = OnCalls(fake_runtime(Store(store.db.client['hooked']), fixture_plugin(lambda ctx, card: row, lambda ctx, card, request: {'ok': True})))

    # then
    assert without.rows(OPEN)[0]['pageable'] is False and with_hook.rows(OPEN)[0]['pageable'] is True


def test_a_page_that_went_out_is_answered_done_even_when_its_activity_line_cannot_be_written(store, monkeypatch, caplog):
    # given
    def broken(*args, **kwargs):
        raise RuntimeError('activity store down secret-9f2')

    with served(store) as c:
        signed_in(c, store, 'operator')
        monkeypatch.setattr(store, 'add_activity', broken)

        # when
        with caplog.at_level(logging.ERROR, logger='skopax.app'):
            res = page(c)

    # then
    assert res.status_code == 201 and res.json()['status'] == 'done' and len(c.pd.of('POST')) == 1
    assert 'RuntimeError' in caplog.text and 'secret-9f2' not in caplog.text


def test_a_busy_or_late_lookup_is_not_remembered_as_a_failed_read(store):
    # given
    held = threading.Event()
    release = threading.Event()
    asked = []

    def lookup(ctx, card):
        asked.append(1)
        if len(asked) == 1:
            held.set()
            release.wait(2)
        return {'service': 'shop', 'names': ['Ann'], 'until': '', 'pageable': False}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup)), timeout=0.2)
    first = threading.Thread(target=lambda: calls.rows(OPEN))

    # when
    first.start()
    held.wait(2)
    busy = calls.rows(OPEN)
    release.set()
    first.join()
    after = calls.rows(OPEN)

    # then
    assert busy[0]['error'] == UNREADABLE and after[0]['names'] == ['Ann'] and len(asked) == 2


def test_a_plugin_that_breaks_is_remembered_but_a_late_one_is_not(store):
    # given
    now = [1000.0]
    asked = []

    def breaks(ctx, card):
        asked.append(1)
        raise RuntimeError('boom')

    def slow(ctx, card):
        asked.append(1)
        time.sleep(0.4)
        return None

    broke = OnCalls(fake_runtime(store, fixture_plugin(breaks)), clock=lambda: now[0])
    late = OnCalls(fake_runtime(Store(store.db.client['late']), fixture_plugin(slow)), clock=lambda: now[0], timeout=0.05)

    # when
    [broke.rows(OPEN) for _ in range(3)]
    kept = len(asked)
    asked.clear()
    [late.rows(OPEN) for _ in range(2)]

    # then
    assert kept == 1 and len(asked) >= 1
    assert late._bad == {}


def test_two_people_with_the_same_display_name_have_separate_on_call_read_budgets(store):
    # given
    Users(store.db).create('first-same@example.com', 'Same Name', 'viewer', PASSWORD)
    Users(store.db).create('second-same@example.com', 'Same Name', 'viewer', PASSWORD)
    with served(store) as c:
        other = TestClient(c.app, base_url='https://testserver', follow_redirects=False)
        c.post('/login', data={'email': 'first-same@example.com', 'password': PASSWORD})
        other.post('/login', data={'email': 'second-same@example.com', 'password': PASSWORD})

        # when
        first = [c.get('/api/oncall', params={'key': KEY}).status_code for _ in range(ONCALL_READS + 1)]
        second = other.get('/api/oncall', params={'key': KEY}).status_code

    # then
    assert first[-1] == 429 and second == 200
