import dataclasses
import datetime as dt

import pytest

from skopax import clock, workhours
from skopax.engine import iso as iso_at
from skopax.plugins import teams
from skopax.routes import BUSY, FIXED, MAX_CARDS, WORK_HOURS, Routes
from skopax.store import Store
from skopax.teamsposts import GIVE_UP_S
from tests.conftest import state
from tests.mail_kit import faked
from tests.plugin_kit import KIT_KEY, add_instance
from tests.teams_kit import BIZDEV, TECH, Transport, open_card, route, routes_of, tag
from tests.test_teams_bot import KEY as BOT_KEY, Calls, refused
from tests.test_email_routes import ALICE, BOB, mail_route, routes_with, sent, server
from tests.test_teams_posts import KEYROUTE, KID, Pods, entries, merged, posted, puts, replies, status, taken

KEY = 'log|checkout-service|ERROR|boom'
OTHER = 'log|checkout-service|ERROR|other'


def at(day: int, hour: int, minute: int = 0) -> float:
    return dt.datetime(2026, 11, day, hour, minute, tzinfo=dt.timezone.utc).timestamp()


FRIDAY_DAY = at(13, 10)
FRIDAY_LATE = at(13, 17, 59)
FRIDAY_NIGHT = at(13, 22)
SATURDAY = at(14, 11)
SUNDAY = at(15, 23, 59)
MONDAY = at(16, 9)


def night(routes: Routes, on: bool = True) -> Routes:
    routes.settings = dataclasses.replace(routes.settings, work_hours=on)
    return routes


def key_route(store: Store, t, **values) -> Routes:
    return night(routes_of(store, t, route('tech', TECH, keys='log|*'), old=False, **values))


def pushed(key: str = KEY, sev: str = 'high', when: float = FRIDAY_NIGHT, **extra) -> dict:
    return open_card(key, sev, firstSeen=iso_at(when), pushedAt=iso_at(when), pushedSev=sev, **extra)


def cards(store: Store) -> list[dict]:
    return store.load()['anomalies']


def rows(store: Store) -> list[tuple]:
    return sorted((r['route'], r['key'], r['reason'], r['due'], r['tries'], r['gaveUp']) for r in store.route_retries())


def held_lines(store: Store, key: str = KEY) -> list[str]:
    return [a['text'] for a in store.list_activity(None, 100) if a['kind'] == workhours.KIND and a.get('key') == key]


def test_a_high_card_on_a_teams_route_at_night_is_posted_monday_nine_once(store: Store):
    # given
    t = Transport()
    one, two = key_route(store, t), key_route(store, t)
    store.save(state(pushed()), None)

    # when
    first = one.deliver([], FRIDAY_NIGHT, cards(store)) + two.deliver([], FRIDAY_NIGHT + 60, cards(store))
    weekend = one.release(SATURDAY) + two.release(SUNDAY) + one.release(MONDAY - 1)
    kept = rows(store)
    calls_before = len(t.calls)
    two.release(MONDAY)
    one.release(MONDAY)
    one.release(MONDAY + 60)
    two.release(MONDAY + 120)

    # then
    assert (first, weekend, calls_before) == (0, 0, 0)
    assert kept == [('teams/tech', KEY, WORK_HOURS, MONDAY, 0, False)]
    assert len(t.calls) == 1 and 'ERROR%7Cboom' in str(t.calls[0][1])
    assert store.route_retries() == []
    assert held_lines(store) == ['Held until Mon 16 Nov 09:00 UTC (outside work hours)']


