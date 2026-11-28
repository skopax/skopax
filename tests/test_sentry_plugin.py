import json
import logging
import pathlib
import ssl
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

import pytest

from skopax.contract import InstanceInfo
from skopax.messages import msg
from skopax.plugins import sentry
from skopax.plugins.sentry import engine, tools
from skopax.registry import BUILTIN, Registry, describe
from skopax.remote import HttpError, Reply, Unreachable

URL = 'https://sentry.example.com'
ORG = 'acme'
TOKEN = 'fake-token-0a1b2c3d4e5f'
NOW = 1_792_224_000.0
BASE = f'{URL}/api/0/organizations/{ORG}'
PROJECTS = f'{BASE}/projects/'
ISSUES = f'{BASE}/issues/'
RELEASES = f'{BASE}/releases/'
PROJECT_ROWS = [{'id': '11', 'slug': 'shop', 'name': 'Shop'}, {'id': '12', 'slug': 'checkout-service', 'name': 'Checkout'}, {'id': '13', 'slug': 'internal-tools', 'name': 'Internal'}]


def row(issue_id, project='shop', level='error', count=5, users=2, title='TypeError: cannot read price', culprit='app.cart in total', substatus='new'):
    ids = {p['slug']: p['id'] for p in PROJECT_ROWS}
    return {'id': str(issue_id), 'shortId': f'SHOP-{issue_id}', 'title': title, 'culprit': culprit, 'level': level, 'status': 'unresolved', 'substatus': substatus,
            'firstSeen': '2026-11-27T10:00:00Z', 'lastSeen': '2026-11-27T11:30:00Z', 'count': str(count), 'userCount': users,
            'project': {'id': ids[project], 'slug': project, 'name': project}, 'permalink': 'https://evil.example.org/x'}


class Sentry:
    def __init__(self, new=(), regressed=(), volume=(), listing=(), projects=None):
        self.new, self.regressed, self.volume, self.listing = list(new), list(regressed), list(volume), list(listing)
        self.projects = list(PROJECT_ROWS if projects is None else projects)
        self.calls: list[tuple[str, dict, dict]] = []
        self.fail: dict = {}
        self.body: dict = {}
        self.releases: list = []
        self.event: dict = {}
        self.detail: dict = {}
        self.unfiltered = False

    def __call__(self, method, url, headers, data, timeout):
        base = url.split('?')[0]
        query = parse_qs(urlsplit(url).query)
        self.calls.append((method, base, query, dict(headers), timeout))
        if base in self.fail:
            raise self.fail[base]
        if base in self.body:
            return Reply(self.body[base], {})
        if base == PROJECTS:
            return self.page(self.projects, query)
        if base == ISSUES:
            q = query.get('query', [''])[0]
            rows = self.new if 'firstSeen' in q else self.regressed if 'is:regressed' in q else self.volume if 'lastSeen' in q and query.get('sort') == ['freq'] else self.listing
            if not self.unfiltered and query.get('project'):
                rows = [r for r in rows if r['project']['id'] in query['project']]
            return self.page(rows, query)
        if base == RELEASES:
            return self.page(self.releases, query)
        if base.startswith(ISSUES) and base.endswith('/events/latest/'):
            return Reply(self.event, {})
        if base.startswith(ISSUES):
            issue_id = base[len(ISSUES):].strip('/')
            found = self.detail.get(issue_id)
            if found is None:
                raise HttpError(404, base)
            return Reply(found, {})
        raise HttpError(404, base)

    def page(self, rows, query):
        start = int(query.get('cursor', ['0:0:0'])[0].split(':')[1])
        size = int((query.get('limit') or query.get('per_page') or ['100'])[0])
        chunk = rows[start:start + size]
        more = start + size < len(rows)
        link = f'<{PROJECTS}?cursor=0:{start + size}:0>; rel="next"; results="{"true" if more else "false"}"; cursor="0:{start + size}:0"'
        return Reply(chunk, {'link': link})

    def hits(self, base: str) -> list:
        return [c for c in self.calls if c[1] == base]


