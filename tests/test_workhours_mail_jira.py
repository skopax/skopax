import dataclasses
import datetime as dt
import smtplib
from zoneinfo import ZoneInfo

import pytest
from pymongo.errors import DuplicateKeyError

from skopax import clock, jiraauto
from skopax.actors import POD_BY
from skopax.config import load_settings
from skopax.engine import iso
from skopax.jiraauto import JiraAuto
from skopax.mail import Mailer
from skopax.noticemail import GIVE_UP_S, KEEP_DAYS, NoticeMail
from skopax.notices import Notices
from skopax.store import Store
from tests.conftest import anomaly, state
from tests.mail_kit import CONFIG, faked
from tests.test_jira_auto import FakeBacklinks, FakeJira
from tests.test_notice_mail import people, sent
from tests.test_notifications import board

BERLIN = 'Europe/Berlin'
ALICE = 'alice@example.com'
BOB = 'bob@example.com'
CAROL = 'carol@example.com'
BASE = 'https://skopax.example.com'
CARD = 'log|checkout-service|ERROR|boom'
JIRA_KEY = 'log|checkout-service|ERROR|retry'


def at(text: str) -> float:
    return dt.datetime.strptime(text, '%Y-%m-%d %H:%M').replace(tzinfo=ZoneInfo(BERLIN)).timestamp()


FRIDAY_EVENING = at('2027-03-05 20:00')
MONDAY_NINE = at('2027-03-08 09:00')


class Box:
    def __init__(self, settings):
        self.settings = settings

    def __call__(self):
        return self.settings


class Clock:
    def __init__(self, now: float):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def berlin():
    clock.set_zone(BERLIN)


@pytest.fixture
def box():
    return Box(dataclasses.replace(load_settings(env={}), work_hours=True))


def wired(store: Store, now: Clock, box: Box) -> tuple[Notices, NoticeMail]:
    sender = NoticeMail(store, lambda: Mailer(CONFIG), base_url=BASE, clock=now, owner='pod-a', settings=box)
    return Notices(store, mail=sender), sender


def outbox(store: Store) -> list[dict]:
    return list(store.db['notice_mail'].find({}))


def fired(notices: Notices, key: str = CARD, sev: str = 'high', ev: str = 'reopened') -> int:
    return notices.fired([{'ev': ev, 'key': key}], [anomaly(key, sev, num=14, owner=ALICE)])


def test_a_fired_again_mail_for_a_high_card_waits_until_monday_and_is_sent_once(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))

    # when
    fired(notices)
    friday = sender.run_once()
    now.now = at('2027-03-06 03:00')
    fired(notices, ev='escalated')
    weekend = [sender.run_once() for now.now in (at('2027-03-06 03:01'), at('2027-03-07 12:00'), at('2027-03-08 08:59'))]
    now.now = MONDAY_NINE
    monday = sender.run_once()
    now.now = MONDAY_NINE + 600
    later = sender.run_once()

    # then
    assert (friday, weekend, monday, later) == (0, [0, 0, 0], 1, 0)
    assert [m['To'] for m in sent(smtp)] == [ALICE]
    assert len(outbox(store)) == 1, 'two held notices about one card collapse into one mail'
    assert sum(a['text'].startswith('Held until Mon 8 Mar 09:00') for a in store.card_activity(CARD, 20)) == 1


def test_a_critical_card_is_mailed_at_night(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'crit', num=14, owner=ALICE))

    # when
    fired(notices, sev='crit')
    done = sender.run_once()

    # then
    assert done == 1 and [m['To'] for m in sent(smtp)] == [ALICE]


