import dataclasses
import logging
from types import SimpleNamespace

import pytest
from pymongo.errors import DuplicateKeyError

from skopax.mcpauth import Forbidden, McpAuth, McpUser
from skopax.messages import msg
from skopax.oidc import OidcError, Provider as OidcProvider
from skopax.signin import Refused
from skopax.store import Store
from skopax.users import Users, admin_row
from tests.sso_kit import FakeIdp, app_client, log_in
from tests.test_mcp_identity import ALICE, mcp_settings, mint, rpc
from tests.test_signin_trust import ISSUER, signin_of

SUB = 'alice-subject'
RESTRICTED = {'sso_new_accounts': 'added-only'}
STRICT = {'sso_require_verified_email': True}


def token_claims(**over) -> dict:
    return {k: v for k, v in ({'iss': ISSUER, 'sub': SUB, 'email': ALICE} | over).items() if v is not None}


def account(store: Store, bound: dict | None = None, opened: bool = True, disabled: bool = False) -> Users:
    users = Users(store.db)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    if bound is not None:
        users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': bound}})
    if not opened:
        users.col.update_one({'_id': ALICE}, {'$set': {'opened': False}})
    if disabled:
        users.col.update_one({'_id': ALICE}, {'$set': {'disabled': True}})
    return users


def outcome(signin, claims: dict):
    try:
        return signin.mcp(claims, ISSUER).email
    except Refused as e:
        return e.reason, e.why


@pytest.mark.parametrize('over', [RESTRICTED, STRICT, RESTRICTED | STRICT], ids=['restricted', 'strict', 'both'])
def test_a_token_without_email_verified_is_accepted_for_the_account_bound_to_the_same_issuer_and_subject(store: Store, over: dict):
    # given
    account(store, {'iss': ISSUER, 'sub': SUB})
    signin = signin_of(store, **over)

    # when
    got = outcome(signin, token_claims())

    # then
    assert got == ALICE


@pytest.mark.parametrize('over', [RESTRICTED, STRICT], ids=['restricted', 'strict'])
def test_every_other_binding_state_is_refused(store: Store, over: dict):
    # given
    signin = signin_of(store, **over)
    account(store, {'iss': ISSUER, 'sub': SUB})

    # when
    other_sub = outcome(signin, token_claims(sub='mallory-subject'))
    other_issuer = outcome(signin, token_claims(iss='https://other.example.com'))
    false = outcome(signin, token_claims(email_verified=False))
    text_false = outcome(signin, token_claims(email_verified='false'))
    no_sub = outcome(signin, token_claims(sub=None))
    other_person = outcome(signin, token_claims(email='bob@example.com', sub='bob-subject'))

    # then
    assert other_sub[0] in ('unconfirmed', 'unverified') and other_sub[1] == 'identity-mismatch'
    assert other_issuer[1] == 'identity-mismatch'
    assert false[1] == 'claim-false' and text_false[1] == 'claim-false'
    assert no_sub[1] == 'claim-missing'
    assert other_person[1] == 'claim-missing'


@pytest.mark.parametrize('over', [RESTRICTED, STRICT], ids=['restricted', 'strict'])
def test_an_account_with_no_stored_identity_or_not_yet_opened_is_refused(store: Store, over: dict):
    # given
    signin = signin_of(store, **over)
    users = account(store)

    # when
    unbound = outcome(signin, token_claims())
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': SUB}, 'opened': False}})
    unopened = outcome(signin, token_claims())
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': ISSUER}}, '$unset': {'opened': ''}})
    no_stored_sub = outcome(signin, token_claims())
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': ''}}})
    empty_sub = outcome(signin, token_claims(sub=''))

    # then
    assert unbound[1] == 'claim-missing'
    assert unopened[0] in ('unconfirmed', 'unverified') and unopened[1] == 'claim-missing'
    assert no_stored_sub[1] == 'claim-missing' and empty_sub[1] == 'claim-missing'


def test_a_disabled_bound_account_is_refused_as_disabled_and_the_domain_check_still_applies(store: Store):
    # given
    account(store, {'iss': ISSUER, 'sub': SUB}, disabled=True)
    disabled = signin_of(store, **RESTRICTED)
    domain = signin_of(store, sso_allowed_domains=('example.org',))

    # when
    off = outcome(disabled, token_claims())
    wrong_domain = outcome(domain, token_claims())

    # then
    assert off == ('disabled', None)
    assert wrong_domain[0] == 'domain'


