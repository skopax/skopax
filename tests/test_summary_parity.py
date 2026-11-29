import json
import time
from pathlib import Path

import pytest

from skopax import information, summary
from skopax.store import Store

CASES = json.loads((Path(__file__).parent / 'page' / 'summary-parity.json').read_text())


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['name'])
def test_the_server_summary_rule_gives_the_level_and_open_count_the_page_strip_must_match(store: Store, case):
    # given
    cards = [{'svc': c['key'].split('|')[1], 'label': 'x', 'src': 'logs', 'sig': 'log', 'now': 1, 'firstSeen': '2026-01-01T00:00:00Z', **c} for c in case['cards']]

    # when
    built = summary.build({'anomalies': cards}, store, time.time())
    opened = [a for a in summary.open_cards(information.cards_only(cards)) if summary.health_card(a)]

    # then
    assert (built['level'], len(opened)) == (case['level'], case['open'])
