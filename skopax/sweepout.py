import base64
import binascii
import contextlib
import datetime as dt
import logging
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from urllib.parse import quote

import bson
from bson import Binary
from pymongo.errors import PyMongoError

from skopax import clock, information, partmail
from skopax.actors import SYSTEM
from skopax.cardlink import card_url
from skopax.contract import CLEAR_OUTCOMES, Check, Cleared, Digest, InstanceInfo, Plugin, Sweep
from skopax.engine import AUTO_RESOLVED_BY, SHOTS, draft_current, iso, mute_for, parse_iso
from skopax.errkind import kind
from skopax.investigator.tools import IMAGE_MAX_BYTES, IMAGE_TYPES, shot_facts
from skopax.messages import msg
from skopax.postdeploy import SERVER_BY
from skopax.slack import SlackError, cut_words, esc
from skopax.store import PLUGIN_NO_INSTANCE, Conflict, NotFound, new_id
from skopax.tagreport import open_link

log = logging.getLogger('skopax.sweepout')

SHOTS_MAX = 20
POSTS_MAX = 3
POST_TEXT_MAX = 3000
THREAD_PICTURES = 8
REPLY_PICTURES = 3
CARD_SHOTS = 3
MEMOS_MAX = 200
MEMO_KEY_MAX = 300
MEMO_BYTES = 4 * 1024 * 1024
TITLE_MAX = 300
LINE_MAX = 500
LABEL_MAX = 200
HANDLED = ('handled', 'progress')
BULLET = '\u2022'
DOT = ' \u00b7 '
DIGEST = 'page-digest'
CHECK_DIGEST = 'check-digest'
CHECK_DIGEST_MAIL = 'check-digest-mail'
DIGEST_LINES_MAX = 50
DIGEST_GAP_S = 3600
CLEARED_MAX = 200
CLEAR_NOTE_MAX = 500
CLEAR_NOTE = 'clearNote'
OPEN_TRIAGE = (None, 'dived')


class Malformed(Exception):
    def __init__(self, what: str):
        super().__init__(what)
        self.what = what


def counted(n: int, one: str, many: str) -> str:
    return f'{n} {one if n == 1 else many}'


def filled(value: object) -> bool:
    return isinstance(value, str) and value != ''


def whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def flat(text: str) -> str:
    return ' '.join(text.split())


def shot_of(item: object) -> dict | None:
    if not isinstance(item, dict) or not filled(item.get('key')) or item.get('media_type') not in IMAGE_TYPES or not isinstance(item.get('data'), str):
        return None
    try:
        data = base64.b64decode(item['data'], validate=True)
    except (binascii.Error, ValueError):
        return None
    if not data or len(data) > IMAGE_MAX_BYTES:
        return None
    return {'key': item['key'], 'mime': item['media_type'], 'data': data, 'facts': shot_facts(item)}


def shots_of(raw: object, dropped: list[str]) -> list[dict | None]:
    if not isinstance(raw, list):
        raise Malformed('shot')
    out: list[dict | None] = []
    bad = over = taken = 0
    for item in raw:
        found = shot_of(item)
        if found is None:
            bad += 1
        elif taken >= SHOTS_MAX:
            over += 1
            found = None
        else:
            taken += 1
        out.append(found)
    if bad:
        dropped.append(counted(bad, 'malformed shot', 'malformed shots'))
    if over:
        dropped.append(f"{counted(over, 'shot', 'shots')} over the {SHOTS_MAX} per pass")
    return out


def lines_of(raw: object) -> list[dict] | None:
    if not isinstance(raw, list) or not all(isinstance(x, dict) and filled(x.get('key')) and isinstance(x.get('text'), str) for x in raw):
        return None
    return [{'key': x['key'], 'text': x['text']} for x in raw]


