import dataclasses
import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from skopax import clock, workhours
from skopax.config import load_settings

BERLIN = 'Europe/Berlin'
SATURDAY = dt.datetime(2027, 3, 20, 11, 0, tzinfo=ZoneInfo(BERLIN)).timestamp()
MONDAY = dt.datetime(2027, 3, 22, 9, 0, tzinfo=ZoneInfo(BERLIN)).timestamp()


class Box:
    def __init__(self, settings):
        self.settings = settings

    def __call__(self):
        return self.settings


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def berlin():
    clock.set_zone(BERLIN)


@pytest.fixture
def box():
    return Box(dataclasses.replace(load_settings(env={}), work_hours=True))


def rows(store) -> list[dict]:
    return list(store.held_notices.find({}))


def released_lines(store) -> list[str]:
    return [a['text'] for a in store.list_activity(None, 50) if a['kind'] == workhours.KIND and not a.get('key')]


def test_holding_twice_keeps_one_row_with_the_earlier_due_and_the_newer_payload(store):
    # given
    store.hold_notice('postnow', 'K1', 200.0, {'v': 1})

    # when
    store.hold_notice('postnow', 'K1', 100.0, {'v': 2})
    store.hold_notice('postnow', 'K1', 300.0, {'v': 3})
    store.hold_notice('postnow', 'K1', 50.0, {'v': 4}, part='thread')

    # then
    found = {r['_id']: r for r in rows(store)}
    assert set(found) == {'postnow:K1:', 'postnow:K1:thread'}
    first = found['postnow:K1:']
    assert (first['path'], first['key'], first['part'], first['due'], first['payload']) == ('postnow', 'K1', '', 100.0, {'v': 3})
    assert first['at']


def test_two_claimers_never_get_the_same_row(store):
    # given
    for n in range(3):
        store.hold_notice('postnow', f'K{n}', 100.0 + n)

    # when
    first = store.claim_notices('postnow', 1000.0, 'pod-a', 2)
    second = store.claim_notices('postnow', 1000.0, 'pod-b', 5)
    third = store.claim_notices('postnow', 1000.0, 'pod-a', 5)

    # then
    assert [r['key'] for r in first] == ['K0', 'K1']
    assert [r['key'] for r in second] == ['K2']
    assert third == []
    assert {r['_id'] for r in first}.isdisjoint({r['_id'] for r in second})


def test_only_due_rows_of_the_path_are_claimed_oldest_first(store):
    # given
    store.hold_notice('postnow', 'late', 2000.0)
    store.hold_notice('postnow', 'b', 300.0)
    store.hold_notice('postnow', 'a', 200.0)
    store.hold_notice('echo', 'other', 100.0)

    # when
    taken = store.claim_notices('postnow', 1000.0, 'pod-a', 10)

    # then
    assert [r['key'] for r in taken] == ['a', 'b']


def test_a_stale_claim_is_free_again_after_five_minutes(store):
    # given
    store.hold_notice('postnow', 'K1', 100.0)
    store.claim_notices('postnow', 1000.0, 'pod-a', 10)

    # when
    early = store.claim_notices('postnow', 1299.0, 'pod-b', 10)
    late = store.claim_notices('postnow', 1301.0, 'pod-b', 10)

    # then
    assert early == []
    assert [(r['key'], r['claimedBy']) for r in late] == [('K1', 'pod-b')]


def test_a_dropped_row_is_gone(store):
    # given
    store.hold_notice('postnow', 'K1', 100.0)

    # when
    store.drop_notice('postnow:K1:')

    # then
    assert rows(store) == []


