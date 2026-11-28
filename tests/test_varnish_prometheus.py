import collections
import importlib
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skopax.app import create_app
from skopax.engine import iso
from skopax.instances import InvalidInstance
from skopax.kit import access
from skopax.messages import msg
from skopax.plugins import elasticsearch, prometheus, varnish
from skopax.plugins.varnish import checks, metrics
from skopax.scheduler import MAX_PARALLEL
from skopax.registry import BUILTIN, Registry, card_types_view, describe
from skopax.remote import HttpError, Unreachable
from skopax.sealer import master_key
from skopax.store import Store
from tests.conftest import settings
from tests.fake_http import FakeHttp
from tests.plugin_kit import add_instance
from tests.test_elasticsearch_plugin import ES_URL, NOW, QUERY, USER, card_map, esql
from tests.test_varnish_plugin import DEFAULT_RULES, PATHS, TARGET, FakeEs, answer_of, open_card, ratio

DAY = 86400
PROM = 'http://prometheus.example.com:9090'
PROM_QUERY = f'{PROM}/api/v1/query'
UI = 'https://prometheus.example.com'
A, B, C = '10.0.0.1:9131', '10.0.0.2:9131', '10.0.0.3:9131'
HEALTH_RULES = {'backend_fail': 10, 'sessions': 1, 'threads': 1, 'lru_nuked': 30}
ROOT = Path(__file__).resolve().parent.parent
KEYS = {'down': 'varnish-down|shop/varnish|{}', 'backend': 'varnish-backend|shop/varnish|{}', 'fail': 'varnish-backend-fail|shop/varnish|{}',
        'sessions': 'varnish-sessions|shop/varnish|{}', 'threads': 'varnish-threads|shop/varnish|{}', 'lru': 'varnish-lru|shop/varnish|{}'}
HIT = {'varnish-hit|shop/varnish|ratio'}


def vec(rows) -> dict:
    return {'status': 'success', 'data': {'resultType': 'vector', 'result': [{'metric': m, 'value': [NOW, str(v)]} for m, v in rows]}}


def server(instance: str, **more) -> dict:
    return {'job': 'varnish', 'instance': instance, **more}


def counters(now: tuple, d1: tuple, d7: tuple) -> dict:
    return {0: now, 1: d1, 7: d7}


STEADY = counters((4300, 5000, 700), (4600, 4800, 600), (4400, 5100, 500))
DROP = counters((2000, 6000, 2000), (4600, 4800, 600), (4400, 5100, 500))


def healthy() -> dict:
    both = (A, B)
    return {
        'up': [(server(i), 1) for i in both],
        'scraped': [(server(i), 1) for i in both],
        'backend': [(server(i, backend=b), 1) for i in both for b in ('web', 'api')],
        'ever': [(server(i, backend=b), 1) for i in both for b in ('web', 'api')],
        'fail': [(server(i), 0) for i in both],
        'sessions': [(server(i, type=t), 0) for i in both for t in ('dropped', 'fail')],
        'failed': [(server(i), 0) for i in both],
        'limited': [(server(i), 0) for i in both],
        'lru': [(server(i), 0) for i in both],
    }


def setting(world: dict, part: str, instance: str, value, **labels) -> dict:
    rows = [(m, v) for m, v in world[part] if m['instance'] != instance or any(m.get(k) != x for k, x in labels.items())]
    world[part] = rows + [(server(instance, **labels), value)]
    return world


def without(world: dict, part: str, instance: str | None = None) -> dict:
    world[part] = [] if instance is None else [(m, v) for m, v in world[part] if m['instance'] != instance]
    return world


class Prom:
    def __init__(self, hits: dict | None = STEADY, world: dict | None = None):
        self.hits, self.world = hits, world if world is not None else healthy()
        self.queries: list[tuple[str, float | None]] = []
        self.names: list[tuple[str, int]] | None = None
        self.never = 0

    def __call__(self, params, body):
        e = params['query'][0]
        at = float(params['time'][0]) if 'time' in params else None
        self.queries.append((e, at))
        day = round((NOW - (at if at is not None else NOW)) / DAY)
        for i, metric in enumerate(('hit', 'miss', 'hitpass')):
            if e.startswith(f'sum(increase(varnish_main_cache_{metric}{{') or e.startswith(f'sum(increase(varnish_main_cache_{metric}['):
                if self.hits is None or (metric == 'hitpass' and len(self.hits[day]) < 3):
                    return vec([])
                return vec([({}, self.hits[day][i])])
        if e.startswith('count(') and 'max_over_time(varnish_backend_up' in e:
            return vec([({}, self.never)] if self.never else [])
        if e.startswith('count by (__name__)'):
            names = self.names if self.names is not None else [(n, 2) for n in ('varnish_up', 'varnish_backend_up', 'varnish_main_cache_hit', 'varnish_main_cache_miss',
                                                                                'varnish_main_backend_fail', 'varnish_main_sessions', 'varnish_main_threads_failed',
                                                                                'varnish_main_threads_limited', 'varnish_main_n_lru_nuked')]
            return vec([({'__name__': n}, c) for n, c in names])
        route = (('max by (job, instance) (varnish_up', 'up'), ('max by (job, instance) (up', 'scraped'), ('max by (job, instance, backend) (varnish_backend_up', 'backend'), ('max by (job, instance, backend) (max_over_time(varnish_backend_up', 'ever'),
                 ('sum by (job, instance) (rate(varnish_main_backend_fail', 'fail'), ('sum by (job, instance, type) (rate(varnish_main_sessions', 'sessions'),
                 ('sum by (job, instance) (rate(varnish_main_threads_failed', 'failed'), ('sum by (job, instance) (rate(varnish_main_threads_limited', 'limited'),
                 ('sum by (job, instance) (rate(varnish_main_n_lru_nuked', 'lru'))
        for start, part in route:
            if e.startswith(start):
                return vec(self.world[part])
        raise AssertionError(f'unexpected query {e}')

    def asked(self, start: str) -> list[tuple[str, float | None]]:
        return [q for q in self.queries if q[0].startswith(start)]


