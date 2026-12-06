import dataclasses

from tests.conftest import settings
from tests.fake_slack import FakeSlackApi
from tests.plugin_kit import serve_jira
from tests.test_follow_ups import EVIDENCE, Posts, card as follow_card, follow, pod, waiting_card
from tests.test_engine import NOW, seeded
from tests.test_state_notes import KEY, POST_TS, QUIET, Transport, card, seed
from tests.test_quiet_close import taken
from tests.test_slack import FakeSlack
from tests.test_tickets import FakeJira
from skopax import workhours
from skopax.actors import SYSTEM
from skopax.app import create_app
from skopax.assign import Assigner
from skopax.autoassign import AutoAssign
from skopax.clearnotes import ClearNotes
from skopax.engine import iso
from skopax.followup import FollowUps
from skopax.messages import msg
from skopax.notices import Notices
from skopax.reminders import Reminders
from skopax.slack import Slack, SlackDown
from skopax.statenotes import StateNotes
from skopax.store import STATE_ID, Store

SATURDAY = 1_792_224_000.0
MONDAY = SATURDAY + 2 * 86400 + 3600
TUESDAY_EARLY = MONDAY + 22 * 3600 + 1800
TUESDAY_OPEN = TUESDAY_EARLY + 5700
OTHER = 'log|payments-api|ERROR|boom'
ALICE = 'alice.smith@example.com'
PAUL = 'paul.stone@example.com'
BASE = 'https://skopax.example.com'
M = 60
H = 3600


class Now:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


def evening(**over):
    return dataclasses.replace(settings(), work_hours=True, **over)


def held(store: Store) -> list[dict]:
    return sorted(store.held_notices.find({}), key=lambda r: r['_id'])


def held_lines(store: Store, key: str = KEY) -> list[str]:
    return [a['text'] for a in store.list_activity(None, 50) if a['kind'] == workhours.KIND and a.get('key') == key]


def release(store: Store, s, path: str, send, at: float = MONDAY) -> int:
    box = workhours.Held(store, lambda: s)
    box.register(path, send)
    return box.run_once(at)


def state_notes(store: Store, transport: Transport, now: Now, s) -> StateNotes:
    return StateNotes(store, Slack('xoxb-test', '#ops', transport, FakeSlackApi()), clock=now, settings=lambda: s)


def test_server_triage_note_waits_and_only_the_newest_goes(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)

    # when
    notes.triaged(KEY, card(KEY))
    seed(store, card(KEY, triage='progress', ticket='OPS-2'))
    notes.jira_linked(KEY, 'OPS-2', 'alice')
    night = list(t.replies())
    rows = held(store)
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert night == []
    assert [(r['_id'], r['due']) for r in rows] == [(f'state-note:{KEY}:progress', MONDAY)]
    assert held_lines(store) == ['Held until Mon 19 Oct 09:00 UTC (outside work hours)']
    assert sent == 1 and held(store) == []
    [(thread, text)] = t.replies()
    assert thread == POST_TS and 'OPS-2' in text and 'OPS-1' not in text
    assert store.anomaly(KEY)['slackPost']['stateNote']['state'] == 'progress'


def test_a_held_note_the_card_no_longer_matches_is_dropped_at_nine(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)
    notes.triaged(KEY, card(KEY))

    # when
    seed(store, card(KEY, triage='handled'))
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert sent == 0 and held(store) == [] and t.replies() == []


def test_auto_resolve_note_at_night_is_dropped(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='handled', autoResolvedAt=iso(SATURDAY)))
    notes = state_notes(store, t, now, s)

    # when
    notes.auto_resolved([KEY], 6)
    notes.jira_closed(KEY, 'OPS-3', 'Done')
    notes.triaged(KEY, card(KEY), closing=True)
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert t.replies() == [] and held(store) == [] and sent == 0
    assert held_lines(store) == []


