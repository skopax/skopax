import dataclasses
import json
import re
import shlex
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from fastapi.testclient import TestClient

from tests.conftest import ADMIN_EMAIL, AUTH, anomaly, ready_app, settings, state
from tests.plugin_kit import add_instance
from tests.test_probe import FakeProbe, wait_for
from tests.test_auth import app_client as sso_app_client, sso_settings
from tests.test_read_gate import walk
from tests.test_role_classes import READS, WRITES, people
from tests.test_sso_only import ALICE, USERS, Clock, admin_of, answers, client_for, cookie_of, fresh, password_login, sso_only, token_from
from tests.test_sso_only import people as sso_people
from skopax.apitokens import ApiTokens
from skopax.auth import SESSION_COOKIE
from skopax.mcptools.bridge import asker_role
from skopax.engine import iso
from skopax.messages import msg
from skopax.oncall import NOT_A_PERSON, NOT_PEOPLE
from skopax.plugins import prometheus
from skopax.sealer import master_key
from skopax.store import Store
from skopax.users import Users

ROOT = Path(__file__).resolve().parent.parent
DOC = (ROOT / 'docs' / 'api.md').read_text(encoding='utf-8')
KEY = 'log|checkout-bff|ERROR|timeout'
METHODS = ('GET', 'POST', 'PUT', 'PATCH', 'DELETE')
WHO = {'read': 'read', 'login': 'viewer', 'operator': 'operator', 'admin': 'admin', 'machine': 'operator token', 'session': 'page only', 'open': 'bot token'}
RANK = {'viewer': 0, 'operator': 1, 'admin': 2}
INDEX_ROW = re.compile(r'^\| (GET|POST|PUT|PATCH|DELETE) \| `(/api/[^`]+)` \| ([a-z ]+) \| (.+) \|$', re.MULTILINE)
NAMED_ROUTE = re.compile(r'\b(GET|POST|PUT|PATCH|DELETE) `?(/api/[A-Za-z0-9_./{}<>$-]+)')
FREE_FORM = [
    ('POST', '/api/admin/custom-checks'),
    ('POST', '/api/admin/custom-checks/preview'),
    ('POST', '/api/admin/custom-checks/presets/{preset_id}'),
    ('POST', '/api/admin/custom-checks/presets/{preset_id}/render'),
    ('POST', '/api/admin/jira-auto/backlog'),
    ('POST', '/api/admin/slos'),
    ('POST', '/api/admin/slos/preview'),
    ('PUT', '/api/admin/custom-checks/{check_id}'),
    ('PUT', '/api/admin/slos/{slo_id}'),
    ('PUT', '/api/state'),
]
TYPED = [
    ('POST', '/api/actions', {'type', 'key', 'target', 'reason', 'hours', 'ticket', 'text', 'cards', 'parent', 'title', 'description', 'points', 'project', 'epic', 'scope', 'sprint', 'fields', 'sev', 'reportId', 'kind', 'ref'}),
    ('POST', '/api/chats', {'text', 'chatId', 'cards'}),
    ('POST', '/api/admin/tokens', {'name', 'role', 'expiresDays'}),
    ('PUT', '/api/assignee', {'key', 'name', 'email', 'me'}),
]
NO_BODY = [('POST', '/api/probe'), ('POST', '/api/checks/{plugin_id}/{check_id}/run'), ('POST', '/api/team-notices/{notice_id}/forget'), ('DELETE', '/api/admin/tokens/{token_id}')]


def routes_of(client: TestClient) -> set[tuple[str, str]]:
    return {(m, p) for m, p in walk(client.app.routes) if m in METHODS and p.startswith('/api/')}


def index_rows() -> list[tuple[str, str, str]]:
    return [(m, p, who) for m, p, who, _ in INDEX_ROW.findall(DOC)]


def section(title: str) -> str:
    return DOC.split(f'\n## {title}\n', 1)[1].split('\n## ', 1)[0]


def matches(route: str, template: str) -> bool:
    pattern = re.sub(r'\\\{[^}]*\\\}', '[^/]+', re.escape(template))
    return re.fullmatch(pattern, route) is not None


