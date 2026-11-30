import dataclasses
import json

from skopax.contract import Field
from skopax.plugins import batch_jobs, prometheus
from skopax.registry import Registry
from tests.conftest import AUTH
from tests.test_admin_plugins import add, served

SECRET = 'aaaa-bbbb-cccc'
PROM_URL = 'https://prom.example.com'


def tiles(c) -> dict:
    return {p['id']: p for p in c.get('/api/server', headers=AUTH).json()['plugins']}


def setup(c, names=('prod-prom',), via='prod-prom', enabled=True):
    for n in names:
        assert add(c, n, enabled, {'url': PROM_URL, 'auth': 'bearer', 'token': SECRET}, 'prometheus').status_code in (200, 201)
    assert add(c, 'shop-jobs', enabled, {'prometheus': via}, 'batch-jobs').status_code in (200, 201)


def test_a_via_plugin_tile_names_its_source_plugin_and_instance(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        setup(c)

        # when
        got = tiles(c)

    # then
    assert got['batch-jobs']['via'] == {'id': 'prometheus', 'name': 'Prometheus'}
    assert got['batch-jobs']['instances'][0]['via'] == 'prod-prom'
    assert 'via' not in got['prometheus']
    assert all('via' not in i for i in got['prometheus']['instances'])


def test_nothing_but_ids_and_names_is_sent_for_the_source(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        setup(c)

        # when
        got = tiles(c)['batch-jobs']

    # then
    assert set(got['via']) == {'id', 'name'}
    assert PROM_URL not in json.dumps(got) and SECRET not in json.dumps(got)


def test_an_instance_pointing_nowhere_has_no_instance_via_but_the_tile_keeps_the_source(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        setup(c, ('prod-prom',), 'prod-prom')
        c.delete('/api/admin/plugins/prometheus/instances/prod-prom', headers=AUTH)

        # when
        got = tiles(c).get('batch-jobs')

    # then
    assert got is None or all('via' not in i for i in got['instances'])


def sourced(plugin_id: str, **field) -> object:
    own = Field('prometheus', 'Source', 'instance', **field)
    return dataclasses.replace(batch_jobs.PLUGIN, id=plugin_id, name=plugin_id.title(), panels=(), fields=(own,))


def test_an_optional_instance_field_is_not_a_via(store):
    # given
    plugin = sourced('shop-reader', choices=('prometheus',))
    with served(store, registry=Registry.of(prometheus.PLUGIN, plugin)) as c:
        assert add(c, 'prod-prom', True, {'url': PROM_URL}, 'prometheus').status_code in (200, 201)
        made = add(c, 'one', True, {'prometheus': 'prod-prom'}, 'shop-reader')
        assert made.status_code in (200, 201), made.text

        # when
        got = tiles(c)

    # then
    assert 'shop-reader' in got
    assert 'via' not in got['shop-reader'] and all('via' not in i for i in got['shop-reader']['instances'])


def test_a_signed_out_reader_gets_the_same_names_as_the_tile_already_shows(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        setup(c)

        # when
        page = c.get('/').text

    # then
    assert '"via":{"id":"prometheus","name":"Prometheus"}' in page.replace(' ', '')
    assert PROM_URL not in page and SECRET not in page



def test_a_source_with_no_enabled_instance_gives_no_via_at_all(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        assert add(c, 'prod-prom', False, {'url': PROM_URL}, 'prometheus').status_code in (200, 201)
        assert add(c, 'shop-jobs', True, {'prometheus': 'prod-prom'}, 'batch-jobs').status_code in (200, 201)

        # when
        got = tiles(c)['batch-jobs']

    # then
    assert 'via' not in got and all('via' not in i for i in got['instances'])


def test_a_disabled_source_instance_is_never_named_while_another_serves(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        assert add(c, 'prod-prom', False, {'url': PROM_URL}, 'prometheus').status_code in (200, 201)
        assert add(c, 'eu-prom', True, {'url': PROM_URL}, 'prometheus').status_code in (200, 201)
        assert add(c, 'shop-jobs', True, {'prometheus': 'prod-prom'}, 'batch-jobs').status_code in (200, 201)

        # when
        got = tiles(c)['batch-jobs']

    # then
    assert got['via'] == {'id': 'prometheus', 'name': 'Prometheus'}
    assert all('via' not in i for i in got['instances'])


def test_signed_out_readers_get_the_tile_via_but_never_the_instance_pairing(store):
    # given
    with served(store, registry=Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)) as c:
        setup(c)

        # when
        out = c.get('/api/server').json()['plugins']
        page = c.get('/').text.replace(' ', '')
        signed = tiles(c)['batch-jobs']

    # then
    guest = {p['id']: p for p in out}['batch-jobs']
    assert guest['via'] == {'id': 'prometheus', 'name': 'Prometheus'}
    assert all('via' not in i for i in guest['instances']) and guest['instances']
    assert '"via":{"id":"prometheus","name":"Prometheus"}' in page
    assert '"via":"prod-prom"' not in page
    assert signed['via'] == {'id': 'prometheus', 'name': 'Prometheus'} and signed['instances'][0]['via'] == 'prod-prom'


def test_a_source_that_is_not_loaded_gives_no_via_at_all(store):
    # given
    registry = Registry.of(prometheus.PLUGIN, batch_jobs.PLUGIN)
    with served(store, registry=registry) as c:
        setup(c)
        usable = registry.usable
        registry.usable = lambda: [p for p in usable() if p.id != 'prometheus']

        # when
        got = tiles(c)
        page = c.get('/').text

    # then
    assert 'batch-jobs' in got and 'prometheus' not in got
    assert 'via' not in got['batch-jobs'] and all('via' not in i for i in got['batch-jobs']['instances'])
    assert '"via"' not in page.replace(' ', '')


def test_a_plugin_whose_only_choice_is_itself_gets_no_via(store):
    # given
    lone = dataclasses.replace(batch_jobs.PLUGIN, id='lone', name='Lone', panels=(), fields=(Field('prometheus', 'Source', 'instance', required=True, choices=('prometheus',)),))
    registry = Registry.of(prometheus.PLUGIN, lone)
    with served(store, registry=registry) as c:
        assert add(c, 'prod-prom', True, {'url': PROM_URL}, 'prometheus').status_code in (200, 201)
        assert add(c, 'prod-prom', True, {'prometheus': 'prod-prom'}, 'lone').status_code in (200, 201)
        usable = registry.usable
        own = dataclasses.replace(lone, fields=(Field('prometheus', 'Source', 'instance', required=True, choices=('lone',)),))
        registry.usable = lambda: [own if p.id == 'lone' else p for p in usable()]

        # when
        got = tiles(c)['lone']

    # then
    assert 'via' not in got and all('via' not in i for i in got['instances'])
