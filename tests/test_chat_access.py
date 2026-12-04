import asyncio
from types import SimpleNamespace as NS

import chainlit as cl
from chainlit.context import init_ws_context
from chainlit.session import WebsocketSession
from chainlit.user import PersistedUser
from chainlit.user_session import user_sessions

from tests.conftest import anomaly, ready_app, settings, state
from skopax import chatui
from skopax.auth import SESSION_COOKIE
from skopax.chatui import handlers
from skopax.chatui.text import TEXTS
from skopax.kube import Kube
from skopax.sessions import Sessions, session_secret
from skopax.store import Store
from skopax.users import Users

ALICE = 'alice@example.com'
BOB = 'bob@example.com'
CAROL = 'carol@example.com'
THREAD = 'aaaabbbb-cccc-4ddd-8eee-ffff00002222'
KEY = 'log|checkout-service|ERROR|boom'
LOGIN = TEXTS['en']['login'].format(product='Skopax')


async def emit(*args, **kwargs):
    return None


def chat_app(store: Store, tmp_path, monkeypatch) -> list[str]:
    store.save({**state(anomaly(KEY, num=14)), 'initialized': True}, None)
    store.card_ids.insert_one({'_id': KEY, 'n': 14})
    users = Users(store.db)
    users.create(ALICE, 'Alice', 'operator')
    users.create(BOB, 'Bob', 'operator')
    users.create(CAROL, 'Carol', 'viewer')
    app = ready_app(settings(), store, kube=Kube(root=tmp_path))
    monkeypatch.setattr(chatui, 'BRIDGE', app.state.chat_bridge)
    monkeypatch.setattr('skopax.app.USER_CACHE_SECONDS', 0)
    monkeypatch.setattr(handlers, 'WAIT_LIMIT_S', 0)
    sent = []

    async def send(self):
        sent.append(self.content)
        return self

    monkeypatch.setattr(cl.Message, 'send', send)
    return sent


def cookie_of(store: Store, email: str, role: str) -> str:
    return Sessions(session_secret(store.db, settings()), 3600, 7200).issue(email, role, 'local')


def in_chat(store: Store, email: str, role: str, call) -> None:
    async def scenario():
        user = PersistedUser(id=email, createdAt='2026-11-10T00:00:00Z', identifier=email, metadata={})
        session = WebsocketSession(id='tab-access', socket_id='tab-access', emit=emit, emit_call=emit, user_env={}, client_type='webapp', user=user, thread_id=THREAD,
                                   environ={'HTTP_COOKIE': f'{SESSION_COOKIE}={cookie_of(store, email, role)}'})
        init_ws_context(session)
        try:
            await call()
        finally:
            user_sessions.pop('tab-access', None)
            await session.delete()

    asyncio.run(scenario())


async def removed():
    return None


def asks(store: Store) -> list[str]:
    return [a['requestedBy'] for a in store.list_actions(None, 50)]


def test_an_open_chat_refuses_a_user_disabled_after_it_opened(store: Store, tmp_path, monkeypatch):
    # given
    sent = chat_app(store, tmp_path, monkeypatch)
    in_chat(store, ALICE, 'operator', lambda: handlers.answer(NS(content='Why is #14 open?')))
    before = asks(store)
    Users(store.db).update(ALICE, {'disabled': True})
    sent.clear()

    # when
    in_chat(store, ALICE, 'operator', lambda: handlers.answer(NS(content='And now?')))
    in_chat(store, ALICE, 'operator', lambda: handlers.apply(NS(payload={'key': KEY, 'action': 'investigate'}, remove=removed)))

    # then
    assert before == [ALICE], 'an active operator still asks from the chat'
    assert sent == [LOGIN, LOGIN]
    assert asks(store) == [ALICE], 'nothing new was queued or applied for the disabled user'


def test_the_chat_refuses_a_viewer_and_an_unknown_user(store: Store, tmp_path, monkeypatch):
    # given
    sent = chat_app(store, tmp_path, monkeypatch)

    # when
    in_chat(store, CAROL, 'viewer', lambda: handlers.answer(NS(content='Why is #14 open?')))
    in_chat(store, CAROL, 'viewer', lambda: handlers.apply(NS(payload={'key': KEY, 'action': 'investigate'}, remove=removed)))
    in_chat(store, 'nobody@example.com', 'operator', lambda: handlers.answer(NS(content='Why is #14 open?')))

    # then
    assert sent == [LOGIN] * 3
    assert asks(store) == []


def test_the_chat_acts_as_the_cookie_s_user_and_refuses_when_it_is_not_the_chat_s_user(store: Store, tmp_path, monkeypatch):
    # given
    sent = chat_app(store, tmp_path, monkeypatch)

    async def mixed():
        cl.context.session.environ['HTTP_COOKIE'] = f'{SESSION_COOKIE}={cookie_of(store, BOB, "operator")}'
        await handlers.answer(NS(content='Why is #14 open?'))

    # when
    in_chat(store, ALICE, 'operator', mixed)

    # then
    assert sent == [LOGIN]
    assert asks(store) == []