def test_a_critical_card_posts_at_once(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    tagged = night(routes_of(store, t, route('dev', BIZDEV, tags='developer'), old=False))
    store.save(state(pushed(sev='crit'), pushed(OTHER, tags=tag('developer'))), None)

    # when
    now_crit = routes.deliver([], FRIDAY_NIGHT, [store.anomaly(KEY)])
    held_tag = tagged.deliver([store.anomaly(OTHER)], FRIDAY_NIGHT)
    store.anomalies.update_one({'_id': OTHER}, {'$set': {'sev': 'crit', 'pushedSev': 'crit', 'pushedAt': iso_at(SATURDAY)}})
    escalated = tagged.deliver([store.anomaly(OTHER)], SATURDAY)

    # then
    assert (now_crit, held_tag, escalated) == (1, 0, 1)
    assert len(t.calls) == 2 and store.route_retries() == []
    assert held_lines(store) == []


def test_editing_the_route_at_night_keeps_the_held_card(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    routes.only_new = True
    routes.deliver([], FRIDAY_NIGHT - 3600)
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))

    # when
    add_instance(store, teams.PLUGIN, 'tech', sealer_key=KIT_KEY, primary=True, webhook=TECH, keys='log|checkout-*', **{'min-sev': 'warn'})
    routes.runtime.refresh()
    routes.reset('teams', 'tech')
    edited = routes.deliver([], SATURDAY) + routes.release(SATURDAY + 60)
    edited_calls = len(t.calls)
    kept = rows(store)
    released = routes.release(MONDAY)

    # then
    assert (edited, edited_calls) == (0, 0)
    assert [(r[0], r[1], r[2], r[3]) for r in kept] == [('teams/tech', KEY, WORK_HOURS, MONDAY)]
    assert released == 1 and len(t.calls) == 1 and store.route_retries() == []


def test_editing_a_tag_route_at_night_keeps_the_held_card(store: Store):
    # given
    t = Transport()
    routes = night(routes_of(store, t, route('dev', BIZDEV, tags='developer'), old=False))
    routes.only_new = True
    routes.deliver([], FRIDAY_NIGHT - 3600)
    store.save(state(pushed(tags=tag('developer'))), None)
    routes.deliver(cards(store), FRIDAY_NIGHT)

    # when
    add_instance(store, teams.PLUGIN, 'dev', sealer_key=KIT_KEY, primary=True, webhook=BIZDEV, tags='developer, data')
    routes.runtime.refresh()
    routes.reset('teams', 'dev')
    edited = routes.deliver(cards(store), SATURDAY) + routes.release(SATURDAY + 60)
    edited_calls = len(t.calls)
    released = routes.release(MONDAY)

    # then
    assert (edited, edited_calls) == (0, 0)
    assert released == 1 and len(t.calls) == 1 and store.route_retries() == []


def test_a_held_row_is_not_a_failed_try(store: Store):
    # given
    t = Transport(fail='tech')
    routes = key_route(store, t)
    store.save(state(pushed(when=FRIDAY_LATE)), None)
    routes.deliver([], FRIDAY_LATE, cards(store))
    failed = rows(store)

    # when
    routes.deliver([], FRIDAY_LATE + 6 * 60)
    held = rows(store)
    weekend = [routes.release(SATURDAY + n * 3600) for n in range(12)]
    gave_up = routes.gave_up()
    t.fail = None
    released = routes.release(MONDAY)

    # then
    assert [(r[2], r[4]) for r in failed] == [('HTTP 400', 1)]
    assert held == [('teams/tech', KEY, WORK_HOURS, MONDAY, 1, False)], 'a row due at 18:05 is held by the same rule and keeps its one try'
    assert weekend == [0] * 12 and gave_up == []
    assert released == 1 and len(t.calls) == 2 and store.route_retries() == []


def test_a_held_row_that_fails_in_the_morning_counts_one_try(store: Store):
    # given
    t = Transport(fail='tech')
    routes = key_route(store, t)
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))

    # when
    routes.release(MONDAY)

    # then
    assert [(r[2], r[4], r[5]) for r in rows(store)] == [('HTTP 400', 1, False)]


def test_a_card_below_the_routes_lowest_severity_is_still_not_posted_in_the_morning(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    store.save(state(pushed(), pushed(OTHER, sev='warn')), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))
    held = [r[1] for r in rows(store)]

    # when
    store.anomalies.update_one({'_id': KEY}, {'$set': {'sev': 'warn'}})
    released = routes.release(MONDAY) + routes.release(MONDAY + 60)

    # then
    assert held == [KEY], 'a card the route never takes is not held either'
    assert released == 0 and t.calls == [] and store.route_retries() == []


