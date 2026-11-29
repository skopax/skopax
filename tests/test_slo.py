import json
import math

import pytest

from skopax import engine, slo
from skopax.contract import HttpError, Unreachable
from skopax.instances import Instances, PluginState
from skopax.kit import promql
from skopax.plugins import prometheus
from skopax.promqlchecks import Invalid
from skopax.registry import CORE_RAN, Registry
from skopax.runtime import Runtime
from skopax.sealer import Sealer
from tests.plugin_kit import KIT_KEY, PROM_URL, add_instance
from tests.test_promql_checks import NOW, Source

GOOD = 'sum(increase(http_requests_total{job="shop",code!~"5.."}[{window}]))'
TOTAL = 'sum(increase(http_requests_total{job="shop"}[{window}]))'
RATIO = 'sum(rate(http_requests_total{job="shop",code!~"5.."}[{window}])) / sum(rate(http_requests_total{job="shop"}[{window}]))'


def spec(**over) -> dict:
    return {'id': 'shop-availability', 'name': 'Shop availability', 'service': 'shop', 'instance': 'main', 'good': GOOD, 'total': TOTAL, 'target': 99.9, 'window': 30} | over


def test_a_definition_is_plain_json_with_the_defaults_filled_in():
    # when
    got = slo.clean({'name': ' Shop availability ', 'service': 'shop', 'instance': 'main', 'good': GOOD, 'total': TOTAL, 'target': '99.9', 'window': '30'})

    # then
    assert got == {'id': 'shop-availability', 'name': 'Shop availability', 'service': 'shop', 'instance': 'main', 'good': GOOD, 'total': TOTAL, 'ratio': '', 'target': 99.9,
                   'window': 30, 'enabled': True, 'alerts': True}
    assert json.loads(json.dumps(got)) == got


def test_one_ratio_query_replaces_the_good_and_total_pair():
    # when
    got = slo.clean(spec(good='', total='', ratio=RATIO))

    # then
    assert (got['good'], got['total'], got['ratio']) == ('', '', RATIO)


@pytest.mark.parametrize('over, said', [
    ({'id': 'Bad Id'}, 'id'),
    ({'name': ''}, 'name'),
    ({'service': ''}, 'service'),
    ({'instance': ''}, 'instance'),
    ({'good': ''}, 'good'),
    ({'total': ''}, 'total'),
    ({'good': '', 'total': ''}, 'ratio'),
    ({'ratio': RATIO}, 'not both'),
    ({'good': 'up', 'total': TOTAL}, '{window}'),
    ({'total': 'up'}, '{window}'),
    ({'good': '', 'total': '', 'ratio': 'up'}, '{window}'),
    ({'good': 'x' * 2001}, 'good'),
    ({'good': GOOD + '\x00'}, 'good'),
    ({'target': 100}, 'target'),
    ({'target': 0}, 'target'),
    ({'target': -1}, 'target'),
    ({'target': 'NaN'}, 'target'),
    ({'target': 'inf'}, 'target'),
    ({'target': True}, 'target'),
    ({'target': ''}, 'target'),
    ({'window': 14}, 'window'),
    ({'window': '7d'}, 'window'),
    ({'window': True}, 'window'),
    ({'enabled': 'yes'}, 'enabled'),
    ({'alerts': 'yes'}, 'alerts'),
])
def test_a_bad_field_is_refused_with_a_text_that_names_it(over, said):
    # when
    with pytest.raises(Invalid) as e:
        slo.clean(spec(**over))

    # then
    assert said in e.value.text


def test_a_definition_must_be_an_object():
    # when
    with pytest.raises(Invalid) as e:
        slo.clean('shop')

    # then
    assert 'object' in e.value.text


@pytest.mark.parametrize('days', [7, 28, 30])
def test_the_three_windows_are_accepted(days):
    # then
    assert slo.clean(spec(window=days))['window'] == days


def test_the_target_gives_the_error_budget_without_float_dust():
    # then
    assert slo.budget_of(99.9) == 0.001
    assert slo.budget_of(99) == 0.01
    assert slo.budget_of(99.99) == 0.0001


