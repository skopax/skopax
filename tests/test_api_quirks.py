import dataclasses

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import AutoReconnect

from skopax.apitokens import ApiTokens
from skopax.auth import SESSION_COOKIE
from skopax.messages import msg
from skopax.sessions import Sessions, session_secret
from skopax.store import Store
from skopax.users import Users
from tests.conftest import ADMIN_EMAIL, AUTH, anomaly, ready_app, settings, state
from tests.test_api_docs import KEY, as_role, world
from tests.test_auth import sso_settings

PAGE_ONLY = [('PATCH', '/api/me', {'name': 'New Name'}), ('POST', '/api/me/password', {'current': 'a' * 12, 'new': 'b' * 12}),
             ('GET', '/api/me/notice-mail', None), ('PUT', '/api/me/notice-mail', {'on': False, 'kinds': []}),
             ('GET', '/chat-continue/aaaa-bbbb-cccc', None), ('POST', '/chat/project/threads', {})]
ALICE = 'alice@example.com'


def open_client(store: Store, **over) -> TestClient:
    return TestClient(ready_app(dataclasses.replace(settings(), **over), store), base_url='https://testserver', follow_redirects=False)


def test_a_valid_token_on_a_page_only_route_is_refused_with_403_while_anonymous_and_a_wrong_token_stay_401(store: Store):
    # given
    s = settings()
    secrets = world(store, s)

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver', follow_redirects=False) as client:
        tokens = {role: [client.request(m, p, json=b, headers=as_role(secrets, role)) for m, p, b in PAGE_ONLY] for role in ('viewer', 'operator', 'admin')}
        boot = [client.request(m, p, json=b, headers=AUTH) for m, p, b in PAGE_ONLY]
        wrong = [client.request(m, p, json=b, headers={'Authorization': 'Bearer nope'}) for m, p, b in PAGE_ONLY]
        anonymous = [client.request(m, p, json=b) for m, p, b in PAGE_ONLY[:2] + PAGE_ONLY[3:4] + PAGE_ONLY[5:]]
        anonymous_mail = client.get('/api/me/notice-mail')
        anonymous_chat = client.get('/chat-continue/aaaa-bbbb-cccc')

    # then
    page_only = {'detail': msg('access.page_only')}
    assert msg('access.page_only') == 'This route is for the page only; API tokens cannot use it.'
    for got in [*tokens.values(), boot]:
        assert [(r.status_code, r.json()) for r in got] == [(403, page_only)] * len(PAGE_ONLY)
    assert [(r.status_code, r.json()) for r in wrong] == [(401, {'detail': msg('access.token_invalid')})] * len(PAGE_ONLY)
    assert {r.status_code for r in anonymous} == {401}
    assert all(r.json() != page_only for r in anonymous)
    assert (anonymous_mail.status_code, anonymous_mail.json()) == (401, {'detail': 'log in first'})
    assert (anonymous_chat.status_code, anonymous_chat.headers['location']) == (303, '/login?next=/chat-continue/aaaa-bbbb-cccc')


def test_a_database_error_while_judging_a_token_on_a_chat_route_is_a_503(store: Store, monkeypatch):
    # given
    s = settings()
    secrets = world(store, s)

    def broken(self, *a, **k):
        raise AutoReconnect('down')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver', follow_redirects=False) as client:
        monkeypatch.setattr(ApiTokens, 'resolve', broken)
        chat = client.post('/chat/project/threads', json={}, headers=as_role(secrets, 'operator'))
        later = client.get('/chat-continue/aaaa-bbbb-cccc', headers=as_role(secrets, 'operator'))

    # then
    assert (chat.status_code, chat.json()) == (503, {'detail': msg('db.unavailable')})
    assert later.status_code == 503


def test_a_person_on_the_page_still_reaches_the_page_only_routes(store: Store):
    # given
    s = dataclasses.replace(sso_settings(), public_read=False)
    Users(store.db).create(ALICE, 'Alice', 'operator')
    cookie = Sessions(session_secret(store.db, s), 3600, 7200).issue(ALICE, 'operator', 'local')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver', follow_redirects=False) as client:
        client.cookies.set(SESSION_COOKIE, cookie)
        mail = client.get('/api/me/notice-mail')
        renamed = client.patch('/api/me', json={'name': 'Alice A'})

    # then
    assert (mail.status_code, renamed.status_code) == (200, 200)


@pytest.mark.parametrize('how', ['wrong', 'revoked', 'expired'])
def test_under_public_read_a_get_with_a_bad_token_answers_401_like_the_post_while_no_header_stays_a_guest(store: Store, how: str):
    # given
    store.save(state(anomaly(KEY, num=7)), None)
    live = ApiTokens(store.db)
    token, doc = live.create('old-one', 'operator', ADMIN_EMAIL, expires_days=1)
    if how == 'revoked':
        live.revoke(doc['id'], ADMIN_EMAIL)
    if how == 'expired':
        store.db['api_tokens'].update_one({'_id': doc['id']}, {'$set': {'expiresTs': 1.0}})
    given = {'Authorization': f'Bearer {"nope" if how == "wrong" else token}'}

    # when
    with open_client(store, public_read=True) as client:
        get = client.get('/api/state', headers=given)
        post = client.post('/api/actions', json={'type': 'reopen', 'key': KEY}, headers=given)
        other = client.get('/api/cards/7', headers=given)
        guest = client.get('/api/state')

    # then
    assert (get.status_code, get.json()) == (401, {'detail': msg('access.token_invalid')})
    assert (post.status_code, post.json()) == (get.status_code, get.json())
    assert (other.status_code, other.json()) == (401, {'detail': msg('access.token_invalid')})
    assert guest.status_code == 200