def test_a_resolved_card_is_not_posted_in_the_morning(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))

    # when
    store.anomalies.update_one({'_id': KEY}, {'$set': {'triage': 'handled'}})
    released = routes.release(MONDAY)

    # then
    assert released == 0 and t.calls == [] and store.route_retries() == []


def test_fixed_posts_wait(store: Store):
    # given
    t = Transport()
    routes = night(routes_of(store, t, route('bizdev', BIZDEV, tags='bizdev')))
    info = {'text': 'Orders cannot be finished right now; engineering is fixing it.', 'kind': 'info', 'by': 'pod', 'at': iso_at(FRIDAY_DAY)}
    store.save(state(open_card(KEY, tags=tag('bizdev'), business=info)), None)
    routes.deliver(cards(store), FRIDAY_DAY)
    store.anomalies.update_one({'_id': KEY}, {'$set': {'status': 'cleared', 'clearedAt': iso_at(FRIDAY_NIGHT)}})

    # when
    at_night = routes.deliver(cards(store), FRIDAY_NIGHT + 900) + routes.release(SATURDAY) + routes.release(SUNDAY)
    night_calls = len(t.calls)
    kept = rows(store)
    released = routes.release(MONDAY) + routes.release(MONDAY + 60)

    # then
    assert (at_night, night_calls) == (0, 1)
    assert kept == [('teams/bizdev' + FIXED, KEY, WORK_HOURS, MONDAY, 0, False)]
    assert released == 1 and len(t.calls) == 2 and 'stopped firing' in str(t.calls[1][1])
    assert store.route_retries() == []


def test_a_held_fixed_post_that_finds_its_route_busy_in_the_morning_is_kept(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = night(routes_of(store, t, route('bizdev', BIZDEV, tags='bizdev')))
    info = {'text': 'Orders cannot be finished right now; engineering is fixing it.', 'kind': 'info', 'by': 'pod', 'at': iso_at(FRIDAY_DAY)}
    store.save(state(open_card(KEY, tags=tag('bizdev'), business=info)), None)
    routes.deliver(cards(store), FRIDAY_DAY)
    store.anomalies.update_one({'_id': KEY}, {'$set': {'status': 'cleared', 'clearedAt': iso_at(FRIDAY_NIGHT)}})
    routes.deliver(cards(store), FRIDAY_NIGHT + 900)
    real = routes.fixed_reply
    monkeypatch.setattr(routes, 'fixed_reply', lambda r, a, m: BUSY)

    # when
    busy = routes.release(MONDAY)
    kept = rows(store)
    monkeypatch.setattr(routes, 'fixed_reply', real)
    released = routes.release(MONDAY + 60)

    # then
    assert busy == 0 and [(r[0], r[2]) for r in kept] == [('teams/bizdev' + FIXED, WORK_HOURS)]
    assert released == 1 and len(t.calls) == 2 and store.route_retries() == []


def test_a_held_card_on_a_key_route_that_turns_critical_is_posted_at_once(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))
    held = rows(store)

    # when
    store.anomalies.update_one({'_id': KEY}, {'$set': {'sev': 'crit', 'pushedSev': 'crit', 'pushedAt': iso_at(SATURDAY)}})
    escalated = routes.deliver([], SATURDAY, [store.anomaly(KEY)])
    later = routes.release(MONDAY)

    # then
    assert [r[2] for r in held] == [WORK_HOURS]
    assert (escalated, later) == (1, 0) and len(t.calls) == 1 and store.route_retries() == []