def test_a_held_mail_is_not_given_up_or_expired_over_a_weekend(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    now = Clock(at('2027-03-05 18:30'))
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))

    # when
    fired(notices)
    held = outbox(store)[0]
    now.now = MONDAY_NINE
    down = sender.run_once()
    tried = outbox(store)[0]
    smtp.fail.clear()
    now.now = MONDAY_NINE + 3600
    retried = sender.run_once()
    done = outbox(store)[0]

    # then
    assert MONDAY_NINE - held['created'] > GIVE_UP_S
    assert held['state'] == 'queued' and held['due'] == MONDAY_NINE and held['heldAt'] == held['created']
    assert held['at'].timestamp() == MONDAY_NINE, 'the 3-day TTL counts from the release, not from the night'
    assert (down, retried) == (0, 1)
    assert tried['state'] == 'queued' and tried['tries'] == 1 and tried['releasedAt'] == MONDAY_NINE
    assert tried['at'].timestamp() == at('2027-03-10 15:00') and KEEP_DAYS == 3, 'the clean-up counts from the end of its 24 work hours of tries'
    assert done['state'] == 'sent' and len(sent(smtp)) == 2


def test_a_re_held_mail_is_tried_after_each_release_and_gives_up_after_a_day_of_open_tries(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    now = Clock(at('2027-03-04 20:00'))
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)

    # when
    tries: dict[str, int] = {}
    states: dict[str, str] = {}
    hour = at('2027-03-05 08:00')
    while hour <= at('2027-03-09 18:00'):
        now.now = hour
        before = len(sent(smtp))
        sender.run_once()
        day = dt.datetime.fromtimestamp(hour, ZoneInfo(BERLIN)).strftime('%a')
        tries[day] = tries.get(day, 0) + len(sent(smtp)) - before
        states[dt.datetime.fromtimestamp(hour, ZoneInfo(BERLIN)).strftime('%a %H')] = outbox(store)[0]['state']
        hour += 3600

    # then
    assert tries == {'Fri': 9, 'Sat': 0, 'Sun': 0, 'Mon': 9, 'Tue': 6}
    assert states['Sun 12'] == 'queued' and states['Tue 13'] == 'queued'
    assert states['Tue 14'] == 'expired' and outbox(store)[0]['state'] == 'expired'


def test_a_failing_mail_no_pass_re_held_overnight_is_still_tried_on_monday(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    now = Clock(at('2027-03-04 20:00'))
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)
    friday = [at('2027-03-05 09:00') + h * 3600 for h in range(9)]
    later = [at('2027-03-08 09:05') + h * 3600 for h in range(32)]

    # when
    tries: dict[str, int] = {}
    states: dict[str, str] = {}
    for now.now in friday + later:
        before = len(sent(smtp))
        sender.run_once()
        moment = dt.datetime.fromtimestamp(now.now, ZoneInfo(BERLIN))
        tries[moment.strftime('%a')] = tries.get(moment.strftime('%a'), 0) + len(sent(smtp)) - before
        states[moment.strftime('%a %H:%M')] = outbox(store)[0]['state']

    # then
    assert tries == {'Fri': 9, 'Mon': 9, 'Tue': 6}
    assert states['Mon 09:05'] == 'queued' and states['Tue 13:05'] == 'queued' and states['Tue 14:05'] == 'expired'


def test_a_re_hold_claimed_after_work_end_does_not_count_the_closed_minutes(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)

    # when
    for now.now in [MONDAY_NINE + h * 3600 for h in range(9)] + [at('2027-03-08 18:40')]:
        sender.run_once()
    row = outbox(store)[0]

    # then
    assert len(sent(smtp)) == 9
    assert row['state'] == 'queued' and row['due'] == at('2027-03-09 09:00')
    assert row['spentS'] == 9 * 3600 and 'releasedAt' not in row


def test_a_failing_released_mail_is_kept_by_the_clean_up_until_its_work_hours_are_used(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    now = Clock(at('2027-03-04 20:00'))
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)

    # when
    for now.now in [at('2027-03-05 09:00') + h * 3600 for h in range(9)]:
        sender.run_once()
    row = outbox(store)[0]

    # then
    assert len(sent(smtp)) == 9 and row['state'] == 'queued'
    assert row['at'].timestamp() >= MONDAY_NINE, 'the 3-day clean-up never removes it before Thursday 09:00'
    assert row['at'].timestamp() == at('2027-03-09 15:00')


