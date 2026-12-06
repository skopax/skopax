import dataclasses
import datetime as dt
import json
import math
import smtplib
import sys
from collections import Counter
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from skopax import clock, jiraauto, workhours
from skopax.app import create_app
from skopax.auth import SESSION_COOKIE
from skopax.autosend import AutoSend
from skopax.engine import PassResult, iso
from skopax.investigator.tools import Toolbox
from skopax.jiraauto import JiraAuto
from skopax.messages import msg
from skopax.remote import Reply
from skopax.routes import WORK_HOURS
from skopax.runtime import Runtime
from skopax.scheduler import Scheduler
from skopax.sessions import Sessions, session_secret
from skopax.slack import Slack
from skopax.store import Store
from tests.conftest import AUTH, settings
from tests.fake_slack import FakeSlackApi
from tests.mail_kit import CONFIG, FakeSMTP, faked
from tests.plugin_kit import no_loop
from tests.teams_kit import TECH, add_route
from tests.test_engine import item
from tests.test_investigator_tools import sources
from tests.test_jira_auto import FakeBacklinks, FakeJira
from tests.test_notice_mail import people

BERLIN = 'Europe/Berlin'
BASE = 'https://skopax.example.com'
ALICE = 'alice@example.com'
BOB = 'bob@example.com'
ROUTE_TO = 'ops-list@example.com'
RESOLVES = 'cart-errors|cart'
ASKED = 'search-latency|search'
FRIDAY_HIGH = 'checkout-errors|checkout'
CRITICAL = 'payments-down|payments'
WARNING = 'reviews-slow|reviews'
SUNDAY_HIGH = 'wishlist-errors|wishlist'
CLOSES = 'images-missing|images'
CARDS = (RESOLVES, ASKED, FRIDAY_HIGH, CRITICAL, WARNING, SUNDAY_HIGH, CLOSES)


def at(day: int, hour: int, minute: int = 0) -> float:
    return dt.datetime(2027, 3, day, hour, minute, tzinfo=ZoneInfo(BERLIN)).timestamp()


FRIDAY_DAY = at(19, 15)
START = at(19, 17, 30)
NIGHT = at(19, 18)
MONDAY = at(22, 9)
END = at(22, 9, 30)


class Wall:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def now(self) -> dt.datetime:
        return dt.datetime.fromtimestamp(self.t, dt.timezone.utc)


def when(t: float) -> str:
    return dt.datetime.fromtimestamp(t, ZoneInfo(BERLIN)).strftime('%a %H:%M')


def about(text: str) -> list[str]:
    return [k for k in CARDS if k in text or f"{k.split('|')[1]} / x" in text or f"{k.split('|')[1]} x" == text]


class Log:
    def __init__(self, wall: Wall):
        self.wall = wall
        self.threads: dict[str, str] = {}
        self.sent: list[tuple[float, str, str]] = []
        self.texts: list[tuple[float, str, str]] = []

    def add(self, path: str, keys: list[str], text: str = '') -> None:
        assert keys, f'a {path} send about no known card: {text[:200]}'
        for key in keys:
            self.sent.append((self.wall.t, path, key))
            self.texts.append((self.wall.t, key, text))

    def between(self, start: float, end: float = math.inf) -> list[tuple[str, str, str]]:
        return sorted((when(t), path, key) for t, path, key in self.sent if start <= t < end)


class SlackWire:
    def __init__(self, log: Log):
        self.log = log
        self.n = 0

    def __call__(self, token: str, payload: dict) -> dict:
        self.n += 1
        ts = f'1800000000.{self.n:06d}'
        text = json.dumps(payload, ensure_ascii=False)
        if payload.get('thread_ts'):
            self.log.add('slack-thread', [self.log.threads[payload['thread_ts']]], str(payload.get('text') or ''))
        elif str(payload.get('channel') or '').startswith('U'):
            self.log.add('slack-dm', about(text))
        else:
            keys = about(text)
            self.log.threads.update({ts: k for k in keys})
            self.log.add('slack', keys)
        return {'ok': True, 'channel': 'C123', 'ts': ts}


class TeamsWire:
    def __init__(self, log: Log):
        self.log = log

    def __call__(self, method, url, headers, data, timeout):
        self.log.add('teams', about(data if isinstance(data, str) else data.decode()))
        return Reply(None, {})


