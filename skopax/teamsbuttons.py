import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable

from skopax.slack import card_action_label, resolve_fields
from skopax import history, messages
from skopax.actions import PRESET
from skopax.botauth import BotAuthError, BotKeys, bearer_of, public_service, verify
from skopax.engine import mute_for, parse_iso
from skopax.errkind import kind as error_kind
from skopax.messages import msg
from skopax.operators import OperatorUnknown
from skopax.routes import Route
from skopax.slackevents import LABEL_LIMIT, TicketRefused
from skopax.store import NotFound

log = logging.getLogger('skopax.teamsbuttons')

BODY_MAX = 64 * 1024
CARD_TYPE = 'application/vnd.microsoft.card.adaptive'
MESSAGE_TYPE = 'application/vnd.microsoft.activity.message'
INVOKE = 'adaptiveCard/action'
CHANNEL = 'msteams'
VERBS = ('take', 'resolve', 'known', 'mute')
STEPS = ('pick', 'back')
MUTE_HOURS = 24
MEMBER_CACHE_S = 300
BUDGET_S = 4.0
WARM_PERIOD_S = 60
WARM_BACKOFF_MAX_S = 3600
MEMBER_SLOTS = 500
GUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}')
ROW_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
CONVERSATION = re.compile(r'[A-Za-z0-9:@;=._-]{1,512}')


def mute_of(mutes: list, key: str, now: float) -> dict | None:
    return mute_for({'muted': mutes}, key, now)


def closed(card: dict) -> bool:
    return card.get('status') != 'open' or card.get('triage') == 'handled'


def verbs_of(card: dict, mute: dict | None) -> list[str]:
    if closed(card):
        return []
    return [v for v in VERBS if not (v == 'take' and card.get('triage') == 'progress') and not (v in ('known', 'mute') and mute)]


def sig_of(card: dict, mute: dict | None) -> str:
    resolution = card.get('resolution') if isinstance(card.get('resolution'), dict) else {}
    parts = (card.get('firstSeen'), card.get('status'), card.get('triage'), card.get('owner'), (mute or {}).get('kind') or ('muted' if mute else ''), (mute or {}).get('until'), resolution.get('kind'))
    return '|'.join(str(p or '') for p in parts)


def buttons_of(store, route: Route, card: dict, mutes: list, now: float) -> dict | None:
    verbs = verbs_of(card, mute_of(mutes, str(card.get('key') or ''), now))
    if not verbs:
        return None
    row = store.teams_button_row(card['key'], route.instance, sig_of(card, mute_of(mutes, card['key'], now)), 'card')
    return {'id': row['id'], 'verbs': verbs}


def stopped_buttons(store, route: Route, card: dict, mutes: list, now: float) -> dict | None:
    if card.get('status') != 'cleared' or card.get('triage') == 'handled':
        return None
    row = store.teams_button_row(card['key'], route.instance, sig_of(card, mute_of(mutes, card['key'], now)), 'stopped')
    return {'id': row['id'], 'verbs': ['resolve']}


def allowed_verbs(row: dict, card: dict, mute: dict | None) -> list[str]:
    if row.get('sig') != sig_of(card, mute):
        return []
    if row.get('kind') == 'stopped':
        return [] if card.get('status') != 'cleared' or card.get('triage') == 'handled' else ['resolve']
    return verbs_of(card, mute)


def tenant_of(activity: dict) -> str:
    data = activity.get('channelData') if isinstance(activity.get('channelData'), dict) else {}
    tenant = data.get('tenant') if isinstance(data.get('tenant'), dict) else {}
    return str(tenant.get('id') or '').strip().lower()


def scope_of(activity: dict) -> str | None:
    data = activity.get('channelData') if isinstance(activity.get('channelData'), dict) else {}
    team = data.get('team') if isinstance(data.get('team'), dict) else {}
    chat = activity.get('conversation') if isinstance(activity.get('conversation'), dict) else {}
    found = team.get('id') or (chat.get('id').split(';', 1)[0] if isinstance(chat.get('id'), str) else None)
    return found if isinstance(found, str) and found else None


