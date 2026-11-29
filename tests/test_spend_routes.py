import dataclasses
import re

from fastapi.testclient import TestClient

from tests.conftest import AUTH, anomaly, state
from tests.test_auth import app_client, sso_settings
from tests.test_deploy_reports import report
from tests.test_investigator_board import busy
from tests.test_closed_cards import row as closed_row
from tests.test_read_gate import concrete, walk
from tests.test_role_classes import READS, people
from skopax.auth import SESSION_COOKIE
from skopax.spend import SPEND_KEY_NAMES, is_spend_key, without_budget, without_spend
from skopax.store import Store, iso, utc_now

KEY = 'log|checkout-service|ERROR|boom'
SKIPPED = {
    '/api/screenshots/{shot_id}': 'binary image, no JSON body to inspect',
    '/api/cards/{num}.png': 'binary image, no JSON body to inspect',
}
FILLED = {'{run_id}': 'run-0', '{num}': '41', '{shot_id}': 'x', '{report_id}': 'x'}


def spend_key(name: str) -> bool:
    return name in ('usd', 'spentToday', 'spent', 'budget', 'usage') or name.endswith('Usd') or name.endswith('_usd')


def spend_found(value, path='') -> list[str]:
    found = []
    if isinstance(value, dict):
        for k, v in value.items():
            if spend_key(k):
                found.append(f'{path}/{k}')
            found += spend_found(v, f'{path}/{k}')
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += spend_found(v, f'{path}[{i}]')
    return found


def fill(path: str) -> str:
    return re.sub(r'\{[^}]*\}', lambda m: FILLED.get(m.group(0), concrete(m.group(0))), path)


def seed(store: Store, client: TestClient) -> None:
    busy(store)
    client.put('/api/state', json=state(anomaly(KEY)), headers=AUTH)
    store.add_investigation({'id': 'run-card', 'mode': 'live', 'trigger': 'cards', 'keys': [KEY], 'startedAt': iso(utc_now()), 'outcome': 'done', 'usd': 0.2, 'recap': 'y', 'usage': {'input_tokens': 5}})
    store.card_history.insert_one(closed_row('log|payments-api|WARN|a', 1, num=41, asks=[{'at': iso(utc_now()), 'by': 'adam.baker', 'question': 'Why?', 'answer': 'x', 'thread': 'https://example.slack.com/archives/C1/p1', 'usd': 0.1, 'runId': 'r2'}]))
    store.card_ids.insert_one({'_id': 'log|payments-api|WARN|a', 'n': 41})
    store.add_action({'type': 'dive', 'source': 'page', 'key': KEY, 'target': KEY, 'requestedBy': 'oscar.green@example.com', 'usd': 0.4}, 'done', 'looked')
    store.add_action({'type': 'ask', 'source': 'page', 'key': 'ask', 'target': 'ask', 'text': 'hello', 'requestedBy': 'oscar.green@example.com', 'smallTalk': True, 'usd': 0.002}, 'done', 'hi')
    store.add_action({'type': 'assess', 'source': 'page', 'key': 'report:x', 'target': 'report:x', 'requestedBy': 'oscar.green@example.com', 'usd': 0.3})
    posted = client.post('/api/deploy-reports', json=report('first', usd=0.5, costNote='x'), headers=AUTH)
    assert posted.status_code == 201


def test_no_anonymous_readable_get_route_carries_spend(store: Store):
    # given
    people(store)
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        seed(store, client)
        routes = sorted({p for m, p in walk(client.app.routes) if m == 'GET'})

        # when
        client.cookies.clear()
        seen = {}
        for path in routes:
            if READS.get(path) not in ('read', 'open') or path in SKIPPED:
                continue
            res = client.get(fill(path), params={'key': KEY, 'q': 'payments', 'days': 30, 'limit': 50})
            if res.status_code == 200 and 'json' in res.headers.get('content-type', ''):
                seen[path] = spend_found(res.json())

    # then
    assert len(seen) > 20, 'the walk reached the readable routes'
    assert {p: found for p, found in seen.items() if found} == {}


def test_every_skipped_route_is_a_real_route_with_a_reason(store: Store):
    # given
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        routes = {p for m, p in walk(client.app.routes) if m == 'GET'}

    # then
    assert all(reason for reason in SKIPPED.values())
    assert set(SKIPPED) - routes <= {'/api/cards/{num}.png'}


def test_the_spend_key_names_are_pinned():
    # then
    assert SPEND_KEY_NAMES == frozenset({'usd', 'spentToday', 'spent', 'budget', 'usage'})
    assert all(is_spend_key(k) for k in ('usd', 'advisorUsd', 'run_usd', 'spentToday', 'usage', 'spent', 'budget'))
    assert not any(is_spend_key(k) for k in ('cap', 'hourlyCap', 'pageAskCap', 'dailyCap', 'tokens', 'model'))


def test_an_unrelated_cap_is_kept_and_the_budget_cap_is_dropped_only_where_it_is_the_budget():
    # given
    payload = {'limits': {'cap': 25, 'spentToday': 2.8, 'pageAskCap': 6}, 'jiraAuto': {'cap': 10, 'hourlyCap': 4}, 'chat': {'dailyCap': 50, 'cap': 3}, 'usd': 1, 'run': {'advisorUsd': 2, 'model': 'm'}}

    # when
    plain = without_spend(payload)
    budget = without_budget(payload, ('limits',))

    # then
    assert plain == {'limits': {'cap': 25, 'pageAskCap': 6}, 'jiraAuto': {'cap': 10, 'hourlyCap': 4}, 'chat': {'dailyCap': 50, 'cap': 3}, 'run': {'model': 'm'}}
    assert budget['limits'] == {'pageAskCap': 6} and budget['jiraAuto'] == {'cap': 10, 'hourlyCap': 4} and budget['chat'] == {'dailyCap': 50, 'cap': 3}


def test_token_counts_on_run_records_are_masked_for_an_unauthenticated_reader():
    # given
    run = {'id': 'r1', 'model': 'claude-sonnet-5-5', 'usd': 0.2, 'usage': {'input_tokens': 5, 'output_tokens': 7}, 'recap': 'y'}

    # when
    masked = without_spend([run])

    # then
    assert masked == [{'id': 'r1', 'model': 'claude-sonnet-5-5', 'recap': 'y'}]
