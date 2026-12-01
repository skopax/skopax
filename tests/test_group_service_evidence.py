from tests.conftest import state
from tests.test_engine import stored
from tests.test_investigator_tools import box
from skopax.store import Store

CHECKOUT = 'log|checkout-bff|ERROR|Upstream call failed. Url: https://payments.example.com/v2/charge'
ACCOUNT = 'log|account-bff|ERROR|Upstream call failed. Url: https://payments.example.com/v2/balance'
PLAIN_ACCOUNT = 'log|account-bff|ERROR|Profile lookup returned null'
PLAIN_CART = 'log|cart-bff|ERROR|Session store unavailable'
SAME = 'log|checkout-bff|ERROR|Another checkout failure'
SIBLING_A = 'log|batch-1|ERROR|Job failed'
SIBLING_B = 'log|batch-2|ERROR|Job failed'


def card(key: str, **extra) -> dict:
    return stored(key, src='logs', svc=key.split('|')[1], ns='shop', msg=key.split('|')[3], **extra)


def seeded(store: Store, *cards: dict) -> Store:
    store.save({**state(*cards), 'initialized': True}, None)
    return store


def test_error_cards_of_other_bff_services_are_refused_under_a_vague_cause(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(PLAIN_ACCOUNT), card(PLAIN_CART)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [PLAIN_ACCOUNT, PLAIN_CART], 'cause': 'BFF errors'})

    # then
    assert failed and 'name the shared dependency' in out, out
    assert 'account-bff' in out and 'cart-bff' in out
    assert store.anomaly(PLAIN_ACCOUNT).get('parent') is None and store.anomaly(PLAIN_CART).get('parent') is None


def test_cards_of_other_services_are_refused_without_a_cause(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(ACCOUNT)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [ACCOUNT]})

    # then
    assert failed and 'cause' in out, out
    assert store.anomaly(ACCOUNT).get('parent') is None


def test_cards_that_both_name_the_shared_dependency_group_under_the_parent(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(ACCOUNT)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [ACCOUNT], 'cause': 'payments.example.com 503'})

    # then
    assert not failed, out
    assert store.anomaly(ACCOUNT)['parent'] == CHECKOUT


def test_a_cause_term_only_in_a_note_the_run_wrote_does_not_count(store: Store):
    # given
    seeded(store, card(CHECKOUT, triage='dived', num=7), card(PLAIN_ACCOUNT))
    store.note(PLAIN_ACCOUNT, 'payments.example.com returned 503', by='pod')
    b = box(store, keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [PLAIN_ACCOUNT], 'cause': 'payments.example.com 503'})

    # then
    assert failed and 'account-bff' in out, out
    assert store.anomaly(PLAIN_ACCOUNT).get('parent') is None


def test_one_non_matching_child_refuses_the_whole_call_and_is_named(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(ACCOUNT), card(PLAIN_CART)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [ACCOUNT, PLAIN_CART], 'cause': 'payments.example.com 503'})

    # then
    assert failed and 'cart-bff' in out and 'account-bff' not in out, out
    assert store.anomaly(ACCOUNT).get('parent') is None and store.anomaly(PLAIN_CART).get('parent') is None


def test_a_parent_whose_own_data_lacks_the_term_refuses_the_group(store: Store):
    # given
    other = 'log|checkout-bff|ERROR|Checkout failed for an unknown reason'
    b = box(seeded(store, card(other, triage='dived', num=7), card(ACCOUNT)), keys=(other,))

    # when
    out, failed = b.call('group', {'parent': other, 'children': [ACCOUNT], 'cause': 'payments.example.com 503'})

    # then
    assert failed and 'name the shared dependency' in out, out
    assert store.anomaly(ACCOUNT).get('parent') is None


def test_children_of_the_same_service_group_without_a_cause(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(SAME)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [SAME]})

    # then
    assert not failed, out
    assert store.anomaly(SAME)['parent'] == CHECKOUT


def test_numbered_siblings_group_without_a_cause(store: Store):
    # given
    b = box(seeded(store, card(SIBLING_A, triage='dived', num=8), card(SIBLING_B)), keys=(SIBLING_A,))

    # when
    out, failed = b.call('group', {'parent': SIBLING_A, 'children': [SIBLING_B]})

    # then
    assert not failed, out
    assert store.anomaly(SIBLING_B)['parent'] == SIBLING_A


