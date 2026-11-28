from collections.abc import Mapping

from skopax import clock
from skopax.contract import anomaly, iso
from skopax.kit.text import cut, duration
from skopax.plugins.railway.api import BROKEN, HEALTHY, ID, PENDING, PRODUCTION, Target, deploy_url, when_of

CHECK = 'railway'
SRC = 'railway'
SIG_FAILED = 'railway-failed'
SIG_CRASHED = 'railway-crashed'
MESSAGE_LIMIT = 200
ROW_LIMIT = 10
LINK_LABEL = 'Railway deploy'
STALE_S = 7 * 86400
CALM = 'ok'
HOLD = 'pending'


def verdict(deploys: list[dict]) -> tuple[str, dict] | None:
    for d in deploys:
        status = d['status']
        if status in BROKEN:
            return status, d
        if status in HEALTHY:
            return CALM, d
        if status in PENDING:
            return HOLD, d
    return None


def at(t: float) -> str:
    return f'{clock.hm(t)} {clock.label(t)}'


def severity(env: str, age: float = 0.0) -> str:
    return 'high' if env.strip().lower() == PRODUCTION and age <= STALE_S else 'warn'


def card(t: Target, status: str, d: dict, now: float) -> dict:
    sig = SIG_FAILED if status == 'FAILED' else SIG_CRASHED
    link = deploy_url(t.project_id, t.service_id, t.env_id, d['id'])
    parts = [f'Railway deploy {status}: project {t.project}, environment {t.env}, service {t.service}', f'status {status} since {at(d["at"])} ({duration(now - d["at"])} ago)']
    if d.get('sha') or d.get('message'):
        parts.append('commit ' + ' '.join(x for x in (d.get('sha'), cut(d['message'], MESSAGE_LIMIT) if d.get('message') else None) if x))
    if d.get('by'):
        parts.append(f'by {cut(d["by"], 80)}')
    label = 'deploy failed' if status == 'FAILED' else 'service crashed'
    sev = severity(t.env, now - d['at'])
    x = anomaly(SRC, sig, t.project, t.service, t.env, sev, 1, None, None, '', label, '; '.join(parts) + f'. {link}', 1, f'{sev.upper()} {t.service} {t.env} {label}')
    x['key'] = f'{sig}|{t.env_id}/{t.service_id}'
    x['ranKey'] = t.ran_key
    x['startedAt'] = iso(d['at'])
    x['railway'] = {'project': t.project_id, 'environment': t.env_id, 'service': t.service_id, 'deployment': d['id']}
    return x


def row_of(t: Target, d: dict, before: dict | None) -> dict:
    return {k: v for k, v in {'id': d['id'], 'project': t.project, 'service': t.service, 'environment': t.env, 'at': iso(d['at']), 'sha': d.get('sha'), 'from': before.get('sha') if before else None,
                              'title': cut(d['message'], MESSAGE_LIMIT) if d.get('message') else None, 'by': cut(d['by'], 80) if d.get('by') else None,
                              'url': deploy_url(t.project_id, t.service_id, t.env_id, d['id'])}.items() if v is not None}


def evaluate(targets: list[Target], reads: Mapping[tuple[str, str], list[dict] | None], now: float) -> tuple[list[dict], list[dict], list[str], int, int]:
    found, rows, ran, unread, failing = [], [], [], 0, 0
    for t in targets:
        deploys = reads.get((t.service_id, t.env_id))
        if deploys is None:
            unread += 1
            continue
        good = [d for d in deploys if d['status'] == 'SUCCESS']
        rows += [row_of(t, d, good[i + 1] if i + 1 < len(good) else None) for i, d in enumerate(good[:ROW_LIMIT])]
        got = verdict(deploys)
        if got is None:
            continue
        status, d = got
        if status == HOLD:
            continue
        ran.append(t.ran_key)
        if status != CALM:
            failing += 1
            found.append(card(t, status, d, now))
    return found, rows, ran, unread, failing


def links_for(card_: Mapping) -> list[dict] | None:
    if card_.get('src') != SRC or card_.get('sig') not in (SIG_FAILED, SIG_CRASHED):
        return None
    told = card_.get('railway') if isinstance(card_.get('railway'), Mapping) else {}
    ids = [told.get(k) for k in ('project', 'service', 'environment', 'deployment')]
    if not all(isinstance(i, str) and ID.fullmatch(i) for i in ids):
        return []
    return [{'label': LINK_LABEL, 'url': deploy_url(*ids)}]


def release_rows(rows: list[dict], since: float) -> list[dict]:
    out = []
    for r in rows:
        if not isinstance(r, Mapping) or not isinstance(r.get('id'), str) or not isinstance(r.get('at'), str):
            continue
        stamp = when_of(r['at'])
        if stamp is None or stamp < since:
            continue
        sha, before = r.get('sha'), r.get('from')
        name = str(r.get('id'))
        out.append({'id': f'railway-{name}', 'ns': str(r.get('project') or '-'), 'svc': str(r.get('service') or '-'), 'at': r['at'], 'fromImage': str(before or '?')[:8],
                    'toImage': str(sha or name)[:8], 'title': str(r.get('title') or f"{r.get('environment')} deployment"),
                    SRC: {'kind': 'deployment', 'env': r.get('environment'), 'by': r.get('by'), 'url': r.get('url'), 'state': 'SUCCESS'}})
    return out
