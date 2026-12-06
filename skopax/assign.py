import logging
import re
import time
from collections.abc import Callable

from skopax import workhours
from skopax.cardlink import card_url, chat_url
from skopax.config import Setting
from skopax.engine import mute_for
from skopax.errkind import Authored, kind as error_kind
from skopax.messages import fold, msg
from skopax.slack import Slack, SlackError, esc, same_person
from skopax.statenotes import was_closed, who_of
from skopax.store import NotFound, Store, iso, utc_now

log = logging.getLogger('skopax.assign')

NAME_LIMIT = 80
WHAT_LIMIT = 200
LOCAL_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._%+-')
HOST_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789.-')
TLD_CHARS = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz')
SENT, SAME, NONE, OFF, FAILED, HELD = 'sent', 'same', 'none', 'off', 'failed', 'held'
HELD_PATH = 'assign'


def plain_email(text: str) -> bool:
    local, at, domain = text.partition('@')
    host, dot, tld = domain.rpartition('.')
    return bool(at and dot and local and host and len(tld) >= 2 and LOCAL_CHARS.issuperset(local) and HOST_CHARS.issuperset(host) and TLD_CHARS.issuperset(tld))


class Invalid(Authored, ValueError):
    pass


def slug(person) -> str:
    text = fold(str(person or '').strip()).split('@')[0]
    return '.'.join(p for p in re.split(r'[^a-z0-9]+', text) if p)


def clean(name) -> str:
    return ' '.join(str(name or '').split())


def people_of(users) -> list[dict]:
    out = []
    for u in users if isinstance(users, list) else []:
        if not isinstance(u, dict) or not u.get('active') or u.get('accountType') != 'atlassian' or not clean(u.get('displayName')):
            continue
        out.append({'name': clean(u['displayName']), 'email': str(u.get('emailAddress') or '').strip() or None})
    return out


class Once:
    def __init__(self, find, name: str):
        self.find = find
        self.name = name
        self.done = False
        self.value = None

    def __call__(self) -> str | None:
        if not self.done:
            self.value = self.find(self.name)
            self.done = True
        return self.value


