import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from pymongo.errors import DuplicateKeyError, PyMongoError

from skopax.contract import PassResult, anomaly, iso
from skopax.errkind import kind
from skopax.messages import msg
from skopax.promqlchecks import ID, INSTANCE_MAX, NAME_MAX, QUERY_MAX, REASON_MAX, STATUS_NAMES, Exists, Failed, Full, Invalid, Missing, PromAsker, _number, _text, cut, series_of, shown, slug
from skopax.redact import redact_text

log = logging.getLogger('skopax.slo')

PASS = 'slo'
SIG = 'slo'
JOB_PERIOD = 300
JOB_OFFSET = 105
SLOS_MAX = 50
PASS_TIME_S = 240
SERVICE_MAX = 80
WINDOWS = (7, 28, 30)
WINDOW_DEFAULT = 30
SOURCE = 'prometheus'
PLACEHOLDER = '{window}'
SPANS = {'5m': 300, '30m': 1800, '1h': 3600, '6h': 21600, '3d': 259200}
BURN_NAMES = tuple(SPANS)
RULES = {'fast': ('high', 14.4, '1h', '5m'), 'slow': ('warn', 6.0, '6h', '30m')}
DIGITS = 6
EDGE = 10
HISTORY_STEP_S = 3300
HISTORY_KEEP_S = 31 * 86400
HISTORY_MAX = 760
SPARK_POINTS = 60
TOOL_HOURS_MAX = 720
TOOL_POINTS = 120
OVERSHOOT = 0.001
CAUSES = ('query', 'series', 'ratio', 'nodata', 'instance', 'time')
FIELDS = ('id', 'name', 'service', 'instance', 'good', 'total', 'ratio', 'target', 'window', 'enabled', 'alerts')
EVALUATED = ('instance', 'good', 'total', 'ratio', 'target', 'window')
STAMPS = ('createdBy', 'createdAt', 'updatedBy', 'updatedAt')
RANK = {'crit': 0, 'high': 1, 'warn': 2, 'unknown': 3, 'ok': 4, 'off': 5}


@dataclass(frozen=True)
class Verdict:
    sev: str | None
    rule: str | None
    held: bool


def failed(reason: str, cause: str, down: bool = False) -> Failed:
    e = Failed(reason, down)
    e.cause = cause
    return e


def cause_of(e: Failed) -> str:
    got = getattr(e, 'cause', 'query')
    return got if got in CAUSES else 'query'


def ran_key(slo_id: str) -> str:
    return f'{PASS}:{slo_id}'


def card_key(slo_id: str) -> str:
    return f'{PASS}|{slo_id}'


def slo_of(key: object) -> str | None:
    parts = key.split('|') if isinstance(key, str) else []
    return parts[1] if len(parts) == 2 and parts[0] == PASS else None


def _flag(raw: dict, name: str, default: bool) -> bool:
    got = raw.get(name, default)
    if not isinstance(got, bool):
        raise Invalid(f'{name} must be true or false')
    return got


def _days(value: object) -> int:
    said = f"the window must be {', '.join(str(w) for w in WINDOWS[:-1])} or {WINDOWS[-1]} days"
    if value is None or value == '':
        return WINDOW_DEFAULT
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).strip().isascii() or not str(value).strip().isdigit():
        raise Invalid(said)
    got = int(value)
    if got not in WINDOWS:
        raise Invalid(said)
    return got


def _query(raw: dict, name: str) -> str:
    value = _text(raw, name, QUERY_MAX, False, lines=True)
    if value and PLACEHOLDER not in value:
        raise Invalid(f'the {name} query must hold {PLACEHOLDER}, which stands for each time span the SLO reads, such as [{PLACEHOLDER}] after a metric')
    return value


def budget_of(target: float) -> float:
    return round((100 - target) / 100, EDGE)


