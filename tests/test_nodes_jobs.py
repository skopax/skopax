import json

import pytest

from skopax import agent as agent_module, remote
from skopax.contract import ReadError
from skopax.engine import iso
from skopax.messages import msg
from skopax.plugins import kubernetes
from skopax.plugins.kubernetes import nodes
from skopax.plugins.kubernetes.nodes import nodes_pass
from tests.agent_kit import AUTH, FakeKube as AgentKube, agent_client
from tests.kube_kit import FakeKube, agent_app, app_transport, kube_runtime
from tests.test_nodes import EAST, INFO, LOCAL, NODES, T0, beats

STAMP = '2026-11-09T05:00:00Z'
SECRET = 'SECRET-ENV-VALUE'


def cron(name='nightly-report', namespace='shop', status='ok', **over):
    return {'namespace': namespace, 'name': name, 'schedule': '0 3 * * *', 'suspend': status == 'suspended', 'lastSchedule': STAMP, 'lastSuccess': STAMP, 'active': 0, 'status': status} | over


def job(name='nightly-report-1', namespace='shop', failed=False, started=STAMP, **over):
    base = {'namespace': namespace, 'name': name, 'owner': 'nightly-report', 'started': started, 'completed': None if failed else started, 'succeeded': 0 if failed else 1,
            'failed': 3 if failed else 0, 'active': 0, 'reason': 'BackoffLimitExceeded' if failed else None}
    return base | over


READ = {'cronJobs': [cron(), cron('weekly', status='failed'), cron('old', 'checkout', 'suspended')],
        'jobs': [job('a-1'), job('a-2', failed=True, started='2026-11-09T04:00:00Z'), job('a-3', failed=True, started='2026-11-09T05:30:00Z')], 'capped': False}


class Cluster:
    def __init__(self, jobs=None, jobs_fail=None):
        self.jobs = READ if jobs is None else jobs
        self.jobs_fail = jobs_fail
        self.asked: list[dict] = []
        self.paths: list[str] = []
        self.down = False

    def __call__(self, method, url, headers, data, timeout):
        path = '/' + url.split('/', 3)[3]
        self.paths.append(path)
        if self.down:
            raise remote.Unreachable(f'{url} unreachable (timed out)')
        if path == '/api/agent':
            return remote.Reply(INFO, {})
        if path == '/api/kube':
            body = json.loads(data) if isinstance(data, (bytes, str)) else data
            self.asked.append(body)
            if self.jobs_fail is not None:
                raise self.jobs_fail
            return remote.Reply({'data': self.jobs}, {})
        raise remote.Unreachable(f'{url} unreachable (no route)')

    def jobs_calls(self) -> list[dict]:
        return [b for b in self.asked if b.get('op') == 'jobs']


def runtime_of(store, transport, instances=None, kube=None):
    return kube_runtime(store, instances or {'local': LOCAL, 'east': EAST}, kube=kube if kube is not None else FakeKube(NODES), transport=transport)


def east_of(rows):
    return next(r for r in rows if r['name'] == 'east')


def refused(code):
    return remote.HttpError(400, '/api/kube', json.dumps({'error': 'jobs.batch is forbidden: cannot list', 'code': code}))


def test_a_ready_agent_row_carries_the_cronjobs_and_only_its_failed_jobs_newest_first(store):
    # given
    cluster = Cluster()
    runtime = runtime_of(store, cluster)

    # when
    row = east_of(beats(runtime, [T0])[0])

    # then
    jobs = row['jobs']
    assert jobs['state'] == 'ok' and jobs['at'] == iso(T0) and jobs['capped'] is False and jobs['jobCount'] == 3
    assert [c['name'] for c in jobs['cronJobs']] == ['weekly', 'old', 'nightly-report']
    assert [j['name'] for j in jobs['failedJobs']] == ['a-3', 'a-2']
    assert row['status'] == 'Ready' and row['clusterSummary']['total'] == 6
    assert cluster.jobs_calls() == [{'op': 'jobs', 'args': {}}]


def test_the_namespace_fields_of_the_instance_travel_as_the_read_arguments(store):
    # given
    cluster = Cluster()
    east = EAST | {'jobs-namespaces': 'shop, checkout', 'jobs-skip-namespaces': 'kube-system'}
    runtime = runtime_of(store, cluster, {'local': LOCAL, 'east': east})

    # when
    beats(runtime, [T0])

    # then
    assert cluster.jobs_calls() == [{'op': 'jobs', 'args': {'namespaces': 'shop, checkout', 'skip_namespaces': 'kube-system'}}]