class Assigner:
    dm = Setting('assign_dm')

    def __init__(self, store: Store, slack: Slack, settings, base: str, notes=None, notices=None, posts=None, by_name=None, clock: Callable[[], float] = time.time):
        self.store = store
        self.clock = clock
        self.by_name = by_name
        self.notes = notes
        self.posts = posts
        self.notices = notices
        self.slack = slack
        self.settings = settings
        self.base = base

    def address(self, name: str, email: str | None, by: str) -> str | None:
        if email:
            return email
        handle, domain = slug(name), by.split('@')[1] if '@' in by else ''
        return f'{handle}@{domain}' if handle and domain else None

    def mine(self, name: str, email: str | None, by: str) -> bool:
        if email:
            return email.strip().lower() == by.strip().lower()
        to = self.address(name, email, by)
        return slug(name) == slug(by) or bool(to and to.lower() == by.lower())

    def recipient(self, name: str, email: str | None, by: str) -> str:
        return by if self.mine(name, email, by) else self.address(name, email, by) or name

    def tell(self, card: dict, name: str, email: str | None, by: str, named=None) -> str:
        if not self.dm or not self.slack.enabled:
            return OFF
        now = self.clock()
        if workhours.holds(card, now, self.settings, by, self.recipient(name, email, by)):
            return self._hold(card, name, email, by, now)
        return self._dm(card, name, email, by, named)

    def _hold(self, card: dict, name: str, email: str | None, by: str, now: float) -> str:
        until = workhours.next_start(now, self.settings)
        try:
            at = (card.get('assigned') if isinstance(card.get('assigned'), dict) else {}).get('at')
            self.store.hold_notice(HELD_PATH, card['key'], until, {'name': name, 'email': email, 'by': by, 'at': at}, part=name)
        except Exception as e:
            log.warning('assignee message for %s was not held for the work hours: %s', card['key'], error_kind(e))
            return FAILED
        try:
            self.store.drop_other_notices(HELD_PATH, card['key'], name)
        except Exception as e:
            log.warning('earlier held assignee messages for %s were not dropped: %s', card['key'], error_kind(e))
        workhours.note_held(self.store, card['key'], until)
        return HELD

    def release(self, row: dict) -> str:
        try:
            card = self.store.anomaly(row['key'])
        except NotFound:
            return workhours.GONE
        name = clean(card.get('owner'))
        held = card.get('assigned') if isinstance(card.get('assigned'), dict) else {}
        mute = mute_for(self.store.load(), row['key'], self.clock())
        said = row.get('payload') or {}
        if not name or not held or slug(name) != slug(row.get('part')) or held.get('at') != said.get('at') or self.mine(name, str(held.get('email') or '').strip() or None, str(held.get('by') or '')) or mute or was_closed(card, mute) or card.get('muted'):
            return workhours.GONE
        by = str(held.get('by') or said.get('by') or '')
        told = self._dm(card, name, str(held.get('email') or '').strip() or None, by)
        return workhours.SENT if told == SENT else workhours.LATER if told == FAILED else workhours.GONE

    def _dm(self, card: dict, name: str, email: str | None, by: str, named=None) -> str:
        if not self.dm or not self.slack.enabled:
            return OFF
        to = self.address(name, email, by)
        mine = self.mine(name, email, by)
        try:
            user = self.slack.user_by_email(to) if to else None
            matched = False
            if user is None and not email and not mine and self.by_name:
                found = (named or Once(self.by_name, name))()
                user = self.slack.user_by_email(found) if found else None
                matched = user is not None
            if user is None or not (email or mine or matched or same_person(name, user['name'])):
                return NONE
            title = (f"#{card['num']} · " if card.get('num') else '') + f"{card.get('svc') or '-'} / {card.get('label') or '?'}"
            what = ' '.join(str(card.get('what') or '').split())
            what = what if len(what) <= WHAT_LIMIT else what[:WHAT_LIMIT - 1] + '…'
            link = card_url(self.base, card['key'], card.get('num'))
            head = msg('assign.dm.mine', title=esc(title)) if mine else msg('assign.dm.other', who=esc(who_of(by)), title=esc(title))
            self.slack.post({'channel': user['id'], 'text': head + (f'\n{esc(what)}' if what else '') + msg('assign.dm.links', link=link, chat=chat_url(self.base, card['key'], card.get('num')))})
        except SlackError as e:
            log.warning('assignee message for %s not sent: %s', card['key'], error_kind(e))
            return FAILED
        return SENT

    def assign(self, key: str, name: str | None, email: str | None, by: str) -> dict:
        name, email = clean(name), str(email or '').strip() or None
        if len(name) > NAME_LIMIT:
            raise Invalid(f'the name is at most {NAME_LIMIT} characters')
        if email and not plain_email(email):
            raise Invalid('that is not an email address')
        before = self.store.anomaly(key)
        if not name:
            rev, card = self.store.set_tagging(key, {'owner': None, 'ownerName': None, 'assigned': None, 'handAssigned': True})
            self.store.add_activity('assign', by, f'assignee removed · {key}', key=key)
            self.notify(before, None, None, by)
            return {'rev': rev, 'owner': None, 'assigned': None, 'dm': None, 'thread': self.noted(key, None, by) if before.get('owner') else False}
        same = slug(before.get('owner')) == slug(name)
        named = Once(self.by_name, name) if self.by_name else None
        assigned = {'by': by, 'at': iso(utc_now())} | ({'email': email} if email else {})
        rev, card = self.store.set_tagging(key, {'owner': name, 'ownerName': None, 'assigned': assigned, 'handAssigned': True})
        self.store.add_activity('assign', by, f'assigned to {name} · {key}', key=key)
        if not same:
            self.notify(before, name, email, by)
        log.info('%s assigned by %s', key, by)
        return {'rev': rev, 'owner': name, 'assigned': assigned, 'dm': SAME if same else self.tell(card, name, email, by, named), 'thread': False if same else self.noted(key, name, by, email, named)}

    def announce(self, before: dict, name: str, email: str | None, by: str) -> None:
        self.notify(before, name, email, by)
        named = Once(self.by_name, name) if self.by_name else None
        try:
            self.tell(self.store.anomaly(before['key']), name, email, by, named)
        except Exception as e:
            log.warning('assignee message for %s not sent: %s', before.get('key'), error_kind(e))
        try:
            self.noted(before['key'], name, by, email, named)
        except Exception as e:
            log.warning('assignee note for %s not sent: %s', before.get('key'), error_kind(e))

    def notify(self, before: dict, name: str | None, email: str | None, by: str) -> None:
        if self.notices is None:
            return
        try:
            self.notices.assigned(before, name, email, by)
        except Exception as e:
            log.warning('assignee notification for %s not saved: %s', before.get('key'), error_kind(e))

    def noted(self, key: str, name: str | None, by: str, email: str | None = None, named=None) -> bool:
        if self.posts is not None:
            self.posts.assigned(key, name, by)
        if self.notes is None:
            return False
        try:
            return self.notes.assigned(key, name, by, self.address(name, email, by) if name else None, bool(email), named, to=self.recipient(name, email, by) if name else by)
        except Exception as e:
            log.warning('assignee note for %s not sent to its thread: %s', key, error_kind(e))
            return False