def clean(raw: object) -> dict:
    if not isinstance(raw, dict):
        raise Invalid('an SLO must be an object')
    name = _text(raw, 'name', NAME_MAX, True)
    given = raw.get('id')
    slo_id = slug(name) if given in (None, '') else given
    if given in (None, '') and not ID.fullmatch(slo_id):
        raise Invalid('the name gives no usable id: set an id of 2 to 41 lowercase letters, digits or dashes, starting with a letter')
    if not isinstance(slo_id, str) or not ID.fullmatch(slo_id):
        raise Invalid('the id must be 2 to 41 lowercase letters, digits or dashes, starting with a letter')
    service = _text(raw, 'service', SERVICE_MAX, True)
    instance = _text(raw, 'instance', INSTANCE_MAX, True)
    good, total, ratio = _query(raw, 'good'), _query(raw, 'total'), _query(raw, 'ratio')
    if ratio and (good or total):
        raise Invalid('give a good-events and a total-events query, or one ratio query, not both')
    if not ratio and not (good and total):
        if good or total:
            raise Invalid(f"the {'total' if good else 'good'}-events query is missing: a good-events and a total-events query go together, or give one ratio query instead")
        raise Invalid('give a good-events and a total-events query, or one ratio query')
    target = _number(raw.get('target'), 'the target')
    if not 0 < target < 100 or budget_of(target) <= 0:
        raise Invalid('the target must be above 0 and below 100, as a percentage such as 99.9')
    return {'id': slo_id, 'name': name, 'service': service, 'instance': instance, 'good': good, 'total': total, 'ratio': ratio, 'target': target, 'window': _days(raw.get('window')),
            'enabled': _flag(raw, 'enabled', True), 'alerts': _flag(raw, 'alerts', True)}


def ratio_of(good: float | None, total: float | None) -> float | None:
    if total is None or not math.isfinite(total) or total <= 0:
        return None
    if good is None:
        return 0.0
    if not math.isfinite(good):
        return None
    share = good / total
    if good - total > max(OVERSHOOT * total, 1):
        raise failed(f'the good events ({shown(good)}) are more than the total events ({shown(total)}): check that the two queries count the same events', 'ratio')
    return min(1.0, max(0.0, share))


def burn_of(ratio: float | None, budget: float) -> float | None:
    return None if ratio is None else round(round(1 - ratio, EDGE) / budget, DIGITS)


def measure(d: dict, ratios: dict) -> dict:
    whole = ratios.get('window')
    if whole is None:
        raise failed('no data: the queries returned no events in the window', 'nodata')
    budget = budget_of(d['target'])
    left = round(1 - round(1 - whole, EDGE) / budget, DIGITS)
    return {'attainment': round(whole * 100, DIGITS), 'left': left, 'minutes': round(left * d['window'] * 1440 * budget, 3), 'burns': {n: burn_of(ratios.get(n), budget) for n in BURN_NAMES}}


def judge(burns: dict) -> Verdict:
    fired = None
    unsure = False
    for rule, (sev, limit, long_name, short_name) in RULES.items():
        pair = (burns.get(long_name), burns.get(short_name))
        if all(b is not None and b >= limit for b in pair):
            fired = fired or (sev, rule)
        elif not any(b is not None and b < limit for b in pair):
            unsure = True
    return Verdict(fired[0] if fired else None, fired[1] if fired else None, unsure and fired is None)


def spans_of(d: dict) -> list[tuple[str, str]]:
    return [('window', f"{d['window']}d")] + [(n, n) for n in BURN_NAMES]


def one_ratio(d: dict, span: str, value: Callable[[str], float | None], burn: bool = False) -> float | None:
    if d['ratio']:
        got = value(d['ratio'].replace(PLACEHOLDER, span))
        if got is None and burn:
            raise failed('no data: the ratio query returned nothing, which cannot be told from an idle service', 'nodata')
        if got is not None and not 0 <= got <= 1:
            raise failed(f'the ratio query gave {shown(got)}: it must give the share of good events, from 0 to 1', 'ratio')
        return got
    good = value(d['good'].replace(PLACEHOLDER, span))
    total = value(d['total'].replace(PLACEHOLDER, span))
    if burn:
        if total is None:
            raise failed('no data: the total-events query returned no series', 'nodata')
        if math.isfinite(total) and total <= 0:
            return 1.0
    return ratio_of(good, total)


