import hashlib
import math
import threading
import time
from collections import OrderedDict
from typing import TYPE_CHECKING, Callable

from skopax import brand, clock as clocks
from skopax.auth import sso_email
from skopax.config import MCP_CLIENT_ID, MCP_SCOPE, origin_of
from skopax.messages import msg
from skopax.oidc import OidcError, verify
from skopax.roles import claim_values
from skopax.signin import McpUser, Refused, text_claim

if TYPE_CHECKING:
    from skopax.signin import SignIn
    from skopax.sso import SignOn

__all__ = ['CACHE_MAX', 'CACHE_S', 'ROLE_MISSING', 'Forbidden', 'McpAuth', 'McpUser', 'Unavailable']

CACHE_S = 30
CACHE_MAX = 1000
PAUSE_S = 5
NOTE_S = 60
ROLE_MISSING = 'role-missing'
PROVIDER_DOWN = ('unreachable', 'discovery', 'endpoint')
REFUSALS = {'no-email': ('mcp.no_email', 'mcp.no_email_header'), 'unverified': ('mcp.unverified', 'mcp.unverified_header'),
            'local-account': ('mcp.local_account', 'mcp.local_account_header'), 'disabled': ('mcp.disabled', 'mcp.disabled_header'),
            'not-added': ('mcp.not_allowed', 'mcp.not_allowed_header'), 'domain': ('mcp.not_allowed', 'mcp.not_allowed_header'),
            'unconfirmed': ('mcp.not_allowed', 'mcp.not_allowed_header')}
WHY_REFUSALS = {('unverified', 'claim-missing'): ('mcp.unverified_missing', 'mcp.unverified_missing_header'), ('unverified', 'identity-mismatch'): ('mcp.unverified_missing', 'mcp.unverified_missing_header'),
                ('unconfirmed', 'claim-missing'): ('mcp.unconfirmed_missing', 'mcp.unconfirmed_missing_header'),
                ('unverified', 'account-gone'): ('mcp.unverified_missing', 'mcp.unverified_missing_header'), ('unconfirmed', 'account-gone'): ('mcp.unconfirmed_missing', 'mcp.unconfirmed_missing_header'), ('unconfirmed', 'identity-mismatch'): ('mcp.unconfirmed_missing', 'mcp.unconfirmed_missing_header'),
                ('unconfirmed', 'claim-false'): ('mcp.unconfirmed_false', 'mcp.unconfirmed_false_header'), ('unconfirmed', 'email-missing'): ('mcp.unconfirmed_email', 'mcp.unconfirmed_email_header')}


class Forbidden(Exception):
    def __init__(self, reason: str, description: str | None = None, kind: str | None = None, sub: str = '', email: str = '', why: str | None = None):
        self.detail = reason
        super().__init__(self.detail)
        self.description = description or msg('mcp.no_role_header')
        self.kind = kind
        self.sub = sub
        self.email = email
        self.why = why

    @property
    def wants_scope(self) -> bool:
        return self.kind == ROLE_MISSING


class Unavailable(Exception):
    def __init__(self, reason: str = 'database'):
        self.reason = reason
        super().__init__(reason)

    @property
    def detail(self) -> str:
        return msg({'resolver': 'mcp.roles_unavailable', 'provider': 'mcp.provider_unavailable'}.get(self.reason, 'db.unavailable'))


