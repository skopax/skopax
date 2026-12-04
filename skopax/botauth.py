import logging
import threading
import time
import urllib.parse
from collections.abc import Callable, Sequence

import jwt

from skopax.errkind import kind as error_kind
from skopax.oidc import FETCH_ERRORS, OidcError
from skopax.remote import HttpError, Transport, Unreachable, call, sender

log = logging.getLogger('skopax.botauth')

METADATA = 'https://login.botframework.com/v1/.well-known/openidconfiguration'
KEYS_HOST = 'login.botframework.com'
ISSUER = 'https://api.botframework.com'
ENDORSEMENT = 'msteams'
SERVICE_CLAIM = 'serviceurl'
ALGORITHM = 'RS256'
LEEWAY_S = 300
KEYS_TTL_S = 23 * 3600
STALE_MAX_S = 2 * 86400
UNKNOWN_KID_RETRY_S = 300
FAILED_RETRY_S = 60
ABORT_COOLDOWN_S = 30
REQUIRED = ['exp', 'nbf', 'iss', 'aud']
PUBLIC_SERVICE_HOSTS = ('smba.trafficmanager.net',)


FETCH_TIMEOUT_S = 3
FETCH_LIMIT = 1 << 20
MIN_FETCH_S = 0.3
PLAIN = sender(follow=False)


def fetcher(transport: Transport | None = None) -> Callable[..., dict]:
    carrier = transport or PLAIN

    def fetch(url: str, timeout: float = FETCH_TIMEOUT_S) -> dict:
        body = call(carrier, 'GET', url, timeout=min(timeout, FETCH_TIMEOUT_S), limit=FETCH_LIMIT).body
        if not isinstance(body, dict):
            raise BotAuthError('fetch')
        return body

    return fetch


class BotAuthError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def keys_url(doc: object) -> str:
    url = doc.get('jwks_uri') if isinstance(doc, dict) else None
    try:
        parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
        host = (parts.hostname or '').lower() if parts is not None else ''
        port = parts.port if parts is not None else None
    except ValueError:
        raise BotAuthError('keys-address') from None
    if parts is None or parts.scheme != 'https' or host != KEYS_HOST or port is not None or '@' in parts.netloc or parts.fragment:
        raise BotAuthError('keys-address')
    return url


def read_keys(doc: object) -> dict[str, tuple[object, list[str]]]:
    entries = doc.get('keys') if isinstance(doc, dict) else None
    found: dict[str, tuple[object, list[str]]] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or entry.get('kty') != 'RSA' or entry.get('use', 'sig') != 'sig' or entry.get('alg', ALGORITHM) != ALGORITHM or not isinstance(entry.get('kid'), str):
            continue
        given = entry.get('endorsements')
        endorsements = [e for e in given if isinstance(e, str)] if isinstance(given, list) else []
        try:
            found[entry['kid']] = (jwt.PyJWK(entry, algorithm=ALGORITHM).key, endorsements)
        except (jwt.PyJWTError, ValueError, TypeError, KeyError):
            continue
    return found


