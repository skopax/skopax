import json
import re
from collections.abc import Mapping

from skopax.contract import Context, HttpError, PassResult, Peer, ReadError, Sweep, anomaly, iso
from skopax.kit import access
from skopax.kit.promql import Late, Prometheus, PrometheusError, bounded, client_for, credential, graph, instant, ui_of
from skopax.plugins.varnish import checks

NAME = 'Varnish'
PART = 'metrics'
BUDGET_S = 120
WINDOW = '30m'
HOUR = '1h'
OFFSETS = (('now', 0), ('d1', 1), ('d7', 7))
HIT, MISS, HITPASS = 'varnish_main_cache_hit', 'varnish_main_cache_miss', 'varnish_main_cache_hitpass'
COUNTERS = (HIT, MISS, HITPASS)
SESSIONS = 'varnish_main_sessions'
SESSION_TYPES = 'type=~"drop|dropped|fail"'
SESSION_WORDS = {'drop': 'dropped', 'dropped': 'dropped', 'fail': 'failed'}
FAILED, LIMITED = 'varnish_main_threads_failed', 'varnish_main_threads_limited'
NEEDED = ('varnish_up', 'varnish_backend_up', HIT, MISS, 'varnish_main_backend_fail', SESSIONS, FAILED, LIMITED, 'varnish_main_n_lru_nuked')
RATIO_NEEDED = (HIT, MISS)
HEALTH_RULES = {'backend_fail': 10, 'sessions': 1, 'threads': 1, 'lru_nuked': 30}
HEALTH_RULE_HELP = {'backend_fail': 'Warning when Varnish failed at least this many backend connections a minute, on average over the last 30 minutes.',
                    'sessions': 'Warning when Varnish dropped or failed at least this many client sessions a minute, on average over the last 30 minutes.',
                    'threads': 'Warning when Varnish failed to start or was limited from starting at least this many worker threads a minute, on average over the last 30 minutes.',
                    'lru_nuked': 'Warning when Varnish evicted at least this many live objects a minute to make room (LRU nuked), on average over the last 30 minutes.'}
HEALTH_SECTION_HELP = {'varnishHealth': 'one row per Varnish server the exporter reports (up, backends, backend failures, sessions, threads, evictions) and one summary row'}
PARTS = ('up', 'backend', 'backend-fail', 'sessions', 'threads', 'lru')
CHECK = 'varnish-health'
SECTION = 'varnishHealth'
NEED_LOGS = f'{checks.QUIET}: needs an Elasticsearch instance with the Varnish logs'
NO_EXPORTER = 'point it at the Varnish exporter (prometheus_varnish_exporter).'
GRAPH = 'Prometheus graph'
SHOWN = 5
MATCHER = r' *[a-zA-Z_][a-zA-Z0-9_]* *(?:=~|!~|!=|=) *"(?:[^"\\\n]|\\.)*" *'
SELECTOR = re.compile(f'{MATCHER}(?:,{MATCHER})*')
LABEL_OF = re.compile(r' *([a-zA-Z_][a-zA-Z0-9_]*) *(?:=~|!~|!=|=) *"(?:[^"\\\n]|\\.)*" *')
SELECTOR_MAX = 300
BAD_SELECTOR = 'the selector must be empty or label matchers such as job="varnish"'


def selector_problem(value: str) -> str | None:
    value = (value or '').strip()
    if not value:
        return None
    if len(value) > SELECTOR_MAX or not SELECTOR.fullmatch(value) or not value.isprintable():
        return BAD_SELECTOR
    return BAD_SELECTOR if any(m.group(1).startswith('__') for m in LABEL_OF.finditer(value)) else None


def selector_of(config: Mapping[str, str]) -> str:
    return str(config.get('selector') or '').strip()


def braces(*parts: str) -> str:
    joined = ','.join(p for p in parts if p)
    return f'{{{joined}}}' if joined else ''


def counter(metric: str, sel: str) -> str:
    return f'sum(increase({metric}{braces(sel)}[{HOUR}]))'


READ_WITH = ' Read the counters with promql, not esql: there are no Varnish logs here.'


def ratio_expr(sel: str) -> str:
    return f'100 * {counter(HIT, sel)} / ({counter(HIT, sel)} + {counter(MISS, sel)} + ({counter(HITPASS, sel)} or vector(0)))'


def rate(metric: str, sel: str, by: str = 'job, instance', extra: str = '') -> str:
    return f'sum by ({by}) (rate({metric}{braces(sel, extra)}[{WINDOW}])) * 60'