def named_in_prose() -> list[tuple[str, str]]:
    prose = re.sub(r'^\| .*$', '', DOC, flags=re.MULTILINE)
    return [(m, re.sub(r'<[^>]+>', 'x', p.split('?')[0].rstrip('.,;:)'))) for m, p in NAMED_ROUTE.findall(prose)]


def app_client(store: Store, **over) -> TestClient:
    return TestClient(ready_app(dataclasses.replace(settings(), **over), store), base_url='https://testserver')


def test_every_api_route_has_a_line_in_the_route_index_with_the_role_class_of_the_role_test(store: Store):
    # given
    with app_client(store) as client:
        routes = routes_of(client)

    # when
    rows = index_rows()
    listed = [(m, p) for m, p, _ in rows]
    expected = {(m, p): WHO[WRITES.get((m, p)) or READS[p]] for m, p in routes}

    # then
    assert len(listed) == len(set(listed)), 'a route is listed twice'
    assert set(listed) - routes == set(), 'docs/api.md names a route that does not exist'
    assert routes - set(listed) == set(), 'a route has no line in the route index of docs/api.md'
    assert {(m, p): who for m, p, who in rows} == expected
    assert all(text.strip() for _, _, _, text in INDEX_ROW.findall(DOC))


def test_every_route_the_prose_names_exists(store: Store):
    # given
    with app_client(store) as client:
        routes = routes_of(client)

    # when
    named = named_in_prose()
    unknown = [(m, p) for m, p in named if not any(m == rm and matches(p, rp) for rm, rp in routes)]

    # then
    assert len(named) > 20
    assert unknown == []


def test_the_name_check_finds_a_route_that_is_not_there(store: Store):
    # given
    with app_client(store) as client:
        routes = routes_of(client)

    # when
    planted = [(m, p) for m, p in [('POST', '/api/nothing-here'), ('GET', '/api/cards/7'), ('PUT', '/api/cards/7')] if not any(m == rm and matches(p, rp) for rm, rp in routes)]

    # then
    assert planted == [('POST', '/api/nothing-here'), ('PUT', '/api/cards/7')]


def test_the_free_form_routes_are_the_ones_the_openapi_schema_shows_without_fields_and_the_doc_names_each(store: Store):
    # given
    with app_client(store) as client:
        spec = client.app.openapi()

    # when
    loose = []
    for path, ops in spec['paths'].items():
        for method, op in ops.items():
            body = (op.get('requestBody') or {}).get('content', {}).get('application/json')
            if body is None:
                continue
            schema = body['schema']
            if '$ref' in schema:
                schema = spec['components']['schemas'][schema['$ref'].split('/')[-1]]
            if not schema.get('properties') and schema.get('type') != 'array' and 'anyOf' not in schema:
                loose.append((method.upper(), path))
    free = section('Free-form bodies')

    # then
    assert sorted(loose) == sorted(FREE_FORM), 'a route with a loose body was added or typed: say so in docs/api.md and here'
    flat = lambda text: re.sub(r'\{[^}]*\}|<[^>]+>', '{x}', text)
    for method, path in FREE_FORM:
        assert f'`{method} {flat(path)}`' in flat(free), (method, path)


def test_the_typed_routes_the_examples_use_show_their_fields_and_the_body_free_routes_show_none(store: Store):
    # given
    with app_client(store) as client:
        spec = client.app.openapi()
        shown = client.get('/openapi.json', headers=AUTH)

    def fields(method: str, path: str) -> set[str]:
        schema = spec['paths'][path][method.lower()]['requestBody']['content']['application/json']['schema']
        return set(spec['components']['schemas'][schema['$ref'].split('/')[-1]]['properties'])

    # when
    seen = {(m, p): fields(m, p) for m, p, _ in TYPED}
    deploys = spec['paths']['/api/deploys']['post']['requestBody']['content']['application/json']['schema']['items']['$ref'].split('/')[-1]
    kinds = spec['components']['schemas']['ActionIn']['properties']['type']['enum']
    header = [p['name'] for p in spec['paths']['/api/actions']['post']['parameters'] if p['in'] == 'header']

    # then
    for method, path, wanted in TYPED:
        assert wanted <= seen[(method, path)], (method, path, wanted - seen[(method, path)])
    assert {'ns', 'svc', 'toImage', 'at'} <= set(spec['components']['schemas'][deploys]['properties'])
    assert spec['components']['schemas']['TokenIn']['additionalProperties'] is False
    assert 'authorization' in header
    assert [(m, p) for m, p in NO_BODY if 'requestBody' in spec['paths'][p][m.lower()]] == []
    assert shown.status_code == 200 and shown.json()['paths'] == spec['paths']
    documented = set(re.findall(r'`([a-z]+)`', ' '.join(row.split('|')[1] for row in section('Common tasks').splitlines() if re.match(r'^\| `[a-z`, ]+` \| ', row))))
    assert set(kinds) == documented - {'type'}


