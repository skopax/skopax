import json

import pytest

from skopax import slo
from skopax.investigator import toolset, tools
from skopax.investigator.tools import HELD_CARD
from skopax.store import Store
from tests.test_investigator_tools import CARD_PLANT, NOW, box
from tests.test_slo import spec

SECRET = 'plain-word-secret-77'
QUERY = 'sum(increase(orders_total{token="' + SECRET + '"}[{window}]))'


def nums(left: float, burn: float, attainment: float = 99.95) -> dict:
    return {'attainment': attainment, 'left': left, 'minutes': round(left * 43.2, 3), 'burns': {'5m': burn, '30m': burn, '1h': burn, '6h': 0.5, '3d': 0.3}}


def seeded(store: Store, **over) -> slo.Definitions:
    defs = slo.Definitions(store.db)
    defs.create(slo.clean(spec(good=QUERY, **over)), 'admin@example.com')
    defs.create(slo.clean(spec(id='checkout-latency', name='Checkout latency', service='checkout', total=QUERY, good=QUERY, window=7)), 'admin@example.com')
    return defs


def ran(defs: slo.Definitions, slo_id: str, now: float, run: dict, left: float | None, burn: float | None) -> None:
    defs.set_state(slo_id, run | {'at': '2026-10-24T10:00:00Z'})
    defs.record(slo_id, now, None if left is None else nums(left, burn))


def test_the_slo_tool_is_a_core_read_tool_that_every_run_kind_may_use():
    # then
    assert toolset.CORE['slos'].kind == 'read' and toolset.CORE['slos'].owner == 'core' and toolset.CORE['slos'].needs is None
    assert 'slos' in tools.BOARD_READS
    assert [t for t in tools.READ_TOOLS if t['name'] == 'slos'][0]['input_schema']['required'] == []


def test_listing_gives_every_slo_with_its_current_numbers_and_nothing_else(store: Store):
    # given
    defs = seeded(store)
    ran(defs, 'shop-availability', NOW, {'state': 'ok', **nums(0.5, 14.4), 'alert': 'high', 'card': True, 'reason': ''}, None, None)
    defs.set_state('shop-availability', {'state': 'ok', 'reason': '', 'at': '2026-10-24T10:00:00Z', 'attainment': 99.95, 'left': 0.5, 'minutes': 21.6, 'burns': nums(0.5, 14.4)['burns'],
                                          'alert': 'high', 'rule': 'fast', 'card': True})
    defs.set_state('checkout-latency', {'state': 'unknown', 'reason': f'https://prom.example.com/api token={SECRET} answered HTTP 500', 'at': '2026-10-24T10:00:00Z'})
    b = box(store)

    # when
    text, err = b.call('slos', {})
    rows = json.loads(text)

    # then
    assert not err and [r['id'] for r in rows] == ['shop-availability', 'checkout-latency']
    first, second = rows
    assert (first['name'], first['service'], first['target'], first['window'], first['status'], first['attainment'], first['budgetLeft'], first['budgetMinutes'], first['alert']) == (
        'Shop availability', 'shop', 99.9, 30, 'high', 99.95, 0.5, 21.6, 'high')
    assert first['burns'] == {'5m': 14.4, '30m': 14.4, '1h': 14.4, '6h': 0.5, '3d': 0.3}
    assert (second['status'], second['attainment'], second['budgetLeft'], second['burns']) == ('unknown', None, None, {})
    assert SECRET not in text and 'HTTP 500' not in text and 'prom.example.com' not in text and 'orders_total' not in text and 'reason' not in first and 'points' not in first


