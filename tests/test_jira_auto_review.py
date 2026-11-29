import pytest

from skopax import followup, jiraauto, warndigest
from skopax.autoassign import open_and_free
from skopax.engine import acted_on, auto_resolve
from skopax.information import human_ticket
from tests.test_engine import NOW as ENGINE_NOW, OLD, ago, waiting, DAY

AUTO = {'state': 'done', 'issue': 'OPS-5', 'at': '2026-10-17T09:00:00Z', 'tries': 1}
EVENT = {'kind': 'event', 'what': 'the 10:00 push campaign send', 'firstSeen': ago(7200)}


@pytest.fixture(autouse=True)
def calm_heartbeat(monkeypatch):
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)


@pytest.fixture
def real_heartbeat(monkeypatch):
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 3 * jiraauto.PERIOD)


class Clock:
    def __init__(self, now: float = 0.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


def timed(pod):
    clock = Clock()
    pod.clock = clock
    run, observe = pod.run_once, pod.observe

    def run_once(now):
        clock.now = now
        return run(now)

    def watch(settings, now=None):
        clock.now = clock.now if now is None else now
        return observe(settings, now)

    pod.run_once, pod.observe = run_once, watch
    return pod


def timed_on(store, jira, at):
    from tests.test_jira_auto import auto, conf
    pod = timed(auto(store, jira, conf()))
    pod.observe(pod.settings(), at)
    return pod


def card(**extra) -> dict:
    return {'key': 'log|a|ERROR|x', 'sev': 'warn', 'status': 'open', 'svc': 'checkout-service', 'firstSeen': '2026-10-17T08:00:00Z', **extra}


def test_only_a_ticket_a_person_set_counts_as_a_human_ticket():
    # then
    assert human_ticket(card(ticket='OPS-5')) is True
    assert human_ticket(card(ticket='OPS-5', jiraAuto=AUTO)) is False
    assert human_ticket(card(ticket='OPS-9', jiraAuto=AUTO)) is True
    assert human_ticket(card(ticket='OPS-5', jiraAuto={**AUTO, 'state': 'claimed'})) is True
    assert human_ticket(card()) is False


def test_an_automatic_ticket_does_not_make_a_card_acted_on():
    # then
    assert acted_on(card(ticket='OPS-5', jiraAuto=AUTO)) is False
    assert acted_on(card(ticket='OPS-5')) is True


def test_an_automatic_ticket_still_leaves_the_card_free_for_round_robin_assignment():
    # then
    assert open_and_free(card(sev='high', ticket='OPS-5', jiraAuto=AUTO)) is True
    assert open_and_free(card(sev='high', ticket='OPS-5')) is False


def test_an_automatically_ticketed_warning_card_stays_in_the_digest():
    # given
    auto = card(ticket='OPS-5', jiraAuto=AUTO)
    manual = card(key='log|b|ERROR|y', ticket='OPS-6')

    # then
    assert [a['key'] for a in warndigest.waiting([auto, manual])] == ['log|a|ERROR|x']


def test_an_automatic_ticket_does_not_end_the_event_grace_of_a_cleared_card():
    # given
    auto = waiting('log|a|ERROR|auto', OLD, cause=EVENT, ticket='OPS-5', jiraAuto=AUTO)
    manual = waiting('log|b|ERROR|manual', OLD, cause=EVENT, ticket='OPS-6')

    # when
    done = [d['key'] for d in auto_resolve({'anomalies': [auto, manual]}, ENGINE_NOW, 72)]

    # then
    assert done == ['log|b|ERROR|manual']


def test_an_automatic_ticket_does_not_change_the_follow_up_basis_but_a_manual_one_does():
    # then
    assert followup.basis(card(ticket='OPS-5', jiraAuto=AUTO)) == followup.basis(card())
    assert followup.basis(card(ticket='OPS-5')) != followup.basis(card())


def test_the_round_robin_claim_accepts_an_automatically_ticketed_card_but_not_a_manual_one(store):
    # given
    from tests.conftest import anomaly, state
    store.save_state(state(anomaly('log|a|ERROR|auto', 'high', ticket='OPS-5', jiraAuto=AUTO), anomaly('log|b|ERROR|manual', 'high', ticket='OPS-6')), None)

    # when
    auto = store.claim_auto_assign('log|a|ERROR|auto', 'Alice', {'by': 'system', 'at': 'x'}, {'tag': 't', 'at': 'x'})
    manual = store.claim_auto_assign('log|b|ERROR|manual', 'Alice', {'by': 'system', 'at': 'x'}, {'tag': 't', 'at': 'x'})

    # then
    assert auto is not None and manual is None


def test_a_flip_nobody_observed_does_not_ticket_the_cards_of_the_off_window(store, real_heartbeat):
    # given
    from tests.test_jira_auto import AT, KEY, FakeJira, auto, conf, opened, saved, switched_on, NOW
    saved(store, opened(KEY, minutes=30))
    jira = FakeJira()
    first = timed_on(store, jira, NOW)
    first.run_once(NOW + 60)
    restarted = timed(auto(store, jira, conf()))

    # when
    restarted.run_once(AT)
    swept = restarted.run_once(AT + 700)

    # then
    assert (swept, jira.calls) == (0, 0)


def test_a_card_opened_after_a_pass_that_found_the_heartbeat_stale_is_still_ticketed(store, real_heartbeat):
    # given
    from tests.test_jira_auto import AT, KEY, FakeJira, auto, conf, opened, saved, switched_on, NOW
    jira = FakeJira()
    timed_on(store, jira, NOW).run_once(NOW + 60)
    restarted = timed(auto(store, jira, conf()))
    restarted.run_once(AT)
    saved(store, opened(KEY, minutes=-1, firstSeen=iso_of(AT + 10)))

    # when
    swept = sum(restarted.run_once(AT + n * 60) for n in range(1, 13))

    # then
    assert swept == 1


def test_a_pod_that_keeps_passing_never_moves_the_start_moment(store, real_heartbeat):
    # given
    from tests.test_jira_auto import FakeJira, switched_on, NOW
    made = timed_on(store, FakeJira(), NOW)
    since = store.jira_auto_state()['since']

    # when
    for n in range(1, 8):
        made.run_once(NOW + n * 60)

    # then
    assert store.jira_auto_state()['since'] == since


def iso_of(t: float) -> str:
    from skopax.engine import iso
    return iso(t)


def test_a_failing_jira_auto_observer_does_not_stop_the_sso_watch_and_the_other_way_round(store):
    # given
    from skopax.app import create_app
    from tests.conftest import settings
    import dataclasses
    app = create_app(dataclasses.replace(settings(), sso_on=False), store)
    live = app.state.live
    advanced, observed = [], []
    live.tunables.advance = lambda *a, **k: advanced.append(a)
    app.state.jira_auto.observe = lambda current: (_ for _ in ()).throw(RuntimeError('observer down'))

    # when
    live.watch(live.current())

    # then
    assert len(advanced) == 1

    # given
    live.tunables.advance = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('sso down'))
    app.state.jira_auto.observe = lambda current: observed.append(current)

    # when
    live.watch(live.current())

    # then
    assert len(observed) == 1


