import dataclasses
import smtplib

import pytest

from skopax.engine import iso
from skopax.investigator import Investigator, select
from skopax.investigator.tools import Effects
from skopax.plugins import email_route, mail_server
from skopax.routes import Routes
from skopax.store import Store
from tests.conftest import settings, state
from tests.fake_anthropic import FakeAnthropic
from tests.mail_kit import faked
from tests.teams_kit import SEO, Transport, open_card, route, routes_of, tag
from tests.test_email_routes import Box
from tests.test_investigator_tools import sources
from tests.test_route_incident import FIRST, PROVIDER, SECOND

NOW = 1_794_240_000.0
HOST_KEY = 'log|checkout-bff|ERROR|provider'
KEY = 'log|payments-service|ERROR|provider'


@pytest.fixture(autouse=True)
def mail_faked(monkeypatch):
    faked(monkeypatch)
    Box.refuse, Box.down, Box.tried = set(), set(), []
    monkeypatch.setattr(smtplib, 'SMTP', Box)
    email_route.DELIVERED.clear()
    yield
    email_route.DELIVERED.clear()


def host_card() -> dict:
    return open_card(HOST_KEY, 'high', svc='checkout-bff', num=755, msg=f'calls to {PROVIDER} time out', tags=tag('seo'), business=FIRST,
                     firstSeen=iso(NOW - 1200), suspects=[f'{PROVIDER} answers with 5xx'], assessedAt=iso(NOW - 600), recommendBy='pod')


def refired(**extra) -> dict:
    return open_card(KEY, 'high', svc='payments-service', num=484, msg=f'calls to {PROVIDER} time out', tags=tag('seo'), business=SECOND,
                     firstSeen=iso(NOW + 300), suspects=['an older cause'], assessedAt=iso(NOW - 86400), recommendBy='pod', triage='dived', triagedBy='pod') | extra


def saved(store: Store, *cards: dict) -> None:
    store.save(state(*cards), None)


def waiting(routes: Routes, live: bool = True, minutes: int = 30) -> Routes:
    routes.settings = dataclasses.replace(routes.settings, slack_post_sev='crit', routes_wait_minutes=minutes)
    routes.investigating = lambda: live
    return routes


def business(store: Store, t: Transport, live: bool = True, awaiting: bool = True) -> Routes:
    made = waiting(routes_of(store, t, route('seo', SEO, tags='seo'), repeat_days=7), live)
    made.awaiting = lambda card, now: awaiting
    return made


def told(store: Store, key: str) -> list[dict]:
    return store.anomaly(key).get('teamsPosts') or []


def picked(store: Store, routes: Routes, now: float, runs=(), limit: int = 5, mode: str = 'live', at: float = NOW + 300, **extra) -> list[str]:
    st = store.load()
    st['history'] = [{'t': iso(at), 'key': KEY, 'ev': 'reopened'}]
    pool: dict = {}
    chosen = select.plan(st, mode, list(runs), now, limit, fold=lambda a: routes.refolds(a, now, pool), **extra)[0]
    return [a['key'] for a in chosen if a['key'] != HOST_KEY]


def post_host(store: Store, routes: Routes, extra: dict | None = None) -> None:
    saved(store, host_card(), refired(**(extra or {})))
    routes.deliver([store.anomaly(HOST_KEY)], NOW)


def test_a_refired_card_is_picked_for_a_run_when_another_card_was_posted_on_its_business_route_in_the_last_hour(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)

    # when
    keys = picked(store, routes, NOW + 600)

    # then
    assert keys == [KEY] and len(t.calls) == 1