def test_the_agent_answer_is_rebuilt_on_the_master_so_extra_keys_and_secrets_never_reach_the_row(store):
    # given
    wide = {'cronJobs': [cron() | {'env': SECRET, 'spec': {'x': SECRET}}], 'jobs': [job('j', failed=True) | {'args': [SECRET], 'labels': {'a': SECRET}}], 'extra': SECRET, 'capped': False}
    runtime = runtime_of(store, Cluster(wide))

    # when
    rows = beats(runtime, [T0])[0]

    # then
    assert SECRET not in json.dumps(rows) and set(east_of(rows)['jobs']['cronJobs'][0]) == {'namespace', 'name', 'schedule', 'suspend', 'lastSchedule', 'lastSuccess', 'active', 'status'}


def test_an_answer_over_500_items_is_cut_to_500_and_marked_capped(store):
    # given
    many = {'cronJobs': [cron(f'c{i:03d}') for i in range(100)], 'jobs': [job(f'j{i:03d}', failed=True) for i in range(700)], 'capped': False}
    runtime = runtime_of(store, Cluster(many))

    # when
    jobs = east_of(beats(runtime, [T0])[0])['jobs']

    # then
    assert len(jobs['cronJobs']) + jobs['jobCount'] == 500 and jobs['jobCount'] == 400 and jobs['capped'] is True and len(jobs['failedJobs']) == nodes.FAILED_SHOWN


def test_an_agent_that_does_not_know_the_read_gets_the_old_agent_state_and_stays_ready(store, monkeypatch):
    # given
    monkeypatch.delitem(agent_module.OPS, 'jobs')
    far = agent_app('east-token-0002')
    runtime = runtime_of(store, app_transport({'east.example.com': far}))

    # when
    row = east_of(beats(runtime, [T0])[0])

    # then
    assert row['jobs'] == {'state': 'old-agent', 'at': iso(T0)} and row['status'] == 'Ready' and 'error' not in row and 'clusterError' not in row


def test_a_missing_permission_is_the_forbidden_state_through_a_real_agent_and_the_node_stays_ready(store):
    # given
    far = agent_app('east-token-0002', kube=AgentKube())
    east = EAST | {'jobs-namespaces': 'locked'}
    runtime = runtime_of(store, app_transport({'east.example.com': far}), {'local': LOCAL, 'east': east})

    # when
    row = east_of(beats(runtime, [T0])[0])

    # then
    assert row['jobs'] == {'state': 'forbidden', 'at': iso(T0)}
    assert row['status'] == 'Ready' and 'error' not in row and 'refused' not in row and 'failed' not in row
    assert 'jobs.batch' not in json.dumps(row) and 'east-token-0002' not in json.dumps(row)


def test_a_real_agent_answers_the_read_with_the_shape_and_keeps_the_arguments(store):
    # given
    kube = AgentKube()
    far = agent_app('east-token-0002', kube=kube)
    east = EAST | {'jobs-namespaces': 'shop'}
    runtime = runtime_of(store, app_transport({'east.example.com': far}), {'local': LOCAL, 'east': east})

    # when
    row = east_of(beats(runtime, [T0])[0])

    # then
    assert row['jobs']['state'] == 'ok' and row['jobs']['cronJobs'] == [] and row['jobs']['failedJobs'] == []
    assert [c[:3] for c in kube.calls if c[0] == 'jobs'] == [('jobs', 'shop', None)]


@pytest.mark.parametrize('failure', [remote.Unreachable('https://east.example.com/api/kube unreachable (timed out)'), remote.HttpError(500, '/api/kube', '{"error":"boom SECRET-ENV-VALUE"}'),
                                     remote.HttpError(401, '/api/kube', '{"error":"unauthorized"}')])
def test_any_other_failure_is_a_plain_failed_state_with_no_text_from_the_error(store, failure):
    # given
    runtime = runtime_of(store, Cluster(jobs_fail=failure))

    # when
    rows = beats(runtime, [T0])[0]

    # then
    row = east_of(rows)
    assert row['jobs'] == {'state': 'failed', 'at': iso(T0)} and row['status'] == 'Ready' and SECRET not in json.dumps(rows)


@pytest.mark.parametrize('junk', [[], 'text', {'cronJobs': 1, 'jobs': []}, {'items': []}])
def test_an_answer_that_is_not_the_shape_is_a_failed_state(store, junk):
    # given
    runtime = runtime_of(store, Cluster(junk))

    # when
    row = east_of(beats(runtime, [T0])[0])

    # then
    assert row['jobs'] == {'state': 'failed', 'at': iso(T0)}