def cleared_card(key: str = KEY, at: float = TUESDAY_EARLY, sev: str = 'warn') -> dict:
    return {'key': key, 'sev': sev, 'status': 'cleared', 'svc': 'checkout-service', 'label': 'ERROR pattern', 'src': 'logs', 'firstSeen': iso(at - 3 * H), 'clearedAt': iso(at - 20 * M),
            'slackPost': {'channel': 'C9', 'ts': POST_TS, 'at': iso(at - 170 * M), 'by': 'server', 'draft': False}}


def test_cleared_note_at_night_is_dropped(store: Store):
    # given
    s, t = evening(), Transport()
    seed(store, cleared_card())
    box = ClearNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi()), 15, settings=lambda: s)

    # when
    night = box.run_once(TUESDAY_EARLY)
    morning = box.run_once(TUESDAY_OPEN)

    # then
    assert (night, morning) == ([], [])
    assert t.calls == [] and held(store) == []
    assert store.anomaly(KEY)['slackPost']['clearNote']['clearedAt'] == cleared_card()['clearedAt']


def follow_ups(store: Store, now: Now, slack, s) -> FollowUps:
    inv = type('Inv', (), {'enabled': True, 'mode': 'live', 'why_halted': lambda self, at: None, 'kick': lambda self, at: None})()
    return FollowUps(store, lambda: s, inv, slack, lambda feature: True, Notices(store), clock=now, base_url=BASE, windows=lambda: ())


def closing_notices(store: Store) -> list[dict]:
    return list(store.notices.find({'kind': 'closing'}))


def follow_up_lines(store: Store, key: str = KEY) -> list[str]:
    return [a['text'] for a in store.list_activity(None, 100) if a.get('key') == key]


def test_follow_up_close_announcement_at_night_waits_for_work_start_and_a_gave_up_check_posts_nothing(store: Store):
    # given
    slack, now = Posts(), Now(SATURDAY)
    s = evening(investigate_follow_up_hours=6, investigate_follow_up_days=7, investigate_settle_max_per_day=20, investigate_follow_up_close_hours=6, business_days=False)
    seeded(store, waiting_card(followUp=follow(), owner=ALICE), waiting_card(OTHER, followUp=follow(set_h=8 * 24)))
    pod = follow_ups(store, now, slack, s)

    # when
    said = pod.verdict(KEY, 'verify', 'fixed', EVIDENCE, None, 'run-1')
    pod.run_once()
    lines = follow_up_lines(store)
    now.t = SATURDAY + 12 * H
    pod.run_once()
    night = (list(slack.sent), closing_notices(store), store.anomaly(KEY)['followUp'], store.anomaly(KEY).get('triage'), follow_up_lines(store))
    gave = store.anomaly(OTHER)['followUp']
    now.t = MONDAY
    pod.run_once()
    morning = store.anomaly(KEY)['followUp']
    now.t = MONDAY + 6 * H - 60
    pod.run_once()
    before = store.anomaly(KEY).get('triage')
    now.t = MONDAY + 6 * H
    pod.run_once()

    # then
    assert night[0] == [] and night[1] == [] and night[3] != 'handled'
    assert night[2]['closeAt'] == iso(MONDAY + 6 * H) and night[2].get('announced') is None
    assert night[4] == lines
    assert held_lines(store) == ['Held until Mon 19 Oct 09:00 UTC (outside work hours)']
    assert 'closes as Fixed' in said and 'next work start' in said
    assert gave['gaveUp'] is True and gave.get('closeAt') is None
    assert len(slack.sent) == 1 and slack.sent[0]['thread_ts']
    assert len(closing_notices(store)) == 1
    assert morning['closeAt'] == iso(MONDAY + 6 * H) and (morning['announced']['thread'], morning['announced']['notice']) == (True, True)
    assert before != 'handled'
    assert store.anomaly(KEY)['triage'] == 'handled'