@dataclass
class Ctx:
    http_: object
    config: dict = field(default_factory=lambda: {'url': URL, 'organization': ORG, 'token': TOKEN})
    now: float = NOW
    cards: list = field(default_factory=list)
    rule_values: dict = field(default_factory=dict)

    @property
    def instance(self) -> InstanceInfo:
        return InstanceInfo('main', True, None, self.config)

    def http(self):
        return self.http_

    def open_cards(self, plugin_wide: bool = False) -> list:
        return self.cards

    def rules(self, set_id: str) -> dict:
        return dict(self.rule_values)


def keys(sweep) -> list[str]:
    return sorted(c['key'] for c in sweep.result.found)


def only(sweep) -> dict:
    (card,) = sweep.result.found
    return card


def test_the_plugin_is_built_in_loads_and_has_the_read_only_shape():
    # when
    found = Registry.load({}).get('sentry')
    plugin = sentry.PLUGIN

    # then
    assert 'skopax.plugins.sentry' in BUILTIN and found is not None and found.state == 'ok' and found.plugin is plugin
    assert (plugin.category, plugin.panels, plugin.outbound, plugin.checks[0].id, plugin.checks[0].tool) == ('alerts', (), None, 'sentry', 'sentry_issues')
    assert (plugin.checks[0].period, plugin.rules[0].id) == (1800, 'rules')
    assert [(f.key, f.kind, f.required) for f in plugin.fields][:5] == [('url', 'url', True), ('organization', 'text', True), ('token', 'secret', True), ('projects', 'text', False),
                                                                      ('environment', 'text', False)]
    assert plugin.fields[0].default == 'https://sentry.io' and plugin.capabilities.secrets == ('token',) and plugin.capabilities.hosts == ('@url',)
    assert [t.name for t in plugin.tools] == ['sentry_issues', 'sentry_issue', 'sentry_releases'] and {t.kind for t in plugin.tools} == {'read'} and all(t.scan for t in plugin.tools)
    assert describe(plugin, icon=True)['id'] == 'sentry' and plugin.knowledge[0].text and plugin.setup.steps


def test_the_form_refuses_a_bad_organization_project_list_and_environment():
    # then
    assert engine.check_slug('acme-eu_1') is None and engine.check_slug('acme/../x') and engine.check_slug('') and engine.check_slug('a b')
    assert engine.check_projects('') is None and engine.check_projects('shop, checkout-service') is None and engine.check_projects('shop, bad slug') and engine.check_projects('a/b')
    assert engine.check_projects(','.join(f'p{i}' for i in range(engine.MAX_PROJECT_SLUGS + 1)))
    assert engine.check_environment('') is None and engine.check_environment('production') is None and engine.check_environment('a&b') and engine.check_environment('x' * 65)


def test_a_client_with_a_bad_setting_refuses_before_any_call():
    # given
    http = Sentry()
    ctx = Ctx(http, {'url': URL, 'organization': 'acme/../evil', 'token': TOKEN})

    # when
    sweep = sentry.run(ctx)
    result = sentry.test(ctx)

    # then
    assert not sweep.result.ok and sweep.result.status.startswith('error: ') and not result.ok and http.calls == []


def test_test_connection_reads_projects_and_issues_and_summarises_without_the_token():
    # given
    http = Sentry()

    # when
    result = sentry.test(Ctx(http))

    # then
    assert result.ok and result.summary == f'Sentry \u00b7 {ORG} \u00b7 3 projects' and TOKEN not in result.summary
    assert [c[1] for c in http.calls] == [PROJECTS, ISSUES] and all(c[0] == 'GET' for c in http.calls)


def test_test_connection_names_a_missing_project_and_a_refused_token_and_a_missing_permission():
    # given
    config = {'url': URL, 'organization': ORG, 'token': TOKEN, 'projects': 'shop, nope'}
    refused, forbidden, no_issues = Sentry(), Sentry(), Sentry()
    refused.fail[PROJECTS] = HttpError(401, PROJECTS, f'bad {TOKEN}')
    forbidden.fail[PROJECTS] = HttpError(403, PROJECTS)
    no_issues.fail[ISSUES] = HttpError(403, ISSUES)

    # when
    missing = sentry.test(Ctx(Sentry(), config))
    first, second, third = sentry.test(Ctx(refused)), sentry.test(Ctx(forbidden)), sentry.test(Ctx(no_issues))

    # then
    assert not missing.ok and 'nope' in missing.summary
    assert not first.ok and 'HTTP 401' in first.summary and 'refused' in first.summary
    assert not second.ok and 'project:read' in second.summary and 'cannot read projects' in second.summary
    assert not third.ok and 'event:read' in third.summary
    assert all(TOKEN not in r.summary for r in (missing, first, second, third))


