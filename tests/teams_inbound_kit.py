import time

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from skopax import botauth

SERVICE = 'https://smba.trafficmanager.net/teams/'
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KID = 'kid-one'
NOW = 1_800_000_000


def public(key, kid: str | None = KID, endorsements=('msteams', 'webchat')) -> dict:
    out = {**RSAAlgorithm.to_jwk(key.public_key(), as_dict=True), 'use': 'sig', 'alg': 'RS256'}
    out = {**out, 'kid': kid} if kid is not None else out
    return {**out, 'endorsements': list(endorsements)} if endorsements is not None else out


class Feed:
    def __init__(self, *keys: dict):
        self.keys = list(keys) or [public(KEY)]
        self.calls: list[str] = []
        self.timeouts: list[float | None] = []
        self.jwks_uri = 'https://login.botframework.com/v1/.well-known/keys'

    def __call__(self, url: str, timeout: float | None = None) -> dict:
        self.calls.append(url)
        self.timeouts.append(timeout)
        if url == botauth.METADATA:
            return {'issuer': botauth.ISSUER, 'jwks_uri': self.jwks_uri, 'id_token_signing_alg_values_supported': ['RS256']}
        if url == self.jwks_uri:
            return {'keys': self.keys}
        raise OSError('unexpected address ' + url)


def token(audience: str, service: str = SERVICE, key=KEY, kid: str | None = KID, algorithm: str = 'RS256', issuer: str = botauth.ISSUER, exp: int | None = None, nbf: int | None = None, drop: tuple[str, ...] = (), **extra) -> str:
    now = int(time.time())
    claims = {'iss': issuer, 'aud': audience, 'exp': exp if exp is not None else now + 3600, 'nbf': nbf if nbf is not None else now - 60, 'serviceurl': service} | extra
    claims = {k: v for k, v in claims.items() if v is not None and k not in drop}
    headers = {'kid': kid} if kid is not None else {}
    return jwt.encode(claims, key if algorithm != 'HS256' else 'not-a-secret-just-a-test-value-0123456789', algorithm=algorithm, headers=headers)
