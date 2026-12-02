import dataclasses

import pytest
from fastapi.testclient import TestClient

from skopax import actions as page_actions, history, information, maintenance, messages, selfreview, summary
from skopax.app import create_app
from skopax.actors import SYSTEM
from skopax.autoassign import open_and_free
from skopax.autosend import AutoSend, Fallback, PostNow
from skopax.engine import PassResult, apply, iso
from skopax.investigator import select
from skopax.store import BACK_AT, Store
from tests.conftest import settings
from tests.test_engine import NOW, item

HOUR = 3600
START = NOW - HOUR
END = NOW + HOUR
AFTER = END + 31 * 60


def notice(id='n1', start=START, end=END, **over) -> dict:
    base = {'id': id, 'startsAt': iso(start), 'endsAt': iso(end), 'summary': 'OS upgrade of the prod nodes', 'permalink': 'https://chat.example.com/archives/C1/p100', 'by': 'alice@example.com'}
    return base | over


def alert(name: str, sev: str = 'crit', **over) -> dict:
    return item(f'err|{name}', src='prom', sev=sev, **over)


def run(store: Store, found: list[dict], now: float, windows=None, **extra):
    given = [] if windows is None else windows
    return apply(store, [PassResult('prom', True, 'ok', found, {}, ('prom',))], now, maintenance_windows=lambda at: given, **extra)


@pytest.fixture
def ready(store: Store) -> Store:
    store.save_state({'anomalies': [], 'initialized': True}, None)
    return store


def card(store: Store, key: str) -> dict:
    return next(a for a in store.load()['anomalies'] if a['key'] == key)


def keys(store: Store) -> set[str]:
    return {a['key'] for a in store.load()['anomalies']}


NAMES = ('loan-service', 'listing-service', 'deposit-service')


def test_cards_born_inside_a_window_join_one_group_by_time_and_not_by_name(ready: Store):
    # given
    found = [alert(n) for n in NAMES]

    # when
    applied = run(ready, found, NOW, [notice()])

    # then
    parent = card(ready, 'maintenance|n1')
    kids = [card(ready, f'err|{n}') for n in NAMES]
    assert all(k['parent'] == 'maintenance|n1' for k in kids)
    assert parent['sev'] == 'info' and parent['src'] == maintenance.SRC and parent['status'] == 'open'
    assert 'OS upgrade of the prod nodes' in parent['label'] and parent['maintenance']['permalink'] == 'https://chat.example.com/archives/C1/p100'
    assert applied.push == [] and all(k['sev'] == 'crit' for k in kids)


def test_the_group_counts_its_children_and_the_cleared_ones(ready: Store):
    # given
    run(ready, [alert(n) for n in NAMES], NOW, [notice()])

    # when
    run(ready, [alert(NAMES[0])], NOW + 60, [notice()])

    # then
    assert card(ready, 'maintenance|n1')['what'] == 'OS upgrade of the prod nodes (3 grouped, 2 stopped, 1 still firing)'


def test_a_card_born_before_the_window_is_not_pulled_in(ready: Store):
    # given
    early = notice(start=NOW + 600, end=NOW + HOUR)

    # when
    run(ready, [alert('loan-service')], NOW, [early])

    # then
    assert 'parent' not in card(ready, 'err|loan-service') and 'maintenance|n1' not in keys(ready)


