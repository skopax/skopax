import pytest

from tests.test_engine import NOW, ago, seeded, stored
from tests.test_follow_ups import H, KEY, OTHER, Posts, card, follow, pod, reviews, waiting_card
from skopax import engine, followup
from skopax.engine import iso, merge
from skopax.store import Store

FRIDAY_22 = 1_792_188_000.0
MONDAY_10 = FRIDAY_22 + 60 * H
TUESDAY_06 = FRIDAY_22 + 80 * H
REASON = 'did not recur for 18 hours after it stopped'


def taken(key: str = KEY, cleared_h: float = 20, **extra) -> dict:
    base = dict(triage='progress', triagedAt=ago((cleared_h + 1) * H), owner='alice@example.com')
    return waiting_card(key, cleared_h=cleared_h) | base | extra


def quiet_texts(store: Store, key: str = KEY) -> list[str]:
    return [r['text'] for r in store.card_activity(key, 20)]


def test_a_taken_stopped_card_is_announced_and_then_closed_with_the_investigator_off(store: Store):
    # given
    slack = Posts()
    seeded(store, taken())

    # when
    got = pod(store, on=False, slack=slack).run_once()
    announced = card(store)
    notes = store.notices_of('alice', 10)
    closed = pod(store, now=NOW + 6 * H + 60, on=False, slack=slack).run_once()
    done = card(store)

    # then
    assert got['quiet'] == [KEY] and closed['closed'] == [KEY]
    assert announced['followUp']['closeAt'] == iso(NOW + 6 * H) and announced['followUp']['lastEvidence'] == REASON
    assert announced['followUp']['closeRef'] == 'Auto-closed: ' + REASON and announced['followUp']['closeKind'] == 'fixed'
    assert 'lastResult' not in announced['followUp'] and 'checkedAt' not in announced['followUp']
    assert slack.sent[0]['thread_ts'] == '1.0' and 'Quiet since it stopped: ' + REASON in slack.sent[0]['text'] and 'Closing as Fixed at 14:00 UTC' in slack.sent[0]['text']
    assert any(b.get('type') == 'actions' for b in slack.sent[0]['blocks'])
    assert [n['kind'] for n in notes] == ['closing']
    assert (done['triage'], done['resolution']['kind'], done['resolution']['ref']) == ('handled', 'fixed', 'Auto-closed: ' + REASON)
    assert any(t.startswith('Quiet close: closes as Fixed at 14:00 UTC unless it fires again or a person acts') and REASON in t for t in quiet_texts(store))
    assert any(t.startswith('Closed as Fixed after the follow-up check') for t in quiet_texts(store))


def test_a_card_not_yet_past_three_windows_is_left_alone(store: Store):
    # given
    seeded(store, taken(cleared_h=17))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == [] and 'closeAt' not in (card(store).get('followUp') or {})


def test_the_wait_counts_from_the_take_when_that_is_later(store: Store):
    # given
    seeded(store, waiting_card(KEY, cleared_h=30, triage='progress', triagedAt=ago(10 * H), owner='alice@example.com'))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_the_wait_counts_from_the_latest_of_assignment_and_reopen(store: Store):
    # given
    seeded(store, taken(KEY, cleared_h=30, assigned={'email': 'alice@example.com', 'at': ago(10 * H)}), taken(OTHER, cleared_h=30, reopenedAt=ago(10 * H)))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_a_weekend_gap_does_not_count_with_business_days_on(store: Store):
    # given
    seeded(store, taken(KEY, clearedAt=iso(FRIDAY_22), triagedAt=iso(FRIDAY_22 - H)))

    # when
    monday = pod(store, now=MONDAY_10, on=False, business_days=True).run_once()
    calendar = pod(store, now=MONDAY_10, on=False, business_days=False).run_once()

    # then
    assert monday['quiet'] == [] and calendar['quiet'] == [KEY]


def test_with_business_days_on_it_waits_for_enough_business_hours_and_names_them(store: Store):
    # given
    seeded(store, taken(KEY, clearedAt=iso(FRIDAY_22), triagedAt=iso(FRIDAY_22 - H)))
    slack = Posts()

    # when
    got = pod(store, now=TUESDAY_06, on=False, business_days=True, slack=slack).run_once()

    # then
    assert got['quiet'] == [KEY]
    assert 'did not recur for 18 business hours after it stopped' in slack.sent[0]['text']


def test_nothing_is_announced_on_a_weekend_with_business_days_on(store: Store):
    # given
    seeded(store, taken(cleared_h=200))

    # when
    saturday = pod(store, on=False, business_days=True).run_once()
    plain = pod(store, on=False, business_days=False).run_once()

    # then
    assert saturday['quiet'] == [] and plain['quiet'] == [KEY]


