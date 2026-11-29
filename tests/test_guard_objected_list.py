import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, settings
from tests.test_auth import sso_settings
from tests.test_read_gate import login_cookie
from skopax.app import create_app
from skopax.auth import SESSION_COOKIE
from skopax.store import Store
from skopax.users import Users

OPERATOR = 'olga.page@example.com'
CANARIES = ('canary-question', 'canary-answer', 'canary-reason')


def run(run_id: str, guard: dict | None, minute: int = 0, trigger: str = 'alert', outcome: str = 'done') -> dict:
    doc = {'_id': run_id, 'trigger': trigger, 'mode': 'live', 'keys': ['shop / checkout-service'], 'startedAt': f'2026-11-26T10:{minute:02d}:00Z', 'outcome': outcome, 'usd': 0.02,
           'recap': 'canary-answer', 'toolCalls': [], 'writes': []}
    if trigger == 'chat':
        doc |= {'keys': [], 'ask': {'text': 'canary-question', 'by': OPERATOR}}
    if guard is not None:
        doc['guard'] = guard | {'reason': 'canary-reason'}
    return doc


def ids(c: TestClient, **params) -> list[str]:
    got = c.get('/api/investigations', params={'limit': 100, 'guard': 'objected'} | params, headers=AUTH)
    assert got.status_code == 200
    return [r['id'] for r in got.json()]


MATCHING = {
    'noted': {'questions': 'pass', 'answers': 'pass', 'noted': True},
    'refuse': {'questions': 'refuse', 'answers': 'not run'},
    'qfailed': {'questions': 'failed', 'answers': 'not run'},
    'hold': {'questions': 'pass', 'answers': 'hold'},
    'mask': {'questions': 'pass', 'answers': 'mask', 'masked': 2},
    'afailed': {'questions': 'pass', 'answers': 'failed'},
    'dropped': {'questions': None, 'answers': 'dropped', 'outcome': 'dropped'},
    'fixed': {'questions': None, 'answers': 'pass', 'outcome': 'fixed'},
    'watch': {'questions': 'pass', 'answers': 'hold', 'watch': True},
    'watchfail': {'questions': 'failed', 'answers': 'pass', 'watch': True},
}


def test_every_objection_shape_is_listed_and_passed_or_unguarded_runs_are_not(store: Store):
    # given
    for n, (name, guard) in enumerate(MATCHING.items()):
        store.investigations.insert_one(run(name, guard, n))
    store.investigations.insert_one(run('held-run', None, 20, outcome='held'))
    store.investigations.insert_one(run('releasing-run', {'questions': 'pass', 'answers': 'pass'}, 21, outcome='releasing'))
    store.investigations.insert_one(run('passed', {'questions': 'pass', 'answers': 'pass'}, 22))
    store.investigations.insert_one(run('passed-in-watch', {'questions': 'pass', 'answers': 'pass', 'watch': True}, 23))
    store.investigations.insert_one(run('plain', None, 24))
    store.investigations.insert_one(run('notnoted', {'questions': 'pass', 'answers': 'pass', 'noted': False}, 25))

    # when
    with TestClient(create_app(settings(), store)) as c:
        found = ids(c)

    # then
    assert sorted(found) == sorted([*MATCHING, 'held-run', 'releasing-run'])


def test_chats_are_listed_and_stay_masked(store: Store):
    # given
    store.investigations.insert_one(run('chat-hold', {'questions': 'pass', 'answers': 'hold', 'masked': 0, 'category': 'leak', 'noted': True}, 1, trigger='chat'))
    store.investigations.insert_one(run('chat-pass', {'questions': 'pass', 'answers': 'pass', 'masked': 0}, 2, trigger='chat'))

    # when
    with TestClient(create_app(settings(), store)) as c:
        got = c.get('/api/investigations', params={'limit': 100, 'guard': 'objected'}, headers=AUTH).json()

    # then
    assert [r['id'] for r in got] == ['chat-hold']
    assert got[0]['guard'] == {'questions': 'pass', 'answers': 'hold', 'masked': 0, 'noted': True}
    assert [c for c in CANARIES if c in json.dumps(got, default=str)] == []


def test_an_old_objection_is_found_behind_more_than_a_hundred_newer_passed_runs(store: Store):
    # given
    store.investigations.insert_one(run('old-objection', {'questions': 'pass', 'answers': 'hold'}, 0, trigger='chat'))
    for n in range(120):
        store.investigations.insert_one(run(f'new-{n}', {'questions': 'pass', 'answers': 'pass'}, 1) | {'startedAt': f'2026-11-27T10:{n % 60:02d}:{n // 60:02d}Z'})

    # when
    with TestClient(create_app(settings(), store)) as c:
        found = ids(c)

    # then
    assert found == ['old-objection']