def curl_examples() -> list[dict]:
    found = []
    for block in re.findall(r'```bash\n(.*?)```', DOC, re.DOTALL):
        for line in block.replace('\\\n', ' ').splitlines():
            if not line.startswith('curl '):
                continue
            words = shlex.split(line)
            words = words[:words.index('|')] if '|' in words else words
            method, data, headers, url, get, query = None, None, [], None, False, []
            at = 1
            while at < len(words):
                word = words[at]
                if word == '-X':
                    method, at = words[at + 1], at + 2
                elif word == '-H':
                    headers.append(words[at + 1])
                    at += 2
                elif word == '-d':
                    data, at = words[at + 1], at + 2
                elif word == '--data-urlencode':
                    query.append(tuple(words[at + 1].split('=', 1)))
                    at += 2
                elif word in ('--get', '-G'):
                    get, at = True, at + 1
                elif word == '-s':
                    at += 1
                elif word.startswith('-'):
                    raise AssertionError(f'the curl parser does not know the flag {word} in: {line}')
                else:
                    assert url is None, f'two addresses in: {line}'
                    url, at = word, at + 1
            split = urlsplit(url.replace('$HOST', ''))
            found.append({'method': method or ('GET' if get or data is None else 'POST'), 'path': split.path, 'query': dict(parse_qsl(split.query) + query), 'body': json.loads(data) if data else None,
                          'auth': 'Authorization: Bearer $TOKEN' in headers, 'json': ('Content-Type: application/json' in headers) == (data is not None)})
    return found


EXAMPLES = [
    ('POST', '/api/admin/tokens', {}, {'name': 'ci-bot', 'role': 'operator', 'expiresDays': 30}, 'admin', 201, 'token'),
    ('GET', '/api/state', {}, None, 'viewer', 200, 'state'),
    ('GET', '/api/cards/7', {}, None, 'viewer', 200, 'card'),
    ('GET', '/api/card-history', {'key': KEY, 'limit': '20'}, None, 'viewer', 200, 'history'),
    ('POST', '/api/actions', {}, {'type': 'take', 'key': KEY, 'reason': 'looking at the last deploy'}, 'operator', 201, 'take'),
    ('POST', '/api/actions', {}, {'type': 'mute', 'key': KEY, 'hours': 4, 'reason': 'planned maintenance'}, 'operator', 201, 'mute'),
    ('POST', '/api/actions', {}, {'type': 'known', 'key': KEY, 'reason': 'expected noise'}, 'operator', 201, 'known'),
    ('POST', '/api/actions', {}, {'type': 'severity', 'key': KEY, 'sev': 'crit'}, 'operator', 201, 'severity'),
    ('POST', '/api/actions', {}, {'type': 'link', 'key': KEY, 'ticket': 'OPS-123'}, 'operator', 201, 'link'),
    ('POST', '/api/actions', {}, {'type': 'resolve', 'key': KEY, 'kind': 'fixed', 'reason': 'rolled back checkout-bff'}, 'operator', 201, 'resolve'),
    ('POST', '/api/actions', {}, {'type': 'reopen', 'key': KEY}, 'operator', 201, 'reopen'),
    ('PUT', '/api/assignee', {}, {'key': KEY, 'name': 'Alice', 'email': 'alice@example.com'}, 'operator', 200, 'assign'),
    ('POST', '/api/chats', {}, {'text': 'Why did checkout-bff 5xx rise?', 'cards': [KEY]}, 'operator', 201, 'chat'),
    ('GET', '/api/chats/$CHAT_ID', {}, None, 'operator', 200, 'chat-read'),
    ('POST', '/api/actions', {}, {'type': 'ask', 'key': 'ask', 'text': 'Why did checkout-bff 5xx rise?', 'cards': [KEY]}, 'operator', 201, 'ask'),
    ('GET', '/api/requests', {'limit': '20'}, None, 'viewer', 200, 'requests'),
    ('POST', '/api/actions', {}, {'type': 'dive', 'key': KEY}, 'operator', 201, 'dive'),
    ('GET', '/api/investigations', {'key': KEY, 'limit': '5'}, None, 'viewer', 200, 'runs'),
    ('GET', '/api/investigations/$RUN_ID', {}, None, 'viewer', 200, 'run'),
    ('GET', '/api/team-notices', {'days': '7'}, None, 'operator', 200, 'notices'),
    ('POST', '/api/team-notices/$NOTICE_ID/forget', {}, None, 'operator', 200, 'forget'),
    ('POST', '/api/probe', {}, None, 'operator', 200, 'probe'),
    ('POST', '/api/checks/prometheus/prom/run', {}, None, 'operator', 202, 'check'),
    ('GET', '/api/activity', {'limit': '20'}, None, 'viewer', 200, 'activity'),
    ('GET', '/api/deploy-reports', {'limit': '5'}, None, 'viewer', 200, 'reports'),
    ('GET', '/api/deploys', {'days': '7'}, None, 'viewer', 200, 'deploys'),
    ('POST', '/api/deploys', {}, [{'ns': 'shop', 'svc': 'checkout-bff', 'fromImage': 'checkout-bff:2.13.0', 'toImage': 'checkout-bff:2.14.0', 'at': '2026-12-02T09:58:00Z'}], 'operator', 200, 'deploy-post'),
    ('GET', '/api/admin/tokens', {}, None, 'admin', 200, 'tokens'),
    ('DELETE', '/api/admin/tokens/$TOKEN_ID', {}, None, 'admin', 204, 'revoke'),
]