def ratios_of(d: dict, value: Callable[[str], float | None], down: list | None = None) -> dict:
    out = {}
    gone = False
    for name, span in spans_of(d):
        if name == 'window':
            out[name] = one_ratio(d, span, value)
            continue
        if gone:
            out[name] = None
            continue
        try:
            out[name] = one_ratio(d, span, value, True)
        except Failed as e:
            out[name] = None
            if e.down:
                gone = True
                if down is not None:
                    down.append(True)
    return out


def card_of(d: dict, nums: dict, verdict: Verdict) -> dict:
    sev, limit, long_name, short_name = RULES[verdict.rule]
    burns = nums['burns']
    rule = msg(f'slo.rule.{verdict.rule}')
    left = shown(round(nums['left'] * 100, 1))
    what = msg('slo.card', name=d['name'], service=d['service'], rule=rule, long_burn=shown(burns[long_name]), long=long_name, short_burn=shown(burns[short_name]), short=short_name,
               limit=shown(limit), target=shown(d['target']), attainment=shown(round(nums['attainment'], 3)), days=d['window'], left=left, minutes=shown(round(nums['minutes'], 1)))
    short = cut(msg('slo.short', sev=sev.upper(), name=d['name'], rule=rule, burn=shown(burns[long_name]), left=left), 240)
    x = anomaly(PASS, SIG, '-', d['service'], d['name'], sev, burns[long_name], None, None, '', cut(msg('slo.label', name=d['name'], rule=rule, burn=shown(burns[long_name])), 200), what, 1, short)
    x.update(key=card_key(d['id']), ranKey=ran_key(d['id']), sloId=d['id'])
    return x


def status_of(unknown: list[str], on: int) -> str:
    if not unknown:
        return 'ok'
    names = ', '.join(unknown[:STATUS_NAMES])
    if len(unknown) > STATUS_NAMES:
        names = msg('slo.unknown_more', names=names, count=len(unknown) - STATUS_NAMES)
    return cut(msg('slo.unknown', count=len(unknown), total=on, names=names), REASON_MAX)


def standing(d: dict, run: dict | None) -> str:
    if not d.get('enabled'):
        return 'off'
    if not run or run.get('state') != 'ok':
        return 'unknown'
    if isinstance(run.get('left'), (int, float)) and run['left'] <= 0:
        return 'crit'
    if run.get('alert') in ('high', 'warn'):
        return run['alert']
    burns = run.get('burns') or {}
    return 'unknown' if any(burns.get(n) is None for n in BURN_NAMES) else 'ok'


