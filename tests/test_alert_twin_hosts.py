import dataclasses

from fastapi.testclient import TestClient

from tests.conftest import settings
from tests.test_engine import NOW
from skopax.app import create_app
from skopax.engine import PassResult, anomaly, group_alert_twins
from skopax.store import Store

TWINS = ('HighErrorRate',)
TWIN = 'alert|HighErrorRate|cluster=prod,namespace=members'


def test_a_grafana_alert_card_never_hosts_a_prod_alert_twin():
    # given
    state = {'anomalies': [
        {'key': 'alert|KubeDeploymentReplicasMismatch|cluster=dr-generic-prometheus,namespace=members', 'src': 'grafana', 'status': 'open', 'ns': 'members', 'sev': 'warn',
         'firstSeen': '2026-11-10T00:00:00Z'},
        {'key': TWIN, 'src': 'alert', 'status': 'open', 'ns': 'members', 'sev': 'crit', 'firstSeen': '2026-11-10T01:00:00Z'}]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [] and 'parent' not in state['anomalies'][1]


def test_a_native_card_of_the_namespace_still_hosts_the_twin_next_to_a_grafana_card():
    # given
    state = {'anomalies': [
        {'key': 'alert|KubeDeploymentReplicasMismatch|cluster=dr-generic-prometheus,namespace=members', 'src': 'grafana', 'status': 'open', 'ns': 'members', 'sev': 'crit',
         'firstSeen': '2026-11-10T00:00:00Z'},
        {'key': 'kafka-consume-err|members/email-service|in', 'src': 'kafka', 'status': 'open', 'ns': 'members', 'sev': 'warn', 'firstSeen': '2026-11-10T00:30:00Z'},
        {'key': TWIN, 'src': 'alert', 'status': 'open', 'ns': 'members', 'sev': 'crit', 'firstSeen': '2026-11-10T01:00:00Z'}]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [(TWIN, 'kafka-consume-err|members/email-service|in')]


def test_the_app_groups_the_alert_twins_named_in_settings(store: Store):
    # given
    host = anomaly('prom', 'err', 'shop', 'checkout-service', '', 'warn', 50, 0, 0, '', 'ERROR logs', 'errors')
    twin = anomaly('alert', 'alert', 'shop', '-', 'HighErrorRate', 'warn', 1, None, None, '', 'HighErrorRate', 'firing') | {'key': 'alert|HighErrorRate|namespace=shop'}
    other = anomaly('alert', 'alert', 'shop', '-', 'SlowRequests', 'warn', 1, None, None, '', 'SlowRequests', 'firing') | {'key': 'alert|SlowRequests|namespace=shop'}
    store.save_state({'anomalies': [], 'initialized': True}, None)

    # when
    with TestClient(create_app(dataclasses.replace(settings(), alert_twins=TWINS), store)) as c:
        c.app.state.server_apply([PassResult('prom', True, 'ok', [host, twin, other], {}, ('prom', 'alert'))], NOW, None)

    # then
    assert store.anomaly(twin['key'])['parent'] == host['key']
    assert 'parent' not in store.anomaly(other['key'])


def test_the_grouping_line_names_the_host_by_its_number_service_and_label(store: Store):
    # given
    host = anomaly('prom', 'err', 'shop', 'checkout-service', '', 'warn', 50, 0, 0, '', 'ERROR logs', 'errors')
    twin = anomaly('alert', 'alert', 'shop', '-', 'HighErrorRate', 'warn', 1, None, None, '', 'HighErrorRate', 'firing') | {'key': 'alert|HighErrorRate|namespace=shop'}
    store.save_state({'anomalies': [], 'initialized': True}, None)

    # when
    with TestClient(create_app(dataclasses.replace(settings(), alert_twins=TWINS), store)) as c:
        c.app.state.server_apply([PassResult('prom', True, 'ok', [host, twin], {}, ('prom', 'alert'))], NOW, None)

    # then
    num = store.anomaly(host['key'])['num']
    lines = [a['text'] for a in store.list_activity(None, 50) if a['text'].startswith('grouped ')]
    assert len(lines) == 1 and f"under #{num} checkout-service / ERROR logs:" in lines[0], lines
    assert host['key'] not in lines[0]


def host_card(key: str, svc: str, sev: str = 'warn', first: str = '2026-11-10T00:30:00Z') -> dict:
    return {'key': key, 'src': 'prom', 'status': 'open', 'ns': 'shop', 'svc': svc, 'sev': sev, 'firstSeen': first}


def twin_card(svc: str = '-') -> dict:
    return {'key': 'alert|HighErrorRate|namespace=shop', 'src': 'alert', 'status': 'open', 'ns': 'shop', 'svc': svc, 'sev': 'crit', 'firstSeen': '2026-11-10T01:00:00Z'}


def test_a_twin_with_no_service_is_not_grouped_when_the_namespace_has_hosts_of_two_services():
    # given
    state = {'anomalies': [host_card('err|shop/checkout-service', 'checkout-service'), host_card('err|shop/cart-service', 'cart-service'), twin_card()]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [] and 'parent' not in state['anomalies'][2]


def test_a_twin_with_no_service_goes_under_the_most_severe_host_when_the_namespace_has_one_service():
    # given
    state = {'anomalies': [host_card('err|shop/checkout-service', 'checkout-service'), host_card('log|checkout-service|ERROR|x', 'checkout-service', sev='high'), twin_card()]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [('alert|HighErrorRate|namespace=shop', 'log|checkout-service|ERROR|x')]


def test_a_twin_with_a_service_goes_only_under_a_host_of_that_service():
    # given
    state = {'anomalies': [host_card('err|shop/cart-service', 'cart-service', sev='crit'), host_card('err|shop/checkout-service', 'checkout-service'), twin_card('checkout-service')]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [('alert|HighErrorRate|namespace=shop', 'err|shop/checkout-service')]


def test_a_twin_with_a_service_is_not_grouped_when_only_other_services_host_the_namespace():
    # given
    state = {'anomalies': [host_card('err|shop/cart-service', 'cart-service'), twin_card('checkout-service')]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [] and 'parent' not in state['anomalies'][1]


def test_a_twin_with_no_service_goes_under_the_most_severe_of_several_hosts_with_no_service():
    # given
    state = {'anomalies': [host_card('err|shop/a', '-'), host_card('err|shop/b', '-', sev='crit'), twin_card()]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [('alert|HighErrorRate|namespace=shop', 'err|shop/b')]


def test_a_twin_whose_service_is_a_numbered_sibling_of_the_hosts_service_is_grouped():
    # given
    state = {'anomalies': [host_card('err|shop/checkout-bff-1', 'checkout-bff-1'), host_card('err|shop/cart-bff', 'cart-bff', sev='crit'), twin_card('checkout-bff-2')]}

    # when
    twins = group_alert_twins(state, TWINS)

    # then
    assert twins == [('alert|HighErrorRate|namespace=shop', 'err|shop/checkout-bff-1')]
