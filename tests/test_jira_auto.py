import dataclasses
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from skopax import actions as page_actions, tickets
from skopax.contract import SourceDown
from skopax.engine import iso
from skopax import jiraauto
from skopax.jiraauto import JiraAuto, plan_of
from skopax.plugins.jira.client import CreateRefused, CreateUnsure
from skopax.store import Conflict, Store
from tests.conftest import anomaly, jira_links, settings, state
from tests.test_jiralinks import FakeJira as LinkJira, issue

NOW = 1_792_224_000.0
AT = NOW + 3600
KEY = 'log|checkout-service|ERROR|retry'
OTHER = 'log|checkout-service|ERROR|other'
BASE = 'https://skopax.example.com'
PRIORITY = ('critical=Highest', 'high=High', 'warning=Medium')


class FakeJira:
    enabled = True

    def __init__(self, errors: list[Exception] | None = None, sprint: int | None = 2604, pause: float = 0.0):
        self.created: list[dict] = []
        self.errors = list(errors or [])
        self.sprint = sprint
        self.pause = pause
        self.calls = 0

    def active_sprint(self, project: str, field: str = '') -> int | None:
        return self.sprint

    def find_user(self, query: str) -> str | None:
        raise AssertionError('the automatic path never looks a user up')

    def create_issue(self, fields: dict) -> str:
        self.calls += 1
        if self.pause:
            time.sleep(self.pause)
        if self.errors:
            raise self.errors.pop(0)
        self.created.append(fields)
        return f'OPS-{120 + len(self.created)}'


class FakeBacklinks:
    def __init__(self):
        self.sent: list[tuple] = []

    def ticket_set(self, key: str, issue: str, by: str, created: bool = False) -> None:
        self.sent.append((key, issue, by, created))


@pytest.fixture(autouse=True)
def calm_heartbeat(monkeypatch):
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)


def conf(**over):
    return dataclasses.replace(settings(), **({'jira_auto': True, 'jira_auto_project': 'OPS'} | over))


def opened(key: str = KEY, sev: str = 'high', minutes: float = 11, **extra) -> dict:
    return anomaly(key, sev, **({'firstSeen': iso(AT - minutes * 60)} | extra))


def saved(store: Store, *cards: dict) -> None:
    store.save_state(state(*cards), None)


def auto(store: Store, jira: FakeJira, s=None, **kw) -> JiraAuto:
    given = s if s is not None else conf()
    return JiraAuto(store, jira, lambda: given, BASE, **kw)


def switched_on(store: Store, jira: FakeJira, s=None, at: float = NOW, **kw) -> JiraAuto:
    made = auto(store, jira, s, **kw)
    made.observe(made.settings(), at)
    return made


def lines(store: Store, key: str = KEY) -> list[str]:
    return [a['text'] for a in store.card_activity(key, 50)]


def test_it_is_off_by_default_and_a_card_that_would_qualify_is_left_alone(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira()
    off = JiraAuto(store, jira, lambda: settings(), BASE)

    # when
    made = off.run_once(AT)

    # then
    assert (made, jira.calls) == (0, 0) and settings().jira_auto is False
    assert store.anomaly(KEY).get('ticket') is None


def test_the_defaults_are_the_agreed_ones():
    # given
    s = settings()

    # then
    assert (s.jira_auto, s.jira_auto_project, s.jira_auto_min_sev, s.jira_auto_wait_minutes, s.jira_auto_after_investigation) == (False, '', 'high', 10, False)
    assert (s.jira_auto_services, s.jira_auto_skip_services, s.jira_auto_issue_type, s.jira_auto_priority) == ((), (), 'Task', PRIORITY)
    assert (s.jira_auto_labels, s.jira_auto_epic, s.jira_auto_assignee, s.jira_auto_components, s.jira_auto_hourly_cap) == (('skopax',), '', '', (), 10)


def test_switching_it_on_never_tickets_a_card_that_was_open_before(store: Store):
    # given
    saved(store, opened(minutes=300))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 60)

    # when
    first = made.run_once(AT)
    later = made.run_once(AT + 7200)

    # then
    assert (first, later, jira.calls) == (0, 0, 0)
    assert store.anomaly(KEY).get('ticket') is None


