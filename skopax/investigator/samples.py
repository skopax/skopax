import logging

from skopax.errkind import kind as error_kind
from skopax.investigator.guard import CUT, cut_marked, head_marked, uncut

log = logging.getLogger('skopax.guard.samples')

DAYS_MAX = 30
TOTAL_MAX = 200_000
CUT_SHOWN = '[cut]'
TEXTS = ('question', 'answer', 'digest', 'context')


def private_run(action: dict | None) -> bool:
    return bool(action) and (action.get('source') == 'chat' or 'chat' in action)


def keep_days(settings) -> int:
    try:
        days = int(getattr(settings, 'guard_keep_samples_days', 0) or 0)
    except (TypeError, ValueError):
        return 0
    return min(days, DAYS_MAX) if days > 0 else 0


def sample_of(run_id: str, kind: str, mode: str, model: str, verdict: str, category: str, masked: int, question: str, answer: str = '', digest: str = '', context: str = '') -> dict:
    doc = {'runId': run_id, 'kind': kind, 'model': model, 'mode': mode, 'verdict': verdict, 'category': category, 'masked': int(masked), 'question': uncut(question)}
    if kind == 'answer':
        doc |= {'answer': uncut(answer), 'digest': cut_marked(digest).replace(CUT, CUT_SHOWN), 'context': head_marked(context).replace(CUT, CUT_SHOWN) if context else ''}
    return doc


def too_big(doc: dict) -> bool:
    return sum(len(doc[k]) for k in TEXTS if isinstance(doc.get(k), str)) > TOTAL_MAX


def keep(store, settings, guarded: dict | None, build) -> None:
    try:
        days = keep_days(settings)
        if days <= 0 or guarded is None or guarded.get('private') is not False:
            return
        doc = build()
        if too_big(doc):
            log.warning('a guard sample of run %s was not kept: it is over %d characters', doc.get('runId'), TOTAL_MAX)
            return
        store.add_guard_sample(doc, days)
    except Exception as e:
        log.warning('a guard sample was not kept: %s', error_kind(e))