def world(store: Store, s) -> dict:
    store.save(state(anomaly(KEY, sev='high', num=7, what='12 errors', url='https://checkout.example.com', firstSeen='2026-12-02T09:00:00Z')), None)
    store.card_ids.insert_one({'_id': KEY, 'n': 7})
    add_instance(store, prometheus.PLUGIN, 'main', sealer_key=master_key(store.db, s), primary=True, url='https://prometheus.example.com')
    tokens = ApiTokens(store.db)
    return {role: tokens.create(f'{role}-token', role, ADMIN_EMAIL)[0] for role in RANK}


def sso_client(store: Store) -> TestClient:
    return sso_app_client(store, s=dataclasses.replace(sso_settings(), public_read=True))


def as_role(secrets: dict, role: str) -> dict:
    return {'Authorization': f'Bearer {secrets[role]}'}


def test_the_curl_examples_are_the_ones_the_tests_send_in_the_same_order():
    # given
    found = curl_examples()

    # when
    shown = [(e['method'], e['path'], e['query'], e['body']) for e in found]

    # then
    assert shown == [(m, p, q, b) for m, p, q, b, _, _, _ in EXAMPLES]
    assert all(e['auth'] and e['json'] for e in found)


def test_every_curl_example_gets_the_status_the_doc_gives_from_a_token_of_its_role_and_a_lower_one_is_refused(store: Store, monkeypatch):
    # given
    s = dataclasses.replace(settings(), probe=True)
    secrets = world(store, s)
    ids, answers, got, refused, nudged = {}, {}, [], [], []
    probe = FakeProbe()

    # when
    with TestClient(ready_app(s, store, probe=probe), base_url='https://testserver') as client:
        wait_for(lambda: probe.runs)
        monkeypatch.setattr(client.app.state.scheduler, 'nudge', nudged.append)
        for method, path, query, body, role, status, label in EXAMPLES:
            path = re.sub(r'\$([A-Z_]+)', lambda m: ids[m.group(1)], path)
            if role != 'viewer' and label != 'chat-read':
                low = client.request(method, path, params=query, json=body, headers=as_role(secrets, ('viewer', 'operator')[RANK[role] - 1]))
                refused.append((label, low.status_code, low.json()['detail']))
            res = client.request(method, path, params=query, json=body, headers=as_role(secrets, role))
            got.append((label, res.status_code))
            answers[label] = res.json() if res.content else None
            if label == 'token':
                ids['TOKEN_ID'] = res.json()['id']
            if label == 'chat':
                ids['CHAT_ID'] = res.json()['id']
                pending = store.list_actions('requested', 10)[0]
                store.update_action(pending['id'], 'done', 'A rollout of checkout-bff 2.14.0 raised the 5xx.', 'requested')
            if label == 'ask':
                store.investigations.insert_one({'_id': 'run-1', 'actionId': res.json()['id'], 'keys': [KEY], 'startedAt': '2026-12-02T10:20:00Z', 'endedAt': '2026-12-02T10:22:00Z', 'outcome': 'done',
                                                'recap': 'The 5xx came with checkout-bff 2.14.0.', 'usd': 0.12, 'trigger': 'ask', 'toolCalls': [{'name': 'logs'}]})
                ids['RUN_ID'] = 'run-1'
            if label == 'run':
                ids['NOTICE_ID'] = store.team_notices.add({'channel': 'C1', 'ts': '1.1', 'rootTs': '1.1', 'permalink': 'https://example.slack.com/archives/C1/p11', 'by': ADMIN_EMAIL, 'operator': True, 'text': 'x',
                                                           'summary': 'Planned database work', 'scope': ['db-a'], 'language': 'en', 'state': 'kept', 'keptBy': ADMIN_EMAIL, 'createdAt': iso(time.time() - 3600),
                                                           'updatedAt': iso(time.time() - 3600), 'startsAt': iso(time.time() - 3600), 'endsAt': iso(time.time() + 12 * 3600)})['id']

    # then
    assert got == [(label, status) for *_, status, label in EXAMPLES]
    assert {code for _, code, _ in refused} == {403} and {detail for _, _, detail in refused} == {msg('access.token_role')}
    assert len(refused) == len([e for e in EXAMPLES if e[4] != 'viewer' and e[6] != 'chat-read'])
    assert answers['token']['token'].startswith('skopax_' + answers['token']['id'] + '_') and (answers['token']['role'], answers['token']['name']) == ('operator', 'ci-bot') and answers['token']['expiresAt']
    assert [answers[label]['status'] for label in ('take', 'mute', 'known', 'severity', 'link', 'resolve', 'reopen')] == ['done'] * 7
    assert answers['take']['result'].startswith('In progress') and answers['take']['requestedBy'] == 'token:operator-token' and answers['take']['id']
    assert [a['key'] for a in answers['state']['anomalies']] == [KEY] and answers['state']['anomalies'][0]['status'] == 'open' and {'sweptIso', 'nextIso', 'sources', 'history', 'information', 'rev'} <= set(answers['state'])
    assert (answers['card']['live'], answers['card']['num'], 'last' in answers['card']) == (True, 7, True)
    assert set(answers['history']) == {'key', 'actions', 'activity'}
    assert set(answers['assign']) >= {'owner', 'assigned'}
    assert answers['chat']['pending'] is True and answers['chat']['id'] == ids['CHAT_ID'] and answers['chat']['messages'][0]['text'] == 'Why did checkout-bff 5xx rise?'
    assert (answers['chat-read']['pending'], answers['chat-read']['messages'][0]['answer']) == (False, 'A rollout of checkout-bff 2.14.0 raised the 5xx.')
    assert (answers['ask']['status'], answers['ask']['source']) == ('requested', 'api') and answers['dive']['status'] == 'requested'
    assert [a['run']['recap'] for a in answers['requests'] if a['id'] == answers['ask']['id']] == ['The 5xx came with checkout-bff 2.14.0.']
    assert set(answers['runs'][0]) >= {'id', 'keys', 'startedAt', 'outcome', 'usd', 'recap', 'trigger', 'actionId', 'toolCalls'} and answers['runs'][0]['toolCalls'] == 1
    assert answers['run']['recap'] == 'The 5xx came with checkout-bff 2.14.0.' and answers['run']['actionId'] == answers['ask']['id']
    assert [(n['summary'], n['active']) for n in answers['notices']] == [('Planned database work', True)] and answers['forget']['summary'] == 'Planned database work'
    assert 'at' in answers['probe'] and answers['check'] == {'job': 'prometheus.prom'} and nudged == ['prometheus.prom']
    assert {'t', 'kind', 'who', 'text'} <= set(answers['activity'][0])
    assert answers['deploy-post'] == {'received': 1, 'inserted': 1, 'existing': 0}
    assert {r['name']: r['role'] for r in answers['tokens']}['ci-bot'] == 'operator' and all('token' not in row and 'hash' not in row for row in answers['tokens'])


