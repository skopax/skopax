import logging
from collections.abc import Callable

from pymongo.errors import PyMongoError

from skopax.errkind import kind
from skopax.users import Users

log = logging.getLogger('skopax.identities')


class IdentityPass:
    def __init__(self, users: Users, known: Callable[[], tuple[str, ...]], forget: Callable[[str], None] = lambda email: None):
        self.users = users
        self.known = known
        self.forget = forget
        self.done: tuple[str, ...] | None = None

    def run(self) -> None:
        known = self.known()
        if not known or self.done == known:
            return
        try:
            gone = self.users.clear_shared_identities(known)
        except PyMongoError as e:
            log.warning('Stored single sign-on identities were not normalised (%s); this is tried again.', kind(e))
            return
        for email in gone or ():
            self.forget(email)
        self.done = known


def after_refresh_of(heal: Callable[[], None], normalise: Callable[[], None]) -> Callable[[], None]:
    def run() -> None:
        failed: Exception | None = None
        try:
            heal()
        except Exception as e:
            failed = e
        try:
            normalise()
        except Exception as e:
            log.warning('The single sign-on identity pass failed (%s)', kind(e))
            failed = failed or e
        if failed is not None:
            raise failed
    return run