def test_the_close_announcement_of_a_card_nobody_holds_waits_for_work_start_and_the_close_follows_it(store: Store):
    # given
    slack, now = Posts(), Now(SATURDAY)
    s = evening(investigate_follow_up_hours=6, investigate_follow_up_days=7, investigate_settle_max_per_day=20, investigate_follow_up_close_hours=6, business_days=False)
    seeded(store, waiting_card(followUp=follow()))
    pod = follow_ups(store, now, slack, s)

    # when
    said = pod.verdict(KEY, 'verify', 'fixed', EVIDENCE, None, 'run-1')
    pod.run_once()
    now.t = SATURDAY + 6 * H
    pod.run_once()
    night = (list(slack.sent), store.anomaly(KEY)['followUp'], store.anomaly(KEY).get('triage'))
    now.t = MONDAY
    pod.run_once()
    morning = store.anomaly(KEY)['followUp']
    now.t = MONDAY + 6 * H
    pod.run_once()

    # then
    assert 'nobody could be told' not in said
    assert night[0] == [] and night[2] != 'handled'
    assert night[1]['closeAt'] == iso(MONDAY + 6 * H) and night[1].get('announced') is None
    assert len(slack.sent) == 1 and slack.sent[0]['thread_ts']
    assert morning['closeAt'] == iso(MONDAY + 6 * H) and (morning['announced']['thread'], morning['announced']['notice']) == (True, False)
    assert store.anomaly(KEY)['triage'] == 'handled'


def test_the_close_announcement_of_a_critical_card_goes_at_night(store: Store):
    # given
    slack, now = Posts(), Now(SATURDAY)
    s = evening(investigate_follow_up_hours=6, investigate_follow_up_days=7, investigate_settle_max_per_day=20, investigate_follow_up_close_hours=6, business_days=False)
    seeded(store, waiting_card(followUp=follow(), sev='crit'))
    pod = follow_ups(store, now, slack, s)

    # when
    pod.verdict(KEY, 'verify', 'fixed', EVIDENCE, None, 'run-1')
    fu = store.anomaly(KEY)['followUp']
    now.t = SATURDAY + 6 * H
    pod.run_once()

    # then
    assert len(slack.sent) == 1
    assert fu['closeAt'] == iso(SATURDAY + 6 * H) and fu['announced']['thread'] is True
    assert store.anomaly(KEY)['triage'] == 'handled'
    assert held_lines(store) == []


def test_a_quiet_close_at_night_is_announced_at_work_start_and_closes_the_usual_hours_after_it(store: Store):
    # given
    slack = Posts()
    seeded(store, taken())
    at_night = dict(on=False, slack=slack, work_hours=True)

    # when
    night = pod(store, **at_night).run_once()
    waiting = follow_card(store)['followUp']
    later = pod(store, now=NOW + 12 * H, **at_night).run_once()
    quiet = (list(slack.sent), closing_notices(store), follow_card(store).get('triage'))
    pod(store, now=MONDAY, **at_night).run_once()
    morning = follow_card(store)['followUp']
    closed = pod(store, now=MONDAY + 6 * H, **at_night).run_once()

    # then
    assert (night['quiet'], later['quiet'], later['closed']) == ([], [], [])
    assert waiting['closeAt'] == iso(MONDAY + 6 * H) and waiting.get('announced') is None
    assert quiet == ([], [], 'progress')
    assert held_lines(store) == ['Held until Mon 19 Oct 09:00 UTC (outside work hours)']
    assert len(slack.sent) == 1 and 'Quiet since it stopped' in slack.sent[0]['text'] and 'Closing as Fixed at 15:00 UTC' in slack.sent[0]['text']
    assert len(closing_notices(store)) == 1
    assert morning['closeAt'] == iso(MONDAY + 6 * H) and morning['announced']['thread'] is True
    assert closed['closed'] == [KEY]