def test_the_states_and_errors_the_doc_describes(store: Store):
    # given
    s = dataclasses.replace(settings(), public_read=False, chat_max_chars=1000)
    secrets = world(store, s)
    live = ApiTokens(store.db)
    revoked, revoked_doc = live.create('old-one', 'operator', ADMIN_EMAIL)
    expired, expired_doc = live.create('late-one', 'operator', ADMIN_EMAIL, expires_days=1)
    live.revoke(revoked_doc['id'], ADMIN_EMAIL)
    store.db['api_tokens'].update_one({'_id': expired_doc['id']}, {'$set': {'expiresTs': 1.0}})
    Users(store.db).create('gone@example.com', 'Gone', 'operator')
    orphan, _ = live.create('orphan', 'operator', 'gone@example.com')
    Users(store.db).set_disabled('gone@example.com', True)
    ops = as_role(secrets, 'operator')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver') as client:
        no_token = client.post('/api/actions', json={'type': 'reopen', 'key': KEY})
        wrong = client.post('/api/actions', json={'type': 'reopen', 'key': KEY}, headers={'Authorization': 'Bearer nope'})
        ended = [client.get('/api/state', headers={'Authorization': f'Bearer {t}'}) for t in (revoked, expired, orphan)]
        low = client.post('/api/actions', json={'type': 'reopen', 'key': KEY}, headers=as_role(secrets, 'viewer'))
        low_admin = client.get('/api/admin/tokens', headers=ops)
        bad_body = client.post('/api/actions', json={'type': 'resolve', 'key': KEY, 'kind': 'zzz'}, headers=ops)
        no_card = client.get('/api/cards/99', headers=ops)
        failed = client.post('/api/actions', json={'type': 'link', 'key': KEY, 'ticket': 'OPS'}, headers=ops)
        limp = client.post('/api/chats', json={'text': 'x' * 1001}, headers=ops)
        client.put('/api/admin/settings', json={'key': 'page.ask-cap', 'value': '1'}, headers=AUTH)
        ask = {'type': 'ask', 'key': 'ask', 'text': 'Why?'}
        first, second = client.post('/api/actions', json=ask, headers=ops), client.post('/api/actions', json=ask, headers=ops)
        names = [client.post('/api/admin/tokens', json=body, headers=AUTH) for body in ({'name': 'Bad Name', 'role': 'viewer'}, {'name': 'bootstrap', 'role': 'viewer'}, {'name': 'ok-name', 'role': 'viewer', 'extra': 1},
                                                                                      {'name': 'ok-name', 'role': 'viewer', 'expiresDays': 0}, {'name': 'ok-name', 'role': 'viewer', 'expiresDays': 3651})]
        made = client.post('/api/admin/tokens', json={'name': 'ok-name', 'role': 'viewer', 'expiresDays': 3650}, headers=AUTH)
        taken = client.post('/api/admin/tokens', json={'name': 'ok-name', 'role': 'viewer'}, headers=AUTH)
        gone = [client.delete(f"/api/admin/tokens/{made.json()['id']}", headers=AUTH) for _ in range(2)]
        unknown = client.delete('/api/admin/tokens/00000000', headers=AUTH)
        listed = client.get('/api/admin/tokens', headers=AUTH).json()
        searches = [client.get('/api/search', params={'q': 'checkout'}, headers=ops) for _ in range(32)]
        stale = client.put('/api/state', json={'anomalies': []}, headers={**ops, 'X-Base-Rev': '0'})

    # then
    assert (no_token.status_code, no_token.json()) == (401, {'detail': msg('access.login_first')})
    assert (wrong.status_code, wrong.json()) == (401, {'detail': msg('access.token_invalid')})
    assert [(r.status_code, r.json()) for r in ended] == [(401, {'detail': msg('access.token_invalid')})] * 3
    assert (low.status_code, low.json()) == (403, {'detail': msg('access.token_role')}) and low_admin.status_code == 403
    assert bad_body.status_code == 422 and bad_body.json() == {'detail': [{'type': 'value_error', 'loc': ['body'], 'msg': 'Value error, kind is one of fixed, handled, duplicate'}]}
    assert (no_card.status_code, no_card.json()) == (404, {'detail': 'no card #99'})
    assert failed.status_code == 201 and failed.json()['status'] == 'failed' and failed.json()['result'] == 'link needs a Jira key like OPS-123'
    assert limp.status_code == 413
    assert (first.status_code, second.status_code) == (201, 429)
    assert [r.status_code for r in names] == [422] * 5
    assert names[0].json()['detail'] == msg('access.token_name_invalid') and names[1].json()['detail'] == msg('access.token_name_taken')
    assert made.status_code == 201 and taken.status_code == 422 and taken.json()['detail'] == msg('access.token_name_taken')
    assert [r.status_code for r in gone] == [204, 204] and (unknown.status_code, unknown.json()) == (404, {'detail': 'No such token.'})
    assert all(set(row) <= {'id', 'name', 'role', 'createdBy', 'createdAt', 'lastUsed', 'revoked', 'expiresAt', 'endedByStop', 'revokedBy', 'revokedAt', 'via'} for row in listed)
    assert [r.status_code for r in searches] == [200] * 30 + [429] * 2 and searches[30].headers['retry-after'].isdigit()
    assert stale.status_code == 409 and 'rev' in stale.json()


