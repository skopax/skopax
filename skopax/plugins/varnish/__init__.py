from pathlib import Path

from skopax.contract import CardType, Check, Context, Field, Knowledge, Peer, Plugin, ReadError, RuleSet, SourceDown, TestResult, Setup
from skopax.kit import connection
from skopax.kit.elastic import REJECTED, TEST_TIMEOUT, Budget, ElasticError, client_for, indices_of, native, no_read, refusal
from skopax.plugins.varnish import checks, metrics
from skopax.plugins.varnish.checks import CACHE_HELP, HELP, NEED_SOURCE, RULES, SECTION_HELP, links, listed, needed, number, probe_query, target_of, tolerant
from skopax.plugins.varnish.metrics import CHECK as HEALTH, HEALTH_RULE_HELP, HEALTH_RULES, HEALTH_SECTION_HELP

ID = 'varnish'
HEALTH_PERIOD, HEALTH_OFFSET = 300, 135
CARD_TYPES = (CardType('varnish-down', 'Varnish down'), CardType('varnish-backend', 'Varnish backends'), CardType('varnish-backend-fail', 'Varnish backend failures'),
              CardType('varnish-sessions', 'Varnish sessions lost'), CardType('varnish-threads', 'Varnish worker threads'), CardType('varnish-lru', 'Varnish evictions'))


def logs_summary(ctx: Context, peer: Peer) -> str:
    target = target_of(ctx.instance.config, peer.info.config)
    budget = Budget(TEST_TIMEOUT)
    client = client_for(peer.info, peer.http())
    try:
        rows, without = tolerant(client, lambda gone: probe_query(target.index, gone), lambda: budget.left(TEST_TIMEOUT))
    except ElasticError as e:
        if e.status != 401 and refusal(client, e, indices_of(target.index), budget):
            raise SourceDown(no_read(target.index, 'Varnish checks read')) from None
        if e.missing:
            raise SourceDown(f'No index matches {target.index}.') from None
        if needed(e.unknown):
            raise ReadError(400, f'{target.index} lacks {listed(needed(e.unknown))}, which the Varnish checks need.') from None
        if not e.status or e.status in REJECTED:
            raise native(e)
        raise ReadError(e.status, e.text) from None
    first = rows[0] if rows and isinstance(rows[0], dict) else {}
    req, hits = int(number(first.get('req'))), number(first.get('hits'))
    cached = f', {round(100 * hits / req)} % from cache' if req else ''
    them = 'it' if len(without) == 1 else 'them'
    note = f'; the logs have no {listed(without)}, so the hints that need {them} are left out' if without else ''
    return f'Varnish: {req:,} GET requests in the last hour in {target.index} through Elasticsearch {peer.info.name}{cached}{note}'


def test(ctx: Context) -> TestResult:
    def ask() -> str:
        logs, series = ctx.peer('elasticsearch'), ctx.peer('prometheus')
        if logs is None and series is None:
            raise SourceDown(NEED_SOURCE)
        said = []
        if logs is not None:
            said.append(logs_summary(ctx, logs))
        if series is not None:
            said.append(metrics.probe(series, metrics.selector_of(ctx.instance.config), logs is None))
        return '; '.join(said)

    return connection.result(ask)


def run_varnish(ctx: Context):
    return checks.run_varnish(ctx, metrics.metrics_ratio)


def run_cache(ctx: Context):
    return checks.run_cache(ctx, metrics.no_logs)


PLUGIN = Plugin(
    setup=Setup(
        steps=(
            'No credential of its own: Varnish reads through other instances. Add the Elasticsearch instance that holds the Varnish logs, a Prometheus instance that scrapes the Varnish exporter, or both, then pick them in Elasticsearch and Prometheus. At least one is needed.',
            "Logs: the API key needs read on the Varnish index. Set Index if the logs are not in that instance's log index. The log lines need the fields varnish.method, varnish.cache_status and varnish.path (keyword); Test connection names any that are missing.",
            'Metrics: Prometheus must scrape prometheus_varnish_exporter (varnish_up, varnish_backend_up and the varnish_main_* counters). Set Selector, for example job="varnish", to keep to the targets of this Varnish. Test connection names any metric that is missing.',
            'With both set, the logs decide the hit ratio and the cache candidates; the metrics add the exporter health check. Cache candidates always need the logs.',
        ),
        docs='https://github.com/jonnenauha/prometheus_varnish_exporter',
        docs_label='Varnish exporter for Prometheus',
    ),
    id=ID, name='Varnish', version='0.1.0', category='web',
    description='Varnish cache hit ratio against the day and the week before, health of the Varnish exporter metrics, and a daily list of the paths that miss the cache most, read from Varnish logs in Elasticsearch, from a Prometheus that scrapes the Varnish exporter, or both.',
    icon='icon.svg', author='Skopax', licence='AGPL-3.0-only', core='>=0.1,<0.10', edition='community',
    uses=('elasticsearch', 'prometheus'),
    fields=(Field('elasticsearch', 'Elasticsearch', 'instance', choices=('elasticsearch',),
                  help='The Elasticsearch instance that holds the Varnish logs. Set this, Prometheus, or both; with both, the logs decide the hit ratio.'),
            Field('prometheus', 'Prometheus', 'instance', choices=('prometheus',),
                  help='The Prometheus instance that scrapes the Varnish exporter (prometheus_varnish_exporter). Set this, Elasticsearch, or both.'),
            Field('index', 'Index', 'text', help='Index pattern of the Varnish logs. Empty means the log index of that Elasticsearch instance.'),
            Field('selector', 'Selector', 'text', check=metrics.selector_problem,
                  help='Optional label matchers that every metrics query adds, such as job="varnish", to keep to the exporter targets of this Varnish. Empty reads every Varnish exporter.'),
            Field('namespace', 'Namespace', 'text', help='Namespace shown on the Varnish cards. Empty means none.'),
            Field('service', 'Service', 'text', default='varnish', help='Service shown on the Varnish cards.'),
            Field('personal-paths', 'Personal paths', 'regex', help='Pattern of the paths of personal pages, such as sign-in or checkout flows. Their misses are expected, and the cache candidates say so.')),
    test=test,
    checks=(Check('varnish', 'Varnish hit ratio', 900, 720, ('varnish',), run_varnish, tool='esql', sections=('varnish',), section_help=SECTION_HELP),
            Check('varnish-cache', 'Varnish cache candidates', 86400, 25200, ('varnish-cache',), run_cache, tool='esql', sections=('varnishCache',), section_help=CACHE_HELP),
            Check(HEALTH, 'Varnish exporter health', HEALTH_PERIOD, HEALTH_OFFSET, (HEALTH,), metrics.health, tool='promql', sections=(metrics.SECTION,), section_help=HEALTH_SECTION_HELP, background=True)),
    rules=(RuleSet('rules', 'Varnish', dict(RULES), HELP), RuleSet('health', 'Varnish health', dict(HEALTH_RULES), HEALTH_RULE_HELP)),
    links=links,
    card_types=CARD_TYPES,
    knowledge=(Knowledge('varnish', 'Varnish logs and metrics', (Path(__file__).parent / 'varnish.md').read_text(encoding='utf-8')),),
)