def test_a_bound_local_account_with_a_matching_link_opens_mcp_without_the_claim(store: Store):
    # given
    users = Users(store.db)
    users.create(ALICE, 'Alice', 'operator')
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoLink': {'state': 'bound', 'iss': ISSUER, 'sub': SUB}}})
    signin = signin_of(store, **RESTRICTED)

    # when
    same = outcome(signin, token_claims())
    other = outcome(signin, token_claims(sub='mallory-subject'))

    # then
    assert same == ALICE and other[1] == 'identity-mismatch'


def test_a_page_sign_in_with_a_verified_email_stores_the_identity_and_a_claimless_one_does_not(store: Store):
    # given
    users = account(store)
    signin = signin_of(store, sso_require_verified_email=False)

    # when
    signin.page({'iss': ISSUER, 'sub': 'ghost', 'email': ALICE}, ISSUER)
    claimless = (users.get(ALICE) or {}).get('ssoIdentity')
    signin.page({'iss': ISSUER, 'sub': SUB, 'email': ALICE, 'email_verified': True}, ISSUER)
    stored = (users.get(ALICE) or {}).get('ssoIdentity')

    # then
    assert claimless is None
    assert stored == {'iss': ISSUER, 'sub': SUB}


def test_the_refusal_says_which_claim_is_missing_and_that_a_page_sign_in_links_the_identity(store: Store):
    # given
    account(store)
    strict = signin_of(store, **STRICT)
    auth = McpAuth(strict.settings, None, strict, 'https://skopax.example.com')

    # when
    with pytest.raises(Forbidden) as missing:
        auth._signed_in(token_claims(), ISSUER)
    with pytest.raises(Forbidden) as false:
        auth._signed_in(token_claims(email_verified=False), ISSUER)
    with pytest.raises(Forbidden) as no_email:
        McpAuth(*[signin_of(store, **RESTRICTED).settings, None, signin_of(store, **RESTRICTED), 'https://h'])._signed_in(token_claims(email=None), ISSUER)

    # then
    assert missing.value.detail == msg('mcp.unverified_missing') and 'page' in missing.value.detail and missing.value.why == 'claim-missing'
    assert false.value.detail == msg('mcp.unverified') and false.value.why == 'claim-false'
    assert no_email.value.detail == msg('mcp.unconfirmed_email') and no_email.value.why == 'email-missing'


def test_over_http_a_restricted_install_takes_a_claimless_token_after_one_page_sign_in(store: Store):
    # given
    idp = FakeIdp()
    users = Users(store.db)
    users.create(ALICE, 'Alice', 'operator', source='sso')
    users.col.update_one({'_id': ALICE}, {'$set': {'opened': False}})
    client = app_client(store, idp, mcp_settings(idp, **RESTRICTED))
    bearer = mint(idp, email=ALICE, sub='alice-sub')

    # when
    with client as c:
        before = rpc(c, 'tools/list', bearer)
        page = log_in(c, idp, email=ALICE, sub='alice-sub', email_verified=True)
        after = rpc(c, 'tools/list', bearer)
        other = rpc(c, 'tools/list', mint(idp, email=ALICE, sub='mallory-sub'))

    # then
    assert page.status_code == 303
    assert before.status_code == 403 and before.json() == {'detail': msg('mcp.unconfirmed_missing')}
    assert after.status_code == 200
    assert other.status_code == 403 and other.json() == {'detail': msg('mcp.unconfirmed_missing')}


BOB = 'bob@example.com'
ALIAS = 'https://login.example.com'
OUTSIDE = 'https://outside.example.com'


def verified(email: str, sub: str = SUB, iss: str = ISSUER) -> dict:
    return {'iss': iss, 'sub': sub, 'email': email, 'email_verified': True}


def test_one_identity_is_bound_to_one_account_and_the_latest_verified_sign_in_wins(store: Store):
    # given
    users = Users(store.db)
    signin = signin_of(store, **RESTRICTED)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    signin.page(verified(ALICE), ISSUER)
    held = (users.get(ALICE) or {}).get('ssoIdentity')

    # when
    signin.page(verified(BOB), ISSUER)
    alice = (users.get(ALICE) or {}).get('ssoIdentity')
    bob = (users.get(BOB) or {}).get('ssoIdentity')
    stolen = outcome(signin, token_claims())
    own = outcome(signin, token_claims(email=BOB))

    # then
    assert held == {'iss': ISSUER, 'sub': SUB} and alice is None and bob == {'iss': ISSUER, 'sub': SUB}
    assert stolen[1] == 'claim-missing' and own == BOB