def test_the_job_sends_nothing_while_closed_and_drops_what_was_sent(store, berlin, box):
    # given
    sent = []
    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', lambda row: sent.append(row['key']) or workhours.SENT)
    store.hold_notice('postnow', 'K1', MONDAY, {'v': 1})

    # when
    at_night = held.run_once(SATURDAY)
    kept = rows(store)
    at_work = held.run_once(MONDAY + 60)

    # then
    assert at_night == 0
    assert [(r['key'], r.get('claimedAt')) for r in kept] == [('K1', None)]
    assert (at_work, sent) == (1, ['K1'])
    assert rows(store) == []
    assert released_lines(store) == ['1 notification held outside work hours was sent']


def test_the_job_frees_the_claim_when_send_fails(store, berlin, box):
    # given
    answers = [workhours.LATER, RuntimeError('boom'), workhours.SENT]
    tried = []

    def send(row):
        tried.append(row['key'])
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    held = workhours.Held(store, box, 'pod-a', clock=Clock())
    held.register('postnow', send)
    store.hold_notice('postnow', 'K1', MONDAY)

    # when
    first = held.run_once(MONDAY + 60)
    after_later = rows(store)
    waiting = held.run_once(MONDAY + 120)
    second = held.run_once(MONDAY + 240)
    after_error = rows(store)
    third = held.run_once(MONDAY + 600)

    # then
    assert (first, waiting, second, third) == (0, 0, 0, 1)
    assert [(r.get('claimedAt'), r['fails'], r['retryAt'], r['due']) for r in after_later] == [(None, 1, MONDAY + 60 + 120, MONDAY)]
    assert [(r.get('claimedAt'), r['fails'], r['retryAt']) for r in after_error] == [(None, 2, MONDAY + 240 + 240)]
    assert tried == ['K1', 'K1', 'K1']
    assert rows(store) == []
    assert released_lines(store) == ['1 notification held outside work hours was sent']


def test_the_job_releases_at_most_ten_rows_a_pass_and_says_how_many(store, berlin, box):
    # given
    sent = []
    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', lambda row: sent.append(row['key']) or workhours.SENT)
    for n in range(12):
        store.hold_notice('postnow', f'K{n:02}', MONDAY - n)

    # when
    first = held.run_once(MONDAY + 60)
    second = held.run_once(MONDAY + 120)

    # then
    assert (first, second, workhours.RELEASE_PER_PASS) == (10, 2, 10)
    assert len(set(sent)) == 12
    assert sorted(released_lines(store)) == ['10 notifications held outside work hours were sent', '2 notifications held outside work hours were sent']


def test_turning_it_off_releases_every_held_row_on_the_next_pass(store, berlin, box):
    # given
    sent = []
    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', lambda row: sent.append(row['key']) or workhours.SENT)
    store.hold_notice('postnow', 'K1', MONDAY)
    held.run_once(SATURDAY)

    # when
    box.settings = dataclasses.replace(box.settings, work_hours=False)
    released = held.run_once(SATURDAY + 60)

    # then
    assert (released, sent) == (1, ['K1'])
    assert rows(store) == []


def test_a_zone_change_keeps_the_due_and_waits_for_the_new_morning(store, box):
    # given
    clock.set_zone(BERLIN)
    sent = []
    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', lambda row: sent.append(row['key']) or workhours.SENT)
    store.hold_notice('postnow', 'K1', MONDAY)

    # when
    clock.set_zone('America/New_York')
    early = held.run_once(MONDAY + 60)
    later = held.run_once(dt.datetime(2027, 3, 22, 9, 1, tzinfo=ZoneInfo('America/New_York')).timestamp())

    # then
    assert (early, later, sent) == (0, 1, ['K1'])


def test_the_held_line_is_written_once_per_card_per_hold(store, berlin):
    # given
    until = MONDAY

    # when
    workhours.note_held(store, 'K1', until)
    workhours.note_held(store, 'K1', until)
    workhours.note_held(store, 'K2', until)
    workhours.note_held(store, 'K1', until + 86400)

    # then
    lines = store.card_activity('K1', 10)
    assert sorted(a['text'] for a in lines) == ['Held until Mon 22 Mar 09:00 CET (outside work hours)', 'Held until Tue 23 Mar 09:00 CET (outside work hours)']
    assert {a['kind'] for a in lines} == {workhours.KIND}
    assert len(store.card_activity('K2', 10)) == 1


