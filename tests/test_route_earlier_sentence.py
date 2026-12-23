import dataclasses

import pytest

from skopax import tags
from skopax.engine import iso
from skopax.plugins import teams
from skopax.routes import INVESTIGATING, TRIES, WORK_HOURS, Routes
from skopax.store import Store
from tests.conftest import state
from tests.plugin_kit import KIT_KEY, add_instance
from tests.teams_kit import SEO, TECH, Transport, open_card, route, routes_of, tag, texts

KEY = 'log|checkout-service|ERROR|boom'
NOW = 1_794_240_000.0
DAY = 86400
OLD_TEXT = 'We recommend telling support that checkout was failing on 21 October.'
NEW_TEXT = 'We recommend telling support that checkout is failing again today.'
EARLIER = 'Fired again'


def old_said(by: str = 'pod', at: str | None = None, **extra) -> dict:
    return {'text': OLD_TEXT, 'why': 'Orders are not going through.', 'by': by, 'at': iso(NOW - 19 * DAY) if at is None else at} | extra


def card(sev: str = 'crit', **extra) -> dict:
    return open_card(KEY, sev, **{'firstSeen': iso(NOW), 'pushedAt': iso(NOW), 'tags': tag('seo'), 'business': old_said()} | extra)


def seeded(store: Store, **extra) -> None:
    store.save(state(card(**extra)), None)


def made(store: Store, t: Transport, live: bool = True, awaiting: bool = True, **values) -> Routes:
    routes = routes_of(store, t, route('seo', SEO, tags='seo'), old=False, **values)
    routes.settings = dataclasses.replace(routes.settings, slack_post_sev='crit', routes_wait_minutes=30)
    routes.investigating = lambda: live
    routes.awaiting = lambda card, now: awaiting
    return routes


def written(store: Store, at: float) -> None:
    store.set_tagging(KEY, tags.business(NEW_TEXT, tags.POD, iso(at), 'Orders are not going through again.'))


def change(store: Store, **fields) -> None:
    st = store.load()
    for a in st['anomalies']:
        a.update(fields)
    store.save(st, None)


def stop(store: Store, at: float = NOW + 120, **extra) -> None:
    change(store, status='cleared', clearedAt=iso(at), **extra)


def held(store: Store) -> list[dict]:
    return [r for r in store.route_retries() if r.get('reason') in (INVESTIGATING, WORK_HOURS)]


def shown(t: Transport) -> str:
    return ' '.join(texts(t.calls[-1][1]))


def held_first(store: Store, t: Transport, **extra) -> Routes:
    seeded(store, **extra)
    routes = made(store, t)
    assert routes.deliver([store.anomaly(KEY)], NOW) == 0 and t.calls == []
    return routes


def test_a_critical_card_with_a_sentence_from_an_earlier_firing_waits_and_posts_the_new_sentence(store: Store):
    # given
    t = Transport()
    routes = held_first(store, t)

    # when
    early = routes.release(NOW + 60)
    written(store, NOW + 100)
    sent = routes.release(NOW + 120)

    # then
    assert (early, sent) == (0, 1) and len(t.calls) == 1
    assert NEW_TEXT in shown(t) and OLD_TEXT not in shown(t) and EARLIER not in shown(t)
    assert held(store) == []


def test_the_wait_ends_with_no_new_sentence_and_the_old_one_is_posted_with_the_earlier_line(store: Store):
    # given
    t = Transport()
    routes = held_first(store, t)

    # when
    early = routes.release(NOW + 29 * 60)
    late = routes.release(NOW + 31 * 60)

    # then
    assert (early, late) == (0, 1)
    body = texts(t.calls[0][1])
    line = next(b for b in body if EARLIER in b)
    assert 'on 9 Nov 16:00 UTC. The text below was written for an earlier firing on 21 Oct 16:00 UTC.' in line and 'stopped' not in line
    assert body.index(line) < next(i for i, b in enumerate(body) if OLD_TEXT in b)


def test_a_run_that_ends_without_a_new_sentence_posts_the_card_on_the_next_check(store: Store):
    # given
    t = Transport()
    routes = held_first(store, t)

    # when
    routes.awaiting = lambda card, now: False
    sent = routes.release(NOW + 60)

    # then
    assert sent == 1 and EARLIER in shown(t) and OLD_TEXT in shown(t) and held(store) == []


@pytest.mark.parametrize('given', [{'live': False}, {'awaiting': False}])
def test_no_run_coming_posts_at_once_with_the_earlier_line(store: Store, given):
    # given
    t = Transport()
    seeded(store)
    routes = made(store, t, **given)

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW)

    # then
    assert sent == 1 and EARLIER in shown(t) and held(store) == []