def test_a_mail_whose_pods_stop_mid_morning_still_outlives_the_weekend(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    now = Clock(at('2027-03-04 20:00'))
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)

    # when
    for now.now in (at('2027-03-05 09:00'), at('2027-03-05 10:00')):
        sender.run_once()
    row = outbox(store)[0]

    # then
    assert len(sent(smtp)) == 2 and row['state'] == 'queued'
    assert row['at'].timestamp() == at('2027-03-09 15:00')


def test_a_failing_mail_with_the_setting_off_keeps_todays_clean_up_time(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch, send=smtplib.SMTPServerDisconnected('gone'))
    people(store, alice=None)
    box.settings = dataclasses.replace(box.settings, work_hours=False)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)

    # when
    for step in (0, 120, 3600):
        now.now = FRIDAY_EVENING + step
        sender.run_once()
    row = outbox(store)[0]

    # then
    assert len(sent(smtp)) == 3 and row['state'] == 'queued' and row['tries'] == 3
    assert row['at'].timestamp() == FRIDAY_EVENING
    assert not {'heldAt', 'releasedAt', 'spentS', 'key'} & set(row)


def test_an_auto_resolved_mail_at_night_is_dropped(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE, triage='handled'))

    # when
    notices.auto_resolved([CARD], {CARD: 'quiet for a day'})
    notices.jira_swept([{'card': CARD, 'issue': 'OPS-123', 'closed': 'Done'}])
    fired(notices, ev='cleared')
    night = sender.run_once()
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert (night, monday) == (0, 0)
    assert outbox(store) == [] and sent(smtp) == []


def test_a_person_resolving_a_card_for_a_colleague_is_held_then_dropped_if_it_stays_resolved(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))

    # when
    notices.add({'alice'}, 'resolved', BOB, anomaly(CARD, 'high', num=14, owner=ALICE), 'Fixed')
    held = [r['state'] for r in outbox(store)]
    store.anomalies.update_one({'_id': CARD}, {'$set': {'triage': 'handled'}})
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert held == ['queued']
    assert monday == 0 and sent(smtp) == []
    assert [r['state'] for r in outbox(store)] == ['skipped']


def test_a_card_muted_or_merged_overnight_gets_no_held_mail(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    other = 'log|payments|ERROR|x'
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE), anomaly(other, 'high', num=15, owner=ALICE))

    # when
    fired(notices)
    fired(notices, key=other)
    store.mute(CARD, 'noise', None, 'mute')
    store.anomalies.update_one({'_id': other}, {'$set': {'parent': 'log|payments|ERROR|host'}})
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert monday == 0 and sent(smtp) == []
    assert sorted(r['state'] for r in outbox(store)) == ['skipped', 'skipped']


def test_a_mail_queued_before_six_and_a_later_note_go_out_as_one_mail(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(at('2027-03-05 17:59'))
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))

    # when
    fired(notices)
    queued = [r.get('heldAt') for r in outbox(store)]
    now.now = at('2027-03-05 18:00')
    six = sender.run_once()
    now.now = FRIDAY_EVENING
    fired(notices, ev='escalated')
    now.now = MONDAY_NINE
    monday = sender.run_once()
    later = sender.run_once()

    # then
    assert queued == [None] and (six, monday, later) == (0, 1, 0)
    assert len(outbox(store)) == 1 and [m['To'] for m in sent(smtp)] == [ALICE]
    assert outbox(store)[0]['kind'] == 'escalated'


def closing_card(**extra) -> dict:
    return anomaly(CARD, 'high', status='cleared', num=14, owner=ALICE, followUp={'closeAt': iso(MONDAY_NINE + 6 * 3600), 'closeKind': 'fixed'}, **extra)


