import pytest

from tests.test_engine import NOW, ago, stored
from tests.test_severity_high import state_of
from skopax import rescore, severity
from skopax.config import WARN_LOG_MAX_SEVS, load_settings
from skopax.engine import WARN_LOG_CAPPED, PassResult, apply, capped_warn_logs
from skopax.plugins.elasticsearch import checks
from skopax.store import Store

ROWS = [
    {'app': 'loan-service', 'level': 'WARN', 'msg': 'monthly payment too high', 'now': 74, 'd1': 7, 'd7': 10},
    {'app': 'loan-service', 'level': 'WARN', 'msg': 'retrying lookup', 'now': 60, 'd1': 10, 'd7': 0},
    {'app': 'loan-service', 'level': 'WARN', 'msg': 'small burst', 'now': 35, 'd1': 5, 'd7': 0},
    {'app': 'loan-service', 'level': 'ERROR', 'msg': 'gateway timeout', 'now': 80, 'd1': 0, 'd7': 0},
]


def found() -> dict:
    return {x['msg']: x for x in checks.evaluate_logs(ROWS)[0]}


def test_the_default_keeps_the_built_in_warn_log_rules():
    # given
    cards = found()

    # when
    kept = {x['msg']: x['sev'] for x in capped_warn_logs(list(cards.values()), severity.HIGH)}

    # then
    assert kept == {'monthly payment too high': 'high', 'retrying lookup': 'warn', 'small burst': 'info', 'gateway timeout': 'crit'}
    assert not any(x.get('warnCapped') for x in cards.values())


def test_warning_lowers_a_high_warn_log_card_and_says_why_but_leaves_error_patterns_alone():
    # given
    cards = found()

    # when
    capped = {x['msg']: x for x in capped_warn_logs(list(cards.values()), severity.WARN)}

    # then
    assert {m: x['sev'] for m, x in capped.items()} == {'monthly payment too high': 'warn', 'retrying lookup': 'warn', 'small burst': 'info', 'gateway timeout': 'crit'}
    lowered = capped['monthly payment too high']
    assert lowered['warnCapped'] is True
    assert lowered['short'].startswith('WARN loan-service ')
    assert lowered['what'].endswith(WARN_LOG_CAPPED[severity.WARN])
    assert 'warnCapped' not in capped['retrying lookup'] and 'warnCapped' not in capped['gateway timeout']


def test_info_lowers_every_warn_log_card_to_info():
    # given
    cards = found()

    # when
    capped = {x['msg']: x['sev'] for x in capped_warn_logs(list(cards.values()), severity.INFO)}

    # then
    assert capped == {'monthly payment too high': 'info', 'retrying lookup': 'info', 'small burst': 'info', 'gateway timeout': 'crit'}


def test_the_rescore_follows_the_cap_for_warn_log_cards_only():
    # given
    warn_log = {**stored('log|loan-service|WARN|monthly payment too high', src='logs', sev='warn'), 'sig': 'log', 'now': 74, 'd1': 7, 'd7': 10}
    error_log = {**stored('log|loan-service|ERROR|gateway timeout', src='logs', sev='warn'), 'sig': 'log', 'now': 80, 'd1': 0, 'd7': 0}

    # when
    levels = [(rescore.current(warn_log, (), top), rescore.current(error_log, (), top)) for top in WARN_LOG_MAX_SEVS]

    # then
    assert levels == [('high', 'high'), ('warn', 'high'), ('info', 'high')]


def test_the_start_up_rescore_does_not_lift_a_capped_warn_log_card(store: Store):
    # given
    card = {**stored('log|loan-service|WARN|monthly payment too high', src='logs', sev='warn'), 'sig': 'log', 'now': 74, 'd1': 7, 'd7': 10, 'firstSeen': ago(600)}
    store.save({'initialized': True, 'muted': [], 'history': [], 'anomalies': [card]}, None)

    # when
    lifted = store.rescore_warnings(ago(48 * 3600), (), severity.WARN)

    # then
    assert lifted == 0
    assert store.load()['anomalies'][0]['sev'] == 'warn'


KEY = 'log|loan-service|WARN|monthly payment too high'


def pass_with(now: int) -> list[PassResult]:
    return [PassResult('logs', True, 'ok', checks.evaluate_logs([{**ROWS[0], 'now': now}])[0], {}, ('logs',))]


@pytest.mark.parametrize(('top', 'first', 'second'), [(severity.HIGH, 'high', 'crit'), (severity.WARN, 'warn', 'warn')])
def test_a_card_that_doubles_on_the_next_pass_never_climbs_above_the_cap(store: Store, top, first, second):
    # given
    store.save(state_of(), None)
    apply(store, pass_with(74), NOW, warn_log_max=top)
    opened = store.anomaly(KEY)['sev']

    # when
    apply(store, pass_with(200), NOW + 300, warn_log_max=top)
    card = store.anomaly(KEY)

    # then
    assert (opened, card['sev']) == (first, second)
    assert card.get('warnLogMax') == (None if top == severity.HIGH else top)


@pytest.mark.parametrize(('top', 'expected'), [(severity.HIGH, ('high', 'crit')), (severity.WARN, ('warn',))])
def test_a_stopped_high_card_that_fires_again_comes_back_at_the_cap(store: Store, top, expected):
    # given
    card = {**stored(KEY, src='logs', sev='high'), 'sig': 'log', 'now': 74, 'd1': 7, 'd7': 10, 'status': 'cleared', 'clearedAt': ago(3600), 'sevUp': 'high', 'sevBefore': 'warn'}
    store.save(state_of(card), None)

    # when
    apply(store, pass_with(74), NOW, warn_log_max=top)

    # then
    assert store.anomaly(KEY)['sev'] in expected


@pytest.mark.parametrize(('raw', 'expected'), [('', 'high'), ('warn', 'warn'), ('INFO', 'info'), ('critical', 'high')])
def test_the_setting_is_read_from_the_environment_and_falls_back_to_high(raw, expected):
    # when
    settings = load_settings(env={'SKOPAX_WARN_LOG_MAX': raw} if raw else {})

    # then
    assert settings.warn_log_max == expected