class JiraWire(FakeJira):
    def __init__(self, log: Log):
        super().__init__()
        self.log = log

    def create_issue(self, fields: dict) -> str:
        self.log.add('jira', about(fields['summary']))
        return super().create_issue(fields)


def mailer_of(log: Log):
    class Wire(FakeSMTP):
        def send_message(self, message, from_addr=None, to_addrs=None):
            subject = str(message['Subject'])
            path = 'email-route' if ROUTE_TO in (to_addrs or []) else 'mail ' + subject.split('] ', 1)[1].split(':', 1)[0]
            log.add(path, about(subject))
            return super().send_message(message, from_addr, to_addrs)
    return Wire


def pushed(key: str, sev: str) -> dict:
    return item(key, sev=sev, ns=key.split('|')[1] + '-ns')


def person(client, store: Store, wall: Wall):
    client.cookies.set(SESSION_COOKIE, Sessions(session_secret(store.db, settings()), 3600, 7200, clock=wall).issue(ALICE, 'operator', 'local'))
    return client


def weekend(store: Store, monkeypatch, on: bool) -> tuple[Log, dict]:
    clock.set_zone(BERLIN)
    wall = Wall(FRIDAY_DAY - 600)
    log = Log(wall)
    for name, module in list(sys.modules.items()):
        if name.startswith('skopax') and callable(getattr(module, 'utc_now', None)):
            monkeypatch.setattr(module, 'utc_now', wall.now)
    for quiet in (Scheduler, AutoSend, Runtime):
        monkeypatch.setattr(quiet, 'loop', no_loop)
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)
    faked(monkeypatch)
    monkeypatch.setattr(smtplib, 'SMTP', mailer_of(log))
    s = dataclasses.replace(settings(), work_hours=on, timezone=BERLIN, slack_post_sev='warn', auto_resolve_hours_high=6, auto_resolve_hours_warn=72,
                            investigate_follow_up_close_hours=2, business_days=False)
    store.save_state({'anomalies': [], 'initialized': True}, None)
    people(store, alice=None, bob=None)
    slack = Slack('xoxb-test', '#ops', SlackWire(log), FakeSlackApi({'U1': ALICE, 'U2': BOB}))
    jira_conf = dataclasses.replace(s, jira_auto=True, jira_auto_project='OPS')
    jira = JiraAuto(store, JiraWire(log), lambda: jira_conf, BASE, backlinks=FakeBacklinks(), clock=wall)
    firing: dict[str, dict] = {}
    with TestClient(create_app(s, store, slack=slack, transport=TeamsWire(log), clock=wall), base_url='https://skopax.dev.example.com') as client:
        app = client.app.state
        add_route(client, 'tech', TECH, keys='*', **{'min-sev': 'warn'})
        assert client.post('/api/admin/plugins/mail-server/instances', json={'name': 'mail', 'values': dict(CONFIG), 'enabled': True}, headers=AUTH).status_code == 201
        assert client.post('/api/admin/plugins/email/instances', json={'name': 'ops', 'values': {'recipients': ROUTE_TO, 'keys': '*', 'min-sev': 'warn'}, 'enabled': True}, headers=AUTH).status_code == 201
        for part in (app.routes, app.follow_ups, app.teams_posts):
            part.clock = wall
        jobs = {j.name: j for j in app.scheduler.jobs}
        for name in ('notice-mail', 'slack-clear-notes'):
            jobs[name].run.__self__.clock = wall
        jira.observe(jira_conf, wall.t)

        def tick():
            app.server_apply([PassResult('cf', True, 'ok', list(firing.values()), {}, ('cf',))], wall.t, None)
            assert app.routes.drain()
            app.auto_send.run_once()
            for job in app.scheduler.jobs:
                if job.name in JOBS:
                    job.run(wall.t)
            jira.run_once(wall.t)
            assert app.routes.drain()

        def ask():
            out, failed = Toolbox(sources(), store, app.investigator.effects, [ASKED], 'live', wall.t, BASE, run_id='run-ask', ask=True, asker=ALICE).call('slack_update', {'key': ASKED, 'text': 'Search is slow while the index rebuilds.'})
            assert not failed, out

        def update():
            out, failed = Toolbox(sources(), store, app.investigator.effects, [ASKED], 'live', wall.t, BASE, run_id='run-auto').call('slack_update', {'key': ASKED, 'text': 'The index rebuild is half done.'})
            assert not failed, out

        def mute():
            assert person(client, store, wall).post('/api/actions', json={'type': 'mute', 'key': WARNING, 'target': WARNING, 'hours': 168, 'label': 'Mute'}).status_code == 201

        def assign():
            assert person(client, store, wall).put('/api/assignee', json={'key': SUNDAY_HIGH, 'name': 'Bob', 'email': BOB}).status_code == 200

        script = {
            at(19, 20): lambda: (firing.pop(RESOLVES), firing.update({FRIDAY_HIGH: pushed(FRIDAY_HIGH, 'high')})),
            at(19, 22): ask,
            at(19, 23): update,
            at(20, 3): lambda: firing.update({CRITICAL: pushed(CRITICAL, 'crit')}),
            at(20, 9): lambda: firing.pop(CLOSES),
            at(20, 10): lambda: app.follow_ups.verdict(CLOSES, 'verify', 'fixed', 'The image service answers again.', None, 'run-check'),
            at(20, 11): lambda: firing.update({WARNING: pushed(WARNING, 'warn')}),
            at(21, 10): mute,
            at(21, 14): lambda: firing.update({SUNDAY_HIGH: pushed(SUNDAY_HIGH, 'high')}),
            at(21, 23): assign,
        }
        wall.t = FRIDAY_DAY
        firing.update({RESOLVES: pushed(RESOLVES, 'high'), ASKED: pushed(ASKED, 'high'), CLOSES: pushed(CLOSES, 'warn')})
        tick()
        wall.t = START
        while wall.t <= END:
            if wall.t in script:
                script[wall.t]()
            tick()
            wall.t += 60
        client.cookies.clear()
    return log, {'held': list(store.held_notices.find({})), 'rows': [r for r in store.route_retries() if r.get('reason') == WORK_HOURS],
                 'lines': [a['text'] for a in store.list_activity(None, 500, only=(workhours.KIND,))], 'closes': next((a for a in store.load()['anomalies'] if a['key'] == CLOSES), None),
                 'closed': [a['t'] for a in store.card_activity(CLOSES, 200) if a['text'].startswith('Closed as Fixed after the follow-up check')]}