def test_a_high_card_opened_after_the_switch_gets_exactly_one_task_after_ten_minutes(store: Store):
    # given
    saved(store, opened(minutes=11))
    jira = FakeJira()
    made = switched_on(store, jira, at=NOW)

    # when
    first = made.run_once(AT)
    again = made.run_once(AT + 60)
    card = store.anomaly(KEY)

    # then
    assert (first, again, len(jira.created)) == (1, 0, 1)
    assert card['ticket'] == 'OPS-121' and card['jiraAuto']['state'] == 'done' and card['jiraAuto']['issue'] == 'OPS-121'
    assert 'OPS-121 created automatically' in lines(store)


def test_two_pods_sweeping_at_the_same_moment_create_one_task(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira(pause=0.3)
    pods = [switched_on(store, jira) for _ in range(2)]
    gate = threading.Barrier(2)

    def go(pod: JiraAuto) -> int:
        gate.wait()
        return pod.run_once(AT)

    # when
    with ThreadPoolExecutor(2) as pool:
        made = list(pool.map(go, pods))

    # then
    assert sum(made) == 1 and len(jira.created) == 1
    assert store.anomaly(KEY)['ticket'] == 'OPS-121'


def test_turning_it_off_and_on_again_moves_the_start_moment_forward(store: Store):
    # given
    saved(store, opened(minutes=40))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 7200)
    first_since = made.store.jira_auto_state()['since']

    # when
    made.observe(dataclasses.replace(made.settings(), jira_auto=False), AT - 1800)
    made.observe(made.settings(), AT - 900)
    swept = made.run_once(AT)

    # then
    assert made.store.jira_auto_state()['since'] > first_since
    assert (swept, jira.calls) == (0, 0)


def test_a_second_observation_of_the_same_state_keeps_the_start_moment(store: Store):
    # given
    made = switched_on(store, FakeJira(), at=NOW)
    since = store.jira_auto_state()['since']

    # when
    made.observe(made.settings(), NOW + 900)
    other = auto(store, FakeJira())
    other.observe(other.settings(), NOW + 1800)

    # then
    assert store.jira_auto_state()['since'] == since


@pytest.mark.parametrize('extra', [{'muted': {'until': None, 'reason': 'known'}}, {'status': 'cleared'}, {'ticket': 'OPS-7'}])
def test_muted_cleared_and_ticketed_cards_are_skipped(store: Store, extra: dict):
    # given
    saved(store, opened(**extra))
    jira = FakeJira()
    made = switched_on(store, jira)

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0
    assert store.anomaly(KEY).get('ticket') in (None, 'OPS-7')


def test_a_merged_card_is_skipped_but_the_host_is_not(store: Store):
    # given
    saved(store, opened('host', 'high', minutes=12), opened(KEY, 'high', parent='host'))
    jira = FakeJira()
    made = switched_on(store, jira)

    # when
    made.run_once(AT)

    # then
    assert len(jira.created) == 1
    assert store.anomaly('host')['ticket'] == 'OPS-121' and store.anomaly(KEY).get('ticket') is None


def test_an_information_item_and_a_card_below_the_floor_are_skipped(store: Store):
    # given
    saved(store, opened(KEY, 'info'), opened(OTHER, 'warn'))
    jira = FakeJira()
    made = switched_on(store, jira)

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0


def test_the_severity_floor_can_be_lowered_to_warning(store: Store):
    # given
    saved(store, opened(KEY, 'warn'), opened(OTHER, 'high'))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_min_sev='warning'))

    # when
    made.run_once(AT)

    # then
    assert len(jira.created) == 2


def test_the_severity_floor_can_be_raised_to_critical(store: Store):
    # given
    saved(store, opened(KEY, 'high'), opened(OTHER, 'crit'))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_min_sev='critical'))

    # when
    made.run_once(AT)

    # then
    assert len(jira.created) == 1 and store.anomaly(OTHER)['ticket'] == 'OPS-121' and store.anomaly(KEY).get('ticket') is None


def test_services_can_be_included_and_excluded(store: Store):
    # given
    saved(store, opened(KEY, svc='checkout-service'), opened(OTHER, svc='search-service'))
    jira = FakeJira()
    only = switched_on(store, jira, conf(jira_auto_services=('checkout-service',)))

    # when
    only.run_once(AT)

    # then
    assert store.anomaly(KEY)['ticket'] == 'OPS-121' and store.anomaly(OTHER).get('ticket') is None

    # given
    skip = switched_on(store, jira, conf(jira_auto_skip_services=('search-service',)))

    # when
    skip.run_once(AT + 60)

    # then
    assert len(jira.created) == 1 and store.anomaly(OTHER).get('ticket') is None