def health_queries(sel: str) -> dict[str, str]:
    s = braces(sel)
    return {'up': f'max by (job, instance) (varnish_up{s})',
            'scraped': f'max by (job, instance) (up{s}) and on (job, instance) max by (job, instance) (max_over_time(varnish_up{s}[1d]))',
            'backend': f'max by (job, instance, backend) (varnish_backend_up{s})',
            'ever': f'max by (job, instance, backend) (max_over_time(varnish_backend_up{s}[7d]))',
            'fail': rate('varnish_main_backend_fail', sel),
            'sessions': rate(SESSIONS, sel, 'job, instance, type', SESSION_TYPES),
            'failed': rate(FAILED, sel),
            'limited': rate(LIMITED, sel),
            'lru': rate('varnish_main_n_lru_nuked', sel)}


def never_query(sel: str) -> str:
    return f'count(max by (job, instance, backend) (max_over_time(varnish_backend_up{braces(sel)}[7d])) < 1)'


def names_query(sel: str) -> str:
    return f'count by (__name__) ({{__name__=~"{"|".join(NEEDED)}"{"," + sel if sel else ""}}})'


def target_of(config: Mapping[str, str]) -> checks.Target:
    return checks.Target('', str(config.get('namespace') or '').strip() or '-', str(config.get('service') or '').strip() or 'varnish', None, {})


def refused(check: str, e: PrometheusError, config: Mapping[str, str]) -> Sweep:
    found = access.card(check, NAME, PART, status=e.code, credential=credential(config), name=PART)
    return Sweep(PassResult(check, True, access.status('ok', [PART]), [found], {}, (access.ran_key(check, PART),)))


def guarded(check: str, peer: Peer, read) -> Sweep:
    try:
        return read(client_for(peer.info, bounded(peer.http(), BUDGET_S)))
    except Late:
        return Sweep(PassResult(check, False, 'error: timed out'))
    except PrometheusError as e:
        if access.denied(e.code):
            return refused(check, e, peer.info.config)
        return Sweep(PassResult(check, False, f'error: {e.reason}'))


def window_rows(client: Prometheus, now: float, sel: str) -> dict[str, dict]:
    out = {}
    for w, days in OFFSETS:
        got = {m: client.vec(counter(m, sel), now - days * 86400) for m in COUNTERS}
        if not got[HIT] or not got[MISS]:
            continue
        hits = sum(v for _, v in got[HIT])
        out[w] = {'w': w, 'req': hits + sum(v for _, v in got[MISS]) + sum(v for _, v in got[HITPASS]), 'hits': hits}
    return out


def quiet_ratio(section: list[dict] | None = None, status: str = checks.QUIET) -> Sweep:
    return Sweep(PassResult('varnish', True, status, [], {}, ('varnish:no-data',) + checks.ran('varnish')[1:] + (access.ran_key('varnish', PART),)), sections={'varnish': section or []})


def run_ratio(peer: Peer, now: float, rules: Mapping[str, float], target: checks.Target, sel: str) -> Sweep:
    def read(client: Prometheus) -> Sweep:
        rows = window_rows(client, now, sel)
        if not rows:
            return quiet_ratio()
        card, section = checks.evaluate_ratio(rows, rules, target, 'requests')
        summary = [{'part': 'summary', 'at': iso(now), **section}]
        if section['hitPct'] is None:
            return quiet_ratio(summary, f'{checks.QUIET} for the last hour')
        found = []
        if card:
            card['what'] += READ_WITH
            link = graph(ratio_expr(sel), ui_of(peer.info.config))
            if link:
                card['urls'] = [{'label': GRAPH, 'url': link}]
            found.append(card)
        return Sweep(PassResult('varnish', True, 'ok', found, {}, checks.ran('varnish') + (access.ran_key('varnish', PART),)), sections={'varnish': summary})

    return guarded('varnish', peer, read)


def quiet_health(ran: tuple[str, ...] = (f'{CHECK}:no-data',)) -> Sweep:
    return Sweep(PassResult(CHECK, True, checks.QUIET, [], {}, ran), sections={SECTION: []})


def keyed(*parts: list[tuple[dict, float]]) -> dict[tuple[str, str], str]:
    pairs = sorted({(m.get('job') or '', m.get('instance') or '') for rows in parts for m, _ in rows})
    seen: dict[str, int] = {}
    for _, instance in pairs:
        seen[instance] = seen.get(instance, 0) + 1
    return {(job, instance): instance if seen[instance] == 1 or not job else f'{job}/{instance}' for job, instance in pairs}