def test_a_refired_card_is_not_picked_when_nothing_was_posted_on_its_route_in_the_last_hour(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    saved(store, host_card(), refired())

    # when
    keys = picked(store, routes, NOW + 600)
    later = picked(store, routes, NOW + 600)

    # then
    assert keys == [] and later == [] and t.calls == []


def test_a_post_older_than_the_hour_does_not_make_a_refired_card_pickable(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)

    # when
    keys = picked(store, routes, NOW + 3700)

    # then
    assert keys == []


def test_a_refired_card_on_a_technical_route_only_is_not_picked(store: Store):
    # given
    t = Transport()
    routes = waiting(routes_of(store, t, route('tech', SEO, keys='log|*'), old=False))
    saved(store, host_card(), refired(tags=[]))
    routes.deliver([store.anomaly(HOST_KEY)], NOW)

    # when
    keys = picked(store, routes, NOW + 600)

    # then
    assert keys == []


@pytest.mark.parametrize('triage', ['handled', 'progress', 'investigating'])
def test_a_triage_set_by_a_person_after_the_refire_keeps_the_card_out_of_the_run(store: Store, triage):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': triage, 'triagedBy': 'alice@example.com'})

    # when
    keys = picked(store, routes, NOW + 600)

    # then
    assert keys == []


def test_the_run_limit_and_the_failure_limit_apply_to_a_refired_card_as_to_any_other(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)
    failed = [{'keys': [KEY], 'startedAt': iso(NOW + 400 + i), 'outcome': 'failed', 'trigger': 'cards'} for i in range(2)]

    # when
    limited = picked(store, routes, NOW + 600, limit=1)
    broken = picked(store, routes, NOW + 600, runs=failed)

    # then
    assert limited == [] and broken == []


def test_the_route_holds_a_refired_card_for_its_investigation_and_folds_it_after_a_run_that_names_the_host(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)

    # when
    held = routes.deliver([store.anomaly(KEY)], NOW + 360)
    store.note(KEY, f'Calls to {PROVIDER} time out after the provider outage.', by='pod')
    st = store.load()
    for a in st['anomalies']:
        if a['key'] == KEY:
            a.update(suspects=[f'{PROVIDER} answers with 5xx'], assessedAt=iso(NOW + 400), recommendBy='pod', triage=None, triagedBy=None)
    store.save(st, None)
    after = routes.deliver([store.anomaly(KEY)], NOW + 420)

    # then
    assert held == 0 and len(t.calls) == 1
    assert [p.get('into') for p in told(store, KEY)] == [HOST_KEY] and after == 0


def test_the_route_posts_the_refired_card_when_the_wait_is_over_and_no_run_came(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)
    routes.deliver([store.anomaly(KEY)], NOW + 360)

    # when
    early = routes.deliver([], NOW + 900)
    late = routes.deliver([], NOW + 300 + 31 * 60)

    # then
    assert early == 0 and late == 1 and len(t.calls) == 2
    assert [p.get('into') for p in told(store, KEY)] == [None]


def test_a_refired_card_is_posted_at_once_when_the_investigator_is_not_live(store: Store):
    # given
    t = Transport()
    routes = business(store, t, live=False)
    post_host(store, routes)

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW + 360)

    # then
    assert sent == 1 and len(t.calls) == 2


def test_a_refired_card_with_no_recent_post_on_the_route_is_posted_without_waiting(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    saved(store, refired(triage=None, triagedBy=None))

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW + 360)

    # then
    assert sent == 1 and len(t.calls) == 1


def test_a_refired_card_inside_the_refire_cooldown_is_picked_once_when_it_can_fold(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None})
    ran = [{'keys': [KEY], 'startedAt': iso(NOW - 3600), 'outcome': 'done', 'trigger': 'cards'}]
    again = ran + [{'keys': [KEY], 'startedAt': iso(NOW + 500), 'outcome': 'running', 'trigger': 'cards'}]

    # when
    first = picked(store, routes, NOW + 600, runs=ran)
    second = picked(store, routes, NOW + 700, runs=again)

    # then
    assert first == [KEY] and second == []


def test_a_refired_card_inside_the_refire_cooldown_stays_cooled_when_it_cannot_fold(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    saved(store, host_card(), refired(triage=None, triagedBy=None))
    ran = [{'keys': [KEY], 'startedAt': iso(NOW - 3600), 'outcome': 'done', 'trigger': 'cards'}]

    # when
    keys = picked(store, routes, NOW + 600, runs=ran)

    # then
    assert keys == []


def test_a_refired_card_whose_run_for_this_firing_failed_is_not_picked_again_inside_the_cooldown(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None})
    runs = [{'keys': [KEY], 'startedAt': iso(NOW - 3600), 'outcome': 'done', 'trigger': 'cards'},
            {'keys': [KEY], 'startedAt': iso(NOW + 500), 'outcome': 'failed', 'trigger': 'cards'}]

    # when
    keys = picked(store, routes, NOW + 600, runs=runs)

    # then
    assert keys == []


def test_a_critical_card_after_only_calmer_posts_is_posted_at_once_with_no_hold(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    routes.settings = dataclasses.replace(routes.settings, slack_post_sev='')
    post_host(store, routes, {'sev': 'crit'})

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW + 360)

    # then
    assert sent == 1 and len(t.calls) == 2


def test_a_refired_card_is_posted_at_once_when_no_run_is_pending_or_running_for_it(store: Store):
    # given
    t = Transport()
    routes = business(store, t, awaiting=False)
    post_host(store, routes)

    # when
    sent = routes.deliver([store.anomaly(KEY)], NOW + 360)

    # then
    assert sent == 1 and len(t.calls) == 2


def investigator_for(store: Store, routes: Routes, **given):
    s = dataclasses.replace(settings(), anthropic_api_key='sk-test', investigate_mode='live', **given)
    inv = Investigator(store, sources(), Effects(lambda k, b: {}, lambda k, t, b, notice=None: {}), s, client=FakeAnthropic([]), clock=lambda: NOW + 600)
    inv.refolds = routes.refolds
    return inv


def test_the_investigator_says_a_refired_card_is_awaited_when_the_planner_would_pick_it(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None})
    inv = investigator_for(store, routes)

    # when
    awaited = inv.awaiting(store.anomaly(KEY), NOW + 600)

    # then
    assert awaited is True


def test_the_investigator_does_not_await_a_card_when_the_daily_cap_is_reached(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None})
    inv = investigator_for(store, routes, investigate_daily_usd=0.0)

    # when
    awaited = inv.awaiting(store.anomaly(KEY), NOW + 600)

    # then
    assert awaited is False