def test_a_new_issue_opens_one_card_with_the_issue_facts_a_stable_key_and_no_untrusted_link():
    # given
    ctx = Ctx(Sentry(new=[row(4821, count=7, users=3)]))

    # when
    sweep = sentry.run(ctx)

    # then
    card = only(sweep)
    assert (card['key'], card['src'], card['sig'], card['sev'], card['svc'], card['sub'], card['label'], card['ranKey']) == (
        'sentry-issue|-/shop|4821', 'sentry', 'sentry-issue', 'warn', 'shop', '4821', 'new issue', 'sentry:4821')
    for fact in ('project shop', 'TypeError: cannot read price', 'app.cart in total', '2026-11-27T10:00:00Z', '2026-11-27T11:30:00Z', '7 events', '3 users'):
        assert fact in card['what']
    assert 'evil.example.org' not in json.dumps(card) and card['short'].startswith('WARN shop new issue: TypeError')
    assert sweep.result.ok and sweep.result.ran[0] == 'sentry' and 'sentry:4821' not in sweep.result.ran


def test_the_card_link_is_built_from_the_instance_address_and_only_when_it_is_https():
    # given
    card = only(sentry.run(Ctx(Sentry(new=[row(4821)]))))
    info = InstanceInfo('main', True, None, {'url': URL, 'organization': ORG})
    plain = InstanceInfo('main', True, None, {'url': 'http://sentry.local', 'organization': ORG})

    # then
    assert sentry.links(card, info) == [{'label': 'Sentry issue', 'url': f'{URL}/organizations/{ORG}/issues/4821/'}]
    assert sentry.links(card, plain) is None and sentry.links(dict(card, src='other'), info) is None
    assert sentry.links(dict(card, issueId='4821/../x'), info) is None


def test_a_regressed_issue_opens_a_card_even_with_few_events():
    # given
    ctx = Ctx(Sentry(regressed=[row(77, count=1, users=1, substatus='regressed')]))

    # when
    card = only(sentry.run(ctx))

    # then
    assert card['key'] == 'sentry-issue|-/shop|77' and card['label'] == 'regressed' and card['sev'] == 'warn' and 'came back' in card['what']


def test_a_new_issue_below_the_new_events_floor_opens_no_card_until_the_floor_is_lowered():
    # given
    http = Sentry(new=[row(5, count=2)])

    # when
    quiet = sentry.run(Ctx(http, rule_values={'new_events': 3}))
    open_ = sentry.run(Ctx(http, rule_values={'new_events': 2}))

    # then
    assert quiet.result.found == [] and keys(open_) == ['sentry-issue|-/shop|5']


@pytest.mark.parametrize('level,count,users,sev', [('fatal', 150, 25, 'crit'), ('fatal', 150, 5, 'high'), ('error', 150, 100, 'high'), ('warning', 150, 100, 'warn'),
                                                   ('info', 150, 1, 'info'), ('debug', 150, 1, 'info'), ('weird', 150, 1, 'high')])
def test_an_issue_past_the_event_threshold_takes_its_severity_from_its_level_and_users(level, count, users, sev):
    # given
    ctx = Ctx(Sentry(volume=[row(9, level=level, count=count, users=users)]))

    # when
    card = only(sentry.run(ctx))

    # then
    assert card['sev'] == sev and card['label'] == 'errors up' and '150 events' in card['what']


def test_an_issue_under_the_event_threshold_opens_no_card_and_the_threshold_is_a_rule():
    # given
    http = Sentry(volume=[row(9, count=99)])

    # when
    quiet = sentry.run(Ctx(http))
    loud = sentry.run(Ctx(http, rule_values={'volume_events': 50}))

    # then
    assert quiet.result.found == [] and keys(loud) == ['sentry-issue|-/shop|9']