JOBS = ('route-holds', 'held-notices', 'notice-mail', 'slack-reminders', 'slack-clear-notes', 'follow-ups', 'teams-posts')
DAYTIME = sorted([('Fri 15:00', path, key) for path in ('slack', 'email-route', 'teams') for key in (RESOLVES, ASKED, CLOSES)])
EVENING = [('Fri 17:30', 'jira', RESOLVES), ('Fri 17:30', 'jira', ASKED)]
OWN_ANSWER = [('Fri 22:00', 'slack-thread', ASKED)]
CRITICAL_AT_NIGHT = [('Sat 03:00', 'slack', CRITICAL), ('Sat 03:00', 'email-route', CRITICAL), ('Sat 03:00', 'teams', CRITICAL), ('Sat 03:10', 'jira', CRITICAL),
                     ('Sun 03:00', 'slack-thread', CRITICAL), ('Mon 03:00', 'slack-thread', CRITICAL)]
POSTED = {'slack': 1, 'teams': 1, 'email-route': 1, 'jira': 1}
ASSIGNED = {'slack-dm': 1, 'mail Assigned to you': 1}
NEW_OWNER_TOLD_OF_THE_POST = {'mail Posted to Slack': 1}


def released(lines: list[str]) -> list[str]:
    counted = {msg('workhours.released_one')} | {msg('workhours.released', n=n) for n in range(2, 100)}
    return [line for line in lines if line in counted]


def about_card(sends: list[tuple[str, str, str]], key: str) -> list[tuple[str, str]]:
    return [(w, path) for w, path, k in sends if k == key]