def test_the_wait_time_counts_from_when_the_card_entered_scope(store: Store):
    # given
    saved(store, opened(minutes=9))
    jira = FakeJira()
    made = switched_on(store, jira)

    # when
    early = made.run_once(AT)
    later = made.run_once(AT + 90)

    # then
    assert (early, later) == (0, 1)


def test_a_wait_of_zero_creates_at_once(store: Store):
    # given
    saved(store, opened(minutes=0))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_wait_minutes=0))

    # when
    made.run_once(AT)

    # then
    assert len(jira.created) == 1


def test_a_card_that_rose_into_scope_after_the_switch_qualifies(store: Store):
    # given
    saved(store, opened(KEY, 'high', minutes=600, sevRises=[{'at': iso(AT - 700), 'from': 'warn', 'to': 'high'}]))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 1800)

    # when
    made.run_once(AT)

    # then
    assert len(jira.created) == 1


def test_a_card_that_rose_before_the_switch_does_not_qualify(store: Store):
    # given
    saved(store, opened(KEY, 'high', minutes=600, sevRises=[{'at': iso(AT - 7000), 'from': 'warn', 'to': 'high'}]))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 1800)

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0


def test_a_card_reopened_after_the_switch_qualifies_once_and_keeps_its_ticket_when_it_reopens_again(store: Store):
    # given
    saved(store, opened(KEY, 'high', minutes=11))
    jira = FakeJira()
    made = switched_on(store, jira, at=NOW)
    made.run_once(AT)

    # when
    store.save_state(state(opened(KEY, 'high', minutes=11, ticket='OPS-121', jiraAuto=store.anomaly(KEY)['jiraAuto'], firstSeen=iso(AT + 5000))), None)
    again = made.run_once(AT + 6000)

    # then
    assert again == 0 and len(jira.created) == 1


def test_waiting_for_the_investigator_holds_the_task_until_the_run_is_done(store: Store):
    # given
    saved(store, opened(minutes=11))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_after_investigation=True), investigating=lambda: 'live')

    # when
    waiting = made.run_once(AT)
    store.investigations.insert_one({'mode': 'live', 'startedAt': iso(AT - 120), 'keys': [KEY], 'outcome': 'done', 'trigger': 'cards'})
    store.note(KEY, 'Cause: a client retries every second', by='pod')
    done = made.run_once(AT + 60)

    # then
    assert (waiting, done) == (0, 1)
    flat = str(jira.created[0]['description'])
    assert 'a client retries every second' in flat


def test_waiting_for_the_investigator_gives_up_after_the_cap(store: Store):
    # given
    saved(store, opened(minutes=11))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_after_investigation=True), investigating=lambda: 'live')

    # when
    held = made.run_once(AT + 3000)
    after_cap = made.run_once(AT + 3 * 3600)

    # then
    assert (held, after_cap, len(jira.created)) == (0, 1, 1)


def test_waiting_for_the_investigator_does_not_wait_when_it_is_off_or_gave_up(store: Store):
    # given
    saved(store, opened(KEY, minutes=11), opened(OTHER, minutes=11))
    store.investigations.insert_one({'mode': 'live', 'startedAt': iso(AT - 120), 'keys': [OTHER], 'outcome': 'failed', 'trigger': 'cards'})
    store.investigations.insert_one({'mode': 'live', 'startedAt': iso(AT - 110), 'keys': [OTHER], 'outcome': 'failed', 'trigger': 'cards'})
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_after_investigation=True), investigating=lambda: 'live')

    # when
    made.run_once(AT)

    # then
    assert store.anomaly(OTHER)['ticket'] == 'OPS-121' and store.anomaly(KEY).get('ticket') is None

    # given
    off = switched_on(store, jira, conf(jira_auto_after_investigation=True), investigating=lambda: None)

    # when
    off.run_once(AT + 60)

    # then
    assert store.anomaly(KEY)['ticket'] == 'OPS-122'


def test_an_auto_create_attaches_the_ticket_without_taking_the_card(store: Store):
    # given
    saved(store, opened(KEY, triage=None))
    jira = FakeJira()
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    card = store.anomaly(KEY)

    # then
    assert card['ticket'] == 'OPS-121'
    assert not card.get('triage') and not card.get('owner') and not card.get('ownerName') and not card.get('triagedAt')