def test_a_closes_soon_mail_queued_before_six_and_delivered_after_is_held_until_monday(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(at('2027-03-05 17:59'))
    notices, sender = wired(store, now, box)
    board(store, closing_card())

    # when
    notices.add({'alice'}, 'closing', POD_BY, closing_card(), 'Fixed at Mon 15:00')
    now.now = at('2027-03-05 18:00') + 30
    evening = sender.run_once()
    held = outbox(store)
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert (evening, monday) == (0, 1)
    assert [(j['state'], j['due']) for j in held] == [('queued', MONDAY_NINE)]
    assert [m['To'] for m in sent(smtp)] == [ALICE]
    assert sum(a['text'].startswith('Held until Mon 8 Mar 09:00') for a in store.card_activity(CARD, 20)) == 1


def test_a_held_closes_soon_mail_is_dropped_when_the_card_fired_again_and_the_close_was_cancelled(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(at('2027-03-05 17:59'))
    notices, sender = wired(store, now, box)
    board(store, closing_card())
    notices.add({'alice'}, 'closing', POD_BY, closing_card(), 'Fixed at Mon 15:00')
    now.now = at('2027-03-05 18:00') + 30
    sender.run_once()

    # when
    store.anomalies.update_one({'_id': CARD}, {'$set': {'status': 'open', 'followUp.closeAt': None, 'followUp.cancelled': {'at': iso(at('2027-03-06 10:00')), 'why': 'fired'}}})
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert monday == 0 and sent(smtp) == []
    assert [j['state'] for j in outbox(store)] == ['skipped']


def test_a_held_closes_soon_mail_is_dropped_when_the_card_closed_meanwhile(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(at('2027-03-05 17:59'))
    notices, sender = wired(store, now, box)
    board(store, closing_card())
    notices.add({'alice'}, 'closing', POD_BY, closing_card(), 'Fixed at Mon 15:00')
    now.now = at('2027-03-05 18:00') + 30
    sender.run_once()

    # when
    store.anomalies.update_one({'_id': CARD}, {'$set': {'triage': 'handled'}})
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert monday == 0 and sent(smtp) == []
    assert [j['state'] for j in outbox(store)] == ['skipped']


def test_a_held_mail_for_a_card_cleared_overnight_is_not_sent(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))

    # when
    fired(notices)
    now.now = at('2027-03-06 02:00')
    store.anomalies.update_one({'_id': CARD}, {'$set': {'status': 'cleared'}})
    fired(notices, ev='cleared')
    night = sender.run_once()
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert (night, monday) == (0, 0) and sent(smtp) == []
    assert [r['state'] for r in outbox(store)] == ['skipped']


def test_a_mail_sent_at_once_replaces_the_held_one_for_that_card(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)

    # when
    now.now = at('2027-03-06 03:00')
    store.anomalies.update_one({'_id': CARD}, {'$set': {'sev': 'crit'}})
    fired(notices, sev='crit', ev='escalated')
    night = sender.run_once()
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert (night, monday) == (1, 0)
    assert [m['To'] for m in sent(smtp)] == [ALICE]
    assert sorted(r['state'] for r in outbox(store)) == ['sent', 'skipped']


class Racing:
    def __init__(self, real, between):
        self.real = real
        self.between = between

    def __getattr__(self, name):
        return getattr(self.real, name)

    def update_one(self, where, change, upsert=False):
        if upsert and self.between is not None:
            between, self.between = self.between, None
            between()
            raise DuplicateKeyError('E11000 duplicate key error')
        return self.real.update_one(where, change, upsert=upsert)


def test_two_pods_holding_mail_about_one_card_at_once_keep_one_held_row(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices_a, sender_a = wired(store, now, box)
    sender_b = NoticeMail(store, lambda: Mailer(CONFIG), base_url=BASE, clock=now, owner='pod-b', settings=box)
    notices_b = Notices(store, mail=sender_b)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    sender_a.outbox = Racing(sender_a.outbox, lambda: fired(notices_b, ev='escalated'))

    # when
    fired(notices_a)
    held = outbox(store)
    now.now = MONDAY_NINE
    monday = sender_a.run_once() + sender_b.run_once()

    # then
    assert len(held) == 1 and held[0]['state'] == 'queued'
    assert monday == 1 and [m['To'] for m in sent(smtp)] == [ALICE]


def test_two_held_rows_for_one_card_released_by_two_pods_send_one_mail(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender_a = wired(store, now, box)
    sender_b = NoticeMail(store, lambda: Mailer(CONFIG), base_url=BASE, clock=now, owner='pod-b', settings=box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)
    store.db['notice_mail'].insert_one(outbox(store)[0] | {'_id': 'held|twin'})

    # when
    now.now = MONDAY_NINE
    jobs = [sender_a.claim(), sender_b.claim()]
    done = [pod.attempt(Mailer(CONFIG), job, job['claimedAt'], []) for pod, job in zip((sender_a, sender_b), jobs)]

    # then
    assert sorted(done) == [0, 1] and [m['To'] for m in sent(smtp)] == [ALICE]
    assert sorted(r['state'] for r in outbox(store)) == ['sent', 'skipped']


def test_run_done_for_my_own_question_is_mailed_at_night(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None, bob=None, carol={'on': True, 'kinds': ['answer']})
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=BOB))

    # when
    notices.run_done([CARD], {'type': 'dive', 'requestedBy': ALICE}, 'done', 'Found the cause')
    notices.run_done([], {'type': 'ask', 'source': 'chat', 'chat': {'id': 'c1'}, 'requestedBy': CAROL, 'text': 'Why is checkout slow?'}, 'done', 'Because')
    night = sender.run_once()
    now.now = MONDAY_NINE
    monday = sender.run_once()

    # then
    assert (night, monday) == (2, 1)
    assert {m['To'] for m in sent(smtp)[:2]} == {ALICE, CAROL} and sent(smtp)[2]['To'] == BOB


def test_a_mail_without_a_card_is_never_held(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)

    # when
    notices.held([ALICE], 'r1', '#t=runs/r1')
    night = sender.run_once()

    # then
    assert night == 1 and [m['To'] for m in sent(smtp)] == [ALICE]
    assert 'heldAt' not in outbox(store)[0]


def test_turning_the_setting_off_sends_held_mail_on_the_next_pass(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)
    now.now += 60
    held = sender.run_once()

    # when
    box.settings = dataclasses.replace(box.settings, work_hours=False)
    now.now += 60
    released = sender.run_once()
    again = sender.run_once()

    # then
    assert (held, released, again) == (0, 1, 0)
    assert [m['To'] for m in sent(smtp)] == [ALICE]


def test_a_held_mail_due_while_still_closed_waits_for_the_next_work_start(store: Store, monkeypatch, berlin, box):
    # given
    smtp = faked(monkeypatch)
    people(store, alice=None)
    now = Clock(FRIDAY_EVENING)
    notices, sender = wired(store, now, box)
    board(store, anomaly(CARD, 'high', num=14, owner=ALICE))
    fired(notices)
    clock.set_zone('America/New_York')

    # when
    now.now = MONDAY_NINE
    early = sender.run_once()
    row = outbox(store)[0]
    now.now = row['due']
    late = sender.run_once()

    # then
    assert early == 0 and row['state'] == 'queued' and row['due'] > MONDAY_NINE
    assert dt.datetime.fromtimestamp(row['due'], ZoneInfo('America/New_York')).strftime('%a %H:%M') == 'Mon 09:00'
    assert late == 1 and [m['To'] for m in sent(smtp)] == [ALICE]


def jira_conf(**over):
    return dataclasses.replace(load_settings(env={}), **({'jira_auto': True, 'jira_auto_project': 'OPS', 'work_hours': True} | over))


def jira_card(sev: str, opened: float) -> dict:
    return anomaly(JIRA_KEY, sev, firstSeen=iso(opened))


def switched(store: Store, jira: FakeJira, settings, at_: float, ticks: Clock, backlinks=None) -> JiraAuto:
    made = JiraAuto(store, jira, lambda: settings, BASE, backlinks=backlinks, clock=ticks)
    made.observe(settings, at_)
    return made


def test_a_jira_task_for_a_high_card_is_filed_at_nine_not_at_night(store: Store, monkeypatch, berlin):
    # given
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)
    opened = at('2027-03-09 19:00')
    store.save_state(state(jira_card('high', opened)), None)
    jira, links = FakeJira(), FakeBacklinks()
    ticks = Clock(at('2027-03-09 17:00'))
    made = switched(store, jira, jira_conf(), ticks.now, ticks, backlinks=links)
    plan, _ = jiraauto.plan_of(jira_conf())

    # when
    night = []
    for ticks.now in (opened + 1200, at('2027-03-10 03:00'), at('2027-03-10 08:59')):
        night.append(made.run_once(ticks.now))
    verdict = made.judge(store.anomaly(JIRA_KEY), plan, opened - 60, at('2027-03-10 03:00'))
    ticks.now = at('2027-03-10 09:00')
    morning = made.run_once(ticks.now)
    again = made.run_once(ticks.now + 60)

    # then
    assert night == [0, 0, 0] and verdict == jiraauto.WORK_HOURS
    assert (morning, again) == (1, 0) and len(jira.created) == 1
    assert store.anomaly(JIRA_KEY)['ticket'] == 'OPS-121'
    assert links.sent == [(JIRA_KEY, 'OPS-121', 'system', True)]
    texts = [a['text'] for a in store.card_activity(JIRA_KEY, 50)]
    assert sum(t.startswith('Held until Wed 10 Mar 09:00') for t in texts) == 1, 'the card says once that the task waits for work hours'


def test_a_jira_task_for_a_critical_card_is_filed_at_night(store: Store, monkeypatch, berlin):
    # given
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)
    opened = at('2027-03-09 19:00')
    store.save_state(state(jira_card('crit', opened)), None)
    jira = FakeJira()
    ticks = Clock(at('2027-03-09 17:00'))
    made = switched(store, jira, jira_conf(), ticks.now, ticks)

    # when
    ticks.now = opened + 1200
    night = made.run_once(ticks.now)

    # then
    assert night == 1 and len(jira.created) == 1