def app_with(store: Store, http, es: dict | None = None, proms: dict | None = None, **instances: dict) -> TestClient:
    key = master_key(store.db, settings())
    for name, values in (es or {}).items():
        add_instance(store, elasticsearch.PLUGIN, name, sealer_key=key, primary=name == next(iter(es)), **({'url': ES_URL} | values))
    for name, values in (proms if proms is not None else {'metrics': {}}).items():
        add_instance(store, prometheus.PLUGIN, name, sealer_key=key, primary=name == next(iter(proms or {'metrics': 0})), **({'url': PROM, 'ui-url': UI} | values))
    for index, (name, values) in enumerate(instances.items()):
        add_instance(store, varnish.PLUGIN, name, sealer_key=key, primary=index == 0, **values)
    return TestClient(create_app(settings(), store, transport=http))


def only_metrics(prom: Prom, **values) -> dict:
    return {'prometheus': 'metrics', 'namespace': 'shop', **values}


def routed(prom: Prom) -> FakeHttp:
    return FakeHttp({('GET', PROM_QUERY): prom})


def connected(store: Store, http, es=None, proms=None, **values):
    with app_with(store, http, es=es, proms=proms, main=values) as c:
        runtime = c.app.state.runtime
        return varnish.test(runtime.context(varnish.PLUGIN, runtime.instances.get('varnish', 'main'), NOW))


def sweep(store: Store, http, check: str, es=None, proms=None, instances=None, times=(NOW,), before=None):
    store.save_state({'anomalies': before or [], 'initialized': True}, None)
    with app_with(store, http, es=es, proms=proms, **(instances or {'main': {'prometheus': 'metrics', 'namespace': 'shop'}})) as c:
        for t in times:
            for one in ((check,) if isinstance(check, str) else check):
                c.app.state.sweeper.run('varnish', one, t)
        return store.load()


def test_the_varnish_plugin_takes_logs_or_metrics_and_has_a_health_check():
    # when
    manifest = describe(varnish.PLUGIN, icon=True)
    fields = {f.key: f for f in varnish.PLUGIN.fields}
    health = next(c for c in varnish.PLUGIN.checks if c.id == 'varnish-health')
    knowledge = varnish.PLUGIN.knowledge[0].text

    # then
    assert varnish.PLUGIN.uses == ('elasticsearch', 'prometheus') and manifest['uses'] == ['elasticsearch', 'prometheus']
    assert [(f.kind, f.required, f.choices) for f in (fields['elasticsearch'], fields['prometheus'])] == [('instance', False, ('elasticsearch',)), ('instance', False, ('prometheus',))]
    assert list(fields)[:2] == ['elasticsearch', 'prometheus'] and fields['selector'].default == '' and fields['selector'].check is not None
    assert [f.key for f in varnish.PLUGIN.fields if f.required] == []
    assert (health.period, health.sections, health.ran, health.tool) == (1800, ('varnishHealth',), ('varnish-health',), 'promql')
    assert health.offset % 1800 != 0 and set(health.section_help) == {'varnishHealth'}
    assert [(r.id, dict(r.defaults)) for r in varnish.PLUGIN.rules] == [('rules', DEFAULT_RULES), ('health', HEALTH_RULES)]
    assert set(varnish.PLUGIN.rules[1].help) == set(HEALTH_RULES) and all(0 < len(t) <= 160 for t in varnish.PLUGIN.rules[1].help.values())
    assert [t.sig for t in varnish.PLUGIN.card_types] == ['varnish-down', 'varnish-backend', 'varnish-backend-fail', 'varnish-sessions', 'varnish-threads', 'varnish-lru']
    assert [x['sig'] for x in card_types_view(varnish.PLUGIN)] == [t.sig for t in varnish.PLUGIN.card_types]
    assert Registry.of(elasticsearch.PLUGIN, prometheus.PLUGIN, varnish.PLUGIN).get('varnish').state == 'ok'
    assert all(name in knowledge for name in ('varnish_up', 'varnish_backend_up', 'varnish_main_cache_hit', 'varnish_main_cache_miss', 'varnish_main_cache_hitpass', 'varnish_main_backend_fail',
                                              'varnish_main_sessions', 'varnish_main_threads_failed', 'varnish_main_threads_limited', 'varnish_main_n_lru_nuked', 'promql'))
    assert len(knowledge.splitlines()) <= 40 and knowledge.isascii() and len(varnish.PLUGIN.knowledge) == 1


def test_the_health_check_slot_obeys_the_scheduling_rules():
    # given
    marks, starts = collections.Counter(), collections.defaultdict(list)

    # when
    for name in BUILTIN:
        plugin = importlib.import_module(name).PLUGIN
        for c in plugin.checks:
            if c.background or callable(c.offset):
                continue
            period, offset = (3600, c.offset % 3600) if c.period > 3600 else (c.period, c.offset % c.period)
            for t in range(offset, 3600, period):
                marks[t] += 1
            if c.period <= 3600:
                for t in range(c.offset % c.period, 3600, c.period):
                    starts[t].append(f'{plugin.id}.{c.id}')
    windows = {t: sum(marks[(t + k) % 3600] for k in range(60)) for t in range(3600)}
    mine = [t for t, found in starts.items() if 'varnish.varnish-health' in found]

    # then
    assert len(mine) == 2 and max(windows.values()) <= MAX_PARALLEL and all(starts[t] == ['varnish.varnish-health'] for t in mine)


