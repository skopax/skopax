import dataclasses
import json

from skopax import guestview, information
from tests.conftest import AUTH
from tests.test_auth import app_client, sso_settings
from tests.test_role_classes import people

NAMES = ('SECRET-NS', 'secret-cron', 'secret-job', 'SecretReason', 'secret-owner')
BLOCK = {'state': 'ok', 'at': '2026-11-09T05:00:00Z', 'capped': True, 'jobCount': 7,
         'cronJobs': [{'namespace': 'SECRET-NS', 'name': 'secret-cron', 'schedule': '* * * * *', 'suspend': False, 'lastSchedule': None, 'lastSuccess': None, 'active': 0, 'status': 'ok'}] * 2,
         'failedJobs': [{'namespace': 'SECRET-NS', 'name': 'secret-job', 'owner': 'secret-owner', 'started': None, 'completed': None, 'succeeded': 0, 'failed': 1, 'active': 0, 'reason': 'SecretReason'}]}
ROWS = [{'name': 'hub', 'role': 'agent', 'status': 'Ready', 'jobs': BLOCK}, {'name': 'east', 'role': 'agent', 'status': 'Ready', 'jobs': {'state': 'forbidden', 'at': 'x'}}]


def leaks(text: str) -> list[str]:
    return [n for n in NAMES if n in text]


def test_the_guest_projection_keeps_the_state_the_time_and_the_counts_but_no_names():
    # when
    shown = guestview.for_guest({'nodes': ROWS})

    # then
    assert shown['nodes'][0]['jobs'] == {'state': 'ok', 'at': '2026-11-09T05:00:00Z', 'cronJobs': 2, 'failedJobs': 1, 'jobCount': 7, 'capped': True, 'partial': False}
    assert shown['nodes'][1]['jobs'] == {'state': 'forbidden', 'at': 'x'}
    assert leaks(json.dumps(shown)) == []


def test_the_guest_projection_leaves_other_things_called_jobs_alone():
    # then
    assert guestview.for_guest({'jobs': [{'name': 'batch'}], 'x': {'jobs': 3}}) == {'jobs': [{'name': 'batch'}], 'x': {'jobs': 3}}


def test_the_markers_make_the_middleware_look_at_the_state():
    # then
    assert any(m in b'{"cronJobs":[]}' for m in guestview.MARKERS) and any(m in b'{"failedJobs":[]}' for m in guestview.MARKERS)


def test_a_signed_out_state_has_no_job_or_namespace_names_but_keeps_the_counts_and_a_signed_in_reader_sees_all(store, monkeypatch):
    # given
    people(store)
    monkeypatch.setattr(information, 'page_state', lambda state, now: {'nodes': ROWS, 'anomalies': []})
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        client.cookies.clear()

        # when
        guest = client.get('/api/state')
        signed = client.get('/api/state', headers=AUTH)

    # then
    assert guest.status_code == 200 and leaks(guest.text) == []
    assert guest.json()['nodes'][0]['jobs']['cronJobs'] == 2 and guest.json()['nodes'][0]['jobs']['failedJobs'] == 1 and guest.json()['nodes'][0]['jobs']['jobCount'] == 7
    assert 'secret-cron' in signed.text and 'SecretReason' in signed.text


def test_a_malformed_block_is_always_projected_and_never_passes_raw_lists_to_a_guest():
    # given
    leak = [{'name': 'secret-cron'}]
    rows = [{'jobs': {'state': 'exploded', 'at': 5, 'cronJobs': leak, 'failedJobs': 'secret-job'}},
            {'jobs': {'cronJobs': leak, 'failedJobs': leak, 'jobCount': 'x'}},
            {'jobs': {'state': 'ok', 'at': ['secret-cron'], 'cronJobs': 'secret-cron', 'failedJobs': {'secret-job': 1}, 'jobCount': {'a': 1}, 'capped': 'yes', 'partial': 'yes'}},
            {'jobs': {}}]

    # when
    shown = guestview.for_guest({'nodes': rows})

    # then
    assert leaks(json.dumps(shown)) == []
    assert shown['nodes'][0]['jobs'] == {'state': 'failed', 'at': None}
    assert shown['nodes'][1]['jobs'] == {'state': 'failed', 'at': None}
    assert shown['nodes'][2]['jobs'] == {'state': 'ok', 'at': None, 'cronJobs': 0, 'failedJobs': 0, 'jobCount': 0, 'capped': False, 'partial': False}
    assert shown['nodes'][3]['jobs'] == {'state': 'failed', 'at': None}


def test_the_guest_counts_keep_the_partial_flag():
    # when
    shown = guestview.for_guest({'nodes': [{'jobs': dict(BLOCK, partial=True)}]})

    # then
    assert shown['nodes'][0]['jobs']['partial'] is True and shown['nodes'][0]['jobs']['capped'] is True