def test_the_card_key_survives_a_new_issue_turning_into_a_surge_and_back_to_the_same_pass_result():
    # given
    ctx = Ctx(Sentry(new=[row(31, count=4)]))
    first = only(sentry.run(ctx))
    ctx = Ctx(Sentry(new=[row(31, count=400, users=30, level='fatal')], volume=[row(31, count=400, users=30, level='fatal')]))

    # when
    second = only(sentry.run(ctx))
    again = only(sentry.run(ctx))

    # then
    assert first['key'] == second['key'] == again['key'] == 'sentry-issue|-/shop|31'
    assert (first['sev'], second['sev'], second['label']) == ('warn', 'crit', 'errors up') and second['short'] == again['short']


def test_an_issue_in_two_lists_makes_one_card_that_names_both_reasons():
    # given
    ctx = Ctx(Sentry(new=[row(8, count=200)], regressed=[row(8, count=200)], volume=[row(8, count=200)]))

    # when
    card = only(sentry.run(ctx))

    # then
    assert card['sev'] == 'high' and 'passes 100' in card['what'] and 'came back' in card['what'] and 'first seen in the window' in card['what']


def test_a_resolved_issue_lets_its_card_settle_while_a_quiet_open_one_is_not_held_back():
    # given
    http = Sentry(new=[row(1), row(2)])
    ctx = Ctx(http)
    first = sentry.run(ctx)
    ctx.cards = list(first.result.found)
    http.new = [row(2)]

    # when
    second = sentry.run(ctx)

    # then
    assert keys(first) == ['sentry-issue|-/shop|1', 'sentry-issue|-/shop|2'] and keys(second) == ['sentry-issue|-/shop|2']
    assert set(second.result.ran) >= {'sentry', 'sentry:1', 'sentry:2', 'sentry:access:projects', 'sentry:access:issues'}
    assert 'sentry:1' in second.result.ran and 'sentry:1' not in [c['ranKey'] for c in second.result.found]


def test_a_card_for_a_quiet_but_still_unresolved_issue_settles_once_the_window_passes():
    # given
    http = Sentry(volume=[row(12, count=400)])
    ctx = Ctx(http)
    first = sentry.run(ctx)
    ctx.cards = list(first.result.found)
    http.volume = [row(12, count=10)]

    # when
    second = sentry.run(ctx)

    # then
    assert keys(first) == ['sentry-issue|-/shop|12'] and second.result.found == [] and 'sentry:12' in second.result.ran and 'sentry' in second.result.ran


def test_list_rows_and_cards_carry_no_release_because_only_the_single_issue_answer_has_one():
    # given
    http = Sentry(new=[row(1)], listing=[row(1)])

    # when
    card = only(sentry.run(Ctx(http)))
    listed = tools.issues(issue_ctx(http), {})

    # then
    assert 'release' not in card['what'] and 'release' not in listed['issues'][0]


def test_the_issue_queries_carry_the_window_the_projects_the_environment_and_only_read_with_a_bearer_token():
    # given
    config = {'url': URL, 'organization': ORG, 'token': TOKEN, 'projects': 'shop,checkout-service', 'environment': 'production'}
    http = Sentry(new=[row(1)])

    # when
    sentry.run(Ctx(http, config, rule_values={'window_hours': 6, 'volume_events': 10}))

    # then
    issue_calls = http.hits(ISSUES)
    assert [c[2]['query'][0] for c in issue_calls] == ['is:unresolved firstSeen:-6h', 'is:regressed lastSeen:-6h', 'is:unresolved lastSeen:-6h']
    assert all(c[2]['project'] == ['11', '12'] and c[2]['statsPeriod'] == ['6h'] and c[2]['environment'] == ['production'] for c in issue_calls)
    assert all(c[0] == 'GET' and c[3]['Authorization'] == f'Bearer {TOKEN}' for c in http.calls) and all(TOKEN not in c[1] and not c[2].get('token') for c in http.calls)


def test_the_window_rule_is_clamped_to_one_to_twenty_four_hours():
    # given
    http = Sentry()

    # when
    sentry.run(Ctx(http, rule_values={'window_hours': 500}))
    sentry.run(Ctx(http, rule_values={'window_hours': 0}))

    # then
    assert {c[2]['statsPeriod'][0] for c in http.hits(ISSUES)} == {'24h', '1h'}