def test_one_source_is_needed_and_either_one_alone_is_enough(store: Store):
    # given
    http = routed(Prom())

    # when
    neither = connected(store, http, proms={})
    state = sweep(store, http, 'varnish', proms={}, instances={'main': {'namespace': 'shop'}})
    health = sweep(store, http, 'varnish-health', proms={}, instances={'main': {'namespace': 'shop'}})
    cache = sweep(store, http, 'varnish-cache', proms={}, instances={'main': {'namespace': 'shop'}})

    # then
    assert (neither.ok, neither.summary) == (False, varnish.NEED_SOURCE) and 'Elasticsearch' in varnish.NEED_SOURCE and 'Prometheus' in varnish.NEED_SOURCE
    assert state['serverPasses']['varnish']['status'] == f'error: {varnish.NEED_SOURCE}'
    assert health['serverPasses']['varnish-health']['status'] == f'error: {varnish.NEED_SOURCE}'
    assert cache['serverPasses']['varnish-cache']['status'] == f'error: {varnish.NEED_SOURCE}'
    with app_with(store, http, es={'main': {}}, proms={'metrics': {}}) as c:
        instances = c.app.state.runtime.instances
        made = [instances.create('varnish', name, values, True, USER).name for name, values in (('blog', {'elasticsearch': 'main'}), ('west', {'prometheus': 'metrics'}),
                                                                                                ('east', {'elasticsearch': 'main', 'prometheus': 'metrics'}))]
        with pytest.raises(InvalidInstance) as caught:
            instances.create('varnish', 'health', {'prometheus': 'metrics'}, True, USER)
    assert made == ['blog', 'west', 'east'] and caught.value.field == 'name'


def test_the_hit_ratio_from_the_exporter_counters_opens_the_same_card_as_the_logs(store: Store):
    # given
    prom = Prom(DROP)
    from_logs = checks.run_ratio(FakeEs(ratio(20, 46, 44, req=10000), PATHS), NOW, dict(DEFAULT_RULES), TARGET).result.found[0]

    # when
    state = sweep(store, routed(prom), 'varnish')
    card = card_map(store)['varnish-hit|shop/varnish|ratio']

    # then
    assert state['serverPasses']['varnish']['status'] == 'ok' and set(card_map(store)) == HIT
    assert (card['key'], card['sig'], card['sub'], card['label'], card['unit'], card['src']) == (from_logs['key'], from_logs['sig'], from_logs['sub'], from_logs['label'], from_logs['unit'], from_logs['src'])
    assert (card['now'], card['d1'], card['d7'], card['sev']) == (20.0, 46.0, 44.0, 'crit')
    assert card['what'].startswith('Varnish served 20 % of 10,000 requests from cache in the last 60 min, against 46 % a day and 44 % a week earlier. ')
    assert card['what'] == from_logs['what'].split(' Most missed')[0].replace('GET requests', 'requests')
    assert card['short'] == from_logs['short']
    assert [u['label'] for u in card['links']] == ['Prometheus graph'] and card['links'][0]['url'].startswith(f'{UI}/query?')
    hits = prom.asked('sum(increase(varnish_main_cache_hit[')
    assert sorted(round((NOW - at) / DAY) for _, at in hits) == [0, 1, 7] and all('[1h]' in q for q, _ in hits)
    assert prom.asked('sum(increase(varnish_main_cache_miss[') and prom.asked('sum(increase(varnish_main_cache_hitpass[')
    [summary] = [r for r in state['varnish'] if r['part'] == 'summary']
    assert (summary['hitPct'], summary['req'], summary['d1'], summary['d7']) == (20.0, 10000, 46.0, 44.0)


def test_a_steady_or_thin_ratio_from_metrics_opens_nothing_and_a_missing_hour_keeps_the_card(store: Store):
    # given
    thin = counters((20, 60, 20), (4600, 4800, 600), (4400, 5100, 500))
    open_ratio = open_card()

    # when
    steady = sweep(store, routed(Prom(STEADY)), 'varnish')
    quiet = sweep(store, routed(Prom(thin)), 'varnish')
    nothing = sweep(store, routed(Prom(None)), 'varnish', before=[open_ratio])

    # then
    assert steady['serverPasses']['varnish']['status'] == 'ok' and quiet['serverPasses']['varnish']['status'] == 'ok'
    assert steady['anomalies'] == [] and quiet['anomalies'] == []
    assert [r['req'] for r in quiet['varnish'] if r['part'] == 'summary'] == [100]
    assert nothing['serverPasses']['varnish']['status'] == 'ok \u00b7 no data' and card_map(store)['varnish-hit|shop/varnish|ratio']['status'] == 'open'


def test_the_hit_ratio_counts_hit_for_pass_lookups_and_works_without_the_counter(store: Store):
    # given
    no_pass = counters((2000, 8000), (4600, 5400), (4400, 5600))

    # when
    sweep(store, routed(Prom(no_pass)), 'varnish')
    card = card_map(store)['varnish-hit|shop/varnish|ratio']

    # then
    assert (card['now'], card['d1'], card['d7']) == (20.0, 46.0, 44.0)


def test_with_both_sources_the_logs_decide_the_ratio_and_metrics_still_read_the_health(store: Store):
    # given
    prom = Prom(DROP, setting(healthy(), 'up', A, 0))
    http = FakeHttp({('POST', QUERY): answer_of(ratio(43, 46, 44)), ('GET', PROM_QUERY): prom})

    # when
    both = {'main': {'elasticsearch': 'main', 'prometheus': 'metrics', 'namespace': 'shop'}}
    state = sweep(store, http, 'varnish', es={'main': {}}, instances=both)
    ratio_cards = set(card_map(store))
    state = sweep(store, http, 'varnish-health', es={'main': {}}, instances=both)
    calls = [c[1] for c in http.calls]

    # then
    assert ratio_cards == set() and state['serverPasses']['varnish-health']['status'] == 'ok'
    assert set(card_map(store)) == {KEYS['down'].format(A)} and not prom.asked('sum(increase(varnish_main_cache_hit') and PROM_QUERY in ''.join(calls)


def test_an_elasticsearch_only_instance_reads_no_metrics_and_its_health_pass_is_quiet(store: Store):
    # given
    prom = Prom(DROP)
    http = FakeHttp({('POST', QUERY): answer_of(ratio(20, 46, 44)), ('GET', PROM_QUERY): prom})
    only_logs = {'main': {'elasticsearch': 'main', 'namespace': 'shop'}}
    before = [open_card(sig='varnish-down', key='varnish-down|shop/varnish|x', sub='x', ranKey='varnish-health:up')]

    # when
    state = sweep(store, http, ('varnish', 'varnish-health'), es={'main': {}}, proms={}, instances=only_logs, before=before)

    # then
    assert 'varnish-hit|shop/varnish|ratio' in card_map(store) and prom.queries == []
    assert state['serverPasses']['varnish']['status'] == 'ok'
    assert state['serverPasses']['varnish-health']['status'] == 'ok \u00b7 no data' and state['varnishHealth'] == []
    assert card_map(store)['varnish-down|shop/varnish|x']['status'] == 'open'


