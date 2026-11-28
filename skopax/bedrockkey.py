import asyncio
import logging
import threading
import time
from collections.abc import Callable

from skopax.adminsecret import COLLECTION, REFRESH_S
from skopax.aikey import TestBusy, UnknownConnection
from skopax.ai import bedrock_ai, compat_ai
from skopax.ai.bedrock_ai import Connection
from skopax.ai.compat_ai import Refused
from skopax.errkind import kind
from skopax.messages import msg
from skopax.sealer import Sealer
from skopax.store import iso, utc_now

log = logging.getLogger('skopax.bedrock')

BEDROCK_ID = 'bedrock.'
OTHER_IDS = ('compat.', 'vertex.')
TEST_CAP_S = 60
TEST_KEYS = ('ok', 'tools', 'summary', 'models', 'ms')


class BedrockConnections:
    def __init__(self, db, sealer: Callable[[], Sealer], stored_key: Callable[[], str | None], tunables, make: Callable[..., object] | None = None,
                 clock: Callable[[], float] = time.monotonic, every: float = REFRESH_S):
        self.col = db[COLLECTION]
        self.sealer = sealer
        self.stored_key = stored_key
        self.tunables = tunables
        self.make = make or bedrock_ai.client_for
        self.clock = clock
        self.every = every
        self._held: dict[str, Connection] = {}
        self.changed: Callable[[], None] = lambda: None
        self.taken: Callable[[str], bool] = lambda name: False
        self._lost: set[str] = set()
        self._dropped: set[str] = set()
        self._clashed: set[str] = set()
        self._write = threading.Lock()
        self._testing: threading.Thread | None = None
        self._test_guard = threading.Lock()

    def refresh(self) -> None:
        with self._write:
            self._load()

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(self.every)
            try:
                await asyncio.to_thread(self.refresh)
            except Exception as e:
                log.warning('the stored Amazon Bedrock connections were not read again, keeping the last state: %s', kind(e))

    def _open(self, name: str, sealed) -> tuple[tuple[str, str, str], bool]:
        if not sealed:
            return ('', '', ''), False
        current = self.sealer()
        plain = current.open(sealed)
        if plain is None:
            previous = self.stored_key()
            plain = Sealer(previous).open(sealed) if previous else None
            if plain is not None and current.enabled and self.col.update_one({'_id': BEDROCK_ID + name, 'value': sealed}, {'$set': {'value': current.seal(plain)}}).modified_count:
                log.info('the stored credentials of the Amazon Bedrock connection %s were sealed again with the current secret key', name)
        found = None if plain is None else bedrock_ai.opened(plain)
        if found is None:
            if name not in self._lost:
                log.warning('%s', msg('bedrock.unreadable', name=name))
            return ('', '', ''), True
        return found, False

    def _load(self) -> None:
        out: dict[str, Connection] = {}
        dropped: set[str] = set()
        clashed: set[str] = set()
        for doc in self.col.find({'_id': {'$regex': '^bedrock[.]'}}):
            name = str(doc['_id'])[len(BEDROCK_ID):]
            if any(self.col.find_one({'_id': other + name}, {'_id': 1}) is not None for other in OTHER_IDS):
                clashed.add(name)
                if name not in self._clashed:
                    log.warning('%s', msg('bedrock.name_clash', name=name[:40]))
                continue
            try:
                compat_ai.checked_name(name)
                region = bedrock_ai.checked_region(doc.get('region'))
                models = bedrock_ai.checked_models(doc.get('models') or [])
            except Refused as e:
                dropped.add(name)
                if name not in self._dropped:
                    log.warning('a stored Amazon Bedrock connection was left out (%r): %s', name[:40], e.text)
                continue
            (key_id, secret, token), lost = self._open(name, doc.get('value'))
            test = doc.get('lastTest')
            out[name] = Connection(name, region, key_id, secret, token, models, doc.get('updatedBy') if isinstance(doc.get('updatedBy'), str) else None,
                                   doc.get('updatedAt') if isinstance(doc.get('updatedAt'), str) else None, test if isinstance(test, dict) else None, lost or not (key_id and secret))
        self._lost = {n for n, c in out.items() if c.unreadable}
        self._dropped = dropped
        self._clashed = clashed
        before = self.shape()
        self._held = out
        if self.shape() != before:
            bedrock_ai.forget(self, set(out))
            try:
                self.changed()
            except Exception as e:
                log.warning('the settings were not applied again after the Amazon Bedrock connections changed: %s', kind(e))

    def shape(self) -> tuple:
        return tuple(sorted((n, c.region, tuple(m.id for m in c.models), c.unreadable) for n, c in self._held.items()))

    def all(self) -> list[Connection]:
        return sorted(self._held.values(), key=lambda c: c.name)

    def get(self, name: str) -> Connection | None:
        return self._held.get(name)

    def views(self) -> list[dict]:
        return [c.view() for c in self.all()]

    def clashes(self) -> list[str]:
        return sorted(self._clashed)

    def unreadable(self) -> list[str]:
        return [c.name for c in self.all() if c.unreadable]

    def _secrets(self, stored: Connection | None, credentials: object) -> tuple[str, str, str]:
        typed = credentials if isinstance(credentials, dict) else {}
        key_id, secret, token = typed.get('keyId'), typed.get('secret'), typed.get('token')
        given = [v for v in (key_id, secret) if isinstance(v, str) and v.strip()]
        if given:
            return bedrock_ai.checked_pair(key_id, secret, token)
        if stored is None or not stored.credentials_set:
            raise Refused(msg('bedrock.credentials_needed'))
        if isinstance(token, str) and token.strip():
            return stored.key_id, stored.secret, bedrock_ai.checked_token(token)
        return stored.key_id, stored.secret, stored.token

    def _candidate(self, name: str, body: dict, stored: Connection | None, by: str | None) -> tuple[Connection, bool]:
        region = bedrock_ai.checked_region(body.get('region') if body.get('region') is not None else stored.region if stored is not None else None)
        models = bedrock_ai.checked_models(body['models']) if body.get('models') is not None else stored.models if stored is not None else ()
        credentials = body.get('credentials')
        key_id, secret, token = self._secrets(stored, credentials)
        typed = isinstance(credentials, dict) and any(isinstance(credentials.get(k), str) and credentials[k].strip() for k in ('keyId', 'secret', 'token'))
        fresh = typed or stored is None or (stored.region, stored.models) != (region, models)
        return Connection(name, region, key_id, secret, token, models, by, iso(utc_now()), None if fresh else stored.last_test), fresh

    def put(self, name: str, body: dict, by: str) -> dict:
        name = compat_ai.checked_name(name)
        if self.taken(name):
            raise Refused(msg('bedrock.name_taken'))
        doc_id = BEDROCK_ID + name
        with self._write:
            stored = self._held.get(name)
            if body.get('region') is None or (body.get('credentials') is None and stored is None):
                raise Refused(msg('bedrock.invalid'))
            found, fresh = self._candidate(name, body, stored, by)
            before = self.col.find_one({'_id': doc_id})
            value = self.sealer().seal(bedrock_ai.sealed_of(found))
            listed = [{'id': m.id, 'bedrockId': m.bedrock_id, 'input': m.input, 'output': m.output, 'cacheRead': m.cache_read, 'cacheWrite': m.cache_write} for m in found.models]
            doc = ({'_id': doc_id, 'region': found.region, 'models': listed, 'updatedBy': by, 'updatedAt': found.at, 'value': value}
                   | ({'lastTest': found.last_test} if found.last_test is not None else {}))
            self.col.replace_one({'_id': doc_id}, doc, upsert=True)
            moved = {'oldRegion': before.get('region'), 'newRegion': found.region} if before and before.get('region') != found.region else {}
            self.tunables.write_change(doc_id, 'set' if before is not None else None, 'set', by, secret=True, **moved)
            self._load()
        return self._held[name].view()

    def delete(self, name: str, by: str) -> bool:
        doc_id = BEDROCK_ID + name
        with self._write:
            gone = bool(self.col.delete_one({'_id': doc_id}).deleted_count)
            if gone:
                self.tunables.write_change(doc_id, 'set', None, by, secret=True)
            self._load()
        return gone

    def _record(self, name: str, outcome: dict) -> None:
        with self._write:
            self.col.update_one({'_id': BEDROCK_ID + name}, {'$set': {'lastTest': {k: outcome[k] for k in TEST_KEYS} | {'at': iso(utc_now())}}})
            self._load()

    def test(self, name: str, body: dict | None, used: Callable[[], None] | None = None) -> dict:
        body = body or {}
        name = compat_ai.checked_name(name)
        stored = self.get(name)
        typed = any(body.get(k) is not None for k in ('region', 'credentials', 'models'))
        if stored is None and not typed:
            raise UnknownConnection(name)
        found, _ = self._candidate(name, body, stored, None)
        if not found.models:
            return {'ok': False, 'tools': False, 'summary': msg('bedrock.test_no_model_set'), 'ms': 0}
        box: dict = {}
        done = threading.Event()

        def go() -> None:
            client = None
            try:
                client = self.make(found, timeout=bedrock_ai.TEST_TIMEOUT_S, retries=0)
                box['out'] = bedrock_ai.probe(client, found)
            except BaseException as e:
                box['out'] = {'ok': False, 'tools': False, 'summary': msg('bedrock.test_failed'), 'models': [], 'error': e}
            finally:
                closing = getattr(client, 'close', None)
                if callable(closing):
                    try:
                        closing()
                    except Exception as e:
                        log.info('the connection test client did not close: %s', kind(e))
                with self._test_guard:
                    if self._testing is threading.current_thread():
                        self._testing = None
                done.set()

        with self._test_guard:
            if self._testing is not None and self._testing.is_alive():
                raise TestBusy('bedrock.')
            if not typed and used is not None:
                used()
            began = self.clock()
            self._testing = threading.Thread(target=go, name='bedrock-test', daemon=True)
            self._testing.start()
        if not done.wait(TEST_CAP_S):
            log.info('the connection test of %s did not finish within %g s', name, TEST_CAP_S)
            return {'ok': False, 'tools': False, 'summary': msg('bedrock.test_timeout'), 'ms': int(TEST_CAP_S * 1000)}
        out = box['out']
        error = out.pop('error', None)
        if error is not None:
            log.info('the connection test of %s failed: %s', name, kind(error))
        out = out | {'ms': max(0, int((self.clock() - began) * 1000))}
        if not typed and stored is not None:
            self._record(name, out)
        return out