def test_a_card_that_fires_after_the_window_and_thirty_minutes_is_not_pulled_in(ready: Store):
    # given
    run(ready, [], NOW, [notice()])

    # when
    run(ready, [alert('loan-service')], END + 31 * 60, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_a_card_that_fires_within_thirty_minutes_after_the_end_still_joins(ready: Store):
    # when
    run(ready, [alert('loan-service')], END + 29 * 60, [notice()])

    # then
    assert card(ready, 'err|loan-service')['parent'] == 'maintenance|n1'


def test_the_window_is_cut_at_twelve_hours_whatever_the_notice_says(ready: Store):
    # given
    long = notice(start=NOW - 13 * HOUR, end=NOW + 40 * HOUR)

    # when
    run(ready, [alert('loan-service')], NOW, [long])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_a_card_inside_the_twelve_hours_of_a_longer_notice_joins(ready: Store):
    # given
    long = notice(start=NOW - 5 * HOUR, end=NOW + 40 * HOUR)

    # when
    run(ready, [alert('loan-service')], NOW, [long])

    # then
    assert card(ready, 'err|loan-service')['parent'] == 'maintenance|n1'


@pytest.mark.parametrize('bad', [
    {'startsAt': None}, {'endsAt': None}, {'startsAt': 'soon'}, {'endsAt': 'never'}, {'startsAt': iso(END), 'endsAt': iso(START)}, {'startsAt': 'inf', 'endsAt': 'inf'},
    {'startsAt': 12345}, {'endsAt': iso(START)}, {'id': ''}, {'id': 'a b|c'}, {'id': 'x' * 80}, {'startsAt': '2026-11-10T10:00:00', 'endsAt': '2026-11-10T11:00:00'}])
def test_a_window_with_bad_times_or_a_bad_id_is_dropped(bad: dict):
    # when
    kept = maintenance.windows_of([notice(**bad)], NOW)

    # then
    assert kept == []


def test_garbage_in_the_window_list_is_dropped_without_failing():
    # when
    kept = maintenance.windows_of([None, 'x', 5, {}, notice()], NOW)

    # then
    assert [w['id'] for w in kept] == ['n1']


def test_only_web_links_are_kept_as_the_permalink():
    # when
    kept = maintenance.windows_of([notice(permalink='javascript:alert(1)'), notice(id='n2', permalink='https://chat.example.com/p/1')], NOW)

    # then
    assert kept[0]['permalink'] == '' and kept[1]['permalink'] == 'https://chat.example.com/p/1'


def test_the_summary_is_flattened_and_cut():
    # when
    kept = maintenance.windows_of([notice(summary='line one\nline  two ' + 'x' * 500)], NOW)

    # then
    assert '\n' not in kept[0]['summary'] and len(kept[0]['summary']) <= maintenance.SUMMARY_MAX


def test_no_windows_leaves_everything_as_it_was(ready: Store):
    # when
    run(ready, [alert(n) for n in NAMES], NOW)

    # then
    assert all('parent' not in card(ready, f'err|{n}') for n in NAMES) and not any(k.startswith('maintenance|') for k in keys(ready))


def test_apply_without_the_argument_does_not_group(ready: Store):
    # when
    apply(ready, [PassResult('prom', True, 'ok', [alert('loan-service')], {}, ('prom',))], NOW)

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_a_muted_card_is_not_grouped(ready: Store):
    # given
    ready.save_state({'anomalies': [], 'initialized': True, 'muted': [{'pattern': 'err|loan-service', 'until': None, 'reason': 'known noise', 'kind': 'known', 'at': iso(NOW - 9 * HOUR)}]}, None)

    # when
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def stored_alert(name: str, **over) -> dict:
    first = over.pop('firstSeen', iso(NOW - 600))
    return {**alert(name), 'firstSeen': first, 'lastSeen': iso(NOW - 60), 'peak': 1, 'status': 'open', 'pushedAt': first, 'pushedSev': 'crit', 'pushedPeak': 1, 'note': None, **over}


def unpaged(name: str, **over) -> dict:
    return stored_alert(name, pushedAt=None, pushedSev=None, pushedPeak=None, **over)


@pytest.mark.parametrize('extra', [
    {'triage': 'progress', 'ticket': 'OPS-123', 'triagedBy': 'alice@example.com'},
    {'owner': 'alice@example.com'},
    {'assigned': {'email': 'alice@example.com', 'at': '2026-11-10T10:00:00Z'}},
    {'ticket': 'OPS-123'},
    {'triage': 'handled', 'triagedBy': 'alice@example.com'},
    {'slackPost': {'channel': 'C1', 'ts': '1.1', 'at': '2026-11-10T10:00:00Z'}},
    {'slackDraft': {'text': 'x', 'at': '2026-11-10T10:00:00Z', 'by': 'Claude'}},
    {'parent': 'err|deposit-service'}])
def test_a_card_a_person_touched_or_that_was_posted_is_not_grouped(ready: Store, extra: dict):
    # given
    posted = 'slackPost' in extra
    mine = unpaged('loan-service', firstSeen=iso(NOW - 600), **({'slackPost': {'channel': 'C1', 'ts': '1.1', 'at': iso(NOW - 300)}} if posted else extra))
    ready.save_state({'anomalies': [mine, stored_alert('deposit-service', firstSeen=iso(NOW - 7 * HOUR))], 'initialized': True}, None)

    # when
    run(ready, [alert('loan-service'), alert('deposit-service')], NOW, [notice()])

    # then
    assert card(ready, 'err|loan-service').get('parent') == extra.get('parent')


def test_an_information_item_is_not_grouped(ready: Store):
    # when
    run(ready, [alert('loan-service', sev='info')], NOW, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_a_card_that_stays_firing_from_before_the_window_is_not_pulled_in(ready: Store):
    # given
    ready.save_state({'anomalies': [stored_alert('loan-service', firstSeen=iso(START - 5 * HOUR))], 'initialized': True}, None)

    # when
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def cleared_before(name: str, **over) -> dict:
    return stored_alert(name, firstSeen=iso(START - 5 * HOUR), status='cleared', clearedAt=iso(START - 4 * HOUR), **over)


def test_an_unresolved_card_born_before_the_window_that_flaps_inside_it_is_not_pulled_in_and_stays_out(ready: Store):
    # given
    ready.save_state({'anomalies': [cleared_before('loan-service')], 'initialized': True}, None)

    # when
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [alert('loan-service')], NOW + 60, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_a_resolved_card_that_comes_back_inside_the_window_is_a_new_occurrence_and_joins(ready: Store):
    # given
    done = cleared_before('loan-service', triage='handled', triagedBy='alice@example.com', triagedAt=iso(START - 3 * HOUR),
                          resolution={'kind': 'fixed', 'by': 'alice@example.com', 'via': 'page', 'at': iso(START - 3 * HOUR)})
    ready.save_state({'anomalies': [done], 'initialized': True}, None)

    # when
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    kid = card(ready, 'err|loan-service')
    assert kid[BACK_AT] == kid['firstSeen'] and kid['parent'] == 'maintenance|n1'


def test_a_child_that_clears_and_fires_again_inside_the_window_rejoins_the_group(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])

    # when
    run(ready, [alert('loan-service')], NOW + 120, [notice()])

    # then
    assert card(ready, 'err|loan-service')['parent'] == 'maintenance|n1' and card(ready, 'err|loan-service')['status'] == 'open'


def test_a_child_that_was_taken_out_by_hand_does_not_come_back_in(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    state = ready.load()
    next(a for a in state['anomalies'] if a['key'] == 'err|loan-service').pop('parent')
    ready.save_state(state, state['rev'])

    # when
    run(ready, [alert('loan-service')], NOW + 60, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_grouped_children_are_never_picked_posted_or_paged(ready: Store):
    # given
    run(ready, [alert(n) for n in NAMES], NOW, [notice()])

    # when
    later = run(ready, [alert(n, now=50) for n in NAMES], NOW + 60, [notice()])
    state = ready.load()
    picked = select.eligible(state, 'live', [], NOW + 60, 10)
    post = PostNow(ready, lambda key: None, lambda: 'warn').due([a for a in state['anomalies'] if a['key'].startswith('err|')], state['anomalies'], NOW + 60)
    fallback = Fallback(ready, 1, lambda: None, on=lambda: True).due(state, [], NOW + 600)

    # then
    assert picked == [] and post == [] and fallback == [] and later.push == []


def test_the_group_does_not_count_in_the_summary_the_service_health_or_the_self_review(ready: Store):
    # given
    run(ready, [], NOW, [notice()])

    # when
    run(ready, [alert('loan-service')], NOW + 60, [notice()])

    # then
    state = ready.load()
    parent = card(ready, 'maintenance|n1')
    assert summary.health_card(parent) is False and parent['sev'] == 'info'
    assert 'OS upgrade' not in str(state['summary'])
    assert selfreview.state_facts(state['anomalies'], '')['open'] == {}


def test_when_the_window_ends_cleared_children_close_as_planned_maintenance_and_the_group_goes(ready: Store):
    # given
    run(ready, [alert(n) for n in NAMES], NOW, [notice()])
    run(ready, [alert(NAMES[0])], NOW + 60, [notice()])

    # when
    run(ready, [alert(NAMES[0])], AFTER, [notice()])

    # then
    closed = [card(ready, f'err|{n}') for n in NAMES[1:]]
    for kid in closed:
        assert kid['triage'] == 'handled' and kid['resolution']['kind'] == 'maintenance' and kid['resolution']['by'] == SYSTEM and 'parent' not in kid
        assert history.resolution_of(kid)['kind'] == 'maintenance' and history.outcome(kid, 'handled') == 'maintenance'
    assert 'maintenance|n1' not in keys(ready)


def test_children_still_firing_at_the_end_are_released_and_reach_the_investigator_with_a_fresh_stamp(ready: Store):
    # given
    run(ready, [alert(n) for n in NAMES], NOW, [notice()])
    run(ready, [alert(n) for n in NAMES], NOW + HOUR, [notice()])
    stale = select.eligible(ready.load(), 'live', [], AFTER, 10)

    # when
    run(ready, [alert(n) for n in NAMES], AFTER, [notice()])
    later = run(ready, [alert(n) for n in NAMES], AFTER + 60, [notice()])

    # then
    picked = {a['key'] for a in select.eligible(ready.load(), 'live', [], AFTER + 120, 10)}
    assert stale == [] and picked == {f'err|{n}' for n in NAMES}
    assert all('parent' not in card(ready, f'err|{n}') and card(ready, f'err|{n}').get('triage') is None for n in NAMES)
    assert {a['key'] for a in later.push} == {f'err|{n}' for n in NAMES}
    assert 'maintenance|n1' not in keys(ready)


def test_a_released_child_does_not_join_again(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [alert('loan-service')], AFTER, [notice()])

    # when
    run(ready, [alert('loan-service')], AFTER + 60, [notice(end=AFTER + 7200)])

    # then
    assert 'parent' not in card(ready, 'err|loan-service')


def test_a_cleared_child_a_person_took_is_left_alone_when_the_window_ends(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])
    state = ready.load()
    mine = next(a for a in state['anomalies'] if a['key'] == 'err|loan-service')
    mine.update(triage='progress', ticket='OPS-123', triagedBy='alice@example.com')
    ready.save_state(state, state['rev'])

    # when
    run(ready, [], AFTER, [notice()])

    # then
    kid = card(ready, 'err|loan-service')
    assert kid['triage'] == 'progress' and 'parent' not in kid and not kid.get('resolution')


def test_a_forgotten_notice_releases_every_child_at_once_and_closes_nothing(ready: Store):
    # given
    run(ready, [alert(n) for n in NAMES], NOW, [notice()])
    run(ready, [alert(NAMES[0])], NOW + 60, [notice()])

    # when
    run(ready, [alert(NAMES[0])], NOW + 120, [])

    # then
    firing, stopped = card(ready, f'err|{NAMES[0]}'), card(ready, f'err|{NAMES[1]}')
    assert 'parent' not in firing and 'parent' not in stopped and stopped.get('triage') is None and not stopped.get('resolution')
    assert 'maintenance|n1' not in keys(ready)


def test_a_notice_that_turns_invalid_while_the_group_is_open_releases_it(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])

    # when
    run(ready, [alert('loan-service')], NOW + 60, [notice(endsAt='garbage')])

    # then
    assert 'parent' not in card(ready, 'err|loan-service') and 'maintenance|n1' not in keys(ready)


def test_a_forgotten_firing_child_pages_again_on_the_next_pass(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [alert('loan-service')], NOW + 60, [])

    # when
    later = run(ready, [alert('loan-service')], NOW + 120, [])

    # then
    assert [a['key'] for a in later.push] == ['err|loan-service']


def test_a_later_pass_does_not_close_an_ended_group_again(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])
    run(ready, [], AFTER, [notice()])
    before = [a['text'] for a in ready.list_activity(None, 100) if maintenance.KIND in a['text'].lower()]

    # when
    run(ready, [], AFTER + 60, [notice()])

    # then
    after = [a['text'] for a in ready.list_activity(None, 100) if maintenance.KIND in a['text'].lower()]
    assert before and after == before and 'maintenance|n1' not in keys(ready)