def test_turning_the_setting_off_at_night_releases_on_the_next_pass(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    tagged = night(routes_of(store, t, route('dev', BIZDEV, tags='developer'), old=False))
    store.save(state(pushed(), pushed(OTHER, tags=tag('developer'))), None)
    routes.deliver([], FRIDAY_NIGHT, [store.anomaly(KEY)])
    tagged.deliver([store.anomaly(OTHER)], FRIDAY_NIGHT)
    held = [r[1] for r in rows(store)]

    # when
    night(routes, on=False)
    night(tagged, on=False)
    released = routes.release(SATURDAY) + tagged.release(SATURDAY)

    # then
    assert sorted(held) == sorted([KEY, OTHER])
    assert released == 2 and len(t.calls) == 2 and store.route_retries() == []


def test_a_zone_change_at_night_does_not_release_early(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))

    # when
    clock.set_zone('America/New_York')
    early = routes.release(MONDAY)
    early_calls = len(t.calls)
    moved = rows(store)
    released = routes.release(at(16, 14))

    # then
    assert (early, early_calls) == (0, 0)
    assert [(r[2], r[3]) for r in moved] == [(WORK_HOURS, at(16, 14))], 'New York opens at 14:00 UTC'
    assert released == 1 and len(t.calls) == 1


def test_teams_reply_for_a_taken_card_waits_and_tells_the_current_state_once(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)

    # when
    taken(store)
    pods.run()
    took_puts = [status(c[3]) for c in puts(t)]
    store.mute(BOT_KEY, 'noise', iso_at(at(20, 12)), 'mute')
    pods.run(3600)
    weekend = [pods.run(SATURDAY - FRIDAY_NIGHT + n * 3600) for n in range(3)]
    night_puts, night_replies = [status(c[3])[0].split(',')[0].split(' until')[0] for c in puts(t)], len(replies(t))
    night_post = entries(store, BOT_KEY)[0]
    told = pods.run(MONDAY - FRIDAY_NIGHT)
    again = pods.run(MONDAY - FRIDAY_NIGHT + 120)

    # then
    assert len(took_puts) == 1 and took_puts[0][0].startswith('Taken by Ali Veli'), 'the post is redrawn at once; only the reply waits'
    assert night_puts == ['Taken by Ali Veli', 'Muted'] and night_replies == 0 and weekend == [0, 0, 0]
    assert 'pend' not in night_post and 'told' not in night_post
    assert (told, again) == (1, 0)
    assert len(replies(t)) == 1 and 'was muted until' in replies(t)[0][3]['text']
    assert entries(store, BOT_KEY)[0]['told']['sig'].startswith('muted|')


def test_teams_resolved_reply_at_night_is_dropped_but_the_post_is_redrawn(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)

    # when
    taken(store)
    pods.run()
    store.anomalies.update_one({'_id': BOT_KEY}, {'$set': {'triage': 'handled', 'resolution': {'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': iso_at(FRIDAY_NIGHT + 3600)}}})
    store._teams_due({'_id': BOT_KEY})
    pods.run(3600)
    night_puts, night_replies = len(puts(t)), len(replies(t))
    pods.run(MONDAY - FRIDAY_NIGHT)
    pods.run(MONDAY - FRIDAY_NIGHT + 120)

    # then
    assert (night_puts, night_replies) == (2, 0)
    assert status(puts(t)[1][3])[0].startswith('Resolved as fixed by Ali Veli')
    assert len(puts(t)) == 2 and replies(t) == []
    post = entries(store, BOT_KEY)[0]
    assert post['told']['sig'].startswith('resolved_fixed|') and 'pend' not in post


def test_teams_cleared_reply_at_night_is_dropped(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)

    # when
    store.anomalies.update_one({'_id': BOT_KEY}, {'$set': {'status': 'cleared', 'clearedAt': iso_at(FRIDAY_NIGHT)}})
    store._teams_due({'_id': BOT_KEY})
    pods.run()
    pods.run(MONDAY - FRIDAY_NIGHT)

    # then
    assert len(puts(t)) == 1 and replies(t) == []
    assert entries(store, BOT_KEY)[0]['told']['sig'] == 'cleared'


