import pytest

from skopax import findings

FIRST = '2026-12-14T07:00:00Z'
BEFORE = '2026-12-12T14:20:00Z'
AFTER = '2026-12-14T08:00:00Z'


def card(**extra) -> dict:
    return {'key': 'alert|X|cluster=a', 'firstSeen': FIRST} | extra


def test_findings_from_before_this_firing_are_earlier():
    # given
    c = card(assessedAt=BEFORE, suspects=['a client'], recommend='ask the client team', noteBy='pod', note={'text': 'a retry loop', 'at': BEFORE})

    # when
    assessed, noted = findings.earlier_assessment(c), findings.earlier_note(c)

    # then
    assert (assessed, noted) == (BEFORE, BEFORE)


def test_old_findings_with_fresh_suspects_and_the_reverse_mark_only_the_old_one():
    # given
    old_note = card(assessedAt=AFTER, suspects=['a client'], noteBy='pod', note={'text': 'a retry loop', 'at': BEFORE})
    old_look = card(assessedAt=BEFORE, suspects=['a client'], noteBy='pod', note={'text': 'a retry loop', 'at': AFTER})

    # when
    first = (findings.earlier_assessment(old_note), findings.earlier_note(old_note))
    second = (findings.earlier_assessment(old_look), findings.earlier_note(old_look))

    # then
    assert first == (None, BEFORE) and second == (BEFORE, None)


def test_a_fresh_card_has_no_mark():
    # given
    c = card(assessedAt=AFTER, suspects=['a client'], recommend='wait', noteBy='pod', note={'text': 'fine', 'at': AFTER})

    # when
    found = (findings.earlier_assessment(c), findings.earlier_note(c))

    # then
    assert found == (None, None)


@pytest.mark.parametrize('c', [card(suspects=['a'], recommend='b'), card(assessedAt='soon', suspects=['a']), card(assessedAt=5, suspects=['a']), card(assessedAt='', suspects=['a']),
                               {'assessedAt': BEFORE, 'suspects': ['a']}, card(assessedAt=BEFORE, suspects=['a']) | {'firstSeen': 'never'}, card(assessedAt=BEFORE, suspects=['a']) | {'firstSeen': None}])
def test_a_missing_or_unreadable_time_gives_no_mark_and_no_error(c):
    # given
    note = c | {'noteBy': 'pod', 'note': {'text': 'x', 'at': c.get('assessedAt')}}

    # when
    found = (findings.earlier_assessment(c), findings.earlier_note(note))

    # then
    assert found == (None, None)


def test_an_assessment_without_suspects_or_a_next_step_is_not_marked():
    # given
    c = card(assessedAt=BEFORE)

    # when
    found = findings.earlier_assessment(c)

    # then
    assert found is None


@pytest.mark.parametrize('by', [None, '', 'person', 'alice@example.com'])
def test_a_persons_own_note_is_never_marked(by):
    # given
    c = card(note={'text': 'I looked: it is the batch job', 'at': BEFORE}, **({'noteBy': by} if by is not None else {}))

    # when
    found = findings.earlier_note(c)

    # then
    assert found is None


def test_an_empty_or_odd_note_is_not_marked():
    # given
    cards = [card(noteBy='pod', note={'text': '  ', 'at': BEFORE}), card(noteBy='pod', note='text'), card(noteBy='pod', note=None), card(noteBy='pod', note={'text': 'x'}), None]

    # when
    found = [findings.earlier_note(c) for c in cards]

    # then
    assert found == [None] * 5
