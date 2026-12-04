from pathlib import Path

from skopax.contract import Capabilities, Context, Field, InstanceInfo, Knowledge, OnCall, Plugin, ReadError, Refused, Setup, TestResult, Tool
from skopax.kit import access, connection
from skopax.plugins.pagerduty.client import (CREDENTIAL, ENTRIES_MAX, NAME, PERMISSION, PagerDuty, PagerDutyError, client_for, keys_of, paging_allowed, route_for, routing_key, target_of,
                                             targets_of, trigger_body)
from skopax.plugins.pagerduty.tools import INCIDENTS_DESCRIPTION, ONCALL_DESCRIPTION, PART, SERVICE_SCHEMA, incidents, oncall, refused

ID = 'pagerduty'
PER_RUN = 5
TEST_CHECKS = 10
DOT = ' \u00b7 '
PAGING_OFF = 'Paging is switched off on this PagerDuty instance'
NO_KEY = 'This service has no PagerDuty integration key'
KEY_REFUSED = 'PagerDuty did not accept the page: check the Events API integration key of this service'
RATE_LIMITED = 'PagerDuty is limiting pages from this integration; try again in a minute'
UNSURE = 'PagerDuty did not answer: the page may or may not have been sent. Look in PagerDuty first; pressing again is safe, since it joins the same incident'
FAILED = 'PagerDuty could not take the page'
FORM_HELP = 'name=value entries separated by commas'


def check_services(raw: str) -> str | None:
    found, bad = targets_of(raw)
    if len(found) + len(bad) > ENTRIES_MAX:
        return f'At most {ENTRIES_MAX} services'
    return f"Not a service=PagerDuty id entry: {', '.join(b[:40] for b in bad[:3])}. Write shop=PABC123, shop=service:PABC123 or shop=policy:PXYZ789" if bad else None


def check_default(raw: str) -> str | None:
    return None if not str(raw or '').strip() or target_of(raw) is not None else 'Write a PagerDuty id such as PABC123, service:PABC123 or policy:PXYZ789'


def check_keys(raw: str) -> str | None:
    found, bad = keys_of(raw)
    if len(found) + len(bad) > ENTRIES_MAX:
        return f'At most {ENTRIES_MAX} integration keys'
    return f'{len(bad)} of the entries are not service=integration key (a 20 to 64 character key of letters and digits)' if bad else None


def client_of(ctx: Context) -> PagerDuty:
    held = ctx.client()
    return held if isinstance(held, PagerDuty) else client_for(ctx.instance.config, ctx.http())


def build(info: InstanceInfo, transport) -> PagerDuty:
    return client_for(info.config, transport)


def test(ctx: Context) -> TestResult:
    def ask() -> str:
        config = ctx.instance.config
        pd = client_for(config, ctx.http())
        mapped, bad = targets_of(config.get('services'))
        default = target_of(config.get('default-service') or '')
        if not mapped and default is None:
            raise ReadError(400, 'Map at least one Skopax service in Service mapping, or set a default, so there is something to look up')
        try:
            total = pd.connect()
            checked = list(dict.fromkeys(list(mapped.values()) + ([default] if default else [])))[:TEST_CHECKS]
            missing = [t for t in checked if not pd.exists(t)]
        except PagerDutyError as e:
            found = access.tested(NAME, PART, e.code, PERMISSION, CREDENTIAL)
            if found:
                raise ReadError(e.code, found) from None
            if e.code == 401:
                raise ReadError(401, f'PagerDuty refused the {CREDENTIAL}: it is invalid or revoked') from None
            raise ReadError(502, e.reason) from None
        if missing:
            raise ReadError(404, f"PagerDuty found no {missing[0].kind} {missing[0].id}; check the id in Service mapping" + (f' (and {len(missing) - 1} more)' if len(missing) > 1 else ''))
        keys, _ = keys_of(config.get('integration-keys'))
        loose = sorted(k for k in keys if k not in mapped)
        paging = f"paging {'on' if paging_allowed(config) else 'off'} for {len(keys)} {'service' if len(keys) == 1 else 'services'}"
        notes = ([f'{len(bad)} mapping entries are not read'] if bad else []) + ([f'{len(loose)} integration keys name a service that is not mapped'] if loose else [])
        return DOT.join([NAME, f'{total} services visible' if total is not None else 'connected', f'{len(mapped)} mapped', paging] + notes)

    return connection.result(ask)


def lookup(ctx: Context, card) -> dict | None:
    config = ctx.instance.config
    service = str(card.get('svc') or '').strip()
    target = route_for(config, service)
    if target is None:
        return None
    try:
        found = client_of(ctx).on_call(target, ctx.now)
    except PagerDutyError as e:
        raise refused(e, PART) from None
    return {'service': service, 'names': list(found.names), 'until': found.until, 'pageable': paging_allowed(config) and routing_key(config, service) is not None}