def test_two_passes_at_the_same_moment_close_the_group_only_once(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])

    # when
    run(ready, [], AFTER, [notice()])
    run(ready, [], AFTER, [notice()])

    # then
    assert card(ready, 'err|loan-service')['resolution']['kind'] == 'maintenance'
    ends = [e for e in ready.load()['history'] if e['key'] == 'maintenance|n1' and e['ev'] == 'cleared']
    assert len(ends) == 1


def test_the_end_of_a_group_leaves_one_line_in_the_activity_log_not_one_per_card(ready: Store):
    # given
    run(ready, [alert(n) for n in NAMES], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])

    # when
    run(ready, [], AFTER, [notice()])

    # then
    lines = [a['text'] for a in ready.list_activity(None, 100) if maintenance.KIND in a['text'].lower() and 'closed' in a['text'].lower()]
    assert len(lines) == 1 and '3' in lines[0]


def test_people_cannot_pick_planned_maintenance_as_a_resolution_but_it_reads_back():
    # when
    refused = history.resolve_problem('maintenance', None)
    text = history.kind_text({'kind': 'maintenance', 'by': SYSTEM, 'via': SYSTEM, 'ref': 'OS upgrade'})

    # then
    assert refused is not None and 'maintenance' not in history.RESOLVE_KINDS
    assert text == 'Planned maintenance (OS upgrade)'


