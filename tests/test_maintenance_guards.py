from skopax import maintenance, reminders
from skopax.autoassign import open_and_free
from skopax.autosend import AutoSend
from skopax.engine import iso
from skopax.jiraauto import JiraAuto, Plan
from skopax.oncall import OnCalls
from skopax.store import Store
from tests.test_engine import NOW
from tests.test_jira_auto import FakeJira, conf
from tests.test_oncall_card import fake_runtime, fixture_plugin


def group_card() -> dict:
    w = maintenance.windows_of([{'id': 'n1', 'startsAt': iso(NOW - 3600), 'endsAt': iso(NOW + 3600), 'summary': 'OS upgrade', 'by': 'alice@example.com'}], NOW)[0]
    return maintenance.parent_card(w, iso(NOW - 600)) | {'slackPost': {'at': iso(NOW - 3000)}}


def test_auto_send_never_treats_the_group_card_as_live(store: Store):
    # given
    send = AutoSend(store, lambda key: None, lambda report_id: None, on=lambda: True, ready=lambda: True)

    # when
    live = send.live(group_card())

    # then
    assert live is False


def test_auto_assign_never_picks_the_group_card():
    # when
    free = open_and_free(group_card() | {'sev': 'high'})

    # then
    assert free is False


def test_reminders_never_wait_on_the_group_card():
    # when
    waiting = reminders.waiting(group_card(), {}, {}, NOW + 86400)

    # then
    assert waiting is False


def test_the_jira_auto_ticket_path_never_judges_the_group_card_fit(store: Store):
    # given
    plan = Plan('OPS', 'warn', ('crit', 'high', 'warn', 'info'), 0, False, frozenset(), frozenset(), 'Task', {}, (), '', '', (), 5)
    auto = JiraAuto(store, FakeJira(), lambda: conf(), 'https://skopax.example.com')

    # when
    verdict = auto.judge(group_card() | {'sev': 'high'}, plan, 0.0, NOW)

    # then
    assert verdict == 'severity'


def test_the_on_call_rows_are_never_looked_up_for_the_group_card(store: Store):
    # given
    seen = []

    def lookup(ctx, card):
        seen.append(card)
        return {'service': card['svc'], 'names': ['Ann'], 'until': '', 'pageable': False}

    calls = OnCalls(fake_runtime(store, fixture_plugin(lookup)))

    # when
    rows = calls.rows(group_card())

    # then
    assert rows == [] and seen == []


def test_the_group_card_as_the_engine_builds_it_is_not_free_for_auto_assign_or_the_on_call_page():
    # given
    card = group_card()

    # then
    assert open_and_free(card) is False and card['sev'] == 'info'