def by_server(rows: list[tuple[dict, float]]) -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    for m, v in rows:
        k = (m.get('job') or '', m.get('instance') or '')
        out[k] = out.get(k, 0.0) + v
    return out


def named(items: list[str]) -> str:
    items = sorted(items)
    more = f' and {len(items) - SHOWN} more' if len(items) > SHOWN else ''
    return ', '.join(items[:SHOWN]) + more


def pick(sig: str, part: str, target: checks.Target, ident: str, sev: str, now: float, label: str, what: str, expr: str, ui: str) -> dict:
    card = anomaly('varnish', sig, target.ns, target.svc, ident, sev, now, None, None, '', label, what, short=f'{sev.upper()} {label}: {ident}')
    card['ranKey'] = f'{CHECK}:{part}'
    link = graph(expr, ui)
    if link:
        card['urls'] = [{'label': GRAPH, 'url': link}]
    return card


def at_of(instance: str) -> str:
    return f'instance={json.dumps(instance)}'


def down_card(state: str, job: str, instance: str, ident: str, target: checks.Target, sel: str, ui: str) -> dict:
    who = f'{instance} (job {job})' if job else instance
    if state == 'down':
        label = 'Varnish not up'
        what = (f'The Varnish exporter at {who} reports varnish_up 0: it could not read Varnish with varnishstat, so Varnish is most likely not running, or not reachable by the exporter. '
                'Nothing is served from that cache until it is back; check the varnishd process on that server.')
        sev = 'crit'
    elif state == 'exporter':
        label = 'Varnish exporter down'
        what = (f'Prometheus cannot scrape the Varnish exporter at {who}: its up series is 0. Varnish itself may be fine, but its numbers are not read, '
                'so the other Varnish signals of that server cannot open or clear until the exporter answers again.')
        sev = 'warn'
    else:
        label = 'Varnish exporter silent'
        what = (f'Prometheus scrapes the target at {who} but it reports no varnish_up series: it is not the Varnish exporter (prometheus_varnish_exporter), '
                'or the exporter was stopped and restarted without it. The other Varnish signals of that server are not read.')
        sev = 'warn'
    return pick('varnish-down', 'up', target, ident, sev, 0.0, label, what, f'varnish_up{braces(sel, at_of(instance))}', ui)


def grouped(rows: list[tuple[dict, float]], label: str) -> dict[tuple[str, str], dict[str, float]]:
    out: dict[tuple[str, str], dict[str, float]] = {}
    for m, v in rows:
        out.setdefault((m.get('job') or '', m.get('instance') or ''), {})[m.get(label) or '-'] = v
    return out


