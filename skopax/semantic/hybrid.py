import datetime as dt
import itertools
import math
import re
import unicodedata

K = 60
EXACT_BOOST = 0.05
TERMS_MAX = 8
EXACT_MAX = 4
TERM_MIN = 2
WORD_QUERY_MAX = 200
PATTERN_MAX = 600
PHRASE_MAX = 80
MIN_SHARE = 0.5
SUBSETS_MAX = 20
TITLE_WEIGHT = 3
BODY_WEIGHT = 1
EXACT_WEIGHT = 6
FILLER = frozenset({'the', 'and', 'for', 'was', 'why', 'how', 'with', 'that', 'this', 'from', 'are', 'not', 'has', 'had', 'but', 'its', 'our', 'you', 'can', 'did', 'does', 'what', 'when', 'where', 'which', 'who', 'will', 'into', 'than', 'then', 'there', 'they', 'have', 'been', 'were', 'also'})
WORD = re.compile(r'[^\W_]+', re.UNICODE)
PHRASE = re.compile(r'"([^"]{2,%d})"' % PHRASE_MAX)
CARD_NUMBER = re.compile(r'(?<![\w#])#\d{1,9}(?!\w)')
TICKET = re.compile(r'(?<![\w-])[A-Z][A-Z0-9]{1,9}-\d{1,7}(?![\w-])')
VERSION = re.compile(r'(?<![\w.])v?\d+(?:\.\d+){2,}(?![\w]|\.\d)')
CODE = re.compile(r'(?<![\w-])[A-Za-z]{1,4}\d{3,6}(?![\w-])')
STATUS = re.compile(r'(?<![\w.#-])[45]\d\d(?![\w.-])')
NAME = re.compile(r'(?<![\w.-])[A-Za-z0-9]+(?:[-._][A-Za-z0-9]+)+(?![\w-]|\.\w)')
ORDER = (CARD_NUMBER, TICKET, VERSION, CODE, STATUS, NAME)
EDGE_BEFORE = r'(?<![A-Za-z0-9_])'
EDGE_AFTER = r'(?![A-Za-z0-9_])(?![.\-][A-Za-z0-9])'
DOTLESS = str.maketrans({'\u0131': 'i'})


def clean(text: object) -> str:
    kept = ''.join(' ' if unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Co') else c for c in str(text or ''))
    return ' '.join(kept.split())


def fold(text: str) -> str:
    base = unicodedata.normalize('NFKC', text).casefold()
    plain = ''.join(c for c in unicodedata.normalize('NFD', base) if not unicodedata.combining(c))
    return unicodedata.normalize('NFC', plain).translate(DOTLESS)


def name_is_exact(token: str) -> bool:
    if not re.search(r'[A-Za-z]', token):
        return False
    if re.search(r'[0-9A-Z]', token):
        return True
    parts = token.split('.')
    return len(parts) > 1 and all(len(p) >= 2 for p in parts)


def exact_tokens(query: str) -> list[str]:
    text = clean(query)[:WORD_QUERY_MAX]
    found = [' '.join(m.group(1).split()) for m in PHRASE.finditer(text)]
    plain = PHRASE.sub(' ', text)
    for rx in ORDER:
        for m in rx.finditer(plain):
            if rx is NAME and not name_is_exact(m.group(0)):
                continue
            found.append(m.group(0))
    out: list[str] = []
    seen: set[str] = set()
    for token in found:
        if len(token) >= TERM_MIN and token.lower() not in seen:
            seen.add(token.lower())
            out.append(token)
    return out[:EXACT_MAX]


def service_tokens(query: str, known: set[str], have: list[str]) -> list[str]:
    text = PHRASE.sub(' ', clean(query)[:WORD_QUERY_MAX])
    taken = {t.lower() for t in have}
    out = [m.group(0) for m in NAME.finditer(text) if m.group(0).lower() in known and m.group(0).lower() not in taken]
    return list(dict.fromkeys(out))[:EXACT_MAX]


def matcher(token: str) -> re.Pattern:
    return re.compile(EDGE_BEFORE + re.escape(token) + EDGE_AFTER, re.IGNORECASE)


def terms_of(query: str) -> list[str]:
    out: list[str] = []
    for w in WORD.findall(fold(clean(query)[:WORD_QUERY_MAX])):
        if len(w) >= TERM_MIN and w not in FILLER and w not in out:
            out.append(w)
        if len(out) >= TERMS_MAX:
            break
    return out



def pattern_of(terms: list[str], exact: list[str]) -> str:
    parts: list[str] = []
    size = 0
    for part in [*exact, *terms]:
        escaped = re.escape(part)
        if size + len(escaped) + 1 > PATTERN_MAX:
            break
        parts.append(escaped)
        size += len(escaped) + 1
    return '|'.join(parts)


def need_of(terms: list[str]) -> int:
    return max(1, math.ceil(len(terms) * MIN_SHARE))


def term_tiers(terms: list[str]) -> list[list[tuple[str, ...]] | None]:
    out: list[list[tuple[str, ...]] | None] = []
    for drop in range(0, len(terms) - need_of(terms) + 1):
        subsets = list(itertools.islice(itertools.combinations(terms, len(terms) - drop), SUBSETS_MAX + 1))
        if len(subsets) > SUBSETS_MAX:
            out.append(None)
            break
        out.append(subsets)
    return out


def relevance(terms: list[str], exact: list[str], title: str, body: str) -> int:
    head, rest = fold(title), fold(body)
    score = 0
    for term in terms:
        if term in head:
            score += TITLE_WEIGHT
        elif term in rest:
            score += BODY_WEIGHT
    both = f'{title}\n{body}'
    for token in exact:
        if matcher(token).search(both):
            score += EXACT_WEIGHT
    return score


def matched_terms(terms: list[str], exact: list[str], title: str, body: str) -> bool:
    if not terms and not exact:
        return False
    both = f'{title}\n{body}'
    if any(matcher(t).search(both) for t in exact):
        return True
    low = fold(both)
    return sum(1 for t in terms if t in low) >= need_of(terms)


def fuse(*lists: list[tuple[str, str]]) -> dict[tuple[str, str], float]:
    out: dict[tuple[str, str], float] = {}
    for ranked in lists:
        for rank, key in enumerate(ranked, 1):
            out[key] = out.get(key, 0.0) + 1.0 / (K + rank)
    return out


def boost_of(exact: list[str], text: str) -> float:
    return EXACT_BOOST * sum(1 for t in exact if matcher(t).search(text))


def stamp(value: object) -> str:
    if isinstance(value, dt.datetime):
        moment = value
    elif isinstance(value, str) and value:
        try:
            moment = dt.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            return ''
    else:
        return ''
    moment = moment.replace(tzinfo=dt.timezone.utc) if moment.tzinfo is None else moment.astimezone(dt.timezone.utc)
    return moment.strftime('%Y-%m-%dT%H:%M:%S')


def ordered(scored: dict[tuple[str, str], float], when: dict[tuple[str, str], str]) -> list[tuple[str, str]]:
    keys = sorted(scored)
    keys.sort(key=lambda k: stamp(when.get(k)), reverse=True)
    keys.sort(key=lambda k: scored[k], reverse=True)
    return keys
