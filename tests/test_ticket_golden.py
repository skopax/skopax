import dataclasses

import pytest

from skopax import tickets
from skopax.store import Store
from tests.conftest import anomaly, settings, state

KEY = 'log|checkout-service|ERROR|boom'
CARD = anomaly(KEY, 'high', now=40, d1=5, d7=4, firstSeen='2026-10-22T05:00:00Z', short='ERROR burst', suspects=['one client retried', 'gateway 502'], recommend='ask the client team',
               note={'text': 'an old finding', 'at': '2026-10-22T05:30:00Z'}, links=[{'label': 'Kibana', 'url': 'https://kibana.example.com/app/discover'}],
               code=[{'label': 'OrderService.java:42', 'url': 'https://gitlab.example.com/x/-/blob/master/OrderService.java#L42'}])
CASES = {
    'plain': dict(note='seen twice', title='  checkout retry storm  ', points=3),
    'tech': dict(project='INFRA', note='seen twice'),
    'typed': dict(text='First line\nSecond line', note='ignored', epic='OPS-9'),
}
GOLDEN = {'plain': {'card': {'owner': 'oscar.green@example.com', 'ticket': 'OPS-121', 'triage': 'progress'},
           'fields': {'assignee': {'accountId': '712020:abc'},
                      'customfield_1': [{'value': 'Web'}],
                      'customfield_2': 3,
                      'customfield_3': 2604,
                      'customfield_4': {'accountId': '712020:abc'},
                      'description': {'content': [{'content': [{'text': 'high \u00b7 checkout-service \u00b7 ERROR pattern \u00b7 now 40 vs 1 d 5 / 7 d 4 \u00b7 since 22 Oct 05:00 UTC',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'},
                                                  {'content': [{'text': 'ERROR burst', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'seen twice', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'Findings: an old finding', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'Suspects: one client retried; gateway 502', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'Recommended: ask the client team', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'Card: ', 'type': 'text'},
                                                               {'marks': [{'attrs': {'href': 'https://skopax.example.com/#a=log%7Ccheckout-service%7CERROR%7Cboom'},
                                                                           'type': 'link'}],
                                                                'text': 'Skopax',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'},
                                                  {'content': [{'text': 'Link: ', 'type': 'text'},
                                                               {'marks': [{'attrs': {'href': 'https://kibana.example.com/app/discover'}, 'type': 'link'}],
                                                                'text': 'Kibana',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'},
                                                  {'content': [{'text': 'Link: ', 'type': 'text'},
                                                               {'marks': [{'attrs': {'href': 'https://gitlab.example.com/x/-/blob/master/OrderService.java#L42'},
                                                                           'type': 'link'}],
                                                                'text': 'OrderService.java:42',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'}],
                                      'type': 'doc',
                                      'version': 1},
                      'issuetype': {'name': 'Task'},
                      'project': {'key': 'OPS'},
                      'summary': 'checkout retry storm'},
           'out': ['OPS-121', None, ['Web']]},
 'tech': {'card': {'owner': 'oscar.green@example.com', 'ticket': 'OPS-121', 'triage': 'progress'},
          'fields': {'assignee': {'accountId': '712020:tech'},
                     'description': {'content': [{'content': [{'text': 'high \u00b7 checkout-service \u00b7 ERROR pattern \u00b7 now 40 vs 1 d 5 / 7 d 4 \u00b7 since 22 Oct 05:00 UTC',
                                                               'type': 'text'}],
                                                  'type': 'paragraph'},
                                                 {'content': [{'text': 'ERROR burst', 'type': 'text'}], 'type': 'paragraph'},
                                                 {'content': [{'text': 'seen twice', 'type': 'text'}], 'type': 'paragraph'},
                                                 {'content': [{'text': 'Findings: an old finding', 'type': 'text'}], 'type': 'paragraph'},
                                                 {'content': [{'text': 'Suspects: one client retried; gateway 502', 'type': 'text'}], 'type': 'paragraph'},
                                                 {'content': [{'text': 'Recommended: ask the client team', 'type': 'text'}], 'type': 'paragraph'},
                                                 {'content': [{'text': 'Card: ', 'type': 'text'},
                                                              {'marks': [{'attrs': {'href': 'https://skopax.example.com/#a=log%7Ccheckout-service%7CERROR%7Cboom'},
                                                                          'type': 'link'}],
                                                               'text': 'Skopax',
                                                               'type': 'text'}],
                                                  'type': 'paragraph'},
                                                 {'content': [{'text': 'Link: ', 'type': 'text'},
                                                              {'marks': [{'attrs': {'href': 'https://kibana.example.com/app/discover'}, 'type': 'link'}],
                                                               'text': 'Kibana',
                                                               'type': 'text'}],
                                                  'type': 'paragraph'},
                                                 {'content': [{'text': 'Link: ', 'type': 'text'},
                                                              {'marks': [{'attrs': {'href': 'https://gitlab.example.com/x/-/blob/master/OrderService.java#L42'},
                                                                          'type': 'link'}],
                                                               'text': 'OrderService.java:42',
                                                               'type': 'text'}],
                                                  'type': 'paragraph'}],
                                     'type': 'doc',
                                     'version': 1},
                     'issuetype': {'name': 'Task'},
                     'project': {'key': 'INFRA'},
                     'summary': '[prod] checkout-service ERROR pattern'},
          'out': ['OPS-121', None, []]},
 'typed': {'card': {'owner': 'oscar.green@example.com', 'ticket': 'OPS-121', 'triage': 'progress'},
           'fields': {'assignee': {'accountId': '712020:abc'},
                      'customfield_1': [{'value': 'Web'}],
                      'customfield_2': 1.0,
                      'customfield_3': 2604,
                      'customfield_4': {'accountId': '712020:abc'},
                      'description': {'content': [{'content': [{'text': 'First line', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'Second line', 'type': 'text'}], 'type': 'paragraph'},
                                                  {'content': [{'text': 'Card: ', 'type': 'text'},
                                                               {'marks': [{'attrs': {'href': 'https://skopax.example.com/#a=log%7Ccheckout-service%7CERROR%7Cboom'},
                                                                           'type': 'link'}],
                                                                'text': 'Skopax',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'},
                                                  {'content': [{'text': 'Link: ', 'type': 'text'},
                                                               {'marks': [{'attrs': {'href': 'https://kibana.example.com/app/discover'}, 'type': 'link'}],
                                                                'text': 'Kibana',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'},
                                                  {'content': [{'text': 'Link: ', 'type': 'text'},
                                                               {'marks': [{'attrs': {'href': 'https://gitlab.example.com/x/-/blob/master/OrderService.java#L42'},
                                                                           'type': 'link'}],
                                                                'text': 'OrderService.java:42',
                                                                'type': 'text'}],
                                                   'type': 'paragraph'}],
                                      'type': 'doc',
                                      'version': 1},
                      'issuetype': {'name': 'Task'},
                      'parent': {'key': 'OPS-9'},
                      'project': {'key': 'OPS'},
                      'summary': '[prod] checkout-service ERROR pattern'},
           'out': ['OPS-121', None, ['Web']]}}


class Jira:
    enabled = True

    def __init__(self):
        self.created = []

    def find_user(self, query):
        return '712020:abc'

    def active_sprint(self, project, field=''):
        return 2604

    def create_issue(self, fields):
        self.created.append(fields)
        return 'OPS-121'


@pytest.mark.parametrize('name', sorted(CASES))
def test_the_manual_create_files_exactly_what_the_code_before_the_automatic_tasks_filed(store: Store, name: str):
    # given
    store.save_state(state(dict(CARD)), None)
    jira = Jira()
    s = dataclasses.replace(settings(), jira_title_prefix='[prod] ', jira_dev_scope='Web')
    wanted = dict(CASES[name])

    # when
    out = tickets.create_task(store, jira, s, KEY, wanted.pop('title', None), 'oscar.green@example.com', wanted.pop('note', ''), 'https://skopax.example.com', **wanted)
    card = store.anomaly(KEY)

    # then
    assert {'fields': jira.created[0], 'out': list(out), 'card': {k: card.get(k) for k in ('triage', 'owner', 'ticket')}} == GOLDEN[name]
