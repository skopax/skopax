import dataclasses
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from pymongo.errors import PyMongoError

from skopax import bursts, maintenance, teamnotices
from skopax.app import create_app
from skopax.engine import PassResult, apply, group_bursts, iso, maintenance_candidate
from skopax.store import Store
from tests.conftest import settings
from tests.test_burst_groups import SERVICES, card, st
from tests.test_engine import NOW, item

HOUR = 3600


def notice_doc(root: str = '100.1', start: float = NOW - HOUR, end: float = NOW + HOUR, **over) -> dict:
    base = {'channel': 'C1', 'rootTs': root, 'ts': root, 'permalink': 'https://chat.example.com/archives/C1/p100', 'by': 'bob@example.com', 'summary': 'OS upgrade of the prod nodes', 'startsAt': teamnotices.stamp(start),
            'endsAt': teamnotices.stamp(end), 'scope': [], 'language': 'en', 'maintenance': True, 'explicitWindow': True, 'state': teamnotices.KEPT, 'keptBy': 'alice@example.com', 'createdAt': teamnotices.stamp(NOW - HOUR), 'updatedAt': teamnotices.stamp(NOW - HOUR)}
    return base | over


def alert(name: str) -> dict:
    return item(f'err|{name}', src='prom', sev='crit')


@pytest.fixture
def wired(store: Store):
    store.save_state({'anomalies': [], 'initialized': True}, None)
    with TestClient(create_app(dataclasses.replace(settings()), store)) as c:
        yield c.app.state, store


def run(state, store: Store, found: list[dict], now: float):
    return apply(store, [PassResult('prom', True, 'ok', found, {}, ('prom',))], now, maintenance_windows=state.maintenance_windows)


def test_the_app_gives_no_windows_while_no_notice_is_kept(wired):
    # given
    state, store = wired

    # when
    wins = state.maintenance_windows(NOW)

    # then
    assert wins == []


def test_a_kept_notice_becomes_a_window_with_its_id_times_and_keeper(wired):
    # given
    state, store = wired
    made = store.team_notices.add(notice_doc())

    # when
    wins = state.maintenance_windows(NOW)

    # then
    assert wins == [{'id': made['id'], 'startsAt': dt.datetime.fromtimestamp(NOW - HOUR, dt.timezone.utc).isoformat(), 'endsAt': dt.datetime.fromtimestamp(NOW + HOUR, dt.timezone.utc).isoformat(),
                     'summary': 'OS upgrade of the prod nodes', 'permalink': 'https://chat.example.com/archives/C1/p100', 'by': 'alice@example.com'}]
    assert wins[0]['startsAt'].endswith('+00:00') and maintenance.ID_OK.fullmatch(wins[0]['id']) and maintenance.windows_of(wins, NOW)[0]['by'] == 'alice@example.com'


def test_an_offered_or_a_forgotten_notice_gives_no_window(wired):
    # given
    state, store = wired
    store.team_notices.add(notice_doc('100.1', state=teamnotices.OFFERED))
    gone = store.team_notices.add(notice_doc('100.2'))
    store.team_notices.forget(gone['id'], 'alice@example.com', teamnotices.stamp(NOW))

    # when
    wins = state.maintenance_windows(NOW)

    # then
    assert wins == []


def test_a_notice_that_ended_long_ago_or_starts_far_ahead_is_not_read(wired):
    # given
    state, store = wired
    store.team_notices.add(notice_doc('100.1', NOW - 5 * 86400, NOW - 3 * 86400))
    store.team_notices.add(notice_doc('100.2', NOW + 3 * 86400, NOW + 4 * 86400))

    # when
    wins = state.maintenance_windows(NOW)

    # then
    assert wins == []