class BotKeys:
    def __init__(self, fetch: Callable[..., dict] | None = None, clock: Callable[[], float] = time.monotonic):
        self.fetch = fetch or fetcher()
        self.clock = clock
        self.keys: dict[str, tuple[object, list[str]]] = {}
        self.loaded_at: float | None = None
        self.tried_at: float | None = None
        self.before: float | None = None
        self.paused_until: float | None = None
        self.failing = False
        self.loading = False
        self.lock = threading.Lock()

    def key_for(self, kid: str, within: float | None = None) -> tuple[object, list[str]]:
        now = self.clock()
        with self.lock:
            found = self._pick(kid, now)
            go = found is None and (within is None or within > MIN_FETCH_S) and self._claim(now, True)
        stopped = False
        if go:
            stopped = not self._load(now, within)
            with self.lock:
                found = self._pick(kid, self.clock())
        if found is None:
            raise BotAuthError('deadline' if stopped else 'key')
        return found

    def refresh(self) -> bool:
        now = self.clock()
        with self.lock:
            go = self._claim(now, False)
        if go:
            self._load(now)
        return go

    def _claim(self, now: float, unknown: bool) -> bool:
        due = self.loaded_at is None or now - self.loaded_at >= KEYS_TTL_S
        if self.loading or not (due or unknown):
            return False
        if self.paused_until is not None and now < self.paused_until:
            return False
        wait = FAILED_RETRY_S if due else UNKNOWN_KID_RETRY_S
        if self.tried_at is not None and now - self.tried_at < wait:
            return False
        self.before, self.loading, self.tried_at = self.tried_at, True, now
        return True

    def _pick(self, kid: str, now: float):
        usable = self.loaded_at is not None and now - self.loaded_at < STALE_MAX_S
        return self.keys.get(kid) if usable else None

    def _load(self, now: float, within: float | None = None) -> bool:
        if within is None:
            self._fetch(now, None)
            return True
        ends = time.monotonic() + within
        done = threading.Event()

        def work() -> None:
            try:
                self._fetch(now, ends)
            except Exception as e:
                log.warning('the Bot Framework signing keys were not fetched: %s', error_kind(e))
            finally:
                done.set()

        threading.Thread(target=work, name='bot-keys', daemon=True).start()
        if done.wait(max(0.0, within)):
            return True
        with self.lock:
            if self.loading:
                self.tried_at = self.before
                self.paused_until = self.clock() + ABORT_COOLDOWN_S
        return False

    def _fetch(self, now: float, ends: float | None) -> None:
        found = None

        def left() -> float:
            return FETCH_TIMEOUT_S if ends is None else min(FETCH_TIMEOUT_S, max(MIN_FETCH_S, ends - time.monotonic()))

        try:
            found = read_keys(self.fetch(keys_url(self.fetch(METADATA, left())), left()))
            if not found:
                raise BotAuthError('keys-empty')
        except (BotAuthError, OidcError, HttpError, Unreachable, *FETCH_ERRORS) as e:
            found = None
            with self.lock:
                if not self.failing:
                    log.warning('the Bot Framework signing keys could not be fetched (%s), keeping the last good keys while they are under two days old', error_kind(e))
                self.failing = True
                self.tried_at = self.clock()
        finally:
            with self.lock:
                if found is not None:
                    self.keys, self.loaded_at, self.failing = found, now, False
                self.loading = False


def bearer_of(authorization: str | None) -> str | None:
    parts = str(authorization or '').split(' ')
    return parts[1] if len(parts) == 2 and parts[0].lower() == 'bearer' and parts[1] and parts[1].isascii() else None


def verify(token: str, audiences: Sequence[str], service_url: str, keys: BotKeys, within: float | None = None) -> dict:
    if isinstance(audiences, str) or not audiences:
        raise BotAuthError('audience')
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError:
        raise BotAuthError('malformed') from None
    if header.get('alg') != ALGORITHM or not isinstance(header.get('kid'), str):
        raise BotAuthError('algorithm')
    key, endorsements = keys.key_for(header['kid'], within)
    if ENDORSEMENT not in endorsements:
        raise BotAuthError('endorsement')
    try:
        claims = jwt.decode(token, key, algorithms=[ALGORITHM], audience=list(audiences), issuer=ISSUER, leeway=LEEWAY_S, options={'require': REQUIRED})
    except jwt.ExpiredSignatureError:
        raise BotAuthError('expired') from None
    except jwt.ImmatureSignatureError:
        raise BotAuthError('not-yet-valid') from None
    except jwt.InvalidAudienceError:
        raise BotAuthError('audience') from None
    except jwt.InvalidIssuerError:
        raise BotAuthError('issuer') from None
    except (jwt.PyJWTError, ValueError, TypeError):
        raise BotAuthError('signature') from None
    if not isinstance(claims.get('aud'), str):
        raise BotAuthError('audience')
    claimed = claims.get(SERVICE_CLAIM)
    if not isinstance(claimed, str) or not claimed or claimed.rstrip('/') != str(service_url or '').rstrip('/'):
        raise BotAuthError('service-url')
    return claims


def public_service(url: str | None, service_of: Callable[[object], str | None]) -> str | None:
    found = service_of(url) if url else None
    if found is None:
        return None
    return found if urllib.parse.urlsplit(found).hostname in PUBLIC_SERVICE_HOSTS else None
