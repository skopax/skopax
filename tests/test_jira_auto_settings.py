import dataclasses
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skopax import jiraauto, locales, messages
from skopax.app import create_app
from skopax.config import load_settings
from skopax.engine import iso
from skopax.store import Store
from skopax.tunables import Invalid, parse, registry
from tests.conftest import AUTH, anomaly, settings, state
from tests.test_auth import ROLE, TokenEndpoint, access_token, app_client, log_in
from tests.test_jira_auto import AT, KEY, NOW, FakeJira

ROOT = Path(jiraauto.__file__).parent.parent
KEYS = {
    'jira.auto': ('JIRA_AUTO', 'bool'), 'jira.auto-project': ('JIRA_AUTO_PROJECT', 'text'), 'jira.auto-min-sev': ('JIRA_AUTO_MIN_SEV', 'choice'),
    'jira.auto-wait-minutes': ('JIRA_AUTO_WAIT_MINUTES', 'int'), 'jira.auto-after-investigation': ('JIRA_AUTO_AFTER_INVESTIGATION', 'bool'), 'jira.auto-services': ('JIRA_AUTO_SERVICES', 'list'),
    'jira.auto-skip-services': ('JIRA_AUTO_SKIP_SERVICES', 'list'), 'jira.auto-issue-type': ('JIRA_AUTO_ISSUE_TYPE', 'text'), 'jira.auto-priority': ('JIRA_AUTO_PRIORITY', 'list'),
    'jira.auto-labels': ('JIRA_AUTO_LABELS', 'list'), 'jira.auto-epic': ('JIRA_AUTO_EPIC', 'text'), 'jira.auto-assignee': ('JIRA_AUTO_ASSIGNEE', 'text'),
    'jira.auto-components': ('JIRA_AUTO_COMPONENTS', 'list'), 'jira.auto-hourly-cap': ('JIRA_AUTO_HOURLY_CAP', 'int'),
}
UI_STRINGS = ('Automatic tasks', 'Create tasks for the {0} open cards that match', 'Click again to create {0} tasks; the hourly limit still applies, so they go out over time',
              'Automatic tasks are on for project {0}', 'Automatic tasks are off', 'Created this hour: {0} of {1}', 'Created today: {0}', 'Last error: {0}', '{0} cards queued',
              'The tasks could not be queued', 'No card matches right now')
ENV = {'JIRA_AUTO': 'true', 'JIRA_AUTO_PROJECT': 'OPS', 'JIRA_AUTO_MIN_SEV': 'warning', 'JIRA_AUTO_WAIT_MINUTES': '0', 'JIRA_AUTO_AFTER_INVESTIGATION': 'true', 'JIRA_AUTO_SERVICES': 'a-svc, b-svc',
       'JIRA_AUTO_SKIP_SERVICES': 'c-svc', 'JIRA_AUTO_ISSUE_TYPE': 'Bug', 'JIRA_AUTO_PRIORITY': 'critical=Blocker', 'JIRA_AUTO_LABELS': 'skopax,incident', 'JIRA_AUTO_EPIC': 'OPS-9',
       'JIRA_AUTO_ASSIGNEE': '712020:abc', 'JIRA_AUTO_COMPONENTS': 'Checkout, API', 'JIRA_AUTO_HOURLY_CAP': '5'}


class Tick:
    def __init__(self, start: float = NOW):
        self.now = start

    def __call__(self) -> float:
        self.now += 10
        return self.now


def test_every_key_exists_with_its_environment_name_and_kind():
    # given
    known = {t.key: t for t in registry()}

    # then
    assert {k: (known[k].kind, known[k].group) for k in KEYS} == {k: (v[1], 'Jira tasks') for k, v in KEYS.items()}
    assert (known['jira.auto-wait-minutes'].low, known['jira.auto-wait-minutes'].high, known['jira.auto-hourly-cap'].low, known['jira.auto-hourly-cap'].high) == (0, 1440, 1, 100)
    assert known['jira.auto-min-sev'].choices == ('critical', 'high', 'warning')