def test_the_closed_cards_filter_knows_the_maintenance_outcome():
    # then
    assert 'maintenance' in history.OUTCOME_TEXT


def test_the_group_card_never_enters_the_card_history(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])

    # when
    run(ready, [], AFTER, [notice()])

    # then
    assert ready.card_history.find_one({'key': 'maintenance|n1'}) is None
    assert ready.card_history.find_one({'key': 'err|loan-service'}) is not None


def test_the_group_card_counts_as_a_card_so_its_members_stay_merged(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])

    # when
    state = ready.load()
    by_key = {a['key']: a for a in state['anomalies']}

    # then
    assert select.merged(by_key['err|loan-service'], by_key) is True
    assert information.is_card(by_key['maintenance|n1']) is True
    assert information.page_state(state, NOW)['anomalies'] and any(a.get('parent') == 'maintenance|n1' for a in information.page_state(state, NOW)['anomalies'])


def broken(at):
    raise RuntimeError('down')


def down(store: Store, found: list[dict], now: float):
    return apply(store, [PassResult('prom', True, 'ok', found, {}, ('prom',))], now, maintenance_windows=broken)


def test_a_windows_source_that_fails_freezes_the_open_group_instead_of_releasing_it(ready: Store):
    # given
    short = notice(end=NOW + 600)
    run(ready, [alert('loan-service')], NOW, [short])
    over = NOW + 40 * 60 + 5

    # when
    down(ready, [alert('loan-service'), alert('listing-service')], over)
    down(ready, [alert('loan-service'), alert('listing-service')], over + 600)

    # then
    assert card(ready, 'err|loan-service')['parent'] == 'maintenance|n1' and 'maintenance|n1' in keys(ready)
    assert 'parent' not in card(ready, 'err|listing-service') and card(ready, 'maintenance|n1')['unknownSince'] == iso(over)
    assert not card(ready, 'err|loan-service').get('resolution')