@pytest.mark.parametrize('good, total, want', [
    (990, 1000, 0.99),
    (1000, 1000, 1.0),
    (1001, 1000, 1.0),
    (0, 1000, 0.0),
    (None, 1000, 0.0),
    (5, 0, None),
    (5, None, None),
    (None, None, None),
    (5, -1, None),
    (5, math.nan, None),
    (math.nan, 1000, None),
    (-3, 1000, 0.0),
])
def test_the_good_share_clamps_and_an_empty_total_is_unknown(good, total, want):
    # then
    assert slo.ratio_of(good, total) == want


def test_a_missing_good_count_with_traffic_is_a_full_outage_not_unknown():
    # then
    assert slo.ratio_of(None, 120) == 0.0


def test_the_burn_rate_is_the_error_share_over_the_budget():
    # then
    assert slo.burn_of(0.9856, slo.budget_of(99.9)) == 14.4
    assert slo.burn_of(0.999, slo.budget_of(99.9)) == 1.0
    assert slo.burn_of(1.0, slo.budget_of(99.9)) == 0.0
    assert slo.burn_of(None, slo.budget_of(99.9)) is None


def test_the_numbers_of_a_known_series():
    # given
    d = slo.clean(spec(target=99.9, window=30))
    ratios = {'window': 0.9995, '5m': 1.0, '30m': 0.999, '1h': 0.9985, '6h': 0.9995, '3d': 0.9997}

    # when
    got = slo.measure(d, ratios)

    # then
    assert got['attainment'] == 99.95
    assert got['left'] == 0.5
    assert got['minutes'] == 21.6
    assert got['burns'] == {'5m': 0.0, '30m': 1.0, '1h': 1.5, '6h': 0.5, '3d': 0.3}


def test_an_overspent_budget_goes_negative_and_is_not_clamped():
    # given
    d = slo.clean(spec(target=99.0, window=7))
    ratios = {'window': 0.97, '5m': 0.97, '30m': 0.97, '1h': 0.97, '6h': 0.97, '3d': 0.97}

    # when
    got = slo.measure(d, ratios)

    # then
    assert got['left'] == -2.0
    assert got['minutes'] == -201.6


def test_a_window_without_data_leaves_its_burn_unknown_and_the_slo_unknown():
    # given
    d = slo.clean(spec())
    ratios = {'window': 0.9995, '5m': None, '30m': 0.999, '1h': 0.9985, '6h': None, '3d': 0.9997}

    # when
    got = slo.measure(d, ratios)

    # then
    assert got['burns']['5m'] is None and got['burns']['6h'] is None and got['burns']['1h'] == 1.5

    # when
    with pytest.raises(slo.Failed) as e:
        slo.measure(d, ratios | {'window': None})

    # then
    assert 'no data' in e.value.reason


def burns(**over) -> dict:
    return {'5m': 0.0, '30m': 0.0, '1h': 0.0, '6h': 0.0, '3d': 0.0} | over


@pytest.mark.parametrize('over, sev, rule', [
    ({'1h': 14.4, '5m': 14.4}, 'high', 'fast'),
    ({'1h': 14.5, '5m': 99.0}, 'high', 'fast'),
    ({'1h': 14.399999, '5m': 99.0}, None, None),
    ({'1h': 99.0, '5m': 14.399999}, None, None),
    ({'6h': 6.0, '30m': 6.0}, 'warn', 'slow'),
    ({'6h': 5.999999, '30m': 9.0}, None, None),
    ({'6h': 9.0, '30m': 5.999999}, None, None),
    ({'1h': 14.4, '5m': 14.4, '6h': 6.0, '30m': 6.0}, 'high', 'fast'),
    ({'1h': 20.0, '5m': 1.0, '6h': 7.0, '30m': 7.0}, 'warn', 'slow'),
    ({'3d': 1000.0}, None, None),
])
def test_the_multiwindow_rules_fire_at_and_above_their_limits_only(over, sev, rule):
    # when
    verdict = slo.judge(burns(**over))

    # then
    assert (verdict.sev, verdict.rule, verdict.held) == (sev, rule, False)


def test_a_rule_with_an_unknown_window_that_is_not_proven_quiet_holds_the_card():
    # then
    assert slo.judge(burns(**{'5m': None})).held is False
    assert slo.judge(burns(**{'1h': 14.4, '5m': None})).held is True
    assert slo.judge(burns(**{'1h': None, '5m': None})).held is True
    assert slo.judge(burns(**{'1h': None, '5m': None, '6h': 7.0, '30m': 7.0})).sev == 'warn'
    assert slo.judge(burns(**{'1h': None, '5m': None, '6h': 7.0, '30m': 7.0})).held is False
    assert slo.judge(burns(**{'1h': 30.0, '5m': 30.0, '6h': None})).sev == 'high'