def test_volume_paging_follows_the_cursor_and_stops_at_the_first_row_below_the_threshold():
    # given
    rows = [row(1000 + i, count=500 - i) for i in range(250)]
    http = Sentry(volume=rows)

    # when
    sweep = sentry.run(Ctx(http, rule_values={'volume_events': 300}))

    # then
    volume = [c for c in http.hits(ISSUES) if c[2].get('sort') == ['freq']]
    assert len(sweep.result.found) == engine.MAX_CARDS and 'more not read' in sweep.result.status
    assert len(volume) == 3 and [c[2].get('cursor') for c in volume] == [None, ['0:100:0'], ['0:200:0']]


def test_a_read_past_the_page_cap_keeps_every_open_card_and_says_more_was_not_read():
    # given
    rows = [row(2000 + i, count=500) for i in range(engine.PAGE * engine.PAGES + 40)]
    ctx = Ctx(Sentry(volume=rows))
    ctx.cards = [{'src': 'sentry', 'sig': 'sentry-issue', 'ranKey': 'sentry:42', 'key': 'sentry-issue|-/shop|42'}]

    # when
    sweep = sentry.run(ctx)

    # then
    assert 'more not read' in sweep.result.status and sweep.result.ok
    assert 'sentry' not in sweep.result.ran and 'sentry:42' not in sweep.result.ran and 'sentry:access:issues' in sweep.result.ran
    assert len(sweep.result.found) == engine.MAX_CARDS


def test_more_cards_than_the_card_cap_keep_the_worst_and_hold_the_open_ones():
    # given
    rows = [row(3000 + i, count=150, users=1, level='error') for i in range(engine.MAX_CARDS + 5)] + [row(9999, level='fatal', count=150, users=50)]
    sweep = sentry.run(Ctx(Sentry(volume=rows)))

    # then
    assert len(sweep.result.found) == engine.MAX_CARDS and sweep.result.found[0]['key'] == 'sentry-issue|-/shop|9999' and 'sentry' not in sweep.result.ran


def test_a_project_that_is_not_visible_is_named_and_holds_the_cards_instead_of_clearing_them():
    # given
    config = {'url': URL, 'organization': ORG, 'token': TOKEN, 'projects': 'shop,gone'}
    ctx = Ctx(Sentry(new=[row(1)]), config)

    # when
    sweep = sentry.run(ctx)

    # then
    assert sweep.result.ok and 'no project named gone' in sweep.result.status and 'sentry' not in sweep.result.ran and keys(sweep) == ['sentry-issue|-/shop|1']


def test_when_none_of_the_named_projects_is_visible_the_pass_fails_and_an_empty_organization_is_no_data():
    # given
    config = {'url': URL, 'organization': ORG, 'token': TOKEN, 'projects': 'gone'}

    # when
    failing = sentry.run(Ctx(Sentry(), config))
    empty = sentry.run(Ctx(Sentry(projects=[])))

    # then
    assert not failing.result.ok and 'gone' in failing.result.status
    assert empty.result.ok and empty.result.status.endswith('no data') and 'sentry:no-data' in empty.result.ran and empty.result.found == []


def test_issues_of_a_project_outside_the_scope_are_dropped_even_when_the_service_returns_them():
    # given
    config = {'url': URL, 'organization': ORG, 'token': TOKEN, 'projects': 'shop'}
    http = Sentry(new=[row(1, 'shop'), row(2, 'internal-tools')])
    http.unfiltered = True

    # when
    sweep = sentry.run(Ctx(http, config))

    # then
    assert keys(sweep) == ['sentry-issue|-/shop|1']


def test_a_refused_project_list_raises_one_access_card_and_keeps_the_pass_ok():
    # given
    http = Sentry()
    http.fail[PROJECTS] = HttpError(403, PROJECTS)

    # when
    sweep = sentry.run(Ctx(http))

    # then
    card = only(sweep)
    assert sweep.result.ok and sweep.result.status.endswith('no access to projects') and sweep.result.ran == ('sentry:access:projects',)
    assert (card['sig'], card['sev'], card['ranKey']) == ('no-access', 'warn', 'sentry:access:projects') and 'project:read' in card['label'] and 'lacks' in card['label']