SKIPS = {
    'a human ticket': dict(ticket='OPS-123'),
    'keep open pressed': dict(followUp={'keptAt': ago(10 * H), 'keptBy': 'alice@example.com'}),
    'a pending close': dict(followUp={'closeAt': iso(NOW + H), 'announced': {'at': ago(H)}}),
    'a pending done-condition': dict(followUp=follow()),
    'an unannounceable verdict': dict(followUp={'untold': True}),
    'an AI keep verdict after the wait start': dict(followUp={'lastResult': 'keep', 'checkedAt': ago(5 * H)}),
    'an AI ticket verdict after the wait start': dict(followUp={'lastResult': 'ticket', 'checkedAt': ago(5 * H)}),
    'an AI not-done verdict after the wait start': dict(followUp={'lastResult': 'not_done', 'checkedAt': ago(5 * H)}),
    'muted': dict(muted='noise'),
    'merged': dict(parent=OTHER),
    'already auto-resolved': dict(autoResolvedAt=ago(H)),
    'a no-action card': dict(triage='handled'),
    'unassigned and not taken': dict(triage=None),
    'an investigated card': dict(triage='investigating'),
    'an open card': dict(status='open'),
    'an info severity': dict(sev='info'),
}


@pytest.mark.parametrize('why', sorted(SKIPS))
def test_each_ineligible_card_is_skipped(store: Store, why: str):
    # given
    seeded(store, taken(KEY, **SKIPS[why]), taken(OTHER))

    # when
    got = pod(store).run_once()

    # then
    assert KEY not in got['quiet'] and OTHER in got['quiet']


def test_a_keeping_note_blocks_the_quiet_close(store: Store):
    # given
    seeded(store, taken())
    store.note(KEY, 'Keep this open, the ad still points at the old page', by='person')

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_a_muted_pattern_is_skipped(store: Store):
    # given
    seeded(store, taken())
    state = store.load()
    state['muted'] = [{'pattern': 'log|checkout-service|*', 'until': None, 'reason': 'noise', 'kind': 'mute', 'at': ago(H)}]
    store.save(state, None)

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_a_plug_in_kind_window_is_skipped(store: Store):
    # given
    seeded(store, taken())
    p = pod(store, on=False)
    p.windows = lambda: ((frozenset({'logs'}), 'log', 48),)

    # when
    got = p.run_once()

    # then
    assert got['quiet'] == []


def test_a_zero_window_is_skipped(store: Store):
    # given
    seeded(store, taken())

    # when
    got = pod(store, on=False, auto_resolve_hours_warn=0, auto_resolve_hours=0).run_once()

    # then
    assert got['quiet'] == []


def test_the_severity_window_decides_the_wait(store: Store):
    # given
    seeded(store, taken(KEY, cleared_h=8, sev='crit'), taken(OTHER, cleared_h=8))

    # when
    got = pod(store, on=False, auto_resolve_hours_crit=2, auto_resolve_hours_warn=6).run_once()

    # then
    assert got['quiet'] == [KEY]


def test_an_older_keep_verdict_before_the_wait_start_does_not_block(store: Store):
    # given
    seeded(store, taken(followUp={'lastResult': 'keep', 'checkedAt': ago(30 * H), 'owner': 'the vendor'}))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == [KEY]


def test_a_keep_verdict_before_a_reopen_makes_the_card_eligible_again(store: Store):
    # given
    seeded(store, taken(cleared_h=30, reopenedAt=ago(20 * H), followUp={'lastResult': 'keep', 'checkedAt': ago(25 * H)}))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == [KEY]


def test_a_card_nobody_can_be_told_about_is_skipped_silently(store: Store):
    # given
    seeded(store, taken(slackPost=None, owner=None))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == [] and 'closeAt' not in (card(store).get('followUp') or {})


def test_a_card_with_only_a_holder_gets_the_notice(store: Store):
    # given
    seeded(store, taken(slackPost=None))

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == [KEY] and [n['kind'] for n in store.notices_of('alice', 10)] == ['closing']


def test_the_settle_switch_off_stops_the_quiet_close_but_not_the_closes(store: Store):
    # given
    seeded(store, taken(OTHER), taken(KEY, cleared_h=19))
    pod(store, on=False, slack=Posts()).run_once()

    # when
    got = pod(store, now=NOW + 7 * H, on=False, settle_on=False).run_once()

    # then
    assert got['quiet'] == [] and sorted(got['closed']) == sorted([KEY, OTHER])


def test_the_switch_off_announces_nothing(store: Store):
    # given
    seeded(store, taken())

    # when
    got = pod(store, on=False, settle_on=False).run_once()

    # then
    assert got['quiet'] == [] and 'closeAt' not in (card(store).get('followUp') or {})