def assign_box(store: Store, transport: FakeSlack, now: Now, s, notes: StateNotes | None = None) -> Assigner:
    return Assigner(store, Slack('xoxb-test', '#ops', transport, FakeSlackApi({'U1': ALICE, 'U2': PAUL})), s, BASE, notes=notes, clock=now)


def dms(transport: FakeSlack) -> list[str]:
    return [p['channel'] for _, p in transport.calls if p.get('channel', '').startswith('U')]


def thread_notes(transport: FakeSlack) -> list[str]:
    return [p['text'] for _, p in transport.calls if p.get('thread_ts')]


def test_auto_assign_dm_waits_until_nine(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY, owner='Alice Smith', assigned={'by': SYSTEM, 'at': iso(SATURDAY), 'email': ALICE}))
    notes = StateNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi({'U1': ALICE})), clock=now, settings=lambda: s)
    a = assign_box(store, t, now, s, notes)
    auto = AutoAssign(store, a, lambda: {ALICE: 'Alice Smith'}, later=lambda job: job())

    # when
    auto._announce(card(KEY), 'Alice Smith', ALICE)
    night = list(t.calls)
    rows = [r['_id'] for r in held(store)]
    box = workhours.Held(store, lambda: s)
    box.register('assign', a.release)
    box.register('state-note', notes.release)
    sent = box.run_once(MONDAY)

    # then
    assert night == []
    assert rows == [f'assign:{KEY}:Alice Smith', f'state-note:{KEY}:assigned']
    assert sent == 2 and held(store) == []
    assert dms(t) == ['U1'] and len(thread_notes(t)) == 1 and 'Alice Smith' in thread_notes(t)[0]


def test_assigning_a_colleague_at_night_waits_and_assigning_yourself_does_not(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY), card(OTHER))
    notes = StateNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi({'U1': ALICE, 'U2': PAUL})), clock=now, settings=lambda: s)
    a = assign_box(store, t, now, s, notes)

    # when
    colleague = a.assign(KEY, 'Alice Smith', ALICE, PAUL)
    night = list(t.calls)
    yourself = a.assign(OTHER, 'Paul Stone', PAUL, PAUL)
    own = list(t.calls)
    sent = release(store, s, 'assign', a.release)

    # then
    assert (colleague['dm'], colleague['thread']) == ('held', False) and night == []
    assert yourself['dm'] == 'sent' and yourself['thread'] is True and dms(t)[:1] == ['U2'] and len(own) == 2
    assert sent == 1 and dms(t) == ['U2', 'U1']
    assert [r['_id'] for r in held(store)] == [f'state-note:{KEY}:assigned']


def test_an_assign_under_your_own_name_with_a_colleagues_email_waits_at_night(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY))
    notes = StateNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi({'U1': ALICE, 'U2': PAUL})), clock=now, settings=lambda: s)
    a = assign_box(store, t, now, s, notes)

    # when
    done = a.assign(KEY, 'Paul Stone', ALICE, PAUL)
    night = list(t.calls)
    rows = [r['_id'] for r in held(store)]
    sent = release(store, s, 'assign', a.release)

    # then
    assert (done['dm'], done['thread']) == ('held', False) and night == []
    assert rows == [f'assign:{KEY}:Paul Stone', f'state-note:{KEY}:assigned']
    assert sent == 1 and dms(t) == ['U1']


def test_a_held_assign_dm_for_a_card_given_to_someone_else_is_dropped(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY))
    a = assign_box(store, t, now, s)
    a.assign(KEY, 'Alice Smith', ALICE, PAUL)

    # when
    a.assign(KEY, 'Paul Stone', PAUL, PAUL)
    sent = release(store, s, 'assign', a.release)

    # then
    assert sent == 0 and dms(t) == ['U2'] and held(store) == []