def test_a_group_frozen_by_a_failing_source_is_released_after_fifteen_minutes(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    down(ready, [alert('loan-service')], NOW + 60)

    # when
    down(ready, [alert('loan-service')], NOW + 60 + 14 * 60)
    still = 'maintenance|n1' in keys(ready)
    down(ready, [alert('loan-service')], NOW + 60 + 16 * 60)

    # then
    assert still and 'parent' not in card(ready, 'err|loan-service') and 'maintenance|n1' not in keys(ready)


def test_a_source_that_recovers_clears_the_freeze_and_the_group_works_as_before(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    down(ready, [alert('loan-service')], NOW + 60)
    run(ready, [alert('loan-service')], NOW + 120, [notice()])
    run(ready, [], NOW + 180, [notice()])

    # when
    run(ready, [], AFTER, [notice()])

    # then
    assert 'unknownSince' not in card(ready, 'maintenance|n1') if 'maintenance|n1' in keys(ready) else True
    assert card(ready, 'err|loan-service')['resolution']['kind'] == 'maintenance' and 'maintenance|n1' not in keys(ready)


def test_the_freeze_clock_restarts_after_a_recovery(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    down(ready, [alert('loan-service')], NOW + 60)
    run(ready, [alert('loan-service')], NOW + 120, [notice()])

    # when
    down(ready, [alert('loan-service')], NOW + 20 * 60)

    # then
    assert card(ready, 'maintenance|n1')['unknownSince'] == iso(NOW + 20 * 60) and 'parent' in card(ready, 'err|loan-service')


def test_a_notice_with_a_longer_end_than_twelve_hours_closes_at_the_cap(ready: Store):
    # given
    long = notice(start=NOW - HOUR, end=NOW + 40 * HOUR)
    run(ready, [alert('loan-service')], NOW, [long])
    run(ready, [], NOW + 60, [long])

    # when
    run(ready, [], NOW - HOUR + 12 * HOUR + 31 * 60, [long])

    # then
    assert card(ready, 'err|loan-service')['resolution']['kind'] == 'maintenance' and 'maintenance|n1' not in keys(ready)


def test_the_group_card_links_the_notice_and_the_links_hook_leaves_it_alone(ready: Store):
    # when
    apply(ready, [PassResult('prom', True, 'ok', [alert('loan-service')], {}, ('prom',))], NOW, lambda a: [{'label': 'Other', 'url': 'https://example.com/x'}], maintenance_windows=lambda at: [notice()])

    # then
    assert card(ready, 'maintenance|n1')['links'] == [{'label': maintenance.LINK_LABEL, 'url': 'https://chat.example.com/archives/C1/p100'}]
    assert card(ready, 'err|loan-service')['links'] == [{'label': 'Other', 'url': 'https://example.com/x'}]


def test_a_notice_without_a_safe_link_gives_the_group_card_no_link(ready: Store):
    # when
    run(ready, [alert('loan-service')], NOW, [notice(permalink='javascript:alert(1)')])

    # then
    assert card(ready, 'maintenance|n1')['links'] == []


def test_grouped_children_are_not_auto_sent_or_auto_assigned_or_remembered_as_open(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    kid = card(ready, 'err|loan-service')

    # when
    sendable = AutoSend(ready, lambda key: None, lambda report_id: None, on=lambda: True, ready=lambda: True).live(kid)

    # then
    assert sendable is False and open_and_free(kid) is False


def test_a_child_closed_at_the_end_is_recorded_in_the_card_history_as_planned_maintenance(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])

    # when
    run(ready, [], AFTER, [notice()])

    # then
    recorded = ready.card_history.find_one({'key': 'err|loan-service'})
    assert recorded['outcome'] == 'maintenance' and recorded['resolution']['kind'] == 'maintenance'


LONG = notice(start=NOW - HOUR, end=NOW + 10 * HOUR)


def test_a_child_that_keeps_firing_for_more_than_two_hours_is_released_with_a_history_line(ready: Store):
    # given
    run(ready, [alert('loan-service'), alert('listing-service')], NOW, [LONG])
    run(ready, [alert('loan-service')], NOW + 60, [LONG])

    # when
    run(ready, [alert('loan-service')], NOW + 2 * HOUR + 120, [LONG])
    later = run(ready, [alert('loan-service')], NOW + 2 * HOUR + 180, [LONG])

    # then
    assert 'parent' not in card(ready, 'err|loan-service') and card(ready, 'err|listing-service')['parent'] == 'maintenance|n1'
    assert [a['key'] for a in later.push] == ['err|loan-service']
    lines = [e['text'] for e in ready.load()['history'] if e['key'] == 'err|loan-service' and 'kept firing' in e['text']]
    assert len(lines) == 1
    assert card(ready, 'maintenance|n1')['what'].endswith('(1 grouped, 1 stopped, 0 still firing)')


def test_a_child_that_fires_for_less_than_two_hours_stays_grouped(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [LONG])

    # when
    run(ready, [alert('loan-service')], NOW + 2 * HOUR - 60, [LONG])

    # then
    assert card(ready, 'err|loan-service')['parent'] == 'maintenance|n1'


def test_a_child_whose_severity_rises_after_it_joined_is_released_and_paged_once(ready: Store):
    # given
    run(ready, [alert('loan-service', sev='warn')], NOW, [LONG])

    # when
    rise = run(ready, [alert('loan-service', sev='crit', now=900)], NOW + 60, [LONG])
    later = run(ready, [alert('loan-service', sev='crit', now=900)], NOW + 120, [LONG])

    # then
    assert 'parent' not in card(ready, 'err|loan-service') and [a['key'] for a in rise.push] == ['err|loan-service'] and later.push == []
    assert any('kept firing' in e['text'] for e in ready.load()['history'] if e['key'] == 'err|loan-service')


def test_a_card_that_was_already_paged_before_the_notice_existed_is_not_grouped(ready: Store):
    # given
    ready.save_state({'anomalies': [stored_alert('loan-service', firstSeen=iso(NOW - 600))], 'initialized': True}, None)

    # when
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service') and 'maintenance|n1' not in keys(ready)


def test_old_windows_are_dropped_before_the_cap_and_the_current_one_comes_first():
    # given
    old = [notice(id=f'old{i}', start=NOW - 90 * HOUR - i * HOUR, end=NOW - 80 * HOUR - i * HOUR) for i in range(30)]
    far = notice(id='far', start=NOW + 40 * HOUR, end=NOW + 44 * HOUR)
    soon = notice(id='soon', start=NOW + 5 * HOUR, end=NOW + 8 * HOUR)

    # when
    kept = maintenance.windows_of(old + [far, soon, notice()], NOW)

    # then
    assert [w['id'] for w in kept] == ['n1', 'soon']


def test_a_hundred_windows_are_cut_to_twenty_nearest_first():
    # given
    many = [notice(id=f'w{i:03d}', start=NOW + i * 600, end=NOW + i * 600 + HOUR) for i in range(60)]

    # when
    kept = maintenance.windows_of(many, NOW)

    # then
    assert len(kept) == maintenance.WINDOWS_MAX and kept[0]['id'] == 'w000'


def test_a_stopped_child_with_a_slack_post_or_a_draft_is_released_and_never_closed(ready: Store):
    # given
    run(ready, [alert('loan-service'), alert('listing-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])
    state = ready.load()
    by = {a['key']: a for a in state['anomalies']}
    by['err|loan-service']['slackPost'] = {'channel': 'C1', 'ts': '1.1', 'at': iso(NOW + 30)}
    by['err|listing-service']['slackDraft'] = {'text': 'x', 'at': iso(NOW + 30), 'by': 'Claude'}
    ready.save_state(state, state['rev'])
    before = len(ready.list_activity(None, 100))

    # when
    run(ready, [], AFTER, [notice()])

    # then
    for name in ('loan-service', 'listing-service'):
        kid = card(ready, f'err|{name}')
        assert 'parent' not in kid and not kid.get('triage') and not kid.get('resolution')
    assert [a for a in ready.list_activity(None, 100)[:len(ready.list_activity(None, 100)) - before] if a['kind'] == 'slack'] == []


def test_actions_on_the_group_card_are_refused(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    for kind in ('mute', 'resolve', 'take', 'known', 'ticket', 'assign', 'severity'):
        with pytest.raises(page_actions.Refused):
            page_actions.apply(ready, {'type': kind, 'key': 'maintenance|n1', 'requestedBy': 'alice@example.com'})


def test_the_group_card_takes_no_card_number(ready: Store):
    # when
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    assert not card(ready, 'maintenance|n1').get('num') and card(ready, 'err|loan-service')['num']


def test_a_plugin_card_with_the_same_source_is_not_a_group_card():
    # then
    assert maintenance.is_parent({'key': 'x|y', 'src': 'maintenance'}) is False
    assert maintenance.is_parent({'key': 'maintenance|n1', 'src': 'maintenance'}) is True
    assert information.is_card({'key': 'x|y', 'src': 'maintenance', 'sev': 'info'}) is False


def test_slack_markup_in_a_summary_is_stripped():
    # when
    kept = maintenance.windows_of([notice(summary='Upgrade <!channel> and <@U123> in <#C1|ops> see <https://example.com/x|the plan> <https://example.com/y> done')], NOW)

    # then
    assert kept[0]['summary'] == 'Upgrade and in see done'


def test_the_group_card_text_stays_english_and_the_activity_line_follows_the_language(ready: Store):
    # given
    messages.use_language(lambda: 'de')
    messages.set_catalogs([('de', {k: v for k, v in __import__('json').load(open('skopax/locale/de/messages.json', encoding='utf-8')).items()})])

    # when
    try:
        run(ready, [alert('loan-service')], NOW, [notice()])
        text = card(ready, 'maintenance|n1')['what']
        lines = [a['text'] for a in ready.list_activity(None, 100)]
    finally:
        messages.reset()

    # then
    assert text == 'OS upgrade of the prod nodes (1 grouped, 0 stopped, 1 still firing)'
    assert any('Wartung' in line for line in lines)


class Pod(Store):
    def __init__(self, db):
        super().__init__(db)
        self.other = None

    def load(self) -> dict:
        state = super().load()
        if self.other is not None:
            go, self.other = self.other, None
            go()
        return state


def test_two_pods_racing_on_the_same_revision_close_the_group_once(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])
    run(ready, [], NOW + 60, [notice()])
    first = Pod(ready.db)
    second = Pod(ready.db)
    first.other = lambda: apply(second, [PassResult('prom', True, 'ok', [], {}, ('prom',))], AFTER, maintenance_windows=lambda at: [notice()])

    # when
    apply(first, [PassResult('prom', True, 'ok', [], {}, ('prom',))], AFTER, maintenance_windows=lambda at: [notice()])

    # then
    lines = [a for a in ready.list_activity(None, 100) if a['text'].startswith('planned maintenance') and 'closed' in a['text']]
    ends = [e for e in ready.load()['history'] if e['key'] == 'maintenance|n1' and e['ev'] == 'cleared']
    assert len(lines) == 1 and len(ends) == 1 and card(ready, 'err|loan-service')['resolution']['kind'] == 'maintenance'


@pytest.mark.parametrize('bad', [None, {'id': 'n1'}, 'text', 5])
def test_a_source_result_that_is_not_a_list_counts_as_unknown_and_freezes_the_group(ready: Store, bad):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])

    # when
    apply(ready, [PassResult('prom', True, 'ok', [alert('loan-service')], {}, ('prom',))], NOW + 60, maintenance_windows=lambda at: bad)

    # then
    assert card(ready, 'err|loan-service')['parent'] == 'maintenance|n1' and card(ready, 'maintenance|n1')['unknownSince'] == iso(NOW + 60)


def test_windows_of_gives_none_for_a_result_that_is_not_a_list():
    # then
    assert maintenance.windows_of(None, NOW) is None and maintenance.windows_of({'a': 1}, NOW) is None and maintenance.windows_of([], NOW) == []


def test_a_card_paged_earlier_that_escalates_inside_the_window_is_not_grouped_and_pages(ready: Store):
    # given
    ready.save_state({'anomalies': [stored_alert('loan-service', sev='warn', pushedSev='warn', firstSeen=iso(NOW - 600))], 'initialized': True}, None)

    # when
    later = run(ready, [alert('loan-service', sev='crit', now=900)], NOW, [notice()])

    # then
    assert 'parent' not in card(ready, 'err|loan-service') and [a['key'] for a in later.push] == ['err|loan-service']


def test_the_store_never_numbers_a_group_card(ready: Store):
    # given
    run(ready, [alert('loan-service')], NOW, [notice()])

    # then
    assert ready.number_card('maintenance|n1') is None and not card(ready, 'maintenance|n1').get('num')