def test_an_auto_create_leaves_the_status_and_owner_of_a_card_that_someone_already_holds(store: Store):
    # given
    saved(store, opened(KEY, triage='dived', note={'text': 'looked at it', 'at': iso(AT - 300)}, owner='alice@example.com'))
    jira = FakeJira()
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    card = store.anomaly(KEY)

    # then
    assert (card['triage'], card['owner'], card['ticket']) == ('dived', 'alice@example.com', 'OPS-121')


def test_the_manual_create_still_takes_the_card_and_files_the_same_fields(store: Store):
    # given
    saved(store, opened(KEY, firstSeen='2026-10-22T05:00:00Z', short='ERROR burst', now=40, d1=5, d7=4))
    jira = FakeJira()
    jira.find_user = lambda query: '712020:abc'
    action = {'type': 'ticket', 'key': KEY, 'target': KEY, 'title': 'checkout retry storm', 'reason': 'seen twice', 'requestedBy': 'alice@example.com'}

    # when
    page_actions.apply(store, action, jira, settings(), BASE)
    card = store.anomaly(KEY)
    fields = jira.created[0]

    # then
    assert (card['triage'], card['owner'], card['ticket']) == ('progress', 'alice@example.com', 'OPS-121')
    assert fields['summary'] == 'checkout retry storm' and fields['project'] == {'key': 'OPS'} and fields['issuetype'] == {'name': 'Task'}
    assert fields['assignee'] == {'accountId': '712020:abc'}
    assert 'labels' not in fields and 'priority' not in fields and 'components' not in fields


def test_the_shared_issue_body_matches_what_the_manual_flow_sends(store: Store):
    # given
    card = anomaly(KEY, 'high', firstSeen='2026-10-22T05:00:00Z', short='ERROR burst', now=40, d1=5, d7=4, suspects=['a client retries'], recommend='ask the client team')

    # when
    body = tickets.issue_body(card, KEY, dataclasses.replace(settings(), jira_title_prefix='[prod] '), 'OPS', 'Task', None, '', None, BASE)

    # then
    assert list(body) == ['project', 'issuetype', 'summary', 'description']
    assert body['summary'] == '[prod] checkout-service ERROR pattern' and body['project'] == {'key': 'OPS'}
    assert body['description'] == tickets.description(card, '', f'{BASE}/#a=log%7Ccheckout-service%7CERROR%7Cretry')


def test_the_task_carries_every_configured_field(store: Store):
    # given
    saved(store, opened(KEY, 'crit', short='ERROR burst', note={'text': 'a client retries', 'at': iso(AT - 300)}))
    jira = FakeJira()
    s = conf(jira_auto_min_sev='warning', jira_auto_issue_type='Bug', jira_auto_labels=('skopax', 'incident'), jira_auto_epic='OPS-9', jira_auto_assignee='712020:abc',
             jira_auto_components=('Checkout', 'API'), jira_title_prefix='[prod] ', jira_points_field='customfield_2', jira_points=3.0, jira_sprint_field='customfield_3')
    made = switched_on(store, jira, s)

    # when
    made.run_once(AT)
    fields = jira.created[0]

    # then
    assert fields['project'] == {'key': 'OPS'} and fields['issuetype'] == {'name': 'Bug'} and fields['summary'] == '[prod] checkout-service ERROR pattern'
    assert fields['priority'] == {'name': 'Highest'} and fields['labels'] == ['skopax', 'incident'] and fields['parent'] == {'key': 'OPS-9'}
    assert fields['assignee'] == {'accountId': '712020:abc'} and fields['components'] == [{'name': 'Checkout'}, {'name': 'API'}]
    assert fields['customfield_2'] == 3.0 and fields['customfield_3'] == 2604
    assert 'a client retries' in str(fields['description']) and '#a=' in str(fields['description'])


@pytest.mark.parametrize('sev,name', [('crit', 'Highest'), ('high', 'High'), ('warn', 'Medium')])
def test_the_priority_follows_the_severity(store: Store, sev: str, name: str):
    # given
    saved(store, opened(KEY, sev))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_min_sev='warning'))

    # when
    made.run_once(AT)

    # then
    assert jira.created[0]['priority'] == {'name': name}