def test_one_slo_reads_its_recent_history_and_what_the_incident_cost(store: Store):
    # given
    defs = seeded(store)
    for hours_ago, left, burn in ((30, 0.8, 0.2), (3, 0.7, 0.3), (2, 0.4, 20.0), (1, 0.35, 2.0)):
        defs.record('shop-availability', NOW - hours_ago * 3600, nums(left, burn))
    defs.record('shop-availability', NOW, None)
    b = box(store)

    # when
    text, err = b.call('slos', {'id': 'shop-availability', 'hours': 6})
    got = json.loads(text)

    # then
    assert not err and got['id'] == 'shop-availability' and got['hours'] == 6 and got['target'] == 99.9
    assert [p['budgetLeft'] for p in got['points']] == [0.7, 0.4, 0.35, None]
    assert got['points'][1]['burn1h'] == 20.0
    assert got['budgetSpent'] == 0.35
    assert json.loads(b.call('slos', {'id': 'shop-availability'})[0])['hours'] == 24
    assert json.loads(b.call('slos', {'id': 'shop-availability', 'hours': 48})[0])['points'][0]['budgetLeft'] == 0.8


def test_an_unknown_id_is_a_tool_error_that_points_to_the_list(store: Store):
    # given
    seeded(store)
    b = box(store)

    # when
    text, err = b.call('slos', {'id': 'nope'})

    # then
    assert err and 'no SLO with the id nope' in text and 'slos' in text


@pytest.mark.parametrize('args, said', [
    ({'hours': 0}, 'hours must be at least 1, got 0'),
    ({'hours': 721}, 'hours must be at most 720, got 721'),
    ({'hours': '6'}, 'hours must be an integer, got a string'),
    ({'id': 7}, 'id must be a string, got an integer'),
])
def test_the_inputs_are_checked_against_the_schema(store: Store, args, said):
    # given
    seeded(store)

    # when
    text, err = box(store).call('slos', args)

    # then
    assert err and text == said


def test_a_name_that_reads_like_instructions_is_held_back_and_the_run_stays_clean(store: Store):
    # given
    defs = slo.Definitions(store.db)
    defs.create(slo.clean(spec(name=CARD_PLANT, id='planted', service='crash-service')), 'admin@example.com')
    defs.create(slo.clean(spec(id='clean-one', name='Clean one')), 'admin@example.com')
    b = box(store)

    # when
    text, err = b.call('slos', {})
    rows = {r['id']: r for r in json.loads(text)}
    one, one_err = b.call('slos', {'id': 'planted'})

    # then
    assert not err and CARD_PLANT not in text and 'crash-service' not in text and rows['planted']['name'] == HELD_CARD and rows['clean-one']['name'] == 'Clean one'
    assert not one_err and CARD_PLANT not in one and json.loads(one)['name'] == HELD_CARD and b.flags == []


def test_a_month_of_history_is_thinned_to_fit_and_keeps_the_cost_before_the_points(store: Store):
    # given
    defs = seeded(store)
    for n in range(740):
        defs.record('shop-availability', NOW - (740 - n) * 3600, nums(0.9 - n * 0.001, 0.5))
    b = box(store)

    # when
    text, err = b.call('slos', {'id': 'shop-availability', 'hours': 720})
    got = json.loads(text)

    # then
    assert not err and 'truncated' not in text and len(text) < tools.READ_LIMIT_CHARS
    assert list(got)[:9] == ['id', 'name', 'service', 'target', 'window', 'hours', 'budgetSpent', 'samples', 'points']
    assert got['samples'] == 720 and len(got['points']) == slo.TOOL_POINTS
    assert got['budgetSpent'] == 0.719 and got['points'][0]['budgetLeft'] == 0.9 - 20 * 0.001 and got['points'][-1]['budgetLeft'] == 0.9 - 739 * 0.001


def test_the_handler_clamps_hours_and_refuses_what_is_not_a_whole_number(store: Store):
    # given
    seeded(store)
    b = box(store)

    # when
    big = b._t_slos({'id': 'shop-availability', 'hours': 5000})
    small = b._t_slos({'id': 'shop-availability', 'hours': -3})
    with pytest.raises(tools.ToolError):
        b._t_slos({'id': 'shop-availability', 'hours': 'x'})
    with pytest.raises(tools.ToolError):
        b._t_slos({'id': 'shop-availability', 'hours': True})

    # then
    assert big['hours'] == slo.TOOL_HOURS_MAX and small['hours'] == 1


def test_the_description_says_the_spent_budget_can_be_negative():
    # then
    assert 'negative when the budget recovered' in [t for t in tools.READ_TOOLS if t['name'] == 'slos'][0]['description']