def test_teams_give_up_clock_does_not_start_at_night(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)
    taken(store)

    # when
    pods.run()
    no_pend = 'pend' not in entries(store, BOT_KEY)[0]
    for n in range(1, 59):
        pods.run(n * 3600)
    weekend = (len(puts(t)), len(replies(t)))
    told = pods.run(MONDAY - FRIDAY_NIGHT)

    # then
    assert no_pend and weekend == (1, 0) and MONDAY - FRIDAY_NIGHT > GIVE_UP_S
    assert told == 1 and len(replies(t)) == 1 and replies(t)[0][3]['text'].startswith('Ali Veli took')


def test_teams_a_reply_failing_before_the_evening_is_not_given_up_over_the_weekend(store: Store):
    # given
    flaky = Calls(later=refused(500))
    routes, t = posted(store, open_card(BOT_KEY, sev='high'), transport=flaky)
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_LATE)
    taken(store)
    pods.run()
    started = 'pend' in entries(store, BOT_KEY)[0]

    # when
    for n in range(1, 40):
        pods.run(n * 3600)
    cleared = 'pend' not in entries(store, BOT_KEY)[0]
    flaky.later = None
    t.calls.clear()
    told = pods.run(MONDAY - FRIDAY_LATE)

    # then
    assert started and cleared
    assert told == 1 and len(replies(t)) == 1 and entries(store, BOT_KEY)[0]['told']['sig'].startswith('took|')


def test_teams_a_critical_card_is_told_at_once_at_night(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='crit'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)
    taken(store)

    # when
    told = pods.run()

    # then
    assert told == 1 and len(puts(t)) == 1 and len(replies(t)) == 1


@pytest.mark.parametrize('on', [False, True])
def test_teams_replies_in_work_hours_or_with_the_setting_off_are_told_at_once(store: Store, on):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes, on=on)
    pods = Pods(store, routes, at=FRIDAY_DAY if on else FRIDAY_NIGHT)
    taken(store)

    # when
    told = pods.run()

    # then
    assert told == 1 and len(replies(t)) == 1


def test_teams_a_merged_card_resolved_at_night_is_not_held_behind_its_waiting_parent(store: Store):
    # given
    routes, t = merged(store, KID)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)
    pods.run()
    t.calls.clear()
    night(routes)
    taken(store)
    store.triage(KID, 'handled', by='ali.veli@example.com', at=iso_at(FRIDAY_NIGHT), resolution={'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': iso_at(FRIDAY_NIGHT)})

    # when
    pods.run(60)
    pods.run(120)
    night_puts, night_replies = len(puts(t)), len(replies(t))
    post = entries(store, BOT_KEY)[0]
    pods.run(MONDAY - FRIDAY_NIGHT)
    pods.run(MONDAY - FRIDAY_NIGHT + 120)

    # then
    assert (night_puts, night_replies) == (2, 0), 'the merged card is redrawn closed, then the parent taken; no reply'
    assert [e['key'] for e in post['kids']] == [KID] and post['kids'][0]['sig'].startswith('resolved_fixed|')
    assert 'told' not in post
    assert len(replies(t)) == 1 and replies(t)[0][3]['text'].startswith('Ali Veli took [#7](')