def test_each_health_signal_opens_one_card_per_exporter_instance_and_names_what_is_wrong(store: Store):
    # given
    world = healthy()
    setting(world, 'up', A, 0)
    setting(world, 'backend', B, 0, backend='api')
    setting(world, 'fail', B, 42.5)
    setting(world, 'sessions', A, 3.0, type='dropped')
    setting(world, 'sessions', B, 2.0, type='fail')
    setting(world, 'failed', A, 0.5)
    setting(world, 'limited', A, 2.0)
    setting(world, 'lru', B, 90.0)
    prom = Prom(STEADY, world)

    # when
    sweep(store, routed(prom), 'varnish-health')
    cards = card_map(store)

    # then
    assert set(cards) == {KEYS['down'].format(A), KEYS['backend'].format(B), KEYS['fail'].format(B), KEYS['sessions'].format(A), KEYS['sessions'].format(B),
                          KEYS['threads'].format(A), KEYS['lru'].format(B)}
    assert {k: c['sev'] for k, c in cards.items()} == {KEYS['down'].format(A): 'crit', KEYS['backend'].format(B): 'high', KEYS['fail'].format(B): 'high', KEYS['sessions'].format(A): 'high',
                                                       KEYS['sessions'].format(B): 'high', KEYS['threads'].format(A): 'warn', KEYS['lru'].format(B): 'warn'}
    assert all(c['src'] == 'varnish' for c in cards.values())
    assert {c['ranKey'] for c in cards.values()} == {'varnish-health:up', 'varnish-health:backend', 'varnish-health:backend-fail', 'varnish-health:sessions', 'varnish-health:threads', 'varnish-health:lru'}
    assert A in cards[KEYS['down'].format(A)]['what'] and 'varnish_up' in cards[KEYS['down'].format(A)]['what']
    assert 'api' in cards[KEYS['backend'].format(B)]['what'] and 'web' not in cards[KEYS['backend'].format(B)]['what'] and B in cards[KEYS['backend'].format(B)]['what']
    assert '42.5' in cards[KEYS['fail'].format(B)]['what'] and 'dropped' in cards[KEYS['sessions'].format(A)]['what'] and 'fail' in cards[KEYS['sessions'].format(B)]['what']
    assert 'failed' in cards[KEYS['threads'].format(A)]['what'] and 'limited' in cards[KEYS['threads'].format(A)]['what'] and '90' in cards[KEYS['lru'].format(B)]['what']
    assert all(c['links'][0]['url'].startswith(f'{UI}/query?') for c in cards.values() if c.get('links'))


def test_a_server_with_every_backend_sick_is_critical_and_the_card_settles_when_it_clears(store: Store):
    # given
    world = healthy()
    for backend in ('web', 'api'):
        setting(world, 'backend', A, 0, backend=backend)
    prom = Prom(STEADY, world)
    http = routed(prom)
    key = KEYS['backend'].format(A)
    store.save_state({'anomalies': [], 'initialized': True}, None)

    # when
    with app_with(store, http, proms={'metrics': {}}, main={'prometheus': 'metrics', 'namespace': 'shop'}) as c:
        c.app.state.sweeper.run('varnish', 'varnish-health', NOW)
        first = card_map(store)[key]
        prom.world = healthy()
        c.app.state.sweeper.run('varnish', 'varnish-health', NOW + 1800)
        second = card_map(store)[key]
        state = store.load()

    # then
    assert (first['sev'], first['status']) == ('crit', 'open') and 'web' in first['what'] and 'api' in first['what']
    assert second['status'] == 'cleared' and state['serverPasses']['varnish-health']['status'] == 'ok'
    rows = {r['instance']: r for r in state['varnishHealth'] if r['part'] == 'server'}
    assert set(rows) == {A, B} and rows[A]['up'] == 1 and rows[A]['backends'] == 2 and rows[A]['sick'] == 0
    assert [r for r in state['varnishHealth'] if r['part'] == 'summary'][0]['at'] == iso(NOW + 1800)


def test_an_exporter_that_is_down_or_silent_is_told_apart_from_varnish_being_down(store: Store):
    # given
    world = healthy()
    world['up'] = [(server(A), 0)]
    world['scraped'] = [(server(A), 1), (server(B), 0), (server(C), 1)]

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health')
    cards = card_map(store)

    # then
    assert {k: c['sev'] for k, c in cards.items() if c['sig'] == 'varnish-down'} == {KEYS['down'].format(A): 'crit', KEYS['down'].format(B): 'warn', KEYS['down'].format(C): 'warn'}
    assert cards[KEYS['down'].format(A)]['label'] == 'Varnish not up'
    assert 'cannot scrape' in cards[KEYS['down'].format(B)]['what'] and 'no varnish_up' in cards[KEYS['down'].format(C)]['what']


def test_a_target_that_is_no_longer_scraped_opens_no_card(store: Store):
    # given
    world = healthy()
    world['up'] = [(server(A), 1)]
    world['scraped'] = [(server(A), 1)]

    # when
    state = sweep(store, routed(Prom(STEADY, world)), 'varnish-health')

    # then
    assert card_map(store) == {} and state['serverPasses']['varnish-health']['status'] == 'ok'


def test_the_thresholds_come_from_the_health_rule_set(store: Store):
    # given
    world = healthy()
    setting(world, 'fail', A, 5.0)
    setting(world, 'lru', A, 31.0)
    http = routed(Prom(STEADY, world))

    # when
    with app_with(store, http, main={'prometheus': 'metrics', 'namespace': 'shop'}) as c:
        c.app.state.sweeper.run('varnish', 'varnish-health', NOW)
        default = set(card_map(store))
        c.app.state.runtime.live.set('varnish.health', json.dumps({'backend_fail': 2, 'lru_nuked': 100}), USER)
        store.anomalies.delete_many({})
        store.save_state({'anomalies': [], 'initialized': True}, None)
        c.app.state.sweeper.run('varnish', 'varnish-health', NOW)
        tuned = set(card_map(store))

    # then
    assert default == {KEYS['lru'].format(A)} and tuned == {KEYS['fail'].format(A)}