def test_rows_that_keep_failing_do_not_block_the_rest_of_their_path(store, berlin, box):
    # given
    sent = []
    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', lambda row: workhours.LATER if row['key'].startswith('bad') else sent.append(row['key']) or workhours.SENT)
    for n in range(10):
        store.hold_notice('postnow', f'bad{n}', MONDAY - 100 + n)
    store.hold_notice('postnow', 'good', MONDAY)

    # when
    first = held.run_once(MONDAY + 60)
    second = held.run_once(MONDAY + 120)

    # then
    assert (first, second, sent) == (0, 1, ['good'])
    assert len(rows(store)) == 10


def test_the_backoff_grows_and_stops_at_an_hour(store, berlin, box):
    # given
    held = workhours.Held(store, box, 'pod-a', clock=Clock())
    held.register('postnow', lambda row: workhours.LATER)
    store.hold_notice('postnow', 'K1', MONDAY)
    seen = []

    # when
    at = MONDAY
    for _ in range(7):
        held.run_once(at)
        row = rows(store)[0]
        seen.append(row['retryAt'] - at)
        at = row['retryAt']

    # then
    assert seen == [120, 240, 480, 960, 1920, 3600, 3600]


def test_a_gone_row_is_dropped_without_counting_as_sent(store, berlin, box):
    # given
    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', lambda row: workhours.GONE)
    store.hold_notice('postnow', 'K1', MONDAY)

    # when
    released = held.run_once(MONDAY + 60)

    # then
    assert released == 0
    assert rows(store) == []
    assert released_lines(store) == []


def test_a_hold_landing_between_claim_and_drop_survives_and_goes_on_the_next_pass(store, berlin, box):
    # given
    payloads = []

    def send(row):
        payloads.append(row['payload'])
        if len(payloads) == 1:
            store.hold_notice('postnow', 'K1', MONDAY + 30, {'v': 2})
        return workhours.SENT

    held = workhours.Held(store, box, 'pod-a')
    held.register('postnow', send)
    store.hold_notice('postnow', 'K1', MONDAY, {'v': 1})

    # when
    first = held.run_once(MONDAY + 60)
    kept = rows(store)
    second = held.run_once(MONDAY + 120)

    # then
    assert (first, second) == (1, 1)
    assert [(r['payload'], r.get('claimedAt'), r.get('fails'), r['retryAt']) for r in kept] == [({'v': 2}, None, None, MONDAY + 60 + workhours.PASS_S / 2)]
    assert payloads == [{'v': 1}, {'v': 2}]
    assert rows(store) == []


def test_a_second_claimer_cannot_take_a_row_whose_owner_is_still_sending(store, berlin, box):
    # given
    clock_now = Clock()
    taken_by_b = []
    held = workhours.Held(store, box, 'pod-a', clock=clock_now)

    def send(row):
        clock_now.t += 40
        if row['key'] == 'K09':
            taken_by_b.extend(r['key'] for r in store.claim_notices('postnow', MONDAY + 60 + clock_now.t, 'pod-b', 10))
        return workhours.SENT

    held.register('postnow', send)
    for n in range(10):
        store.hold_notice('postnow', f'K{n:02}', MONDAY - 100 + n)

    # when
    released = held.run_once(MONDAY + 60)

    # then
    assert clock_now.t == 400
    assert released == 10
    assert taken_by_b == []
    assert rows(store) == []