def test_a_card_sent_by_hand_at_night_goes_at_once(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = key_route(store, t)
    store.save(state(pushed()), None)
    monkeypatch.setattr(routes, 'clock', lambda: FRIDAY_NIGHT)

    # when
    answer = routes.send(KEY, 'teams/tech', 'alice@example.com')

    # then
    assert answer == {'ok': True, 'sent': ['teams/tech']} and len(t.calls) == 1 and store.route_retries() == []


def test_teams_a_waiting_post_is_not_redrawn_again_while_nothing_changes(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    one = Pods(store, routes, at=FRIDAY_NIGHT)
    two = Pods(store, routes, at=FRIDAY_NIGHT, holder='pod-b')
    taken(store)

    # when
    first = one.run()
    again = [one.run(60), two.run(120), one.run(3600)]

    # then
    assert first == 1 and again == [0, 0, 0]
    assert len(puts(t)) == 1 and replies(t) == []
    assert 'pend' not in entries(store, BOT_KEY)[0]


def test_teams_a_night_redraw_that_fails_is_tried_again_later_not_every_minute(store: Store):
    # given
    flaky = Calls(later=refused(500))
    routes, t = posted(store, open_card(BOT_KEY, sev='high'), transport=flaky)
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)
    taken(store)

    # when
    pods.run()
    soon = pods.run(60)
    tries_soon = len(puts(t))
    flaky.later = None
    later = pods.run(600)
    after = pods.run(660)

    # then
    assert (soon, tries_soon) == (0, 1)
    assert (later, after) == (1, 0) and len(puts(t)) == 2 and replies(t) == []


def waiting_for_the_investigation(routes: Routes) -> Routes:
    routes.settings = dataclasses.replace(routes.settings, slack_post_sev='crit', routes_wait_minutes=30)
    routes.investigating = lambda: True
    return routes


def stopped_at(store: Store, when: float, key: str = KEY) -> None:
    store.anomalies.update_one({'_id': key}, {'$set': {'status': 'cleared', 'clearedAt': iso_at(when)}})


def test_a_key_route_card_that_stops_firing_during_the_investigation_wait_at_night_is_posted_in_the_morning(store: Store):
    # given
    t = Transport()
    routes = waiting_for_the_investigation(key_route(store, t))
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))
    waited = [r[2] for r in rows(store)]

    # when
    stopped_at(store, FRIDAY_NIGHT + 1200)
    at_night = routes.deliver([], FRIDAY_NIGHT + 1260) + routes.release(SATURDAY)
    held = [(r[2], r[3]) for r in rows(store)]
    released = routes.release(MONDAY) + routes.release(MONDAY + 60)

    # then
    assert waited == ['waiting for the investigation']
    assert at_night == 0 and held == [(WORK_HOURS, MONDAY)]
    assert released == 1 and len(t.calls) == 1 and store.route_retries() == []


def test_a_tag_route_card_that_stops_firing_during_the_investigation_wait_at_night_is_posted_in_the_morning(store: Store):
    # given
    t = Transport()
    routes = waiting_for_the_investigation(night(routes_of(store, t, route('dev', BIZDEV, tags='developer'), old=False)))
    store.save(state(pushed(tags=tag('developer'))), None)
    routes.deliver(cards(store), FRIDAY_NIGHT)

    # when
    stopped_at(store, FRIDAY_NIGHT + 1200)
    at_night = routes.deliver(cards(store), FRIDAY_NIGHT + 1260) + routes.deliver(cards(store), FRIDAY_NIGHT + 1320) + routes.release(SATURDAY)
    held = [(r[2], r[3]) for r in rows(store)]
    released = routes.release(MONDAY) + routes.release(MONDAY + 60)

    # then
    assert at_night == 0 and held == [(WORK_HOURS, MONDAY)]
    assert released == 1 and len(t.calls) == 1 and store.route_retries() == []


def test_a_held_key_route_card_that_turns_critical_without_a_new_push_goes_at_once(store: Store):
    # given
    t = Transport()
    routes = key_route(store, t)
    store.save(state(pushed()), None)
    routes.deliver([], FRIDAY_NIGHT, cards(store))

    # when
    store.anomalies.update_one({'_id': KEY}, {'$set': {'sev': 'crit'}})
    sent_now = routes.release(SATURDAY)

    # then
    assert sent_now == 1 and len(t.calls) == 1 and store.route_retries() == []


def numbered(n: int) -> str:
    return f'log|checkout-service|ERROR|c{n:02d}'


