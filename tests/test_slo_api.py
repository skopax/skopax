import time

from fastapi.testclient import TestClient

from skopax import slo
from skopax.app import create_app
from skopax.plugins import prometheus
from skopax.sealer import master_key
from skopax.users import Users
from tests.conftest import AUTH, settings, state
from tests.fake_http import FakeHttp
from tests.plugin_kit import PROM_URL, add_instance
from tests.test_slo import CALM, FAST, GOOD, TOTAL, spec

NOW = float(int(time.time()))
PATH = '/api/admin/slos'
READ = '/api/slos'
PASSWORD = 'a long test password'
ORIGIN = {'origin': 'https://testserver'}
SECRET = 'plain-word-secret-91'


def vector(value) -> dict:
    return {'status': 'success', 'data': {'resultType': 'vector', 'result': [] if value is None else [{'metric': {}, 'value': [NOW, str(value)]}]}}


def answering(ratios: dict, total: int = 100000) -> FakeHttp:
    def answer(params, body):
        query = params['query'][0]
        for name, span in slo.spans_of(slo.clean(spec())):
            if query == TOTAL.replace('{window}', span):
                return vector(total)
            if query == GOOD.replace('{window}', span):
                return vector(total * ratios[name])
        return vector(None)

    return FakeHttp({('GET', f'{PROM_URL}/api/v1/query'): answer})


def serving(store, fake: FakeHttp) -> TestClient:
    store.save(state(), None)
    add_instance(store, prometheus.PLUGIN, 'main', sealer_key=master_key(store.db, settings()), primary=True, url=PROM_URL)
    return TestClient(create_app(settings(), store, transport=fake), base_url='https://testserver', follow_redirects=False)


def signed_in(c: TestClient, store, role: str) -> TestClient:
    email = f'{role}@example.com'
    Users(store.db).create(email, email, role, PASSWORD)
    assert c.post('/login', data={'email': email, 'password': PASSWORD}).status_code == 303
    return c


def test_only_an_admin_adds_changes_previews_or_deletes_an_slo(store):
    # given
    with serving(store, answering(CALM)) as c:
        c.post(PATH, json=spec(), headers=AUTH)
        signed_in(c, store, 'operator')

        # when
        codes = [c.get(PATH).status_code, c.post(PATH, json=spec(id='other'), headers=ORIGIN).status_code, c.post(f'{PATH}/preview', json=spec(), headers=ORIGIN).status_code,
                 c.put(f'{PATH}/shop-availability', json=spec(), headers=ORIGIN).status_code, c.delete(f'{PATH}/shop-availability', headers=ORIGIN).status_code]

    # then
    assert codes == [403] * 5
    assert [d['id'] for d in slo.Definitions(store.db).list()] == ['shop-availability']


def test_a_viewer_reads_the_slos_read_only_with_no_queries_no_instance_and_only_a_fixed_cause(store):
    # given
    host = 'internal-prom.corp.example.com'
    with serving(store, answering(CALM)) as c:
        c.post(PATH, json=spec(good=GOOD + ' # ' + SECRET, instance='main'), headers=AUTH)
        c.app.state.slos.defs.set_state('shop-availability', {'state': 'unknown', 'cause': 'query', 'at': '2026-11-20T10:00:00Z',
                                                              'reason': f'Prometheus main answered HTTP 400 from https://alice:{SECRET}@{host}/s/{SECRET}: parse error near orders_total token={SECRET}'})
        signed_in(c, store, 'viewer')

        # when
        read = c.get(READ)
        write = c.post(PATH, json=spec(id='other'), headers=ORIGIN)
        admin = c.get(PATH, headers=AUTH).json()['items'][0]

    # then
    assert read.status_code == 200 and read.json()['readOnly'] is True and write.status_code == 403
    item = read.json()['items'][0]
    assert (item['id'], item['status'], item['target'], item['window'], item['attainment'], item['budgetLeft'], item['cause']) == ('shop-availability', 'unknown', 99.9, 30, None, None, 'query')
    assert 'reason' not in item and 'good' not in item and 'instance' not in item and 'createdBy' not in item
    for leaked in (SECRET, host, 'main', 'parse error', 'orders_total', 'HTTP 400'):
        assert leaked not in read.text, leaked
    assert item['cause'] in slo.CAUSES
    assert 'parse error' in admin['reason'], 'an admin keeps the reason'


def test_a_guest_reads_nothing(store):
    # given
    with serving(store, answering(CALM)) as c:
        # when
        got = [c.get(READ).status_code, c.get(PATH).status_code, c.post(PATH, json=spec()).status_code]

    # then
    assert got == [401, 401, 401]


def test_the_page_read_serves_the_cache_and_asks_prometheus_nothing(store):
    # given
    fake = answering(FAST)
    with serving(store, fake) as c:
        c.post(PATH, json=spec(), headers=AUTH)
        c.app.state.slos.run_once(NOW)
        asked = len(fake.calls)
        signed_in(c, store, 'viewer')

        # when
        first = c.get(READ).json()
        again = c.get(READ).json()
        admin = c.app.state.slos

    # then
    assert asked == 12 and len(fake.calls) == asked
    row = first['items'][0]
    assert row['status'] == 'high' and row['alert'] == 'high' and row['budgetLeft'] == 0.5 and row['burns']['1h'] == 14.4 and row['card'] is True
    assert again['items'] == first['items'] and admin.defs.state('shop-availability')['state'] == 'ok'