def test_an_empty_priority_map_sends_none_and_the_sprint_follows_its_switch(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_priority=(), jira_sprint_field='customfield_3', jira_sprint_default=False))

    # when
    made.run_once(AT)

    # then
    assert 'priority' not in jira.created[0] and 'customfield_3' not in jira.created[0]


def test_the_hourly_cap_holds_and_each_skipped_card_says_why(store: Store):
    # given
    saved(store, opened(KEY, minutes=12), opened(OTHER, minutes=11), opened('log|checkout-service|ERROR|third', minutes=10))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_hourly_cap=1))

    # when
    first = made.run_once(AT)
    again = made.run_once(AT + 60)
    skipped = [store.anomaly(k) for k in (OTHER, 'log|checkout-service|ERROR|third') if not store.anomaly(k).get('ticket')]

    # then
    assert (first, again, len(jira.created)) == (1, 0, 1)
    assert len(skipped) == 2 and all(c['jiraAuto']['state'] == 'capped' and 'hourly' in c['jiraAuto']['reason'] for c in skipped)
    assert any('hourly' in line for line in lines(store, skipped[0]['key']))


def test_the_next_hour_lets_the_waiting_cards_through(store: Store):
    # given
    saved(store, opened(KEY, minutes=12), opened(OTHER, minutes=11))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_hourly_cap=1))
    made.run_once(AT)

    # when
    later = made.run_once(AT + 3700)

    # then
    assert later == 1 and len(jira.created) == 2