def test_a_get_with_a_bad_token_is_refused_with_401_like_a_post_while_a_get_with_no_token_is_a_guest_when_reads_are_public(store: Store):
    # given
    store.save(state(anomaly(KEY, num=7)), None)
    wrong = {'Authorization': 'Bearer nope'}

    # when
    with app_client(store, public_read=True) as open_client:
        open_get, open_post, guest = open_client.get('/api/state', headers=wrong), open_client.post('/api/actions', json={'type': 'reopen', 'key': KEY}, headers=wrong), open_client.get('/api/state')
    with app_client(store, public_read=False) as closed_client:
        closed_get = closed_client.get('/api/state', headers=wrong)

    # then
    assert (open_get.status_code, open_post.status_code, closed_get.status_code, guest.status_code) == (401, 401, 401, 200)
    assert open_get.json() == open_post.json() == {'detail': msg('access.token_invalid')}


def test_what_a_token_can_never_do(store: Store):
    # given
    s = settings()
    secrets = world(store, s)
    ops, admin = as_role(secrets, 'operator'), as_role(secrets, 'admin')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver') as client:
        pages = [client.request(m, p, json=b, headers=admin) for m, p, b in (('PATCH', '/api/me', {'name': 'New Name'}), ('POST', '/api/me/password', {'current': 'a' * 12, 'new': 'b' * 12}),
                                                                                  ('GET', '/api/me/notice-mail', None), ('PUT', '/api/me/notice-mail', {'on': False, 'kinds': []}))]
        oncall = client.post('/api/actions', json={'type': 'oncall', 'key': KEY}, headers=ops)
        oncall_read = client.get('/api/oncall', params={'key': KEY}, headers=ops)
        inbox = client.get('/api/notifications', headers=admin)
        shown = client.get('/api/me', headers=admin)
        slack_holds = client.post('/api/slack-holds', json={'key': KEY}, headers=ops)
        person_drafts = [client.put('/api/slack-drafts', json={'key': KEY, 'text': 'x'}, headers=ops)]

    # then
    assert [(r.status_code, r.json()) for r in pages] == [(403, {'detail': msg('access.page_only')})] * 4
    assert (oncall.status_code, oncall.json()) == (403, {'detail': NOT_A_PERSON})
    assert (oncall_read.status_code, oncall_read.json()) == (403, {'detail': NOT_PEOPLE})
    assert (inbox.status_code, inbox.json()) == (200, {'items': [], 'unread': 0})
    assert shown.status_code == 200
    assert slack_holds.status_code == 410
    assert (person_drafts[0].status_code, person_drafts[0].json()['slackDraft']['by']) == (200, 'token:operator-token')


