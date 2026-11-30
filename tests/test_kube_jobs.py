import datetime as dt
import json

import pytest

from skopax.kit import kubejobs
from skopax.kube import HttpFailed, KubeError
from tests.test_kube import NOW, SECRETS, kube, leaky_meta, leaky_spec

SCHEDULE_NOW = dt.datetime(2026, 10, 25, 8, tzinfo=dt.timezone.utc).timestamp()


def at(hours_ago: float, base: float = NOW) -> str:
    return dt.datetime.fromtimestamp(base - hours_ago * 3600, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def cron_json(name: str = 'nightly-report', namespace: str = 'shop', **over) -> dict:
    status = {'lastScheduleTime': at(1), 'lastSuccessfulTime': at(0.9), 'active': []} | over.pop('status', {})
    spec = {'schedule': '0 * * * *', 'suspend': False, 'jobTemplate': {'spec': {'template': {'spec': leaky_spec()}}}} | over.pop('spec', {})
    meta = leaky_meta(name) | {'namespace': namespace, 'creationTimestamp': at(500)} | over.pop('meta', {})
    return {'metadata': meta, 'spec': spec, 'status': status}


def job_json(name: str, namespace: str = 'shop', owner: str | None = 'nightly-report', hours: float = 2, **over) -> dict:
    refs = [{'kind': 'CronJob', 'name': owner, 'controller': True, 'uid': 'uid-cron'}] if owner else []
    meta = leaky_meta(name, ownerReferences=refs) | {'namespace': namespace, 'creationTimestamp': at(hours)}
    status = {'startTime': at(hours), 'completionTime': at(hours - 0.1), 'succeeded': 1} | over.pop('status', {})
    return {'metadata': meta, 'spec': {'template': {'spec': leaky_spec()}}, 'status': status}


def failed_job(name: str, hours: float = 3, reason: str = 'BackoffLimitExceeded', **over) -> dict:
    status = {'startTime': at(hours), 'completionTime': None, 'succeeded': 0, 'failed': 4,
              'conditions': [{'type': 'Failed', 'status': 'True', 'reason': reason, 'message': 'Job has reached the specified backoff limit SECRET-ARG-VALUE'}]}
    return job_json(name, hours=hours, status=status | over.pop('status', {}), **over)


def routes(crons: list[dict], jobs: list[dict]) -> dict:
    return {'/apis/batch/v1/cronjobs': {'items': crons}, '/apis/batch/v1/jobs': {'items': jobs}}


def read(tmp_path, crons, jobs, include=None, skip=None) -> dict:
    client, _ = kube(tmp_path, routes(crons, jobs))
    return client.jobs(include, skip, NOW)


def test_the_summary_keeps_only_the_named_fields_and_never_a_pod_template_env_or_secret(tmp_path):
    # given
    crons = [cron_json()]
    jobs = [job_json('nightly-report-29000'), failed_job('nightly-report-29001')]

    # when
    got = read(tmp_path, crons, jobs)

    # then
    assert got['cronJobs'] == [{'namespace': 'shop', 'name': 'nightly-report', 'schedule': '0 * * * *', 'suspend': False, 'lastSchedule': at(1), 'lastSuccess': at(0.9), 'active': 0, 'status': 'ok'}]
    by_name = {j['name']: j for j in got['jobs']}
    assert by_name['nightly-report-29001'] == {'namespace': 'shop', 'name': 'nightly-report-29001', 'owner': 'nightly-report', 'started': at(3), 'completed': None, 'succeeded': 0,
                                               'failed': 4, 'active': 0, 'reason': 'BackoffLimitExceeded'}
    assert by_name['nightly-report-29000']['reason'] is None and by_name['nightly-report-29000']['succeeded'] == 1
    assert set(got['cronJobs'][0]) == set(kubejobs.CRON_KEYS) and all(set(j) == set(kubejobs.JOB_KEYS) for j in got['jobs'])
    text = json.dumps(got)
    assert not [s for s in SECRETS if s in text] and 'DB_PASSWORD' not in text and 'catalog-service' not in text and 'sh -c' not in text
    assert 'backoff limit' not in text, 'the condition message is not sent, only its reason'


def test_a_job_outside_the_last_day_is_left_out_but_a_recent_completion_of_an_older_start_stays(tmp_path):
    # given
    old = job_json('old-run', hours=30, status={'completionTime': at(29.9)})
    late = job_json('late-end', hours=30, status={'completionTime': at(2)})
    fresh = job_json('fresh-run', hours=23)

    # when
    got = read(tmp_path, [], [old, late, fresh])

    # then
    assert sorted(j['name'] for j in got['jobs']) == ['fresh-run', 'late-end']


def test_the_read_is_capped_at_500_items_and_keeps_failed_jobs_and_the_problem_cronjobs_first(tmp_path):
    # given
    crons = [cron_json(f'cron-{i:03d}', status={'lastSuccessfulTime': at(5)} if i == 299 else {}) for i in range(300)]
    jobs = [job_json(f'job-{i:03d}', hours=1 + i / 100) for i in range(400)] + [failed_job('job-failed', hours=20)]

    # when
    got = read(tmp_path, crons, jobs)

    # then
    assert len(got['cronJobs']) + len(got['jobs']) == kubejobs.ITEM_MAX == 500
    assert got['capped'] is True
    assert got['cronJobs'][0]['name'] == 'cron-299' and got['cronJobs'][0]['status'] == 'failed', 'a failed cronjob sorts before the healthy ones'
    assert got['jobs'][0]['name'] == 'job-failed', 'a failed job survives the cap even when it is the oldest'


def test_under_the_cap_nothing_is_marked_capped(tmp_path):
    # when
    got = read(tmp_path, [cron_json()], [job_json('one')])

    # then
    assert got['capped'] is False


def test_the_namespace_filters_apply_before_the_cap(tmp_path):
    # given
    crons = [cron_json('a', 'shop'), cron_json('b', 'checkout'), cron_json('c', 'kube-system')]
    jobs = [job_json('ja', 'shop'), job_json('jb', 'checkout'), job_json('jc', 'kube-system')]

    # when
    only = read(tmp_path, crons, jobs, 'shop, checkout', None)
    without = read(tmp_path, crons, jobs, None, 'kube-system')
    both = read(tmp_path, crons, jobs, 'shop,kube-system', 'kube-system')
    none = read(tmp_path, crons, jobs)

    # then
    assert sorted(c['namespace'] for c in only['cronJobs']) == ['checkout', 'shop'] and sorted(j['namespace'] for j in only['jobs']) == ['checkout', 'shop']
    assert sorted(c['name'] for c in without['cronJobs']) == ['a', 'b'] and sorted(j['name'] for j in without['jobs']) == ['ja', 'jb']
    assert [c['name'] for c in both['cronJobs']] == ['a'] and [j['name'] for j in both['jobs']] == ['ja']
    assert len(none['cronJobs']) == 3


def test_names_that_are_not_kubernetes_names_and_namespaces_that_are_not_names_are_dropped(tmp_path):
    # given
    bad = cron_json('Has Spaces!')
    worse = cron_json('fine', 'Not A Namespace')

    # when
    got = read(tmp_path, [bad, worse, cron_json('fine', 'shop')], [])

    # then
    assert [(c['namespace'], c['name']) for c in got['cronJobs']] == [('shop', 'fine')]
    assert kubejobs.names('shop, Bad Name,checkout,,') == frozenset({'shop', 'checkout'})
    assert kubejobs.names(None) == frozenset() and kubejobs.names(5) == frozenset()


@pytest.mark.parametrize('value,problem', [('', False), ('shop,checkout', False), (' shop , checkout ', False), ('Shop', True), ('shop,', True), ('a' * 201, True), ('shop checkout', True)])
def test_the_namespace_fields_check_their_text(value, problem):
    # then
    assert (kubejobs.list_problem(value) is not None) is problem


def test_the_api_is_read_in_pages_of_500_and_a_remaining_page_marks_the_read_capped(tmp_path):
    # given
    pages = []

    def cronjobs(query):
        pages.append(query.get('continue'))
        return {'items': [cron_json(f'c{len(pages)}')], 'metadata': {'continue': f'more-{len(pages)}'}}

    client, api = kube(tmp_path, {'/apis/batch/v1/cronjobs': cronjobs, '/apis/batch/v1/jobs': {'items': []}})

    # when
    got = client.jobs(None, None, NOW)

    # then
    assert pages == [None, ['more-1'], ['more-2'], ['more-3']] and len(got['cronJobs']) == 4 and got['capped'] is True
    assert all(q.get('limit') == ['500'] for path, q, _ in api.calls if path.endswith('cronjobs'))


def test_a_continue_token_that_expired_keeps_what_was_read_and_says_so(tmp_path):
    # given
    def jobs(query):
        if query.get('continue'):
            return HttpFailed(410, 'the continue parameter is too old')
        return {'items': [job_json('first')], 'metadata': {'continue': 'stale'}}

    client, _ = kube(tmp_path, {'/apis/batch/v1/cronjobs': {'items': []}, '/apis/batch/v1/jobs': jobs})

    # when
    got = client.jobs(None, None, NOW)

    # then
    assert [j['name'] for j in got['jobs']] == ['first'] and got['partial'] is True and got['capped'] is False


def test_the_read_only_asks_for_get_requests_on_jobs_and_cronjobs(tmp_path):
    # given
    client, api = kube(tmp_path, routes([], []))

    # when
    client.jobs(None, None, NOW)

    # then
    assert [path for path, _, _ in api.calls] == ['/apis/batch/v1/cronjobs', '/apis/batch/v1/jobs']


def test_a_refused_read_raises_the_403_without_the_token(tmp_path):
    # given
    client, _ = kube(tmp_path, {'/apis/batch/v1/cronjobs': HttpFailed(403, 'cronjobs.batch is forbidden: User "system:serviceaccount:skopax:skopax" cannot list'), '/apis/batch/v1/jobs': {'items': []}})

    # when
    with pytest.raises(KubeError) as caught:
        client.jobs(None, None, NOW)

    # then
    assert caught.value.code == 403 and 'sa-token-body' not in str(caught.value)


def test_a_cluster_without_the_batch_api_raises_a_plain_error_that_is_not_a_404(tmp_path):
    # given
    client, _ = kube(tmp_path, {})

    # when
    with pytest.raises(KubeError) as caught:
        client.jobs(None, None, NOW)

    # then
    assert caught.value.code is None and 'batch API' in caught.value.message


def cron_state(schedule: str, last: str | None, success: str | None, now: float = SCHEDULE_NOW, **over) -> str:
    item = cron_json(spec={'schedule': schedule} | over.pop('spec', {}), status={'lastScheduleTime': last, 'lastSuccessfulTime': success} | over.pop('status', {}), meta={'creationTimestamp': '2026-01-01T00:00:00Z'})
    return kubejobs.cron_row(item, frozenset(), frozenset(), now)['status']


def test_a_cronjob_is_ok_when_it_ran_and_succeeded_on_time():
    # then
    assert cron_state('*/5 * * * *', '2026-10-25T07:55:02Z', '2026-10-25T07:55:30Z') == 'ok'
    assert cron_state('0 3 * * *', '2026-10-25T03:00:01Z', '2026-10-25T03:04:00Z') == 'ok'


def test_a_cronjob_whose_last_run_did_not_succeed_is_failed_unless_a_run_is_still_active():
    # then
    assert cron_state('0 3 * * *', '2026-10-25T03:00:01Z', '2026-10-24T03:04:00Z') == 'failed'
    assert cron_state('0 3 * * *', '2026-10-25T03:00:01Z', None) == 'failed'
    assert cron_state('0 3 * * *', '2026-10-25T03:00:01Z', '2026-10-24T03:04:00Z', status={'active': [{'name': 'x'}]}) == 'ok'


def test_a_cronjob_that_skipped_its_schedule_is_missed_after_a_five_minute_grace():
    # then
    assert cron_state('*/5 * * * *', '2026-10-25T07:45:00Z', '2026-10-25T07:45:30Z') == 'missed'
    assert cron_state('0 3 * * *', '2026-10-24T03:00:01Z', '2026-10-24T03:04:00Z') == 'missed'
    assert cron_state('*/5 * * * *', '2026-10-25T07:50:00Z', '2026-10-25T07:50:30Z') == 'ok', 'the 07:55 run is inside the grace'
    assert cron_state('*/5 * * * *', None, None) == 'missed', 'a cronjob older than its schedule that never ran is missed'


def test_a_suspended_cronjob_is_suspended_whatever_else_is_true():
    # then
    assert cron_state('*/5 * * * *', '2026-10-24T07:45:00Z', None, spec={'suspend': True}) == 'suspended'


@pytest.mark.parametrize('schedule,last,expected', [
    ('@hourly', '2026-10-25T07:00:00Z', 'ok'),
    ('@hourly', '2026-10-25T05:00:00Z', 'missed'),
    ('@daily', '2026-10-24T00:00:00Z', 'missed'),
    ('0 9 * * mon-fri', '2026-10-23T09:00:00Z', 'ok'),
    ('0 9 * * 1-5', '2026-10-22T09:00:00Z', 'missed'),
    ('30 7 * * *', '2026-10-25T07:30:00Z', 'ok'),
    ('0 0 1 * *', '2026-10-01T00:00:00Z', 'ok'),
    ('0 12 * * 0', '2026-10-18T12:00:00Z', 'ok'),
    ('0 6 25 * 1', '2026-10-25T06:00:00Z', 'ok'),
    ('nonsense', '2025-01-01T00:00:00Z', 'ok'),
    ('61 * * * *', '2025-01-01T00:00:00Z', 'ok'),
    ('TZ=UTC 0 * * * *', '2025-01-01T00:00:00Z', 'ok'),
])
def test_the_schedule_forms_the_controller_accepts_are_understood_and_the_rest_never_raise_a_false_miss(schedule, last, expected):
    # then
    assert cron_state(schedule, last, last) == expected


def test_the_schedule_is_read_in_the_cronjob_time_zone_when_it_has_one():
    # then
    assert cron_state('0 9 * * *', '2026-10-24T00:00:00Z', '2026-10-24T00:00:30Z', spec={'timeZone': 'Asia/Tokyo'}) == 'missed'
    assert cron_state('0 9 * * *', '2026-10-25T00:00:00Z', '2026-10-25T00:00:30Z', spec={'timeZone': 'Asia/Tokyo'}) == 'ok'
    assert cron_state('0 9 * * *', '2026-10-24T08:00:00Z', '2026-10-24T08:00:30Z', spec={'timeZone': 'Not/AZone'}) == 'missed'


def test_a_rare_schedule_beyond_the_look_back_is_never_called_missed():
    # then
    assert cron_state('0 0 29 2 *', '2024-02-29T00:00:00Z', '2024-02-29T00:00:30Z') == 'ok'


def test_the_failed_check_follows_the_failed_condition_and_not_the_pods_between_retries():
    # then
    assert kubejobs.failed({'reason': 'DeadlineExceeded'}) is True
    assert kubejobs.failed({'reason': None, 'failed': 2, 'succeeded': 0, 'active': 0, 'completed': None}) is False
    assert kubejobs.failed({'reason': None, 'failed': 2, 'succeeded': 1, 'active': 0, 'completed': '2026-10-25T00:00:00Z'}) is False
    assert kubejobs.failed({'reason': None, 'failed': 1, 'succeeded': 0, 'active': 1, 'completed': None}) is False


def test_a_job_between_backoff_retries_has_no_failed_condition_and_is_not_listed_as_failed(tmp_path):
    # given
    retrying = job_json('retrying', status={'completionTime': None, 'succeeded': 0, 'failed': 2})

    # when
    got = read(tmp_path, [], [retrying, failed_job('dead')])

    # then
    assert [j['name'] for j in got['jobs'] if kubejobs.failed(j)] == ['dead']


def test_failed_jobs_keep_up_to_100_places_inside_the_cap_when_there_are_500_cronjobs(tmp_path):
    # given
    crons = [cron_json(f'cron-{i:03d}') for i in range(600)]
    jobs = [failed_job(f'dead-{i:03d}', hours=1 + i / 100) for i in range(150)] + [job_json(f'fine-{i}') for i in range(50)]

    # when
    got = read(tmp_path, crons, jobs)

    # then
    failed = [j for j in got['jobs'] if kubejobs.failed(j)]
    assert len(got['cronJobs']) + len(got['jobs']) == 500 and len(failed) == 100 and len(got['cronJobs']) == 400 and got['capped'] is True
    assert failed[0]['name'] == 'dead-000'


def test_a_slow_cronjobs_listing_stops_on_its_own_share_and_leaves_the_jobs_listing_its_own(tmp_path):
    # given
    clock = [0.0]
    pages = []

    def cronjobs(query):
        pages.append(1)
        clock[0] += 5
        return {'items': [cron_json(f'c{len(pages)}')], 'metadata': {'continue': 'more'}}

    client, api = kube(tmp_path, {'/apis/batch/v1/cronjobs': cronjobs, '/apis/batch/v1/jobs': {'items': [job_json('late')]}})
    client.tick = lambda: clock[0]

    # when
    got = client.jobs(None, None, NOW)

    # then
    assert len(pages) == 2 and len(got['cronJobs']) == 2 and [j['name'] for j in got['jobs']] == ['late']
    assert got['partial'] is True and got['capped'] is False
    assert [path for path, _, _ in api.calls] == ['/apis/batch/v1/cronjobs'] * 2 + ['/apis/batch/v1/jobs']
    assert kubejobs.LISTING_S == 8


def test_a_slow_jobs_listing_is_partial_too_and_a_read_inside_its_shares_is_not(tmp_path):
    # given
    clock = [0.0]

    def jobs(query):
        clock[0] += 9
        return {'items': [job_json('x')], 'metadata': {'continue': 'more'}}

    slow, _ = kube(tmp_path, {'/apis/batch/v1/cronjobs': {'items': []}, '/apis/batch/v1/jobs': jobs})
    slow.tick = lambda: clock[0]
    fast, _ = kube(tmp_path, routes([cron_json()], [job_json('y')]))

    # then
    assert slow.jobs(None, None, NOW)['partial'] is True
    assert fast.jobs(None, None, NOW)['partial'] is False


def test_partial_survives_bounded_and_the_item_limit_alone_sets_capped():
    # given
    row = {'namespace': 'shop', 'name': 'a', 'schedule': '', 'suspend': False, 'lastSchedule': None, 'lastSuccess': None, 'active': 0, 'status': 'ok'}

    # when
    part = kubejobs.bounded({'cronJobs': [row], 'jobs': [], 'capped': False, 'partial': True})
    full = kubejobs.bounded({'cronJobs': [row], 'jobs': [], 'capped': False, 'partial': 'yes'})

    # then
    assert part['partial'] is True and part['capped'] is False and full['partial'] is False


def test_bounded_rebuilds_an_answer_from_its_allowed_keys_and_cap_whatever_the_sender_put_in_it():
    # given
    wide = [{'namespace': 'shop', 'name': f'c{i}', 'schedule': '* * * * *', 'suspend': False, 'lastSchedule': None, 'lastSuccess': None, 'active': 0, 'status': 'ok', 'env': 'SECRET-ENV-VALUE', 'spec': {'x': 1}} for i in range(700)]
    jobs = [{'namespace': 'shop', 'name': 'j', 'owner': None, 'started': at(1), 'completed': None, 'succeeded': 0, 'failed': 1, 'active': 0, 'reason': 'BackoffLimitExceeded', 'args': ['SECRET-ARG-VALUE'],
             'labels': {'a': 'SECRET-LABEL-VALUE'}}]

    # when
    got = kubejobs.bounded({'cronJobs': wide, 'jobs': jobs, 'capped': False})

    # then
    assert len(got['cronJobs']) == 499 and len(got['jobs']) == 1 and got['capped'] is True
    assert 'SECRET' not in json.dumps(got) and set(got['cronJobs'][0]) == set(kubejobs.CRON_KEYS)


def test_bounded_refuses_what_is_not_the_shape_and_drops_rows_with_bad_names_or_statuses():
    # then
    for junk in (None, [], 'text', {'cronJobs': 'x', 'jobs': []}, {'cronJobs': [], 'jobs': {}}, {}):
        assert kubejobs.bounded(junk) is None
    good = {'namespace': 'shop', 'name': 'ok-one', 'schedule': 'x' * 400, 'suspend': 'yes', 'lastSchedule': 'not a time', 'lastSuccess': 5, 'active': True, 'status': 'ok'}
    rows = [good, {**good, 'name': 'Bad Name'}, {**good, 'status': 'exploded'}, 'text', None, {**good, 'namespace': 5}]
    got = kubejobs.bounded({'cronJobs': rows, 'jobs': [{'namespace': 'shop', 'name': 'j', 'reason': '<script>alert(1)</script>', 'failed': -5, 'succeeded': 'x'}]})
    assert [c['name'] for c in got['cronJobs']] == ['ok-one']
    assert got['cronJobs'][0] | {'schedule': ''} == {'namespace': 'shop', 'name': 'ok-one', 'schedule': '', 'suspend': False, 'lastSchedule': None, 'lastSuccess': None, 'active': 0, 'status': 'ok'}
    assert len(got['cronJobs'][0]['schedule']) == 100
    assert got['jobs'][0]['reason'] is None and got['jobs'][0]['failed'] == 0 and got['jobs'][0]['succeeded'] == 0
