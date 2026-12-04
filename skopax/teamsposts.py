import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from skopax import clock
from skopax.engine import AUTO_RESOLVED_BY, FIXED, NO_ACTION, iso, mute_for, parse_iso
from skopax.errkind import kind as error_kind
from skopax.messages import msg
from skopax import tags
from skopax.slack import actor
from skopax.teamsbuttons import buttons_of, stopped_buttons

log = logging.getLogger('skopax.teamsposts')

RUN = 'teams-posts'
PERIOD = 60
OFFSET = 23
PER_RUN = 20
GAP_S = 0.6
LEASE_S = 120
RETRY_BASE_S = 60
RETRY_CAP_S = 3600
GIVE_UP_S = 86400
RATE_PAUSE_S = 60
RATE_PAUSE_CAP_S = 3600
FIXED_WAIT_S = 900
FIXED_SAYS = ('resolved_fixed', 'resolved_handled', 'resolved_duplicate', 'auto', 'cleared')
BASELINE = 'open'


@dataclass(frozen=True)
class State:
    kind: str
    who: str = ''
    until: str = ''
    at: float | None = None

    @property
    def sig(self) -> str:
        return '|'.join((self.kind, self.who, self.until)).rstrip('|')


def sig_kind(sig: str) -> str:
    return str(sig or BASELINE).split('|')[0]