def test_a_card_with_a_review_action_open_is_skipped(store: Store):
    # given
    seeded(store, taken())
    store.add_action({'type': followup.REVIEW, 'flavor': 'settle', 'key': KEY, 'target': f'follow-ups:{KEY}', 'requestedBy': 'server', 'source': 'server', 'label': 'x'})

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_a_card_with_a_held_review_is_skipped(store: Store):
    # given
    seeded(store, taken())
    store.held_review_keys = lambda: {KEY}

    # when
    got = pod(store, on=False).run_once()

    # then
    assert got['quiet'] == []


def test_firing_again_after_the_announcement_cancels_the_close_with_the_investigator_off(store: Store):
    # given
    seeded(store, taken())
    pod(store, on=False).run_once()
    store.anomalies.update_one({'_id': KEY}, {'$set': {'status': 'open', 'lastSeen': iso(NOW + H)}})

    # when
    pod(store, now=NOW + 7 * H, on=False).run_once()

    # then
    assert card(store).get('triage') != 'handled' and 'closeAt' not in card(store)['followUp']
    assert any('cancelled' in t and 'fired again' in t for t in quiet_texts(store))


def test_a_person_acting_after_the_announcement_cancels_the_close_with_the_investigator_off(store: Store):
    # given
    seeded(store, taken())
    pod(store, on=False).run_once()
    store.triage(KEY, 'progress', owner='bob@example.com')

    # when
    pod(store, now=NOW + 7 * H, on=False).run_once()

    # then
    assert card(store)['triage'] == 'progress' and 'closeAt' not in card(store)['followUp']


def test_keep_open_after_the_announcement_stops_the_close_and_a_new_announcement(store: Store):
    # given
    seeded(store, taken())
    pod(store, on=False).run_once()
    store.keep_open(KEY, 'alice@example.com')

    # when
    later = pod(store, now=NOW + 7 * H, on=False).run_once()
    again = pod(store, now=NOW + 8 * H, on=False).run_once()

    # then
    assert card(store).get('triage') != 'handled' and later['quiet'] == [] and again['quiet'] == []


def test_the_cap_is_five_a_pass_oldest_first_and_the_rest_follow_next_pass(store: Store):
    # given
    keys = [f'log|svc{i}-api|ERROR|boom' for i in range(7)]
    seeded(store, *[taken(k, cleared_h=20 + i) for i, k in enumerate(keys)])

    # when
    first = pod(store, on=False).run_once()
    second = pod(store, now=NOW + 60, on=False).run_once()

    # then
    assert first['quiet'] == list(reversed(keys))[:5]
    assert second['quiet'] == list(reversed(keys))[5:]


def test_two_passes_in_the_same_hour_announce_a_card_once(store: Store):
    # given
    slack = Posts()
    seeded(store, taken())

    # when
    pod(store, on=False, slack=slack).run_once()
    store.follow_up_set(KEY, {'closeAt': None, 'announced': None})
    again = pod(store, now=NOW + 60, on=False, slack=slack).run_once()

    # then
    assert again['quiet'] == [] and len(slack.sent) == 1


def test_an_ai_announced_close_now_closes_with_the_investigator_off(store: Store):
    # given
    seeded(store, taken(followUp=follow()))
    p = pod(store)
    p.verdict(KEY, 'verify', 'fixed', 'GET https://example.com/old-path answered 301', None, 'run-1')

    # when
    got = pod(store, now=NOW + 7 * H, on=False).run_once()
    stopped = card(store)

    # then
    assert got['closed'] == [KEY] and stopped['triage'] == 'handled'


def test_an_ai_announced_close_closes_while_the_investigator_is_stopped_or_in_shadow(store: Store):
    # given
    seeded(store, taken(OTHER, followUp=follow()), taken(KEY, followUp=follow()))
    pod(store).verdict(KEY, 'verify', 'fixed', 'x', None, 'run-1')
    pod(store).verdict(OTHER, 'verify', 'fixed', 'x', None, 'run-2')

    # when
    got = pod(store, now=NOW + 7 * H, halted='stopped', mode='shadow').run_once()

    # then
    assert sorted(got['closed']) == sorted([KEY, OTHER]) and got['queued'] == []


def test_the_ai_checks_still_need_the_investigator(store: Store):
    # given
    seeded(store, waiting_card(KEY, cleared_h=7, triage='progress', owner='alice@example.com', followUp={}))

    # when
    off = pod(store, on=False).run_once()
    stopped = pod(store, halted='stopped').run_once()
    live = pod(store).run_once()

    # then
    assert off['queued'] == [] and stopped['queued'] == [] and live['queued'] == [KEY]
    assert [a['key'] for a in reviews(store)] == [KEY]


def test_a_quiet_announced_card_is_not_queued_for_a_review_in_the_same_pass(store: Store):
    # given
    seeded(store, taken())

    # when
    got = pod(store).run_once()

    # then
    assert got['quiet'] == [KEY] and got['queued'] == [] and reviews(store) == []