def test_newest_first_and_limit_are_respected(store: Store):
    # given
    for n in range(5):
        store.investigations.insert_one(run(f'r{n}', {'questions': 'pass', 'answers': 'hold'}, n))

    # when
    with TestClient(create_app(settings(), store)) as c:
        all_of = ids(c)
        two = ids(c, limit=2)

    # then
    assert all_of == ['r4', 'r3', 'r2', 'r1', 'r0']
    assert two == ['r4', 'r3']


def test_an_operator_gets_403_and_a_bad_value_gets_422(store: Store):
    # given
    store.investigations.insert_one(run('r1', {'questions': 'pass', 'answers': 'hold'}))
    Users(store.db).create(OPERATOR, 'Olga Page', 'operator')
    operator = login_cookie(store, OPERATOR, 'operator')

    # when
    with TestClient(create_app(sso_settings(), store)) as c:
        c.cookies.set(SESSION_COOKIE, operator)
        denied = c.get('/api/investigations', params={'guard': 'objected'})
    with TestClient(create_app(settings(), store)) as c:
        bad = c.get('/api/investigations', params={'guard': 'all'}, headers=AUTH)

    # then
    assert denied.status_code == 403 and denied.json()['detail'] == 'Admins only'
    assert bad.status_code == 422


def test_without_the_parameter_the_list_is_unchanged(store: Store):
    # given
    store.investigations.insert_one(run('hold', {'questions': 'pass', 'answers': 'hold'}, 1))
    store.investigations.insert_one(run('passed', {'questions': 'pass', 'answers': 'pass'}, 2))
    store.investigations.insert_one(run('chat', {'questions': 'pass', 'answers': 'pass'}, 3, trigger='chat'))

    # when
    with TestClient(create_app(settings(), store)) as c:
        plain = [r['id'] for r in c.get('/api/investigations', headers=AUTH).json()]
        nochats = c.get('/api/investigations', params={'chats': 'false'}, headers=AUTH).json()

    # then
    assert plain == ['chat', 'passed', 'hold']
    assert [r['id'] for r in nochats] == ['passed', 'hold']


def test_a_card_key_and_the_held_flag_narrow_the_objected_list(store: Store):
    # given
    store.investigations.insert_one(run('on-card', {'questions': 'pass', 'answers': 'mask', 'masked': 1}, 1))
    store.investigations.insert_one(run('other-card', {'questions': 'pass', 'answers': 'mask', 'masked': 1}, 2) | {'keys': ['shop / payments']})
    store.investigations.insert_one(run('chat', {'questions': 'refuse', 'answers': 'not run'}, 3, trigger='chat'))
    store.investigations.insert_one(run('held', {'questions': 'pass', 'answers': 'hold'}, 4, outcome='held'))
    store.investigations.insert_one(run('releasing', None, 5, outcome='releasing'))

    # when
    with TestClient(create_app(settings(), store)) as c:
        keyed = ids(c, key='shop / checkout-service')
        held = ids(c, held='true')
        everything = ids(c)

    # then
    assert keyed == ['releasing', 'held', 'on-card']
    assert held == ['releasing', 'held']
    assert everything == ['releasing', 'held', 'chat', 'other-card', 'on-card']