def test_a_binding_through_an_issuer_alias_clears_the_same_sub_under_the_other_alias(store: Store):
    # given
    users = Users(store.db)
    signin = signin_of(store, **RESTRICTED)
    signin.issuers = lambda: (ISSUER, ALIAS)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    signin.page(verified(ALICE), ISSUER)

    # when
    signin.page(verified(BOB, iss=ALIAS), ALIAS)

    # then
    assert (users.get(ALICE) or {}).get('ssoIdentity') is None
    assert (users.get(BOB) or {}).get('ssoIdentity') == {'iss': ALIAS, 'sub': SUB}


def test_the_two_issuer_aliases_of_this_install_are_one_provider_for_the_binding_and_no_other_issuer_is(store: Store):
    # given
    account(store, {'iss': ISSUER, 'sub': SUB})
    signin = signin_of(store, **RESTRICTED)
    signin.issuers = lambda: (ISSUER, ALIAS)
    users = Users(store.db)

    # when
    page_then_mcp = outcome(signin, token_claims(iss=ALIAS))
    outside = outcome(signin, token_claims(iss=OUTSIDE))
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': OUTSIDE, 'sub': SUB}}})
    stored_outside = outcome(signin, token_claims(iss=ALIAS))
    stored_outside_same = outcome(signin, token_claims(iss=OUTSIDE))
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': ALIAS, 'sub': SUB}}})
    other_sub = outcome(signin, token_claims(sub='mallory-subject'))
    back = outcome(signin, token_claims())

    # then
    assert page_then_mcp == ALICE and back == ALICE
    assert outside[1] == 'identity-mismatch' and stored_outside[1] == 'identity-mismatch'
    assert stored_outside_same[1] == 'identity-mismatch', 'an issuer outside the set is never accepted, even when it matches the stored one'
    assert other_sub[1] == 'identity-mismatch'


def test_a_bound_local_link_keeps_the_exact_issuer_rule_under_an_alias(store: Store):
    # given
    users = Users(store.db)
    users.create(ALICE, 'Alice', 'operator')
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoLink': {'state': 'bound', 'iss': ISSUER, 'sub': SUB}}})
    signin = signin_of(store, **RESTRICTED)
    signin.issuers = lambda: (ISSUER, ALIAS)

    # when
    alias = outcome(signin, token_claims(iss=ALIAS))
    exact = outcome(signin, token_claims())

    # then
    assert alias[1] == 'identity-mismatch' and exact == ALICE


def test_a_domain_refused_token_never_reaches_the_database(store: Store, monkeypatch):
    # given
    signin = signin_of(store, sso_allowed_domains=('example.org',))
    monkeypatch.setattr(signin.users, 'get', lambda email: pytest.fail('the database was read'))

    # when
    got = outcome(signin, token_claims())

    # then
    assert got == ('domain', None)


def test_the_admin_row_hides_the_stored_identity(store: Store):
    # given
    users = account(store, {'iss': ISSUER, 'sub': SUB})

    # when
    row = admin_row(users.col.find_one({'_id': ALICE}), 0)

    # then
    assert 'ssoIdentity' not in row and SUB not in str(row)


def test_over_http_a_page_binding_is_taken_under_the_mcp_issuer_alias(store: Store):
    # given
    idp = FakeIdp()
    users = Users(store.db)
    users.create(ALICE, 'Alice', 'operator', source='sso')
    users.col.update_one({'_id': ALICE}, {'$set': {'opened': False}})
    client = app_client(store, idp, mcp_settings(idp, mcp_issuer=ALIAS, **RESTRICTED))

    # when
    with client as c:
        log_in(c, idp, email=ALICE, sub='alice-sub', email_verified=True)
        aliased = rpc(c, 'tools/list', mint(idp, email=ALICE, sub='alice-sub', iss=ALIAS))
        other = rpc(c, 'tools/list', mint(idp, email=ALICE, sub='mallory-sub', iss=ALIAS))

    # then
    assert aliased.status_code == 200
    assert other.status_code == 403


BOB = 'bob@example.com'