def test_a_metric_the_exporter_does_not_export_opens_no_card_and_keeps_that_cards_open(store: Store):
    # given
    world = without(without(healthy(), 'failed'), 'limited')
    held = open_card(sig='varnish-threads', key=KEYS['threads'].format(A), sub=A, ranKey='varnish-health:threads')
    other = open_card(sig='varnish-lru', key=KEYS['lru'].format(A), sub=A, ranKey='varnish-health:lru')

    # when
    state = sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=[held, other])
    cards = card_map(store)

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok'
    assert cards[KEYS['threads'].format(A)]['status'] == 'open' and cards[KEYS['lru'].format(A)]['status'] == 'cleared'
    assert set(cards) == {KEYS['threads'].format(A), KEYS['lru'].format(A)}


def test_an_exporter_with_no_varnish_series_at_all_is_quiet_and_keeps_every_card(store: Store):
    # given
    world = {part: [] for part in healthy()}
    held = open_card(sig='varnish-down', key=KEYS['down'].format(A), sub=A, ranKey='varnish-health:up')

    # when
    state = sweep(store, routed(Prom(None, world)), 'varnish-health', before=[held])

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok \u00b7 no data' and card_map(store)[KEYS['down'].format(A)]['status'] == 'open'


@pytest.mark.parametrize('fault', [HttpError(502, PROM_QUERY), Unreachable(f'{PROM_QUERY} unreachable (TimeoutError)')])
def test_a_failed_prometheus_read_fails_only_this_pass_and_keeps_the_cards(store: Store, fault):
    # given
    http = FakeHttp({('GET', PROM_QUERY): fault})
    held = [open_card(), open_card(sig='varnish-down', key=KEYS['down'].format(A), sub=A, ranKey='varnish-health:up')]

    # when
    passes = sweep(store, http, ('varnish', 'varnish-health'), before=held)['serverPasses']
    cards = card_map(store)

    # then
    assert passes['varnish']['status'].startswith('error: ') and passes['varnish-health']['status'].startswith('error: ')
    assert all(c['status'] == 'open' for c in cards.values()) and len(cards) == 2


def test_a_parked_prometheus_instance_fails_the_metric_passes_and_leaves_logs_alone(store: Store):
    # given
    prom = Prom(DROP)
    http = FakeHttp({('POST', QUERY): answer_of(ratio(43, 46, 44)), ('GET', PROM_QUERY): prom})
    held = [open_card(), open_card(sig='varnish-down', key=KEYS['down'].format(A), sub=A, ranKey='varnish-health:up')]
    parked = {'metrics': {'enabled': False}}
    both = {'main': {'elasticsearch': 'main', 'prometheus': 'metrics', 'namespace': 'shop'}}

    # when
    health = sweep(store, http, 'varnish-health', es={'main': {}}, proms=parked, instances=both, before=held)
    metrics_only = sweep(store, http, 'varnish', proms=parked, before=held)
    logs = sweep(store, http, 'varnish', es={'main': {}}, proms=parked, instances=both, before=held)
    cards = card_map(store)

    # then
    said = 'error: ' + msg('peers.unavailable', plugin='Prometheus', instance='metrics')
    assert health['serverPasses']['varnish-health']['status'] == said and metrics_only['serverPasses']['varnish']['status'] == said
    assert logs['serverPasses']['varnish']['status'] == 'ok' and prom.queries == []
    assert cards[KEYS['down'].format(A)]['status'] == 'open'


def test_a_refused_prometheus_read_gives_the_no_access_card_and_keeps_the_others(store: Store):
    # given
    http = FakeHttp({('GET', PROM_QUERY): HttpError(403, PROM_QUERY)})
    held = [open_card(), open_card(sig='varnish-down', key=KEYS['down'].format(A), sub=A, ranKey='varnish-health:up')]

    # when
    state = sweep(store, http, ('varnish-health', 'varnish'), before=held)
    cards = card_map(store)

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok \u00b7 no access to metrics'
    access = {c['ranKey']: c for c in cards.values() if c['sig'] == 'no-access'}
    assert set(access) == {'varnish-health:access:metrics', 'varnish:access:metrics'} and all(c['sev'] == 'warn' for c in access.values())
    assert cards[KEYS['down'].format(A)]['status'] == 'open' and cards['varnish-hit|shop/varnish|ratio']['status'] == 'open'


def test_a_metrics_pass_closes_the_log_cards_of_the_source_it_left(store: Store):
    # given
    held = [open_card(sig='varnish-fields', key='varnish-fields|shop/varnish|fields', sub='fields', ranKey='varnish:fields'),
            open_card(sig='no-access', key='no-access|-/varnish|logs', sub='logs', ranKey='varnish:access:logs')]

    # when
    sweep(store, routed(Prom(STEADY)), 'varnish', before=held)
    cards = card_map(store)

    # then
    assert {c['status'] for c in cards.values()} == {'cleared'}


def test_the_cache_candidates_need_logs_and_say_so_with_metrics_only(store: Store):
    # given
    http = routed(Prom(DROP))
    held = [open_card(key='varnish-cache|shop/varnish|candidates', sig='varnish-cache', sub='candidates', ranKey='varnish-cache')]

    # when
    state = sweep(store, http, 'varnish-cache', before=held)
    cards = card_map(store)

    # then
    status = state['serverPasses']['varnish-cache']['status']
    assert status.startswith('ok') and 'needs an Elasticsearch instance' in status and state['varnishCache'] == []
    assert set(cards) == {'varnish-cache|shop/varnish|candidates'} and cards['varnish-cache|shop/varnish|candidates']['status'] == 'open'
    assert http.calls == []


