from pathlib import Path

from skopax.contract import Capabilities, Check, Context, Field, InstanceInfo, Knowledge, PassResult, Plugin, ReadError, RuleSet, Setup, Sweep, TestResult, Tool
from skopax.kit import access, connection
from skopax.plugins.sentry import tools
from skopax.plugins.sentry.engine import (BUDGET_S, CHECK, DEFAULT_URL, NAME, RULE_HELP, RULES, SIG, TEST_BUDGET_S, Sentry, SentryError, cards_of, check_environment, check_projects, check_slug,
                                          link_for, read_window, scope_of)

ID = 'sentry'
RAN = (CHECK,)
DOT = ' \u00b7 '
PROJECTS = 'projects'
ISSUES = 'issues'
ACCESS_PROJECTS = access.ran_key(CHECK, PROJECTS)
ACCESS_ISSUES = access.ran_key(CHECK, ISSUES)
NO_DATA = f'{CHECK}:no-data'
TOKEN_REFUSED = 'the token was refused'


def client_of(ctx: Context, budget: float = BUDGET_S) -> Sentry:
    return Sentry.of(ctx.instance.config, ctx.http(), budget)


def failed(e: SentryError, part: str) -> Exception:
    if e.code == 401:
        return ReadError(401, f'{NAME} answered HTTP 401: {TOKEN_REFUSED}')
    if e.code == 403:
        return ReadError(403, access.text(NAME, part, tools.PERMISSIONS[part], 'token', 403))
    if e.cause is not None:
        return e.cause
    return ReadError(e.status, e.reason)


def test(ctx: Context) -> TestResult:
    def ask() -> str:
        client = client_of(ctx, TEST_BUDGET_S)
        if client.problem():
            raise ReadError(400, client.problem())
        try:
            scope = scope_of(client)
        except SentryError as e:
            raise failed(e, PROJECTS)
        if scope.missing:
            raise ReadError(404, f'{NAME}: no project named {", ".join(scope.missing[:5])} is visible to the token')
        if not scope.ids:
            raise ReadError(404, f'{NAME}: the token can see no project in organization {client.org}')
        try:
            client.listed(client.path('issues/'), scope.params() + [('statsPeriod', '1h'), ('query', 'is:unresolved')], pages=1, rows=1)
        except SentryError as e:
            raise failed(e, ISSUES)
        return f"{NAME}{DOT}{client.org}{DOT}{len(scope.ids)} {'project' if len(scope.ids) == 1 else 'projects'}"

    return connection.result(ask)


def refused_card(part: str, code: int) -> dict:
    return access.card(CHECK, NAME, part, tools.PERMISSIONS[part], code, 'token')


def run(ctx: Context) -> Sweep:
    client = client_of(ctx)
    if client.problem():
        return Sweep(PassResult(CHECK, False, f'error: {client.problem()}'))
    rules = RULES | {k: v for k, v in ctx.rules('rules').items() if k in RULES}
    hours = min(max(int(rules['window_hours']), 1), 24)
    try:
        scope = scope_of(client)
    except SentryError as e:
        if e.denied:
            return Sweep(PassResult(CHECK, True, access.status('ok', [PROJECTS]), [refused_card(PROJECTS, e.code)], {}, (ACCESS_PROJECTS,)))
        return Sweep(PassResult(CHECK, False, f'error: {e.reason}'))
    if not scope.ids:
        if scope.missing:
            return Sweep(PassResult(CHECK, False, f'error: no project named {", ".join(scope.missing[:5])} is visible to the token'))
        return Sweep(PassResult(CHECK, True, f'ok{DOT}no data', [], {}, (NO_DATA, ACCESS_PROJECTS, ACCESS_ISSUES)))
    try:
        found, capped = read_window(client, scope, hours, rules)
    except SentryError as e:
        if e.denied:
            return Sweep(PassResult(CHECK, True, access.status('ok', [ISSUES]), [refused_card(ISSUES, e.code)], {}, (ACCESS_PROJECTS, ACCESS_ISSUES)))
        return Sweep(PassResult(CHECK, False, f'error: {e.reason}'))
    cards, over = cards_of(found, hours, rules)
    partial = capped or over or scope.cut or bool(scope.missing)
    held = [a['ranKey'] for a in ctx.open_cards() if a.get('src') == CHECK and a.get('sig') == SIG and isinstance(a.get('ranKey'), str)]
    notes = [f'{len(found)} issues read']
    if capped or over:
        notes.append(f'read {len(found)} issues, more not read')
    if scope.cut:
        notes.append(f'read {len(scope.ids)} of {scope.total} projects, more not read')
    if scope.missing:
        notes.append(f'no project named {", ".join(scope.missing[:5])}')
    ran = (ACCESS_PROJECTS, ACCESS_ISSUES) if partial else RAN + (ACCESS_PROJECTS, ACCESS_ISSUES) + tuple(dict.fromkeys(held))
    return Sweep(PassResult(CHECK, True, DOT.join(['ok'] + notes), cards, {}, ran))


