from pathlib import Path

from skopax.contract import Capabilities, Check, Context, Field, InstanceInfo, Knowledge, Plugin, ReadError, Setup, Sweep, TestResult, Tool
from skopax.kit import access, connection
from skopax.plugins.datadog.datadog import (API_HOSTS, CREDENTIAL, TIMEOUT, DEFAULT_SITE, NAME, PART, PASS, PERMISSION, SECTION, SITE_LABELS, SITES, DatadogError, client_for, link_for,
                                            sweep, tags_problem)
from skopax.plugins.datadog.tools import (EVENTS_DESCRIPTION, EVENTS_SCHEMA, LOGS_DESCRIPTION, LOGS_SCHEMA, METRIC_DESCRIPTION, METRIC_SCHEMA, MONITOR_DESCRIPTION, MONITOR_SCHEMA,
                                          datadog_events as read_events, datadog_logs as read_logs, datadog_metric as read_metric, datadog_monitor as read_monitor)

PER_RUN = 5
LOG_RUNS = 3
TEST_CALL_S = 7
DOT = ' \u00b7 '
SECTION_HELP = {SECTION: 'when the Datadog monitor check last ran, the site, monitors read, cards opened, muted groups skipped and whether it hit the cap'}


def client_of(ctx: Context, timeout: float | None = None):
    return client_for(ctx.instance.config, ctx.http(), timeout or TIMEOUT, ctx.instance.name)


def test(ctx: Context) -> TestResult:
    def ask() -> str:
        dd = client_of(ctx, TEST_CALL_S)
        try:
            answer = dd.request('GET', '/api/v1/validate')
        except DatadogError as e:
            if e.limited:
                raise ReadError(429, e.reason) from None
            if access.denied(e.code):
                raise ReadError(e.code, f'Datadog refused the API key (HTTP {e.code}): check that it is valid and that it was made on the site {dd.site}') from None
            raise ReadError(502, e.reason) from None
        if isinstance(answer, dict) and answer.get('valid') is False:
            raise ReadError(403, f'Datadog says the API key is not valid: check it and the site {dd.site}')
        try:
            dd.request('GET', '/api/v1/monitor', {'page': 0, 'page_size': 1})
        except DatadogError as e:
            if e.limited:
                raise ReadError(429, e.reason) from None
            if access.denied(e.code):
                raise ReadError(e.code, access.text(NAME, PART, PERMISSION, CREDENTIAL, e.code, plural=True)) from None
            raise ReadError(502, e.reason) from None
        return f'{NAME} {dd.site}{DOT}keys valid{DOT}monitors readable'

    return connection.result(ask)


def run(ctx: Context) -> Sweep:
    info = ctx.instance
    return sweep(client_of(ctx), info.config, ctx.now, ctx.last_status(), info.name)


def datadog_monitor(ctx: Context, args: dict) -> object:
    return read_monitor(client_of(ctx), args, ctx.now)


def datadog_metric(ctx: Context, args: dict) -> object:
    return read_metric(client_of(ctx), args, ctx.now)


def datadog_logs(ctx: Context, args: dict) -> object:
    return read_logs(client_of(ctx), args, ctx.now)


def datadog_events(ctx: Context, args: dict) -> object:
    return read_events(client_of(ctx), args, ctx.now)


def links(card: dict, info: InstanceInfo) -> list[dict] | None:
    return link_for(card, info.config.get('site') or '')


PLUGIN = Plugin(
    setup=Setup(
        steps=(
            'In Datadog open Organization Settings > API Keys and make an API key for Skopax. Copy it into API key.',
            'Open Organization Settings > Application Keys and make an application key, ideally owned by a service account. Give it only the scopes monitors_read, '
            'timeseries_query, logs_read_data and events_read. Copy it into Application key.',
            'Choose the Site you sign in to Datadog on (for example datadoghq.eu for app.datadoghq.eu). The keys only work on the site where they were made.',
            'Optionally narrow the monitors with Monitor tags, then press Test connection.',
        ),
        docs='https://docs.datadoghq.com/account_management/api-app-keys/',
        docs_label='Datadog: API and application keys',
    ),
    id='datadog', name=NAME, version='0.1.0', category='alerts',
    description='A card for each Datadog monitor group in Alert or Warn, and read tools for monitors, metrics, logs and events.',
    icon='icon.svg', author='Skopax', licence='AGPL-3.0-only', core='>=0.5,<0.10', edition='community', capabilities=Capabilities(hosts=API_HOSTS, secrets=('api-key', 'app-key')),
    fields=(Field('site', 'Site', 'choice', required=True, default=DEFAULT_SITE, choices=tuple(SITES), choice_labels=SITE_LABELS,
                  help='The Datadog site your organization is on. Skopax reads only the API of that site.'),
            Field('api-key', 'API key', 'secret', required=True, help='A Datadog API key of your organization.'),
            Field('app-key', 'Application key', 'secret', required=True,
                  help='A Datadog application key with the scopes monitors_read, timeseries_query, logs_read_data and events_read.'),
            Field('monitor-tags', 'Monitor tags', 'text', default='', check=tags_problem,
                  help='Comma-separated monitor tags such as team:core (at most 10). Only monitors that carry all of them are watched. Empty watches every monitor.'),
            Field('no-data', 'Cards for monitors without data', 'bool', default='false',
                  help='On also opens a card for a monitor group in No Data. Off (the default) opens cards only for Alert and Warn.')),
    test=test,
    checks=(Check(PASS, 'Triggered Datadog monitors', 900, 165, (PASS,), run, tool='datadog_monitor', sections=(SECTION,), section_help=SECTION_HELP, background=True),),
    tools=(Tool('datadog_monitor', MONITOR_DESCRIPTION, MONITOR_SCHEMA, datadog_monitor, per_run=PER_RUN),
           Tool('datadog_metric', METRIC_DESCRIPTION, METRIC_SCHEMA, datadog_metric, per_run=PER_RUN),
           Tool('datadog_logs', LOGS_DESCRIPTION, LOGS_SCHEMA, datadog_logs, per_run=LOG_RUNS),
           Tool('datadog_events', EVENTS_DESCRIPTION, EVENTS_SCHEMA, datadog_events, per_run=PER_RUN)),
    links=links,
    knowledge=(Knowledge('datadog', NAME, (Path(__file__).parent / 'datadog.md').read_text(encoding='utf-8'), slack=True),),
)