def test_the_read_is_cached_for_two_minutes_and_read_again_after(store):
    # given
    cluster = Cluster()
    runtime = runtime_of(store, cluster)

    # when
    rows = beats(runtime, [T0, T0 + 60, T0 + 119, T0 + 121, T0 + 130])

    # then
    assert len(cluster.jobs_calls()) == 2
    assert [east_of(r)['jobs']['at'] for r in rows] == [iso(T0), iso(T0), iso(T0), iso(T0 + 121), iso(T0 + 121)]
    assert nodes.JOBS_TTL_S >= 60


def test_a_refusal_is_cached_too_so_a_missing_permission_is_not_asked_again_every_minute(store):
    # given
    cluster = Cluster(jobs_fail=refused(403))
    runtime = runtime_of(store, cluster)

    # when
    rows = beats(runtime, [T0, T0 + 60])

    # then
    assert len(cluster.jobs_calls()) == 1 and east_of(rows[1])['jobs']['state'] == 'forbidden'


def test_an_agent_that_goes_down_keeps_the_jobs_it_last_sent(store):
    # given
    cluster = Cluster()
    runtime = runtime_of(store, cluster)
    first = beats(runtime, [T0])[0]
    plugin = runtime.registry.get('kubernetes').plugin
    cluster.down = True

    # when
    after = nodes.heartbeat(runtime.context(plugin, runtime.instances.get('kubernetes', 'local'), T0 + 600), first)

    # then
    row = east_of(after)
    assert row['status'] == 'NotReady' and row['jobs'] == east_of(first)['jobs']


def test_an_agent_without_a_service_account_token_is_not_asked_for_jobs(store):
    # given
    cluster = Cluster()
    cluster_info = dict(INFO, kube=False)
    original = cluster.__call__

    def send(method, url, headers, data, timeout):
        if url.endswith('/api/agent'):
            return remote.Reply(cluster_info, {})
        return original(method, url, headers, data, timeout)

    runtime = runtime_of(store, send)

    # when
    row = east_of(beats(runtime, [T0])[0])

    # then
    assert 'jobs' not in row and cluster.jobs_calls() == []


def test_the_in_cluster_row_reads_jobs_with_the_instance_filters(store):
    # given
    kube = FakeKube(NODES, jobs_answer=READ)
    local = LOCAL | {'jobs-namespaces': 'shop', 'jobs-skip-namespaces': 'kube-system'}
    runtime = runtime_of(store, Cluster(), {'local': local}, kube)

    # when
    row = beats(runtime, [T0])[0][0]

    # then
    assert [a for a in kube.asked if a[0] == 'jobs'] == [('jobs', 'shop', 'kube-system', T0)]
    assert row['jobs']['state'] == 'ok' and [c['name'] for c in row['jobs']['cronJobs']] == ['weekly', 'old', 'nightly-report'] and row['status'] == 'Ready'


def test_the_in_cluster_row_says_forbidden_for_a_403_and_the_node_checks_are_untouched(store):
    # given
    kube = FakeKube(NODES, jobs_code=403)
    runtime = runtime_of(store, Cluster(), {'local': LOCAL}, kube)

    # when
    rows = beats(runtime, [T0])[0]
    result = nodes_pass(rows, T0)

    # then
    master = rows[0]
    assert master['jobs'] == {'state': 'forbidden', 'at': iso(T0)} and 'refused' not in master and 'failed' not in master and 'clusterError' not in master
    assert result.found == [] and result.status == 'ok'
    assert 'jobs are forbidden' not in json.dumps(rows)


def test_the_in_cluster_row_says_failed_for_any_other_error(store):
    # given
    kube = FakeKube(NODES, jobs_code=500)
    runtime = runtime_of(store, Cluster(), {'local': LOCAL}, kube)

    # when
    master = beats(runtime, [T0])[0][0]

    # then
    assert master['jobs'] == {'state': 'failed', 'at': iso(T0)} and master['status'] == 'Ready'


def test_a_kube_that_is_off_has_no_jobs_and_is_not_asked():
    # given
    class Off(FakeKube):
        enabled = False

    kube = Off(NODES)
    ctx = type('Ctx', (), {'now': T0, 'local_kube': lambda self: kube})()
    peer = type('P', (), {'info': type('I', (), {'config': {}})()})()

    # when
    found = nodes.local_jobs(ctx, peer, None)

    # then
    assert found is None and kube.asked == []