def test_a_store_error_is_raised_so_the_open_groups_are_frozen_and_not_released(wired, monkeypatch):
    # given
    state, store = wired
    store.team_notices.add(notice_doc())
    run(state, store, [alert('loan-service')], NOW)
    assert store.anomaly('err|loan-service')['parent'].startswith('maintenance|')

    def broken(*args, **kwargs):
        raise PyMongoError('down')

    monkeypatch.setattr(store.team_notices, 'overlapping', broken)

    # when
    with pytest.raises(PyMongoError):
        state.maintenance_windows(NOW)
    run(state, store, [alert('loan-service')], NOW + 60)

    # then
    parent = next(a for a in store.load()['anomalies'] if maintenance.is_parent(a))
    assert parent.get(maintenance.UNKNOWN) and store.anomaly('err|loan-service')['parent'] == parent['key']


def test_a_kept_notice_groups_the_cards_born_in_its_window_and_forgetting_it_releases_them(wired):
    # given
    state, store = wired
    made = store.team_notices.add(notice_doc())
    found = [alert(n) for n in ('loan-service', 'listing-service', 'deposit-service')]

    # when
    applied = run(state, store, found, NOW)

    # then
    key = maintenance.parent_key(made['id'])
    assert all(store.anomaly(f'err|{n}')['parent'] == key for n in ('loan-service', 'listing-service', 'deposit-service')) and applied.push == []

    # when
    store.team_notices.forget(made['id'], 'alice@example.com', teamnotices.stamp(NOW + 60))
    run(state, store, found, NOW + 120)

    # then
    after = store.load()['anomalies']
    assert all('parent' not in a for a in after) and not any(maintenance.is_parent(a) for a in after)


def test_cards_that_fire_in_a_window_as_a_burst_go_to_the_maintenance_group_and_no_burst_forms(wired):
    # given
    state, store = wired
    made = store.team_notices.add(notice_doc())
    found = [alert(f'{svc}') for svc in SERVICES[:5]]
    for f in found:
        f['cluster'] = 'prod-a'

    # when
    run(state, store, found, NOW)

    # then
    cards = store.load()['anomalies']
    key = maintenance.parent_key(made['id'])
    assert {a['parent'] for a in cards if not maintenance.is_parent(a)} == {key} and not any(a.get('burst') or a.get('burstIn') for a in cards)


def test_a_maintenance_group_card_is_never_pulled_into_a_burst_and_keeps_its_children():
    # given
    w = maintenance.windows_of([{'id': 'n1', 'startsAt': iso(NOW - HOUR), 'endsAt': iso(NOW + HOUR), 'summary': 'OS upgrade', 'by': 'alice@example.com'}], NOW)[0]
    parent = maintenance.parent_card(w, iso(NOW - 600))
    kid = card('orders-service', 1, parent=parent['key'])
    free = [card(svc, i) for i, svc in enumerate(SERVICES[:4])]
    s = st(parent, kid, *free)

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and 'burst' not in parent and 'burstIn' not in parent and kid['parent'] == parent['key']
    assert bursts.free(parent) is False


def test_a_burst_head_is_not_taken_by_a_maintenance_window_and_its_group_stays_whole():
    # given
    head = card('orders-service', 0, burst={'id': 'b1', 'cluster': 'prod-a', 'services': ['orders-service'], 'count': 2})

    # when
    candidate = maintenance_candidate(head, iso(NOW))

    # then
    assert candidate is False


@pytest.mark.parametrize('flags', [{}, {'maintenance': False}, {'explicitWindow': False}, {'maintenance': False, 'explicitWindow': False}, {'maintenance': None}, {'explicitWindow': 'yes'}])
def test_only_a_notice_that_is_planned_work_with_a_stated_start_and_end_becomes_a_window(wired, flags: dict):
    # given
    state, store = wired
    doc = notice_doc()
    for k in ('maintenance', 'explicitWindow'):
        doc.pop(k)
    store.team_notices.add(doc | flags)

    # when
    wins = state.maintenance_windows(NOW)

    # then
    assert wins == []


def test_a_stored_notice_from_before_the_flags_existed_gives_no_window(wired):
    # given
    state, store = wired
    doc = notice_doc()
    del doc['maintenance'], doc['explicitWindow']
    store.team_notices.add(doc)

    # when
    wins = state.maintenance_windows(NOW)

    # then
    assert wins == []