def test_a_quiet_close_whose_announcement_failed_is_announced_again_with_the_quiet_wording(store: Store):
    # given
    class Down(Posts):
        def post(self, payload):
            raise RuntimeError('slack down')

    seeded(store, taken(owner=None))
    pod(store, on=False, slack=Down()).run_once()
    slack = Posts()

    # when
    pod(store, now=NOW + 7 * H, on=False, slack=slack).run_once()

    # then
    assert len(slack.sent) == 1 and 'Quiet since it stopped' in slack.sent[0]['text']


@pytest.fixture
def catalogs():
    from skopax import locales as core_locales, messages

    messages.set_catalogs([(pack.lang, pack.messages) for pack in core_locales.packs()])
    yield messages
    messages.set_catalogs([])


def test_the_quiet_line_reads_in_german(catalogs):
    # when
    with catalogs.speaking('de'):
        text = catalogs.msg('slack.followup.quiet', evidence='x', at='14:00 UTC', who='')

    # then
    assert 'Quiet since' not in text and 'x' in text and '14:00 UTC' in text


def cancelled_by(store: Store, how: str) -> None:
    if how == 'severity':
        store.set_severity(KEY, 'high', 'bob@example.com')
    else:
        store.add_action({'type': 'ask', 'key': KEY, 'target': KEY, 'requestedBy': 'bob@example.com', 'source': 'web', 'label': 'x'})


@pytest.mark.parametrize('how', ['severity', 'ask'])
def test_a_close_a_person_cancelled_is_not_announced_again(store: Store, how: str):
    # given
    slack = Posts()
    seeded(store, taken())
    pod(store, on=False, slack=slack).run_once()
    cancelled_by(store, how)
    pod(store, now=NOW + 2 * H, on=False, slack=slack).run_once()

    # when
    hour = pod(store, now=NOW + 3 * H, on=False, slack=slack).run_once()
    day = pod(store, now=NOW + 30 * H, on=False, slack=slack).run_once()
    later = pod(store, now=NOW + 40 * H, on=False, slack=slack).run_once()

    # then
    assert hour['quiet'] == [] and day['quiet'] == [] and later['quiet'] == []
    assert len(slack.sent) == 1 and card(store).get('triage') != 'handled' and 'closeAt' not in card(store)['followUp']
    assert card(store)['followUp']['cancelled']['why'] == 'person'


def test_a_reopen_and_stop_after_the_cancel_makes_the_card_eligible_again(store: Store):
    # given
    slack = Posts()
    seeded(store, taken())
    pod(store, on=False, slack=slack).run_once()
    cancelled_by(store, 'ask')
    pod(store, now=NOW + 2 * H, on=False, slack=slack).run_once()
    store.anomalies.update_one({'_id': KEY}, {'$set': {'reopenedAt': iso(NOW + 5 * H), 'clearedAt': iso(NOW + 6 * H), 'lastSeen': iso(NOW + 6 * H)}})

    # when
    early = pod(store, now=NOW + 10 * H, on=False, slack=slack).run_once()
    due = pod(store, now=NOW + 25 * H, on=False, slack=slack).run_once()

    # then
    assert early['quiet'] == [] and due['quiet'] == [KEY]


def test_a_card_that_got_a_close_between_load_and_write_is_not_overwritten(store: Store):
    # given
    seeded(store, taken())
    p = pod(store, on=False, slack=Posts())
    s = p.settings()
    other = iso(NOW + 99 * H)
    store.follow_up_set(KEY, {'closeAt': other, 'closeRef': 'Verified: x', 'announced': {'at': ago(H)}})
    stale = taken()

    # when
    wrote = p._quiet_close(stale, NOW, s, None)

    # then
    assert wrote is False and card(store)['followUp']['closeAt'] == other and card(store)['followUp']['closeRef'] == 'Verified: x'


def test_auto_resolve_leaves_a_taken_card_alone_and_its_wait_start_is_unchanged():
    # given
    state = {'anomalies': [taken()]}
    cleared = engine.parse_iso(state['anomalies'][0]['clearedAt'])

    # when
    out = engine.auto_resolve(state, NOW, 6, by_severity={'warn': 6})

    # then
    assert out == [] and engine.wait_start(state['anomalies'][0], cleared) == cleared


def test_a_taken_stopped_card_with_a_flagged_done_condition_is_not_announced(store: Store):
    # given
    seeded(store, taken(followUp={'doneWhen': 'the queue drains', 'tools': ['promql'], 'setAt': iso(NOW - 30 * H), 'by': 'pod', 'flagged': True}))

    # when
    got = pod(store, on=False, slack=Posts()).run_once()

    # then
    assert got['quiet'] == []
    assert 'closeAt' not in card(store)['followUp']