def test_a_jira_task_queued_by_a_person_at_night_also_waits_for_work_hours(store: Store, monkeypatch, berlin):
    # given
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)
    store.save_state(state(jira_card('high', at('2027-03-01 10:00'))), None)
    jira = FakeJira()
    ticks = Clock(at('2027-03-09 17:00'))
    made = switched(store, jira, jira_conf(), ticks.now, ticks)

    # when
    ticks.now = at('2027-03-09 22:00')
    queued = made.queue_backlog(ALICE, ticks.now)
    night = made.run_once(ticks.now)
    morning = made.run_once(at('2027-03-10 09:00'))

    # then
    assert (queued, night, morning) == (1, 0, 1)


def test_the_jira_job_keeps_beating_at_night_so_cards_are_not_made_old(store: Store, berlin):
    # given
    opened = at('2027-03-09 19:00')
    store.save_state(state(jira_card('high', opened)), None)
    jira = FakeJira()
    ticks = Clock(at('2027-03-09 18:30'))
    made = switched(store, jira, jira_conf(), ticks.now, ticks)

    # when
    night = 0
    while ticks.now < at('2027-03-10 09:00'):
        night += made.run_once(ticks.now)
        ticks.now += 150
    since = store.jira_auto_state()['since']
    ticks.now = at('2027-03-10 09:00')
    morning = made.run_once(ticks.now)

    # then
    assert night == 0 and morning == 1
    assert since == iso(at('2027-03-09 18:30')), 'the start moment never moved, so the night card is not old'


def test_the_setting_off_files_a_high_card_at_night_as_before(store: Store, monkeypatch, berlin):
    # given
    monkeypatch.setattr(jiraauto, 'BEAT_STALE_S', 10 ** 9)
    opened = at('2027-03-09 19:00')
    store.save_state(state(jira_card('high', opened)), None)
    jira = FakeJira()
    ticks = Clock(at('2027-03-09 17:00'))
    made = switched(store, jira, jira_conf(work_hours=False), ticks.now, ticks)

    # when
    ticks.now = opened + 1200
    night = made.run_once(ticks.now)

    # then
    assert night == 1
