from collections.abc import Callable
from urllib.parse import urlsplit

from skopax import causes, information
from skopax.engine import parse_iso
from skopax.investigator.select import FOLD_WINDOW_S
from skopax.investigator.tools import CAUSE_WORD, source_text, term_in

WINDOW_S = FOLD_WINDOW_S
CROWD_MAX = 2
HOST_LABELS_MIN = 3
RESERVED_END = frozenset({'local', 'internal', 'svc', 'localhost', 'cluster', 'localdomain', 'lan', 'home', 'corp', 'intranet', 'invalid', 'test', 'example', 'arpa'})
RESERVED_INSIDE = frozenset({'local', 'internal', 'svc', 'localhost', 'cluster'})
CODE_ROOTS = frozenset({'java', 'javax', 'jdk', 'sun', 'kotlin', 'kotlinx', 'android', 'scala', 'org', 'com', 'net', 'io'})
FILE_ENDINGS = frozenset({'java', 'py', 'js', 'mjs', 'ts', 'tsx', 'jsx', 'kt', 'kts', 'rb', 'php', 'html', 'htm', 'css', 'xml', 'json', 'yaml', 'yml', 'class', 'jar', 'sql',
                          'md', 'txt', 'log', 'conf', 'properties', 'sh', 'groovy', 'gradle', 'cs', 'rs', 'cpp', 'hpp', 'lock'})


def host_like(word: str, own: frozenset[str]) -> str | None:
    token = word.strip('.-_')
    labels = token.split('.')
    if len(labels) < HOST_LABELS_MIN or any(not label for label in labels):
        return None
    last, first = labels[-1], labels[0].lower()
    if not last.isalpha() or len(last) < 2 or last[0].isupper() or last.lower() in RESERVED_END | FILE_ENDINGS or first in CODE_ROOTS:
        return None
    if any(label.lower() in RESERVED_INSIDE for label in labels[1:]) or any(not label[0].isalnum() for label in labels):
        return None
    host = token.lower()
    return None if any(host == name or host.endswith('.' + name) for name in own) else host


def hosts_in(text: str, own: frozenset[str] = frozenset()) -> set[str]:
    return {h for w in CAUSE_WORD.findall(text) if (h := host_like(w, own))}


def own_hosts(base: str) -> frozenset[str]:
    try:
        name = (urlsplit(base).hostname or '').lower()
    except ValueError:
        return frozenset()
    return frozenset({name} if name else ())


def by_hand(card: dict) -> bool:
    return isinstance(card.get('sevSet'), dict) or (bool(card.get('triage')) and card.get('triagedBy') not in (None, '', 'pod'))


def trusted(card: dict) -> bool:
    return (isinstance(card, dict) and not card.get('noteFlagged') and not card.get('recommendFlagged') and not by_hand(card) and card.get(information.MARK) is not True
            and bool(card.get('key')))


def investigated_text(card: dict) -> list[str]:
    out = []
    own = causes.own(card)
    if own and card.get('noteBy') == 'pod':
        out.append(str(own.get('what') or ''))
    try:
        fresh = parse_iso(str(card['assessedAt'])) >= parse_iso(str(card['firstSeen']))
    except (KeyError, TypeError, ValueError):
        fresh = False
    suspects = card.get('suspects')
    if fresh and card.get('recommendBy') == 'pod' and isinstance(suspects, list):
        out += [s for s in suspects if isinstance(s, str)]
    return out


def dependencies(card: dict, own: frozenset[str] = frozenset()) -> set[str]:
    if not trusted(card):
        return set()
    seen = source_text(card)
    return {h for text in investigated_text(card) for h in hosts_in(text, own) if term_in(h, seen)}


def together(a: dict, b: dict) -> bool:
    try:
        return abs(parse_iso(str(a['firstSeen'])) - parse_iso(str(b['firstSeen']))) <= WINDOW_S
    except (KeyError, TypeError, ValueError):
        return False


def shares(a: dict, b: dict, crowd: Callable[[str], int] | None = None, own: frozenset[str] = frozenset()) -> bool:
    try:
        if not (isinstance(a, dict) and isinstance(b, dict)) or a.get('key') == b.get('key') or not together(a, b):
            return False
        common = dependencies(a, own) & dependencies(b, own)
        return any((crowd(h) if crowd else 0) <= CROWD_MAX for h in common)
    except Exception:
        return False


def urgent_after(card: dict, earlier: dict) -> bool:
    return card.get('sev') == 'crit' and earlier.get('sev') != 'crit'