def test_under_public_read_a_valid_token_reads_in_full_and_a_session_without_a_header_is_not_judged_on_a_token(store: Store):
    # given
    s = dataclasses.replace(sso_settings(), public_read=True)
    secrets = world(store, s)
    Users(store.db).create(ALICE, 'Alice', 'viewer')
    cookie = Sessions(session_secret(store.db, s), 3600, 7200).issue(ALICE, 'viewer', 'local')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver', follow_redirects=False) as client:
        with_token = client.get('/api/state', headers=as_role(secrets, 'viewer'))
        client.cookies.set(SESSION_COOKIE, cookie)
        with_cookie = client.get('/api/state')
        cookie_and_wrong = client.get('/api/state', headers={'Authorization': 'Bearer nope'})
        client.cookies.clear()
        guest = client.get('/api/state')

    # then
    assert (with_token.status_code, with_cookie.status_code, guest.status_code) == (200, 200, 200)
    assert cookie_and_wrong.status_code == 401


FIRST_PARTY = [
    {'type': 'take', 'target': KEY, 'key': KEY, 'label': 'Take it'},
    {'type': 'take', 'target': KEY, 'key': KEY, 'ticket': 'OPS-123', 'reason': 'on it', 'label': 'Take it with OPS-123'},
    {'type': 'keep', 'target': KEY, 'key': KEY, 'label': 'Keep open'},
    {'type': 'link', 'target': KEY, 'key': KEY, 'ticket': 'OPS-123', 'label': 'Link'},
    {'type': 'severity', 'target': KEY, 'key': KEY, 'sev': 'warn', 'label': 'Severity'},
    {'type': 'severity', 'target': KEY, 'key': KEY, 'sev': 'auto', 'label': 'Back to the signal'},
    {'type': 'dive', 'target': KEY, 'key': KEY, 'label': 'Investigate'},
    {'type': 'mute', 'target': KEY, 'key': KEY, 'hours': 24, 'label': 'Mute'},
    {'type': 'mute', 'target': KEY, 'key': KEY, 'hours': 168, 'label': 'Mute for a week'},
    {'type': 'unmute', 'target': KEY, 'key': KEY, 'label': 'Unmute'},
    {'type': 'known', 'target': KEY, 'key': KEY, 'reason': 'known noise', 'label': 'Known noise'},
    {'type': 'reopen', 'target': KEY, 'key': KEY, 'label': 'Reopen'},
    {'type': 'resolve', 'target': KEY, 'key': KEY, 'kind': 'fixed', 'reason': 'rolled back', 'label': 'Resolve (fixed)'},
    {'type': 'resolve', 'target': KEY, 'key': KEY, 'label': 'Resolve (no action needed)'},
    {'type': 'resolve', 'target': KEY, 'key': KEY, 'kind': 'duplicate', 'ref': 'OPS-123', 'label': 'Resolve (duplicate)'},
    {'type': 'group', 'target': KEY, 'key': KEY, 'parent': 'log|other|ERROR|x', 'label': 'Group'},
    {'type': 'postdeploy', 'key': 'postdeploy', 'target': 'postdeploy', 'label': 'Post-deploy check'},
    {'type': 'assess', 'key': 'report:aaaa-bbbb', 'target': 'report:aaaa-bbbb', 'reportId': 'aaaa-bbbb'},
    {'type': 'ask', 'key': 'ask', 'text': 'Why?', 'cards': [KEY]},
    {'type': 'ticket', 'target': KEY, 'key': KEY, 'title': 'Fix it', 'description': 'More', 'points': 2, 'project': 'OPS', 'epic': 'OPS-9', 'scope': ['a'], 'sprint': True, 'fields': {'team': 'x'}, 'label': 'Create'},
]


def test_a_card_action_with_a_field_the_model_lacks_is_refused_with_422_naming_it_and_creates_nothing(store: Store):
    # given
    s = settings()
    secrets = world(store, s)
    ops = as_role(secrets, 'operator')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver') as client:
        typo = client.post('/api/actions', json={'type': 'mute', 'key': KEY, 'hour': 4}, headers=ops)
        two = client.post('/api/actions', json={'type': 'take', 'key': KEY, 'hour': 4, 'tickt': 'OPS-123'}, headers=ops)
        listed = client.get('/api/actions', headers=ops).json()

    # then
    assert typo.status_code == 422
    assert [(e['type'], e['loc']) for e in typo.json()['detail']] == [('extra_forbidden', ['body', 'hour'])]
    assert sorted(e['loc'][-1] for e in two.json()['detail']) == ['hour', 'tickt']
    assert listed == []


def test_every_body_the_first_party_senders_post_to_the_action_route_is_still_accepted(store: Store):
    # given
    s = settings()
    secrets = world(store, s)
    ops = as_role(secrets, 'operator')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver') as client:
        got = [(body, client.post('/api/actions', json=body, headers=ops)) for body in FIRST_PARTY]

    # then
    assert [(b['type'], r.status_code) for b, r in got if r.status_code in (401, 403, 422)] == []


def test_a_bad_token_role_keeps_its_own_422_message(store: Store):
    # when
    with TestClient(ready_app(settings(), store), base_url='https://testserver') as client:
        bad = client.post('/api/admin/tokens', json={'name': 'ok-name', 'role': 'root'}, headers=AUTH)

    # then
    assert (bad.status_code, bad.json()) == (422, {'detail': msg('user.role_invalid')})
