from pathlib import Path

from skopax.contract import Capabilities, CardType, Check, Context, Field, Knowledge, Plugin, ReadError, Setup, Sweep, TestResult, Tool
from skopax.kit import access, connection
from skopax.plugins.atlas import tools
from skopax.plugins.atlas.atlas import (API_HOSTS, CREDENTIAL, DEFAULT_REGION, NAME, PASS, PERMISSION, REGION_LABELS, REGIONS, SECTION, SIG, TIMEOUT, Atlas, AtlasError, client_for,
                                        clusters_problem, projects_of, projects_problem, sweep)

PER_RUN = 5
SLOW_RUNS = 3
TEST_CALL_S = 7
DOT = ' \u00b7 '
SECTION_HELP = {SECTION: 'when the Atlas alert check last ran, the projects and open alerts read, cards opened, alerts skipped and whether a project hit the cap'}
CARD_TYPES = (CardType(SIG, 'MongoDB Atlas alerts'),)


def client_of(ctx: Context, timeout: float | None = None) -> Atlas:
    return client_for(ctx.instance.config, ctx.http(), timeout or TIMEOUT, ctx.instance.name)


def problem_of(config) -> str | None:
    return projects_problem(config.get('projects') or '') or clusters_problem(config.get('clusters') or '')


def test(ctx: Context) -> TestResult:
    def ask() -> str:
        found = problem_of(ctx.instance.config)
        if found:
            raise ReadError(400, f'{NAME}: {found}')
        atlas = client_of(ctx, TEST_CALL_S)
        reached, lines, refused = 0, [], []
        for project in atlas.projects:
            try:
                answer = atlas.request('GET', f'/api/atlas/v2/groups/{project}/clusters', {'itemsPerPage': 100, 'pageNum': 1, 'includeCount': 'false'})
            except AtlasError as e:
                if e.limited:
                    raise ReadError(429, e.reason) from None
                if e.token:
                    raise ReadError(e.code or 401, f'{NAME} refused the service account (HTTP {e.code or 401}): check the client id, the client secret and the region {atlas.region}') from None
                if access.denied(e.code):
                    refused.append(access.text(NAME, f'project {project}', PERMISSION, CREDENTIAL, e.code))
                    continue
                if e.code == 404:
                    refused.append(f'{NAME} has no project {project} visible to the service account')
                    continue
                raise ReadError(502, e.reason) from None
            rows = answer.get('results') if isinstance(answer, dict) else None
            if not isinstance(rows, list):
                raise ReadError(502, f'{NAME} project {project}: the answer holds no list of clusters')
            reached += 1
            lines.append(f'{project}: {len(rows)} {"cluster" if len(rows) == 1 else "clusters"}')
        head = f'{reached} of {len(atlas.projects)} {"project" if len(atlas.projects) == 1 else "projects"} reachable'
        if refused:
            raise ReadError(403 if reached == 0 else 404, DOT.join([head, *lines, *refused]))
        return DOT.join([f'{NAME} {REGIONS[atlas.region]}', head, *lines])

    return connection.result(ask)


def run(ctx: Context) -> Sweep:
    info = ctx.instance
    return sweep(client_of(ctx), info.config, ctx.now, ctx.last_status(), info.name)


def atlas_clusters(ctx: Context, args: dict) -> object:
    return tools.atlas_clusters(client_of(ctx), ctx.instance.config, args, ctx.now)


def atlas_alerts(ctx: Context, args: dict) -> object:
    return tools.atlas_alerts(client_of(ctx), ctx.instance.config, args, ctx.now)


def atlas_slow_queries(ctx: Context, args: dict) -> object:
    return tools.atlas_slow_queries(client_of(ctx), ctx.instance.config, args, ctx.now)


def atlas_suggested_indexes(ctx: Context, args: dict) -> object:
    return tools.atlas_suggested_indexes(client_of(ctx), ctx.instance.config, args, ctx.now)


PLUGIN = Plugin(
    setup=Setup(
        steps=(
            'In Atlas open Organization Access Manager > Applications > Service Accounts and create a service account for Skopax. Copy the client id and the client secret '
            'at once, Atlas shows the secret only once.',
            'Add the service account to each project you want watched with the Project Read Only role and no other role. Slow query logs need the read-only Project Observability '
            'Viewer role besides; add it only if you want the atlas_slow_queries tool.',
            'If your organization limits the Administration API by IP address, add the address Skopax connects from to the service account access list.',
            'Paste the client id and the client secret here, choose the Region and list the Project IDs (Project Settings shows each), then press Test connection.',
        ),
        docs='https://www.mongodb.com/docs/atlas/api/service-accounts-overview/',
        docs_label='Atlas: service accounts for the Administration API',
    ),
    id=PASS, name=NAME, version='0.1.0', category='alerts',
    description='A card for each open MongoDB Atlas alert, and read tools for clusters, alerts and Performance Advisor slow queries and suggested indexes.',
    icon='icon.svg', author='Skopax', licence='AGPL-3.0-only', core='>=0.5,<0.10', edition='community', capabilities=Capabilities(hosts=API_HOSTS, secrets=('client-secret',)),
    fields=(Field('region', 'Region', 'choice', required=True, default=DEFAULT_REGION, choices=tuple(REGIONS), choice_labels=REGION_LABELS,
                  help='Atlas, or Atlas for Government if your organization is on cloud.mongodbgov.com. Skopax reads only the API of that host.'),
            Field('client-id', 'Client ID', 'text', required=True, help='The client id of an Atlas service account.'),
            Field('client-secret', 'Client secret', 'secret', required=True, help='The client secret of the service account. Give the service account the Project Read Only role only.'),
            Field('projects', 'Project IDs', 'text', required=True, check=projects_problem,
                  help='Comma-separated project ids, each 24 characters of 0-9 and a-f (at most 20). Only these projects are read.'),
            Field('clusters', 'Cluster names', 'text', default='', check=clusters_problem,
                  help='Comma-separated cluster names (at most 20). Only alerts of these clusters open cards, and the tools read only these clusters. Empty watches every cluster.')),
    test=test,
    checks=(Check(PASS, 'Open MongoDB Atlas alerts', 900, 195, (PASS,), run, tool='atlas_alerts', sections=(SECTION,), section_help=SECTION_HELP, background=True),),
    tools=(Tool('atlas_clusters', tools.CLUSTERS_DESCRIPTION, tools.CLUSTERS_SCHEMA, atlas_clusters, per_run=PER_RUN),
           Tool('atlas_alerts', tools.ALERTS_DESCRIPTION, tools.ALERTS_SCHEMA, atlas_alerts, per_run=PER_RUN),
           Tool('atlas_slow_queries', tools.SLOW_DESCRIPTION, tools.SLOW_SCHEMA, atlas_slow_queries, per_run=SLOW_RUNS),
           Tool('atlas_suggested_indexes', tools.INDEXES_DESCRIPTION, tools.INDEXES_SCHEMA, atlas_suggested_indexes, per_run=SLOW_RUNS)),
    card_types=CARD_TYPES,
    knowledge=(Knowledge('atlas', NAME, (Path(__file__).parent / 'atlas.md').read_text(encoding='utf-8'), slack=True),),
)