def many(store: Store, count: int, per_second: int = 1, trigger: str = 'alert') -> None:
    base = dt.datetime(2026, 11, 20, 8, 0, 0, tzinfo=dt.timezone.utc)
    for n in range(count):
        stamp = (base + dt.timedelta(seconds=n // per_second)).strftime('%Y-%m-%dT%H:%M:%SZ')
        store.investigations.insert_one(run(f'p{n:03d}', {'questions': 'pass', 'answers': 'hold'}, trigger=trigger) | {'startedAt': stamp})


def walk(c: TestClient) -> list[list[str]]:
    pages, got = [], c.get('/api/investigations', params={'limit': 100, 'guard': 'objected'}, headers=AUTH).json()
    while got and len(pages) < 6:
        pages.append([r['id'] for r in got])
        if len(got) < 100:
            break
        last = got[-1]['startedAt']
        got = c.get('/api/investigations', params={'limit': 100, 'guard': 'objected', 'before': last, 'seen': [r['id'] for r in got if r['startedAt'] == last]}, headers=AUTH).json()
    return pages


def test_before_pages_through_250_objected_runs_in_three_requests(store: Store):
    # given
    many(store, 250)

    # when
    with TestClient(create_app(settings(), store)) as c:
        pages = walk(c)

    # then
    assert [len(p) for p in pages] == [100, 100, 50]
    flat = [i for p in pages for i in p]
    assert flat == sorted(flat, reverse=True)
    assert len(set(flat)) == 250


def test_runs_sharing_a_start_second_across_a_page_edge_are_neither_lost_nor_doubled(store: Store):
    # given
    many(store, 250, per_second=7)

    # when
    with TestClient(create_app(settings(), store)) as c:
        pages = walk(c)
        first = c.get('/api/investigations', params={'limit': 100, 'guard': 'objected'}, headers=AUTH).json()

    # then
    assert first[-1]['startedAt'] == first[-2]['startedAt']
    assert len({store.investigations.find_one({'_id': i})['startedAt'] for i in (pages[0][-1], pages[1][0])}) == 1
    flat = [i for p in pages for i in p]
    assert len(flat) == 250 and len(set(flat)) == 250
    assert [len(p) for p in pages] == [100, 100, 50]


def test_before_alone_is_strict(store: Store):
    # given
    many(store, 6, per_second=2)

    # when
    with TestClient(create_app(settings(), store)) as c:
        got = c.get('/api/investigations', params={'guard': 'objected', 'before': '2026-11-20T08:00:01Z'}, headers=AUTH).json()

    # then
    assert [r['id'] for r in got] == ['p001', 'p000']


def test_chats_on_older_pages_stay_masked(store: Store):
    # given
    many(store, 130, trigger='chat')

    # when
    with TestClient(create_app(settings(), store)) as c:
        got = c.get('/api/investigations', params={'limit': 100, 'guard': 'objected', 'before': '2026-11-20T08:02:00Z'}, headers=AUTH).json()

    # then
    assert len(got) == 100 and all(r['trigger'] == 'chat' for r in got)
    assert [c for c in CANARIES if c in json.dumps(got, default=str)] == []


@pytest.mark.parametrize('before', ['yesterday', '2026-11-20', '2026-11-20T08:00:00', '2026-11-20T08:00:00+00:00', '2026-11-20T08:00:00.5Z', '2026-13-40T08:00:00Z', '2026-11-20T25:00:00Z', '{"$gt": ""}', '\uff12026-11-20T08:00:00Z', ''])
def test_a_bad_before_gets_422(store: Store, before: str):
    # given
    many(store, 3)

    # when
    with TestClient(create_app(settings(), store)) as c:
        got = c.get('/api/investigations', params={'guard': 'objected', 'before': before}, headers=AUTH)

    # then
    assert got.status_code == 422


def test_before_without_guard_gets_422_and_seen_without_before_gets_422(store: Store):
    # given
    many(store, 3)

    # when
    with TestClient(create_app(settings(), store)) as c:
        plain = c.get('/api/investigations', params={'before': '2026-11-20T08:00:01Z'}, headers=AUTH)
        orphan = c.get('/api/investigations', params={'guard': 'objected', 'seen': ['p001']}, headers=AUTH)
        weird = c.get('/api/investigations', params={'guard': 'objected', 'before': '2026-11-20T08:00:01Z', 'seen': ['{"$ne": 1}']}, headers=AUTH)

    # then
    assert plain.status_code == 422 and orphan.status_code == 422 and weird.status_code == 422


def test_an_operator_cannot_page_older_objections(store: Store):
    # given
    many(store, 3)
    Users(store.db).create(OPERATOR, 'Olga Page', 'operator')
    operator = login_cookie(store, OPERATOR, 'operator')

    # when
    with TestClient(create_app(sso_settings(), store)) as c:
        c.cookies.set(SESSION_COOKIE, operator)
        denied = c.get('/api/investigations', params={'guard': 'objected', 'before': '2026-11-20T08:00:01Z'})

    # then
    assert denied.status_code == 403


def test_the_declined_mark_reaches_an_admin_run_view_and_no_one_else(store: Store):
    # given
    store.investigations.insert_one(run('r1', {'questions': 'pass', 'answers': 'hold', 'category': 'other', 'declined': True, 'noted': True}, 3))
    Users(store.db).create(OPERATOR, 'Olga Page', 'operator')
    operator = login_cookie(store, OPERATOR, 'operator')

    # when
    with TestClient(create_app(settings(), store)) as c:
        admin = c.get('/api/investigations/r1', headers=AUTH).json()
    with TestClient(create_app(sso_settings(), store)) as c:
        c.cookies.set(SESSION_COOKIE, operator)
        seen = c.get('/api/investigations/r1')
        listed = c.get('/api/investigations', params={'limit': 100})

    # then
    assert admin['guard']['declined'] is True and admin['guard']['category'] == 'other'
    assert seen.status_code == 200 and 'declined' not in json.dumps(seen.json()) and 'category' not in json.dumps(seen.json())
    assert listed.status_code == 200 and 'declined' not in json.dumps(listed.json())