def test_reassigning_a_card_many_times_at_night_keeps_only_the_latest_held_dm(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY))
    a = assign_box(store, t, now, s)

    # when
    for name, email in (('Alice Smith', ALICE), ('Bob Jones', 'bob.jones@example.com'), ('Carol King', 'carol.king@example.com'), ('Alice Smith', ALICE)):
        a.assign(KEY, name, email, 'system')
    rows = [r['_id'] for r in held(store) if r['path'] == 'assign']
    sent = release(store, s, 'assign', a.release)

    # then
    assert rows == [f'assign:{KEY}:Alice Smith']
    assert sent == 1 and dms(t) == ['U1']


def reminder_card(key: str = KEY, sev: str = 'warn') -> dict:
    return {'key': key, 'sev': sev, 'status': 'open', 'svc': 'checkout-service', 'label': 'ERROR pattern', 'src': 'logs', 'firstSeen': iso(SATURDAY - 26 * H),
            'slackPost': {'channel': 'C9', 'ts': POST_TS, 'at': iso(SATURDAY - 25 * H), 'by': 'server', 'draft': False}}


def test_reminders_are_not_sent_at_night_and_come_at_nine_if_still_due(store: Store):
    # given
    s, t = evening(), Transport()
    seed(store, reminder_card())
    box = Reminders(store, Slack('xoxb-test', '#ops', t, FakeSlackApi()), 24, BASE + '/', settings=lambda: s)

    # when
    night = box.run_once(SATURDAY)
    sunday = box.run_once(SATURDAY + 86400)
    morning = box.run_once(MONDAY)

    # then
    assert (night, sunday, morning) == ([], [], [KEY])
    assert len(t.replies()) == 1 and held(store) == []


def test_task_notice_for_an_automatic_ticket_waits(store: Store):
    # given
    s = evening()
    t = FakeSlack()
    seed(store, card(KEY, triage='progress', ticket='OPS-7'), card(OTHER, triage='progress', ticket='OPS-8'))
    serve_jira(store, s)
    app = create_app(s, store, slack=Slack('xoxb-test', '#ops', t, FakeSlackApi()), jira=FakeJira(), clock=lambda: SATURDAY)

    # when
    automatic = app.state.task_notice(KEY, 'OPS-7', 'server')
    night = thread_notes(t)
    person = app.state.task_notice(OTHER, 'OPS-8', PAUL)
    rows = [r['_id'] for r in held(store)]
    sent = app.state.held_notices.run_once(MONDAY)

    # then
    assert automatic == [] and night == []
    assert person == ['thread'] and rows == [f'task-notice:{KEY}:OPS-7']
    assert sent == 1 and held(store) == []
    assert len(thread_notes(t)) == 2
    assert 'OPS-8' in thread_notes(t)[0] and 'OPS-7' in thread_notes(t)[1]


def test_a_persons_own_action_note_goes_at_once(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY))
    notes = state_notes(store, t, now, s)
    action = {'type': 'take', 'key': KEY, 'owner': PAUL}

    # when
    before = notes.watch(action)
    store.triage(KEY, 'progress', owner=PAUL, by=PAUL)
    notes.applied(action, before)

    # then
    assert len(t.replies()) == 1 and 'paul.stone' in t.replies()[0][1]
    assert held(store) == [] and held_lines(store) == []


def test_critical_card_notes_go_at_once(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, sev='crit', triage='progress', ticket='OPS-1'), {**reminder_card(OTHER, 'crit'), 'slackPost': {**reminder_card()['slackPost'], 'ts': '1792224000.000300'}})
    notes = state_notes(store, t, now, s)
    reminders = Reminders(store, Slack('xoxb-test', '#ops', t, FakeSlackApi()), 24, BASE + '/', settings=lambda: s)

    # when
    notes.triaged(KEY, card(KEY))
    notes.auto_resolved([KEY], 6)
    reminded = reminders.run_once(SATURDAY)

    # then
    assert len([r for r in t.replies() if r[0] == POST_TS]) == 2
    assert reminded == [OTHER]
    assert held(store) == []


