import logging

import pytest
from pymongo.errors import PyMongoError

from skopax.identities import IdentityPass, after_refresh_of
from skopax.instances import Instances, PluginState
from skopax.registry import Registry
from skopax.runtime import Runtime
from skopax.sealer import Sealer
from skopax.store import Store
from skopax.users import Users

ISSUER = 'https://idp.example.com'
ALIAS = 'https://login.example.com'
SUB = 'alice-subject'
ALICE = 'alice@example.com'


def stored(users: Users):
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': ALIAS, 'sub': SUB}}})
    return users


def counted(users: Users) -> list:
    calls = []
    original = users.clear_shared_identities

    def clear(issuers=()):
        calls.append(issuers)
        return original(issuers)

    users.clear_shared_identities = clear
    return calls


def test_an_unknown_issuer_runs_nothing_and_is_not_marked_done(store: Store):
    # given
    users = stored(Users(store.db))
    calls = counted(users)
    known = []
    once = IdentityPass(users, lambda: tuple(known))

    # when
    once.run()
    known.extend([ALIAS, ISSUER])
    once.run()

    # then
    assert calls == [(ALIAS, ISSUER)]
    assert users.col.find_one({'_id': ALICE})['ssoIdentity']['iss'] == ISSUER


def test_a_second_call_with_the_same_issuers_makes_no_database_call(store: Store):
    # given
    users = stored(Users(store.db))
    calls = counted(users)
    once = IdentityPass(users, lambda: (ALIAS, ISSUER))

    # when
    once.run()
    once.run()

    # then
    assert len(calls) == 1


def test_a_changed_issuer_set_runs_the_pass_again(store: Store):
    # given
    users = stored(Users(store.db))
    calls = counted(users)
    known = [(ALIAS, ISSUER)]
    once = IdentityPass(users, lambda: known[0])

    # when
    once.run()
    known[0] = (ISSUER, ALIAS)
    once.run()

    # then
    assert calls == [(ALIAS, ISSUER), (ISSUER, ALIAS)]


def test_a_database_error_is_logged_not_marked_done_and_retried(store: Store, caplog):
    # given
    users = stored(Users(store.db))
    original = users.clear_shared_identities
    failing = [True]

    def clear(issuers=()):
        if failing[0]:
            raise PyMongoError('down')
        return original(issuers)

    users.clear_shared_identities = clear
    once = IdentityPass(users, lambda: (ALIAS, ISSUER))

    # when
    with caplog.at_level(logging.WARNING):
        once.run()
        failing[0] = False
        once.run()

    # then
    assert any('not normalised' in r.getMessage() for r in caplog.records)
    assert users.col.find_one({'_id': ALICE})['ssoIdentity']['iss'] == ISSUER


def test_a_heal_that_raises_still_runs_the_pass_and_both_failures_are_logged(store: Store, caplog):
    # given
    users = stored(Users(store.db))
    calls = counted(users)

    class Broken(IdentityPass):
        def run(self):
            super().run()
            raise RuntimeError('pass failed')

    def heal():
        raise ValueError('heal failed')

    run = after_refresh_of(heal, Broken(users, lambda: (ALIAS, ISSUER)).run)

    # when
    with caplog.at_level(logging.WARNING), pytest.raises(ValueError):
        run()

    # then
    assert len(calls) == 1
    assert any('RuntimeError' in r.getMessage() for r in caplog.records)


def test_the_pass_runs_when_the_refresh_step_of_the_runtime_calls_it(store: Store):
    # given
    users = stored(Users(store.db))
    calls = counted(users)
    healed = []
    registry = Registry.of()
    runtime = Runtime(registry, PluginState(store.db), Instances(store.db, registry, lambda: Sealer('k')))
    runtime.after_refresh = after_refresh_of(lambda: healed.append(1), IdentityPass(users, lambda: (ALIAS, ISSUER)).run)

    # when
    runtime.refresh()

    # then
    assert healed == [1] and len(calls) == 1
    assert users.col.find_one({'_id': ALICE})['ssoIdentity']['iss'] == ISSUER


def test_every_account_the_pass_clears_is_forgotten_by_the_token_cache(store: Store):
    # given
    users = stored(Users(store.db))
    users.upsert_sso('bob@example.com', 'Bob', 'viewer', verified=True)
    users.upsert_sso('carol@example.com', 'Carol', 'viewer', verified=True)
    users.col.update_one({'_id': 'bob@example.com'}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': SUB}}})
    users.col.update_one({'_id': 'carol@example.com'}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': 'carol-subject'}}})
    forgotten = []
    once = IdentityPass(users, lambda: (ALIAS, ISSUER), forgotten.append)

    # when
    once.run()

    # then
    assert sorted(forgotten) == [ALICE, 'bob@example.com']
    assert users.col.find_one({'_id': ALICE}).get('ssoIdentity') is None
    assert users.col.find_one({'_id': 'carol@example.com'})['ssoIdentity'] == {'iss': ISSUER, 'sub': 'carol-subject'}