def channel_of(conversation: object) -> str:
    return conversation.split(';', 1)[0].strip().lower() if isinstance(conversation, str) else ''


def card_body(content: dict) -> dict:
    return {'statusCode': 200, 'type': CARD_TYPE, 'value': content}


def said(text: str) -> dict:
    return {'statusCode': 200, 'type': MESSAGE_TYPE, 'value': text}


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


class Buttons:
    def __init__(self, store, routes, posts, operators, apply: Callable[[dict], str], keys: BotKeys, clock: Callable[[], float] = time.time, mono: Callable[[], float] = time.monotonic, budget: float = BUDGET_S):
        self.store = store
        self.routes = routes
        self.posts = posts
        self.operators = operators
        self.apply = apply
        self.keys = keys
        self.clock = clock
        self.mono = mono
        self.budget = budget
        self._cold: dict[str, tuple[float, float, str]] = {}
        self._members: dict[tuple[str, str], tuple[float, dict]] = {}
        self._guard = threading.Lock()

    def handle(self, authorization: str | None, raw: bytes) -> tuple[int, dict | None]:
        try:
            return self._handle(authorization, raw)
        except Refused as e:
            log.info('a Teams call was refused: %s', e.reason)
            return e.status, None
        except Exception as e:
            log.info('a Teams call was not handled: %s', error_kind(e))
            return 401, None

    def warm(self) -> int:
        found = self.listening()
        if not found:
            return 0
        now = self.mono()
        self.keys.refresh()
        for plugin, instance, inbound, _, _ in found:
            if inbound.warm is None:
                continue
            seen = fingerprint(instance.info().config)
            cold = self._cold.get(instance.name)
            if cold is not None and cold[2] != seen:
                del self._cold[instance.name]
                cold = None
            if cold is not None and now < cold[1]:
                continue
            answer = self.routes.hook(Route(id='teams-buttons', name=instance.name, plugin=plugin.id, instance=instance.name, tags=frozenset(), mentions=(), link=None), 'warm')
            if answer.get('ok') is True:
                self._cold.pop(instance.name, None)
                continue
            wait = min(WARM_BACKOFF_MAX_S, (cold[0] if cold is not None else 0) * 2 or WARM_PERIOD_S)
            self._cold[instance.name] = (wait, now + wait, seen)
        return len(found)

    def listening(self) -> list[tuple]:
        found = []
        for plugin in self.routes.runtime.active():
            inbound = plugin.outbound.inbound if plugin.outbound is not None else None
            if inbound is None:
                continue
            for instance in self.routes.runtime.instances_of(plugin.id):
                config = instance.info().config
                if inbound.listening(config):
                    found.append((plugin, instance, inbound, str(config.get(inbound.app_field) or '').strip().lower(), str(config.get(inbound.tenant_field) or '').strip().lower()))
        return found

    def _handle(self, authorization: str | None, raw: bytes) -> tuple[int, dict | None]:
        started = self.mono()
        token = bearer_of(authorization)
        if token is None:
            raise Refused(401, 'no bearer token')
        if len(raw) > BODY_MAX:
            raise Refused(400, 'body too large')
        try:
            activity = json.loads(raw)
        except (ValueError, RecursionError):
            raise Refused(400, 'body is not json') from None
        service_text = activity.get('serviceUrl') if isinstance(activity, dict) else None
        if not isinstance(service_text, str) or not service_text.strip():
            raise Refused(400, 'no service url')
        found = self.listening()
        if not found:
            raise Refused(401, 'no bot listens')
        try:
            claims = verify(token, sorted({f[3] for f in found}), service_text.strip(), self.keys, self.budget - (self.mono() - started))
        except BotAuthError as e:
            raise Refused(401, f'token refused: {e.reason}') from None
        service = public_service(service_text, found[0][2].service)
        if service is None:
            raise Refused(401, 'service url refused')
        if activity.get('channelId') != CHANNEL:
            raise Refused(401, 'channel refused')
        tenant = tenant_of(activity)
        mine = [f for f in found if f[3] == str(claims['aud']).lower() and f[4] == tenant and tenant]
        if not mine:
            raise Refused(401, 'tenant or app refused')
        if activity.get('type') != 'invoke' or activity.get('name') != INVOKE:
            return 200, None
        return 200, self._press(activity, service, mine, started + self.budget)

    def _press(self, activity: dict, service: str, mine: list[tuple], until: float) -> dict:
        try:
            return self._answer(activity, service, mine, until)
        except Refused:
            raise
        except Exception as e:
            log.warning('a Teams button press failed: %s', error_kind(e))
            return said(msg('routes.btn_failed'))

    def _answer(self, activity: dict, service: str, mine: list[tuple], until: float) -> dict:
        value = activity.get('value') if isinstance(activity.get('value'), dict) else {}
        action = value.get('action') if isinstance(value.get('action'), dict) else {}
        verb = action.get('verb')
        data = action.get('data') if isinstance(action.get('data'), dict) else {}
        row_id = data.get('id')
        if verb not in VERBS + STEPS or not isinstance(row_id, str) or not ROW_ID.fullmatch(row_id):
            return said(msg('routes.btn_gone'))
        sender = activity.get('from') if isinstance(activity.get('from'), dict) else {}
        conversation = scope_of(activity)
        login, refusal = self.operator(mine[0], service, conversation, sender.get('aadObjectId'), until)
        if login is None:
            return said(refusal)
        if self.mono() > until:
            return said(msg('routes.btn_slow'))
        try:
            row = self.store.get_teams_button(row_id)
        except NotFound:
            return said(msg('routes.btn_gone'))
        chosen = next((f for f in mine if f[1].name == row.get('instance')), None)
        if chosen is None or not self.posted_in(row, chosen, activity):
            return said(msg('routes.btn_gone'))
        try:
            card = self.store.anomaly(row['key'])
        except NotFound:
            return said(msg('routes.btn_gone'))
        now = self.clock()
        mutes = self.posts.mutes()
        mute = mute_of(mutes, card['key'], now)
        if row.get('claim'):
            return said(self.done_text(row, card, now))
        allowed = allowed_verbs(row, card, mute)
        if not allowed:
            return said(msg('routes.btn_changed'))
        step = verb if verb in STEPS else None
        if (verb if step is None else 'resolve') not in allowed:
            return said(msg('routes.btn_gone'))
        if verb == 'back':
            return self.view(chosen, row, card, mutes, now, until=until)
        if verb == 'resolve':
            return self.view(chosen, row, card, mutes, now, choose=True, until=until)
        call, problem = self.call_of(verb, data, card)
        if call is None:
            return said(problem)
        return self.act(chosen, row, card, login, call, mutes, until)

    def posted_in(self, row: dict, chosen: tuple, activity: dict) -> bool:
        chat = activity.get('conversation') if isinstance(activity.get('conversation'), dict) else {}
        here = channel_of(chat.get('id'))
        if not here:
            return False
        return any(p.get('route') == chosen[1].name and channel_of((p.get('ref') or {}).get('conversation')) == here for p in self.store.teams_refs(row['key']))

    def call_of(self, verb: str, data: dict, card: dict) -> tuple[dict | None, str]:
        key = card['key']
        if verb == 'mute':
            return {'key': key, 'action': 'mute', 'hours': MUTE_HOURS}, ''
        if verb in ('take', 'known'):
            return {'key': key, 'action': verb}, ''
        kind = data.get('kind')
        if kind not in history.RESOLVE_KINDS:
            return None, msg('routes.btn_gone')
        ref = ' '.join(str(data.get('ref') or '').split()) if kind == 'duplicate' else ''
        if history.resolve_problem(kind, ref or None):
            return None, msg('routes.btn_dup_missing')
        if kind == 'duplicate':
            try:
                ref = history.duplicate_ref(self.store, key, ref)
            except ValueError:
                return None, msg('routes.btn_dup_unknown')
        return {'key': key, 'action': 'resolve'} | resolve_fields(kind, '', ref), ''

    def act(self, chosen: tuple, row: dict, card: dict, login: str, call: dict, mutes: list, until: float) -> dict:
        if self.mono() > until:
            return said(msg('routes.btn_slow'))
        label = card_action_label(call)
        with messages.speaking(messages.ENGLISH):
            stored = card_action_label(call)
        if self.store.claim_teams_button(row['id'], login, stored, call) is None:
            return said(self.done_text(self.store.get_teams_button(row['id']), card, self.clock()))
        if self.mono() > until:
            self.store.release_teams_button(row['id'])
            return said(msg('routes.btn_slow'))
        action = {'type': call['action'], 'key': call['key'], 'target': call['key'], 'label': f"{stored} from Teams: {call['key']}"[:LABEL_LIMIT], 'requestedBy': login, 'source': 'teams', 'via': 'teams'}
        if call['action'] == 'mute':
            action['hours'] = call['hours']
        if call['action'] in ('mute', 'known'):
            action |= {'reason': f'{stored} from Teams by {login}', PRESET: True}
        if call['action'] == 'resolve':
            action |= {f: call[f] for f in ('kind', 'ref') if call.get(f)}
        try:
            result = self.apply(action)
        except TicketRefused as e:
            self.store.release_teams_button(row['id'])
            self.store.add_action(action, 'failed', e.text[:LABEL_LIMIT])
            return said(msg('routes.btn_failed'))
        except Exception as e:
            log.error('a Teams button action on %s failed: %s', call['key'], error_kind(e))
            self.store.release_teams_button(row['id'])
            self.store.add_action(action, 'failed', error_kind(e)[:LABEL_LIMIT])
            return said(msg('routes.btn_failed'))
        self.store.add_action(action, 'done', result[:LABEL_LIMIT])
        self.store.teams_button_done(row['id'])
        fresh = self.store.anomaly(call['key'])
        return self.view(chosen, row, fresh, self.posts.mutes(), self.clock(), until=until, done=True)

    def done_text(self, row: dict, card: dict, now: float) -> str:
        claim = row.get('claim') or {}
        if not claim.get('doneAt'):
            return msg('routes.btn_busy')
        who = self.posts.who(claim.get('by'))
        at = self.posts.when(stamp(claim.get('claimedAt')), now)
        since = stamp(card.get('firstSeen'))
        taken = stamp(claim.get('claimedAt'))
        if since is not None and taken is not None and since > taken:
            return msg('routes.btn_fired_again', who=who, at=at)
        return msg('routes.btn_done_by', who=who, at=at)

    def operator(self, chosen: tuple, service: str, conversation: object, person: object, until: float) -> tuple[str | None, str]:
        plugin, instance, _, _, tenant = chosen
        aad = str(person or '').strip().lower()
        if not GUID.fullmatch(aad) or not isinstance(conversation, str) or not CONVERSATION.fullmatch(conversation) or '..' in conversation:
            return None, msg('routes.btn_refused')
        who = self.member(plugin, instance, service, conversation, aad, until)
        if who is None:
            return None, msg('routes.btn_slow') if self.mono() > until else msg('routes.btn_unavailable')
        email = who['email'] or who['upn']
        guest = who['role'] == 'guest' or '#ext#' in who['upn'].lower() or (who['tenant'] and who['tenant'] != tenant) or (who['aad'] and who['aad'] != aad)
        if guest or '@' not in email:
            return None, msg('routes.btn_refused')
        try:
            principal, operator = self.operators.access_of(email)
        except OperatorUnknown:
            return None, msg('routes.btn_unavailable')
        return (principal, '') if operator and principal else (None, msg('routes.btn_refused'))

    def member(self, plugin, instance, service: str, conversation: str, aad: str, until: float) -> dict | None:
        now = self.clock()
        slot = (instance.name, aad)
        with self._guard:
            hit = self._members.get(slot)
        if hit is not None and now - hit[0] < MEMBER_CACHE_S:
            return hit[1]
        stub = Route(id='teams-buttons', name=instance.name, plugin=plugin.id, instance=instance.name, tags=frozenset(), mentions=(), link=None)
        answer = self.routes.hook(stub, 'member', service, conversation, aad, within=max(0.2, until - self.mono()))
        if answer.get('ok') is not True:
            return None
        found = {k: str(answer.get(k) or '') for k in ('email', 'upn', 'role', 'tenant', 'aad')}
        with self._guard:
            self._members.pop(slot, None)
            self._members[slot] = (now, found)
            while len(self._members) > MEMBER_SLOTS:
                del self._members[next(iter(self._members))]
        return found

    def view(self, chosen: tuple, row: dict, card: dict, mutes: list, now: float, choose: bool = False, until: float | None = None, done: bool = False) -> dict:
        lost = msg('routes.btn_done') if done else msg('routes.btn_slow')
        if until is not None and self.mono() > until:
            return said(lost)
        plugin, instance = chosen[0], chosen[1]
        route = next((r for r in self.routes.routes() if r.plugin == plugin.id and r.instance == instance.name), None)
        stub = route or Route(id='teams-buttons', name=instance.name, plugin=plugin.id, instance=instance.name, tags=frozenset(), mentions=(), link=None)
        message = None
        if route is not None and row.get('kind') == 'card':
            held = [p for p in self.store.teams_refs(card['key']) if p.get('route') == instance.name and not p.get('fixed') and card['key'] in (p.get('with') or [card['key']])]
            with_keys = list(held[-1].get('with') or [card['key']]) if held else [card['key']]
            message = self.routes.redraw_message(route, card['key'], with_keys, lambda c, primary: self.posts.line_of(c, now), buttons=lambda c: buttons_of(self.store, route, c, mutes, now))
        elif row.get('kind') == 'stopped':
            state = self.posts.state_of(card, mutes, now)
            if state.kind == 'cleared':
                message = {'kind': 'note', 'text': self.posts.reply_text('cleared', state, card)} | ({} if choose else {'buttons': stopped_buttons(self.store, stub, card, mutes, now)})
        if message is None:
            message = {'kind': 'note', 'plain': True, 'text': self.note_of(card, mutes, now)}
        if choose:
            message = message | {'choose': {'id': row['id']}}
        shown = self.routes.hook(stub, 'render', message, **({'within': max(0.2, until - self.mono())} if until is not None else {}))
        if shown.get('type') != 'AdaptiveCard':
            return said(lost if until is not None and self.mono() > until or done else msg('routes.btn_failed'))
        return card_body(shown)

    def note_of(self, card: dict, mutes: list, now: float) -> str:
        return self.posts.line_of(card, now) or msg('routes.btn_changed')


def fingerprint(config: dict) -> str:
    return hashlib.sha256(json.dumps(sorted((str(k), str(v)) for k, v in config.items())).encode()).hexdigest()


def stamp(value: object) -> float | None:
    try:
        return parse_iso(str(value)) if value else None
    except (TypeError, ValueError):
        return None


async def warm_loop(buttons: 'Buttons', period: float = WARM_PERIOD_S, sleep: Callable = asyncio.sleep) -> None:
    while True:
        try:
            if buttons.listening():
                await asyncio.to_thread(buttons.warm)
        except Exception as e:
            log.warning('the Teams warm-up failed: %s', error_kind(e))
        await sleep(period)
