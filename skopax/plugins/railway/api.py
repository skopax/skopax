import datetime as dt
import fnmatch
import json
import re
import time
from collections.abc import Mapping
from typing import NamedTuple

from skopax.contract import HttpError, ReadError, Transport, Unreachable, call
from skopax.messages import msg
from skopax.remote import PAGE_DEADLINE

HOST = 'backboard.railway.com'
URL = f'https://{HOST}/graphql/v2'
DASHBOARD = 'https://railway.com'
PROJECT = 'project'
ACCOUNT = 'account'
KINDS = (PROJECT, ACCOUNT)
HEADERS = {PROJECT: 'Project-Access-Token', ACCOUNT: 'Authorization'}
PRODUCTION = 'production'
EVERYTHING = '*'
ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
SHA = re.compile(r'[0-9a-f]{7,40}')
PAGES = 10
BATCH = 10
DEPTH = 10
MAX_TARGETS = 300
TIMEOUT_S = 30
BUDGET_S = 200
TEST_BUDGET_S = 12
SAID_LIMIT = 200
TEXT_LIMIT = 200
META_LIMIT = 20000
DENIED_CODES = (401, 403)
HEALTHY = ('SUCCESS', 'SLEEPING')
BROKEN = ('FAILED', 'CRASHED')
PENDING = ('INITIALIZING', 'BUILDING', 'DEPLOYING', 'QUEUED', 'WAITING', 'NEEDS_APPROVAL')
PERMISSION = 'read access to the projects'

CONNECTIONS = 'environments { edges { node { id name } } } services { edges { node { id name } } }'
Q_TOKEN = 'query { projectToken { projectId environmentId } }'
Q_PROJECT = 'query ($id: String!) { project(id: $id) { id name ' + CONNECTIONS + ' } }'
Q_PROJECTS = ('query ($after: String) { projects(first: 50, after: $after) { edges { node { id name ' + CONNECTIONS + ' } } pageInfo { hasNextPage endCursor } } }')
Q_DEPLOYMENT = 'query ($id: String!) { deployment(id: $id) { id projectId environmentId serviceId status createdAt meta } }'
Q_DEPLOY_LOGS = 'query ($id: String!, $limit: Int, $filter: String) { deploymentLogs(deploymentId: $id, limit: $limit, filter: $filter) { timestamp message severity } }'
Q_BUILD_LOGS = 'query ($id: String!, $limit: Int, $filter: String) { buildLogs(deploymentId: $id, limit: $limit, filter: $filter) { timestamp message severity } }'
QUERIES = (Q_TOKEN, Q_PROJECT, Q_PROJECTS, Q_DEPLOYMENT, Q_DEPLOY_LOGS, Q_BUILD_LOGS)
MAX_BATCH = 50
BANNED = ('variable', 'mutation', 'subscription')
OPERATION = re.compile(r'\b(?:query|mutation|subscription)\b', re.I)


def deployments_query(count: int) -> str:
    heads = ', '.join(f'$i{i}: DeploymentListInput!' for i in range(count))
    body = ' '.join(f'd{i}: deployments(first: $n, input: $i{i}) {{ edges {{ node {{ id status createdAt meta }} }} }}' for i in range(count))
    return f'query ({heads}, $n: Int!) {{ {body} }}'


ALLOWED = frozenset(QUERIES) | frozenset(deployments_query(n) for n in range(1, MAX_BATCH + 1))


def refused_query(query: object) -> bool:
    if not isinstance(query, str) or query not in ALLOWED:
        return True
    lowered = query.lower()
    return any(word in lowered for word in BANNED) or len(OPERATION.findall(query)) != 1


class RailwayError(ReadError):
    def __init__(self, reason: str, code: int | None = None, cause: Exception | None = None, limited: bool = False, part: str = 'projects'):
        super().__init__(code if code is not None else 502, reason)
        self.reason = reason
        self.code = code
        self.cause = cause
        self.limited = limited
        self.part = part

    @property
    def denied(self) -> bool:
        return self.code in DENIED_CODES

    def within(self, part: str) -> 'RailwayError':
        self.part = part
        return self


class Target(NamedTuple):
    project_id: str
    project: str
    env_id: str
    env: str
    service_id: str
    service: str

    @property
    def ran_key(self) -> str:
        return f'railway:{self.service_id}:{self.env_id}'


class Scope(NamedTuple):
    targets: list[Target]
    more: bool


def mask(text: object, token: str) -> str:
    said = ' '.join(str(text or '').split())
    return (said.replace(token, '***') if token else said)[:SAID_LIMIT]