def test_the_float_dust_of_a_boundary_does_not_decide_the_rule():
    # given
    d = slo.clean(spec(target=99.9))
    ratio = 1 - 0.0144

    # when
    got = slo.measure(d, {'window': 1.0, '5m': ratio, '30m': 1.0, '1h': ratio, '6h': 1.0, '3d': 1.0})

    # then
    assert got['burns']['1h'] == 14.4
    assert slo.judge(got['burns']).sev == 'high'


CALM = {'window': 0.9995, '5m': 0.9999, '30m': 0.9999, '1h': 0.9999, '6h': 0.9999, '3d': 0.9999}
FAST = CALM | {'1h': 0.9856, '5m': 0.9856}
SLOW = CALM | {'6h': 0.994, '30m': 0.994}
EVENTS = 100000


def slos_with(store, source, monkeypatch=None) -> slo.Slos:
    registry = Registry.of(prometheus.PLUGIN)
    runtime = Runtime(registry, PluginState(store.db), Instances(store.db, registry, lambda: Sealer(KIT_KEY)), source)
    add_instance(store, prometheus.PLUGIN, 'main', sealer_key=KIT_KEY, primary=True, url=PROM_URL)
    runtime.refresh()
    if monkeypatch is not None:
        monkeypatch.setattr(promql, 'clock', lambda: source.clock)
    return slo.Slos(store, runtime, lambda results, now, links: engine.apply(store, results, now, links), monotonic=lambda: source.clock)


def serve(source, ratios: dict, d: dict | None = None) -> None:
    d = d or slo.clean(spec())
    for name, span in slo.spans_of(d):
        r = ratios[name]
        if isinstance(r, Exception):
            for q in (d['good'], d['total'], d['ratio']):
                if q:
                    source.set(q.replace('{window}', span), r)
            continue
        if d['ratio']:
            source.set(d['ratio'].replace('{window}', span), [] if r is None else [({}, r)])
            continue
        if r == 'idle':
            source.set(d['total'].replace('{window}', span), [({}, 0)])
            source.set(d['good'].replace('{window}', span), [({}, 0)])
            continue
        source.set(d['total'].replace('{window}', span), [] if r is None else [({}, EVENTS)])
        source.set(d['good'].replace('{window}', span), [] if r is None else [({}, EVENTS * r)])


def added(slos: slo.Slos, **over) -> dict:
    return slos.defs.create(slo.clean(spec(**over)), 'admin@example.com')


def sweep(slos: slo.Slos, source, now: float = NOW):
    source.now = now
    return slos.run_once(now)


def cards(store, status: str | None = 'open') -> dict:
    return {a['key']: a for a in store.load().get('anomalies') or [] if a.get('src') == slo.PASS and (status is None or a['status'] == status)}


def test_the_pass_is_a_core_pass_named_slo():
    # then
    assert slo.PASS == 'slo' and slo.PASS in CORE_RAN


def test_a_calm_slo_stores_its_numbers_and_opens_no_card(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM)

    # when
    result = sweep(slos, source)

    # then
    assert result.ok and result.status == 'ok' and result.found == [] and result.ran == ('slo:shop-availability',)
    run = slos.defs.state('shop-availability')
    assert (run['state'], run['attainment'], run['left'], run['minutes'], run['alert']) == ('ok', 99.95, 0.5, 21.6, None)
    assert run['burns'] == {'5m': 0.1, '30m': 0.1, '1h': 0.1, '6h': 0.1, '3d': 0.1}
    assert cards(store, None) == {}


def test_the_queries_run_once_per_window_with_the_span_filled_in_and_the_pass_time(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM)

    # when
    sweep(slos, source)

    # then
    asked = [a['query'] for a in source.asked]
    assert len(asked) == 12 and len(set(asked)) == 12
    assert all('{window}' not in q for q in asked)
    assert {q.rsplit('[', 1)[1].split(']')[0] for q in asked} == {'30d', '5m', '30m', '1h', '6h', '3d'}
    assert {a['time'] for a in source.asked} == {f'{NOW:.3f}'}