def judge(data: dict[str, list[tuple[dict, float]]], now: float, rules: Mapping[str, float], target: checks.Target, sel: str, ui: str, source: str,
          named_by: Mapping[str, frozenset[str]] | None = None) -> tuple[list[dict], list[dict], list[str]]:
    ups, scraped = by_server(data['up']), by_server(data['scraped'])
    ids = keyed(*data.values())
    found: list[dict] = []
    rows: dict[tuple[str, str], dict] = {}
    known = set(ups) | set(scraped)
    read = [part for part, have in (('up', data['up'] + data['scraped']), ('backend', data['backend']), ('backend-fail', data['fail']), ('sessions', data['sessions']),
                                    ('threads', data['failed'] + data['limited']), ('lru', data['lru']))
            if have and known and known <= {(m.get('job') or '', m.get('instance') or '') for m, _ in have}]

    def row(key: tuple[str, str]) -> dict:
        return rows.setdefault(key, {'part': 'server', 'job': key[0], 'instance': key[1], 'up': None, 'state': 'unknown', 'source': source})

    for key, ident in ids.items():
        if key in ups:
            state = 'ok' if ups[key] >= 1 else 'down'
        elif key in scraped:
            state = 'exporter' if scraped[key] < 1 else 'silent'
        else:
            continue
        row(key).update(up=int(ups[key] >= 1) if key in ups else None, state=state)
        if state != 'ok':
            found.append(down_card(state, key[0], key[1], ident, target, sel, ui))
    ever = grouped(data['ever'], 'backend')
    for key, group in grouped(data['backend'], 'backend').items():
        on_card = (named_by or {}).get(ids[key], frozenset())
        watched = {b: v for b, v in group.items() if b in on_card or (ever.get(key) or {}).get(b, 0) >= 1}
        sick = [b for b, v in watched.items() if v < 1]
        row(key).update(backends=len(watched), sick=len(sick))
        if sick:
            what = (f'{key[1]}: {len(sick)} of {len(watched)} backends are sick as per their latest health probe ({named(sick)}). '
                    'Varnish answers from stale objects (grace) where it has them and with 503 where it has not, so a sick backend costs users pages. Check the backend and its probe.')
            found.append({**pick('varnish-backend', 'backend', target, ids[key], 'crit' if len(sick) == len(watched) else 'high', float(len(sick)), 'Varnish backend sick', what,
                              f'varnish_backend_up{braces(sel, at_of(key[1]))}', ui), 'sickBackends': sorted(sick)})
    fails, lrus = by_server(data['fail']), by_server(data['lru'])
    kinds = grouped(data['sessions'], 'type')
    held = {}
    for name in ('failed', 'limited'):
        for key, group in grouped(data[name], 'job').items():
            held.setdefault(key, {})[name] = sum(group.values())
    for key in sorted(set(fails) | set(lrus) | set(kinds) | set(held)):
        ident, instance = ids[key], key[1]
        at = at_of(instance)
        fail, lru, lost, trouble = fails.get(key), lrus.get(key), sum((kinds.get(key) or {}).values()), sum((held.get(key) or {}).values())
        row(key).update({k: round(v, 2) for k, v in (('backendFail', fail), ('sessions', lost if key in kinds else None), ('threads', trouble if key in held else None),
                                                      ('lru', lru)) if v is not None})
        if fail is not None and fail >= rules['backend_fail']:
            found.append(pick('varnish-backend-fail', 'backend-fail', target, ident, 'high', round(fail, 2), 'Varnish backend failures',
                              f'{instance}: Varnish failed {fail:g} backend connections a minute on average over the last 30 min (the rule is {rules["backend_fail"]:g}). '
                              'Each failed connection is a request that gets an error or a stale object. Check that the backends answer and that their limits are not reached.',
                              rate('varnish_main_backend_fail', sel, 'job, instance', at), ui))
        if key in kinds and lost >= rules['sessions']:
            parts = ', '.join(f'{SESSION_WORDS.get(t, t)} {v:g}' for t, v in sorted(kinds[key].items()) if v > 0)
            found.append(pick('varnish-sessions', 'sessions', target, ident, 'high', round(lost, 2), 'Varnish sessions lost',
                              f'{instance}: Varnish lost {lost:g} client sessions a minute on average over the last 30 min ({parts}; the rule is {rules["sessions"]:g}). '
                              'A dropped or failed session is a client that got no answer: the worker thread pool or the connection limits are exhausted.',
                              rate(SESSIONS, sel, 'job, instance, type', f'{SESSION_TYPES},{at}'), ui))
        if key in held and trouble >= rules['threads']:
            found.append(pick('varnish-threads', 'threads', target, ident, 'warn', round(trouble, 2), 'Varnish worker threads',
                              f'{instance}: Varnish could not start worker threads: failed {held[key].get("failed", 0):g} and limited {held[key].get("limited", 0):g} a minute '
                              f'on average over the last 30 min (the rule is {rules["threads"]:g}). Raise thread_pool_max or the limits of the system.',
                              f'{rate(FAILED, sel, "job, instance", at)} + {rate(LIMITED, sel, "job, instance", at)}', ui))
        if lru is not None and lru >= rules['lru_nuked']:
            found.append(pick('varnish-lru', 'lru', target, ident, 'warn', round(lru, 2), 'Varnish evictions',
                              f'{instance}: Varnish evicted {lru:g} live objects a minute to make room (LRU nuked) on average over the last 30 min (the rule is {rules["lru_nuked"]:g}). '
                              'Its cache storage is full of objects that have not expired, so the hit ratio falls with it. Give the cache more memory or cache less.',
                              rate('varnish_main_n_lru_nuked', sel, 'job, instance', at), ui))
    return found, list(rows.values()), read