def test_the_cache_candidates_still_read_the_logs_when_both_sources_are_set(store: Store):
    # given
    http = FakeHttp({('POST', QUERY): answer_of([], PATHS), ('GET', PROM_QUERY): Prom()})
    both = {'main': {'elasticsearch': 'main', 'prometheus': 'metrics', 'namespace': 'shop'}}

    # when
    state = sweep(store, http, 'varnish-cache', es={'main': {}}, instances=both)

    # then
    assert state['serverPasses']['varnish-cache']['status'] == 'ok' and {a['ranKey'] for a in card_map(store).values()} == {'varnish-cache'}


def test_the_connection_test_reports_what_the_exporter_shows(store: Store):
    # given
    prom = Prom(STEADY)
    missing = Prom(STEADY)
    missing.names = [('varnish_up', 2), ('varnish_main_cache_hit', 2), ('varnish_main_cache_miss', 2), ('varnish_backend_up', 4)]
    nothing = Prom(STEADY)
    nothing.names = []
    nohit = Prom(STEADY)
    nohit.names = [('varnish_up', 1), ('varnish_main_cache_miss', 1)]

    # when
    ok = connected(store, routed(prom), prometheus='metrics')
    some = connected(store, routed(missing), prometheus='metrics')
    empty = connected(store, routed(nothing), prometheus='metrics')
    lacking = connected(store, routed(nohit), prometheus='metrics')
    refused = connected(store, FakeHttp({('GET', PROM_QUERY): HttpError(403, PROM_QUERY)}), prometheus='metrics')
    chosen = Prom(STEADY)
    selected = connected(store, routed(chosen), prometheus='metrics', selector='job="varnish"')
    off = connected(store, routed(prom), proms={'metrics': {'enabled': False}}, prometheus='metrics')

    # then
    assert (ok.ok, ok.summary) == (True, 'Varnish: 2 servers reported by the exporter through Prometheus metrics, 10,000 requests in the last hour, 43 % from cache')
    assert (some.ok, some.summary) == (True, 'Varnish: 2 servers reported by the exporter through Prometheus metrics, 10,000 requests in the last hour, 43 % from cache; '
                                             'the exporter lacks varnish_main_backend_fail, varnish_main_sessions, varnish_main_threads_failed, varnish_main_threads_limited, '
                                             'varnish_main_n_lru_nuked, so the health signals that need them are left out')
    assert (empty.ok, empty.summary) == (False, 'Prometheus metrics holds no varnish_up series: point it at the Varnish exporter (prometheus_varnish_exporter).')
    assert (lacking.ok, lacking.summary) == (False, 'Prometheus metrics lacks varnish_main_cache_hit, which the Varnish hit ratio needs.')
    assert (refused.ok, refused.summary) == (False, access.tested('Varnish', 'metrics', 403, credential=''))
    assert selected.ok and chosen.queries and all('job="varnish"' in q for q, _ in chosen.queries)
    assert (off.ok, off.summary) == (False, msg('peers.unavailable', plugin='Prometheus', instance='metrics'))


def test_the_connection_test_names_both_sources_when_both_are_set(store: Store):
    # given
    http = FakeHttp({('POST', QUERY): esql([{'req': 12345, 'hits': 9876}]), ('GET', PROM_QUERY): Prom(STEADY)})

    # when
    both = connected(store, http, es={'main': {}}, elasticsearch='main', prometheus='metrics', index='varnish-*')
    silent = Prom(STEADY)
    silent.names = []
    broken = connected(store, FakeHttp({('POST', QUERY): esql([{'req': 1, 'hits': 1}]), ('GET', PROM_QUERY): silent}), es={'main': {}}, elasticsearch='main',
                    prometheus='metrics', index='varnish-*')

    # then
    assert both.ok and both.summary == ('Varnish: 12,345 GET requests in the last hour in varnish-* through Elasticsearch main, 80 % from cache; '
                                        'Varnish: 2 servers reported by the exporter through Prometheus metrics, 10,000 requests in the last hour, 43 % from cache')
    assert (broken.ok, broken.summary) == (False, 'Prometheus metrics holds no varnish_up series: point it at the Varnish exporter (prometheus_varnish_exporter).')


def test_the_selector_narrows_every_query_and_is_checked(store: Store):
    # given
    prom = Prom(STEADY)
    selector = 'job="varnish",env="prod"'

    # when
    sweep(store, routed(prom), 'varnish', instances={'main': only_metrics(prom, selector=selector)})
    sweep(store, routed(prom), 'varnish-health', instances={'main': only_metrics(prom, selector=selector)})
    check = next(f.check for f in varnish.PLUGIN.fields if f.key == 'selector')
    problems = [check(v) for v in ('job="a"', 'job=a', 'x{', 'job="a"}', 'a="1",', '')]

    # then
    assert prom.queries and all(selector in q for q, _ in prom.queries if not q.startswith('count by (__name__)'))
    assert problems[0] is None and all(p for p in problems[1:5]) and problems[5] is None


def test_the_second_exporter_reading_instance_gets_its_own_cards(store: Store):
    # given
    world = healthy()
    setting(world, 'up', A, 0)
    http = FakeHttp({('GET', PROM_QUERY): Prom(STEADY, world)})

    # when
    state = sweep(store, http, 'varnish-health', instances={'main': only_metrics(Prom()), 'east': only_metrics(Prom(), namespace='shop')})
    cards = card_map(store)

    # then
    assert KEYS['down'].format(A) in cards and KEYS['down'].format(A) + '@east' in cards
    assert {state['serverPasses'][k]['status'] for k in ('varnish-health', 'varnish-health-east')} == {'ok'}


