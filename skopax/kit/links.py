import re

from skopax.kit.urls import split_url

LINK_MAX = 2000
UNSENDABLE = re.compile(r'[^\x21-\x7e]')


def sendable(url: object) -> bool:
    text = str(url or '').strip()
    if not text or len(text) > LINK_MAX or UNSENDABLE.search(text):
        return False
    parts = split_url(text)
    if parts is None:
        return False
    return parts.scheme == 'https' and bool(parts.hostname) and '@' not in parts.netloc