def wait_of(headers: Mapping[str, str]) -> str:
    value = str(headers.get('retry-after') or '')
    return value if value.isdigit() else '60'


def auth_code(errors: list) -> int | None:
    for e in errors:
        if not isinstance(e, dict):
            continue
        said = str(e.get('message') or '').lower()
        code = str((e.get('extensions') or {}).get('code') or '').upper() if isinstance(e.get('extensions'), dict) else ''
        if 'not authenticated' in said or code == 'UNAUTHENTICATED':
            return 401
        if 'not authorized' in said or code in ('FORBIDDEN', 'UNAUTHORIZED'):
            return 403
    return None


def rate_limited(errors: list) -> bool:
    return any(isinstance(e, dict) and 'rate limit' in str(e.get('message') or '').lower() for e in errors)


class Railway:
    def __init__(self, token: str, kind: str, transport: Transport, budget: float = BUDGET_S, clock=time.monotonic):
        self.token = token or ''
        self.kind = kind
        self.transport = transport
        self.clock = clock
        self.budget = budget
        self.deadline = clock() + budget

    @classmethod
    def of(cls, config: Mapping[str, str], transport: Transport, budget: float = BUDGET_S) -> 'Railway':
        return cls((config.get('token') or '').strip(), (config.get('token-kind') or PROJECT).strip(), transport, budget)

    def header(self) -> dict[str, str]:
        if self.kind not in KINDS:
            raise RailwayError('the token kind is not one of project or account', 400)
        return {HEADERS[self.kind]: f'Bearer {self.token}' if self.kind == ACCOUNT else self.token}

    def spent(self) -> bool:
        return self.deadline - self.clock() <= 0

    def run(self, query: str, variables: dict | None = None) -> dict:
        if refused_query(query):
            raise ValueError('railway: only the plug-in\'s own read queries are sent')
        left = self.deadline - self.clock()
        if left <= 0:
            raise RailwayError(f'the {self.budget:g} s budget is spent')
        try:
            got = call(self.transport, 'POST', URL, self.header(), {'query': query, 'variables': variables or {}}, timeout=min(TIMEOUT_S, left / PAGE_DEADLINE)).body
        except HttpError as e:
            if e.code in DENIED_CODES:
                raise RailwayError(f'HTTP {e.code}', e.code, e) from None
            if e.code == 429:
                raise RailwayError(msg('railway.rate_limited', seconds=wait_of(e.headers)), 429, e, True) from None
            raise RailwayError(f'HTTP {e.code}', e.code, e) from None
        except Unreachable as e:
            raise RailwayError('unreachable', cause=e) from None
        if not isinstance(got, dict):
            raise RailwayError('the answer is not a GraphQL object')
        errors = got.get('errors')
        if errors:
            errors = errors if isinstance(errors, list) else [errors]
            code = auth_code(errors)
            if code is not None:
                raise RailwayError('Railway refused the request', code)
            if rate_limited(errors):
                raise RailwayError(msg('railway.rate_limited', seconds='60'), 429, None, True)
            first = next((e.get('message') for e in errors if isinstance(e, dict) and e.get('message')), 'unknown error')
            raise RailwayError(msg('railway.graphql_error', said=mask(first, self.token)))
        data = got.get('data')
        if not isinstance(data, dict):
            raise RailwayError('the answer holds no data')
        return data


def nodes(connection: object) -> list[dict]:
    edges = connection.get('edges') if isinstance(connection, dict) else None
    return [e['node'] for e in edges or [] if isinstance(e, dict) and isinstance(e.get('node'), dict)]


def named(node: dict) -> tuple[str, str] | None:
    ident, name = node.get('id'), node.get('name')
    return (ident, str(name or ident)) if isinstance(ident, str) and ID.fullmatch(ident) else None


def patterns_of(raw: str) -> list[str]:
    return list(dict.fromkeys(p.strip().lower() for p in (raw or '').split(',') if p.strip()))


def project_wanted(ident: str, name: str, patterns: list[str]) -> bool:
    return not patterns or any(p == ident.lower() or fnmatch.fnmatchcase(name.lower(), p) for p in patterns)


def env_wanted(name: str, patterns: list[str]) -> bool:
    return EVERYTHING in patterns or any(fnmatch.fnmatchcase(name.lower(), p) for p in patterns or [PRODUCTION])