def test_an_admin_list_has_the_definitions_the_sources_and_the_rules(store):
    # given
    with serving(store, answering(CALM)) as c:
        c.post(PATH, json=spec(), headers=AUTH)

        # when
        got = c.get(PATH, headers=AUTH).json()

    # then
    item = got['items'][0]
    assert (item['good'], item['total'], item['instance'], item['alerts'], item['enabled'], item['status']) == (GOOD, TOTAL, 'main', True, True, 'unknown')
    assert got['sources'] == ['main'] and got['limits']['slos'] == slo.SLOS_MAX
    assert got['choices']['window'] == [7, 28, 30] and got['choices']['rules']['fast'] == {'severity': 'high', 'limit': 14.4, 'long': '1h', 'short': '5m'}
    assert got['choices']['rules']['slow'] == {'severity': 'warn', 'limit': 6.0, 'long': '6h', 'short': '30m'}


def test_add_change_and_delete_follow_the_custom_check_rules_with_activity_lines(store):
    # given
    with serving(store, answering(CALM)) as c:
        # when
        made = c.post(PATH, json=spec(), headers=AUTH)
        again = c.post(PATH, json=spec(), headers=AUTH)
        bad = c.post(PATH, json=spec(id='second', target=100), headers=AUTH)
        changed = c.put(f'{PATH}/shop-availability', json=spec(name='Shop uptime', id='ignored'), headers=AUTH)
        missing = c.put(f'{PATH}/nope', json=spec(), headers=AUTH)
        gone = c.delete(f'{PATH}/shop-availability', headers=AUTH)
        gone_again = c.delete(f'{PATH}/shop-availability', headers=AUTH)
        lines = [a['text'] for a in store.list_activity(None, 50) if a['kind'] == 'admin']

    # then
    assert made.status_code == 201 and made.json()['id'] == 'shop-availability'
    assert again.status_code == 409 and bad.status_code == 422 and 'target' in bad.json()['detail']
    assert changed.status_code == 200 and changed.json()['name'] == 'Shop uptime' and changed.json()['id'] == 'shop-availability'
    assert missing.status_code == 404 and gone.status_code == 204 and gone_again.status_code == 404
    assert sorted(lines) == ['SLO Shop availability added', 'SLO Shop uptime changed', 'SLO Shop uptime deleted']


def test_the_list_is_full_at_the_cap(store):
    # given
    with serving(store, answering(CALM)) as c:
        for n in range(slo.SLOS_MAX):
            assert c.post(PATH, json=spec(id=f'slo-{n:02d}', name=f'Slo {n}'), headers=AUTH).status_code == 201

        # when
        full = c.post(PATH, json=spec(id='one-more', name='One more'), headers=AUTH)

    # then
    assert full.status_code == 409 and str(slo.SLOS_MAX) in full.json()['detail']


def test_deleting_an_slo_or_turning_its_alerts_off_closes_its_card_at_once(store):
    # given
    with serving(store, answering(FAST)) as c:
        c.post(PATH, json=spec(), headers=AUTH)
        c.post(PATH, json=spec(id='second', name='Second'), headers=AUTH)
        c.app.state.slos.run_once(NOW)
        opened = sorted(a['key'] for a in store.load()['anomalies'] if a['status'] == 'open')

        # when
        c.put(f'{PATH}/shop-availability', json=spec(alerts=False), headers=AUTH)
        after_off = sorted(a['key'] for a in store.load()['anomalies'] if a['status'] == 'open')
        c.delete(f'{PATH}/second', headers=AUTH)
        after_delete = sorted(a['key'] for a in store.load()['anomalies'] if a['status'] == 'open')

    # then
    assert opened == ['slo|second', 'slo|shop-availability'] and after_off == ['slo|second'] and after_delete == []


def test_a_preview_runs_the_queries_once_and_saves_nothing(store):
    # given
    fake = answering(FAST)
    with serving(store, fake) as c:
        # when
        shown = c.post(f'{PATH}/preview', json=spec(), headers=AUTH)
        bad = c.post(f'{PATH}/preview', json=spec(good=''), headers=AUTH)
        none = c.post(f'{PATH}/preview', json=spec(instance='nowhere'), headers=AUTH)

    # then
    got = shown.json()
    assert shown.status_code == 200 and got['ok'] is True and got['budgetLeft'] == 0.5 and got['alert'] == 'high' and got['rule'] == 'fast' and got['burns']['1h'] == 14.4
    assert bad.status_code == 422 and none.json()['ok'] is False and 'nowhere' in none.json()['reason']
    assert len(fake.calls) == 12 and slo.Definitions(store.db).list() == [] and store.load().get('anomalies') in (None, [])


def test_the_scheduler_runs_the_slo_pass_only_while_an_slo_or_its_card_exists(store):
    # given
    with serving(store, answering(CALM)) as c:
        before = [j for j in c.app.state.scheduler.jobs if j.name == 'slo']
        c.post(PATH, json=spec(), headers=AUTH)

        # when
        during = [j for j in c.app.state.scheduler.jobs if j.name == 'slo']

    # then
    assert before == [] and [(j.period, j.offset) for j in during] == [(slo.JOB_PERIOD, slo.JOB_OFFSET)]