def kit():
    from tests import test_jira_auto as t
    return t


def test_a_claim_loses_to_an_earlier_claim_even_when_its_pre_check_read_a_stale_card(store):
    # given
    t = kit()
    t.saved(store, t.opened())
    stale = store.anomalies.find_one({'_id': t.KEY}, {'jiraAuto': 1})
    assert store.claim_jira_auto(t.KEY, 'pod-a', t.iso(t.AT), t.iso(t.AT))
    store.anomalies.find_one = lambda *a, **k: stale

    # when
    second = store.claim_jira_auto(t.KEY, 'pod-b', t.iso(t.AT), t.iso(t.AT))

    # then
    assert second is None


def test_a_manual_ticket_that_lands_while_the_create_is_in_flight_is_kept_and_the_task_is_flagged(store):
    # given
    t = kit()
    t.saved(store, t.opened())
    links = t.FakeBacklinks()

    class Racing(t.FakeJira):
        def create_issue(self, fields):
            store.triage(t.KEY, 'progress', ticket='OPS-99', owner='alice@example.com')
            return super().create_issue(fields)

    made = t.switched_on(store, Racing(), backlinks=links)

    # when
    made.run_once(t.AT)
    card = store.anomaly(t.KEY)

    # then
    assert card['ticket'] == 'OPS-99' and card['jiraAuto']['state'] == 'orphan' and card['jiraAuto']['issue'] == 'OPS-121'
    lines = t.lines(store)
    assert not any('created automatically' in line for line in lines) and any('OPS-121' in line and 'OPS-99' in line and 'duplicate' in line for line in lines)
    assert links.sent == []


