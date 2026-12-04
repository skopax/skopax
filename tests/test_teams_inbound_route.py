import json

import pytest
from fastapi.testclient import TestClient

from skopax.app import create_app
from skopax.botauth import BotKeys
from skopax.store import Store
from skopax.teamsbuttons import sig_of
from tests.conftest import AUTH, settings, state
from tests.teams_buttons_kit import AAD, ALI, Bus
from tests.teams_inbound_kit import SERVICE, Feed, token
from tests.teams_kit import open_card
from tests.test_teams_bot import APP, BOT, CONVERSATION, KEY, TENANT

PATH = '/api/teams/messages'


def invoke(row: str, verb: str = 'take') -> dict:
    return {'type': 'invoke', 'name': 'adaptiveCard/action', 'channelId': 'msteams', 'serviceUrl': SERVICE, 'from': {'id': '29:abc', 'aadObjectId': AAD},
            'conversation': {'id': CONVERSATION}, 'channelData': {'tenant': {'id': TENANT}}, 'value': {'action': {'type': 'Action.Execute', 'verb': verb, 'data': {'id': row}}, 'trigger': 'manual'}}


def signed() -> dict:
    return {'Authorization': f'Bearer {token(APP)}'}


@pytest.fixture
def served(store: Store):
    store.save({**state(open_card(KEY, sev='high', num=7)), 'initialized': True}, None)
    store.anomalies.update_one({'_id': KEY}, {'$set': {'teamsPosts': [{'route': 'bot1', 'ref': {'service': SERVICE.rstrip('/'), 'conversation': CONVERSATION, 'activity': '1700000000001'}}]}})
    with TestClient(create_app(settings(), store, transport=Bus(), operators_lookup=lambda email: email == ALI)) as c:
        made = c.post('/api/admin/plugins/teams/instances', json={'name': 'bot1', 'values': BOT | {'buttons': 'true'}, 'enabled': True}, headers=AUTH)
        assert made.status_code == 201, made.text
        c.app.state.teams_buttons.keys = BotKeys(fetch=Feed())
        c.row = store.teams_button_row(KEY, 'bot1', sig_of(store.anomaly(KEY), None), 'card')['id']
        yield c


def test_the_route_is_open_to_microsoft_without_a_login_and_without_a_csrf_origin(served, store: Store):
    # given
    body = json.dumps(invoke(served.row)).encode()

    # when
    sent = served.post(PATH, content=body, headers=signed() | {'Origin': 'https://teams.example.net', 'Content-Type': 'application/json'})

    # then
    assert sent.status_code == 200 and sent.headers['content-type'].startswith('application/json')
    answer = sent.json()
    assert answer['statusCode'] == 200 and answer['type'] == 'application/vnd.microsoft.card.adaptive' and answer['value']['type'] == 'AdaptiveCard'
    assert store.anomaly(KEY)['triage'] == 'progress'


def test_a_call_without_microsofts_token_is_a_bare_401_whatever_it_carries(served, store: Store):
    # given
    body = json.dumps(invoke(served.row)).encode()

    # when
    none = served.post(PATH, content=body)
    skopax_token = served.post(PATH, content=body, headers=AUTH)
    junk = served.post(PATH, content=body, headers={'Authorization': 'Bearer abc.def.ghi'})

    # then
    for sent in (none, skopax_token, junk):
        assert sent.status_code == 401 and sent.content == b''
    assert store.anomaly(KEY).get('triage') is None


def test_other_activity_types_are_answered_with_nothing(served):
    # given
    body = json.dumps({'type': 'conversationUpdate', 'channelId': 'msteams', 'serviceUrl': SERVICE, 'channelData': {'tenant': {'id': TENANT}}}).encode()

    # when
    sent = served.post(PATH, content=body, headers=signed())

    # then
    assert sent.status_code == 200 and sent.content == b''


def test_a_body_over_the_limit_is_refused_before_it_is_read_through(served):
    # given
    body = json.dumps({'type': 'message', 'text': 'x' * 70000}).encode()

    # when
    sent = served.post(PATH, content=body, headers=signed())

    # then
    assert sent.status_code == 413 and sent.content == b''


def test_a_flood_from_one_address_is_slowed_down(store: Store, monkeypatch):
    # given
    monkeypatch.setattr('skopax.app.TEAMS_PER_MINUTE', 2)
    with TestClient(create_app(settings(), store, transport=Bus())) as c:

        # when
        codes = [c.post(PATH, content=b'{}').status_code for _ in range(4)]

    # then
    assert codes == [401, 401, 429, 429]


def test_the_route_is_listed_in_the_api_docs():
    # given
    docs = open('docs/api.md', encoding='utf-8').read()

    # then
    assert f'`{PATH}` | bot token |' in docs and 'bearer token Microsoft' in docs
