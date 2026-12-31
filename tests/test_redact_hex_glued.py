import random
import time

import pytest

from skopax import redact as masking
from skopax.redact import DIGIT_RUN, HEX_TOKEN, redact

CARD = '4111111111111111'
PIECES = ['1', '4', '0', '9', '12345678901', CARD, '4111 1111 1111 1111', 'a', 'f', 'F', 'g', 'z', ' ', '-', '.', '_', ':', '\n', chr(0x661), chr(0xff14), chr(0xe9), 'deadbeefcafe', 'x']
FIXED = ['', CARD, f'a{CARD}', f'{CARD}a', f'ab{CARD}cd', f'g{CARD}', f'{CARD}z', f'a {CARD} b', f'a-{CARD}-b', f'abcdef{CARD}{chr(0xe9)}', f'{chr(0x661)}{CARD}a',
         '12345678901a' * 20, f'order {CARD}, trace 4bf92f3577b34da6a3ce929d0e0e4736', f'a{chr(0x661) * 12}b', f'{CARD}.{CARD}a.{CARD}']


def walked_glued(m):
    text, start, end = m.string, m.start(), m.end()
    while start > 0 and text[start - 1].isascii() and text[start - 1].isalnum():
        start -= 1
    while end < len(text) and text[end].isascii() and text[end].isalnum():
        end += 1
    return (start, end) != m.span() and HEX_TOKEN.fullmatch(text[start:end]) is not None


def walked(text):
    return DIGIT_RUN.sub(lambda m: m.group(0) if walked_glued(m) else masking._digit_run(m), text)


def mixed():
    pick = random.Random(7)
    return FIXED + [''.join(pick.choice(PIECES) for _ in range(pick.randint(1, 12))) for _ in range(4000)]


def test_the_digit_masking_gives_the_same_text_as_walking_every_token():
    # given
    texts = mixed()

    # when
    different = [t for t in texts if masking._digits_masked(t) != walked(t)]

    # then
    assert different == []
    assert any(walked(t) != t for t in texts) and any(walked_glued(m) for t in texts for m in DIGIT_RUN.finditer(t))


@pytest.mark.parametrize('size,limit', [(8192, 1), (65_000, 5)])
def test_a_long_token_of_digit_runs_is_masked_fast(size, limit):
    # given
    text = ('12345678901a' * (size // 12 + 1))[:size]

    # when
    started = time.monotonic()
    shown = redact(text)

    # then
    assert time.monotonic() - started < limit
    assert shown == text