def test_a_person_sentence_from_an_earlier_firing_is_posted_at_once_with_the_earlier_line(store: Store):
    # given
    t = Transport()
    seeded(store, business=old_said('alice@example.com'))
    routes = made(store, t)

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW)

    # then
    assert sent == 1 and EARLIER in shown(t) and OLD_TEXT in shown(t)


@pytest.mark.parametrize('said', [old_said('rule'), old_said(at=''), old_said(at='yesterday'), {'text': OLD_TEXT, 'by': 'pod'}, old_said(at=iso(NOW))])
def test_a_rule_sentence_or_one_with_no_readable_time_or_a_current_one_is_posted_at_once_without_a_line(store: Store, said):
    # given
    t = Transport()
    seeded(store, business=said)
    routes = made(store, t)

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW)

    # then
    assert sent == 1 and EARLIER not in shown(t)


def test_an_escalation_within_the_same_firing_is_not_held(store: Store):
    # given
    t = Transport()
    seeded(store, business=old_said(at=iso(NOW + 60)), pushedAt=iso(NOW + 600), sev='crit')
    routes = made(store, t)

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW + 600)

    # then
    assert sent == 1 and EARLIER not in shown(t)


def test_a_held_card_that_stops_firing_is_posted_at_once_with_both_times(store: Store):
    # given
    t = Transport()
    held_first(store, t)
    stop(store)
    restarted = made(store, t)

    # when
    sent = restarted.release(NOW + 180)
    again = restarted.release(NOW + 240)

    # then
    assert (sent, again) == (1, 0) and held(store) == []
    line = next(b for b in texts(t.calls[0][1]) if EARLIER in b)
    assert 'on 9 Nov 16:00 UTC and stopped on 9 Nov 16:02 UTC.' in line and 'earlier firing on 21 Oct 16:00 UTC.' in line


def test_a_held_card_that_stops_after_the_new_sentence_is_posted_with_it_and_no_line(store: Store):
    # given
    t = Transport()
    routes = held_first(store, t)
    written(store, NOW + 60)
    stop(store)

    # when
    sent = routes.release(NOW + 180)

    # then
    assert sent == 1 and NEW_TEXT in shown(t) and EARLIER not in shown(t)


@pytest.mark.parametrize('fields', [{'muted': 'x'}, {'triage': 'handled', 'triagedBy': 'alice@example.com'}, {'triage': 'handled', 'status': 'cleared', 'clearedAt': iso(NOW + 30), 'triagedBy': 'alice@example.com'}])
def test_a_held_card_resolved_muted_or_handled_during_the_wait_posts_nothing_and_is_cleared(store: Store, fields):
    # given
    t = Transport()
    routes = held_first(store, t)
    change(store, **fields)

    # when
    sent = routes.release(NOW + 180) + routes.release(NOW + 31 * 60)

    # then
    assert sent == 0 and t.calls == [] and held(store) == []


def test_a_held_card_that_stops_outside_work_hours_is_posted_once_when_they_start(store: Store):
    # given
    evening = NOW + 2 * 3600 - 300
    morning = NOW + 17 * 3600
    t = Transport()
    seeded(store, sev='high', firstSeen=iso(evening), pushedAt=iso(evening))
    routes = made(store, t)
    routes.settings = dataclasses.replace(routes.settings, work_hours=True)
    routes.deliver([store.anomaly(KEY)], evening)
    stop(store, evening + 360)

    # when
    at_night = routes.release(evening + 420)
    reasons = [r['reason'] for r in held(store)]
    sent = routes.release(morning)
    again = routes.release(morning + 60)

    # then
    assert (at_night, sent, again) == (0, 1, 0) and reasons == [WORK_HOURS]
    assert 'stopped on' in shown(t) and held(store) == []


def test_no_fixed_post_follows_a_post_made_after_the_card_stopped(store: Store):
    # given
    t = Transport()
    seeded(store, business=old_said(kind='info'))
    routes = made(store, t, fixed_posts=True)
    routes.deliver([store.anomaly(KEY)], NOW)
    stop(store)
    routes.release(NOW + 180)

    # when
    later = routes.deliver(store.load()['anomalies'], NOW + 3600)

    # then
    assert later == 0 and len(t.calls) == 1


def failed_once(store: Store, t: Transport, **extra) -> Routes:
    held_first(store, t, **extra)
    stop(store)
    t.fail = 'seo'
    routes = made(store, t)
    assert routes.release(NOW + 180) == 0 and len(t.calls) == 1
    t.fail = None
    return routes


def test_a_stopped_card_whose_first_post_fails_is_posted_by_a_later_pass_with_the_stopped_text(store: Store):
    # given
    t = Transport()
    routes = failed_once(store, t)

    # when
    sent = routes.release(NOW + 240)
    again = routes.release(NOW + 300)

    # then
    assert (sent, again) == (1, 0) and len(t.calls) == 2 and ' and stopped on ' in shown(t)
    assert store.route_retries() == []