def test_the_cap_fails_closed_when_the_counter_cannot_be_read(store: Store, monkeypatch):
    # given
    saved(store, opened())
    jira = FakeJira()
    made = switched_on(store, jira)
    monkeypatch.setattr(store, 'reserve_jira_auto_slot', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db down')))

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0 and store.anomaly(KEY).get('ticket') is None


def test_a_create_that_never_reached_jira_is_released_and_tried_again_after_a_pause(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira([SourceDown('Jira is unreachable')])
    made = switched_on(store, jira)

    # when
    first = made.run_once(AT)
    too_soon = made.run_once(AT + 5)
    retried = made.run_once(AT + 700)

    # then
    assert (first, too_soon, retried) == (0, 0, 1)
    assert jira.calls == 2 and store.anomaly(KEY)['ticket'] == 'OPS-121'


def test_a_task_that_keeps_failing_before_jira_answers_gives_up_with_a_note(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira([SourceDown('Jira is unreachable')] * 10)
    made = switched_on(store, jira)

    # when
    for n in range(12):
        made.run_once(AT + n * 4000)
    card = store.anomaly(KEY)

    # then
    assert card['jiraAuto']['state'] == 'failed' and card.get('ticket') is None
    assert 0 < jira.calls < 10 and made.status()['lastError']['key'] == KEY


@pytest.mark.parametrize('status', [400, 403, 404, 422])
def test_a_refusal_from_jira_is_not_retried_and_the_card_says_why(store: Store, status: int):
    # given
    saved(store, opened())
    jira = FakeJira([CreateRefused('Jira answered HTTP 400 to the create: summary: required', status, ['summary'])])
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    made.run_once(AT + 5000)
    card = store.anomaly(KEY)

    # then
    assert jira.calls == 1 and card['jiraAuto']['state'] == 'refused' and 'required' in card['jiraAuto']['reason']
    assert any('not created' in line for line in lines(store)) and 'required' in made.status()['lastError']['text']


def test_an_answer_that_may_have_created_the_task_is_never_retried(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira([CreateUnsure('Jira did not answer in time')])
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    made.run_once(AT + 5000)
    card = store.anomaly(KEY)

    # then
    assert jira.calls == 1 and card['jiraAuto']['state'] == 'unsure' and card.get('ticket') is None
    assert any('check Jira' in line for line in lines(store))


def test_a_server_error_after_the_request_went_out_is_treated_as_unsure(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira([CreateRefused('Jira answered HTTP 502 to the create', 502, [])])
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    made.run_once(AT + 5000)

    # then
    assert jira.calls == 1 and store.anomaly(KEY)['jiraAuto']['state'] == 'unsure'


def test_a_busy_jira_is_tried_again_later(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira([CreateRefused('Jira answered HTTP 429 to the create', 429, [])])
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    made.run_once(AT + 700)

    # then
    assert jira.calls == 2 and store.anomaly(KEY)['ticket'] == 'OPS-121'


def test_an_unknown_priority_is_retried_without_it_and_the_card_says_so(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira([CreateRefused('Jira answered HTTP 400 to the create: priority: invalid', 400, ['priority'])])
    made = switched_on(store, jira)

    # when
    made.run_once(AT)
    card = store.anomaly(KEY)

    # then
    assert jira.calls == 2 and 'priority' not in jira.created[0] and card['ticket'] == 'OPS-121'
    assert any('priority' in line for line in lines(store))


def test_a_claim_left_by_a_pod_that_stopped_is_never_retried(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira()
    made = switched_on(store, jira)
    assert store.claim_jira_auto(KEY, 'pod-gone', iso(AT - 7200), iso(AT - 7000))

    # when
    made.run_once(AT)
    card = store.anomaly(KEY)

    # then
    assert jira.calls == 0 and card['jiraAuto']['state'] == 'unsure' and card.get('ticket') is None


def test_the_back_link_goes_out_like_a_manual_task(store: Store):
    # given
    saved(store, opened())
    links = FakeBacklinks()
    made = switched_on(store, FakeJira(), backlinks=links)

    # when
    made.run_once(AT)

    # then
    assert links.sent == [(KEY, 'OPS-121', 'system', True)]


def test_without_a_project_nothing_is_created_and_the_status_says_so(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_project=''))

    # when
    swept = made.run_once(AT)

    # then
    assert (swept, jira.calls) == (0, 0)
    assert made.status()['problem'] and made.status()['on'] is True


@pytest.mark.parametrize('over', [{'jira_auto_project': 'ops lower'}, {'jira_auto_project': 'OPS) OR (1=1'}, {'jira_auto_assignee': 'a b;c'}, {'jira_auto_labels': ('has space',)},
                                  {'jira_auto_epic': 'not-a-key'}, {'jira_auto_issue_type': 'Task\nBug'}])
def test_a_value_that_fails_the_server_side_check_creates_nothing(store: Store, over: dict):
    # given
    saved(store, opened())
    jira = FakeJira()
    made = switched_on(store, jira, conf(**over))

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0 and plan_of(conf(**over))[0] is None and plan_of(conf(**over))[1]


def test_the_plan_reads_the_priority_map_in_either_wording():
    # when
    plan, problems = plan_of(conf(jira_auto_priority=('crit=Highest', 'warn=Low', 'high=High')))

    # then
    assert problems == [] and plan.priorities == {'crit': 'Highest', 'high': 'High', 'warn': 'Low'}


def test_jira_off_creates_nothing(store: Store):
    # given
    saved(store, opened())
    jira = FakeJira()
    jira.enabled = False
    made = switched_on(store, jira)

    # when
    swept = made.run_once(AT)

    # then
    assert (swept, jira.calls) == (0, 0)


def test_the_status_counts_what_was_created_today_and_this_hour(store: Store):
    # given
    saved(store, opened(KEY, minutes=12), opened(OTHER, minutes=11))
    made = switched_on(store, FakeJira())
    made.run_once(AT)

    # when
    status = made.status(AT + 60)

    # then
    assert (status['on'], status['project'], status['createdHour'], status['createdToday'], status['cap']) == (True, 'OPS', 2, 2, 10)
    assert status['lastError'] is None and status['since'] and status['backlog'] == 0


def test_the_backlog_counts_open_cards_that_match_and_queues_them_with_the_cap(store: Store):
    # given
    saved(store, opened(KEY, minutes=600, firstSeen=iso(NOW - 9000)), opened(OTHER, minutes=700, firstSeen=iso(NOW - 9000)), opened('log|checkout-service|ERROR|low', 'warn', minutes=700))
    jira = FakeJira()
    made = switched_on(store, jira, conf(jira_auto_hourly_cap=1), at=AT - 60)

    # when
    count = made.status(AT)['backlog']
    queued = made.queue_backlog('admin@example.com', AT)
    first = made.run_once(AT + 60)
    second = made.run_once(AT + 120)
    next_hour = made.run_once(AT + 3800)

    # then
    assert (count, queued) == (2, 2)
    assert (first, second, next_hour) == (1, 0, 1)
    assert store.anomaly(KEY)['ticket'] and store.anomaly(OTHER)['ticket'] and not store.anomaly('log|checkout-service|ERROR|low').get('ticket')


def test_the_backlog_skips_what_the_rules_skip(store: Store):
    # given
    saved(store, opened(KEY, firstSeen=iso(NOW - 9000), ticket='OPS-5'), opened(OTHER, firstSeen=iso(NOW - 9000), svc='search-service'))
    made = switched_on(store, FakeJira(), conf(jira_auto_skip_services=('search-service',)))

    # then
    assert made.status(AT)['backlog'] == 0 and made.queue_backlog('admin@example.com', AT) == 0


def test_the_jira_links_sweep_does_not_take_a_card_for_its_own_automatic_task(store: Store):
    # given
    saved(store, opened())
    made = switched_on(store, FakeJira())
    made.run_once(AT)
    seen = LinkJira([issue('OPS-121', 'In Development', f'{BASE}/#a=log%7Ccheckout-service%7CERROR%7Cretry', 'Oscar Green')])

    # when
    linked = jira_links(store, seen).run_once()
    card = store.anomaly(KEY)

    # then
    assert linked == [] and card['ticket'] == 'OPS-121' and not card.get('triage') and not card.get('owner')


def test_the_jira_links_sweep_still_takes_a_card_named_by_a_task_somebody_else_made(store: Store):
    # given
    saved(store, opened())
    seen = LinkJira([issue('OPS-9', 'In Development', f'{BASE}/#a=log%7Ccheckout-service%7CERROR%7Cretry', 'Oscar Green')])

    # when
    linked = jira_links(store, seen).run_once()

    # then
    assert linked == [{'card': KEY, 'issue': 'OPS-9'}] and store.anomaly(KEY)['triage'] == 'progress'


def test_a_card_that_was_already_in_scope_and_rose_higher_is_not_ticketed(store: Store):
    # given
    saved(store, opened(KEY, 'crit', minutes=600, sevRises=[{'at': iso(AT - 700), 'from': 'high', 'to': 'crit'}]), opened(OTHER, 'crit', minutes=600, sevRoseAt=iso(AT - 700)))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 1800)

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0


def test_a_hand_set_severity_that_lifts_a_card_into_scope_is_recorded_as_a_rise(store: Store):
    # given
    saved(store, opened(KEY, 'warn', minutes=600))

    # when
    store.set_severity(KEY, 'high', 'alice@example.com')
    card = store.anomaly(KEY)

    # then
    assert [(r['from'], r['to']) for r in card['sevRises']] == [('warn', 'high')] and card['sevRises'][0]['at']


def test_a_hand_set_severity_after_the_switch_does_not_ticket_a_card_that_was_in_scope_already(store: Store):
    # given
    saved(store, opened(KEY, 'high', minutes=600))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 1800)
    store.set_severity(KEY, 'crit', 'alice@example.com')

    # when
    made.run_once(AT)

    # then
    assert jira.calls == 0


def test_a_claim_is_not_lost_to_a_state_write_that_loaded_before_it(store: Store):
    # given
    saved(store, opened())
    loaded = store.load()

    # when
    claimed = store.claim_jira_auto(KEY, 'pod-a', iso(AT), iso(AT))

    # then
    assert claimed
    with pytest.raises(Conflict):
        store.save_state(loaded, loaded['rev'], loaded)
    assert store.anomaly(KEY)['jiraAuto']['state'] == 'claimed'
    fresh = store.load()
    fresh['anomalies'][0]['now'] = 99
    store.save_state(fresh, fresh['rev'], fresh)
    assert store.anomaly(KEY)['jiraAuto']['state'] == 'claimed'


def test_the_scan_leaves_out_cards_that_cannot_qualify_so_old_ones_never_crowd_out_new_ones(store: Store):
    # given
    saved(store, *[opened(f'log|checkout-service|ERROR|old{n}', minutes=900 + n) for n in range(30)], opened(KEY, minutes=11))

    # when
    found = [c['key'] for c in store.jira_auto_candidates(['crit', 'high'], iso(AT - 3000), 5)]

    # then
    assert found == [KEY]


def test_a_second_rise_inside_the_wait_does_not_hide_the_one_that_brought_the_card_into_scope(store: Store):
    # given
    rises = [{'at': iso(AT - 600), 'from': 'warn', 'to': 'high'}, {'at': iso(AT - 300), 'from': 'high', 'to': 'crit'}]
    saved(store, opened(KEY, 'crit', minutes=900, sevRises=rises))
    jira = FakeJira()
    made = switched_on(store, jira, at=AT - 1800)

    # when
    made.run_once(AT)

    # then
    assert len(jira.created) == 1