def test_the_keys_sit_in_their_own_card_of_the_jira_tasks_section(client):
    # when
    items = {i['key']: i for i in client.get('/api/admin/settings', headers=AUTH).json()['items']}

    # then
    assert {items[k]['card'] for k in KEYS} == {'Automatic tasks'}
    assert (items['jira.auto']['value'], items['jira.auto-min-sev']['value'], items['jira.auto-wait-minutes']['value'], items['jira.auto-priority']['value']) == ('false', 'high', '10', 'critical=Highest, high=High, warning=Medium')


def test_the_environment_names_load_into_the_settings():
    # when
    default = load_settings(env={})
    given = load_settings(env=ENV)

    # then
    assert (default.jira_auto, default.jira_auto_project, default.jira_auto_hourly_cap) == (False, '', 10)
    assert (given.jira_auto, given.jira_auto_project, given.jira_auto_min_sev, given.jira_auto_wait_minutes, given.jira_auto_after_investigation) == (True, 'OPS', 'warning', 0, True)
    assert (given.jira_auto_services, given.jira_auto_skip_services, given.jira_auto_issue_type, given.jira_auto_priority) == (('a-svc', 'b-svc'), ('c-svc',), 'Bug', ('critical=Blocker',))
    assert (given.jira_auto_labels, given.jira_auto_epic, given.jira_auto_assignee, given.jira_auto_components, given.jira_auto_hourly_cap) == (('skopax', 'incident'), 'OPS-9', '712020:abc', ('Checkout', 'API'), 5)


def test_an_empty_priority_map_in_the_environment_sends_none():
    # then
    assert load_settings(env={'JIRA_AUTO_PRIORITY': ''}).jira_auto_priority == ()


def test_numbers_and_the_floor_are_kept_inside_their_range():
    # when
    low = load_settings(env={'JIRA_AUTO_WAIT_MINUTES': '-4', 'JIRA_AUTO_HOURLY_CAP': '0', 'JIRA_AUTO_MIN_SEV': 'info'})
    high = load_settings(env={'JIRA_AUTO_WAIT_MINUTES': '99999', 'JIRA_AUTO_HOURLY_CAP': '5000'})

    # then
    assert (low.jira_auto_wait_minutes, low.jira_auto_hourly_cap, low.jira_auto_min_sev) == (0, 1, 'high')
    assert (high.jira_auto_wait_minutes, high.jira_auto_hourly_cap) == (1440, 100)


@pytest.mark.parametrize('key,value', [('jira.auto-project', 'ops lower!'), ('jira.auto-project', 'OPS) OR (1=1'), ('jira.auto-project', 'X'), ('jira.auto-assignee', 'a b;c'), ('jira.auto-assignee', 'x' * 200),
                                       ('jira.auto-labels', 'has space'), ('jira.auto-labels', 'a,b c'), ('jira.auto-epic', 'not-a-key'), ('jira.auto-epic', 'OPS-1;DROP'),
                                       ('jira.auto-issue-type', 'Task\nBug'), ('jira.auto-issue-type', '<b>'), ('jira.auto-priority', 'urgent=High'), ('jira.auto-priority', 'high'),
                                       ('jira.auto-priority', 'high=Bad;Name'), ('jira.auto-components', 'Good,<script>'), ('jira.auto-services', 'bad|name'), ('jira.auto-skip-services', 'a;b'),
                                       ('jira.auto-wait-minutes', '1441'), ('jira.auto-wait-minutes', '-1'), ('jira.auto-hourly-cap', '0'), ('jira.auto-hourly-cap', '101'), ('jira.auto-min-sev', 'info')])
def test_a_bad_value_is_refused_when_it_is_saved(key: str, value: str):
    # given
    known = {t.key: t for t in registry()}

    # then
    with pytest.raises(Invalid):
        parse(known[key], value, settings())


def test_good_values_are_accepted_and_the_project_is_kept_in_capitals():
    # given
    known = {t.key: t for t in registry()}
    base = settings()

    # then
    assert parse(known['jira.auto-project'], 'ops', base) == 'OPS'
    assert parse(known['jira.auto-priority'], 'critical=Highest, high=High, warning=Medium', base) == ('critical=Highest', 'high=High', 'warning=Medium')
    assert parse(known['jira.auto-priority'], '', base) == ()
    assert parse(known['jira.auto-labels'], 'skopax, incident', base) == ('skopax', 'incident')
    assert parse(known['jira.auto-assignee'], '712020:abc-123', base) == '712020:abc-123'
    assert parse(known['jira.auto-epic'], 'ops-12', base) == 'OPS-12'


