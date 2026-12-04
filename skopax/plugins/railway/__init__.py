from pathlib import Path

from skopax.contract import Capabilities, Check, Context, Field, InstanceInfo, Knowledge, PassResult, Plugin, ReadError, Setup, Sweep, TestResult
from skopax.kit import access, connection
from skopax.plugins.railway.api import ACCOUNT, DEPTH, HOST, KINDS, PERMISSION, PROJECT, Q_PROJECT, Q_PROJECTS, Q_TOKEN, TEST_BUDGET_S, Railway, RailwayError, nodes, read_deployments, scope_of
from skopax.plugins.railway.engine import CHECK, evaluate, links_for, release_rows
from skopax.plugins.railway.tools import TOOL

ID = 'railway'
NAME = 'Railway'
SECTION = 'railway'
DOT = ' \u00b7 '
PART = 'projects'
NO_DATA = f'{CHECK}:no-data'
SECTION_HELP = {SECTION: 'Successful Railway deploys of the watched services: project, service, environment, when, the commit and who made it'}


def access_sweep(e: RailwayError) -> Sweep:
    found = access.card(CHECK, NAME, e.part, PERMISSION, e.code, 'token')
    return Sweep(PassResult(CHECK, True, access.status('ok', [e.part]), [found], {}, (access.ran_key(CHECK, e.part),)))


def run(ctx: Context) -> Sweep:
    config = ctx.instance.config
    client = Railway.of(config, ctx.http())
    try:
        scope = scope_of(client, config)
        if not scope.targets:
            return Sweep(PassResult(CHECK, True, f'ok{DOT}no data', [], {}, (NO_DATA, access.ran_key(CHECK, PART))))
        reads = read_deployments(client, scope.targets, DEPTH)
    except RailwayError as e:
        if e.denied:
            return access_sweep(e)
        return Sweep(PassResult(CHECK, False, f'error: {e.part}: {e.reason}'))
    found, rows, ran, unread, failing = evaluate(scope.targets, reads, ctx.now)
    if not scope.more:
        listed = {t.ran_key for t in scope.targets}
        ran += [c['ranKey'] for c in ctx.open_cards() if c.get('src') == CHECK and isinstance(c.get('ranKey'), str) and c['ranKey'] not in listed and c['ranKey'].startswith('railway:')]
    notes = [f'{len(scope.targets)} services', f'{failing} failing'] + ([f'{unread} not read'] if unread else []) + ([f'read {len(scope.targets)} services, more not read'] if scope.more else [])
    keys = tuple(dict.fromkeys(ran)) + (access.ran_key(CHECK, PART), access.ran_key(CHECK, 'deployments'))
    return Sweep(PassResult(CHECK, True, DOT.join(['ok'] + notes), found, {}, keys), sections={SECTION: rows})


def refusal(e: RailwayError) -> ReadError:
    if e.denied:
        said = access.tested(NAME, e.part, e.code, PERMISSION, 'token')
        return ReadError(e.code, said or f'Railway answered HTTP {e.code}: the token was refused')
    if e.cause is not None and not e.limited:
        raise e.cause
    return ReadError(e.status, e.reason)


def test(ctx: Context) -> TestResult:
    config = ctx.instance.config

    def ask() -> str:
        client = Railway.of(config, ctx.http(), TEST_BUDGET_S)
        try:
            if client.kind == PROJECT:
                token = client.run(Q_TOKEN).get('projectToken') or {}
                project = client.run(Q_PROJECT, {'id': token.get('projectId')}).get('project') or {}
                envs = [e.get('name') for e in nodes(project.get('environments')) if e.get('id') == token.get('environmentId')]
                return f"{NAME}{DOT}project {project.get('name')}{DOT}environment {envs[0] if envs else token.get('environmentId')}{DOT}{len(nodes(project.get('services')))} services"
            got = client.run(Q_PROJECTS, {'after': None}).get('projects') or {}
            more = '+' if (got.get('pageInfo') or {}).get('hasNextPage') else ''
            return f'{NAME}{DOT}{len(nodes(got))}{more} projects'
        except RailwayError as e:
            raise refusal(e.within(PART)) from None

    return connection.result(ask)


def links(card: dict, info: InstanceInfo) -> list[dict] | None:
    return links_for(card)


PLUGIN = Plugin(
    id=ID, name=NAME, version='0.1.0', category='infrastructure', description='Railway deploys that fail and services that crash, read from the Railway API, with deploy history and logs for the investigator.',
    icon='icon.svg', author='Skopax', licence='AGPL-3.0-only', core='>=0.1,<0.10', edition='community', capabilities=Capabilities(hosts=(HOST,), secrets=('token',)),
    fields=(Field('token', 'Token', 'secret', required=True, help='A Railway project token (the narrowest choice: one environment of one project), or a workspace or account token.'),
            Field('token-kind', 'Token kind', 'choice', required=True, default=PROJECT, choices=KINDS, choice_labels={PROJECT: 'Project token', ACCOUNT: 'Workspace or account token'},
                  help='A project token is sent in the Project-Access-Token header and sees one environment of one project. A workspace or account token is sent as a bearer token.'),
            Field('projects', 'Projects', 'text', show_if=('token-kind', ACCOUNT),
                  help='Comma-separated project names or ids to watch; * matches any characters. Empty watches every project the token can see.'),
            Field('environments', 'Environments', 'text', default='production', show_if=('token-kind', ACCOUNT),
                  help='Comma-separated environment names to watch, such as production, staging; * watches all. Empty means production.')),
    test=test,
    checks=(Check(CHECK, 'Railway deploys and crashes', 1800, 583, (CHECK,), run, tool='railway', sections=(SECTION,), section_help=SECTION_HELP),),
    tools=(TOOL,), links=links, releases=release_rows,
    knowledge=(Knowledge('railway', NAME, (Path(__file__).parent / 'railway.md').read_text(encoding='utf-8'), slack=True),),
    setup=Setup(steps=(
        'In Railway open the project, then Settings > Tokens. Create a project token for the environment to watch (production). A project token is the narrowest choice: it sees one environment of one project.',
        'Copy the token at once (Railway shows it once) and paste it into Token, with Token kind set to Project token.',
        'To watch several projects, create a workspace token (workspace Settings > Tokens) or an account token instead, set Token kind to Workspace or account token, and list the projects and environments to watch (empty means every project the token sees, and production).',
        'Choose Test connection. Skopax only reads services, deploys and their logs; it never redeploys, restarts or reads variables.',
    ), docs='https://docs.railway.com/reference/public-api', docs_label='Railway: public API'),
)