class McpAuth:
    def __init__(self, settings, signon: 'SignOn', signin: 'SignIn', base_url: str, clock: Callable[[], float] = time.monotonic,
                 sessions_after: Callable[[], float | None] = lambda: None, wall: Callable[[], float] = time.time):
        self.settings = settings
        self.signon = signon
        self.signin = signin
        self.base_url = base_url
        self.clock = clock
        self.sessions_after = sessions_after
        self.wall = wall
        self.refusal: dict | None = None
        self.cache: OrderedDict[str, tuple[float, McpUser, object]] = OrderedDict()
        self.guard = threading.Lock()
        self.paused_until = 0.0
        self.epoch = 0
        self.generations: dict[str, int] = {}

    @property
    def enabled(self) -> bool:
        return self.signon.active()

    def client_id(self) -> str:
        return (self.settings.mcp_client_id or '').strip() or MCP_CLIENT_ID

    def scope(self) -> str:
        return (self.settings.mcp_scope or '').strip() or MCP_SCOPE

    def issuer(self) -> str:
        s = self.settings
        return ((s.mcp_issuer or '').strip() or origin_of(s.sso_authorize_url or '') or (s.sso_issuer or '').strip()).rstrip('/')

    def base(self) -> str:
        return ((self.settings.mcp_resource_url or '').strip() or self.base_url).rstrip('/')

    def resource(self) -> str:
        return f'{self.base()}/mcp'

    def metadata_url(self) -> str:
        return f'{self.base()}/.well-known/oauth-protected-resource'

    def metadata(self) -> dict:
        return {'resource': self.resource(), 'authorization_servers': [self.issuer()], 'scopes_supported': [self.scope()],
                'bearer_methods_supported': ['header'], 'resource_name': brand.product()}

    def challenge(self, error: str | None = None, description: str | None = None, scoped: bool = True) -> str:
        quoted = (description or '').encode('ascii', 'replace').decode('ascii').replace('\\', '\\\\').replace('"', '\\"')
        parts = ([f'error="{error}"'] if error else []) + ([f'error_description="{quoted}"'] if description else [])
        return 'Bearer ' + ', '.join(parts + [f'resource_metadata="{self.metadata_url()}"'] + ([f'scope="{self.scope()}"'] if scoped else []))

    def audiences(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(((self.settings.mcp_audience or '').strip() or self.client_id(), self.resource())))

    def issuers(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(i for i in (self.issuer(), self.signon.provider().endpoints().issuer) if i))

    def issuers_offline(self) -> tuple[str, ...] | None:
        known = self.signon.provider().known_issuer()
        if not known:
            return None
        return tuple(dict.fromkeys(i for i in (self.issuer(), known) if i))

    def user(self, token: str) -> McpUser:
        key = hashlib.sha256(token.encode()).hexdigest()
        hit = self._cached(key)
        if hit is not None:
            self._after_stop(hit[1])
            return hit[0]
        epoch = self._epoch()
        try:
            provider = self.signon.provider()
            claims = verify(token, provider.keys(), issuers=self.issuers(), audiences=self.audiences(), allowed_clients=tuple(self.settings.mcp_allowed_clients or ()))
            issuer = provider.endpoints().issuer
        except OidcError as e:
            if e.reason in PROVIDER_DOWN:
                raise Unavailable('provider') from None
            raise
        self._after_stop(claims.get('iat'))
        required = (self.settings.mcp_required_role or '').strip()
        if required and required not in claim_values(claims, self.settings.sso_roles_claim):
            raise self._forbid(ROLE_MISSING, msg('mcp.role_missing', role=required), msg('mcp.no_role_header'), claims)
        seen = (epoch, self._generation(sso_email(claims)))
        user = self._signed_in(claims, issuer)
        ttl = min(CACHE_S, float(claims['exp']) - time.time())
        if ttl > 0:
            self._keep(key, self.clock() + ttl, user, claims.get('iat'), seen)
        return user

    def _after_stop(self, iat) -> None:
        after = self.sessions_after()
        if after is None:
            return
        if not isinstance(iat, (int, float)) or isinstance(iat, bool) or math.floor(iat) < after:
            raise OidcError('stopped', 'the token was issued before single sign-on was last switched off')

    def _forbid(self, kind: str, detail: str, description: str, claims: dict, why: str | None = None) -> Forbidden:
        self.note(kind)
        return Forbidden(detail, description, kind, text_claim(claims, 'sub'), text_claim(claims, 'email'), why)

    def note(self, kind: str) -> None:
        now = self.wall()
        with self.guard:
            held = self.refusal
            if held is not None and held['kind'] == kind and now - held['when'] < NOTE_S:
                return
            self.refusal = {'kind': kind, 'when': now}

    def last_refusal(self) -> dict | None:
        with self.guard:
            held = self.refusal
        return None if held is None else {'kind': held['kind'], 'at': clocks.stamp(held['when'])}

    def _epoch(self) -> int:
        with self.guard:
            return self.epoch

    def _generation(self, email: str | None) -> int:
        with self.guard:
            return self.generations.get(email or '', 0)

    def _signed_in(self, claims: dict, issuer: str) -> McpUser:
        if self.clock() < self.paused_until:
            raise Unavailable('database')
        try:
            return self.signin.mcp(claims, issuer)
        except Refused as e:
            if e.reason == 'database':
                self.paused_until = self.clock() + PAUSE_S
                raise Unavailable('database') from None
            if e.reason in REFUSALS:
                body, header = WHY_REFUSALS.get((e.reason, e.why)) or REFUSALS[e.reason]
                raise self._forbid(e.reason, msg(body), msg(header), claims, e.why) from None
            raise Unavailable('resolver') from None

    def _cached(self, key: str) -> tuple[McpUser, object] | None:
        with self.guard:
            hit = self.cache.get(key)
            if hit is None:
                return None
            if hit[0] <= self.clock():
                del self.cache[key]
                return None
            self.cache.move_to_end(key)
            return hit[1], hit[2]

    def _keep(self, key: str, until: float, user: McpUser, iat, seen: tuple[int, int]) -> None:
        with self.guard:
            if seen != (self.epoch, self.generations.get(user.email, 0)):
                return
            self.cache[key] = (until, user, iat)
            self.cache.move_to_end(key)
            while len(self.cache) > CACHE_MAX:
                self.cache.popitem(last=False)

    def forget(self, email: str) -> None:
        key = str(email or '').strip().lower()
        with self.guard:
            self.generations[key] = self.generations.get(key, 0) + 1
            for token in [t for t, (_, user, _) in self.cache.items() if user.email == key]:
                del self.cache[token]

    def clear(self) -> None:
        with self.guard:
            self.epoch += 1
            self.cache.clear()
