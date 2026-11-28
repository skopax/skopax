import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from skopax.contract import InstanceInfo
from skopax.plugins import railway
from skopax.plugins.railway import api
from skopax.registry import BUILTIN, Registry, describe
from skopax.remote import HttpError, Reply, Unreachable

TOKEN = 'rw-s3cr3t-token-value'
NOW = 1_792_224_000.0
HOUR = 3600.0
ROOT = Path(__file__).resolve().parent.parent
PROJECTS = [{'id': 'p-shop', 'name': 'shop',
             'environments': [{'id': 'e-prod', 'name': 'production'}, {'id': 'e-stg', 'name': 'staging'}],
             'services': [{'id': 's-api', 'name': 'api'}, {'id': 's-web', 'name': 'web'}]},
            {'id': 'p-ops', 'name': 'ops',
             'environments': [{'id': 'e-ops', 'name': 'production'}],
             'services': [{'id': 's-cron', 'name': 'cron'}]}]


def stamp(seconds_ago: float) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(NOW - seconds_ago, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def deploy(did: str, status: str, ago: float = 600, sha: str | None = 'abc1234def5678', message: str | None = 'fix the cart total', author: str | None = 'Alice Example') -> dict:
    meta = {k: v for k, v in {'commitHash': sha, 'commitMessage': message, 'commitAuthor': author, 'branch': 'main'}.items() if v}
    return {'id': did, 'status': status, 'createdAt': stamp(ago), 'meta': meta}


class Fake:
    def __init__(self, deploys: dict | None = None, projects=None, kind: str = 'account', page: int = 50, token_scope=('p-shop', 'e-prod')):
        self.deploys = deploys if deploys is not None else {}
        self.projects = list(PROJECTS if projects is None else projects)
        self.kind = kind
        self.page = page
        self.scope = token_scope
        self.calls: list[tuple[str, str, dict, dict]] = []
        self.raises: Exception | None = None
        self.errors: list | None = None
        self.logs: dict = {}
        self.reply: object = None

    def queries(self) -> list[str]:
        return [c[3]['query'] for c in self.calls]

    def __call__(self, method, url, headers, data, timeout):
        body = json.loads(data)
        self.calls.append((method, url, dict(headers), body))
        if self.raises is not None:
            raise self.raises
        if self.reply is not None:
            return Reply(self.reply, {})
        want = ('Project-Access-Token', TOKEN) if self.kind == 'project' else ('Authorization', f'Bearer {TOKEN}')
        if headers.get(want[0]) != want[1]:
            return Reply({'errors': [{'message': 'Not Authorized', 'extensions': {'code': 'INTERNAL_SERVER_ERROR'}}], 'data': None}, {})
        if self.errors is not None:
            return Reply({'errors': self.errors, 'data': None}, {})
        return Reply({'data': self.answer(body['query'], body.get('variables') or {})}, {})

    def answer(self, query: str, v: dict) -> dict:
        if 'projectToken' in query:
            return {'projectToken': {'projectId': self.scope[0], 'environmentId': self.scope[1]}}
        if 'projects(' in query:
            start = int(v.get('after') or 0)
            rows = self.projects[start:start + self.page]
            more = start + self.page < len(self.projects)
            return {'projects': {'edges': [{'node': self.shape(p)} for p in rows], 'pageInfo': {'hasNextPage': more, 'endCursor': str(start + self.page)}}}
        if 'project(' in query:
            return {'project': self.shape(next(p for p in self.projects if p['id'] == v['id']))}
        if 'deploymentLogs' in query or 'buildLogs' in query:
            key = 'deploymentLogs' if 'deploymentLogs' in query else 'buildLogs'
            return {key: self.logs.get((key, v['id']), [])}
        if 'deployment(' in query:
            for (sid, eid), rows in self.deploys.items():
                for d in rows:
                    if d['id'] == v['id']:
                        pid = next(p['id'] for p in self.projects if any(e['id'] == eid for e in p['environments']))
                        return {'deployment': {**d, 'projectId': pid, 'environmentId': eid, 'serviceId': sid}}
            return {'deployment': None}
        out = {}
        for i in range(20):
            if f'$i{i}:' not in query:
                break
            inp = v[f'i{i}']
            rows = self.deploys.get((inp['serviceId'], inp['environmentId']), [])
            out[f'd{i}'] = {'edges': [{'node': d} for d in rows[:v['n']]]}
        return out

    @staticmethod
    def shape(p: dict) -> dict:
        return {'id': p['id'], 'name': p['name'], 'environments': {'edges': [{'node': e} for e in p['environments']]}, 'services': {'edges': [{'node': s} for s in p['services']]}}


@dataclass
class Ctx:
    http_: object
    config: dict = field(default_factory=lambda: {'token': TOKEN, 'token-kind': 'account'})
    now: float = NOW
    cards: list = field(default_factory=list)

    @property
    def instance(self) -> InstanceInfo:
        return InstanceInfo('main', True, None, self.config)

    def http(self):
        return self.http_

    def open_cards(self, plugin_wide: bool = False) -> list:
        return self.cards

    def previous(self, section: str):
        return None

    def memo(self, key: str):
        return None

    def rules(self, set_id: str) -> dict:
        return {}


def ctx_of(fake: Fake, **config) -> Ctx:
    return Ctx(fake, {'token': TOKEN, 'token-kind': fake.kind, **config})


def keys(sweep) -> list[str]:
    return sorted(c['key'] for c in sweep.result.found)


def tool(ctx: Ctx, **args):
    return railway.PLUGIN.tools[0].run(ctx, args)


HEALTHY = {('s-api', 'e-prod'): [deploy('d-ok', 'SUCCESS')], ('s-web', 'e-prod'): [deploy('d-w', 'SUCCESS')], ('s-api', 'e-stg'): [deploy('d-s', 'SUCCESS')],
           ('s-web', 'e-stg'): [deploy('d-sw', 'SUCCESS')], ('s-cron', 'e-ops'): [deploy('d-c', 'SUCCESS')]}


def world(changes: dict | None = None) -> dict:
    return {**HEALTHY, **(changes or {})}


def test_the_plugin_is_built_in_and_its_form_has_a_sealed_token_a_kind_and_no_address():
    # given
    found = Registry.load({}).get('railway')
    fields = {f.key: f for f in railway.PLUGIN.fields}

    # then
    assert 'skopax.plugins.railway' in BUILTIN and found is not None and found.state == 'ok' and found.plugin is railway.PLUGIN
    assert [f.kind for f in railway.PLUGIN.fields if f.key == 'token'] == ['secret'] and railway.PLUGIN.capabilities.secrets == ('token',)
    assert fields['token-kind'].choices == ('project', 'account') and fields['token-kind'].default == 'project'
    assert fields['projects'].show_if == ('token-kind', 'account') and fields['environments'].show_if == ('token-kind', 'account')
    assert fields['environments'].default == 'production'
    assert not [f for f in railway.PLUGIN.fields if f.kind == 'url'] and 'url' not in fields
    assert railway.PLUGIN.capabilities.hosts == ('backboard.railway.com',)
    assert railway.PLUGIN.category == 'infrastructure' and railway.PLUGIN.checks[0].id == 'railway' and railway.PLUGIN.tools[0].name == 'railway' and railway.PLUGIN.tools[0].per_run == 6
    assert describe(railway.PLUGIN, icon=True)['id'] == 'railway' and railway.PLUGIN.knowledge[0].text and railway.PLUGIN.setup.steps


def test_each_token_kind_sends_its_own_header_to_the_fixed_host_and_the_token_is_never_exposed():
    # given
    project = Fake(world(), kind='project')
    account = Fake(world(), kind='account')

    # when
    one = railway.run(ctx_of(project))
    two = railway.run(ctx_of(account))
    shown = json.dumps(describe(railway.PLUGIN, icon=True))

    # then
    assert one.result.ok and two.result.ok
    assert {c[2].get('Project-Access-Token') for c in project.calls} == {TOKEN} and all('Authorization' not in c[2] for c in project.calls)
    assert {c[2].get('Authorization') for c in account.calls} == {f'Bearer {TOKEN}'} and all('Project-Access-Token' not in c[2] for c in account.calls)
    assert {(c[0], c[1]) for c in project.calls + account.calls} == {('POST', 'https://backboard.railway.com/graphql/v2')}
    assert TOKEN not in shown and TOKEN not in json.dumps(one.result.__dict__, default=str)


def test_a_failed_production_deploy_opens_a_high_card_with_a_key_of_service_and_environment_ids():
    # given
    fake = Fake(world({('s-api', 'e-prod'): [deploy('d-bad', 'FAILED', 900), deploy('d-old', 'SUCCESS', 9000)]}))

    # when
    sweep = railway.run(ctx_of(fake))
    card = sweep.result.found[0]

    # then
    assert len(sweep.result.found) == 1 and card['key'] == 'railway-failed|e-prod/s-api' and card['sev'] == 'high' and card['src'] == 'railway'
    assert 'd-bad' not in card['key'] and card['ranKey'] == 'railway:s-api:e-prod'
    for part in ('shop', 'production', 'api', 'FAILED', 'abc1234def5678', 'fix the cart total'):
        assert part in card['what']
    assert 'https://railway.com/project/p-shop/service/s-api?environmentId=e-prod&id=d-bad' in card['what']
    assert railway.links(card, ctx_of(fake).instance) == [{'label': 'Railway deploy', 'url': 'https://railway.com/project/p-shop/service/s-api?environmentId=e-prod&id=d-bad'}]
    assert sweep.result.ok and card['ranKey'] in sweep.result.ran


def test_a_crashed_deploy_opens_a_card_of_its_own_kind_high_in_production():
    # given
    fake = Fake(world({('s-web', 'e-prod'): [deploy('d-c1', 'CRASHED', 300)]}))

    # when
    sweep = railway.run(ctx_of(fake))

    # then
    assert keys(sweep) == ['railway-crashed|e-prod/s-web'] and sweep.result.found[0]['sev'] == 'high' and 'CRASHED' in sweep.result.found[0]['what']


def test_a_failure_outside_production_is_a_warning_and_only_watched_environments_are_read():
    # given
    bad = world({('s-api', 'e-stg'): [deploy('d-s2', 'FAILED')]})
    default = railway.run(ctx_of(Fake(bad)))
    both = railway.run(ctx_of(Fake(bad), environments='production, Staging'))
    everything = railway.run(ctx_of(Fake(bad), environments='*'))

    # then
    assert default.result.found == [] and 'railway:s-api:e-stg' not in default.result.ran
    assert [(c['key'], c['sev']) for c in both.result.found] == [('railway-failed|e-stg/s-api', 'warn')]
    assert [c['sev'] for c in everything.result.found] == ['warn']


def test_the_card_key_stays_while_the_deploy_changes_and_a_newer_success_settles_it():
    # given
    first = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-1', 'FAILED')]}))))
    second = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-2', 'FAILED', 60), deploy('d-1', 'FAILED', 900)]}))))
    fixed = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-3', 'SUCCESS', 30), deploy('d-2', 'FAILED', 60)]}))))

    # then
    assert keys(first) == keys(second) == ['railway-failed|e-prod/s-api']
    assert fixed.result.found == [] and 'railway:s-api:e-prod' in fixed.result.ran


def test_a_deploy_in_progress_holds_an_open_card_and_removed_deploys_are_skipped():
    # given
    building = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-b', 'BUILDING', 30), deploy('d-f', 'FAILED', 900)]}))))
    removed = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-r', 'REMOVED', 30), deploy('d-f', 'FAILED', 900)]}))))

    # then
    assert building.result.found == [] and 'railway:s-api:e-prod' not in building.result.ran
    assert keys(removed) == ['railway-failed|e-prod/s-api']


def test_a_project_filter_limits_the_projects_and_a_project_token_reads_only_its_environment():
    # given
    bad = world({('s-cron', 'e-ops'): [deploy('d-x', 'FAILED')], ('s-api', 'e-prod'): [deploy('d-y', 'CRASHED')]})
    only = railway.run(ctx_of(Fake(bad), projects='ops'))
    by_id = railway.run(ctx_of(Fake(bad), projects='p-shop'))
    token = Fake(bad, kind='project', token_scope=('p-shop', 'e-prod'))
    narrow = railway.run(ctx_of(token, projects='ops', environments='*'))

    # then
    assert keys(only) == ['railway-failed|e-ops/s-cron'] and keys(by_id) == ['railway-crashed|e-prod/s-api'] and keys(narrow) == ['railway-crashed|e-prod/s-api']
    assert not any('projects(' in q for q in token.queries()) and any('projectToken' in q for q in token.queries())


def test_the_project_list_is_followed_across_pages_and_a_cap_leaves_the_rest_unread(monkeypatch):
    # given
    bad = world({('s-cron', 'e-ops'): [deploy('d-x', 'FAILED')]})
    paged = Fake(bad, page=1)
    full = railway.run(ctx_of(paged))
    monkeypatch.setattr(api, 'PAGES', 1)
    capped = railway.run(ctx_of(Fake(bad, page=1)))

    # then
    assert keys(full) == ['railway-failed|e-ops/s-cron'] and len([q for q in paged.queries() if 'projects(' in q]) == 2
    assert capped.result.ok and capped.result.found == [] and 'more not read' in capped.result.status
    assert 'railway:s-cron:e-ops' not in capped.result.ran and 'railway:s-api:e-prod' in capped.result.ran


def test_services_are_read_in_batches_so_few_requests_are_spent(monkeypatch):
    # given
    fake = Fake(world())

    # when
    railway.run(ctx_of(fake, environments='*'))

    # then
    assert len([q for q in fake.queries() if 'deployments(' in q]) == 1
    monkeypatch.setattr(api, 'BATCH', 2)
    again = Fake(world())
    railway.run(ctx_of(again, environments='*'))
    assert len([q for q in again.queries() if 'deployments(' in q]) == 3


def test_a_graphql_not_authorized_answer_is_a_permission_card_and_keeps_the_cards_open():
    # given
    fake = Fake(world(), kind='project')

    # when
    sweep = railway.run(Ctx(fake, {'token': 'wrong-token-value', 'token-kind': 'project'}))

    # then
    assert sweep.result.ok and 'no access to' in sweep.result.status and len(sweep.result.found) == 1
    card = sweep.result.found[0]
    assert card['sig'] == 'no-access' and card['sev'] == 'warn' and card['ranKey'] in sweep.result.ran and sweep.result.ran == (card['ranKey'],)
    assert 'Railway cannot read' in card['label'] and 'wrong-token-value' not in json.dumps(card)


def test_an_http_401_and_a_403_are_permission_cards_too():
    # given
    for code in (401, 403):
        fake = Fake(world())
        fake.raises = HttpError(code, 'railway', '{"errors":[{"message":"nope"}]}')

        # when
        sweep = railway.run(ctx_of(fake))

        # then
        assert sweep.result.ok and sweep.result.found[0]['sig'] == 'no-access' and 'no access to' in sweep.result.status


def test_other_graphql_errors_fail_the_pass_without_opening_or_closing_cards_and_never_echo_the_token():
    # given
    fake = Fake(world())
    fake.errors = [{'message': f'Problem with {TOKEN} in the query', 'extensions': {'code': 'BAD_USER_INPUT'}}]

    # when
    sweep = railway.run(ctx_of(fake))

    # then
    assert not sweep.result.ok and sweep.result.status.startswith('error: ') and sweep.result.found == [] and TOKEN not in sweep.result.status


def test_a_rate_limit_fails_the_pass_with_the_wait_and_changes_no_card():
    # given
    fake = Fake(world())
    fake.raises = HttpError(429, 'railway', '', {'Retry-After': '42'})

    # when
    sweep = railway.run(ctx_of(fake))
    with pytest.raises(Exception) as refused:
        tool(ctx_of(fake), op='services')

    # then
    assert not sweep.result.ok and '429' in sweep.result.status and '42' in sweep.result.status and sweep.result.found == []
    assert getattr(refused.value, 'status', None) == 429 and '42' in refused.value.message


def test_an_unreachable_service_or_an_answer_that_is_not_graphql_fails_the_pass():
    # given
    down = Fake(world())
    down.raises = Unreachable()
    odd = Fake(world())
    odd.reply = ['not', 'an', 'object']

    # then
    assert not railway.run(ctx_of(down)).result.ok and not railway.run(ctx_of(odd)).result.ok


def test_open_cards_of_a_service_that_is_gone_close_only_when_the_listing_is_complete():
    # given
    gone = [{'src': 'railway', 'ranKey': 'railway:s-old:e-prod', 'sig': 'railway-failed'}]
    ctx = ctx_of(Fake(world()))
    ctx.cards = gone

    # when
    sweep = railway.run(ctx)

    # then
    assert 'railway:s-old:e-prod' in sweep.result.ran


def test_successful_deploys_become_release_rows_for_the_investigator():
    # given
    rows = {('s-api', 'e-prod'): [deploy('d-2', 'SUCCESS', 600, sha='bbbbbbb2222222'), deploy('d-bad', 'FAILED', 1200), deploy('d-1', 'SUCCESS', 7200, sha='aaaaaaa1111111')]}
    sweep = railway.run(ctx_of(Fake(world(rows))))
    stored = [dict(r, plugin='railway') for r in sweep.sections['railway']]

    # when
    got = railway.PLUGIN.releases(stored, NOW - 86400)
    old = railway.PLUGIN.releases(stored, NOW - 100)

    # then
    mine = [r for r in got if r['svc'] == 'api' and r['id'] == 'railway-d-2']
    assert len(mine) == 1 and mine[0]['ns'] == 'shop' and mine[0]['toImage'] == 'bbbbbbb2' and mine[0]['fromImage'] == 'aaaaaaa1' and mine[0]['title'] == 'fix the cart total'
    assert mine[0]['railway']['env'] == 'production' and mine[0]['railway']['by'] == 'Alice Example'
    assert not [r for r in got if r['id'] == 'railway-d-bad'] and old == []
    assert all(isinstance(r['at'], str) for r in got)


def test_the_commit_message_on_a_card_is_capped_and_masked():
    # given
    long = 'x' * 600 + ' password=hunter2hunter2'
    fake = Fake(world({('s-api', 'e-prod'): [deploy('d-bad', 'FAILED', message=long)]}))

    # when
    card = railway.run(ctx_of(fake)).result.found[0]

    # then
    assert 'hunter2' not in card['what'] and len(card['what']) < 900


def test_the_services_tool_lists_the_latest_deploy_per_environment_of_the_watched_scope():
    # given
    fake = Fake(world({('s-api', 'e-prod'): [deploy('d-bad', 'CRASHED')]}))

    # when
    rows = tool(ctx_of(fake), op='services')
    staging = tool(ctx_of(fake, environments='staging'), op='services', project='shop')

    # then
    api_row = next(r for r in rows if r.get('service') == 'api')
    assert api_row['environment'] == 'production' and api_row['status'] == 'CRASHED' and api_row['commit'] == 'abc1234def5678' and api_row['deployment'] == 'd-bad'
    assert {r['environment'] for r in rows if 'environment' in r} == {'production'} and {r['service'] for r in rows if 'service' in r} == {'api', 'web', 'cron'}
    assert {r['environment'] for r in staging if 'environment' in r} == {'staging'} and TOKEN not in json.dumps(rows)


def test_the_deploys_tool_gives_status_time_commit_and_who_for_one_service_and_caps_the_count():
    # given
    many = [deploy(f'd-{i}', 'SUCCESS', 100 * (i + 1)) for i in range(25)]
    fake = Fake(world({('s-api', 'e-prod'): many}))

    # when
    out = tool(ctx_of(fake), op='deploys', service='api', limit=500)
    rows = out[0]['deploys']
    with pytest.raises(Exception) as missing:
        tool(ctx_of(fake), op='deploys', service='nothing')

    # then
    assert out[0]['service'] == 'api' and out[0]['environment'] == 'production' and len(rows) == 20
    assert set(rows[0]) >= {'deployment', 'status', 'at', 'commit', 'message', 'by', 'link'} and rows[0]['by'] == 'Alice Example'
    assert 'not a watched service' in missing.value.message


def test_the_logs_tool_reads_a_deploy_or_build_log_newest_last_capped_masked_and_filtered():
    # given
    lines = [{'timestamp': stamp(600 - i), 'message': f'line {i} Authorization: Bearer abcdefghijklmnop1234567890', 'severity': 'info'} for i in range(300)]
    fake = Fake(world())
    fake.logs[('deploymentLogs', 'd-ok')] = list(reversed(lines))
    fake.logs[('buildLogs', 'd-ok')] = [{'timestamp': stamp(900), 'message': 'build step done', 'severity': None}]

    # when
    out = tool(ctx_of(fake), op='logs', deployment='d-ok', lines=40, search='timeout')
    build = tool(ctx_of(fake), op='logs', deployment='d-ok', kind='build')
    sent = [c[3] for c in fake.calls if 'deploymentLogs' in c[3]['query']][0]['variables']

    # then
    assert len(out['lines']) == 40 and out['lines'][-1]['line'].startswith('line 299') and out['lines'][0]['line'].startswith('line 260')
    assert 'abcdefghijklmnop1234567890' not in json.dumps(out) and sent['filter'] == 'timeout' and sent['limit'] == 40
    assert build['lines'][0]['line'] == 'build step done' and build['kind'] == 'build'
    assert out['service'] == 'api' and out['environment'] == 'production' and out['status'] == 'SUCCESS'


def test_log_lines_are_capped_at_the_maximum_and_a_long_line_is_cut():
    # given
    fake = Fake(world())
    fake.logs[('deploymentLogs', 'd-ok')] = [{'timestamp': stamp(10 - i / 100), 'message': 'y' * 2000, 'severity': 'error'} for i in range(500)]

    # when
    out = tool(ctx_of(fake), op='logs', deployment='d-ok', lines=9999)

    # then
    assert len(out['lines']) == 200 and all(len(r['line']) <= 300 for r in out['lines'])


def test_the_tools_refuse_what_is_outside_the_watched_projects_and_environments():
    # given
    fake = Fake(world())

    # then
    with pytest.raises(Exception) as other_env:
        tool(ctx_of(fake), op='logs', deployment='d-s')
    with pytest.raises(Exception) as other_project:
        tool(ctx_of(fake, projects='ops'), op='logs', deployment='d-ok')
    with pytest.raises(Exception) as bad_id:
        tool(ctx_of(fake), op='logs', deployment='x" } { me')
    with pytest.raises(Exception) as bad_op:
        tool(ctx_of(fake), op='redeploy')
    assert 'not in the watched' in other_env.value.message and 'not in the watched' in other_project.value.message
    assert 'deployment' in bad_id.value.message and 'op must be' in bad_op.value.message
    assert not any('deploymentLogs' in q or 'buildLogs' in q for q in fake.queries())
    assert tool(ctx_of(fake), op='services', project='ops') and tool(ctx_of(fake, projects='ops'), op='services', project='shop')[0].get('note')


def test_a_refused_tool_read_names_the_missing_permission():
    # given
    fake = Fake(world())
    fake.errors = [{'message': 'Not Authorized'}]

    # when
    with pytest.raises(Exception) as refused:
        tool(ctx_of(fake), op='services')

    # then
    assert refused.value.status == 403 and 'Railway cannot read' in refused.value.message and TOKEN not in refused.value.message


def test_no_query_selects_variables_and_every_query_sent_is_a_read():
    # given
    fake = Fake(world(), kind='account')
    fake.logs[('deploymentLogs', 'd-ok')] = []
    ctx = ctx_of(fake, environments='*')
    railway.run(ctx)
    tool(ctx, op='services')
    tool(ctx, op='deploys', service='api')
    tool(ctx, op='logs', deployment='d-ok')
    tool(ctx, op='logs', deployment='d-ok', kind='build')
    project = Fake(world(), kind='project')
    railway.run(ctx_of(project))
    railway.test(ctx_of(project))
    railway.test(ctx)
    sent = fake.queries() + project.queries() + list(api.QUERIES) + [api.deployments_query(3)]

    # then
    assert len(sent) > 12
    for query in sent:
        assert re.search(r'\bvariables?\b', query, re.I) is None, query
        assert re.match(r'\s*query\b', query) and 'mutation' not in query.lower() and 'subscription' not in query.lower()
    with pytest.raises(ValueError):
        api.Railway(TOKEN, 'account', fake).run('mutation { serviceInstanceRedeploy }')
    with pytest.raises(ValueError):
        api.Railway(TOKEN, 'account', fake).run('query { variables { id } }')
    assert not any('variables' in json.dumps(c[3].get('variables') or {}).lower() for c in fake.calls)


def test_test_connection_names_the_project_or_the_count_and_says_what_a_refusal_lacks():
    # given
    account = railway.test(ctx_of(Fake(world())))
    project = railway.test(ctx_of(Fake(world(), kind='project')))
    refused = Fake(world())
    refused.errors = [{'message': 'Not Authorized'}]
    no = railway.test(ctx_of(refused))
    late = Fake(world())
    late.raises = HttpError(401, 'railway')
    bad = railway.test(ctx_of(late))

    # then
    assert account.ok and '2 projects' in account.summary and project.ok and 'shop' in project.summary and 'production' in project.summary
    assert not no.ok and 'Railway cannot read' in no.summary and not bad.ok and TOKEN not in account.summary + no.summary + bad.summary


def test_the_docs_the_readme_and_the_translations_know_the_plugin():
    # given
    docs = (ROOT / 'docs' / 'plugins.md').read_text(encoding='utf-8')
    readme = (ROOT / 'README.md').read_text(encoding='utf-8')
    guide = (ROOT / 'skopax' / 'plugins' / 'railway' / 'railway.md').read_text(encoding='utf-8')
    section = docs.split('### Railway', 1)[1].split('\n### ', 1)[0]

    # then
    assert 'Project-Access-Token' in section and 'project token' in section and 'railway-failed' in section and 'railway-crashed' in section and '`railway`' in section
    assert next(line for line in readme.splitlines() if line.startswith('| Infrastructure')).count('Railway') == 1
    assert all(ord(c) < 128 for c in section + guide) and '`railway`' in docs.split('### Reserved instance names', 1)[1].split('\n', 3)[2]
    for lang in ('de', 'es', 'fr', 'tr'):
        pack = json.loads((ROOT / 'skopax' / 'locale' / lang / 'page.json').read_text(encoding='utf-8'))['page']
        assert pack.get('Railway deploy') and pack['Railway deploy'] != 'Railway deploy'


@pytest.mark.parametrize('query', ['query { variablesForServiceDeployment }', 'query { a } mutation { b }', 'query { v: variables }', 'query { me { id } }',
                                   'query A { x } query B { y }', 'subscription { logs }', '', 'QUERY { rawVariables }'])
def test_the_client_sends_only_its_own_queries_and_refuses_anything_else_before_any_request(query):
    # given
    fake = Fake(world())

    # when
    with pytest.raises(ValueError):
        api.Railway(TOKEN, 'account', fake).run(query)

    # then
    assert fake.calls == []


def test_the_client_accepts_each_own_query_and_every_batch_size():
    # given
    fake = Fake(world())
    client = api.Railway(TOKEN, 'account', fake)

    # then
    assert all(not api.refused_query(q) for q in api.QUERIES) and all(not api.refused_query(api.deployments_query(n)) for n in range(1, 51))
    assert api.refused_query(api.deployments_query(51)) and api.refused_query(api.deployments_query(3) + ' ') and client.run(api.Q_PROJECTS, {'after': None}) is not None


def test_an_old_failure_is_a_warning_even_in_production_and_the_docs_say_prod_is_a_warning():
    # given
    old = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-old', 'FAILED', 8 * 86400)]}))))
    fresh = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-new', 'FAILED', 6 * 86400)]}))))
    docs = (ROOT / 'docs' / 'plugins.md').read_text(encoding='utf-8').split('### Railway', 1)[1].split('\n### ', 1)[0]

    # then
    assert [c['sev'] for c in old.result.found] == ['warn'] and [c['sev'] for c in fresh.result.found] == ['high']
    assert '`prod` is a Warning' in docs and 'older than 7 days' in docs and 'no-access card' in docs


def test_a_history_of_only_removed_or_skipped_deploys_leaves_an_open_card_open_and_a_removed_deploy_over_a_crash_keeps_it():
    # given
    only = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-r', 'REMOVED', 30), deploy('d-k', 'SKIPPED', 60)]}))))
    over = railway.run(ctx_of(Fake(world({('s-api', 'e-prod'): [deploy('d-r', 'REMOVED', 30), deploy('d-c', 'CRASHED', 90)]}))))

    # then
    assert only.result.found == [] and 'railway:s-api:e-prod' not in only.result.ran
    assert keys(over) == ['railway-crashed|e-prod/s-api']


def test_bad_numbers_give_a_400_and_log_row_strings_are_capped():
    # given
    fake = Fake(world())
    fake.logs[('deploymentLogs', 'd-ok')] = [{'timestamp': stamp(5) + 'z' * 500, 'message': 'hello', 'severity': 'w' * 500}]

    # when
    with pytest.raises(Exception) as lines:
        tool(ctx_of(fake), op='logs', deployment='d-ok', lines='many')
    with pytest.raises(Exception) as limit:
        tool(ctx_of(fake), op='deploys', service='api', limit=[1])
    row = tool(ctx_of(fake), op='logs', deployment='d-ok')['lines'][0]

    # then
    assert lines.value.status == 400 and limit.value.status == 400 and len(row['at']) <= 40 and len(row['severity']) <= 20