def test_a_weekend_with_the_setting_on(store: Store, monkeypatch):
    # given
    on = True

    # when
    log, left = weekend(store, monkeypatch, on)

    # then
    night, morning = log.between(NIGHT, MONDAY), log.between(MONDAY)
    assert log.between(0, START) == DAYTIME and log.between(START, NIGHT) == EVENING
    assert night == sorted(OWN_ANSWER + CRITICAL_AT_NIGHT)
    assert {w for w, _, _ in morning} == {'Mon 09:00'}
    assert Counter(path for _, path in about_card(morning, FRIDAY_HIGH)) == Counter(POSTED)
    assert Counter(path for _, path in about_card(morning, SUNDAY_HIGH)) == Counter(POSTED | ASSIGNED | NEW_OWNER_TOLD_OF_THE_POST)
    assert about_card(log.between(NIGHT), RESOLVES) == [] and about_card(log.between(START), WARNING) == []
    assert about_card(log.between(START), CLOSES) == [('Mon 09:00', 'slack-thread'), ('Mon 09:00', 'slack-thread')]
    assert [t for at_, k, t in log.texts if k == CLOSES and at_ == MONDAY and t.startswith('Looks fixed') and 'Closing as Fixed at 11:00' in t] != []
    assert left['closes']['followUp']['closeAt'] == iso(at(22, 11)) and left['closes'].get('triage') != 'handled' and left['closed'] == []
    assert about_card(morning, ASKED) == [('Mon 09:00', 'slack-thread'), ('Mon 09:00', 'slack-thread')]
    assert [t for at_, k, t in log.texts if k == ASKED and at_ == MONDAY and t.startswith('The index rebuild is half done.')] != []
    assert morning == sorted([('Mon 09:00', path, key) for key in (FRIDAY_HIGH, SUNDAY_HIGH) for path in POSTED] + [('Mon 09:00', path, SUNDAY_HIGH) for path in ASSIGNED]
                             + [('Mon 09:00', path, SUNDAY_HIGH) for path in NEW_OWNER_TOLD_OF_THE_POST]
                             + [('Mon 09:00', 'slack-thread', ASKED), ('Mon 09:00', 'slack-thread', ASKED), ('Mon 09:00', 'slack-thread', CLOSES), ('Mon 09:00', 'slack-thread', CLOSES)])
    assert released(left['lines']) != []
    assert (left['held'], left['rows']) == ([], [])


def test_the_same_weekend_with_the_setting_off_matches_today(store: Store, monkeypatch):
    # given
    on = False

    # when
    log, left = weekend(store, monkeypatch, on)

    # then
    assert log.between(0, START) == DAYTIME
    assert log.between(START) == sorted(EVENING + OWN_ANSWER + CRITICAL_AT_NIGHT + [
        ('Fri 20:00', 'slack', FRIDAY_HIGH), ('Fri 20:00', 'email-route', FRIDAY_HIGH), ('Fri 20:00', 'teams', FRIDAY_HIGH), ('Fri 20:10', 'jira', FRIDAY_HIGH),
        ('Fri 20:15', 'slack-thread', RESOLVES), ('Sat 02:01', 'slack-thread', RESOLVES), ('Fri 23:00', 'slack-thread', ASKED),
        ('Sat 09:15', 'slack-thread', CLOSES), ('Sat 10:00', 'slack-thread', CLOSES), ('Sat 12:00', 'slack-thread', CLOSES),
        ('Sat 11:00', 'slack', WARNING), ('Sat 11:00', 'email-route', WARNING), ('Sat 11:00', 'teams', WARNING), ('Sun 10:00', 'slack-thread', WARNING),
        ('Sat 15:00', 'slack-thread', ASKED), ('Sun 15:00', 'slack-thread', ASKED), ('Sat 20:00', 'slack-thread', FRIDAY_HIGH), ('Sun 20:00', 'slack-thread', FRIDAY_HIGH),
        ('Sun 14:00', 'slack', SUNDAY_HIGH), ('Sun 14:00', 'email-route', SUNDAY_HIGH), ('Sun 14:00', 'teams', SUNDAY_HIGH), ('Sun 14:10', 'jira', SUNDAY_HIGH),
        ('Sun 23:00', 'slack-dm', SUNDAY_HIGH), ('Sun 23:00', 'slack-thread', SUNDAY_HIGH), ('Sun 23:00', 'mail Assigned to you', SUNDAY_HIGH)])
    assert left['closed'] == [iso(at(20, 12))]
    assert (left['held'], left['rows'], left['lines']) == ([], [], [])