@pytest.mark.parametrize('field', ['reopenedAt', 'backAfterResolve'])
def test_a_card_reopened_after_the_switch_qualifies_but_one_reopened_before_does_not(store, field):
    # given
    t = kit()
    t.saved(store, t.opened(t.KEY, minutes=900, **{field: t.iso(t.AT - 700)}), t.opened(t.OTHER, minutes=900, **{field: t.iso(t.AT - 7000)}))
    jira = t.FakeJira()
    made = t.switched_on(store, jira, at=t.AT - 1800)

    # when
    made.run_once(t.AT)

    # then
    assert store.anomaly(t.KEY)['ticket'] == 'OPS-121' and store.anomaly(t.OTHER).get('ticket') is None


@pytest.mark.parametrize('host', [{'status': 'cleared'}, {'sev': 'info'}])
def test_a_child_whose_host_is_cleared_or_only_information_is_not_merged(store, host):
    # given
    t = kit()
    t.saved(store, {**t.opened('host', minutes=12), **host}, t.opened(t.KEY, parent='host'))
    jira = t.FakeJira()
    made = t.switched_on(store, jira)

    # when
    made.run_once(t.AT)

    # then
    assert store.anomaly(t.KEY)['ticket'] == 'OPS-121'


def test_the_jira_links_sweep_leaves_a_card_alone_while_its_task_is_being_created(store):
    # given
    t = kit()
    from tests.conftest import jira_links
    from tests.test_jiralinks import FakeJira as LinkJira, issue
    t.saved(store, t.opened(jiraAuto={'state': 'claimed', 'at': t.iso(t.AT), 'by': 'pod', 'tries': 0}))
    seen = LinkJira([issue('OPS-5', 'In Development', f'{t.BASE}/#a=log%7Ccheckout-service%7CERROR%7Cretry', 'Oscar Green')])

    # when
    linked = jira_links(store, seen).run_once()

    # then
    assert linked == [] and not store.anomaly(t.KEY).get('triage')


def test_a_card_held_back_hour_after_hour_gets_one_capped_note(store):
    # given
    t = kit()
    third = 'log|checkout-service|ERROR|third'
    t.saved(store, t.opened(t.KEY, minutes=12), t.opened(t.OTHER, minutes=11), t.opened(third, minutes=10))
    made = t.switched_on(store, t.FakeJira(), t.conf(jira_auto_hourly_cap=1))

    # when
    for hour in range(3):
        for minute in range(0, 60, 10):
            made.run_once(t.AT + hour * 3700 + minute * 60)
    notes = [line for line in t.lines(store, third) if 'hourly' in line]

    # then
    assert len(notes) == 1 and store.anomaly(third)['ticket']


def test_hourly_counters_older_than_two_days_are_pruned(store):
    # given
    t = kit()
    t.saved(store, t.opened())
    old = 'jira-auto-hour:' + __import__('skopax.jiraauto', fromlist=['x']).hour_of(t.AT - 3 * 86400)
    store.counters.insert_one({'_id': old, 'n': 4})
    made = t.switched_on(store, t.FakeJira())

    # when
    made.run_once(t.AT)

    # then
    assert store.counters.find_one({'_id': old}) is None
    assert store.counters.find_one({'_id': 'jira-auto-hour:' + __import__('skopax.jiraauto', fromlist=['x']).hour_of(t.AT)}) is not None