OTHER = 'log|shop|ERROR|other'


def chat_of(answer: str = 'Done.', action: dict | None = None, cards: list[dict] | None = None) -> dict:
    return {'messages': [{'status': 'done', 'answer': answer} | ({'cardAction': action} if action else {})], 'cards': cards or []}


def shown(store: Store, email: str, role: str, chat: dict, monkeypatch, card: str | None = None) -> list[list[str]]:
    rows = []

    async def send(self):
        rows.append([a.label for a in self.actions])
        self.id = f'm{len(rows)}'
        return self

    monkeypatch.setattr(cl.Message, 'send', send)

    async def scenario():
        if card:
            cl.user_session.set('card', card)
        await handlers.follow(email, THREAD, chat, 'en')

    in_chat(store, email, role, scenario)
    return rows


def test_the_buttons_go_to_the_proposed_card_else_the_chat_card_else_the_only_card(store: Store, tmp_path, monkeypatch):
    # given
    chat_app(store, tmp_path, monkeypatch)
    one = {'key': KEY, 'num': 14, 'status': 'open'}
    two = {'key': OTHER, 'num': 15, 'status': 'open'}

    # when
    proposed = shown(store, ALICE, 'operator', chat_of(action={'key': KEY, 'action': 'known'}, cards=[two]), monkeypatch)
    opened = shown(store, ALICE, 'operator', chat_of(cards=[two]), monkeypatch, card=KEY)
    only = shown(store, ALICE, 'operator', chat_of(cards=[one]), monkeypatch)
    several = shown(store, ALICE, 'operator', chat_of(cards=[one, two]), monkeypatch)
    nobody = shown(store, ALICE, 'operator', chat_of(), monkeypatch)

    # then
    assert [len(r[0]) for r in (proposed, opened, only)] == [6, 6, 6]
    assert proposed[0][0].startswith('Mark as known noise:') and opened[0][0] == 'Take' and only[0][0] == 'Take'
    assert several == [[]] and nobody == [[]]


def test_a_viewer_gets_no_buttons_and_a_click_removes_the_whole_row(store: Store, tmp_path, monkeypatch):
    # given
    chat_app(store, tmp_path, monkeypatch)
    chat = chat_of(action={'key': KEY, 'action': 'known'})

    # when
    viewer = shown(store, CAROL, 'viewer', chat, monkeypatch)
    gone = []

    async def scenario():
        await handlers.follow(ALICE, THREAD, chat, 'en')
        rows = cl.user_session.get('rows')
        buttons = rows['m1']
        for b in buttons:
            async def remove(b=b):
                gone.append(b.label)

            b.remove = remove
        await handlers.apply(buttons[1])

    async def send(self):
        self.id = 'm1'
        return self

    monkeypatch.setattr(cl.Message, 'send', send)
    in_chat(store, ALICE, 'operator', scenario)

    # then
    assert viewer == [[]]
    assert len(gone) == 6 and gone[0].startswith('Mark as known noise')
    assert asks(store) == [ALICE]


def test_a_refused_click_keeps_the_whole_row(store: Store, tmp_path, monkeypatch):
    # given
    chat_app(store, tmp_path, monkeypatch)
    chat = chat_of(action={'key': KEY, 'action': 'known'})
    gone = []
    kept = []

    async def send(self):
        self.id = 'm1'
        return self

    monkeypatch.setattr(cl.Message, 'send', send)

    async def scenario():
        await handlers.follow(ALICE, THREAD, chat, 'en')
        buttons = cl.user_session.get('rows')['m1']
        for b in buttons:
            async def remove(b=b):
                gone.append(b.label)

            b.remove = remove
        buttons[2].payload = {'key': KEY, 'action': 'resolve', 'kind': 'bogus'}
        await handlers.apply(buttons[2])
        kept.extend(cl.user_session.get('rows')['m1'])

    # when
    in_chat(store, ALICE, 'operator', scenario)

    # then
    assert gone == [] and len(kept) == 6
    assert asks(store) == []


def test_the_buttons_after_a_resume_are_shown_only_when_the_cookie_login_is_the_chat_s_user(store: Store, tmp_path, monkeypatch):
    # given
    chat_app(store, tmp_path, monkeypatch)
    rows = []

    async def send(self):
        rows.append([a.label for a in self.actions])
        self.id = f'm{len(rows)}'
        return self

    monkeypatch.setattr(cl.Message, 'send', send)
    chat = chat_of(cards=[{'key': KEY, 'num': 14, 'status': 'open'}])

    async def resumed_by_alice():
        await handlers.follow(ALICE, THREAD, chat, 'en')

    # when
    in_chat(store, BOB, 'operator', resumed_by_alice)
    mismatched = list(rows)
    rows.clear()
    in_chat(store, ALICE, 'operator', resumed_by_alice)

    # then
    assert mismatched == [[]] and [len(r) for r in rows] == [6]