def test_a_token_asks_and_chats_under_its_own_name_and_the_chat_stays_private_to_it(store: Store):
    # given
    s = settings()
    secrets = world(store, s)
    ops = as_role(secrets, 'operator')
    admin = as_role(secrets, 'admin')

    # when
    with TestClient(ready_app(s, store), base_url='https://testserver') as client:
        made = client.post('/api/chats', json={'text': 'Why did checkout-bff 5xx rise?'}, headers=ops).json()
        second = client.post('/api/chats', json={'text': 'And now?', 'chatId': made['id']}, headers=ops)
        mine = client.get(f"/api/chats/{made['id']}", headers=ops)
        other = client.get(f"/api/chats/{made['id']}", headers=admin)

    # then
    assert (second.status_code, second.json()['detail']) == (409, 'wait for the answer to your last message')
    assert mine.status_code == 200 and other.status_code == 404


def test_the_draft_routes_answer_a_person_with_410_and_a_token_with_its_draft(store: Store):
    # given
    store.save(state(anomaly(KEY, num=7, firstSeen='2026-12-02T09:00:00Z')), None)
    cookies = people(store)
    draft = {'key': KEY, 'text': 'Checkout is slow since the 14:00 deploy.'}

    # when
    with sso_client(store) as client:
        client.cookies.set(SESSION_COOKIE, cookies['operator'])
        person = [client.put('/api/slack-drafts', json=draft), client.put('/api/deploy-reports/r1/slack-draft', json={'text': 'x'})]
        client.cookies.clear()
        token = client.put('/api/slack-drafts', json=draft, headers=AUTH)

    # then
    assert [r.status_code for r in person] == [410, 410]
    assert token.status_code == 200 and token.json()['slackDraft']['text'] == draft['text']