def links(card: dict, info: InstanceInfo) -> list[dict] | None:
    return link_for(card, info.config.get('url') or '', info.config.get('organization') or '')


PLUGIN = Plugin(
    id=ID, name=NAME, version='0.1.0', category='alerts', description='New, regressed and surging Sentry issues as cards, and Sentry issues and releases for the investigator, read only.',
    icon='icon.svg', author='Skopax', licence='AGPL-3.0-only', core='>=0.1,<0.10', edition='community',
    capabilities=Capabilities(hosts=('@url',), secrets=('token',)),
    fields=(Field('url', 'URL', 'url', required=True, default=DEFAULT_URL, ui=True, help='Address of Sentry: https://sentry.io, or your self-hosted Sentry. Its API is read under /api/0.'),
            Field('organization', 'Organization slug', 'text', required=True, check=check_slug, help='The organization slug in your Sentry address, such as my-org.'),
            Field('token', 'Auth token', 'secret', required=True, help='An organization or internal-integration auth token with the read scopes project:read, event:read and project:releases.'),
            Field('projects', 'Projects', 'text', check=check_projects, help='Comma-separated project slugs. Empty reads every project the token can see.'),
            Field('environment', 'Environment', 'text', check=check_environment, help='Count only events of this environment, such as production. Empty counts all.'),
            Field('ca', 'CA certificate', 'pem', group='advanced', help='PEM certificate to trust instead of the system roots.'),
            Field('ca-pinned', 'Trust this certificate as it is', 'bool', default='false', show_if=('ca', '*'), group='advanced',
                  help="For a server whose own certificate fails the usual checks: paste the server's own certificate; with the switch on, only that exact certificate is accepted, even if it is expired, self-signed or names another host. A CA certificate does not work with the switch on.")),
    test=test,
    checks=(Check(CHECK, 'Sentry issues', 1800, 570, RAN, run, tool='sentry_issues'),),
    rules=(RuleSet('rules', 'Sentry issues', dict(RULES), RULE_HELP),),
    tools=(Tool('sentry_issues', tools.ISSUES_DESCRIPTION, tools.ISSUES_SCHEMA, tools.issues, per_run=tools.PER_RUN),
           Tool('sentry_issue', tools.ISSUE_DESCRIPTION, tools.ISSUE_SCHEMA, tools.issue, per_run=tools.PER_RUN),
           Tool('sentry_releases', tools.RELEASES_DESCRIPTION, tools.RELEASES_SCHEMA, tools.releases, per_run=tools.PER_RUN)),
    links=links,
    knowledge=(Knowledge('sentry', NAME, (Path(__file__).parent / 'sentry.md').read_text(encoding='utf-8'), slack=True),),
    setup=Setup(steps=(
        'In Sentry open Settings > Developer Settings > Custom Integrations (or Auth Tokens) and create an internal integration, or an organization auth token.',
        'Give it read access only: Project Read, Issue & Event Read and Release Read (the scopes project:read, event:read and project:releases). No write scope is needed.',
        'Copy the token at once (Sentry shows it once) and paste it into Auth token.',
        'Enter the organization slug (the part after /organizations/ in your Sentry address) and, for a self-hosted Sentry, its address in URL.',
        'In Projects list project slugs to read, or leave it empty for every project the token can see. Choose Test connection.',
    ), docs='https://docs.sentry.io/api/auth/', docs_label='Sentry: API authentication'),
)