def trigger_refusal(e: PagerDutyError) -> str:
    if e.code is None:
        return UNSURE
    if e.code == 429:
        return RATE_LIMITED
    if e.code in (400, 401, 403):
        return KEY_REFUSED
    return FAILED


def page(ctx: Context, card, request) -> dict:
    config = ctx.instance.config
    service = str(card.get('svc') or '').strip()
    if not paging_allowed(config):
        raise Refused(PAGING_OFF)
    key = routing_key(config, service)
    if key is None:
        raise Refused(NO_KEY)
    pd = client_of(ctx)
    try:
        pd.trigger(key, trigger_body(card, str(request.get('link') or '')))
    except PagerDutyError as e:
        raise Refused(trigger_refusal(e)) from None
    return {'ok': True}


def pagerduty_oncall(ctx: Context, args: dict) -> object:
    return oncall(client_of(ctx), ctx.instance.config, args, ctx.now)


def pagerduty_incidents(ctx: Context, args: dict) -> object:
    return incidents(client_of(ctx), ctx.instance.config, args)


PLUGIN = Plugin(
    setup=Setup(
        steps=(
            'In PagerDuty open Integrations > API Access Keys > Create New API Key. Name it Skopax, tick Read-only API Key and choose Create Key. Copy the key at once: PagerDuty shows it once.',
            'Paste the key into REST API key. Pick Region EU only when your PagerDuty address is eu.pagerduty.com.',
            'In Service mapping write which Skopax service goes to which PagerDuty service or escalation policy, such as shop=PABC123, checkout=policy:PXYZ789. The id is the last part of the address of that service or policy in PagerDuty.',
            'To let people page from a card, open the PagerDuty service > Integrations > Add an integration > Events API v2, and copy its Integration Key. Paste it into Events API integration keys as shop=<key>, one entry per mapped service, then tick Allow paging from cards.',
            'Choose Test connection. It reads PagerDuty and checks the ids; it never sends a page.',
        ),
        docs='https://docs.pagerduty.com/account-admin/api-access-keys', docs_label='PagerDuty: API access keys',
    ),
    id=ID, name=NAME, version='0.1.0', category='alerts', description='Shows who is on call for the service of a card and lets an operator page them from the card, after a confirm.', icon='icon.svg',
    author='Skopax', licence='AGPL-3.0-only', core='>=0.5,<0.10', edition='community',
    capabilities=Capabilities(hosts=('api.pagerduty.com', 'events.pagerduty.com', 'api.eu.pagerduty.com', 'events.eu.pagerduty.com'), secrets=('api-key', 'integration-keys')),
    client=build,
    fields=(Field('region', 'Region', 'choice', default='us', choices=('us', 'eu'), choice_labels={'us': 'US (pagerduty.com)', 'eu': 'EU (eu.pagerduty.com)'},
                  help='The PagerDuty service region of your account.'),
            Field('api-key', 'REST API key', 'secret', required=True, help='A read-only PagerDuty REST API key. It reads who is on call and the open incidents; it cannot page anyone.'),
            Field('services', 'Service mapping', 'text', check=check_services,
                  help='Comma-separated entries: the Skopax service of a card (its name on the card) = a PagerDuty service id, or policy:<escalation policy id>. Example: shop=PABC123, checkout=policy:PXYZ789.'),
            Field('default-service', 'Default for other cards', 'text', check=check_default,
                  help='Optional: the PagerDuty service id, or policy:<id>, to read the on-call from for a card whose service is not in Service mapping. A default never allows paging.'),
            Field('integration-keys', 'Events API integration keys', 'secret', check=check_keys,
                  help='Optional, to page from cards: comma-separated service=Events API v2 integration key entries, one per mapped service. Without a key for its service, a card offers no paging.'),
            Field('allow-paging', 'Allow paging from cards', 'bool', default='false',
                  help='Off by default. While off, no card offers Page on-call, whatever keys are set. When on, an operator or admin can page the on-call of a card whose service has a key, after a confirm.')),
    test=test,
    tools=(Tool('pagerduty_oncall', ONCALL_DESCRIPTION, SERVICE_SCHEMA, pagerduty_oncall, per_run=PER_RUN),
           Tool('pagerduty_incidents', INCIDENTS_DESCRIPTION, SERVICE_SCHEMA, pagerduty_incidents, per_run=PER_RUN)),
    on_call=OnCall(lookup, page),
    knowledge=(Knowledge('pagerduty', NAME, (Path(__file__).parent / 'pagerduty.md').read_text(encoding='utf-8'), slack=True),),
)