@pytest.mark.parametrize('status', [401])
def test_a_credentials_refusal_pauses_the_sweep_and_the_cards_are_tried_again_when_it_works(store, status):
    # given
    t = kit()
    from skopax.plugins.jira.client import CreateRefused
    t.saved(store, t.opened(t.KEY, minutes=12), t.opened(t.OTHER, minutes=11))
    jira = t.FakeJira([CreateRefused('Jira answered HTTP 403', status, [])])
    made = t.switched_on(store, jira)

    # when
    first = made.run_once(t.AT)
    held = made.status(t.AT + 1)
    soon = made.run_once(t.AT + 60)
    cards = [store.anomaly(k) for k in (t.KEY, t.OTHER)]
    calls = jira.calls
    later = made.run_once(t.AT + 1500)

    # then
    assert (first, soon, calls) == (0, 0, 1)
    assert 'paused' in held['problem'] and all(c['jiraAuto']['state'] != 'refused' for c in cards if c.get('jiraAuto'))
    assert later == 2 and made.status(t.AT + 1501)['problem'] is None


def test_other_client_errors_still_refuse_the_one_card_and_leave_the_sweep_running(store):
    # given
    t = kit()
    from skopax.plugins.jira.client import CreateRefused
    t.saved(store, t.opened(t.KEY, minutes=12), t.opened(t.OTHER, minutes=11))
    jira = t.FakeJira([CreateRefused('Jira answered HTTP 400: summary: required', 400, ['summary'])])
    made = t.switched_on(store, jira)

    # when
    swept = made.run_once(t.AT)

    # then
    assert swept == 1 and store.anomaly(t.KEY)['jiraAuto']['state'] == 'refused' and store.anomaly(t.OTHER)['ticket'] == 'OPS-121'


def test_the_status_counts_the_backlog_without_loading_each_card_or_its_host(store, monkeypatch):
    # given
    t = kit()
    t.saved(store, t.opened('host', minutes=900, firstSeen=t.iso(t.NOW - 9000)), *[t.opened(f'log|checkout-service|ERROR|c{n}', minutes=900, parent='host', firstSeen=t.iso(t.NOW - 9000)) for n in range(5)],
            t.opened(t.KEY, minutes=900, firstSeen=t.iso(t.NOW - 9000)))
    made = t.switched_on(store, t.FakeJira(), at=t.AT - 60)
    monkeypatch.setattr(store, 'anomaly', lambda key: (_ for _ in ()).throw(AssertionError('one card read')))

    # when
    status = made.status(t.AT)

    # then
    assert status['backlog'] == 2


def test_a_running_pod_that_missed_its_passes_for_a_while_moves_the_start_moment_on_its_next_pass(store, real_heartbeat):
    # given
    t = kit()
    t.saved(store, t.opened(t.KEY, minutes=30))
    jira = t.FakeJira()
    made = timed_on(store, jira, t.NOW)
    made.run_once(t.NOW + 60)

    # when
    swept = made.run_once(t.AT)
    later = made.run_once(t.AT + 700)

    # then
    assert (swept, later, jira.calls) == (0, 0, 0)


def test_a_pod_that_starts_after_a_gap_moves_the_start_moment_when_it_first_sees_the_setting(store, real_heartbeat):
    # given
    t = kit()
    first = timed_on(store, t.FakeJira(), t.NOW)
    first.run_once(t.NOW + 60)
    restarted = timed(t.auto(store, t.FakeJira(), t.conf()))

    # when
    restarted.observe(restarted.settings(), t.AT)

    # then
    assert store.jira_auto_state()['since'] == t.iso(t.AT)