def test_a_critical_card_cleared_at_night_gets_its_note(store: Store):
    # given
    s, t = evening(), Transport()
    seed(store, cleared_card(sev='crit'))
    box = ClearNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi()), 15, settings=lambda: s)

    # when
    night = box.run_once(TUESDAY_EARLY)

    # then
    assert night == [KEY] and len(t.replies()) == 1


def test_the_note_of_a_follow_up_close_at_night_is_dropped(store: Store):
    # given
    s, t = evening(), FakeSlack()
    seed(store, card(KEY, triage='handled', resolution={'kind': 'fixed', 'by': 'pod', 'via': SYSTEM}))
    app = create_app(s, store, slack=Slack('xoxb-test', '#ops', t, FakeSlackApi()), clock=lambda: SATURDAY)

    # when
    app.state.follow_ups.after_close(KEY, card(KEY))
    sent = app.state.held_notices.run_once(MONDAY)

    # then
    assert thread_notes(t) == [] and held(store) == [] and sent == 0


def test_with_the_setting_off_a_server_note_goes_at_night(store: Store):
    # given
    s, now, t = dataclasses.replace(settings(), work_hours=False), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)

    # when
    notes.triaged(KEY, card(KEY))
    notes.auto_resolved([KEY], 6)

    # then
    assert len(t.replies()) == 2 and held(store) == [] and held_lines(store) == []


def test_a_held_note_slack_refuses_at_nine_stays_held_and_goes_on_a_later_pass(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport(fail=SlackDown('slack is down'))
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)
    notes.triaged(KEY, card(KEY))
    box = workhours.Held(store, lambda: s)
    box.register('state-note', notes.release)

    # when
    first = box.run_once(MONDAY)
    kept = held(store)
    t.fail = None
    second = box.run_once(MONDAY + 5 * M)

    # then
    assert first == 0 and [(r['_id'], r['fails']) for r in kept] == [(f'state-note:{KEY}:progress', 1)]
    assert second == 1 and held(store) == [] and len(t.replies()) == 2


def test_a_held_assign_dm_slack_refuses_stays_held(store: Store):
    # given
    s, now = evening(), Now(SATURDAY)
    seed(store, card(KEY))
    assign_box(store, FakeSlack(), now, s).assign(KEY, 'Alice Smith', ALICE, PAUL)

    # when
    sent = release(store, s, 'assign', assign_box(store, FakeSlack(error='ratelimited'), now, s).release)

    # then
    assert sent == 0 and [(r['_id'], r['fails']) for r in held(store) if r['path'] == 'assign'] == [(f'assign:{KEY}:Alice Smith', 1)]


def test_a_held_note_is_written_from_the_card_as_it_is_at_nine(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)
    notes.triaged(KEY, card(KEY))

    # when
    seed(store, card(KEY, triage='progress', ticket='OPS-9'))
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert sent == 1
    [(_, text)] = t.replies()
    assert 'OPS-9' in text and 'OPS-1' not in text


def test_a_held_assign_mention_and_a_held_triage_note_both_go(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1', owner='Alice Smith', assigned={'by': SYSTEM, 'at': iso(SATURDAY), 'email': ALICE}))
    notes = state_notes(store, t, now, s)

    # when
    notes.assigned(KEY, 'Alice Smith', SYSTEM, ALICE)
    notes.triaged(KEY, card(KEY))
    rows = [r['_id'] for r in held(store)]
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert rows == [f'state-note:{KEY}:assigned', f'state-note:{KEY}:progress']
    assert sent == 2 and len(t.replies()) == 2


def test_a_held_investigator_resolve_note_is_dropped_once_a_person_resolves_it(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='handled', triagedBy='pod'))
    notes = state_notes(store, t, now, s)
    notes.triaged(KEY, card(KEY))
    seed(store, card(KEY))
    action = {'type': 'resolve', 'key': KEY, 'requestedBy': PAUL}
    before = notes.watch(action)

    # when
    store.triage(KEY, 'handled', by=PAUL)
    notes.applied(action, before)
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert sent == 0 and held(store) == []
    assert len(t.replies()) == 1 and 'paul.stone' in t.replies()[0][1]


