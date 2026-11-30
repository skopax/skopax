import json
import re
from pathlib import Path

import pytest

from skopax import brand, tunables

LOCALES = Path(__file__).resolve().parent.parent / 'skopax' / 'locale'
LANGS = ('de', 'es', 'fr', 'tr')
SKIP = frozenset()


def pack(lang: str) -> tuple[dict, list[re.Pattern]]:
    data = json.loads((LOCALES / lang / 'page.json').read_text(encoding='utf-8'))
    return data['page'], [re.compile(rule[0]) for rule in data['rules']]


def texts() -> list[str]:
    return sorted({brand.fill(s) for t in tunables.registry([]) if not t.hidden and not (t.key.startswith('tags.') and t.key.count('.') > 1) for s in (t.label, t.help) if s and s not in SKIP})


@pytest.mark.parametrize('lang', LANGS)
def test_every_setting_label_and_help_is_translated(lang):
    # given
    page, rules = pack(lang)

    # when
    missing = [s for s in texts() if s not in page and not any(r.search(s) for r in rules)]

    # then
    assert len(texts()) > 300
    assert missing == []


@pytest.mark.parametrize('lang', LANGS)
def test_the_new_hybrid_search_setting_reads_in_each_language(lang):
    # given
    page, _ = pack(lang)
    found = next(t for t in tunables.registry([]) if t.key == 'search.hybrid')

    # then
    assert page[found.label] != found.label and page[brand.fill(found.help)] != found.help


def test_the_skip_list_stays_small():
    # then
    assert len(SKIP) <= 5
