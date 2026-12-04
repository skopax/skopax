import json

from skopax import actions as page_actions
from skopax.botauth import BotKeys
from skopax.operators import Operators
from skopax.remote import Reply
from skopax.teamsbuttons import Buttons
from skopax.teamsposts import TeamsPosts
from tests.conftest import settings, state
from tests.teams_inbound_kit import SERVICE, Feed, token
from tests.teams_kit import open_card, routes_of
from tests.test_teams_bot import APP, BOT, CONVERSATION, KEY, NOW, TENANT, Calls

AAD = '33333333-4444-5555-6666-777777777777'
ALI = 'ali.veli@example.com'
SPEC = BOT | {'tags': '', 'keys': 'log|checkout-*', 'min-sev': 'warn', 'buttons': 'true'}
MEMBER = {'id': '29:abc', 'name': 'Ali Veli', 'email': ALI, 'userPrincipalName': ALI, 'aadObjectId': AAD, 'tenantId': TENANT, 'userRole': 'user'}
AT = NOW + 600


class Bus(Calls):
    def __init__(self, member: dict | None = None, **kw):
        super().__init__(**kw)
        self.member = MEMBER if member is None else member
        self.member_error: Exception | None = None
        self.timeouts: list[tuple[str, float]] = []

    def __call__(self, method, url, headers, data, timeout):
        self.timeouts.append((url, timeout))
        if method == 'GET' and '/members/' in url:
            self.calls.append((method, url, dict(headers), None))
            if self.member_error is not None:
                raise self.member_error
            return Reply(self.member, {})
        return super().__call__(method, url, headers, data, timeout)

    def lookups(self) -> list:
        return [c for c in self.calls if c[0] == 'GET' and '/members/' in c[1]]


class Arena:
    def __init__(self, store, *cards: dict, spec: dict | None = None, member: dict | None = None, operators=(ALI,), keep=True):
        cards = cards or (open_card(KEY, sev='high', num=7),)
        self.store = store
        self.t = Bus(member)
        store.save({**state(*cards), 'initialized': True}, None)
        self.routes = routes_of(store, self.t, ('bot1', spec or SPEC), old=False)
        self.routes.push(store.load()['anomalies'], now=NOW)
        self.posts = TeamsPosts(store, self.routes, clock_=lambda: AT, name_of=lambda email: {ALI: 'Ali Veli'}.get(email, ''), pause=lambda s: None)
        self.feed = Feed()
        self.operators = Operators(lambda email: email in operators, None, settings())
        self.buttons = Buttons(store, self.routes, self.posts, self.operators, self.apply, BotKeys(fetch=self.feed), clock=lambda: AT)
        self.applied: list[dict] = []
        if keep:
            self.run()

    def set_buttons(self, on: bool) -> None:
        values = {k: v for k, v in (SPEC | {'buttons': 'true' if on else 'false'}).items() if k != 'client-secret'}
        self.routes.runtime.instances.put('teams', 'bot1', values, {}, 'tester')
        self.routes.runtime.refresh()

    def apply(self, action: dict) -> str:
        self.applied.append(action)
        return page_actions.apply(self.store, action)

    def run(self, later: float = 0) -> int:
        return self.posts.run_once(AT + later)

    def puts(self) -> list:
        return [c for c in self.t.calls if c[0] == 'PUT']

    def replies(self) -> list:
        return [c for c in self.t.calls if c[0] == 'POST' and c[1].endswith('/activities')]

    def actions_of(self, body: dict) -> list[dict]:
        content = (body.get('attachments') or [{}])[0].get('content') or body
        found = [a for b in content.get('body') or [] if b.get('type') == 'ActionSet' for a in b.get('actions') or []]
        return found

    def verbs(self, body: dict | None = None) -> list[str]:
        shown = body if body is not None else self.puts()[-1][3]
        return [a['verb'] for a in self.actions_of(shown)]

    def row_id(self, body: dict | None = None) -> str:
        shown = body if body is not None else self.puts()[-1][3]
        return self.actions_of(shown)[0]['data']['id']

    def activity(self, verb: str, row: str, aad: str = AAD, tenant: str = TENANT, service: str = SERVICE, **data) -> dict:
        return {'type': 'invoke', 'name': 'adaptiveCard/action', 'channelId': 'msteams', 'serviceUrl': service, 'from': {'id': '29:abc', 'aadObjectId': aad},
                'conversation': {'id': CONVERSATION}, 'channelData': {'tenant': {'id': tenant}},
                'value': {'action': {'type': 'Action.Execute', 'verb': verb, 'data': {'id': row} | data}, 'trigger': 'manual'}}

    def send(self, activity: dict, tok: str | None = None, **claims) -> tuple[int, dict | None]:
        given = tok if tok is not None else token(**({'audience': APP} | claims))
        return self.buttons.handle(f'Bearer {given}', json.dumps(activity).encode())

    def press(self, verb: str, row: str | None = None, **over) -> dict:
        data = {k: over.pop(k) for k in ('kind', 'ref') if k in over}
        claims = over.pop('claims', {})
        code, body = self.send(self.activity(verb, row or self.row_id(), **over, **data), **claims)
        assert code == 200, code
        return body

    def card(self, key: str = KEY) -> dict:
        return self.store.anomaly(key)


def texts_of(card: dict) -> list[str]:
    return [b.get('text') for b in card.get('body') or [] if b.get('type') == 'TextBlock']