class Definitions:
    def __init__(self, db):
        self.col = db['slos']
        self.runs = db['slo_state']
        self.hist = db['slo_history']

    @staticmethod
    def view(doc: dict) -> dict:
        return {k: doc.get(k) for k in FIELDS + STAMPS}

    def list(self) -> list[dict]:
        return [self.view(d) for d in sorted(self.col.find({}), key=lambda d: str(d.get('_id')))]

    def get(self, slo_id: str) -> dict | None:
        found = self.col.find_one({'_id': slo_id})
        return None if found is None else self.view(found)

    def any(self) -> bool:
        return self.col.find_one({}, {'_id': 1}) is not None

    def create(self, d: dict, by: str) -> dict:
        if self.col.count_documents({}) >= SLOS_MAX:
            raise Full(f'at most {SLOS_MAX} SLOs can be set up')
        at = iso(time.time())
        doc = {'_id': d['id'], **d, 'createdBy': by, 'createdAt': at, 'updatedBy': by, 'updatedAt': at}
        try:
            self.col.insert_one(doc)
        except DuplicateKeyError:
            raise Exists(f"an SLO with the id {d['id']} exists") from None
        if self.col.count_documents({}) > SLOS_MAX:
            self.col.delete_one({'_id': d['id'], 'createdAt': at})
            raise Full(f'at most {SLOS_MAX} SLOs can be set up')
        self.runs.delete_one({'_id': d['id']})
        self.hist.delete_one({'_id': d['id']})
        return self.view(doc)

    def update(self, slo_id: str, d: dict, by: str) -> dict:
        was = self.col.find_one({'_id': slo_id})
        if was is None:
            raise Missing(f'no SLO with the id {slo_id}')
        doc = {'_id': slo_id, **d, 'id': slo_id, 'createdBy': was.get('createdBy'), 'createdAt': was.get('createdAt'), 'updatedBy': by, 'updatedAt': iso(time.time())}
        self.col.replace_one({'_id': slo_id}, doc)
        if any(was.get(k) != doc.get(k) for k in EVALUATED):
            self.runs.delete_one({'_id': slo_id})
            self.hist.delete_one({'_id': slo_id})
        return self.view(doc)

    def delete(self, slo_id: str) -> dict | None:
        found = self.col.find_one_and_delete({'_id': slo_id})
        self.runs.delete_one({'_id': slo_id})
        self.hist.delete_one({'_id': slo_id})
        return None if found is None else self.view(found)

    def state(self, slo_id: str) -> dict | None:
        found = self.runs.find_one({'_id': slo_id})
        return None if found is None else {k: v for k, v in found.items() if k != '_id'}

    def states(self) -> dict[str, dict]:
        return {str(d['_id']): {k: v for k, v in d.items() if k != '_id'} for d in self.runs.find({})}

    def set_state(self, slo_id: str, doc: dict) -> None:
        self.runs.replace_one({'_id': slo_id}, {'_id': slo_id, **doc}, upsert=True)

    def points(self, slo_id: str) -> list[list]:
        found = self.hist.find_one({'_id': slo_id})
        rows = found.get('points') if found else None
        return [list(p) for p in rows if isinstance(p, (list, tuple)) and len(p) == 4] if isinstance(rows, list) else []

    def record(self, slo_id: str, now: float, nums: dict | None) -> None:
        row = [int(now), None, None, None] if nums is None else [int(now), nums['left'], nums['burns'].get('1h'), nums['attainment']]
        rows = [p for p in self.points(slo_id) if now - p[0] <= HISTORY_KEEP_S]
        if rows and now - rows[-1][0] < HISTORY_STEP_S:
            if rows[-1][1] is not None or nums is None:
                return
            rows[-1] = row
        else:
            rows.append(row)
        self.hist.replace_one({'_id': slo_id}, {'_id': slo_id, 'points': rows[-HISTORY_MAX:]}, upsert=True)


def spark(points: list[list], window: int, now: float) -> list[list]:
    rows = [p for p in points if now - p[0] <= window * 86400]
    if len(rows) <= SPARK_POINTS:
        return [[p[0], p[1]] for p in rows]
    step = len(rows) / SPARK_POINTS
    return [[rows[min(len(rows) - 1, int((i + 1) * step) - 1)][0], rows[min(len(rows) - 1, int((i + 1) * step) - 1)][1]] for i in range(SPARK_POINTS)]


def overview(defs: Definitions, now: float) -> list[dict]:
    states = defs.states()
    out = []
    for d in defs.list():
        run = states.get(d['id'])
        out.append({'id': d['id'], 'name': d['name'], 'service': d['service'], 'target': d['target'], 'window': d['window'], 'enabled': d['enabled'], 'alerts': d['alerts'],
                    'status': standing(d, run), **numbers(run), 'points': spark(defs.points(d['id']), d['window'], now)})
    return order_rows(out)


