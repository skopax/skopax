import pytest

from tests.test_engine import CART, NOW, ago, seeded, waiting
from tests.test_follow_ups import EVIDENCE, H, KEY, OTHER, Posts, card, follow, pod, reviews, tunables, waiting_card
from tests.test_quiet_close import FRIDAY_22, MONDAY_10, taken
from skopax import followup
import dataclasses
from fastapi.testclient import TestClient
from tests.conftest import settings
from skopax.app import create_app
from skopax.investigator import Investigator
from skopax.followup import zone_of
from skopax.engine import apply, iso
from skopax.store import Store

NO_CHECKS = {
    'the investigator off': dict(on=False),
    'shadow mode': dict(mode='shadow'),
    'a stopped investigator': dict(halted='stopped'),
    'a settle cap of zero': dict(investigate_settle_max_per_day=0),
}


def test_the_daily_dollar_limit_keeps_the_hold(store: Store):
    # given
    seeded(store, waiting_card(cleared_h=7, followUp=follow(set_h=8)), taken(OTHER, followUp=follow(set_h=8)))
    p = pod(store, halted='capped')
    can = followup.checks_can_run(p.investigator, p.settings(), NOW)

    # when
    apply(store, [], NOW, auto_resolve_hours=6, follow_up_days=7, checks_run=can)
    got = p.run_once()

    # then
    assert can is True and card(store).get('triage') != 'handled' and got['quiet'] == []


def settle_card(**extra) -> dict:
    return waiting_card(KEY, cleared_h=30, triage='progress', owner='alice@example.com', **extra)


def due(c: dict, now: float, business: bool = False) -> bool:
    s = tunables(business_days=business)
    return followup.settle_due(c, {c['key']: c}, {}, now, s, (), zone_of(business))


def with_keeps(c: dict, keeps: int, checked: float) -> dict:
    start = followup.settle_start(c)
    return c | {'followUp': {'checkedAt': iso(checked), 'keeps': keeps, 'keepsFrom': iso(start)}}


@pytest.mark.parametrize('why', sorted(NO_CHECKS))
def test_a_stopped_card_with_a_fresh_done_condition_closes_after_its_window_when_no_check_can_run(store: Store, why: str):
    # given
    seeded(store, waiting_card(cleared_h=7, followUp=follow(set_h=8)))
    pod_kwargs = NO_CHECKS[why]
    p = pod(store, **pod_kwargs)
    can = followup.checks_can_run(p.investigator, p.settings(), NOW)

    # when
    apply(store, [], NOW, auto_resolve_hours=6, follow_up_days=7, checks_run=can)

    # then
    assert can is False and card(store)['triage'] == 'handled'


def test_a_stopped_card_with_a_fresh_done_condition_still_waits_while_the_investigator_is_live(store: Store):
    # given
    seeded(store, waiting_card(cleared_h=7, followUp=follow(set_h=8)))
    p = pod(store)
    can = followup.checks_can_run(p.investigator, p.settings(), NOW)

    # when
    apply(store, [], NOW, auto_resolve_hours=6, follow_up_days=7, checks_run=can)

    # then
    assert can is True and card(store).get('triage') != 'handled'


def test_the_hold_is_kept_by_default_for_existing_callers(store: Store):
    # given
    seeded(store, waiting_card(cleared_h=7, followUp=follow(set_h=8)))

    # when
    apply(store, [], NOW, auto_resolve_hours=6, follow_up_days=7)

    # then
    assert card(store).get('triage') != 'handled'


@pytest.mark.parametrize('why', sorted(NO_CHECKS))
def test_a_taken_card_with_a_fresh_done_condition_is_closed_quietly_when_no_check_can_run(store: Store, why: str):
    # given
    seeded(store, taken(followUp=follow(set_h=8)))

    # when
    got = pod(store, **NO_CHECKS[why]).run_once()

    # then
    assert got['quiet'] == [KEY]


def test_a_taken_card_with_a_fresh_done_condition_waits_while_the_investigator_is_live(store: Store):
    # given
    seeded(store, taken(followUp=follow(set_h=8)))

    # when
    got = pod(store).run_once()

    # then
    assert got['quiet'] == []


def test_a_keep_open_press_still_blocks_the_quiet_close_when_no_check_can_run(store: Store):
    # given
    seeded(store, taken(followUp=follow(set_h=8, keptAt=ago(10 * H), keptBy='alice@example.com')))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_a_keeping_note_still_blocks_the_quiet_close_when_no_check_can_run(store: Store):
    # given
    seeded(store, taken(followUp=follow(set_h=8)))
    store.note(KEY, 'Keep this open, the ad still points at the old page', by='person')

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_an_ai_keep_verdict_still_blocks_the_quiet_close_when_no_check_can_run(store: Store):
    # given
    seeded(store, taken(followUp=follow(set_h=8, checkedAt=ago(H), lastResult='keep')))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_the_daily_count_cap_does_not_lift_the_hold(store: Store):
    # given
    seeded(store, waiting_card(OTHER, cleared_h=7, triage='progress', owner='alice@example.com'), taken(followUp=follow(set_h=8)))
    p = pod(store, investigate_settle_max_per_day=1)
    p.run_once()

    # when
    again = pod(store, investigate_settle_max_per_day=1).run_once()

    # then
    assert len(reviews(store)) == 1 and again['quiet'] == [] and followup.checks_can_run(p.investigator, p.settings(), NOW) is True