def holder(users: Users, email: str, sub: str = SUB):
    users.upsert_sso(email, email.split('@')[0], 'viewer', verified=True)
    users.col.update_one({'_id': email}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': sub}}})


def identity_of(users: Users, email: str):
    return (users.col.find_one({'_id': email}) or {}).get('ssoIdentity')


def test_the_index_stops_two_sso_accounts_from_holding_the_same_identity(store: Store):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    holder(users, ALICE)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    users.upsert_sso('carol@example.com', 'Carol', 'viewer', verified=True)

    # when
    with pytest.raises(DuplicateKeyError):
        users.col.update_one({'_id': BOB}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': SUB}}})
    users.col.update_one({'_id': BOB}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': 'bob-subject'}}})

    # then
    assert identity_of(users, ALICE) == {'iss': ISSUER, 'sub': SUB}
    assert identity_of(users, BOB) == {'iss': ISSUER, 'sub': 'bob-subject'}
    assert identity_of(users, 'carol@example.com') is None


def test_building_the_index_clears_identities_that_two_accounts_already_hold(store: Store):
    # given
    users = Users(store.db)
    holder(users, ALICE)
    holder(users, BOB)
    holder(users, 'carol@example.com', 'carol-subject')

    # when
    users.ensure_indexes()

    # then
    assert identity_of(users, ALICE) is None and identity_of(users, BOB) is None
    assert identity_of(users, 'carol@example.com') == {'iss': ISSUER, 'sub': 'carol-subject'}
    with pytest.raises(DuplicateKeyError):
        users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': 'carol-subject'}}})


def test_binding_takes_the_identity_from_its_old_holder_first(store: Store):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    holder(users, BOB)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)

    # when
    moved = users.bind_identity(ALICE, ISSUER, SUB)

    # then
    assert identity_of(users, ALICE) == {'iss': ISSUER, 'sub': SUB}
    assert identity_of(users, BOB) is None
    assert moved == [BOB]


def racing(users: Users, always: bool):
    original = users.evict_identity
    calls = []

    def evict(key, issuers, sub):
        done = original(key, issuers, sub)
        calls.append(key)
        if always or len(calls) == 1:
            users.col.update_one({'_id': BOB}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': sub}}})
        return done

    users.evict_identity = evict
    return calls


def test_a_duplicate_key_race_evicts_once_more_and_then_binds(store: Store):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    calls = racing(users, always=False)

    # when
    moved = users.bind_identity(ALICE, ISSUER, SUB)

    # then
    assert len(calls) == 2
    assert identity_of(users, ALICE) == {'iss': ISSUER, 'sub': SUB} and identity_of(users, BOB) is None
    assert BOB in moved


def test_a_duplicate_key_race_that_repeats_stores_no_identity_and_logs_it(store: Store, caplog):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    calls = racing(users, always=True)

    # when
    with caplog.at_level(logging.WARNING):
        users.bind_identity(ALICE, ISSUER, SUB)

    # then
    assert len(calls) == 2
    assert identity_of(users, ALICE) is None
    assert any('identity' in r.getMessage() and ALICE in r.getMessage() for r in caplog.records)
    assert SUB not in caplog.text


def test_the_sign_in_still_succeeds_when_the_identity_cannot_be_stored(store: Store):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    signin = signin_of(store)
    signin.users = users
    racing(users, always=True)

    # when
    got = outcome(signin, token_claims(email_verified=True))

    # then
    assert got == ALICE and identity_of(users, ALICE) is None


def test_an_identity_that_leaves_an_account_stops_its_cached_mcp_access_at_once(store: Store):
    # given
    users = Users(store.db)
    holder(users, BOB)
    signin = signin_of(store)
    signin.users = users
    auth = McpAuth(signin.settings, None, signin, 'https://skopax.example.com')
    signin.on_unbound = auth.forget
    auth._keep('old-token', auth.clock() + 30, McpUser(name=BOB, sub=SUB, email=BOB, role='viewer'), None, (0, 0))
    auth._keep('other-token', auth.clock() + 30, McpUser(name='dana', sub='d', email='dana@example.com', role='viewer'), None, (0, 0))

    # when
    got = outcome(signin, token_claims(email_verified=True))

    # then
    assert got == ALICE
    assert list(auth.cache) == ['other-token']
    assert auth.generations[BOB] == 1


def test_an_account_that_changes_its_identity_stops_its_cached_mcp_access_at_once(store: Store):
    # given
    users = account(store, {'iss': ISSUER, 'sub': 'old-subject'})
    signin = signin_of(store)
    signin.users = users
    auth = McpAuth(signin.settings, None, signin, 'https://skopax.example.com')
    signin.on_unbound = auth.forget
    auth._keep('old-token', auth.clock() + 30, McpUser(name=ALICE, sub='old-subject', email=ALICE, role='viewer'), None, (0, 0))

    # when
    got = outcome(signin, token_claims(email_verified=True))

    # then
    assert got == ALICE and 'old-token' not in auth.cache


def test_a_first_binding_leaves_the_cache_alone(store: Store):
    # given
    users = account(store)
    signin = signin_of(store)
    signin.users = users
    auth = McpAuth(signin.settings, None, signin, 'https://skopax.example.com')
    signin.on_unbound = auth.forget
    auth._keep('token', auth.clock() + 30, McpUser(name=ALICE, sub=SUB, email=ALICE, role='viewer'), None, (0, 0))

    # when
    outcome(signin, token_claims(email_verified=True))

    # then
    assert 'token' in auth.cache


def test_an_account_deleted_while_the_token_is_checked_is_refused_and_never_recreated(store: Store):
    # given
    users = account(store, {'iss': ISSUER, 'sub': SUB})
    signin = signin_of(store, **RESTRICTED)
    signin.users = users
    real = signin.resolvers.resolve

    def deleting(user, kind):
        users.col.delete_one({'_id': ALICE})
        return real(user, kind)

    signin.resolvers.resolve = deleting
    users.insert_sso = lambda *a, **k: pytest.fail('the bound path must never create an account')

    # when
    got = outcome(signin, token_claims())

    # then
    assert got == ('unconfirmed', 'account-gone')
    assert users.col.find_one({'_id': ALICE}) is None


@pytest.mark.parametrize('change,expected', [({'disabled': True}, ('disabled', None)), ({'opened': False}, ('unverified', 'account-gone'))], ids=['disabled', 'unopened'])
def test_an_account_switched_off_while_the_token_is_checked_is_refused(store: Store, change: dict, expected: tuple):
    # given
    users = account(store, {'iss': ISSUER, 'sub': SUB})
    signin = signin_of(store, **STRICT)
    signin.users = users
    real = signin.resolvers.resolve

    def changing(user, kind):
        users.col.update_one({'_id': ALICE}, {'$set': change})
        return real(user, kind)

    signin.resolvers.resolve = changing

    # when
    got = outcome(signin, token_claims())

    # then
    assert got == expected


def test_an_index_build_that_meets_a_late_duplicate_clears_again_and_goes_on(store: Store):
    # given
    users = Users(store.db)
    holder(users, ALICE)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    original = users.clear_shared_identities
    calls = []

    def late(*args):
        original(*args)
        calls.append(1)
        if len(calls) == 1:
            users.col.update_one({'_id': BOB}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': SUB}}})

    users.clear_shared_identities = late

    # when
    users.ensure_indexes()

    # then
    assert len(calls) == 2
    assert identity_of(users, ALICE) is None and identity_of(users, BOB) is None
    with pytest.raises(DuplicateKeyError):
        holder(users, ALICE)
        holder(users, BOB)


def test_an_index_build_that_keeps_failing_logs_and_never_stops_startup(store: Store, caplog):
    # given
    users = Users(store.db)
    holder(users, ALICE)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    original = users.clear_shared_identities

    def late(*args):
        original(*args)
        users.col.update_many({'_id': {'$in': [ALICE, BOB]}}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': SUB}}})

    users.clear_shared_identities = late

    # when
    with caplog.at_level(logging.WARNING):
        users.ensure_indexes()

    # then
    assert any('index' in r.getMessage() for r in caplog.records)
    assert identity_of(users, ALICE) is not None and identity_of(users, BOB) is not None


def test_a_binding_stores_the_canonical_issuer_for_either_alias(store: Store):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    signin = signin_of(store)
    signin.users = users
    signin.issuers = lambda: (ISSUER, ALIAS)

    # when
    signin.page(verified(ALICE, iss=ISSUER), ALIAS)
    signin.page(verified(BOB, iss=ALIAS), ALIAS)

    # then
    assert identity_of(users, ALICE) is None
    assert identity_of(users, BOB) == {'iss': ALIAS, 'sub': SUB}


def test_two_binds_under_the_two_aliases_that_race_leave_one_holder(store: Store):
    # given
    users = Users(store.db)
    users.ensure_indexes()
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    issuers = (ISSUER, ALIAS)
    original = users.evict_identity

    def evict(key, same, sub):
        done = original(key, same, sub)
        if key == ALICE:
            users.bind_identity(BOB, ALIAS, SUB, issuers, ALIAS)
        return done

    users.evict_identity = evict

    # when
    users.bind_identity(ALICE, ISSUER, SUB, issuers, ALIAS)

    # then
    holders = [e for e in (ALICE, BOB) if identity_of(users, e)]
    assert len(holders) == 1


def test_startup_normalises_stored_issuers_and_clears_an_alias_pair(store: Store):
    # given
    users = Users(store.db)
    holder(users, ALICE)
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    users.col.update_one({'_id': BOB}, {'$set': {'ssoIdentity': {'iss': ALIAS, 'sub': SUB}}})
    holder(users, 'carol@example.com', 'carol-subject')
    holder(users, 'dana@example.com', 'dana-subject')
    users.col.update_one({'_id': 'dana@example.com'}, {'$set': {'ssoIdentity.iss': ISSUER}})

    # when
    users.ensure_indexes((ISSUER, ALIAS))

    # then
    assert identity_of(users, ALICE) is None and identity_of(users, BOB) is None
    assert identity_of(users, 'carol@example.com') == {'iss': ALIAS, 'sub': 'carol-subject'}
    assert identity_of(users, 'dana@example.com') == {'iss': ALIAS, 'sub': 'dana-subject'}


def test_the_eviction_loop_is_bounded(store: Store, caplog):
    # given
    users = Users(store.db)
    users.upsert_sso(ALICE, 'Alice', 'viewer', verified=True)

    class Endless:
        def find_one_and_update(self, *args, **kwargs):
            return {'_id': 'someone@example.com'}

    real = users.col
    users.col = Endless()

    # when
    with caplog.at_level(logging.WARNING):
        gone = users.evict_identity(ALICE, [ISSUER], SUB)
    users.col = real

    # then
    assert len(gone) == 10
    assert any('evict' in r.getMessage() or 'identity' in r.getMessage() for r in caplog.records)


def offline_auth(store: Store, fetch):
    signin = signin_of(store)
    provider = OidcProvider(ISSUER, {}, fetch)
    return McpAuth(signin.settings, SimpleNamespace(provider=lambda: provider), signin, 'https://skopax.example.com'), provider


def test_start_up_with_an_unreachable_provider_never_fetches_and_still_builds_the_index(store: Store):
    # given
    asked = []

    def fetch(url):
        asked.append(url)
        raise OidcError('discovery', 'unreachable')

    auth, _ = offline_auth(store, fetch)
    users = Users(store.db)
    holder(users, ALICE)
    holder(users, BOB)

    # when
    known = auth.issuers_offline()
    users.ensure_indexes(known or ())

    # then
    assert known is None and asked == []
    assert identity_of(users, ALICE) is None and identity_of(users, BOB) is None
    holder(users, ALICE)
    with pytest.raises(DuplicateKeyError):
        holder(users, BOB)


def test_the_later_pass_normalises_an_alias_pair_once_discovery_has_succeeded(store: Store):
    # given
    doc = {'issuer': ISSUER, 'authorization_endpoint': ISSUER + '/auth', 'token_endpoint': ISSUER + '/token', 'jwks_uri': ISSUER + '/keys'}
    auth, provider = offline_auth(store, lambda url: doc)
    users = Users(store.db)
    users.ensure_indexes(())
    holder(users, ALICE)
    users.col.update_one({'_id': ALICE}, {'$set': {'ssoIdentity.iss': ALIAS}})
    users.upsert_sso(BOB, 'Bob', 'viewer', verified=True)
    users.col.update_one({'_id': BOB}, {'$set': {'ssoIdentity': {'iss': ISSUER, 'sub': 'bob-subject'}}})
    before = auth.issuers_offline()
    auth.settings = dataclasses.replace(auth.settings, mcp_issuer=ALIAS)

    # when
    provider.endpoints()
    known = auth.issuers_offline()
    users.clear_shared_identities(known)
    users.clear_shared_identities(known)

    # then
    assert before is None and known == (ALIAS, ISSUER)
    assert identity_of(users, ALICE) == {'iss': ISSUER, 'sub': SUB}
    assert identity_of(users, BOB) == {'iss': ISSUER, 'sub': 'bob-subject'}


def test_a_clear_that_hits_a_duplicate_key_does_not_stop_start_up(store: Store, caplog):
    # given
    users = Users(store.db)

    def clashing(*args):
        raise DuplicateKeyError('E11000 duplicate key', 11000)

    users.clear_shared_identities = clashing

    # when
    with caplog.at_level(logging.WARNING):
        users.ensure_indexes((ISSUER, ALIAS))

    # then
    assert any('index' in r.getMessage() for r in caplog.records)