def post_of(item: object, shots: int) -> tuple[dict | None, int]:
    if not isinstance(item, dict) or not isinstance(item.get('title', ''), str):
        return None, 0
    keys, lines, replies = item.get('keys', []), lines_of(item.get('lines', [])), item.get('replies', [])
    if not isinstance(keys, list) or not all(filled(k) for k in keys) or lines is None or not isinstance(replies, list):
        return None, 0
    kept, outside = [], 0
    for r in replies:
        picked = r.get('shots', []) if isinstance(r, dict) else None
        if not isinstance(r, dict) or not filled(r.get('key')) or not isinstance(r.get('text'), str) or not isinstance(picked, list) or not all(whole(i) for i in picked):
            return None, 0
        inside = [i for i in dict.fromkeys(picked) if 0 <= i < shots]
        outside += len(picked) - len([i for i in picked if 0 <= i < shots])
        kept.append({'key': r['key'], 'text': r['text'], 'shots': inside})
    return {'keys': list(dict.fromkeys(keys)), 'title': item.get('title', ''), 'lines': lines, 'replies': kept}, outside


def posts_of(raw: object, shots: int, dropped: list[str]) -> list[dict]:
    if not isinstance(raw, list):
        raise Malformed('post')
    out, bad, outside = [], 0, 0
    for item in raw:
        found, missed = post_of(item, shots)
        outside += missed
        if found is None:
            bad += 1
        else:
            out.append(found)
    if bad:
        dropped.append(counted(bad, 'malformed post', 'malformed posts'))
    if len(out) > POSTS_MAX:
        dropped.append(f"{counted(len(out) - POSTS_MAX, 'post', 'posts')} over the {POSTS_MAX} per pass")
    if outside:
        dropped.append(f"{counted(outside, 'picture index', 'picture indexes')} outside the shots")
    return out[:POSTS_MAX]


def memos_of(raw: object, storable: Callable[[object], bool], dropped: list[str]) -> dict[str, dict]:
    if not isinstance(raw, dict):
        raise Malformed('memo')
    out: dict[str, dict] = {}
    big = over = 0
    for key, value in raw.items():
        if not filled(key) or len(key) > MEMO_KEY_MAX or not key.isprintable() or not isinstance(value, dict) or not storable(value):
            raise Malformed('memo')
        if len(bson.encode(value)) > MEMO_BYTES:
            big += 1
        elif len(out) >= MEMOS_MAX:
            over += 1
        else:
            out[key] = value
    if big:
        dropped.append(f"{counted(big, 'memo', 'memos')} over {MEMO_BYTES // (1024 * 1024)} MB")
    if over:
        dropped.append(f"{counted(over, 'memo', 'memos')} over the {MEMOS_MAX} per pass")
    return out


def digest_of(raw: object, dropped: list[str]) -> Digest | None:
    if raw is None:
        return None
    if not isinstance(raw, Digest) or not isinstance(raw.title, str) or not isinstance(raw.lines, (tuple, list)) or not all(isinstance(x, str) for x in raw.lines):
        raise Malformed('digest')
    if not isinstance(raw.tags, (tuple, list)) or not all(isinstance(x, str) for x in raw.tags):
        raise Malformed('digest')
    lines = [flat(x) for x in raw.lines if flat(x)]
    if len(lines) > DIGEST_LINES_MAX:
        dropped.append(f"{counted(len(lines) - DIGEST_LINES_MAX, 'digest line', 'digest lines')} over the {DIGEST_LINES_MAX} per pass")
    named = tuple(dict.fromkeys(t.strip() for t in raw.tags if t.strip()))
    return Digest(raw.title, tuple(lines[:DIGEST_LINES_MAX]), named) if lines else None


def cleared_of(raw: object, dropped: list[str]) -> dict[str, Cleared]:
    if not isinstance(raw, dict):
        raise Malformed('cleared')
    out: dict[str, Cleared] = {}
    over = 0
    for key, said in raw.items():
        if not filled(key) or not isinstance(said, Cleared) or not isinstance(said.note, str) or said.outcome not in ('',) + CLEAR_OUTCOMES:
            raise Malformed('cleared')
        note = cut_words(flat(said.note), CLEAR_NOTE_MAX)
        if not note and not said.outcome:
            continue
        if len(out) >= CLEARED_MAX:
            over += 1
            continue
        out[key] = Cleared(note, said.outcome)
    if over:
        dropped.append(f"{counted(over, 'cleared note', 'cleared notes')} over the {CLEARED_MAX} per pass")
    return out


def outputs_of(sweep: Sweep, storable: Callable[[object], bool]) -> tuple[list[dict | None], list[dict], dict[str, dict], Digest | None, dict[str, Cleared], list[str]]:
    dropped: list[str] = []
    shots = shots_of(sweep.shots, dropped)
    posts = posts_of(sweep.posts, len(shots), dropped)
    memos = memos_of(sweep.memos, storable, dropped)
    digest = digest_of(sweep.digest, dropped)
    cleared = cleared_of(sweep.cleared, dropped)
    return shots, posts, memos, digest, cleared, dropped