def test_the_docs_describe_both_sources_the_exporter_and_the_new_check():
    # given
    text = (ROOT / 'docs' / 'plugins.md').read_text(encoding='utf-8')
    section = text.split('### Varnish\n', 1)[1].split('\n### ', 1)[0]
    know = varnish.PLUGIN.knowledge[0].text

    # then
    assert text.isascii() and section.isascii() and know.isascii()
    assert all(word in section for word in ('prometheus_varnish_exporter', 'varnish_up', 'varnish_backend_up', 'varnish_main_cache_hit', 'varnish_main_sessions', 'varnish-health',
                                            'varnish.health', 'backend_fail', 'sessions', 'threads', 'lru_nuked', 'selector', 'GET', 'hit-for-pass', 'logs win', 'Elasticsearch', 'promql'))
    assert '`varnish-health`' in section
    assert re.search(r'cannot be named `cache` or `cache-<anything>`, `health` or `health-<anything>`', text)
    assert 'Capacity, Redis and Kafka read through a Prometheus instance; CSP reads through an Elasticsearch instance; Varnish reads through an Elasticsearch instance, a Prometheus instance or both' in text


def test_every_new_card_type_name_is_translated_in_each_language():
    # given
    names = [t.label for t in varnish.PLUGIN.card_types]

    # when
    packs = {lang: json.loads((ROOT / 'skopax' / 'locale' / lang / 'page.json').read_text(encoding='utf-8'))['page'] for lang in ('de', 'es', 'fr', 'tr')}

    # then
    assert all(name in pack and pack[name] != name and pack[name].strip() for pack in packs.values() for name in names)
    assert all(pack['Prometheus graph'] != 'Prometheus graph' for pack in packs.values())


def test_two_jobs_that_share_an_instance_label_get_the_job_in_their_card_key():
    # given
    shared = [({'job': 'edge-a', 'instance': A}, 1.0), ({'job': 'edge-b', 'instance': A}, 0.0), ({'job': 'edge-a', 'instance': B}, 1.0)]

    # when
    keys = metrics.keyed(shared)

    # then
    assert keys == {('edge-a', A): f'edge-a/{A}', ('edge-b', A): f'edge-b/{A}', ('edge-a', B): B}


def test_an_unreadable_server_keeps_its_cards_while_the_readable_ones_are_judged(store: Store):
    # given
    world = healthy()
    world['up'] = [(server(B), 1)]
    world['scraped'] = [(server(A), 0), (server(B), 1)]
    world['backend'] = [(server(B, backend='api'), 0), (server(B, backend='web'), 1)]
    for part in ('fail', 'failed', 'limited', 'lru'):
        world[part] = [(server(B), 0)]
    world['sessions'] = [(server(B, type='dropped'), 0)]
    held = [open_card(sig='varnish-backend', key=KEYS['backend'].format(A), sub=A, ranKey='varnish-health:backend'),
            open_card(sig='varnish-lru', key=KEYS['lru'].format(A), sub=A, ranKey='varnish-health:lru')]

    # when
    state = sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=held)
    cards = card_map(store)

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok'
    assert cards[KEYS['backend'].format(A)]['status'] == 'open' and cards[KEYS['lru'].format(A)]['status'] == 'open'
    assert cards[KEYS['down'].format(A)]['sev'] == 'warn' and cards[KEYS['backend'].format(B)]['sev'] == 'high'


def test_a_selector_that_is_not_label_matchers_fails_the_passes_and_the_test(store: Store):
    # given
    http = routed(Prom(STEADY))

    # when
    state = sweep(store, http, ('varnish', 'varnish-health'), instances={'main': only_metrics(Prom(), selector='job=varnish')})
    said = connected(store, http, prometheus='metrics', selector='job=varnish')

    # then
    assert state['serverPasses']['varnish']['status'] == f'error: {varnish.metrics.BAD_SELECTOR}'
    assert state['serverPasses']['varnish-health']['status'] == f'error: {varnish.metrics.BAD_SELECTOR}'
    assert (said.ok, said.summary) == (False, varnish.metrics.BAD_SELECTOR) and http.calls == []


def test_a_backend_that_was_never_up_is_not_watched_and_one_that_was_up_is(store: Store):
    # given
    world = healthy()
    setting(world, 'backend', A, 0, backend='web')
    setting(world, 'backend', B, 0, backend='api')
    world['ever'] = [(m, v) for m, v in world['ever'] if not (m['instance'] == B and m['backend'] == 'api')] + [(server(B, backend='api'), 0)]

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health')
    cards = card_map(store)

    # then
    assert set(k for k in cards if k.startswith('varnish-backend|')) == {KEYS['backend'].format(A)}
    assert cards[KEYS['backend'].format(A)]['sev'] == 'high' and 'web' in cards[KEYS['backend'].format(A)]['what']


def test_every_watched_backend_sick_is_critical_even_with_an_unwatched_one_beside_it(store: Store):
    # given
    world = healthy()
    world['backend'] = [(server(A, backend=b), 0) for b in ('web', 'api', 'probeless')]
    world['ever'] = [(server(A, backend='web'), 1), (server(A, backend='api'), 1), (server(A, backend='probeless'), 0)]

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health')
    card = card_map(store)[KEYS['backend'].format(A)]

    # then
    assert card['sev'] == 'crit' and '2 of 2' in card['what'] and 'probeless' not in card['what']


def test_the_connection_test_counts_the_backends_that_have_never_been_up(store: Store):
    # given
    prom = Prom(STEADY)
    prom.never = 3

    # when
    said = connected(store, routed(prom), prometheus='metrics')

    # then
    assert said.ok and said.summary.endswith('; 3 backends have never been up, probably no health probe; they are not watched')


def test_an_instance_saved_with_neither_source_says_so_in_the_test_and_every_pass(store: Store):
    # given
    http = routed(Prom())

    # when
    with app_with(store, http, es={}, proms={}) as c:
        made = c.app.state.runtime.instances.create('varnish', 'shop', {'namespace': 'shop'}, True, USER)
        runtime = c.app.state.runtime
        tested = varnish.test(runtime.context(varnish.PLUGIN, runtime.instances.get('varnish', 'shop'), NOW))
        for check in ('varnish', 'varnish-health', 'varnish-cache'):
            c.app.state.sweeper.run('varnish', check, NOW)
        passes = store.load()['serverPasses']

    # then
    assert made.name == 'shop' and (tested.ok, tested.summary) == (False, varnish.NEED_SOURCE)
    assert {passes[k]['status'] for k in ('varnish', 'varnish-health', 'varnish-cache')} == {f'error: {varnish.NEED_SOURCE}'} and http.calls == []