def test_a_slow_pass_keeps_its_heartbeat_current_so_another_pod_never_sees_it_stale(store, real_heartbeat):
    # given
    t = kit()
    t.saved(store, t.opened(t.KEY, minutes=1), t.opened(t.OTHER, minutes=1))
    clock = Clock(t.AT - 120)

    class Slow(t.FakeJira):
        def create_issue(self, fields):
            clock.now += 400
            return super().create_issue(fields)

    slow = t.auto(store, Slow(), t.conf(jira_auto_wait_minutes=0), clock=clock)
    slow.observe(slow.settings(), t.AT - 120)
    since = store.jira_auto_state()['since']
    other = t.auto(store, t.FakeJira(), t.conf())
    clock.now = t.AT - 60

    # when
    made = slow.run_once(t.AT - 60)
    other.observe(other.settings(), clock.now + 60)

    # then
    assert made == 2 and store.jira_auto_state()['since'] == since


def test_a_task_whose_card_vanished_before_the_orphan_check_still_gets_its_note(store, monkeypatch):
    # given
    from skopax.store import NotFound
    t = kit()
    t.saved(store, t.opened())
    made = t.switched_on(store, t.FakeJira())
    monkeypatch.setattr(store, 'finish_jira_auto', lambda *a, **k: False)
    monkeypatch.setattr(store, 'anomaly', lambda key: (_ for _ in ()).throw(NotFound('gone')))

    # when
    made.run_once(t.AT)

    # then
    assert any('OPS-121' in line and 'duplicate' in line for line in t.lines(store))
    assert store.anomalies.find_one({'_id': t.KEY})['jiraAuto']['state'] == 'orphan'


def test_a_forbidden_create_refuses_the_card_at_once_and_the_sweep_goes_on(store):
    # given
    t = kit()
    from skopax.plugins.jira.client import CreateRefused
    t.saved(store, t.opened(t.KEY, minutes=12), t.opened(t.OTHER, minutes=11))
    jira = t.FakeJira([CreateRefused('Jira answered HTTP 403', 403, [])])
    made = t.switched_on(store, jira)

    # when
    swept = made.run_once(t.AT)
    made.run_once(t.AT + 5000)

    # then
    assert swept == 1 and store.anomaly(t.KEY)['jiraAuto']['state'] == 'refused' and jira.calls == 2
    assert any('not created' in line for line in t.lines(store)) and not store.jira_auto_state().get('paused')


def test_a_card_whose_credentials_keep_being_refused_is_refused_after_eight_pauses_and_the_sweep_goes_on(store):
    # given
    t = kit()
    from skopax.plugins.jira.client import CreateRefused
    t.saved(store, t.opened(t.KEY, minutes=12))
    jira = t.FakeJira([CreateRefused('Jira answered HTTP 401', 401, [])] * 8)
    made = t.switched_on(store, jira)

    # when
    for n in range(7):
        made.run_once(t.AT + n * 1000)
    during = store.anomaly(t.KEY)['jiraAuto']['state']
    paused = made.status(t.AT + 6500)['problem']
    t.saved(store, t.opened(t.KEY, minutes=12, jiraAuto=store.anomaly(t.KEY)['jiraAuto']), t.opened(t.OTHER, minutes=11))
    made.run_once(t.AT + 8000)
    card = store.anomaly(t.KEY)

    # then
    assert during == 'retry' and 'paused' in paused
    assert card['jiraAuto']['state'] == 'refused' and 'repeatedly' in card['jiraAuto']['reason'] and any('use Create task' in line for line in t.lines(store))
    assert jira.calls == 9 and store.anomaly(t.OTHER)['ticket'] == 'OPS-121'


def test_the_status_says_paused_only_while_the_pause_is_still_in_force(store):
    # given
    t = kit()
    from skopax.plugins.jira.client import CreateRefused
    t.saved(store, t.opened(t.KEY, minutes=12))
    made = t.switched_on(store, t.FakeJira([CreateRefused('Jira answered HTTP 401', 401, [])]))
    made.run_once(t.AT)
    retry = store.jira_auto_state()['paused']['retryAt']

    # when
    during = made.status(t.AT + 100)['problem']
    after = made.status(t.AT + 901)['problem']

    # then
    assert retry and 'paused' in during
    assert after is None or 'paused' not in after
