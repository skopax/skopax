import pytest

from skopax.mcpauth import Forbidden, McpAuth
from skopax.messages import msg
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