def test_the_operator_token_routes_refuse_a_person_on_the_page_with_401(store: Store):
    # given
    cookies = people(store)

    # when
    with sso_client(store) as client:
        client.cookies.set(SESSION_COOKIE, cookies['operator'])
        person = [client.post('/api/probe'), client.put('/api/small-talk', json={})]

    # then
    assert [(r.status_code, r.json()) for r in person] == [(401, {'detail': msg('access.token_invalid')})] * 2


def test_lowering_or_disabling_the_person_who_made_a_token_reaches_the_token_at_once_on_every_pod(store: Store):
    # given
    sso_people(store)
    clock = Clock()
    serving, other_pod = client_for(store, clock), client_for(store, clock)
    store.save(state(anomaly(KEY, num=7, firstSeen='2026-12-02T09:00:00Z')), None)
    token, _ = ApiTokens(store.db).create('ci-bot', 'operator', ALICE)
    act = lambda client: client.post('/api/actions', json={'type': 'reopen', 'key': KEY}, headers={'Authorization': f'Bearer {token}'}).status_code

    # when
    before = act(other_pod)
    lowered = admin_of(serving).patch(f'{USERS}/{ALICE}', json={'role': 'viewer'})
    after_lowering = act(other_pod)
    clock.advance(31)
    later = act(other_pod)
    disabled = admin_of(serving).patch(f'{USERS}/{ALICE}', json={'disabled': True})
    after_disabling = [act(serving), act(other_pod)]

    # then
    assert before == 201 and lowered.status_code == 200 and disabled.status_code == 200
    assert (after_lowering, later) == (403, 403)
    assert after_disabling == [401, 401]


def test_a_token_made_from_a_password_session_is_refused_once_its_creator_is_turned_into_an_sso_only_account(store: Store):
    # given
    sso_people(store)
    serving = client_for(store, Clock())
    cookie = cookie_of(password_login(fresh(serving)))
    token = token_from(serving, cookie, 'from-password')
    before = answers(serving, token)

    # when
    res = sso_only(serving)
    after = answers(serving, token)

    # then
    assert (before, res.status_code, after) == (200, 200, 401)


def test_a_question_asked_with_a_token_counts_as_viewer_whatever_the_token_role_or_the_mcp_role(store: Store):
    # given
    users = Users(store.db)
    asked = {'type': 'ask', 'requestedBy': 'token:ci-bot', 'source': 'api'}

    # when
    found = [asker_role(asked, users), asker_role(asked | {'mcpRole': 'admin'}, users), asker_role(asked | {'requestedBy': ADMIN_EMAIL}, users)]

    # then
    assert found == ['viewer', 'viewer', 'admin']