def test_the_investigator_does_not_await_a_card_whose_run_for_this_firing_failed(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None})
    inv = investigator_for(store, routes)
    store.add_investigation({'id': 'r1', 'mode': 'live', 'trigger': 'cards', 'keys': [KEY], 'startedAt': iso(NOW + 500), 'outcome': 'failed'})

    # when
    awaited = inv.awaiting(store.anomaly(KEY), NOW + 600)

    # then
    assert awaited is False


def test_a_card_that_flaps_twice_within_ten_minutes_is_picked_for_one_run_only(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None, 'firstSeen': iso(NOW + 700)})
    runs = [{'keys': [KEY], 'startedAt': iso(NOW + 400), 'outcome': 'done', 'trigger': 'cards'}]

    # when
    second_flap = picked(store, routes, NOW + 800, runs=runs, at=NOW + 700)

    # then
    assert second_flap == []


def test_a_fold_eligible_refired_card_inside_the_cooldown_is_not_picked_in_shadow_mode(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes, {'triage': None, 'triagedBy': None})
    ran = [{'keys': [KEY], 'startedAt': iso(NOW - 3600), 'outcome': 'done', 'trigger': 'cards'}]

    # when
    shadow = picked(store, routes, NOW + 600, runs=ran, mode='shadow')
    live = picked(store, routes, NOW + 600, runs=ran)

    # then
    assert shadow == [] and live == [KEY]


def test_a_held_card_is_posted_by_the_periodic_release_with_no_card_change_and_after_a_restart(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)
    routes.deliver([store.anomaly(KEY)], NOW + 360)
    restarted = business(store, t)

    # when
    early = restarted.release(NOW + 900)
    late = restarted.release(NOW + 300 + 31 * 60)

    # then
    assert early == 0 and late == 1 and len(t.calls) == 2


def test_the_periodic_release_does_nothing_when_no_card_is_held(store: Store):
    # given
    t = Transport()
    routes = business(store, t)
    saved(store, host_card())

    # when
    sent = routes.release(NOW + 900)

    # then
    assert sent == 0 and t.calls == []


def held_rows(store: Store) -> list[dict]:
    return [r for r in store.route_retries() if r.get('reason') == 'waiting for the investigation']


def hold(store: Store, t: Transport) -> Routes:
    routes = business(store, t)
    post_host(store, routes)
    routes.deliver([store.anomaly(KEY)], NOW + 360)
    return routes


def test_a_hold_for_a_card_that_no_longer_exists_is_cleared_by_the_first_release(store: Store):
    # given
    t = Transport()
    routes = hold(store, t)
    store.anomalies.delete_one({'_id': KEY})

    # when
    first = routes.release(NOW + 900)
    again = routes.release(NOW + 960)

    # then
    assert first == 0 and again == 0 and held_rows(store) == [] and len(t.calls) == 1


@pytest.mark.parametrize('change', [{'muted': 'x'}, {'triage': 'handled', 'triagedBy': 'alice@example.com'}, {'status': 'cleared', 'clearedAt': iso(NOW + 500)}])
def test_a_hold_long_past_the_wait_for_a_card_closed_meanwhile_posts_nothing_and_is_cleared(store: Store, change):
    # given
    t = Transport()
    routes = hold(store, t)
    st = store.load()
    for a in st['anomalies']:
        if a['key'] == KEY:
            a.update(change)
    store.save(st, None)

    # when
    sent = routes.release(NOW + 2 * 3600)
    again = routes.release(NOW + 2 * 3600 + 60)

    # then
    assert sent == 0 and again == 0 and held_rows(store) == [] and len(t.calls) == 1


def test_a_hold_long_past_the_wait_for_a_card_still_due_posts_once(store: Store):
    # given
    t = Transport()
    routes = hold(store, t)

    # when
    sent = routes.release(NOW + 2 * 3600)
    again = routes.release(NOW + 2 * 3600 + 60)

    # then
    assert sent == 1 and again == 0 and len(t.calls) == 2 and held_rows(store) == []


def test_two_releases_racing_for_the_same_held_card_post_it_once(store: Store):
    # given
    t = Transport()
    routes = hold(store, t)
    other = business(store, t)

    # when
    first = routes.release(NOW + 2 * 3600)
    second = other.release(NOW + 2 * 3600)
    stale = other.deliver([store.anomaly(KEY) | {'teamsPosts': []}], NOW + 2 * 3600)

    # then
    assert first == 1 and second == 0 and stale == 0 and len(t.calls) == 2


def test_a_held_card_is_posted_when_its_route_is_edited_during_the_hold(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = business(store, t)
    post_host(store, routes)
    routes.deliver([store.anomaly(KEY)], NOW + 360)
    edited = {r.id: NOW + 600 for r in routes.routes()}
    monkeypatch.setattr(routes, 'marks', lambda live, now, cards=(): edited)

    # when
    late = routes.release(NOW + 300 + 31 * 60)

    # then
    assert late == 1 and len(t.calls) == 2