class TeamsPosts:
    def __init__(self, store, routes, clock_: Callable[[], float] = time.time, name_of: Callable[[str], str] = lambda email: '', pause: Callable[[float], None] = time.sleep,
                 holder: str = 'teams-posts', per_run: int = PER_RUN):
        self.store = store
        self.routes = routes
        self.clock = clock_
        self.name_of = name_of
        self.pause = pause
        self.holder = holder
        self.per_run = per_run
        self._paused: dict[str, float] = {}
        self._warned: set[tuple] = set()
        self._m: list = []

    def name_for(self, email: str) -> str:
        try:
            name = str(self.name_of(email) or '').strip()
        except Exception as e:
            log.warning('the name of a person for a Teams reply was not read: %s', error_kind(e))
            return ''
        return name if '@' not in name else ''

    def who(self, by: object) -> str:
        text = str(by or '').strip()
        if not text:
            return msg('slack.someone')
        if '@' not in text:
            return actor(text)
        return self.name_for(text) or msg('slack.someone')

    def owner(self, card: dict) -> str:
        owner = str(card.get('owner') or '').strip()
        if not owner:
            return msg('slack.someone')
        kept = next((str(n).strip() for n in (card.get('ownerName'), (card.get('assigned') or {}).get('name')) if isinstance(n, str) and n.strip() and '@' not in n), '')
        return kept or self.who(owner)

    def state_of(self, card: dict, mutes: list, now: float) -> State:
        mute = mute_for({'muted': mutes}, str(card.get('key') or ''), now)
        if mute and mute.get('kind') == 'known':
            return State('known', at=stamp(mute.get('at')))
        if mute:
            until = str(mute.get('until') or '')
            return State('muted', until=until, at=stamp(mute.get('at')))
        done = card.get('resolution') if isinstance(card.get('resolution'), dict) else {}
        if card.get('triage') == 'handled':
            by = done.get('by') or card.get('triagedBy')
            when = stamp(done.get('at') or card.get('triagedAt'))
            if card.get('autoResolvedAt') or by == AUTO_RESOLVED_BY:
                return State('auto', at=when)
            how = {FIXED: 'resolved_fixed', NO_ACTION: 'resolved_handled', 'duplicate': 'resolved_duplicate'}.get(done.get('kind'), 'resolved_handled')
            return State(how, who=self.who(by), at=when)
        if card.get('status') == 'cleared':
            return State('cleared', at=stamp(card.get('clearedAt')))
        if card.get('triage') == 'progress':
            return State('took', who=self.owner(card), at=stamp(card.get('triagedAt')))
        return State(BASELINE)

    def when(self, at: float | None, now: float) -> str:
        t = now if at is None else at
        return clock.hm(t) if clock.local(t).date() == clock.local(now).date() else clock.date(t)

    def moved(self, state: State, told: str) -> str:
        if state.kind != BASELINE:
            return state.kind
        before = sig_kind(told)
        return 'fired_again' if before == 'cleared' else 'unmuted' if before == 'muted' else 'reopened'

    def variant(self, moved: str, state: State) -> str:
        return 'muted_open' if moved == 'muted' and not state.until else moved

    def line(self, moved: str, state: State, now: float) -> str:
        name = self.variant(moved, state)
        until = clock.date(parse_iso(state.until)) if state.until else ''
        return msg(f'routes.bot_status_{name}', who=state.who, at=self.when(state.at, now), until=until)

    def reply_text(self, moved: str, state: State, card: dict) -> str:
        name = self.variant(moved, state)
        until = clock.date(parse_iso(state.until)) if state.until else ''
        return msg(f'routes.bot_reply_{name}', who=state.who, card=self.routes.card_mark(card), until=until)

    def mutes(self) -> list:
        value = self.store.state_section('muted')
        return value if isinstance(value, list) else []

    def sync_buttons(self) -> None:
        try:
            live = {r.instance: r for r in self.routes.routes() if self.routes.can_follow(r)}
            wanted = {instance: self.routes.buttons_on(route) for instance, route in live.items()}
            seen = self.store.teams_buttons_seen()
            changed = {instance: on for instance, on in wanted.items() if seen.get(instance, False) != on}
            if changed:
                self.store.teams_due_for(list(changed))
                self.store.teams_buttons_seen_set(changed)
        except Exception as e:
            log.warning('the Teams buttons switch was not looked at: %s', error_kind(e))

    def run_once(self, now: float | None = None) -> int:
        now = self.clock() if now is None else now
        self.sync_buttons()
        try:
            found = self.store.bot_posts()
        except Exception as e:
            log.warning('Teams bot posts were not looked at: %s', error_kind(e))
            return 0
        if not found:
            return 0
        live = {r.instance: r for r in self.routes.routes() if self.routes.can_follow(r)}
        mutes = self._m = self.mutes()
        sent = 0
        for row in found:
            card = row['card']
            settled = True
            for post in row['posts']:
                if sent >= self.per_run:
                    return sent
                did, done = self.one(card, post, live, mutes, now)
                sent += 1 if did else 0
                settled = settled and done
            if settled:
                self.store.bot_settled(card['key'], row.get('seq'))
        return sent

    def gone(self, post: dict) -> bool:
        try:
            plugin = str(post.get('plugin') or 'teams')
            return not any(i.name == post.get('route') for i in self.routes.runtime.instances.all(plugin))
        except Exception as e:
            log.warning('Teams routes were not looked at: %s', error_kind(e))
            return False

    def one(self, card: dict, post: dict, live: dict, mutes: list, now: float) -> tuple[bool, bool]:
        key = card['key']
        if post.get('ok') is not True or key not in (post.get('with') or [key]):
            return False, True
        state = self.state_of(card, mutes, now)
        told = (post.get('told') or {}).get('sig')
        pend = post.get('pend') if isinstance(post.get('pend'), dict) else None
        watching = not (state.kind == 'muted' and state.until)
        shown = live.get(post.get('route'))
        want = shown is not None and self.routes.buttons_on(shown)
        if state.sig == (told or BASELINE):
            if pend is not None:
                self.store.bot_post_swap(key, post, pend.get('n'), told, {}, ('pend',))
            elif shown is not None and bool(post.get('btn')) != want:
                return self.refresh(card, post, shown, told, want, now)
            return False, watching
        if pend is not None and (float(pend.get('lease') or 0) > now or float(pend.get('next') or 0) > now):
            return False, False
        route = live.get(post.get('route'))
        if route is None:
            if not self.gone(post):
                return False, False
            self.store.bot_post_swap(key, post, pend.get('n') if pend else None, told, {'told': {'sig': state.sig, 'at': iso(now)}}, ('pend',))
            return False, watching
        if self._paused.get(route.instance, 0) > now:
            return False, False
        same = pend is not None and pend.get('sig') == state.sig
        since = str(pend.get('since')) if same else iso(now)
        if same and now - parse_iso(since) > GIVE_UP_S:
            return False, self.give_up(card, post, pend, state, told, now, 'it kept failing for a day') and watching
        mine = {'n': (pend.get('n') if pend else 0) + 1, 'sig': state.sig, 'drew': bool(same and pend.get('drew')), 'tries': int(pend.get('tries') or 0) if same else 0,
                'next': 0, 'lease': now + LEASE_S, 'by': self.holder, 'since': since}
        if not self.store.bot_post_swap(key, post, pend.get('n') if pend else None, told, {'pend': mine}):
            return False, False
        return True, self.tell(card, post, route, state, told, mine, now) and watching

    def refresh(self, card: dict, post: dict, route, told: str | None, want: bool, now: float) -> tuple[bool, bool]:
        key = card['key']
        failed = post.get('btnFail') if isinstance(post.get('btnFail'), dict) else None
        if self._paused.get(route.instance, 0) > now or (failed is not None and float(failed.get('next') or 0) > now):
            return False, False
        message = self.routes.redraw_message(route, key, post.get('with') or [key], lambda c, primary: self.line_of(c, now), self.buttons_for(route, now, want))
        if message is None:
            self.store.bot_post_swap(key, post, None, told, {'btn': want}, ('btnFail',))
            return False, True
        answer = self.routes.hook(route, 'update', post['ref'], message)
        if answer.get('ok') is True:
            self.store.bot_post_swap(key, post, None, told, {'btn': want}, ('btnFail',))
            self.pause(GAP_S)
            return True, True
        if answer.get('status') == 429:
            wait = answer.get('wait')
            self._paused[route.instance] = now + (min(max(int(wait), 1), RATE_PAUSE_CAP_S) if isinstance(wait, int) and not isinstance(wait, bool) else RATE_PAUSE_S)
        since = str(failed.get('since')) if failed is not None else iso(now)
        if answer.get('retry') is False or now - parse_iso(since) > GIVE_UP_S:
            log.warning('the buttons of the Teams post of %s on %s were not brought up to date: %s', key, route.instance, str(answer.get('reason') or 'refused'))
            self.store.bot_post_swap(key, post, None, told, {'btn': want}, ('btnFail',))
            return False, True
        self.store.bot_post_swap(key, post, None, told, {'btnFail': {'since': since, 'next': now + RETRY_BASE_S * 5}})
        return False, False

    def buttons_for(self, route, now: float, want: bool):
        return (lambda c: buttons_of(self.store, route, c, self._m, now)) if want else None

    def give_up(self, card: dict, post: dict, pend: dict | None, state: State, told: str | None, now: float, why: str) -> bool:
        mark = (card['key'], post.get('route'), state.sig)
        if mark not in self._warned:
            self._warned.add(mark)
            log.warning('the Teams post of %s on %s is not brought up to date: %s', card['key'], post.get('route'), why)
        self.store.bot_post_swap(card['key'], post, pend.get('n') if pend else None, told, {'told': {'sig': state.sig, 'at': iso(now)}}, ('pend',))
        return True

    def failed(self, card: dict, post: dict, route, state: State, told: str | None, mine: dict, answer: dict, now: float) -> bool:
        wait = answer.get('wait')
        if answer.get('retry') is False:
            return self.give_up(card, post, mine, state, told, now, str(answer.get('reason') or 'refused'))
        if answer.get('status') == 429:
            span = min(max(int(wait), 1), RATE_PAUSE_CAP_S) if isinstance(wait, int) and not isinstance(wait, bool) else RATE_PAUSE_S
            self._paused[route.instance] = now + span
        tries = mine['tries'] + 1
        again = {**mine, 'n': mine['n'] + 1, 'tries': tries, 'lease': 0, 'next': now + min(RETRY_BASE_S * 2 ** (tries - 1), RETRY_CAP_S)}
        self.store.bot_post_swap(card['key'], post, mine['n'], told, {'pend': again})
        return False

    def tell(self, card: dict, post: dict, route, state: State, told: str | None, mine: dict, now: float) -> bool:
        key = card['key']
        moved = self.moved(state, told or BASELINE)
        want = self.routes.buttons_on(route)
        if not mine['drew']:
            message = self.routes.redraw_message(route, key, post.get('with') or [key], lambda c, primary: self.line(moved, state, now) if primary else self.line_of(c, now), self.buttons_for(route, now, want))
            if message is None:
                return self.give_up(card, post, mine, state, told, now, 'the card is gone')
            answer = self.routes.hook(route, 'update', post['ref'], message)
            if answer.get('ok') is not True:
                return self.failed(card, post, route, state, told, mine, answer, now)
            mine = {**mine, 'n': mine['n'] + 1, 'drew': True}
            if not self.store.bot_post_swap(key, post, mine['n'] - 1, told, {'pend': mine}):
                return False
            self.pause(GAP_S)
        verdict = self.fixed_says(route, card, post, state, now)
        if verdict is not None:
            if verdict > now:
                self.store.bot_post_swap(key, post, mine['n'], told, {'pend': {**mine, 'n': mine['n'] + 1, 'lease': 0, 'next': verdict}})
                return False
            if verdict == 0:
                self.store.bot_post_swap(key, post, mine['n'], told, {'told': {'sig': state.sig, 'at': iso(now)}}, ('pend',))
                return True
        stopped = stopped_buttons(self.store, route, card, self._m, now) if want and moved == 'cleared' else None
        answer = self.routes.hook(route, 'reply', post['ref'], self.reply_text(moved, state, card), *([stopped] if stopped else []))
        if answer.get('ok') is not True:
            return self.failed(card, post, route, state, told, mine, answer, now)
        self.store.bot_post_swap(key, post, mine['n'], told, {'told': {'sig': state.sig, 'at': iso(now)}, 'btn': want}, ('pend', 'btnFail'))
        self.pause(GAP_S)
        return True

    def fixed_says(self, route, card: dict, post: dict, state: State, now: float) -> float | None:
        if state.kind not in FIXED_SAYS or not route.business or (card.get('business') or {}).get('kind') != tags.INFO:
            return None
        try:
            target = self.routes._target(route)
            if target is None or not self.routes.setting(target[0].id, 'fixed-posts'):
                return None
            if self.store.fixed_told(card['key'], route.instance, str(post.get('at') or '')):
                return 0
        except Exception as e:
            log.warning('the fixed post of %s was not looked for: %s', card['key'], error_kind(e))
            return None
        ready = (state.at if state.at is not None else now) + FIXED_WAIT_S
        return ready if ready > now else None

    def line_of(self, card: dict, now: float) -> str:
        state = self.state_of(card, self._m, now)
        return '' if state.kind == BASELINE else self.line(state.kind, state, now)


def stamp(value: object) -> float | None:
    try:
        return parse_iso(str(value)) if value else None
    except (TypeError, ValueError):
        return None
