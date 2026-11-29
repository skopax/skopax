import contextvars
import functools
import re
from collections.abc import Mapping

from skopax import brand
from skopax.locales import packs, page_of
from skopax.messages import LANG_TAG

PRODUCT = 'Skopax'
COOKIE = 'skopax_lang'
CURRENT: contextvars.ContextVar[str] = contextvars.ContextVar('skopax_page_lang', default='')
COOKIE_TAG = re.compile(rf'(?:^|;\s*){COOKIE}=({LANG_TAG.pattern})(?:;|$)')
GROUP = re.compile(r'\$([1-9])')


@functools.cache
def held() -> dict[str, dict]:
    return {locale.lang.lower(): page_of(locale) for locale in packs()}


def accepted(header: str) -> list[str]:
    scored = []
    for position, part in enumerate(header.split(',')):
        tag, _, rest = part.strip().partition(';')
        weight = re.search(r'q=([0-9.]+)', rest)
        try:
            value = float(weight.group(1)) if weight else 1.0
        except ValueError:
            value = 0.0
        if tag and LANG_TAG.fullmatch(tag.strip()) and value > 0:
            scored.append((-value, position, tag.strip().lower()))
    return [tag for _, _, tag in sorted(scored)]


def choose(cookie: str, accept: str) -> str:
    known = held()
    wanted = []
    found = COOKIE_TAG.search(cookie or '')
    if found:
        wanted.append(found.group(1).lower())
    wanted += accepted(accept or '')
    for tag in wanted:
        if tag in known:
            return tag
        primary = tag.partition('-')[0]
        if primary == 'en':
            return ''
        match = next((lang for lang in sorted(known) if lang.partition('-')[0] == primary), '')
        if match:
            return match
    return ''


def use(cookie: str, accept: str) -> str:
    lang = choose(cookie, accept)
    CURRENT.set(lang)
    return lang


@functools.cache
def rules_of(lang: str) -> tuple[tuple[re.Pattern, str], ...]:
    out = []
    for pattern, template in held().get(lang, {}).get('@rules', ()):
        try:
            out.append((re.compile(pattern), template))
        except re.error:
            continue
    return tuple(out)


def fill(match: re.Match, template: str) -> str:
    return GROUP.sub(lambda m: (match.group(int(m.group(1))) or '') if int(m.group(1)) <= len(match.groups()) else m.group(0), template)


def shown(text: str, lang: str | None = None) -> str:
    lang = CURRENT.get() if lang is None else lang
    pack = held().get(lang) if lang else None
    if not pack or not text.strip():
        return text
    name = brand.product()
    plain = text.replace(name, PRODUCT) if name != PRODUCT and name in text else text
    out = pack.get(plain) if isinstance(pack.get(plain), str) else None
    if out is None:
        for pattern, template in rules_of(lang):
            found = pattern.search(plain)
            if found:
                out = pattern.sub(lambda m, t=template: fill(m, t), plain, count=1)
                break
    if out is None:
        return text
    return out.replace(PRODUCT, name) if name != PRODUCT else out


def current() -> str:
    return CURRENT.get() or 'en'


def table() -> Mapping[str, dict]:
    return held()
