import dataclasses
import json
import re

from tests.conftest import AUTH, anomaly, state
from tests.test_auth import app_client, sso_settings
from tests.test_read_gate import walk
from tests.test_role_classes import READS, people
from tests.test_spend_routes import SKIPPED, fill
from skopax import guestview
from skopax.store import Store

REFUSED = 'log|checkout-service|ERROR|refused'
PAUSED = 'log|checkout-service|ERROR|paused'
DONE = 'log|checkout-service|ERROR|done'
SECRETS = ('SECRET-REFUSED-REASON', 'SECRET-PAUSED-REASON', 'SECRET-LINE-TEXT', 'alice.secret@example.com')


def seed(store: Store) -> None:
    store.save_state(state(
        anomaly(REFUSED, 'high', num=7, jiraAuto={'state': 'refused', 'at': '2026-10-17T09:00:00Z', 'reason': SECRETS[0], 'tries': 0}, jiraAutoQueue={'by': SECRETS[3], 'at': '2026-10-17T08:00:00Z'}),
        anomaly(PAUSED, 'high', num=8, jiraAuto={'state': 'retry', 'at': '2026-10-17T09:00:00Z', 'next': '2026-10-17T09:15:00Z', 'reason': SECRETS[1], 'tries': 0, 'pauses': 2}),
        anomaly(DONE, 'high', num=9, ticket='OPS-5', jiraAuto={'state': 'done', 'issue': 'OPS-5', 'at': '2026-10-17T09:00:00Z', 'tries': 1})), None)
    store.card_ids.insert_one({'_id': REFUSED, 'n': 7})
    store.add_activity('jira', 'system', f'Automatic Jira task not created: {SECRETS[2]}', key=REFUSED, autoJira=True)
    store.add_activity('jira', 'alice@example.com', 'OPS-6 created for ' + DONE, key=DONE)


def leaks(text: str) -> list[str]:
    return [s for s in SECRETS if s in text]


def test_the_guest_projection_keeps_a_done_ticket_and_drops_every_other_automatic_field():
    # given
    rows = [{'key': 'a', 'jiraAuto': {'state': 'done', 'issue': 'OPS-5', 'at': 'x', 'tries': 1, 'reason': 'r'}, 'jiraAutoQueue': {'by': 'p'}},
            {'key': 'b', 'jiraAuto': {'state': 'refused', 'reason': 'r'}}, {'text': 'line', 'autoJira': True}, {'text': 'manual'}]

    # when
    shown = guestview.for_guest({'anomalies': rows, 'activity': rows[2:]})

    # then
    assert shown == {'anomalies': [{'key': 'a', 'jiraAuto': {'state': 'done', 'issue': 'OPS-5'}}, {'key': 'b'}, {'text': 'manual'}], 'activity': [{'text': 'manual'}]}


def test_an_anonymous_reader_never_gets_the_automatic_task_text_from_any_get_route_or_the_page(store: Store):
    # given
    people(store)
    seed(store)
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        client.cookies.clear()
        routes = sorted({p for m, p in walk(client.app.routes) if m == 'GET'})

        # when
        bodies = {}
        for path in ['/'] + routes:
            if path != '/' and (READS.get(path) not in ('read', 'open') or path in SKIPPED):
                continue
            res = client.get(fill(path).replace('/api/cards/41', '/api/cards/7'), params={'key': REFUSED, 'q': 'automatic', 'days': 30, 'limit': 50})
            if res.status_code == 200:
                bodies[path] = res.text
        bad = client.get('/api/state', headers={'Authorization': 'Bearer not-a-token'})

    # then
    assert len(bodies) > 20 and '/' in bodies and '/api/state' in bodies and '/api/activity' in bodies
    assert {p: leaks(t) for p, t in bodies.items() if leaks(t)} == {}
    assert '/api/cards/{num}' in bodies
    assert leaks(bad.text) == [] and '"OPS-5"' in bodies['/api/state']


def test_a_signed_in_reader_still_sees_the_reason_and_the_lines(store: Store):
    # given
    people(store)
    seed(store)
    with app_client(store, s=dataclasses.replace(sso_settings(), public_read=True)) as client:
        # when
        state_body = client.get('/api/state', headers=AUTH).text
        activity = client.get('/api/activity', headers=AUTH).text

    # then
    assert SECRETS[0] in state_body and SECRETS[1] in state_body and SECRETS[2] in activity