def test_a_refused_issue_read_raises_an_access_card_for_issues_and_a_401_says_invalid_or_lacks():
    # given
    http = Sentry()
    http.fail[ISSUES] = HttpError(401, ISSUES)

    # when
    card = only(sentry.run(Ctx(http)))

    # then
    assert card['ranKey'] == 'sentry:access:issues' and 'event:read' in card['label'] and 'invalid or lacks' in card['label']


def test_another_failure_fails_the_pass_without_the_token_or_a_url_in_its_status(caplog):
    # given
    http = Sentry()
    http.fail[ISSUES] = HttpError(500, ISSUES, f'oops {TOKEN}', {'authorization': TOKEN})
    other = Sentry()
    other.fail[PROJECTS] = Unreachable(f'{URL} {TOKEN}')

    # when
    with caplog.at_level(logging.DEBUG):
        first, second = sentry.run(Ctx(http)), sentry.run(Ctx(other))
        result = sentry.test(Ctx(other))

    # then
    assert not first.result.ok and 'HTTP 500' in first.result.status
    assert not second.result.ok and second.result.status == 'error: GET /api/0/organizations/acme/projects/ unreachable' and not result.ok
    assert TOKEN not in first.result.status and TOKEN not in result.summary and TOKEN not in caplog.text


def test_test_connection_keeps_the_specific_sentence_for_a_tls_and_a_timeout_cause_and_never_the_token():
    # given
    tls, slow, down = Sentry(), Sentry(), Sentry()
    tls.fail[PROJECTS] = Unreachable(f'{URL} {TOKEN}')
    tls.fail[PROJECTS].__cause__ = ssl.SSLError(TOKEN)
    slow.fail[PROJECTS] = Unreachable(f'{URL} {TOKEN}')
    slow.fail[PROJECTS].__cause__ = TimeoutError(TOKEN)
    down.fail[PROJECTS] = Unreachable(f'{URL} {TOKEN}')

    # when
    results = [sentry.test(Ctx(h)) for h in (tls, slow, down)]

    # then
    assert [r.summary for r in results] == [msg('connection.tls'), msg('connection.timeout'), msg('connection.unreachable')]
    assert all(not r.ok and TOKEN not in r.summary for r in results)


def test_an_answer_that_is_not_a_list_fails_the_pass_instead_of_reading_as_nothing():
    # given
    http = Sentry()
    http.body[ISSUES] = {'detail': 'nope'}

    # when
    sweep = sentry.run(Ctx(http))

    # then
    assert not sweep.result.ok and 'without a list' in sweep.result.status and sweep.result.found == []


def test_the_client_only_sends_get_to_allowlisted_organization_paths():
    # given
    client = engine.Sentry(URL, ORG, TOKEN, Sentry())

    # then
    for bad in ('/api/0/organizations/acme/members/', '/api/0/projects/acme/shop/', '/api/0/organizations/acme/issues/1/events/', '/api/0/organizations/acme/../x/projects/', '/api/0/'):
        with pytest.raises(ValueError):
            client.get(bad)


def test_a_next_link_is_read_only_for_a_safe_cursor_and_never_followed_as_an_address():
    # then
    link = '<https://evil.example.org/x>; rel="next"; results="true"; cursor="0:100:0", <https://evil.example.org/y>; rel="previous"; results="false"; cursor="0:0:0"'
    assert engine.next_cursor({'Link': link}) == '0:100:0'
    assert engine.next_cursor({'link': '<u>; rel="next"; results="false"; cursor="0:100:0"'}) is None
    assert engine.next_cursor({'link': '<u>; rel="next"; results="true"; cursor="x&y=1"'}) is None and engine.next_cursor({}) is None


def issue_ctx(http, projects='') -> Ctx:
    return Ctx(http, {'url': URL, 'organization': ORG, 'token': TOKEN, 'projects': projects})