def test_a_held_auto_assign_is_not_told_once_the_assignee_took_the_card(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY, owner='Alice Smith', assigned={'by': SYSTEM, 'at': iso(SATURDAY), 'email': ALICE}))
    notes = StateNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi({'U1': ALICE})), clock=now, settings=lambda: s)
    a = assign_box(store, t, now, s, notes)
    a.announce(card(KEY), 'Alice Smith', ALICE, SYSTEM)
    action = {'type': 'take', 'key': KEY, 'requestedBy': ALICE}
    before = notes.watch(action)

    # when
    store.triage(KEY, 'progress', owner='Alice Smith', by=ALICE)
    notes.applied(action, before)
    box = workhours.Held(store, lambda: s)
    box.register('assign', a.release)
    box.register('state-note', notes.release)
    sent = box.run_once(MONDAY)

    # then
    assert sent == 0 and held(store) == []
    assert dms(t) == [] and len(thread_notes(t)) == 1 and 'Alice Smith' not in thread_notes(t)[0]


def test_a_token_resolving_a_card_at_night_drops_the_note_and_a_token_take_waits(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY), card(OTHER))
    notes = state_notes(store, t, now, s)
    resolve = {'type': 'resolve', 'key': KEY, 'requestedBy': 'token:nightly'}
    take = {'type': 'take', 'key': OTHER, 'requestedBy': 'token:nightly', 'owner': 'token:nightly'}
    before_resolve, before_take = notes.watch(resolve), notes.watch(take)

    # when
    store.triage(KEY, 'handled', by='token:nightly')
    store.triage(OTHER, 'progress', owner='token:nightly', by='token:nightly')
    notes.applied(resolve, before_resolve)
    notes.applied(take, before_take)

    # then
    assert t.replies() == []
    assert [r['_id'] for r in held(store)] == [f'state-note:{OTHER}:progress']


def test_a_task_notice_from_a_token_waits(store: Store):
    # given
    s, t = evening(), FakeSlack()
    seed(store, card(KEY, triage='progress', ticket='OPS-7'))
    serve_jira(store, s)
    app = create_app(s, store, slack=Slack('xoxb-test', '#ops', t, FakeSlackApi()), jira=FakeJira(), clock=lambda: SATURDAY)

    # when
    told = app.state.task_notice(KEY, 'OPS-7', 'token:nightly')

    # then
    assert told == [] and thread_notes(t) == [] and [r['_id'] for r in held(store)] == [f'task-notice:{KEY}:OPS-7']


def test_a_held_note_for_a_card_whose_post_is_gone_is_dropped(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)
    notes.triaged(KEY, card(KEY))

    # when
    store.anomalies.update_one({'_id': KEY}, {'$unset': {'slackPost': ''}})
    sent = release(store, s, 'state-note', notes.release)

    # then
    assert sent == 0 and held(store) == [] and t.replies() == []


def pattern_mute(store: Store, kind: str) -> None:
    store.meta.update_one({'_id': STATE_ID}, {'$set': {'muted': [{'pattern': 'log|payments-api|*', 'until': None, 'reason': 'noise', 'kind': kind, 'at': iso(SATURDAY)}]}})


def test_a_held_assign_dm_for_a_resolved_or_known_noise_card_is_dropped(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY), card(OTHER))
    a = assign_box(store, t, now, s)
    a.assign(KEY, 'Alice Smith', ALICE, PAUL)
    a.assign(OTHER, 'Alice Smith', ALICE, PAUL)

    # when
    store.triage(KEY, 'handled', by=PAUL)
    pattern_mute(store, 'known')
    sent = release(store, s, 'assign', a.release)

    # then
    assert sent == 0 and dms(t) == [] and held(store) == []