def numbers(run: dict | None) -> dict:
    ok = bool(run) and run.get('state') == 'ok'
    return {'state': (run or {}).get('state'), 'reason': str((run or {}).get('reason') or ''), 'cause': (run.get('cause') if run.get('cause') in CAUSES else 'query') if run and run.get('state') == 'unknown' else None, 'attainment': run.get('attainment') if ok else None,
            'budgetLeft': run.get('left') if ok else None, 'budgetMinutes': run.get('minutes') if ok else None, 'burns': dict(run.get('burns') or {}) if ok else {},
            'alert': run.get('alert') if ok else None, 'card': bool(run.get('card')) if ok else False, 'at': run.get('at') if run else None}


def order_rows(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda r: (RANK[r['status']], r['budgetLeft'] if isinstance(r['budgetLeft'], (int, float)) else math.inf, r['name']))


def thinned(rows: list, most: int) -> list:
    if len(rows) <= most:
        return rows
    return [rows[round(i * (len(rows) - 1) / (most - 1))] for i in range(most)]


def history(defs: Definitions, slo_id: str, hours: int, now: float) -> dict | None:
    d = defs.get(slo_id)
    if d is None:
        return None
    rows = [p for p in defs.points(slo_id) if now - p[0] <= hours * 3600]
    known = [p for p in rows if p[1] is not None]
    spent = round(known[0][1] - known[-1][1], DIGITS) if len(known) >= 2 else None
    return {'id': d['id'], 'name': d['name'], 'service': d['service'], 'target': d['target'], 'window': d['window'], 'hours': hours, 'budgetSpent': spent, 'samples': len(rows),
            'points': [{'at': iso(p[0]), 'budgetLeft': p[1], 'burn1h': p[2], 'attainment': p[3]} for p in thinned(rows, TOOL_POINTS)]}


def no_links(card: dict) -> None:
    return None


