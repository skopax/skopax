import random
import re
import time

from skopax.app import ticket_key
from skopax.assign import plain_email
from skopax.promqlchecks import esql_from

OLD_EMAIL = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
OLD_TICKET = re.compile(r'[A-Za-z][A-Za-z0-9]+-\d+')
OLD_ESQL = re.compile(r'\s*FROM\s', re.I)

EMAIL_EDGES = [e.replace('#', '@') for e in ['', '#', 'a#b.co', 'a#b.c', 'a#.co', 'a#..co', 'a#b..co', 'a#b.co.', 'a#b.co ', ' a#b.co', 'a#b.co\n', 'a##b.co', 'a#b#c.co', '#b.co', 'a#b', 'a#b.', 'a#.', 'a#-.co', 'a.b+c%d_e-f#sub.example.com', 'alice#example.com', 'a#b.c0', 'a#b.' + chr(0xe9) + 'co', chr(0xe9) + '#b.co', 'a#b.' + chr(0x663) + 'x', 'a b#c.co', 'a#b.co.uk', 'a#1.23', 'a#b.cO', 'a#b-c.co', 'a#b.co-', 'a#b.-co']]
TICKET_EDGES = ['', '-', 'A-1', 'AB-1', 'ab-12', 'OPS-123', 'ops-123', 'O-1', '1A-1', 'A1-1', 'AB-', 'AB-1-2', 'AB--1', 'AB-1a', 'AB-' + chr(0x663), 'AB-' + chr(0xb2), 'A' + chr(0xe9) + '-1', 'AB-1\n', ' AB-1', 'AB_C-1', 'ABC-0123456789', 'A-B-1', '-AB-1']
ESQL_EDGES = ['', 'FROM', 'FROM ', 'from x', 'From x', 'FROMx', ' \t\nFROM\tlogs', 'FROM\nlogs', '  from  ', 'xFROM x', 'FRO M', 'FROM' + chr(0xa0) + 'x', chr(0x2003) + 'from x', chr(0x17f) + 'rom x', 'FRO' + chr(0x212a) + ' x', 'ROW 1 | FROM x']


def strings(alphabet, count, longest, seed):
    rng = random.Random(seed)
    return [''.join(rng.choice(alphabet) for _ in range(rng.randint(0, longest))) for _ in range(count)]


def test_plain_email_agrees_with_the_old_pattern():
    # given
    cases = EMAIL_EDGES + strings('ab1.-_%+@ \n' + chr(0xe9), 20000, 9, 1) + strings('ab@.', 20000, 12, 2) + strings('aB.@-', 20000, 14, 3)
    # when
    wrong = [c for c in cases if plain_email(c) != bool(OLD_EMAIL.fullmatch(c))]
    # then
    assert wrong == []
    assert sum(plain_email(c) for c in cases) > 100


def test_ticket_key_agrees_with_the_old_pattern():
    # given
    cases = TICKET_EDGES + strings('aB1-9' + chr(0x663) + chr(0xb2) + ' \n', 30000, 8, 4) + strings('aB-1', 30000, 10, 5)
    # when
    wrong = [c for c in cases if ticket_key(c) != bool(OLD_TICKET.fullmatch(c))]
    # then
    assert wrong == []
    assert sum(ticket_key(c) for c in cases) > 100


def test_esql_from_agrees_with_the_old_pattern():
    # given
    rng = random.Random(7)
    spaces = ' \t\n' + chr(0xa0) + chr(0x2003)
    shaped = [''.join(rng.choice(spaces) for _ in range(rng.randint(0, 3))) + ''.join(rng.choice(pair) for pair in ('fF', 'rR', 'oO', 'mM')) + rng.choice(spaces + 'x') + 'rest' for _ in range(2000)]
    cases = ESQL_EDGES + shaped + strings('fFrRoOmM \t\n' + chr(0xa0) + chr(0x17f) + chr(0x212a) + 'x', 40000, 8, 6)
    # when
    wrong = [c for c in cases if esql_from(c) != bool(OLD_ESQL.match(c))]
    # then
    assert wrong == []
    assert sum(esql_from(c) for c in cases) > 100


def test_the_checks_stay_linear_on_hostile_input():
    # given
    hostile = [
        (plain_email, 'a@' + 'a.' * 200000 + '!'),
        (plain_email, 'a' * 400000 + '!'),
        (plain_email, '.' * 400000 + '@' + '.' * 400000),
        (ticket_key, 'A' + 'a' * 400000 + '!'),
        (ticket_key, 'Aa-' + '1' * 400000 + 'x'),
        (esql_from, ' ' * 400000 + 'x'),
        (esql_from, ' \t' * 200000),
    ]
    # when
    started = time.monotonic()
    answers = [check(text) for check, text in hostile]
    took = time.monotonic() - started
    # then
    assert answers == [False] * len(hostile)
    assert took < 2