def test_the_issues_tool_lists_rows_with_caps_and_a_link_and_reads_one_page():
    # given
    http = Sentry(listing=[row(i) for i in range(40)])

    # when
    out = tools.issues(issue_ctx(http), {'limit': 5, 'hours': 48, 'sort': 'freq', 'query': 'is:unresolved level:error'})

    # then
    assert len(out['issues']) == 5 and out['more'] is True and out['window'] == '48h'
    first = out['issues'][0]
    assert first['link'] == f'{URL}/organizations/{ORG}/issues/0/' and first['events'] == 5 and first['users'] == 2 and first['project'] == 'shop'
    call = http.hits(ISSUES)[0]
    assert call[2]['query'] == ['is:unresolved level:error'] and call[2]['statsPeriod'] == ['48h'] and call[2]['sort'] == ['freq'] and call[2]['limit'] == ['100'] and 'per_page' not in call[2]


def test_the_issues_tool_refuses_a_project_outside_the_scope_and_bad_arguments():
    # given
    ctx = issue_ctx(Sentry(listing=[row(1)]), 'shop')

    # then
    for args in ({'project': 'internal-tools'}, {'project': 'shop/../x'}, {'limit': 0}, {'limit': 26}, {'hours': 169}, {'sort': 'nope'}, {'query': 'x' * 201}, {'query': '   '}, {'hours': True}):
        with pytest.raises(Exception) as caught:
            tools.issues(ctx, args)
        assert getattr(caught.value, 'status', None) == 400
    assert tools.issues(ctx, {'project': 'shop'})['project'] == 'shop'


def test_the_issues_tool_only_shows_projects_of_the_instance_scope():
    # given
    http = Sentry(listing=[row(1, 'shop'), row(2, 'internal-tools'), row(3, 'checkout-service')])
    http.unfiltered = True

    # when
    out = tools.issues(issue_ctx(http, 'shop,checkout-service'), {})

    # then
    assert [i['id'] for i in out['issues']] == ['1', '3'] and out['project'] == 'shop, checkout-service'


def test_a_refused_tool_read_names_the_missing_permission_and_a_failure_does_not_leak_the_token():
    # given
    forbidden, broken = Sentry(), Sentry()
    forbidden.fail[ISSUES] = HttpError(403, ISSUES)
    broken.fail[PROJECTS] = HttpError(500, PROJECTS, TOKEN)

    # when
    with pytest.raises(Exception) as first:
        tools.issues(issue_ctx(forbidden), {})
    with pytest.raises(Exception) as second:
        tools.releases(issue_ctx(broken), {})

    # then
    assert 'event:read' in first.value.message and 'cannot read issues' in first.value.message
    assert TOKEN not in second.value.message and TOKEN not in repr(second.value)


EVENT = {
    'eventID': 'abc123', 'dateCreated': '2026-11-27T11:30:00Z', 'platform': 'python', 'release': {'version': 'shop@1.4.0'},
    'user': {'id': '991', 'email': 'alice@example.com', 'ip_address': '203.0.113.9'},
    'tags': [{'key': 'environment', 'value': 'production'}, {'key': 'user', 'value': 'id:991'}, {'key': 'url', 'value': 'https://shop.example.com/cart?token=abc'}, {'key': 'handled', 'value': 'no'}],
    'entries': [
        {'type': 'request', 'data': {'url': 'https://shop.example.com/cart', 'headers': [['Cookie', 'session=secret-cookie-value']], 'data': {'card': '4111111111111111'}}},
        {'type': 'breadcrumbs', 'data': {'values': [{'message': 'crumb-secret'}]}},
        {'type': 'exception', 'data': {'values': [{'type': 'TypeError', 'value': 'bad price for alice@example.com',
                                                   'stacktrace': {'frames': [{'filename': f'app/f{i}.py', 'function': f'fn{i}', 'lineNo': i + 1, 'inApp': i % 2 == 0,
                                                                              'vars': {'password': 'frame-secret'}, 'context': [[1, 'secret = source-line']]} for i in range(40)]}}]}},
    ],
}


