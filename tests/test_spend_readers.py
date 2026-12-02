import dataclasses

from fastapi.testclient import TestClient

from tests.conftest import AUTH, anomaly, state
from tests.test_auth import app_client, sso_settings
from tests.test_investigator_board import busy
from tests.test_role_classes import OPERATOR, VIEWER, people
from skopax.auth import SESSION_COOKIE
from skopax.store import Store, iso, utc_now

KEY = 'log|checkout-service|ERROR|boom'
SPEND_PATHS = ('/api/investigator/status', '/api/investigator/usage', '/api/server', '/api/requests', '/api/investigations', '/api/card-runs')


def spend_keys(value, found=None):
    found = [] if found is None else found
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ('usd', 'spentToday', 'cap'):
                found.append(k)
            spend_keys(v, found)
    elif isinstance(value, list):
        for v in value:
            spend_keys(v, found)
    return found


def seeded(store: Store, client: TestClient) -> None:
    busy(store)
    client.put('/api/state', json=state(anomaly(KEY)), headers=AUTH)
    store.add_investigation({'id': 'run-card', 'mode': 'live', 'trigger': 'cards', 'keys': [KEY], 'startedAt': iso(utc_now()), 'outcome': 'done', 'usd': 0.2, 'recap': 'y'})
    asked = store.add_action({'type': 'ask', 'source': 'page', 'key': 'ask', 'target': 'ask', 'text': 'Why?', 'cards': [], 'requestedBy': 'oscar.green@example.com'})
    store.add_investigation({'id': 'run-req', 'mode': 'live', 'trigger': 'ask', 'actionId': asked['id'], 'keys': [], 'startedAt': '2026-11-29T10:00:00Z', 'outcome': 'done', 'usd': 0.31, 'recap': 'x'})


def read(client: TestClient, who: str, cookies: dict[str, str]) -> dict[str, dict]:
    client.cookies.clear()
    headers = {}
    if who == 'token':
        headers = AUTH
    elif who in cookies:
        client.cookies.set(SESSION_COOKIE, cookies[who])
    got = {p: client.get(p, headers=headers) for p in SPEND_PATHS}
    client.cookies.clear()
    assert {p: r.status_code for p, r in got.items()} == dict.fromkeys(SPEND_PATHS, 200), who
    return {p: r.json() for p, r in got.items()}


def test_an_unauthenticated_reader_gets_no_spend_or_cap_figures_and_every_signed_in_reader_still_does(store: Store):
    # given
    cookies = people(store)
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        seeded(store, client)

        # when
        seen = {who: read(client, who, cookies) for who in ('anonymous', 'viewer', 'operator', 'token')}

    # then
    for path, body in seen['anonymous'].items():
        assert spend_keys(body) == [], path
    for who in ('viewer', 'operator', 'token'):
        assert 'spentToday' in seen[who]['/api/investigator/status']['limits'] and 'cap' in seen[who]['/api/investigator/status']['limits'], who
        assert [r['usd'] for r in seen[who]['/api/investigator/status']['recent'] if r['id'] == 'run-0'] == [0.42], who
        assert [r['run']['usd'] for r in seen[who]['/api/requests'] if r['run'] and r['run'].get('usd') is not None] == [0.31], who
        assert 'usd' in seen[who]['/api/investigator/usage'], who
        assert 'spentToday' in seen[who]['/api/server']['investigate'] and 'cap' in seen[who]['/api/server']['investigate'], who
        assert any('usd' in r for r in seen[who]['/api/investigations']), who
        assert all('usd' in v for v in seen[who]['/api/card-runs'].values()) and seen[who]['/api/card-runs'], who


def test_an_unauthenticated_reader_still_gets_everything_else_the_status_page_shows(store: Store):
    # given
    people(store)
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        seeded(store, client)

        # when
        status = client.get('/api/investigator/status').json()
        info = client.get('/api/server').json()['investigate']

    # then
    assert {'run-0', 'run-req'} <= {r['id'] for r in status['recent']}
    assert status['limits']['perPersonCap'] > 0 and status['limits']['pageAskCap'] > 0 and 'slackAskCap' in status['limits']
    assert {'mode', 'enabled', 'stopped', 'problem'} <= set(info)
    assert {'run-0', 'run-req'} <= {r['id'] for r in client.get('/api/investigations').json()}


def test_a_bad_token_is_treated_as_unauthenticated(store: Store):
    # given
    people(store)
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        seeded(store, client)

        # when
        bad = client.get('/api/investigator/status', headers={'Authorization': 'Bearer nope'})

    # then
    assert bad.status_code == 401 and spend_keys(bad.json()) == []


def test_asking_stays_an_operator_action_on_both_ask_endpoints(store: Store):
    # given
    cookies = people(store)
    ask = {'type': 'ask', 'key': 'ask', 'text': 'Why did it fire?'}
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        seen = {}

        # when
        for who in ('anonymous', 'viewer'):
            client.cookies.clear()
            if who in cookies:
                client.cookies.set(SESSION_COOKIE, cookies[who])
            seen[who] = (client.post('/api/actions', json=ask).status_code, client.post('/api/chats', json={'text': 'Why?'}).status_code)
        client.cookies.clear()

    # then
    assert seen == {'anonymous': (401, 401), 'viewer': (403, 403)}
    assert OPERATOR != VIEWER