def just_cleared(card: dict | None, at: str, owns: Callable[[dict], bool]) -> bool:
    return card is not None and owns(card) and card.get('status') == 'cleared' and card.get('clearedAt') == at and not card.get('expired')


def mark_cleared(state: dict, plugin: Plugin, cleared: dict[str, Cleared], keymap: dict[str, str], now: float, owns: Callable[[dict], bool]) -> list[str]:
    at = iso(now)
    cards = {a['key']: a for a in state.get('anomalies') or [] if isinstance(a, dict) and isinstance(a.get('key'), str)}
    out = []
    for raw, said in cleared.items():
        key = keymap.get(raw, raw)
        card = cards.get(key)
        if not just_cleared(card, at, owns):
            continue
        resolves = bool(said.outcome) and card.get('triage') in OPEN_TRIAGE
        if not said.note and not resolves:
            continue
        card[CLEAR_NOTE] = {'by': plugin.name, 'plugin': plugin.id, 'at': at} | ({'text': said.note} if said.note else {}) | ({'outcome': said.outcome} if resolves else {})
        if resolves:
            card.update(triage='handled', triagedBy=AUTO_RESOLVED_BY, triagedAt=at, resolution={'kind': said.outcome, 'by': plugin.name, 'via': SYSTEM, 'at': at})
        out.append(key)
    return out


def quiet(card: dict, state: dict, now: float) -> bool:
    return bool(card.get('status') != 'open' or card.get('muted') or card.get('parent') or card.get('triage') in HANDLED or (card.get('autoSend') or {}).get('holdBy')
                or mute_for(state, card['key'], now))


def posted(card: dict) -> bool:
    at = (card.get('slackPost') or {}).get('at')
    return bool(at and at >= (card.get('firstSeen') or ''))