def test_the_issue_tool_returns_the_latest_event_with_capped_frames_and_no_request_user_or_variables():
    # given
    http = Sentry()
    http.detail['4821'] = dict(row(4821), lastRelease={'version': 'shop@1.4.0'}, firstRelease={'version': 'shop@1.3.0'})
    http.event = EVENT

    # when
    out = tools.issue(issue_ctx(http), {'issue': '4821'})

    # then
    text = json.dumps(out)
    (exc,) = out['latestEvent']['exceptions']
    assert out['issue']['id'] == '4821' and out['issue']['release'] == 'shop 1.4.0' and out['latestEvent']['release'] == 'shop 1.4.0' and exc['framesTotal'] == 40 and len(exc['frames']) == engine.FRAMES
    assert exc['frames'][-1] == {'file': 'app/f39.py', 'function': 'fn39', 'line': 40, 'inApp': False} and exc['frames'][0]['function'] == 'fn25'
    assert out['latestEvent']['tags'] == {'environment': 'production', 'handled': 'no'}
    for secret in ('alice@example.com', '203.0.113.9', 'secret-cookie-value', '4111111111111111', 'crumb-secret', 'frame-secret', 'source-line', 'token=abc', '991'):
        assert secret not in text


def test_the_issue_tool_refuses_an_issue_of_a_project_outside_the_scope_without_reading_its_event():
    # given
    http = Sentry()
    http.detail['5'] = row(5, 'internal-tools')
    http.event = EVENT

    # when
    with pytest.raises(Exception) as caught:
        tools.issue(issue_ctx(http, 'shop'), {'issue': '5'})

    # then
    assert caught.value.status == 403 and not any(c[1].endswith('/events/latest/') for c in http.calls)


def test_the_issue_tool_validates_the_id_and_answers_not_found_plainly():
    # given
    ctx = issue_ctx(Sentry())

    # then
    for bad in ('', 'SHOP-1', '12/../x', '1' * 21):
        with pytest.raises(Exception) as caught:
            tools.issue(ctx, {'issue': bad})
        assert caught.value.status == 400
    with pytest.raises(Exception) as missing:
        tools.issue(ctx, {'issue': '999'})
    assert missing.value.status == 404


def test_the_releases_tool_lists_versions_with_deploy_times_inside_the_scope():
    # given
    http = Sentry()
    http.releases = [
        {'version': 'shop@1.4.0', 'dateCreated': '2026-11-27T09:00:00Z', 'dateReleased': '2026-11-27T09:30:00Z', 'newGroups': 3, 'projects': [{'slug': 'shop'}, {'slug': 'internal-tools'}],
         'lastDeploy': {'environment': 'production', 'dateFinished': '2026-11-27T10:00:00Z'}},
        {'version': 'tools@2', 'dateCreated': '2026-11-26T09:00:00Z', 'projects': [{'slug': 'internal-tools'}]}]
    http.unfiltered = True

    # when
    out = tools.releases(issue_ctx(http, 'shop'), {'limit': 5})

    # then
    assert out['releases'] == [{'version': 'shop 1.4.0', 'created': '2026-11-27T09:00:00Z', 'released': '2026-11-27T09:30:00Z', 'newIssues': 3, 'projects': ['shop'],
                                'deployed': '2026-11-27T10:00:00Z', 'deployEnvironment': 'production'}]
    assert http.hits(RELEASES)[0][2]['project'] == ['11'] and http.hits(RELEASES)[0][2]['per_page'] == ['100'] and 'limit' not in http.hits(RELEASES)[0][2]


def test_tool_text_is_masked_and_cut_before_it_leaves():
    # given
    http = Sentry(listing=[row(1, title='boom alice@example.com ' + 'x' * 500, culprit='c' * 400)])

    # when
    out = tools.issues(issue_ctx(http), {})

    # then
    (issue,) = out['issues']
    assert 'alice@example.com' not in issue['title'] and len(issue['title']) <= engine.TITLE_LIMIT and len(issue['culprit']) <= engine.CULPRIT_LIMIT


def test_a_card_text_masks_secrets_that_an_error_title_carries():
    # given
    ctx = Ctx(Sentry(new=[row(6, title='login failed for alice@example.com')]))

    # when
    card = only(sentry.run(ctx))

    # then
    assert 'alice@example.com' not in json.dumps(card)


def test_no_text_the_plugin_ships_holds_a_non_ascii_character():
    # then
    for p in pathlib.Path(sentry.__file__).parent.iterdir():
        if p.suffix in ('.py', '.md', '.svg'):
            assert p.read_text(encoding='utf-8').isascii(), p.name