class Slos:
    def __init__(self, store, runtime, apply: Callable, monotonic: Callable[[], float] = time.monotonic):
        self.store = store
        self.runtime = runtime
        self.apply = apply
        self.monotonic = monotonic
        self.defs = Definitions(store.db)
        self.down: set[str] = set()

    def enabled(self) -> bool:
        try:
            return self.defs.any() or bool(self.store.open_cards_of(PASS))
        except PyMongoError as e:
            log.warning('the SLOs could not be read: %s', kind(e))
            return False

    def sources(self) -> list[str]:
        return sorted(i.name for i in self.runtime.instances_of(SOURCE))

    def asker(self, d: dict) -> PromAsker:
        plugin = next((p for p in self.runtime.active() if p.id == SOURCE), None)
        found = next((i for i in self.runtime.instances_of(SOURCE) if i.name == d['instance']), None) if plugin is not None else None
        if found is None:
            raise failed(f"no {SOURCE} instance named {d['instance']}", 'instance')
        info = found.info()
        return PromAsker(info, self.runtime.transport_for(plugin, info))

    def _one(self, d: dict, now: float) -> tuple[dict, Verdict]:
        try:
            asker = self.asker(d)

            def value(expr: str) -> float | None:
                series, _, _ = series_of(asker.data(expr, now))
                if len(series) > 1:
                    raise failed(f'the query gave {len(series)} series: aggregate it into one, for example with sum()', 'series')
                return series[0][1] if series else None

            lost: list = []
            nums = measure(d, ratios_of(d, value, lost))
            if lost:
                self.down.add(d['instance'])
            return nums, judge(nums['burns'])
        except Failed:
            raise
        except Exception as e:
            raise Failed(f'the SLO failed ({kind(e)})') from None

    def run_once(self, now: float) -> PassResult:
        defs = self.defs.list()
        states = self.defs.states()
        open_keys = {a.get('key') for a in self.store.open_cards_of(PASS)}
        deadline = self.monotonic() + PASS_TIME_S
        self.down = down = set()
        found, ran, writes, tried = [], [], {}, set()
        for d in sorted(defs, key=lambda d: (str((states.get(d['id']) or {}).get('ranAt') or ''), d['id'])):
            was = states.get(d['id']) or {}
            if not d['enabled']:
                writes[d['id']] = {'state': 'off', 'at': iso(now)}
                ran.append(ran_key(d['id']))
                continue
            try:
                if self.monotonic() >= deadline:
                    raise failed('not run: the pass ran out of time', 'time')
                if d['instance'] in down:
                    raise Failed(f"not run: {SOURCE} {d['instance']} did not answer earlier in this pass")
                tried.add(d['id'])
                nums, verdict = self._one(d, now)
            except Failed as e:
                if e.down:
                    down.add(d['instance'])
                writes[d['id']] = {'state': 'unknown', 'reason': redact_text(e.reason, REASON_MAX), 'cause': cause_of(e), 'at': iso(now)}
                if d['id'] in tried:
                    writes[d['id']] |= {'ranAt': iso(now), 'sample': None}
                elif was.get('ranAt'):
                    writes[d['id']]['ranAt'] = was['ranAt']
                continue
            if not verdict.held:
                ran.append(ran_key(d['id']))
                if verdict.sev and d['alerts']:
                    found.append(card_of(d, nums, verdict))
            writes[d['id']] = {'state': 'ok', 'reason': '', 'at': iso(now), 'ranAt': iso(now), 'sample': nums, 'held': verdict.held, 'alert': verdict.sev, 'rule': verdict.rule,
                               'card': bool(verdict.sev and d['alerts']) or (verdict.held and card_key(d['id']) in open_keys), **{k: nums[k] for k in ('attainment', 'left', 'minutes', 'burns')}}
        now_defs = {d['id']: d for d in self.defs.list()}
        loaded = {d['id']: d for d in defs}
        live = {i for i, d in now_defs.items() if d['enabled']}
        armed = {i for i in live if now_defs[i]['alerts']}
        edited = {i for i in live if i in loaded and any(loaded[i].get(k) != now_defs[i].get(k) for k in EVALUATED)}
        found = [c for c in found if c.get('sloId') in armed - edited]
        ran = [k for k in ran if k not in {ran_key(i) for i in edited}]
        for slo_id, doc in writes.items():
            if slo_id in edited or slo_id not in now_defs:
                continue
            sample = doc.pop('sample', None)
            self.defs.set_state(slo_id, doc if slo_id in live else {'state': 'off', 'at': iso(now)})
            if slo_id in tried and slo_id in live:
                self.defs.record(slo_id, now, sample)
        open_now = {slo_of(a.get('key')) for a in self.store.open_cards_of(PASS)} - {None}
        ran += [ran_key(i) for i in (open_now - set(now_defs)) | (set(now_defs) - armed)]
        unknown = [now_defs[i]['name'] for i in sorted(now_defs) if now_defs[i]['enabled'] and (writes.get(i) or {}).get('state') == 'unknown']
        result = PassResult(PASS, True, status_of(unknown, sum(1 for d in now_defs.values() if d['enabled'])), found, {}, tuple(sorted(set(ran))))
        self.apply([result], now, no_links)
        return result

    def status(self) -> str:
        states = self.defs.states()
        on = [d for d in self.defs.list() if d['enabled']]
        return status_of([d['name'] for d in on if (states.get(d['id']) or {}).get('state') == 'unknown'], len(on))

    def clear(self, slo_id: str, now: float) -> None:
        self.apply([PassResult(PASS, True, self.status(), [], {}, (ran_key(slo_id),))], now, no_links)

    def preview(self, raw: object, now: float) -> dict:
        d = clean(raw)
        try:
            nums, verdict = self._one(d, now)
        except Failed as e:
            return {'ok': False, 'reason': redact_text(e.reason, REASON_MAX)}
        return {'ok': True, 'reason': '', 'attainment': nums['attainment'], 'budgetLeft': nums['left'], 'budgetMinutes': nums['minutes'], 'burns': nums['burns'], 'alert': verdict.sev,
                'rule': verdict.rule, 'held': verdict.held}