def test_the_job_stops_at_the_end_of_work_hours_inside_a_pass(store, berlin, box):
    # given
    clock_now = Clock()
    sent = []
    held = workhours.Held(store, box, 'pod-a', clock=clock_now)

    def send(row):
        sent.append(row['key'])
        clock_now.t += 20
        return workhours.SENT

    held.register('postnow', send)
    for n in range(3):
        store.hold_notice('postnow', f'K{n}', MONDAY + n)
    evening = dt.datetime(2027, 3, 22, 17, 59, 30, tzinfo=ZoneInfo(BERLIN)).timestamp()

    # when
    released = held.run_once(evening)

    # then
    assert (released, sent) == (2, ['K0', 'K1'])
    assert [r['key'] for r in rows(store)] == ['K2']
    assert [r.get('claimedAt') for r in rows(store)] == [None]


def test_a_conditional_drop_keeps_a_row_changed_since_the_claim(store):
    # given
    store.hold_notice('postnow', 'K1', 100.0, {'v': 1})
    claimed = store.claim_notices('postnow', 1000.0, 'pod-a', 1)[0]
    store.hold_notice('postnow', 'K1', 100.0, {'v': 2})

    # when
    stale = store.drop_notice(claimed['_id'], by='pod-a', rev=claimed['rev'])
    other = store.drop_notice(claimed['_id'], by='pod-b', rev=claimed['rev'] + 1)
    fresh = store.drop_notice(claimed['_id'], by='pod-a', rev=claimed['rev'] + 1)

    # then
    assert (stale, other, fresh) == (False, False, True)
    assert rows(store) == []


def test_the_job_is_not_listed_while_the_setting_is_off_and_nothing_is_held(store, box):
    # given
    box.settings = dataclasses.replace(box.settings, work_hours=False)
    held = workhours.Held(store, box, 'pod-a', clock=Clock())
    held.register('postnow', lambda row: workhours.SENT)

    # when
    listed = held.enabled()

    # then
    assert listed is False


def test_the_job_is_listed_while_the_setting_is_on(store, box):
    # given
    held = workhours.Held(store, box, 'pod-a', clock=Clock())
    held.register('postnow', lambda row: workhours.SENT)

    # when
    listed = held.enabled()

    # then
    assert listed is True


def test_the_job_is_not_listed_without_a_registered_path(store, box):
    # given
    held = workhours.Held(store, box, 'pod-a', clock=Clock())

    # when
    listed = held.enabled()

    # then
    assert listed is False


def test_the_job_stays_listed_with_the_setting_off_until_the_held_row_is_sent(store, berlin, box):
    # given
    sent = []
    ticks = Clock()
    held = workhours.Held(store, box, 'pod-a', clock=ticks)
    held.register('postnow', lambda row: sent.append(row['key']) or workhours.SENT)
    store.hold_notice('postnow', 'K1', MONDAY)
    box.settings = dataclasses.replace(box.settings, work_hours=False)

    # when
    before = held.enabled()
    held.run_once(SATURDAY)
    cached = held.enabled()
    ticks.t += workhours.PASS_S
    after = held.enabled()

    # then
    assert (before, cached, after) == (True, True, False)
    assert sent == ['K1']


def test_the_off_check_reads_the_store_at_most_once_a_pass(store, box):
    # given
    reads = []
    ticks = Clock()
    box.settings = dataclasses.replace(box.settings, work_hours=False)
    held = workhours.Held(store, box, 'pod-a', clock=ticks)
    held.register('postnow', lambda row: workhours.SENT)
    real = store.has_notices

    def counted():
        reads.append(ticks.t)
        return real()

    store.has_notices = counted

    # when
    for _ in range(5):
        held.enabled()
    ticks.t += workhours.PASS_S - 1
    held.enabled()
    ticks.t += 1
    held.enabled()

    # then
    assert reads == [0.0, workhours.PASS_S]


def test_a_store_error_in_the_off_check_lists_the_job(store, box):
    # given
    box.settings = dataclasses.replace(box.settings, work_hours=False)
    held = workhours.Held(store, box, 'pod-a', clock=Clock())
    held.register('postnow', lambda row: workhours.SENT)

    def down():
        raise RuntimeError('down')

    store.has_notices = down

    # when
    listed = held.enabled()

    # then
    assert listed is True