def test_held_cards_on_a_teams_bot_key_route_go_oldest_first_at_most_ten_a_pass_each_with_its_post(store: Store):
    # given
    t = Calls()
    store.save({**state(*[pushed(numbered(n), when=FRIDAY_NIGHT + n * 60) for n in range(25)]), 'initialized': True}, None)
    routes = night(routes_of(store, t, ('bot1', KEYROUTE), old=False))
    for n in range(25):
        routes.deliver([], FRIDAY_NIGHT + n * 60, [store.anomaly(numbered(n))])
    night_calls = len(t.calls)

    # when
    passes = []
    for step in range(4):
        routes.release(MONDAY + step * 60)
        passes.append(sorted(k for k in map(numbered, range(25)) if any(p.get('ref') for p in store.anomalies.find_one({'_id': k}).get('teamsPosts') or [])))

    # then
    assert night_calls == 0
    assert [len(p) for p in passes] == [MAX_CARDS, 2 * MAX_CARDS, 25, 25]
    assert passes[0] == [numbered(n) for n in range(10)] and passes[1] == [numbered(n) for n in range(20)]
    assert all(len(entries(store, k)) == 1 and k in entries(store, k)[0]['with'] for k in map(numbered, range(25)))
    assert store.route_retries() == []


def test_held_cards_on_a_tag_route_go_oldest_first_at_most_ten_a_pass(store: Store):
    # given
    t = Transport()
    routes = night(routes_of(store, t, route('dev', BIZDEV, tags='developer'), old=False))
    store.save(state(*[pushed(numbered(n), when=FRIDAY_NIGHT + n * 60, tags=tag('developer')) for n in range(12)]), None)
    for n in range(12):
        routes.deliver([store.anomaly(numbered(n))], FRIDAY_NIGHT + n * 60)

    # when
    first = routes.release(MONDAY)
    first_keys = sorted(k for k in map(numbered, range(12)) if store.anomaly(k).get('teamsPosts'))
    second = routes.release(MONDAY + 60)
    third = routes.release(MONDAY + 120)

    # then
    assert (first, second, third) == (workhours.RELEASE_PER_PASS, 2, 0)
    assert first_keys == [numbered(n) for n in range(10)]
    assert len(t.calls) == 12 and store.route_retries() == []


def test_an_email_route_mail_is_held_and_sent_in_the_morning(store: Store, monkeypatch):
    # given
    faked(monkeypatch)
    routes = night(routes_with(store, server(), mail_route(keys='log|*')))
    store.save(state(pushed()), None)

    # when
    at_night = routes.deliver([], FRIDAY_NIGHT, cards(store)) + routes.release(SATURDAY)
    night_mails = len(sent())
    released = routes.release(MONDAY)

    # then
    assert (at_night, night_mails) == (0, 0)
    assert released == 1 and sorted(to for to, _ in sent()) == [ALICE, BOB] and store.route_retries() == []


def test_teams_a_card_untaken_at_night_is_redrawn_open_at_once(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)
    taken(store)
    pods.run()

    # when
    store.anomalies.update_one({'_id': BOT_KEY}, {'$unset': {'triage': '', 'owner': '', 'triagedAt': ''}})
    store._teams_due({'_id': BOT_KEY})
    back = pods.run(600)
    again = pods.run(1200)
    monday = pods.run(MONDAY - FRIDAY_NIGHT)

    # then
    assert (back, again, monday) == (1, 0, 0)
    assert [status(c[3]) for c in puts(t)][1:] == [[]] and len(puts(t)) == 2 and replies(t) == []
    assert 'drawn' not in entries(store, BOT_KEY)[0]


def test_teams_the_same_change_on_a_later_night_is_redrawn_again(store: Store):
    # given
    routes, t = posted(store, open_card(BOT_KEY, sev='high'))
    night(routes)
    pods = Pods(store, routes, at=FRIDAY_NIGHT)
    taken(store)
    pods.run()
    pods.run(MONDAY - FRIDAY_NIGHT)
    store.anomalies.update_one({'_id': BOT_KEY}, {'$unset': {'triage': '', 'owner': '', 'triagedAt': ''}})
    store._teams_due({'_id': BOT_KEY})
    pods.run(MONDAY - FRIDAY_NIGHT + 3600)
    puts_before = len(puts(t))

    # when
    taken(store)
    redrawn = pods.run(at(16, 22) - FRIDAY_NIGHT)

    # then
    assert entries(store, BOT_KEY)[0]['told']['sig'] == 'open'
    assert redrawn == 1 and len(puts(t)) == puts_before + 1 and status(puts(t)[-1][3])[0].startswith('Taken by Ali Veli')