def run_health(peer: Peer, now: float, rules: Mapping[str, float], target: checks.Target, sel: str, held: Mapping[str, frozenset[str]] | None = None) -> Sweep:
    ui = ui_of(peer.info.config)

    def read(client: Prometheus) -> Sweep:
        data = {part: client.vec(expr, now) for part, expr in health_queries(sel).items()}
        found, rows, parts = judge(data, now, rules, target, sel, ui, peer.info.name, held)
        ok = access.ran_key(CHECK, PART)
        if not parts:
            return quiet_health((f'{CHECK}:no-data', ok))
        servers = sorted(rows, key=lambda r: (r['instance'], r['job']))
        head = {'part': 'summary', 'at': iso(now), 'source': peer.info.name, 'servers': len(servers), 'ui': ui}
        return Sweep(PassResult(CHECK, True, 'ok', found, {}, tuple(f'{CHECK}:{p}' for p in parts) + (ok,)), sections={SECTION: servers + [head]})

    return guarded(CHECK, peer, read)


def probe(peer: Peer, sel: str, alone: bool) -> str:
    name = peer.info.name
    bad = selector_problem(sel)
    if bad:
        raise ReadError(400, bad)
    try:
        present = {str((r.get('metric') or {}).get('__name__')): int(float(r['value'][1])) for r in instant(peer, names_query(sel)) if isinstance(r.get('value'), list)}
        servers = present.get('varnish_up', 0)
        if not servers:
            raise ReadError(400, f'Prometheus {name} holds no varnish_up series: {NO_EXPORTER}')
        lacking = tuple(m for m in RATIO_NEEDED if m not in present)
        if alone and lacking:
            raise ReadError(400, f'Prometheus {name} lacks {", ".join(lacking)}, which the Varnish hit ratio needs.')
        text = f'Varnish: {servers} server{"" if servers == 1 else "s"} reported by the exporter through Prometheus {name}'
        if not lacking:
            sums = {m: sum(float(r['value'][1]) for r in instant(peer, counter(m, sel)) if isinstance(r.get('value'), list)) for m in COUNTERS}
            req = int(sums[HIT] + sums[MISS] + sums[HITPASS])
            text += f', {req:,} requests in the last hour' + (f', {round(100 * sums[HIT] / req)} % from cache' if req else '')
        gone = tuple(m for m in NEEDED if m not in present and m not in RATIO_NEEDED)
        if 'varnish_backend_up' in present:
            never = sum(float(r['value'][1]) for r in instant(peer, never_query(sel)) if isinstance(r.get('value'), list))
            if never:
                text += f'; {int(never)} backend{" has" if int(never) == 1 else "s have"} never been up, probably no health probe; {"it is" if int(never) == 1 else "they are"} not watched'
        if gone:
            them = 'it' if len(gone) == 1 else 'them'
            text += f'; the exporter lacks {", ".join(gone)}, so the health signals that need {them} are left out'
        return text
    except HttpError as e:
        said = access.tested(NAME, PART, e.code, credential=credential(peer.info.config))
        if said:
            raise ReadError(e.code, said) from None
        raise


def lacking_source(check: str) -> Sweep:
    return Sweep(PassResult(check, False, f'error: {checks.NEED_SOURCE}'))


def metrics_ratio(ctx: Context) -> Sweep:
    bad = selector_problem(selector_of(ctx.instance.config))
    if bad:
        return Sweep(PassResult('varnish', False, f'error: {bad}'))
    peer = ctx.peer('prometheus')
    if peer is None:
        return lacking_source('varnish')
    return run_ratio(peer, ctx.now, ctx.rules('rules'), target_of(ctx.instance.config), selector_of(ctx.instance.config))


def no_logs(ctx: Context) -> Sweep:
    if not ctx.instance.config.get('prometheus'):
        return lacking_source('varnish-cache')
    return Sweep(PassResult('varnish-cache', True, NEED_LOGS, [], {}, ('varnish-cache:no-data',)), sections={'varnishCache': []})


def health(ctx: Context) -> Sweep:
    bad = selector_problem(selector_of(ctx.instance.config)) if ctx.instance.config.get('prometheus') else None
    if bad:
        return Sweep(PassResult(CHECK, False, f'error: {bad}'))
    peer = ctx.peer('prometheus')
    if peer is None:
        return quiet_health() if ctx.instance.config.get('elasticsearch') else lacking_source(CHECK)
    held = {str(c.get('sub')): frozenset(n for n in c.get('sickBackends') or [] if isinstance(n, str)) for c in ctx.open_cards()
            if c.get('sig') == 'varnish-backend' and isinstance(c.get('sickBackends') or [], list)}
    return run_health(peer, ctx.now, {**HEALTH_RULES, **ctx.rules('health')}, target_of(ctx.instance.config), selector_of(ctx.instance.config), held)