class Outputs:
    def __init__(self, store, slack, attacher, base_url: str, cap: Callable[[], int], clock: Callable[[], float] = time.time, auto: Callable[[], bool] = lambda: True,
                 posting: Callable[[list[str]], AbstractContextManager] = lambda keys: contextlib.nullcontext(), mail: partmail.PartMail | None = None):
        self.store = store
        self.mail = mail
        self.unknown_told: set[tuple[str, str]] = set()
        self.posting = posting
        self.slack = slack
        self.attacher = attacher
        self.base = base_url.rstrip('/')
        self.cap = cap
        self.clock = clock
        self.auto = auto

    def shots(self, plugin: Plugin, check: Check, info: InstanceInfo | None, sweep: Sweep, keymap: dict[str, str]) -> list[dict | None]:
        found = list(sweep.shots)
        if not any(found):
            return [None] * len(found)
        cap = int(self.cap())
        try:
            used = self.store.screenshots_since(dt.datetime.fromtimestamp(clock.midnight(self.clock()), dt.timezone.utc))
        except PyMongoError as e:
            log.warning('the shots of pass %s were not stored: %s', check.id, kind(e))
            return [None] * len(found)
        out: list[dict | None] = []
        over = 0
        for item in found:
            if item is not None and used >= cap:
                over += 1
                item = None
            entry = None if item is None else self._store(plugin, check, info, item, keymap)
            used += entry is not None
            out.append(entry)
        if over:
            log.warning('%s', msg('sweeps.outputs_dropped', check=check.id, what=f"{counted(over, 'shot', 'shots')} over the daily cap of {cap}"))
        return out

    def _store(self, plugin: Plugin, check: Check, info: InstanceInfo | None, item: dict, keymap: dict[str, str]) -> dict | None:
        facts = {k: v for k, v in item['facts'].items() if k != 'blockedHosts'}
        at = facts.pop('at', None) or iso(self.clock())
        key = keymap.get(item['key'], item['key'])
        shot_id = new_id()
        data = item['data']
        try:
            self.store.add_screenshot({'_id': shot_id, 'runId': None, 'keys': [key], 'plugin': plugin.id, 'check': check.id, 'instance': PLUGIN_NO_INSTANCE if info is None else info.name,
                                       **facts, 'at': at, 'size': len(data), 'mime': item['mime'], 'data': Binary(data), 'atDt': dt.datetime.fromisoformat(at)})
        except PyMongoError as e:
            log.warning('a shot of pass %s was not stored: %s', check.id, kind(e))
            return None
        return {'key': key, 'entry': {'id': shot_id, **facts, 'at': at, 'kb': round(len(data) / 1024, 1), 'link': f"{self.base}/api/screenshots/{quote(shot_id, safe='')}"}}

    @staticmethod
    def attach(state: dict, items: list[tuple[Sweep, list[dict | None]]]) -> None:
        by_key: dict[str, list[dict]] = {}
        for sweep, pictures in items:
            found = {c.get('key') for c in sweep.result.found}
            for p in pictures:
                if p is not None and p['key'] in found:
                    by_key.setdefault(p['key'], []).append(p['entry'])
        if not by_key:
            return
        for card in state.get('anomalies') or []:
            got = by_key.get(card.get('key'))
            if got:
                card[SHOTS] = got[:CARD_SHOTS]

    def after(self, plugin: Plugin, check: Check, info: InstanceInfo | None, sweep: Sweep, keymap: dict[str, str], pictures: list[dict | None], now: float,
              owns: Callable[[dict], bool]) -> None:
        for key, value in sweep.memos.items():
            try:
                self.store.save_plugin_memo(plugin.id, None if info is None else info.name, key, value)
            except PyMongoError as e:
                log.warning('a memo of pass %s was not stored: %s', check.id, kind(e))
        if sweep.posts and self.slack.enabled:
            self._posts(plugin, check, sweep.posts, keymap, pictures, now, owns)
        if sweep.digest is not None and self.slack.enabled and self.auto():
            self._digest(plugin, check, info, sweep.digest)
        if sweep.digest is not None and sweep.digest.tags and self.mail is not None:
            self._mail_digest(plugin, check, info, sweep.digest)

    def digest_rows(self, digest: Digest) -> list[str]:
        out: list[str] = []
        title = cut_words(flat(digest.title), TITLE_MAX)
        for line in digest.lines:
            row = f'- {cut_words(line, LINE_MAX)}'
            rest = len(digest.lines) - len(out) - 1
            tail = [f"- {msg('slack.digest.more', count=rest)}"] if rest > 0 else []
            if len('\n'.join([title] + out + [row] + tail)) > POST_TEXT_MAX:
                break
            out.append(row)
        shown = len(out)
        rows = [row[2:] for row in out]
        if len(digest.lines) > shown:
            rows.append(msg('slack.digest.more', count=len(digest.lines) - shown))
        return rows

    def _mail_digest(self, plugin: Plugin, check: Check, info: InstanceInfo | None, digest: Digest) -> None:
        sender = self.mail.sender()
        if sender is None:
            return
        known = self.mail.labels()
        unknown = [t for t in digest.tags if t not in known]
        if unknown and (plugin.id, check.id) not in self.unknown_told:
            self.unknown_told.add((plugin.id, check.id))
            log.warning('the digest of pass %s names card tags that do not exist, they are left out: %s', check.id, ', '.join(t[:LABEL_MAX] for t in unknown[:10]))
        people = self.mail.people(t for t in digest.tags if t in known)
        if not people:
            return
        target = f"{CHECK_DIGEST_MAIL}:{plugin.id}/{check.id}/{PLUGIN_NO_INSTANCE if info is None else info.name}"
        label = cut_words(flat(digest.title), LABEL_MAX) or plugin.name
        try:
            last = self.store.action_tried_at(CHECK_DIGEST_MAIL, target)
        except PyMongoError as e:
            log.warning('the digest mail of pass %s was not sent, its last mail could not be read: %s', check.id, kind(e))
            return
        if last and self.clock() - parse_iso(last) < DIGEST_GAP_S:
            log.info('the digest mail of pass %s waits: one went out at %s, at most one per %d s', check.id, last, DIGEST_GAP_S)
            return
        title = cut_words(flat(digest.title), TITLE_MAX) or plugin.name
        composed = partmail.compose(partmail.product_subject(title), plugin.name, title, [partmail.Section('', None, tuple(partmail.Row(r) for r in self.digest_rows(digest)))],
                                    board=open_link(self.base))
        sent = self.mail.send(sender, [(email, composed) for email in people], f'{check.id} digest')
        said = f"mailed to {counted(sent, 'person', 'people')} of {len(people)} \u00b7 {counted(len(digest.lines), 'line', 'lines')}"
        self.store.add_action({'type': CHECK_DIGEST_MAIL, 'target': target, 'label': label, 'requestedBy': SERVER_BY, 'plugin': plugin.id}, 'done' if sent else 'failed', said)

    def digest_text(self, plugin: Plugin, digest: Digest) -> str:
        out = [esc(cut_words(flat(digest.title), TITLE_MAX) or plugin.name)]
        shown = 0
        for line in digest.lines:
            row = f'{BULLET} {esc(cut_words(line, LINE_MAX))}'
            rest = len(digest.lines) - shown - 1
            tail = [f"{BULLET} {esc(msg('slack.digest.more', count=rest))}"] if rest > 0 else []
            if len('\n'.join(out + [row] + tail)) > POST_TEXT_MAX:
                break
            out.append(row)
            shown += 1
        if len(digest.lines) > shown:
            out.append(f"{BULLET} {esc(msg('slack.digest.more', count=len(digest.lines) - shown))}")
        return '\n'.join(out)

    def _digest(self, plugin: Plugin, check: Check, info: InstanceInfo | None, digest: Digest) -> None:
        target = f"{CHECK_DIGEST}:{plugin.id}/{check.id}/{PLUGIN_NO_INSTANCE if info is None else info.name}"
        label = cut_words(flat(digest.title), LABEL_MAX) or plugin.name
        try:
            last = self.store.action_done_at(CHECK_DIGEST, target)
        except PyMongoError as e:
            log.warning('the digest of pass %s was not sent, its last post could not be read: %s', check.id, kind(e))
            return
        if last and self.clock() - parse_iso(last) < DIGEST_GAP_S:
            log.info('the digest of pass %s waits: one went out at %s, at most one per %d s', check.id, last, DIGEST_GAP_S)
            return
        try:
            sent = self.slack.linked(self.slack.post({'text': self.digest_text(plugin, digest)}))
        except SlackError as e:
            log.warning('the digest of pass %s was not sent: %s', check.id, kind(e))
            self.store.add_action({'type': CHECK_DIGEST, 'target': target, 'label': label, 'requestedBy': SERVER_BY, 'plugin': plugin.id}, 'failed', f'not sent: {kind(e)}')
            return
        self.store.add_action({'type': CHECK_DIGEST, 'target': target, 'label': label, 'requestedBy': SERVER_BY, 'plugin': plugin.id, 'slack': sent}, 'done',
                              f"posted to {self.slack.channel} \u00b7 {counted(len(digest.lines), 'line', 'lines')}")

    def _posts(self, plugin: Plugin, check: Check, posts: list[dict], keymap: dict[str, str], pictures: list[dict | None], now: float, owns: Callable[[dict], bool]) -> None:
        state = self.store.load()
        cards = {a['key']: a for a in state.get('anomalies') or [] if isinstance(a, dict) and isinstance(a.get('key'), str)}
        room: dict[str, int] = {}
        lost = {'reply': 0, 'thread': 0}

        def open_(key: str) -> bool:
            card = cards.get(key)
            return card is not None and owns(card) and information.is_card(card) and not quiet(card, state, now) and not posted(card) and not draft_current(card)

        for item in posts:
            keys = [k for k in dict.fromkeys(keymap.get(k, k) for k in item['keys']) if open_(k)]
            sent = self._top(plugin, item, keys, cards, keymap, now) if keys else None
            for r in item['replies']:
                self._reply(r, keys if sent else [], sent, cards, state, keymap, pictures, now, owns, room, lost)
        if lost['reply'] or lost['thread']:
            parts = [f"{counted(lost['reply'], 'picture', 'pictures')} over the {REPLY_PICTURES} per reply"] if lost['reply'] else []
            parts += [f"{counted(lost['thread'], 'picture', 'pictures')} over the {THREAD_PICTURES} per thread"] if lost['thread'] else []
            log.warning('%s', msg('sweeps.outputs_dropped', check=check.id, what=', '.join(parts)))

    def render(self, item: dict, keys: list[str], cards: dict[str, dict], keymap: dict[str, str]) -> str:
        out = [esc(cut_words(flat(item['title']), TITLE_MAX))] if flat(item['title']) else []
        rows: list[tuple[str, str]] = []
        for line in item['lines']:
            key = keymap.get(line['key'], line['key'])
            if key in keys and all(k != key for k, _ in rows):
                rows.append((key, f"{BULLET} {esc(cut_words(flat(line['text']), LINE_MAX))}{DOT}<{card_url(self.base, key, cards[key].get('num'))}|{esc(msg('slack.digest.card'))}>"))
        shown = 0
        for _, row in rows:
            rest = len(keys) - shown - 1
            tail = [f"{BULLET} {esc(msg('slack.digest.more', count=rest))}"] if rest > 0 else []
            if len('\n'.join(out + [row] + tail)) > POST_TEXT_MAX:
                break
            out.append(row)
            shown += 1
        if len(keys) > shown:
            out.append(f"{BULLET} {esc(msg('slack.digest.more', count=len(keys) - shown))}")
        return '\n'.join(out)

    def _top(self, plugin: Plugin, item: dict, keys: list[str], cards: dict[str, dict], keymap: dict[str, str], now: float) -> dict | None:
        label = cut_words(flat(item['title']), LABEL_MAX) or plugin.name
        with self.posting(keys):
            try:
                sent = self.slack.linked(self.slack.post({'text': self.render(item, keys, cards, keymap)}))
            except SlackError as e:
                log.warning('the digest post of %s failed: %s', plugin.id, kind(e))
                self.store.add_action({'type': DIGEST, 'target': f'{DIGEST}:{plugin.id}', 'label': label, 'requestedBy': SERVER_BY, 'plugin': plugin.id}, 'failed', f'not sent: {kind(e)}')
                return None
            mark = {**sent, 'at': iso(now), 'by': SERVER_BY, 'digest': True}
            marked = 0
            for key in keys:
                try:
                    self.store.slack_posted(key, mark)
                    marked += 1
                except (NotFound, Conflict, PyMongoError) as e:
                    log.warning('the digest post of %s went out but %s was not marked posted: %s', plugin.id, key, kind(e))
                cards[key]['slackPost'] = mark
        self.store.add_action({'type': DIGEST, 'target': f"{DIGEST}:{sent.get('ts')}", 'label': label, 'requestedBy': SERVER_BY, 'plugin': plugin.id, 'slack': sent}, 'done',
                              f"posted to {self.slack.channel} \u00b7 {counted(marked, 'card', 'cards')}")
        return sent

    def _reply(self, r: dict, keys: list[str], sent: dict | None, cards: dict[str, dict], state: dict, keymap: dict[str, str], pictures: list[dict | None], now: float,
               owns: Callable[[dict], bool], room: dict[str, int], lost: dict[str, int]) -> None:
        key = keymap.get(r['key'], r['key'])
        card = cards.get(key)
        if card is None or not owns(card) or quiet(card, state, now):
            return
        if sent is not None and key in keys:
            channel, ts = sent.get('channel'), sent.get('ts')
        elif posted(card):
            channel, ts = (card.get('slackPost') or {}).get('channel'), (card.get('slackPost') or {}).get('ts')
        else:
            return
        if not channel or not ts:
            return
        given = [pictures[i]['entry'] for i in r['shots'] if i < len(pictures) and pictures[i] is not None]
        shots = [s for s in (given or card.get(SHOTS) or []) if isinstance(s, dict) and s.get('id')]
        left = max(0, THREAD_PICTURES - room.get(ts, 0))
        lost['reply'] += max(0, len(shots) - REPLY_PICTURES)
        lost['thread'] += max(0, min(len(shots), REPLY_PICTURES) - left)
        shots = shots[:min(REPLY_PICTURES, left)]
        if not shots:
            return
        try:
            self.attacher.post({'channel': channel, 'thread_ts': ts, 'text': esc(cut_words(flat(r['text']), LINE_MAX))}, shots, key)
        except SlackError as e:
            log.warning('a digest reply for %s was not posted: %s', key, kind(e))
            return
        room[ts] = room.get(ts, 0) + len(shots)
        try:
            self.store.slack_thread_updated(key, ts, iso(now))
        except PyMongoError as e:
            log.warning('the digest reply for %s went out but was not recorded: %s', key, kind(e))
