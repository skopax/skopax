import datetime as dt
import re
import uuid

from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.errors import DuplicateKeyError

from skopax import clock

SUMMARY_MAX = 400
TEXT_MAX = 4000
SCOPE_MAX = 10
SCOPE_ITEM = 60
DEFAULT_S = 24 * 3600
LONGEST_S = 7 * 86400
KEPT = 'kept'
OFFERED = 'offered'
LIST_MAX = 200
OFFER_S = 24 * 3600
SENTENCE = re.compile(r'(?<=[.!?])\s')
HEAD_MAX = 200


def stamp(t: float) -> str:
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def epoch(value) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=clock.zone())
    return parsed.timestamp()


def window(starts, ends, at: float) -> tuple[float, float]:
    start, end = epoch(starts), epoch(ends)
    if start is not None and end is not None and end < start:
        start = end = None
    start = at if start is None else start
    if end is None or end <= start:
        end = start + DEFAULT_S
    return start, min(end, start + LONGEST_S)


def who(login) -> str:
    return str(login or '').strip().split('@')[0] or '?'


def head(summary: str) -> str:
    first = SENTENCE.split(' '.join(str(summary or '').split()), maxsplit=1)[0]
    return first[:HEAD_MAX].rstrip(' .') or ''


def until(notice: dict) -> str:
    end = epoch(notice.get('endsAt')) or 0.0
    return f'{clock.date(end)} {clock.label(end)}'


def expired(notice: dict, now: float) -> bool:
    return notice.get('state') == OFFERED and (epoch(notice.get('createdAt')) or 0.0) < now - OFFER_S


def live(notice: dict, now: float) -> bool:
    return notice.get('state') == KEPT and not notice.get('forgottenAt') and (epoch(notice.get('endsAt')) or 0.0) >= now


def shown(doc: dict) -> dict:
    return {k: v for k, v in doc.items() if k in ('id', 'channel', 'rootTs', 'ts', 'permalink', 'by', 'operator', 'summary', 'startsAt', 'endsAt', 'scope', 'language', 'state', 'keptBy', 'createdAt', 'updatedAt',
                                                  'forgottenBy', 'forgottenAt')}


class TeamNotices:
    def __init__(self, db):
        self.coll = db['team_notices']
        self.coll.create_index([('channel', ASCENDING), ('rootTs', ASCENDING)], unique=True)
        self.coll.create_index([('endsAt', DESCENDING)])
        self.reads = db['team_notice_reads']
        self.reads.create_index([('at', ASCENDING)])

    @staticmethod
    def _out(doc: dict | None) -> dict | None:
        if doc is None:
            return None
        out = {k: v for k, v in doc.items() if k != '_id'}
        out['id'] = doc['_id']
        return out

    @staticmethod
    def new_id() -> str:
        return uuid.uuid7().hex

    def add(self, doc: dict, notice_id: str | None = None) -> dict | None:
        at = epoch(doc.get('createdAt')) or 0.0
        self.coll.delete_many({'state': OFFERED, 'createdAt': {'$lt': stamp(at - OFFER_S)}})
        try:
            self.coll.insert_one({'_id': notice_id or self.new_id()} | doc)
        except DuplicateKeyError:
            return None
        return self._out(self.coll.find_one({'channel': doc['channel'], 'rootTs': doc['rootTs']}))

    def reserve_read(self, user, at: float, user_cap: int, hourly_cap: int, window_s: int = 3600) -> bool:
        since = stamp(at - window_s)
        self.reads.delete_many({'at': {'$lt': stamp(at - 2 * window_s)}})
        mine = self.reads.insert_one({'user': str(user or ''), 'at': stamp(at)}).inserted_id
        counted = self.reads_since(since, user), self.reads_since(since)
        if counted[0] > user_cap or counted[1] > hourly_cap:
            self.reads.delete_one({'_id': mine})
            return False
        return True

    def reads_since(self, since: str, user=None) -> int:
        return self.reads.count_documents({'at': {'$gte': since}} | ({'user': str(user or '')} if user is not None else {}))

    def get(self, notice_id: str) -> dict | None:
        return self._out(self.coll.find_one({'_id': str(notice_id)}))

    def of_root(self, channel: str, root: str, now: float) -> dict | None:
        found = self._out(self.coll.find_one({'channel': channel, 'rootTs': root}))
        return None if found is None or expired(found, now) else found

    def revise(self, notice_id: str, fields: dict) -> dict | None:
        return self._out(self.coll.find_one_and_update({'_id': notice_id, 'forgottenAt': None}, {'$set': fields}, return_document=ReturnDocument.AFTER))

    def keep(self, notice_id: str, login: str, at: str) -> dict | None:
        fresh = stamp((epoch(at) or 0.0) - OFFER_S)
        found = self.coll.find_one_and_update({'_id': notice_id, 'state': OFFERED, 'forgottenAt': None, 'createdAt': {'$gte': fresh}}, {'$set': {'state': KEPT, 'keptBy': login, 'updatedAt': at}}, return_document=ReturnDocument.AFTER)
        return self._out(found)

    def forget(self, notice_id: str, login: str, at: str) -> dict | None:
        found = self.coll.find_one_and_update({'_id': notice_id, 'forgottenAt': None}, {'$set': {'forgottenBy': login, 'forgottenAt': at, 'updatedAt': at}}, return_document=ReturnDocument.AFTER)
        return self._out(found)

    def overlapping(self, since: float, until_: float, limit: int, planned: bool = False) -> list[dict]:
        query = {'state': KEPT, 'forgottenAt': None, 'startsAt': {'$lte': stamp(until_)}, 'endsAt': {'$gte': stamp(since)}} | ({'maintenance': True, 'explicitWindow': True} if planned else {})
        return [self._out(d) for d in self.coll.find(query, sort=[('updatedAt', DESCENDING), ('_id', DESCENDING)], limit=limit)]

    def recent(self, since: float, limit: int = LIST_MAX, text: str = '', forgotten: bool = False, offered_at: float | None = None) -> list[dict]:
        states = [KEPT] + ([OFFERED] if offered_at is not None else [])
        query = {'state': {'$in': states}, 'endsAt': {'$gte': stamp(since)}} | ({} if forgotten else {'forgottenAt': None})
        rows = [self._out(d) for d in self.coll.find(query, sort=[('startsAt', DESCENDING), ('_id', DESCENDING)], limit=LIST_MAX)]
        rows = [r for r in rows if offered_at is None or not expired(r, offered_at)]
        needle = ' '.join(str(text or '').lower().split())
        if needle:
            rows = [r for r in rows if needle in ' '.join([str(r.get('summary') or ''), *(r.get('scope') or [])]).lower()]
        return rows[:limit]