def targets_of(project: dict, only_env: str | None, env_patterns: list[str]) -> list[Target]:
    found = named(project)
    if found is None:
        return []
    out = []
    envs = [x for x in (named(n) for n in nodes(project.get('environments'))) if x is not None]
    services = [x for x in (named(n) for n in nodes(project.get('services'))) if x is not None]
    for eid, ename in envs:
        if (only_env is not None and eid != only_env) or (only_env is None and not env_wanted(ename, env_patterns)):
            continue
        out += [Target(found[0], found[1], eid, ename, sid, sname) for sid, sname in services]
    return out


def scope_of(client: Railway, config: Mapping[str, str]) -> Scope:
    if client.kind == PROJECT:
        try:
            token = client.run(Q_TOKEN).get('projectToken')
            pid = token.get('projectId') if isinstance(token, dict) else None
            eid = token.get('environmentId') if isinstance(token, dict) else None
            if not (isinstance(pid, str) and isinstance(eid, str) and ID.fullmatch(pid) and ID.fullmatch(eid)):
                raise RailwayError('the token is not a project token', 403)
            project = client.run(Q_PROJECT, {'id': pid}).get('project')
        except RailwayError as e:
            raise e.within('projects') from None
        found = targets_of(project if isinstance(project, dict) else {}, eid, [])
        return Scope(found[:MAX_TARGETS], len(found) > MAX_TARGETS)
    names, envs = patterns_of(config.get('projects') or ''), patterns_of(config.get('environments') or '')
    out: list[Target] = []
    cursor, more = None, True
    try:
        for _ in range(PAGES):
            got = client.run(Q_PROJECTS, {'after': cursor}).get('projects')
            info = got.get('pageInfo') if isinstance(got, dict) and isinstance(got.get('pageInfo'), dict) else {}
            for p in nodes(got):
                ident = named(p)
                if ident is not None and project_wanted(ident[0], ident[1], names):
                    out += targets_of(p, None, envs)
            cursor = info.get('endCursor')
            more = bool(info.get('hasNextPage')) and isinstance(cursor, str)
            if not more:
                break
    except RailwayError as e:
        raise e.within('projects') from None
    return Scope(out[:MAX_TARGETS], more or len(out) > MAX_TARGETS)


def when_of(text: object) -> float | None:
    try:
        return dt.datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return None


def meta_of(raw: object) -> dict:
    if isinstance(raw, str) and len(raw) <= META_LIMIT:
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def text_of(value: object) -> str | None:
    return ' '.join(value.split())[:TEXT_LIMIT * 3] if isinstance(value, str) and value.strip() else None


def deploy_of(node: object) -> dict | None:
    if not isinstance(node, dict) or not isinstance(node.get('id'), str) or not ID.fullmatch(node['id']) or not isinstance(node.get('status'), str):
        return None
    at = when_of(node.get('createdAt'))
    if at is None:
        return None
    meta = meta_of(node.get('meta'))
    sha = meta.get('commitHash')
    return {'id': node['id'], 'status': node['status'], 'at': at, 'sha': sha if isinstance(sha, str) and SHA.fullmatch(sha) else None, 'message': text_of(meta.get('commitMessage')),
            'by': text_of(meta.get('commitAuthor')), 'branch': text_of(meta.get('branch'))}


def read_deployments(client: Railway, targets: list[Target], count: int = DEPTH) -> dict[tuple[str, str], list[dict] | None]:
    out: dict[tuple[str, str], list[dict] | None] = {(t.service_id, t.env_id): None for t in targets}
    failed: RailwayError | None = None
    for start in range(0, len(targets), BATCH):
        batch = targets[start:start + BATCH]
        if client.spent():
            break
        variables = {'n': count} | {f'i{i}': {'projectId': t.project_id, 'environmentId': t.env_id, 'serviceId': t.service_id} for i, t in enumerate(batch)}
        try:
            data = client.run(deployments_query(len(batch)), variables)
        except RailwayError as e:
            if e.denied or e.limited:
                raise e.within('deployments') from None
            failed = e
            continue
        for i, t in enumerate(batch):
            if f'd{i}' in data:
                rows = [d for d in (deploy_of(n) for n in nodes(data[f'd{i}'])) if d is not None]
                out[(t.service_id, t.env_id)] = sorted(rows, key=lambda d: d['at'], reverse=True)
    if targets and failed is not None and all(v is None for v in out.values()):
        raise failed.within('deployments')
    return out


def deploy_url(project_id: str, service_id: str, env_id: str, deploy_id: str) -> str:
    return f'{DASHBOARD}/project/{project_id}/service/{service_id}?environmentId={env_id}&id={deploy_id}'
