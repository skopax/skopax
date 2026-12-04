import dataclasses
import json
import threading
import time
import tracemalloc

import pytest
from fastapi.testclient import TestClient

from tests.conftest import AUTH, ready_app, settings
from tests.test_auth import sso_settings
from tests.test_read_gate import login_cookie
from skopax import memory
from skopax.auth import SESSION_COOKIE
from skopax.store import Store
from skopax.users import Users

MEMORY = '/api/admin/memory'
TRACKING = '/api/admin/memory/tracking'
OPERATOR = 'olga.page@example.com'
MARKER = 'marker-value-7c1e9d'


@pytest.fixture(autouse=True)
def quiet():
    memory.TRACKER.stop()
    yield
    memory.TRACKER.stop()


@pytest.fixture
def client(store: Store):
    with TestClient(ready_app(settings(), store)) as c:
        yield c


def grow(count: int) -> list:
    return [[i] for i in range(count)]


def wait_until(check, seconds: float = 5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return check()


def test_non_admins_are_refused_for_both_routes(store: Store):
    # given
    Users(store.db).create(OPERATOR, 'Olga Page', 'operator')

    with TestClient(ready_app(sso_settings(), store)) as c:
        # when
        guest = [c.get(MEMORY).status_code, c.post(TRACKING, json={'on': True}).status_code]
        c.cookies.set(SESSION_COOKIE, login_cookie(store, OPERATOR, 'operator'))
        operator = [c.get(MEMORY).status_code, c.post(TRACKING, json={'on': True}).status_code]
        c.cookies.clear()
        bad_token = [c.get(MEMORY, headers={'Authorization': 'Bearer nope'}).status_code, c.post(TRACKING, json={'on': True}, headers={'Authorization': 'Bearer nope'}).status_code]

    # then
    assert guest == [401, 401] and operator == [403, 403] and bad_token == [401, 401]
    assert not tracemalloc.is_tracing()


def test_an_admin_token_reads_the_process_facts_threads_and_gc_census_with_tracking_off(client: TestClient):
    # given
    holder = threading.Event()
    workers = [threading.Thread(target=holder.wait, name=f'sweep-crm-{i}', daemon=True) for i in range(3)]
    [w.start() for w in workers]

    # when
    got = client.get(MEMORY, headers=AUTH)
    holder.set()

    # then
    body = got.json()
    assert got.status_code == 200
    assert body['host'] and isinstance(body['pid'], int) and body['version'] and body['startedAt'] and body['uptimeSeconds'] >= 0
    assert {'rssBytes', 'peakRssBytes', 'vmSizeBytes', 'threads', 'source'} <= set(body['process'])
    assert body['process']['peakRssBytes'] > 0
    assert body['threads']['total'] >= 4
    assert {'name': 'sweep-crm', 'count': 3} in body['threads']['groups']
    assert len(body['threads']['groups']) <= memory.TOP_THREADS
    assert body['gc']['objects'] > 0 and len(body['gc']['generations']) == 3
    assert 0 < len(body['gc']['types']) <= memory.TOP_TYPES
    assert all({'type', 'count'} == set(t) and '.' in t['type'] for t in body['gc']['types'])
    assert body['tracking']['on'] is False and body['tracking']['tracedBytes'] is None
    assert body['sites'] == [] and body['growth'] == []


def test_tracking_on_shows_the_sites_and_the_growth_since_the_baseline_by_file_and_line(client: TestClient):
    # given
    started = client.post(TRACKING, json={'on': True}, headers=AUTH)

    # when
    kept = grow(20000)
    got = client.get(MEMORY, headers=AUTH).json()

    # then
    assert started.status_code == 200 and started.json()['on'] is True and started.json()['frames'] == 1
    assert started.json()['baselineAt'] and started.json()['autoStopAt']
    assert got['tracking']['on'] is True and got['tracking']['startedBy'] == 'api' and got['tracking']['tracedBytes'] > 0
    assert len(got['sites']) <= memory.TOP_SITES and len(got['growth']) <= memory.TOP_SITES
    here = [g for g in got['growth'] if g['file'].endswith('tests/test_admin_memory.py') and g['line'] == grow.__code__.co_firstlineno + 1]
    assert here and here[0]['sizeDiffBytes'] > 100000 and here[0]['countDiff'] >= 20000
    assert all({'file', 'line', 'sizeBytes', 'count'} <= set(s) for s in got['sites'])
    assert len(kept) == 20000


def test_a_new_baseline_forgets_the_earlier_growth(client: TestClient):
    # given
    client.post(TRACKING, json={'on': True}, headers=AUTH)
    kept = grow(20000)
    before = client.get(MEMORY, headers=AUTH).json()['growth']

    # when
    again = client.post(TRACKING, json={'baseline': True}, headers=AUTH)
    after = client.get(MEMORY, headers=AUTH).json()['growth']

    # then
    line = grow.__code__.co_firstlineno + 1
    assert any(g['line'] == line for g in before) and again.status_code == 200
    assert not any(g['line'] == line and g['sizeDiffBytes'] > 100000 for g in after)
    assert len(kept) == 20000


def test_a_baseline_without_tracking_is_refused(client: TestClient):
    # given
    # when
    got = client.post(TRACKING, json={'baseline': True}, headers=AUTH)

    # then
    assert got.status_code == 409 and not tracemalloc.is_tracing()


@pytest.mark.parametrize('body', [{}, {'on': True, 'frames': 0}, {'on': True, 'frames': 11}, {'on': True, 'minutes': 4}, {'on': True, 'minutes': 481}, {'on': 'yes'}, {'on': False, 'baseline': True}, {'on': True, 'extra': 1}])
def test_a_bad_body_is_refused_and_starts_nothing(client: TestClient, body: dict):
    # given
    # when
    got = client.post(TRACKING, json=body, headers=AUTH)

    # then
    assert got.status_code == 422 and not tracemalloc.is_tracing()


def test_frames_are_taken_from_the_request(client: TestClient):
    # given
    # when
    got = client.post(TRACKING, json={'on': True, 'frames': 5, 'minutes': 5}, headers=AUTH)

    # then
    assert got.json()['frames'] == 5 and tracemalloc.get_traceback_limit() == 5


def test_tracking_off_stops_tracing_and_frees_the_snapshots(client: TestClient):
    # given
    client.post(TRACKING, json={'on': True}, headers=AUTH)

    # when
    off = client.post(TRACKING, json={'on': False}, headers=AUTH)
    got = client.get(MEMORY, headers=AUTH).json()

    # then
    assert off.status_code == 200 and off.json()['on'] is False
    assert not tracemalloc.is_tracing() and memory.TRACKER.baseline is None and memory.TRACKER.timer is None
    assert got['tracking']['on'] is False and got['sites'] == [] and got['growth'] == []


def test_tracking_stops_by_itself_when_the_minutes_pass(client: TestClient, monkeypatch):
    # given
    monkeypatch.setattr(memory, 'MINUTE', 0.02)

    # when
    client.post(TRACKING, json={'on': True, 'minutes': 5}, headers=AUTH)
    stopped = wait_until(lambda: not tracemalloc.is_tracing())

    # then
    assert stopped and memory.TRACKER.baseline is None
    assert client.get(MEMORY, headers=AUTH).json()['tracking']['on'] is False


def test_an_old_timer_does_not_stop_a_newer_run(client: TestClient, monkeypatch):
    # given
    monkeypatch.setattr(memory, 'MINUTE', 0.05)
    client.post(TRACKING, json={'on': True, 'minutes': 5}, headers=AUTH)
    monkeypatch.setattr(memory, 'MINUTE', 60.0)

    # when
    client.post(TRACKING, json={'on': True, 'minutes': 5}, headers=AUTH)
    time.sleep(0.4)

    # then
    assert tracemalloc.is_tracing()


def test_tracing_started_by_the_environment_is_reported_and_not_stopped_by_the_timer(client: TestClient, monkeypatch):
    # given
    tracemalloc.start(2)
    monkeypatch.setattr(memory, 'MINUTE', 0.02)

    # when
    seen = client.get(MEMORY, headers=AUTH).json()['tracking']
    client.post(TRACKING, json={'on': True, 'minutes': 5}, headers=AUTH)
    time.sleep(0.4)
    still = tracemalloc.is_tracing()
    off = client.post(TRACKING, json={'on': False}, headers=AUTH)

    # then
    assert seen['on'] is True and seen['startedBy'] == 'environment' and seen['frames'] == 2
    assert still is True and off.json()['on'] is False and not tracemalloc.is_tracing()


def test_a_missing_proc_falls_back_to_the_peak_from_the_system_call(client: TestClient, monkeypatch, tmp_path):
    # given
    monkeypatch.setattr(memory, 'PROC_STATUS', tmp_path / 'absent')

    # when
    got = client.get(MEMORY, headers=AUTH)

    # then
    process = got.json()['process']
    assert got.status_code == 200 and process['source'] == 'getrusage' and process['peakRssBytes'] > 0 and process['rssBytes'] is None


def test_proc_status_gives_the_resident_size_peak_size_and_threads(client: TestClient, monkeypatch, tmp_path):
    # given
    status = tmp_path / 'status'
    status.write_text('Name:\tpython3\nVmSize:\t  2000 kB\nVmHWM:\t  1500 kB\nVmRSS:\t  1000 kB\nThreads:\t7\n', encoding='ascii')
    monkeypatch.setattr(memory, 'PROC_STATUS', status)

    # when
    process = client.get(MEMORY, headers=AUTH).json()['process']

    # then
    assert process == {'source': 'proc', 'rssBytes': 1024000, 'peakRssBytes': 1536000, 'vmSizeBytes': 2048000, 'threads': 7}


def test_no_string_value_from_the_process_appears_in_the_response(client: TestClient, monkeypatch):
    # given
    monkeypatch.setenv('SKOPAX_MEMORY_CANARY', MARKER)
    client.post(TRACKING, json={'on': True}, headers=AUTH)
    strings = [f'{MARKER}-{i}' for i in range(5000)]

    # when
    text = client.get(MEMORY, headers=AUTH).text

    # then
    assert MARKER not in text and len(strings) == 5000
    assert 'marker-value' not in json.dumps(json.loads(text))


def test_a_second_read_while_one_runs_is_refused_with_429(client: TestClient):
    # given
    memory.TRACKER.work.acquire()

    try:
        # when
        busy = client.get(MEMORY, headers=AUTH)
        rebase = client.post(TRACKING, json={'baseline': True}, headers=AUTH)
    finally:
        memory.TRACKER.work.release()

    # then
    assert busy.status_code == 429 and rebase.status_code == 429


def test_turning_tracking_on_and_off_is_logged_with_who_and_where(client: TestClient, store: Store, caplog):
    # given
    caplog.set_level('INFO', logger='skopax')

    # when
    client.post(TRACKING, json={'on': True, 'frames': 2, 'minutes': 10}, headers=AUTH)
    client.post(TRACKING, json={'on': False}, headers=AUTH)

    # then
    lines = [r.getMessage() for r in caplog.records if 'memory tracking' in r.getMessage()]
    assert len(lines) == 2 and 'turned on' in lines[0] and 'turned off' in lines[1]
    assert all(memory.host() in line for line in lines)
    kept = [(a['who'], a['text']) for a in store.activity.find({}) if 'allocation tracking' in a['text']]
    assert len(kept) == 2 and all(who == 'bootstrap' or who for who, _ in kept) and all(memory.host() in text for _, text in kept)


def test_start_and_stop_that_cannot_get_their_turn_answer_429(client: TestClient, monkeypatch):
    # given
    monkeypatch.setattr(memory, 'WAIT_SECONDS', 0.05)
    memory.TRACKER.work.acquire()

    try:
        # when
        started = client.post(TRACKING, json={'on': True}, headers=AUTH)
        stopped = client.post(TRACKING, json={'on': False}, headers=AUTH)
    finally:
        memory.TRACKER.work.release()

    # then
    assert started.status_code == 429 and stopped.status_code == 429 and started.headers['Retry-After'] == '5'
    assert not tracemalloc.is_tracing()


def test_a_repeated_on_moves_the_deadline_and_writes_no_second_audit_line(client: TestClient, store: Store, caplog):
    # given
    caplog.set_level('INFO', logger='skopax')
    first = client.post(TRACKING, json={'on': True, 'minutes': 5}, headers=AUTH).json()

    # when
    again = client.post(TRACKING, json={'on': True, 'minutes': 60, 'frames': 3}, headers=AUTH).json()

    # then
    lines = [r.getMessage() for r in caplog.records if 'memory tracking' in r.getMessage()]
    kept = [a for a in store.activity.find({}) if 'allocation tracking' in a['text']]
    assert len(lines) == 1 and len(kept) == 1
    assert again['autoStopAt'] > first['autoStopAt'] and again['frames'] == 1


def test_a_long_type_name_is_cut(client: TestClient):
    # given
    made = type('T' * 300, (), {})
    kept = [made() for _ in range(300000)]

    # when
    types = client.get(MEMORY, headers=AUTH).json()['gc']['types']

    # then
    assert all(len(t['type']) <= memory.TYPE_LIMIT for t in types) and any(t['type'].endswith('T' * 20) for t in types) and len(kept) == 300000


def test_a_read_with_tracking_on_is_cached_for_a_few_seconds_and_a_change_clears_it(client: TestClient, monkeypatch):
    # given
    client.post(TRACKING, json={'on': True, 'frames': 1, 'minutes': 10}, headers=AUTH)
    taken = []
    real = tracemalloc.take_snapshot
    monkeypatch.setattr(tracemalloc, 'take_snapshot', lambda: taken.append(1) or real())
    now = [1000.0]
    monkeypatch.setattr(memory, 'monotonic', lambda: now[0])

    # when
    first = client.get(MEMORY, headers=AUTH)
    second = client.get(MEMORY, headers=AUTH)
    now[0] += memory.REPORT_KEPT_S + 1
    third = client.get(MEMORY, headers=AUTH)
    client.post(TRACKING, json={'baseline': True}, headers=AUTH)
    fourth = client.get(MEMORY, headers=AUTH)

    # then
    assert (first.status_code, second.status_code, third.status_code, fourth.status_code) == (200, 200, 200, 200)
    assert second.json() == first.json() and len(taken) == 4


def test_only_two_requests_wait_for_the_memory_lock_and_the_rest_answer_429_at_once(client: TestClient, monkeypatch):
    # given
    monkeypatch.setattr(memory, 'WAIT_SECONDS', 3.0)
    memory.TRACKER.work.acquire()
    codes = []

    def post():
        codes.append(client.post(TRACKING, json={'on': False}, headers=AUTH).status_code)

    waiting = [threading.Thread(target=post) for _ in range(2)]

    try:
        for t in waiting:
            t.start()
        assert wait_until(lambda: memory.TRACKER.waiting == 2)

        # when
        began = time.monotonic()
        third = client.post(TRACKING, json={'on': False}, headers=AUTH)
        quick = time.monotonic() - began
    finally:
        memory.TRACKER.work.release()
        for t in waiting:
            t.join()

    # then
    assert third.status_code == 429 and quick < 1.0
    assert codes == [200, 200] and memory.TRACKER.waiting == 0