def test_a_failed_job_state_never_raises_a_card(store):
    # given
    rows = [{'name': 'local', 'role': 'master', 'status': 'Ready', 'clusterSummary': {'total': 1}, 'jobs': {'state': 'forbidden', 'at': iso(T0)}},
            {'name': 'east', 'role': 'agent', 'status': 'Ready', 'since': iso(T0), 'jobs': {'state': 'old-agent', 'at': iso(T0)}}]

    # when
    result = nodes_pass(rows, T0 + 100000)

    # then
    assert result.found == [] and result.status == 'ok'


def test_the_kube_tool_does_not_offer_the_jobs_op_but_the_agent_protocol_does():
    # given
    enum = kubernetes.SCHEMA['properties']['op']['enum']

    # then
    assert 'jobs' not in enum and 'jobs' in agent_module.OPS and agent_module.TOOL_OPS == tuple(enum)
    assert 'namespaces' not in kubernetes.SCHEMA['properties'] and 'jobs' not in kubernetes.DESCRIPTION.replace('batch jobs', '')

    class Ctx:
        pass

    with pytest.raises(ReadError) as caught:
        kubernetes.kube(Ctx(), {'op': 'jobs'})
    assert caught.value.status == 400 and 'jobs' not in caught.value.message


def test_the_agent_declares_the_jobs_read_with_its_two_text_arguments_and_nothing_required():
    # then
    assert agent_module.OPS['jobs'] == ('namespaces', 'skip_namespaces') and agent_module.REQUIRED['jobs'] == ()


def test_the_agent_endpoint_runs_the_read_and_refuses_other_arguments_and_long_ones():
    # given
    kube = AgentKube()
    client = agent_client(kube=kube)

    def post(body):
        return client.post('/api/kube', json=body, headers=AUTH)

    # when
    plain = post({'op': 'jobs'})
    filtered = post({'op': 'jobs', 'args': {'namespaces': 'shop', 'skip_namespaces': 'kube-system'}})
    locked = post({'op': 'jobs', 'args': {'namespaces': 'locked'}})
    extra = post({'op': 'jobs', 'args': {'namespace': 'shop'}})
    long = post({'op': 'jobs', 'args': {'namespaces': 'a' * 201}})
    anonymous = client.post('/api/kube', json={'op': 'jobs'})

    # then
    assert plain.status_code == 200 and plain.json() == {'data': {'cronJobs': [], 'jobs': [], 'capped': False}}
    assert filtered.status_code == 200 and kube.calls[1][:3] == ('jobs', 'shop', 'kube-system')
    assert locked.status_code == 400 and locked.json()['code'] == 403
    assert extra.status_code == 422 and long.status_code == 422 and anonymous.status_code == 401


def test_the_message_for_an_unknown_op_still_names_the_ops_so_an_old_agent_answers_404(store):
    # given
    client = agent_client()

    # when
    said = client.post('/api/kube', json={'op': 'delete'}, headers=AUTH)

    # then
    assert said.status_code == 404 and msg('agent.op_unknown', ops=', '.join(agent_module.OPS)) == said.json()['error']


def test_the_state_row_keeps_100_cronjobs_with_the_problems_first_and_says_capped(store):
    # given
    order = ['ok'] * 80 + ['suspended'] * 30 + ['missed'] * 20 + ['failed'] * 20
    many = {'cronJobs': [cron(f'c{i:03d}', status=status) for i, status in enumerate(order)], 'jobs': [], 'capped': False}
    runtime = runtime_of(store, Cluster(many))

    # when
    jobs = east_of(beats(runtime, [T0])[0])['jobs']

    # then
    statuses = [c['status'] for c in jobs['cronJobs']]
    assert len(statuses) == nodes.CRON_SHOWN == 100 and jobs['capped'] is True
    assert statuses == ['failed'] * 20 + ['missed'] * 20 + ['suspended'] * 30 + ['ok'] * 30


def test_a_state_row_under_the_cron_limit_is_not_marked_capped(store):
    # given
    runtime = runtime_of(store, Cluster())

    # when
    jobs = east_of(beats(runtime, [T0])[0])['jobs']

    # then
    assert jobs['capped'] is False and len(jobs['cronJobs']) == 3


def test_the_state_row_keeps_the_partial_flag_apart_from_capped(store):
    # given
    runtime = runtime_of(store, Cluster(dict(READ, partial=True)))

    # when
    jobs = east_of(beats(runtime, [T0])[0])['jobs']

    # then
    assert jobs['partial'] is True and jobs['capped'] is False