def test_switching_it_on_without_a_project_shows_a_problem_on_the_project_setting(client):
    # when
    client.put('/api/admin/settings', json={'key': 'jira.auto', 'value': 'true'}, headers=AUTH)
    empty = {i['key']: i for i in client.get('/api/admin/settings', headers=AUTH).json()['items']}['jira.auto-project']
    client.put('/api/admin/settings', json={'key': 'jira.auto-project', 'value': 'ops'}, headers=AUTH)
    filled = {i['key']: i for i in client.get('/api/admin/settings', headers=AUTH).json()['items']}['jira.auto-project']

    # then
    assert 'project' in empty['problem'] and 'nothing is created' in empty['problem'] and filled['value'] == 'OPS' and 'problem' not in filled


def test_the_switch_moment_is_stored_when_the_setting_goes_on_and_moves_when_it_goes_on_again(store: Store):
    # given
    with TestClient(create_app(settings(), store, clock=Tick())) as c:
        # when
        c.put('/api/admin/settings', json={'key': 'jira.auto', 'value': 'true'}, headers=AUTH)
        first = dict(store.jira_auto_state())
        c.put('/api/admin/settings', json={'key': 'jira.auto', 'value': 'false'}, headers=AUTH)
        off = dict(store.jira_auto_state())
        c.put('/api/admin/settings', json={'key': 'jira.auto', 'value': 'true'}, headers=AUTH)
        second = dict(store.jira_auto_state())

    # then
    assert (first['on'], off['on'], second['on']) == (True, False, True) and second['since'] > first['since']


def test_the_job_runs_only_while_the_setting_is_on(store: Store):
    # when
    with TestClient(create_app(settings(), store)) as c:
        off = {j.name for j in c.app.state.scheduler.jobs}
        c.put('/api/admin/settings', json={'key': 'jira.auto', 'value': 'true'}, headers=AUTH)
        on = {j.name for j in c.app.state.scheduler.jobs}

    # then
    assert jiraauto.RUN not in off and jiraauto.RUN in on


def test_the_status_route_reports_the_state_and_the_backlog_count(store: Store):
    # given
    store.save_state(state(anomaly(KEY, 'high', firstSeen=iso(NOW - 9000)), anomaly('log|checkout-service|ERROR|low', 'warn', firstSeen=iso(NOW - 9000))), None)

    # when
    with TestClient(create_app(dataclasses.replace(settings(), jira_auto=True, jira_auto_project='OPS'), store)) as c:
        got = c.get('/api/admin/jira-auto', headers=AUTH).json()

    # then
    assert (got['on'], got['project'], got['backlog'], got['cap'], got['createdHour'], got['createdToday'], got['lastError']) == (True, 'OPS', 1, 10, 0, 0, None)


def test_the_backlog_needs_a_confirm_and_then_queues_the_cards_and_says_how_many(store: Store):
    # given
    store.save_state(state(anomaly(KEY, 'high', firstSeen=iso(NOW - 9000)), anomaly('log|checkout-service|ERROR|two', 'crit', firstSeen=iso(NOW - 9000))), None)

    # when
    with TestClient(create_app(dataclasses.replace(settings(), jira_auto=True, jira_auto_project='OPS'), store)) as c:
        c.app.state.jira_auto.jira = FakeJira()
        refused = c.post('/api/admin/jira-auto/backlog', json={}, headers=AUTH)
        unconfirmed = c.post('/api/admin/jira-auto/backlog', json={'confirm': False}, headers=AUTH)
        done = c.post('/api/admin/jira-auto/backlog', json={'confirm': True}, headers=AUTH)
        again = c.post('/api/admin/jira-auto/backlog', json={'confirm': True}, headers=AUTH)

    # then
    assert (refused.status_code, unconfirmed.status_code) == (422, 422)
    assert done.status_code == 200 and done.json() == {'queued': 2} and again.json() == {'queued': 0}
    assert store.anomaly(KEY)['jiraAutoQueue']['by']