def refused(store: Store, parent: dict, child: dict, cause: str) -> tuple[str, bool]:
    b = box(seeded(store, parent, child), keys=(parent['key'],))
    return b.call('group', {'parent': parent['key'], 'children': [child['key']], 'cause': cause})


def test_a_cause_of_log_boilerplate_is_refused_between_two_services(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Rest error occurred', triage='dived', num=7)
    two = card('log|account-bff|ERROR|Rest error occurred')

    # when
    out, failed = refused(store, one, two, 'rest error occurred')

    # then
    assert failed and 'account-bff' in out, out
    assert store.anomaly(two['key']).get('parent') is None


def test_a_cause_of_alert_structure_is_refused_between_two_alert_cards(store: Store):
    # given
    one = stored('alert|HighErrors|namespace=shop', src='alert', svc='-', ns='shop', triage='dived', num=7)
    two = stored('alert|HighErrors|namespace=billing', src='alert', svc='-', ns='billing')

    # when
    out, failed = refused(store, one, two, 'alert firing')

    # then
    assert failed, out
    assert store.anomaly(two['key']).get('parent') is None


def test_a_bare_registrable_domain_is_not_a_shared_dependency(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Call to https://pay.example.com failed', triage='dived', num=7)
    two = card('log|account-bff|ERROR|Call to https://bal.example.com failed')

    # when
    out, failed = refused(store, one, two, 'example.com')

    # then
    assert failed, out


def test_a_host_must_match_as_a_whole_host(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Call to https://payments.example.com failed', triage='dived', num=7)
    two = card('log|account-bff|ERROR|Call to https://evilpayments.example.com failed')

    # when
    out, failed = refused(store, one, two, 'payments.example.com')

    # then
    assert failed and 'account-bff' in out, out


def test_a_term_inside_a_longer_word_does_not_count(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|payments declined', triage='dived', num=7)
    two = card('log|account-bff|ERROR|prepayments declined')

    # when
    out, failed = refused(store, one, two, 'payments outage')

    # then
    assert failed and 'account-bff' in out, out


def test_the_label_or_sub_of_a_card_counts_as_its_evidence(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|first', triage='dived', num=7, label='ledgerdb timeouts')
    two = card('log|account-bff|ERROR|second', sub='ledgerdb')

    # when
    out, failed = refused(store, one, two, 'ledgerdb outage')

    # then
    assert not failed, out
    assert store.anomaly(two['key'])['parent'] == one['key']


def test_a_card_with_no_service_in_the_parents_namespace_groups_without_evidence(store: Store):
    # given
    one = card(CHECKOUT, triage='dived', num=7)
    alert = stored('alert|HighErrors|namespace=shop', src='alert', svc='-', ns='shop')
    b = box(seeded(store, one, alert), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [alert['key']]})

    # then
    assert not failed, out


def test_a_card_with_no_service_in_another_namespace_needs_evidence(store: Store):
    # given
    one = card(CHECKOUT, triage='dived', num=7)
    alert = stored('alert|HighErrors|namespace=billing', src='alert', svc='-', ns='billing')
    b = box(seeded(store, one, alert), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [alert['key']], 'cause': 'payments.example.com 503'})

    # then
    assert failed and 'name the shared dependency' in out, out


def test_an_absorb_pattern_for_another_service_must_name_the_cause(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(ACCOUNT)), keys=(CHECKOUT,))
    cause = 'payments.example.com 503'

    # when
    loose, loose_failed = b.call('group', {'parent': CHECKOUT, 'children': [ACCOUNT], 'cause': cause, 'absorb': ['log|account-bff|ERROR|*Upstream call failed*']})
    named, named_failed = b.call('group', {'parent': CHECKOUT, 'children': [ACCOUNT], 'cause': cause, 'absorb': ['log|account-bff|ERROR|*payments.example.com*']})

    # then
    assert loose_failed and 'absorb' in loose and 'shared cause' in loose, loose
    assert not named_failed, named


def test_a_hyphenated_term_matches_only_as_a_whole_name(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Call to reports-service failed badly', triage='dived', num=7)
    exact = card('log|account-bff|ERROR|Call to reports-service failed')
    longer = card('log|cart-bff|ERROR|Call to web-reports-service failed')
    b = box(seeded(store, one, exact, longer), keys=(one['key'],))

    # when
    bad, bad_failed = b.call('group', {'parent': one['key'], 'children': [longer['key']], 'cause': 'reports-service outage'})
    good, good_failed = b.call('group', {'parent': one['key'], 'children': [exact['key']], 'cause': 'reports-service outage'})

    # then
    assert bad_failed and 'cart-bff' in bad, bad
    assert not good_failed, good


def test_connection_boilerplate_is_not_a_shared_cause(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Connection refused after retries', triage='dived', num=7)
    two = card('log|account-bff|ERROR|Connection refused after retries')

    # when
    out, failed = refused(store, one, two, 'connection refused retries')

    # then
    assert failed and 'account-bff' in out, out


def test_a_cause_of_common_infrastructure_words_is_refused_between_two_services(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Database pool exhausted, unable to get a default connection', triage='dived', num=7)
    two = card('log|account-bff|ERROR|Database pool exhausted, unable to get a default connection')

    # when
    out, failed = refused(store, one, two, 'database pool exhausted')

    # then
    assert failed and 'account-bff' in out, out
    assert store.anomaly(two['key']).get('parent') is None


def test_a_version_number_is_never_a_shared_dependency(store: Store):
    # given
    one = card('log|checkout-bff|ERROR|Client 1.2.3 and v2.0 rejected the call', triage='dived', num=7)
    two = card('log|account-bff|ERROR|Client 1.2.3 and v2.0 rejected the call')

    # when
    plain, plain_failed = refused(store, one, two, '1.2.3')
    tagged, tagged_failed = refused(store, one, two, 'v2.0')

    # then
    assert plain_failed and 'account-bff' in plain, plain
    assert tagged_failed and 'account-bff' in tagged, tagged


def test_a_card_with_no_service_groups_without_evidence_only_when_the_namespace_has_one_service(store: Store):
    # given
    one = card(CHECKOUT, triage='dived', num=7)
    alert = stored('alert|HighErrors|namespace=shop', src='alert', svc='-', ns='shop')
    b = box(seeded(store, one, alert, card(PLAIN_CART)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [alert['key']]})

    # then
    assert failed and 'cause' in out, out
    assert store.anomaly(alert['key']).get('parent') is None


def test_a_card_with_no_service_in_a_mixed_namespace_groups_with_evidence(store: Store):
    # given
    one = card(CHECKOUT, triage='dived', num=7)
    alert = stored('alert|HighErrors|namespace=shop', src='alert', svc='-', ns='shop', label='payments.example.com 503')
    b = box(seeded(store, one, alert, card(PLAIN_CART)), keys=(CHECKOUT,))

    # when
    out, failed = b.call('group', {'parent': CHECKOUT, 'children': [alert['key']], 'cause': 'payments.example.com 503'})

    # then
    assert not failed, out


def test_an_absorb_pattern_for_another_service_is_refused_when_every_child_is_of_the_parents_service(store: Store):
    # given
    b = box(seeded(store, card(CHECKOUT, triage='dived', num=7), card(SAME), card(ACCOUNT, parent=SAME)), keys=(CHECKOUT,))

    # when
    bare, bare_failed = b.call('group', {'parent': CHECKOUT, 'children': [SAME], 'absorb': ['log|account-bff|ERROR|*Upstream call failed*']})
    named, named_failed = b.call('group', {'parent': CHECKOUT, 'children': [SAME], 'cause': 'payments.example.com 503', 'absorb': ['log|account-bff|ERROR|*payments.example.com*']})
    own, own_failed = b.call('group', {'parent': CHECKOUT, 'children': [SAME], 'absorb': ['log|checkout-bff|ERROR|*checkout failure*']})

    # then
    assert bare_failed and 'shared cause' in bare, bare
    assert not named_failed, named
    assert not own_failed, own