def test_signals_are_not_ran_when_no_server_is_known(store: Store):
    # given
    world = {part: [] for part in healthy()}
    world['lru'] = [(server(A), 500.0)]
    held = open_card(sig='varnish-lru', key=KEYS['lru'].format(A), sub=A, ranKey='varnish-health:lru')

    # when
    state = sweep(store, routed(Prom(None, world)), 'varnish-health', before=[held])

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok \u00b7 no data'
    assert card_map(store)[KEYS['lru'].format(A)]['status'] == 'open'


@pytest.mark.parametrize('value', ['a="1"} or vector(1) {b="2"', 'a="1\\', '__name__=~".+"', 'x="1",__name__="varnish_up"', '__x="1"', 'a="1" or vector(1)'])
def test_a_selector_that_could_widen_or_escape_the_query_is_refused(value):
    # given
    check = next(f.check for f in varnish.PLUGIN.fields if f.key == 'selector')

    # when
    said = check(value)

    # then
    assert said == metrics.BAD_SELECTOR


def test_a_brace_inside_a_quoted_selector_value_is_accepted_and_sent_unchanged(store: Store):
    # given
    prom = Prom(STEADY)
    selector = 'env="a}b",job=~"var(nish|x)"'
    check = next(f.check for f in varnish.PLUGIN.fields if f.key == 'selector')

    # when
    sweep(store, routed(prom), ('varnish', 'varnish-health'), instances={'main': only_metrics(prom, selector=selector)})

    # then
    assert check(selector) is None
    assert prom.queries and all(f'{{{selector}}}' in q or f'{{{selector},' in q or f',{selector}' in q for q, _ in prom.queries)


def held_backend_card(instance: str = A, names: tuple[str, ...] = ('web',)) -> dict:
    return open_card(sig='varnish-backend', key=KEYS['backend'].format(instance), sub=instance, ranKey='varnish-health:backend', sickBackends=list(names))


def test_a_sick_backend_that_fell_out_of_the_seven_day_window_keeps_its_open_card(store: Store):
    # given
    world = healthy()
    setting(world, 'backend', A, 0, backend='web')
    world['ever'] = [(m, v) for m, v in world['ever'] if not (m['instance'] == A and m['backend'] == 'web')] + [(server(A, backend='web'), 0)]

    # when
    state = sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=[held_backend_card()])

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok' and card_map(store)[KEYS['backend'].format(A)]['status'] == 'open'


def test_a_sick_backend_with_no_seven_day_row_keeps_its_open_card(store: Store):
    # given
    world = healthy()
    setting(world, 'backend', A, 0, backend='web')
    world['ever'] = []

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=[held_backend_card()])

    # then
    assert card_map(store)[KEYS['backend'].format(A)]['status'] == 'open'


def test_a_never_up_backend_on_a_server_without_an_open_card_raises_nothing(store: Store):
    # given
    world = healthy()
    setting(world, 'backend', A, 0, backend='web')
    world['ever'] = []

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health')

    # then
    assert card_map(store) == {}


def test_a_backend_that_recovers_settles_its_card(store: Store):
    # given
    held = held_backend_card()

    # when
    sweep(store, routed(Prom(STEADY, healthy())), 'varnish-health', before=[held])

    # then
    assert card_map(store)[KEYS['backend'].format(A)]['status'] == 'cleared'


def test_a_sticky_card_on_one_server_does_not_stall_another_servers_settling(store: Store):
    # given
    world = healthy()
    setting(world, 'backend', A, 0, backend='web')
    world['ever'] = [(m, v) for m, v in world['ever'] if not (m['instance'] == A and m['backend'] == 'web')] + [(server(A, backend='web'), 0)]
    held = [held_backend_card(A), held_backend_card(B)]

    # when
    state = sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=held)
    cards = card_map(store)

    # then
    assert state['serverPasses']['varnish-health']['status'] == 'ok'
    assert cards[KEYS['backend'].format(A)]['status'] == 'open' and cards[KEYS['backend'].format(A)]['sev'] == 'high'
    assert cards[KEYS['backend'].format(B)]['status'] == 'cleared'


def test_a_sticky_backend_that_recovers_settles_its_card(store: Store):
    # given
    world = healthy()
    world['ever'] = [(m, v) for m, v in world['ever'] if not (m['instance'] == A and m['backend'] == 'web')] + [(server(A, backend='web'), 0)]

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=[held_backend_card(A)])

    # then
    assert card_map(store)[KEYS['backend'].format(A)]['status'] == 'cleared'


def test_a_recovered_named_backend_settles_the_card_though_a_probeless_one_stays_down(store: Store):
    # given
    world = healthy()
    world['backend'] = [(m, v) for m, v in world['backend'] if m['instance'] != A] + [(server(A, backend='web'), 1), (server(A, backend='extra'), 0)]
    world['ever'] = [(m, v) for m, v in world['ever'] if m['instance'] != A] + [(server(A, backend='web'), 1), (server(A, backend='extra'), 0)]

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=[held_backend_card(A)])

    # then
    assert card_map(store)[KEYS['backend'].format(A)]['status'] == 'cleared'


def test_the_card_names_only_the_watched_sick_backends_and_keeps_naming_them(store: Store):
    # given
    world = healthy()
    world['backend'] = [(m, v) for m, v in world['backend'] if m['instance'] != A] + [(server(A, backend='web'), 0), (server(A, backend='extra'), 0)]
    world['ever'] = [(m, v) for m, v in world['ever'] if m['instance'] != A] + [(server(A, backend='web'), 0), (server(A, backend='extra'), 0)]

    # when
    sweep(store, routed(Prom(STEADY, world)), 'varnish-health', before=[held_backend_card(A)])
    card = card_map(store)[KEYS['backend'].format(A)]

    # then
    assert card['status'] == 'open' and card['sickBackends'] == ['web'] and '1 of 1' in card['what'] and 'extra' not in card['what']