@pytest.mark.parametrize('fields', [{'triage': 'handled', 'triagedBy': 'alice@example.com'}, {'muted': 'x'}])
def test_a_stopped_card_resolved_or_muted_before_the_retry_is_not_posted(store: Store, fields):
    # given
    t = Transport()
    routes = failed_once(store, t)
    change(store, **fields)

    # when
    sent = routes.release(NOW + 240) + routes.release(NOW + 3600)

    # then
    assert sent == 0 and len(t.calls) == 1 and store.route_retries() == []


def test_a_stopped_card_whose_post_keeps_failing_is_tried_until_the_route_gives_up(store: Store):
    # given
    t = Transport()
    routes = failed_once(store, t)
    t.fail = 'seo'

    # when
    for step in range(1, 12):
        routes.release(NOW + 180 + step * 3600)

    # then
    assert len(t.calls) == TRIES
    assert [(r['tries'], r['gaveUp']) for r in store.route_retries()] == [(TRIES, True)]


def test_a_stopped_card_released_at_the_work_start_is_retried_when_that_post_fails(store: Store):
    # given
    evening = NOW + 2 * 3600 - 300
    morning = NOW + 17 * 3600
    t = Transport()
    seeded(store, sev='high', firstSeen=iso(evening), pushedAt=iso(evening))
    routes = made(store, t)
    routes.settings = dataclasses.replace(routes.settings, work_hours=True)
    routes.deliver([store.anomaly(KEY)], evening)
    stop(store, evening + 360)
    routes.release(evening + 420)
    t.fail = 'seo'
    routes.release(morning)
    t.fail = None

    # when
    sent = routes.release(morning + 60)

    # then
    assert sent == 1 and len(t.calls) == 2 and ' and stopped on ' in shown(t) and store.route_retries() == []


def test_a_card_held_for_its_sentence_over_the_work_end_that_stops_overnight_is_posted_once_at_the_work_start(store: Store):
    # given
    evening = NOW + 2 * 3600 - 300
    morning = NOW + 17 * 3600
    t = Transport()
    seeded(store, sev='high', firstSeen=iso(evening), pushedAt=iso(evening))
    routes = made(store, t)
    routes.settings = dataclasses.replace(routes.settings, work_hours=True)
    routes.deliver([store.anomaly(KEY)], evening)
    routes.release(evening + 420)
    reasons = [r['reason'] for r in held(store)]
    stop(store, evening + 600)

    # when
    at_night = routes.release(evening + 660)
    sent = routes.release(morning)
    again = routes.release(morning + 60)

    # then
    assert reasons == [WORK_HOURS] and (at_night, sent, again) == (0, 1, 0)
    assert len(t.calls) == 1 and ' and stopped on ' in shown(t) and store.route_retries() == []


def test_a_held_card_whose_post_fails_while_open_and_then_stops_is_posted_once_with_the_stopped_text(store: Store):
    # given
    t = Transport()
    routes = held_first(store, t)
    t.fail = 'seo'
    assert routes.release(NOW + 31 * 60) == 0 and len(t.calls) == 1
    t.fail = None
    stop(store, NOW + 32 * 60)

    # when
    sent = routes.release(NOW + 33 * 60)
    again = routes.release(NOW + 34 * 60)

    # then
    assert (sent, again) == (1, 0) and len(t.calls) == 2 and ' and stopped on ' in shown(t)
    assert store.route_retries() == []


def edited(store: Store, routes: Routes, webhook: str, tags_given: str) -> None:
    add_instance(store, teams.PLUGIN, 'seo', sealer_key=KIT_KEY, primary=True, webhook=webhook, tags=tags_given)
    routes.runtime.refresh()


def test_a_changed_address_between_a_failed_stopped_post_and_its_retry_gets_the_post_once(store: Store):
    # given
    t = Transport()
    routes = failed_once(store, t)
    edited(store, routes, TECH, 'seo')

    # when
    sent = routes.release(NOW + 240)
    again = routes.release(NOW + 300)

    # then
    assert (sent, again) == (1, 0) and [url for url, _ in t.calls] == [SEO, TECH] and ' and stopped on ' in shown(t)
    assert store.route_retries() == []


def test_a_route_that_no_longer_takes_the_card_after_a_failed_stopped_post_posts_nothing_and_clears_the_row(store: Store):
    # given
    t = Transport()
    routes = failed_once(store, t)
    edited(store, routes, SEO, 'developer')

    # when
    sent = routes.release(NOW + 240) + routes.release(NOW + 3600)

    # then
    assert sent == 0 and len(t.calls) == 1 and store.route_retries() == []