def test_a_ratio_query_is_asked_once_per_window(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    d = slo.clean(spec(good='', total='', ratio=RATIO))
    slos.defs.create(d, 'admin@example.com')
    serve(source, FAST, d)

    # when
    sweep(slos, source)

    # then
    assert len(source.asked) == 6
    assert list(cards(store)) == ['slo|shop-availability']
    assert slos.defs.state('shop-availability')['burns']['1h'] == 14.4


def test_a_fast_burn_opens_one_high_card_that_names_the_slo_target_budget_and_burn(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)

    # when
    result = sweep(slos, source)
    found = cards(store)

    # then
    assert result.ran == ('slo:shop-availability',) and list(found) == ['slo|shop-availability']
    card = found['slo|shop-availability']
    assert (card['sev'], card['svc'], card['sub'], card['src'], card['ranKey'], card['now']) == ('high', 'shop', 'Shop availability', 'slo', 'slo:shop-availability', 14.4)
    for word in ('Shop availability', 'shop', 'fast burn', '14.4x over 1h', '14.4x over 5m', '99.9', '50 % of the error budget', '21.6 min'):
        assert word in card['what'], word
    assert 'Shop availability' in card['label'] and 'fast burn' in card['label']
    assert slos.defs.state('shop-availability')['alert'] == 'high'


def test_a_slow_burn_opens_a_warning_card(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, SLOW)

    # when
    sweep(slos, source)

    # then
    card = cards(store)['slo|shop-availability']
    assert card['sev'] == 'warn' and 'slow burn' in card['what'] and '6x over 6h' in card['what'] and '6x over 30m' in card['what']


def test_the_card_settles_when_the_burn_falls_below_the_rule(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)
    serve(source, CALM)

    # when
    sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {}
    assert cards(store, 'cleared')['slo|shop-availability']['status'] == 'cleared'


def test_a_short_window_that_recovers_settles_the_fast_rule_before_the_long_one_does(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)
    serve(source, FAST | {'5m': 0.9999})

    # when
    sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {}


def test_the_same_card_follows_the_fast_burn_down_to_a_slow_one(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    serve(source, SLOW)
    sweep(slos, source, NOW + 300)

    # then
    found = cards(store)
    assert list(found) == ['slo|shop-availability'] and found['slo|shop-availability']['status'] == 'open'
    assert found['slo|shop-availability']['sev'] == 'warn' and 'slow burn' in found['slo|shop-availability']['what']


def test_the_card_key_comes_from_the_id_alone_so_a_rename_keeps_the_card(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    slos.defs.update('shop-availability', slo.clean(spec(name='Shop uptime', service='storefront')), 'admin@example.com')
    sweep(slos, source, NOW + 300)

    # then
    found = cards(store)
    assert list(found) == ['slo|shop-availability'] and found['slo|shop-availability']['sub'] == 'Shop uptime' and found['slo|shop-availability']['svc'] == 'storefront'
    assert cards(store, 'cleared') == {}


def test_alerts_turned_off_settle_the_card_and_keep_the_numbers(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    slos.defs.update('shop-availability', slo.clean(spec(alerts=False)), 'admin@example.com')
    sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {}
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'ok' and run['alert'] == 'high' and run['card'] is False


def test_an_slo_turned_off_clears_its_card_and_reads_off(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    slos.defs.update('shop-availability', slo.clean(spec(enabled=False)), 'admin@example.com')
    result = sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {} and slos.defs.state('shop-availability')['state'] == 'off' and result.ran == ('slo:shop-availability',)


def test_a_failed_query_is_unknown_and_never_a_hundred_percent(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM | {'window': HttpError(500, PROM_URL, 'boom token=abc123')})

    # when
    result = sweep(slos, source)

    # then
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'unknown' and 'HTTP 500' in run['reason'] and 'abc123' not in run['reason']
    assert run.get('attainment') is None and run.get('left') is None and run.get('burns') is None
    assert result.ran == () and result.status == 'ok \u00b7 1 of 1 SLOs unknown: Shop availability'
    assert [r for r in slo.overview(slos.defs, NOW) if r['id'] == 'shop-availability'][0]['status'] == 'unknown'


def test_unknown_never_fires_and_never_settles_an_open_card(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    serve(source, CALM | {'window': Unreachable('down')})
    result = sweep(slos, source, NOW + 300)

    # then
    assert result.ran == () and list(cards(store)) == ['slo|shop-availability']
    assert slos.defs.state('shop-availability')['state'] == 'unknown'


def test_no_events_in_the_slo_window_is_unknown(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM | {'window': None})

    # when
    sweep(slos, source)

    # then
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'unknown' and 'no data' in run['reason'] and run.get('attainment') is None


def test_a_good_count_that_is_empty_while_events_exist_is_a_full_outage(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    d = slo.clean(spec())
    slos.defs.create(d, 'admin@example.com')
    serve(source, CALM, d)
    source.set(d['good'].replace('{window}', '30d'), [])

    # when
    sweep(slos, source)

    # then
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'ok' and run['attainment'] == 0.0 and run['left'] == -999.0


def test_a_burn_window_whose_query_failed_cannot_fire_but_holds_an_open_card(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    serve(source, FAST | {'5m': HttpError(500, PROM_URL, 'boom')})
    result = sweep(slos, source, NOW + 300)

    # then
    assert result.ran == () and list(cards(store)) == ['slo|shop-availability']
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'ok' and run['burns']['5m'] is None and run['held'] is True and run['card'] is True


def test_an_idle_burn_window_is_not_unknown_and_cannot_fire_so_the_card_settles(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    serve(source, FAST | {'5m': 'idle'})
    sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {}
    run = slos.defs.state('shop-availability')
    assert run['burns']['5m'] == 0.0 and run['held'] is False


def test_a_quiet_burn_window_without_events_still_settles_a_calm_slo(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    serve(source, CALM | {'5m': 'idle'})
    sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {}


def test_more_than_one_series_is_refused_so_a_split_query_cannot_hide_a_bad_series(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM)
    source.set(TOTAL.replace('{window}', '30d'), [({'job': 'a'}, EVENTS), ({'job': 'b'}, EVENTS)])

    # when
    sweep(slos, source)

    # then
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'unknown' and '2 series' in run['reason']


def test_a_ratio_outside_zero_to_one_is_refused(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    d = slo.clean(spec(good='', total='', ratio=RATIO))
    slos.defs.create(d, 'admin@example.com')
    serve(source, CALM | {'window': 1.5}, d)

    # when
    sweep(slos, source)

    # then
    assert slos.defs.state('shop-availability')['state'] == 'unknown'


def test_an_unknown_instance_is_unknown_and_an_unreachable_one_skips_the_rest_of_its_slos(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    added(slos, id='shop-latency', name='Shop latency')
    added(slos, id='ghost', name='Ghost', instance='nowhere')
    serve(source, CALM | {'window': Unreachable('down')})

    # when
    sweep(slos, source)

    # then
    states = slos.defs.states()
    assert 'no prometheus instance named nowhere' in states['ghost']['reason']
    assert 'unreachable' in states['shop-availability']['reason']
    assert 'did not answer earlier' in states['shop-latency']['reason'] and 'ranAt' not in states['shop-latency']
    assert len(source.asked) == 1


def test_a_deleted_slo_settles_its_card_on_the_next_pass(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    store.db['slos'].delete_one({'_id': 'shop-availability'})
    sweep(slos, source, NOW + 300)

    # then
    assert cards(store) == {}


def test_deleting_through_the_definitions_clears_its_numbers_and_history(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM)
    sweep(slos, source)

    # when
    gone = slos.defs.delete('shop-availability')
    slos.clear('shop-availability', NOW)

    # then
    assert gone['id'] == 'shop-availability' and slos.defs.state('shop-availability') is None and slos.defs.points('shop-availability') == []


def test_an_edit_of_a_query_during_the_pass_drops_that_slos_stale_result(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    real = slos._one

    def edited(d, now):
        got = real(d, now)
        slos.defs.update('shop-availability', slo.clean(spec(target=99.5)), 'admin@example.com')
        return got

    slos._one = edited

    # when
    result = sweep(slos, source)

    # then
    assert cards(store) == {} and result.ran == () and slos.defs.state('shop-availability') is None


@pytest.mark.parametrize('over, state', [({'alerts': False}, 'ok'), ({'enabled': False}, 'off')])
def test_an_slo_switched_off_during_the_pass_does_not_get_its_card_back(store, over, state):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    real = slos._one

    def switched(d, now):
        got = real(d, now)
        slos.defs.update('shop-availability', slo.clean(spec(**over)), 'admin@example.com')
        return got

    slos._one = switched

    # when
    result = sweep(slos, source)

    # then
    assert cards(store, None) == {} and result.found == [] and 'slo:shop-availability' in result.ran
    assert slos.defs.state('shop-availability')['state'] == state


def test_the_history_keeps_one_point_per_step_and_a_gap_when_unknown(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM)

    # when
    sweep(slos, source)
    sweep(slos, source, NOW + 300)
    sweep(slos, source, NOW + 3600)
    serve(source, CALM | {'window': Unreachable('down')})
    sweep(slos, source, NOW + 7200)

    # then
    points = slos.defs.points('shop-availability')
    assert [p[0] for p in points] == [int(NOW), int(NOW) + 3600, int(NOW) + 7200]
    assert points[0][1:] == [0.5, 0.1, 99.95] and points[2][1:] == [None, None, None]


def test_the_history_view_gives_the_budget_an_incident_cost(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM)
    sweep(slos, source)
    serve(source, CALM | {'window': 0.9985})
    sweep(slos, source, NOW + 3600)
    serve(source, CALM | {'window': 0.9975})
    sweep(slos, source, NOW + 7200)

    # when
    got = slo.history(slos.defs, 'shop-availability', 24, NOW + 7300)

    # then
    assert got['id'] == 'shop-availability' and got['hours'] == 24
    assert [p['budgetLeft'] for p in got['points']] == [0.5, -0.5, -1.5]
    assert got['budgetSpent'] == 2.0
    assert slo.history(slos.defs, 'nope', 24, NOW) is None
    assert slo.history(slos.defs, 'shop-availability', 1, NOW + 7300)['points'][0]['budgetLeft'] == -1.5


def own(slo_id: str, **over) -> dict:
    return spec(id=slo_id, name=slo_id.replace('-', ' ').capitalize(), good=f'sum(increase(good_{slo_id}[{{window}}]))', total=f'sum(increase(total_{slo_id}[{{window}}]))') | over


def test_the_overview_lists_the_worst_first_unknown_before_ok_and_off_last(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    plan = (('calm-a', {}, CALM), ('calm-b', {'window': 7}, CALM | {'window': 0.9992}), ('burning', {}, FAST), ('spent', {}, CALM | {'window': 0.99}),
            ('silent', {}, CALM | {'window': HttpError(500, PROM_URL)}), ('off-one', {'enabled': False}, CALM))
    for slo_id, over, ratios in plan:
        d = slo.clean(own(slo_id, **over))
        slos.defs.create(d, 'admin@example.com')
        serve(source, ratios, d)

    # when
    sweep(slos, source)
    rows = slo.overview(slos.defs, NOW)

    # then
    assert [(r['id'], r['status']) for r in rows] == [('spent', 'crit'), ('burning', 'high'), ('silent', 'unknown'), ('calm-b', 'ok'), ('calm-a', 'ok'), ('off-one', 'off')]
    by_id = {r['id']: r for r in rows}
    assert by_id['calm-a']['budgetLeft'] == 0.5 and by_id['calm-b']['budgetLeft'] == 0.2 and by_id['spent']['budgetLeft'] == -9.0
    assert by_id['silent']['attainment'] is None and by_id['silent']['budgetLeft'] is None and by_id['silent']['burns'] == {}
    assert by_id['burning']['alert'] == 'high' and by_id['off-one']['attainment'] is None


def test_good_events_above_total_pass_only_within_the_documented_overshoot():
    # then
    assert slo.OVERSHOOT == 0.001
    assert slo.ratio_of(1001, 1000) == 1.0
    with pytest.raises(slo.Failed) as e:
        slo.ratio_of(1001.5, 1000)
    assert slo.cause_of(e.value) == 'ratio' and 'more than the total' in e.value.reason


def test_good_far_above_total_makes_the_slo_unknown_with_a_ratio_cause(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    d = slo.clean(spec())
    slos.defs.create(d, 'admin@example.com')
    serve(source, CALM, d)
    source.set(d['good'].replace('{window}', '30d'), [({}, EVENTS * 1.5)])

    # when
    sweep(slos, source)

    # then
    run = slos.defs.state('shop-availability')
    assert run['state'] == 'unknown' and run['cause'] == 'ratio' and run.get('attainment') is None


@pytest.mark.parametrize('ratios, cause', [
    (CALM | {'window': HttpError(500, PROM_URL, 'boom')}, 'query'),
    (CALM | {'window': None}, 'nodata'),
])
def test_an_unknown_slo_keeps_a_cause_from_a_closed_set(store, ratios, cause):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, ratios)

    # when
    sweep(slos, source)

    # then
    assert slos.defs.state('shop-availability')['cause'] == cause and cause in slo.CAUSES


def test_a_run_with_a_failed_burn_window_does_not_read_on_track_but_an_idle_one_does(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM | {'5m': HttpError(500, PROM_URL, 'boom')})

    # when
    sweep(slos, source)
    failed_row = slo.overview(slos.defs, NOW)[0]
    serve(source, CALM | {'5m': 'idle'})
    sweep(slos, source, NOW + 300)
    idle_row = slo.overview(slos.defs, NOW)[0]

    # then
    assert failed_row['status'] == 'unknown' and failed_row['state'] == 'ok' and failed_row['attainment'] == 99.95 and failed_row['burns']['5m'] is None
    assert idle_row['status'] == 'ok' and idle_row['burns']['5m'] == 0.0


def test_a_failed_slo_window_still_makes_the_whole_slo_unknown(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, CALM | {'window': HttpError(500, PROM_URL, 'boom')})

    # when
    sweep(slos, source)

    # then
    assert slos.defs.state('shop-availability')['state'] == 'unknown'


def test_the_overshoot_is_a_tenth_of_a_percent_or_one_event_whichever_is_more():
    # then
    assert slo.ratio_of(3, 2) == 1.0 and slo.ratio_of(1001, 1000) == 1.0
    for good, total in ((4, 2), (1002, 1000)):
        with pytest.raises(slo.Failed):
            slo.ratio_of(good, total)


def test_a_stored_cause_outside_the_closed_set_reads_as_query(store):
    # given
    slos = slos_with(store, Source())
    added(slos)
    slos.defs.set_state('shop-availability', {'state': 'unknown', 'cause': 'https://evil.example.com/secret', 'reason': 'x', 'at': 't'})

    # when
    row = slo.overview(slos.defs, NOW)[0]

    # then
    assert row['cause'] == 'query'


def test_a_total_that_vanished_in_a_burn_window_holds_the_open_card_and_reads_unknown(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    serve(source, FAST)
    sweep(slos, source)

    # when
    serve(source, FAST | {'5m': None})
    result = sweep(slos, source, NOW + 300)

    # then
    assert result.ran == () and list(cards(store)) == ['slo|shop-availability']
    run = slos.defs.state('shop-availability')
    assert run['burns']['5m'] is None and run['held'] is True
    assert slo.overview(slos.defs, NOW)[0]['status'] == 'unknown'


def test_an_empty_ratio_answer_in_a_burn_window_holds_the_open_card(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    d = slo.clean(spec(good='', total='', ratio=RATIO))
    slos.defs.create(d, 'admin@example.com')
    serve(source, FAST, d)
    sweep(slos, source)

    # when
    serve(source, FAST | {'5m': None}, d)
    result = sweep(slos, source, NOW + 300)

    # then
    assert result.ran == () and list(cards(store)) == ['slo|shop-availability']
    assert slos.defs.state('shop-availability')['burns']['5m'] is None


def test_an_instance_that_went_down_in_a_burn_window_is_not_asked_again_in_the_pass(store):
    # given
    source = Source()
    slos = slos_with(store, source)
    added(slos)
    added(slos, id='shop-latency', name='Shop latency')
    serve(source, CALM | {'30m': Unreachable('down')})

    # when
    sweep(slos, source)

    # then
    asked = [a['query'].rsplit('[', 1)[1].split(']')[0] for a in source.asked]
    assert asked == ['30d', '30d', '5m', '5m', '30m']
    assert 'did not answer earlier' in slos.defs.state('shop-latency')['reason']
    assert slos.defs.state('shop-availability')['burns']['30m'] is None