def test_a_held_task_notice_for_a_resolved_or_muted_card_is_dropped(store: Store):
    # given
    s, t = evening(), FakeSlack()
    seed(store, card(KEY, triage='progress', ticket='OPS-7'), card(OTHER, triage='progress', ticket='OPS-8'))
    serve_jira(store, s)
    app = create_app(s, store, slack=Slack('xoxb-test', '#ops', t, FakeSlackApi()), jira=FakeJira(), clock=lambda: SATURDAY)
    app.state.task_notice(KEY, 'OPS-7', 'server')
    app.state.task_notice(OTHER, 'OPS-8', 'server')

    # when
    store.triage(KEY, 'handled', ticket='OPS-7', by=PAUL)
    pattern_mute(store, 'mute')
    sent = app.state.held_notices.run_once(MONDAY)

    # then
    assert sent == 0 and thread_notes(t) == [] and held(store) == []


def test_a_plugin_resolved_cleared_note_at_night_is_dropped(store: Store):
    # given
    s, t = evening(), Transport()
    cleared = cleared_card()
    seed(store, {**cleared, 'triage': 'handled', 'clearNote': {'by': 'Shop checks', 'plugin': 'shop', 'at': cleared['clearedAt'], 'outcome': 'fixed', 'text': 'deploy rolled back'}})
    box = ClearNotes(store, Slack('xoxb-test', '#ops', t, FakeSlackApi()), 15, settings=lambda: s)

    # when
    night = box.run_once(TUESDAY_EARLY)
    morning = box.run_once(TUESDAY_OPEN)

    # then
    assert (night, morning) == ([], []) and t.calls == []
    assert store.anomaly(KEY)['slackPost']['clearNote']['dropped'] is True


def test_held_server_notes_name_the_product_not_the_raw_actor(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'), card(OTHER, ts='1792224000.000300', triage='progress', ticket='OPS-2'), card(QUIET, ts='1792224000.000400', triage='handled'))
    notes = state_notes(store, t, now, s)

    # when
    notes.triaged(KEY, card(KEY))
    notes.jira_linked(OTHER, 'OPS-2', None)
    notes.triaged(QUIET, card(QUIET))
    sent = release(store, s, 'state-note', notes.release)

    # then
    texts = {thread: text for thread, text in t.replies()}
    assert sent == 3
    assert texts[POST_TS] == msg('notes.state.progress', who='Skopax') + ' \u00b7 OPS-1'
    assert texts['1792224000.000300'] == msg('notes.state.progress', who='Skopax') + ' \u00b7 OPS-2'
    assert texts['1792224000.000400'] == msg('notes.state.resolved', who='Skopax')
    assert 'system' not in ' '.join(texts.values())


def test_a_failed_note_at_once_keeps_the_held_one(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), Transport()
    seed(store, card(KEY, triage='progress', ticket='OPS-1'))
    notes = state_notes(store, t, now, s)
    notes.triaged(KEY, card(KEY))
    t.fail = SlackDown('slack is down')
    now.t = MONDAY + H

    # when
    notes.triaged(KEY, card(KEY), who=PAUL)

    # then
    assert [r['_id'] for r in held(store)] == [f'state-note:{KEY}:progress']


def test_a_held_dm_is_not_sent_again_after_the_assignee_assigned_herself(store: Store):
    # given
    s, now, t = evening(), Now(SATURDAY), FakeSlack()
    seed(store, card(KEY))
    a = assign_box(store, t, now, s)
    a.assign(KEY, 'Alice Smith', ALICE, PAUL)

    # when
    a.assign(KEY, '', None, ALICE)
    a.assign(KEY, 'Alice Smith', ALICE, ALICE)
    own = dms(t)
    sent = release(store, s, 'assign', a.release)

    # then
    assert own == ['U1'] and sent == 0 and dms(t) == ['U1'] and held(store) == []