def test_the_backlog_is_refused_while_the_feature_is_off(store: Store):
    # given
    store.save_state(state(anomaly(KEY, 'high', firstSeen=iso(NOW - 9000))), None)

    # when
    with TestClient(create_app(settings(), store)) as c:
        got = c.post('/api/admin/jira-auto/backlog', json={'confirm': True}, headers=AUTH)

    # then
    assert got.status_code == 409 and 'off' in got.json()['detail'] and store.anomaly(KEY).get('jiraAutoQueue') is None


def test_only_admins_see_the_status_and_queue_the_backlog(store: Store):
    # given
    store.save_state(state(anomaly(KEY, 'high', firstSeen=iso(NOW - 9000))), None)
    guest = app_client(store)
    operator = app_client(store, TokenEndpoint(access_token([ROLE])))
    log_in(operator)

    # when
    codes = [guest.get('/api/admin/jira-auto').status_code, operator.get('/api/admin/jira-auto').status_code,
             guest.post('/api/admin/jira-auto/backlog', json={'confirm': True}).status_code, operator.post('/api/admin/jira-auto/backlog', json={'confirm': True}).status_code]

    # then
    assert codes == [401, 403, 401, 403] and store.anomaly(KEY).get('jiraAutoQueue') is None


def test_a_cross_site_post_from_a_signed_in_admin_is_refused(store: Store):
    # given
    store.save_state(state(anomaly(KEY, 'high', firstSeen=iso(NOW - 9000))), None)
    admin = app_client(store, TokenEndpoint(access_token(['SKOPAX_ADMIN'], sub='admin.user@example.com')))
    log_in(admin)

    # when
    got = admin.post('/api/admin/jira-auto/backlog', json={'confirm': True}, headers={'Origin': 'https://evil.example.org'})

    # then
    assert got.status_code == 403 and store.anomaly(KEY).get('jiraAutoQueue') is None


def test_the_docs_name_every_key_and_environment_variable_in_ascii():
    # given
    configuration = (ROOT / 'docs' / 'configuration.md').read_text(encoding='utf-8')

    # then
    for key, (env, _) in KEYS.items():
        line = next((x for x in configuration.splitlines() if x.startswith(f'- `{env}`')), '')
        assert f'`{key}`' in line and 'default' in line and line.isascii(), key


def test_the_automatic_tasks_section_gives_a_worked_example_and_the_start_rule():
    # given
    plugins = (ROOT / 'docs' / 'plugins.md').read_text(encoding='utf-8')
    section = plugins.split('Automatic tasks', 1)[1].split('\n#', 1)[0]

    # then
    assert section.isascii() and 'JIRA_AUTO=true' in section and 'JIRA_AUTO_PROJECT=OPS' in section and 'skopax,incident' in section
    assert 'switched on' in section and 'never tickets the existing backlog' in section


def test_the_changelog_has_an_added_line_under_the_unreleased_section():
    # given
    changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
    head = re.split(r'\n## 0\.8\.0 \((?:unreleased|\d{4}-\d\d-\d\d)\)\n', changelog, maxsplit=1)[1].split('\n## ', 1)[0]

    # then
    assert 'jira.auto' in head and head.isascii()


@pytest.mark.parametrize('lang', ['de', 'es', 'fr', 'tr'])
def test_the_new_page_strings_are_translated(lang: str):
    # given
    page = json.loads((locales.ROOT / lang / 'page.json').read_text(encoding='utf-8'))['page']

    # then
    assert [s for s in UI_STRINGS if not page.get(s)] == []


@pytest.mark.parametrize('lang', ['de', 'es', 'fr', 'tr'])
def test_the_new_server_messages_are_translated(lang: str):
    # given
    pack = json.loads((locales.ROOT / lang / 'messages.json').read_text(encoding='utf-8'))
    wanted = [k for k in messages.MESSAGES if k.startswith('jiraauto.')]

    # then
    assert wanted and [k for k in wanted if not pack.get(k)] == []