def test_an_investigator_that_cannot_be_asked_keeps_the_hold():
    # given
    class Broken:
        enabled = True
        mode = 'live'

        def why_halted(self, now):
            raise RuntimeError('down')

    # when
    got = followup.checks_can_run(Broken(), tunables(), NOW)

    # then
    assert got is True


@pytest.mark.parametrize('keeps,hours', [(0, 6), (1, 12), (2, 24), (3, 48), (4, 96), (5, 96), (9, 96)])
def test_the_settle_review_interval_doubles_with_each_keep_up_to_96_hours(keeps: int, hours: int):
    # given
    c = settle_card()

    # when
    just_before = due(with_keeps(c, keeps, NOW - hours * H + 60), NOW)
    on_time = due(with_keeps(c, keeps, NOW - hours * H), NOW)

    # then
    assert just_before is False and on_time is True


def test_a_keep_count_from_an_older_wait_start_is_ignored():
    # given
    c = settle_card()
    stale = c | {'followUp': {'checkedAt': iso(NOW - 7 * H), 'keeps': 4, 'keepsFrom': iso(NOW - 90 * H)}}

    # when
    got = due(stale, NOW)

    # then
    assert got is True


def test_repeated_keep_and_ticket_verdicts_are_counted_for_the_wait(store: Store):
    # given
    seeded(store, settle_card())
    p = pod(store)

    # when
    p.verdict(KEY, 'settle', 'keep', EVIDENCE, None, 'run-1')
    one = dict(card(store)['followUp'])
    p.verdict(KEY, 'settle', 'ticket', 'OPS-123 is still open', None, 'run-2')
    two = dict(card(store)['followUp'])

    # then
    assert (one['keeps'], two['keeps']) == (1, 2) and one['keepsFrom'] == two['keepsFrom'] == iso(followup.settle_start(card(store)))


def test_a_reopened_card_starts_again_at_the_base_interval(store: Store):
    # given
    seeded(store, settle_card())
    p = pod(store)
    p.verdict(KEY, 'settle', 'keep', EVIDENCE, None, 'run-1')
    p.verdict(KEY, 'settle', 'keep', EVIDENCE, None, 'run-2')
    store.anomalies.update_one({'_id': KEY}, {'$set': {'reopenedAt': iso(NOW - 8 * H), 'followUp.checkedAt': iso(NOW - 7 * H)}})

    # when
    again = due(card(store), NOW)
    p.verdict(KEY, 'settle', 'keep', EVIDENCE, None, 'run-3')

    # then
    assert again is True and card(store)['followUp']['keeps'] == 1


def test_a_closing_verdict_resets_the_count(store: Store):
    # given
    seeded(store, settle_card())
    p = pod(store, slack=Posts())
    p.verdict(KEY, 'settle', 'keep', EVIDENCE, None, 'run-1')

    # when
    p.verdict(KEY, 'settle', 'no_action', EVIDENCE, None, 'run-2')

    # then
    fu = card(store)['followUp']
    assert fu.get('keeps') is None and fu.get('keepsFrom') is None and fu.get('closeAt')


def test_a_verify_check_keeps_its_interval_and_does_not_count(store: Store):
    # given
    seeded(store, waiting_card(followUp=follow(set_h=30, checkedAt=ago(7 * H)), owner='alice@example.com'))
    p = pod(store)

    # when
    p.verdict(KEY, 'verify', 'not_done', EVIDENCE, None, 'run-1')
    got = card(store)['followUp']

    # then
    assert 'keeps' not in got and followup.verify_state(card(store) | {'followUp': got | {'checkedAt': ago(7 * H)}}, NOW, 6, 7) == 'due'
    assert followup.verify_state(card(store) | {'followUp': got | {'checkedAt': ago(5 * H)}}, NOW, 6, 7) is None


def test_the_backoff_counts_business_time_so_a_weekend_does_not_count():
    # given
    c = waiting_card(KEY, cleared_h=0, triage='progress', owner='alice@example.com') | {'clearedAt': iso(FRIDAY_22 - 30 * H)}
    c = with_keeps(c, 1, FRIDAY_22)

    # when
    early = due(c, MONDAY_10 - 3 * H, business=True)
    raw = due(c, MONDAY_10 - 3 * H, business=False)
    late = due(c, MONDAY_10 + 6 * H, business=True)

    # then
    assert early is False and raw is True and late is True


def server_pass(store: Store, monkeypatch, live: bool) -> dict:
    if live:
        monkeypatch.setattr(Investigator, 'enabled', property(lambda self: True))
        monkeypatch.setattr(Investigator, 'why_halted', lambda self, now: None)
    s = dataclasses.replace(settings(), auto_resolve_hours_warn=6, auto_resolve_hours_high=6, auto_resolve_hours_crit=6, investigate_mode='live' if live else 'off')
    with TestClient(create_app(s, store)) as c:
        c.app.state.server_apply([], NOW, None)
    return store.anomaly(CART)


def test_the_server_pass_closes_a_card_with_a_fresh_done_condition_when_the_investigator_is_off(store: Store, monkeypatch):
    # given
    seeded(store, waiting(CART, cleared=7 * H, followUp=follow(set_h=8)))

    # when
    got = server_pass(store, monkeypatch, live=False)

    # then
    assert got['triage'] == 'handled'


def test_the_server_pass_still_holds_that_card_while_the_investigator_is_live(store: Store, monkeypatch):
    # given
    seeded(store, waiting(CART, cleared=7 * H, followUp=follow(set_h=8)))

    # when
    got = server_pass(store, monkeypatch, live=True)

    # then
    assert got.get('triage') is None
