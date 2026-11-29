import dataclasses
import json

from fastapi.testclient import TestClient

from skopax.app import create_app
from skopax.contract import SourceDown
from skopax.engine import iso, merge
from skopax.plugins.jira.client import CreateRefused, CreateUnsure
from skopax.remote import HttpError, Unreachable, unsent
from skopax.store import Store
from tests.conftest import anomaly, settings, state
from tests.fake_http import FakeHttp
from tests.test_engine import item, stored
from tests.test_jira_auto import KEY, NOW, calm_heartbeat, opened, saved
from tests.test_jira_backlink import BASE, CREATE, client, drained, remote, with_jira


def refusal(code: int, errors: dict | None = None) -> HttpError:
    return HttpError(code, CREATE, json.dumps({'errors': errors or {}, 'errorMessages': []}))


def create(error: Exception) -> Exception:
    http = FakeHttp({('POST', CREATE): error})
    try:
        client(http).create_issue({'summary': 'x'})
    except Exception as e:
        return e
    raise AssertionError('the create did not fail')


def test_a_400_from_jira_names_the_refused_fields_and_the_status():
    # when
    e = create(refusal(400, {'priority': 'Priority name is not valid'}))

    # then
    assert isinstance(e, CreateRefused) and e.status == 400 and e.fields == ['priority'] and 'priority' in e.text


def test_a_403_and_a_404_and_a_server_error_carry_their_status():
    # then
    assert [create(refusal(code)).status for code in (403, 404, 502)] == [403, 404, 502]


def test_no_key_in_the_answer_is_a_refusal_with_a_success_status():
    # given
    http = FakeHttp({('POST', CREATE): {'id': '1'}})

    # when
    try:
        client(http).create_issue({'summary': 'x'})
    except CreateRefused as e:
        caught = e

    # then
    assert caught.status == 200


def test_a_connection_that_never_opened_is_a_plain_down_and_any_other_failure_is_unsure():
    # when
    never = create(unsent('Jira unreachable'))
    cut = create(Unreachable('Jira gave no full answer within 30 s'))

    # then
    assert type(never) is SourceDown and not getattr(never, 'unsure', False)
    assert isinstance(cut, CreateUnsure) and isinstance(cut, SourceDown) and cut.unsure is True


def test_the_whole_chain_files_the_task_through_the_real_client_and_links_back(store: Store):
    # given
    saved(store, opened(KEY, 'high', minutes=-1, short='ERROR burst', num=12, firstSeen=iso(NOW + 60)))
    http = FakeHttp({('POST', CREATE): {'key': 'OPS-77', 'id': '10077'}, ('POST', remote('OPS-77')): {'id': 1}})
    s = dataclasses.replace(settings(), jira_auto=True, jira_auto_project='OPS', jira_auto_labels=('skopax', 'incident'), jira_auto_priority=('high=High',))
    c = TestClient(create_app(s, store, transport=http, clock=lambda: NOW))
    with_jira(c)

    # when
    c.app.state.jira_auto.observe(c.app.state.jira_auto.settings(), NOW)
    made = c.app.state.jira_auto.run_once(NOW + 700)
    drained(c)
    card = store.anomaly(KEY)
    [(_, _, _, sent)] = http.hits(CREATE)
    [(_, _, _, linked)] = http.hits(remote('OPS-77'))

    # then
    assert made == 1 and (card['ticket'], card.get('triage'), card.get('owner')) == ('OPS-77', None, None)
    assert sent['fields']['labels'] == ['skopax', 'incident'] and sent['fields']['priority'] == {'name': 'High'} and sent['fields']['project'] == {'key': 'OPS'}
    assert linked['object']['url'] == f'{BASE}/c/12'


def test_a_reopened_card_keeps_the_marks_and_a_card_that_rose_is_stamped():
    # given
    t = NOW
    state_now = {'initialized': True, 'muted': [], 'anomalies': [
        stored('cf-cert|a', status='cleared', sev='high', clearedAt=iso(t - 600), ticket='OPS-5', jiraAuto={'state': 'done', 'issue': 'OPS-5', 'at': iso(t - 3000), 'tries': 1}, jiraAutoQueue={'by': 'a', 'at': iso(t - 4000)}),
        stored('cf-cert|b', sev='warn'), stored('cf-cert|c', sev='high')]}

    # when
    merge(state_now, [item('cf-cert|a', sev='high'), item('cf-cert|b', sev='high'), item('cf-cert|c', sev='high')], {'cf': True}, t)
    by_key = {a['key']: a for a in state_now['anomalies']}

    # then
    assert by_key['cf-cert|a']['jiraAuto']['state'] == 'done' and by_key['cf-cert|a']['ticket'] == 'OPS-5' and by_key['cf-cert|a']['jiraAutoQueue']['by'] == 'a'
    assert by_key['cf-cert|b']['sevRises'] == [{'at': iso(t), 'from': 'warn', 'to': 'high'}] and not by_key['cf-cert|c'].get('sevRises')


def test_the_sender_marks_a_refused_connection_as_never_sent_and_leaves_a_timeout_unmarked(monkeypatch):
    # given
    import socket
    import urllib.error

    from skopax import remote

    def failing(reason: BaseException):
        def open_direct(req, timeout, context=None, follow=True):
            raise urllib.error.URLError(reason)
        return open_direct

    send = remote.sender(proxied=False)
    got = {}

    # when
    for name, reason in (('refused', ConnectionRefusedError(61, 'refused')), ('dns', socket.gaierror(8, 'unknown host')), ('timeout', TimeoutError('slow')), ('reset', ConnectionResetError(54, 'reset'))):
        monkeypatch.setattr(remote, 'open_direct', failing(reason))
        try:
            send('POST', 'https://jira.example.com/rest/api/3/issue', {}, b'{}', 5.0)
        except Unreachable as e:
            got[name] = (type(e).__name__, getattr(e, 'not_sent', False))

    # then
    assert got == {'refused': ('Unreachable', True), 'dns': ('Unreachable', True), 'timeout': ('TimedOut', False), 'reset': ('Unreachable', False)}
