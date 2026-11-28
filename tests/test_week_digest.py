import datetime as dt
import json
import logging
import string
from pathlib import Path

import pytest

from tests.conftest import AUTH
from tests.test_costs import row
from tests.test_page_scan_seams import running
from tests.test_part_mail import WEEKLY, Box, outbox
from skopax import clock, costalert, costs, messages, partmail, weekdigest
from skopax.config import load_settings
from skopax.store import Store
from skopax.users import Users

BASE = 'https://skopax.example.com'
ALICE, BOB = 'alice@example.com', 'bob@example.com'
LOCALES = Path(weekdigest.__file__).parent / 'locale'
SAME = {'mail.weekdigest.line', 'mail.weekdigest.source.chat', 'mail.weekdigest.source.gate', 'mail.weekdigest.source.mcp'} | {f'mail.weekdigest.category.{c}' for c in costs.GUARD_CATEGORIES}


def at(day: int, hour: int = 0, minute: int = 0, month: int = 11) -> float:
    return dt.datetime(2026, month, day, hour, minute, tzinfo=dt.timezone.utc).timestamp()


MON_0759, MON_0800, MON_0805, TUE, WED = at(23, 7, 59), at(23, 8), at(23, 8, 5), at(24, 10), at(25, 10)
NEXT_MON = at(30, 9)
KEY = 'weekly-digest:2026-W47'
NEXT_KEY = 'weekly-digest:2026-W48'
CANARY_QUESTION, CANARY_ANSWER, CANARY_TITLE, CANARY_CHAT, CANARY_PERSON = 'canary-question-7731', 'canary-held-answer-7731', 'canary-card-title-7731', 'canary-chat-7731', 'canary.person.7731@example.com'


class Digest:
    def __init__(self, store: Store, on=True, box=None, admins=(ALICE, BOB), base_url=BASE):
        self.box = box if box is not None else Box()
        self.on, self.people = on, list(admins)
        held = partmail.PartMail(lambda: self.box, lambda: True, dict)
        self.digest = weekdigest.WeekDigest(store, lambda: self.on, base_url, held, admins=lambda: self.people)


def usd(total: float) -> dict:
    return {'input': total}


def seed(store: Store) -> None:
    rows = [
        row('pod', usd(4.0), {'input': 10}, day='2026-11-17', run='r1', keys=('shop:a',)),
        row('pod', usd(2.0), {'input': 10}, day='2026-11-17', run='r1', keys=('shop:a',)),
        row('slack', usd(3.0), {'input': 10}, day='2026-11-19', run='r2', by=CANARY_PERSON),
        row('chat', usd(1.0), {'input': 10}, day='2026-11-20', run='r3', by=CANARY_PERSON),
        row('gate', usd(0.4), {'input': 10}, day='2026-11-21'),
        row('mcp', usd(0.3), {'input': 10}, day='2026-11-21'),
        row('page', usd(0.2), {'input': 10}, day='2026-11-22', run='r4'),
        row('guard', usd(0.25), {'input': 10}, day='2026-11-18', guardRun='g1', guardCategory='leak', guardFor='answer'),
        row('guard', usd(0.25), {'input': 10}, day='2026-11-18', guardRun='g2', guardCategory='leak', guardFor='answer'),
        row('guard', usd(0.25), {'input': 10}, day='2026-11-18', guardRun='g3', guardCategory='contradicted', guardFor='answer'),
        row('guard', usd(0.25), {'input': 10}, day='2026-11-18', guardRun='g4', guardCategory='none', guardFor='answer'),
        row('guard', usd(0.25), {'input': 10}, day='2026-11-18', guardRun='g5', guardCategory='none', guardFor='question'),
        row('guard', usd(0.25), {'input': 10}, day='2026-11-18', guardRun='g6', guardCategory='none', guardFor='question'),
        row('pod', usd(10.0), {'input': 10}, day='2026-11-12', run='r5'),
        row('pod', usd(50.0), {'input': 10}, day='2026-11-23', run='r6'),
        row('pod', usd(99.0), {'input': 10}, day='2026-11-08', run='r7'),
    ]
    for r in rows:
        store.add_ledger(r)


def hold(store: Store, run_id: str, outcome: str) -> None:
    store.investigations.insert_one({'_id': run_id, 'trigger': 'chat', 'keys': [], 'startedAt': '2026-11-21T10:00:00Z', 'outcome': outcome, 'usd': 0.01,
                                     'ask': {'text': CANARY_QUESTION, 'by': CANARY_PERSON}, 'recap': CANARY_CHAT, 'held': {'text': CANARY_ANSWER, 'until': '2026-11-30T10:00:00Z'}})


def lines(one: dict) -> list[str]:
    return one['text'].splitlines()


def sent_once(d: Digest, now: float = MON_0800) -> dict:
    d.digest.run_once(now)
    return d.box.sent[0]


def test_it_is_off_by_default_and_takes_no_claim_and_asks_no_question(store: Store, monkeypatch):
    # given
    seed(store)
    asked = []
    monkeypatch.setattr(store, 'ledger_between', lambda *a: asked.append(a) or [])
    d = Digest(store, on=False)

    # when
    sent = d.digest.run_once(MON_0800)

    # then
    assert sent == 0 and d.digest.scheduled is False and d.box.tried == [] and asked == [] and not store.has_run(KEY)


def test_the_setting_is_off_by_default_and_reads_its_environment_name():
    # when
    default = load_settings(env={})
    on = load_settings(env={'INVESTIGATE_WEEKLY_DIGEST': 'true'})
    junk = load_settings(env={'INVESTIGATE_WEEKLY_DIGEST': 'maybe'})

    # then
    assert (default.investigate_weekly_digest, on.investigate_weekly_digest, junk.investigate_weekly_digest) == (False, True, False)


def test_the_tunable_sits_right_after_the_cost_alert_in_spend_and_limits(client):
    # when
    items = client.get('/api/admin/settings', headers=AUTH).json()['items']
    keys = [i['key'] for i in items]
    item = next(i for i in items if i['key'] == 'investigate.weekly-digest')
    saved = client.put('/api/admin/settings', json={'key': 'investigate.weekly-digest', 'value': 'true'}, headers=AUTH)

    # then
    assert (item['label'], item['kind'], item['group'], item['card']) == ('Weekly digest by mail', 'bool', 'Investigator', 'Spend and limits')
    assert item['help'] == ("Mails the admins once a week, on Monday morning, with last week's AI spend, the sources that cost most, the guard objections and the answers still waiting for an admin; "
                            'needs a mail server')
    assert keys.index('investigate.weekly-digest') == keys.index('investigate.cost-alert-percent') + 1 and saved.status_code == 200


@pytest.mark.parametrize('zone, now, week', [
    ('UTC', MON_0759, None),
    ('UTC', MON_0800, ('2026-11-16', '2026-11-22')),
    ('UTC', at(22, 23, 59), ('2026-11-09', '2026-11-15')),
    ('UTC', at(29, 23, 59), ('2026-11-16', '2026-11-22')),
    ('UTC', at(30, 8), ('2026-11-23', '2026-11-29')),
    ('Asia/Tokyo', at(22, 22, 59), None),
    ('Asia/Tokyo', at(22, 23), ('2026-11-16', '2026-11-22')),
    ('Asia/Tokyo', at(22, 14, 59), ('2026-11-09', '2026-11-15')),
    ('Asia/Tokyo', at(29, 22, 59), None),
    ('Asia/Tokyo', at(29, 23), ('2026-11-23', '2026-11-29')),
    ('Europe/Berlin', at(26, 6, 59, month=10), None),
    ('Europe/Berlin', at(26, 7, month=10), ('2026-10-19', '2026-10-25')),
    ('Europe/Berlin', at(30, 5, 59, month=3), None),
    ('Europe/Berlin', at(30, 6, month=3), ('2026-03-23', '2026-03-29')),
])
def test_the_covered_week_is_the_last_full_local_week_and_goes_out_from_monday_eight(zone, now, week):
    # given
    clock.set_zone(zone)

    # when
    found = weekdigest.covered(now)

    # then
    assert (None if found is None else (found[0].isoformat(), found[1].isoformat())) == week


def test_nothing_goes_before_monday_eight_and_it_goes_at_eight_in_utc(store: Store):
    # given
    d = Digest(store)

    # when
    early = d.digest.run_once(MON_0759)
    claimed_early = store.has_run(KEY)
    d.digest.run_once(MON_0800)

    # then
    assert early == 0 and claimed_early is False and store.has_run(KEY) and [m['to'] for m in d.box.sent] == [[ALICE], [BOB]]


def test_the_monday_eight_rule_follows_the_install_time_zone(store: Store):
    # given
    clock.set_zone('Asia/Tokyo')
    d = Digest(store)

    # when
    d.digest.run_once(at(22, 22, 59))
    early = list(d.box.sent)
    d.digest.run_once(at(22, 23))

    # then
    assert early == [] and len(d.box.sent) == 2 and store.has_run(KEY) and '16 to 22 Nov' in d.box.sent[0]['subject']


def test_a_later_run_in_the_same_week_does_not_send_again(store: Store):
    # given
    d = Digest(store)

    # when
    d.digest.run_once(MON_0800)
    d.digest.run_once(MON_0805)
    d.digest.run_once(TUE)
    d.digest.run_once(at(28, 23, 59))

    # then
    assert [m['to'] for m in d.box.sent] == [[ALICE], [BOB]]


def test_the_next_week_sends_its_own_digest(store: Store):
    # given
    d = Digest(store)

    # when
    d.digest.run_once(MON_0800)
    d.digest.run_once(NEXT_MON)

    # then
    assert len(d.box.sent) == 4 and store.has_run(KEY) and store.has_run(NEXT_KEY) and '23 to 29 Nov' in d.box.sent[-1]['subject']


def test_two_instances_send_once(store: Store):
    # given
    one, two = Digest(store), Digest(store)

    # when
    one.digest.run_once(MON_0800)
    two.digest.run_once(MON_0800)
    two.digest.run_once(TUE)

    # then
    assert len(one.box.sent) + len(two.box.sent) == 2 and two.box.sent == []


def test_a_pod_that_first_runs_on_wednesday_still_sends(store: Store):
    # given
    d = Digest(store)

    # when
    d.digest.run_once(WED)

    # then
    assert [m['to'] for m in d.box.sent] == [[ALICE], [BOB]] and store.has_run(KEY)


def test_the_week_in_the_key_is_the_covered_week_by_iso_number():
    # then
    assert weekdigest.week_key(dt.date(2026, 11, 16)) == KEY and weekdigest.week_key(dt.date(2026, 12, 28)) == 'weekly-digest:2026-W53'
    assert weekdigest.week_key(dt.date(2027, 1, 4)) == 'weekly-digest:2027-W01'


def test_only_active_admins_with_an_address_get_it_whatever_other_mail_settings_say(store: Store, tmp_path, outbox):
    # given
    people = Users(store.db)
    people.create(ALICE, 'Alice', 'admin')
    people.create(BOB, 'Bob', 'viewer')
    people.create('op@example.com', 'Op', 'operator')
    people.create('gone@example.com', 'Gone', 'admin')
    people.set_disabled('gone@example.com', True)

    # when
    with running(store, tmp_path, plugins=(WEEKLY,), investigate_weekly_digest=True, tags_mail=False) as c:
        found = c.app.state.week_digest
        scheduled = found.scheduled
        found.run_once(MON_0800)

    # then
    expected = costalert.admin_addresses(Users(store.db).list())
    assert scheduled is True and ALICE in expected and BOB not in expected and [m['to'] for m in outbox.sent] == [[a] for a in expected]
    assert all(m['kind'] == partmail.MAIL_KIND for m in outbox.sent)


def test_the_job_is_registered_while_the_setting_is_on_and_a_mail_server_is_ready(store: Store, tmp_path, outbox):
    # when
    with running(store, tmp_path, plugins=(WEEKLY,)) as c:
        off = {j.name for j in c.app.state.scheduler.jobs}
        saved = c.put('/api/admin/settings', json={'key': 'investigate.weekly-digest', 'value': 'true'}, headers=AUTH)
        on = {j.name for j in c.app.state.scheduler.jobs}

    # then
    assert weekdigest.RUN not in off and saved.status_code == 200 and weekdigest.RUN in on


def test_nothing_is_sent_or_claimed_without_a_mail_server(store: Store, tmp_path, outbox):
    # given
    outbox.is_ready = False

    # when
    with running(store, tmp_path, plugins=(WEEKLY,), investigate_weekly_digest=True) as c:
        found = c.app.state.week_digest
        found.run_once(MON_0800)
        scheduled = found.scheduled

    # then
    assert outbox.tried == [] and scheduled is False and not store.has_run(KEY)


def test_a_box_that_is_not_ready_sends_and_claims_nothing(store: Store):
    # given
    d = Digest(store, box=Box(ready=False))

    # when
    sent = d.digest.run_once(MON_0800)

    # then
    assert sent == 0 and d.box.tried == [] and not store.has_run(KEY)


def test_with_no_admin_address_nothing_is_sent_and_the_week_stays_claimed(store: Store, caplog):
    # given
    d = Digest(store, admins=())
    caplog.set_level(logging.INFO, 'skopax.weekdigest')

    # when
    d.digest.run_once(MON_0800)
    d.people.append(ALICE)
    d.digest.run_once(TUE)

    # then
    assert d.box.tried == [] and store.has_run(KEY) and 'no active admin has a mail address' in caplog.text


def test_the_mail_has_the_numbers_of_the_week(store: Store):
    # given
    seed(store)
    hold(store, 'h1', 'held')
    hold(store, 'h2', 'held')
    hold(store, 'h3', 'releasing')
    hold(store, 'h4', 'done')
    d = Digest(store, admins=(ALICE,))

    # when
    one = sent_once(d)

    # then
    assert one['subject'] == '[Skopax] Weekly digest, 16 to 22 Nov'
    assert lines(one)[:26] == [
        'Weekly digest', '', 'Weekly digest, 16 to 22 Nov', '', 'AI spend last week: $12.40. Change against the week before: +24 %.', '',
        'Activity', '- Runs: 4', '- Busiest day: 17 Nov, $6.00', '',
        'Sources that cost most', '- Investigator runs: $6.00', '- Slack requests: $3.00', '- Guard: $1.50', '- Chat: $1.00', '- Gate: $0.40', '',
        'Guard', '- Checks: 6', '- Objections: 3', '- Objections, leak: 2', '- Objections, contradicted: 1', '- Answers held and waiting for an admin: 3', '',
        f'Open Costs: {BASE}/#t=costs/7d', '']
    assert lines(one)[26] == '-- ' or lines(one)[26].startswith('Sent automatically')
    assert f'href="{BASE}/#t=costs/7d"' in one['html'] and 'Page requests' not in one['text'] and 'MCP' not in one['text']


def test_the_week_before_with_no_spend_leaves_the_comparison_out(store: Store):
    # given
    store.add_ledger(row('pod', usd(2.5), {'input': 10}, day='2026-11-18', run='r1'))
    d = Digest(store, admins=(ALICE,))

    # when
    one = sent_once(d)

    # then
    assert 'AI spend last week: $2.50.' in lines(one) and 'against the week before' not in one['text']


@pytest.mark.parametrize('this, before, change', [(2.5, 5.0, '-50'), (10.0, 10.0, '0'), (10.0, 4.0, '+150'), (2.5, 3.0, '-17')])
def test_the_change_is_a_whole_percent_with_its_sign(store: Store, this: float, before: float, change: str):
    # given
    store.add_ledger(row('pod', usd(this), {'input': 10}, day='2026-11-18', run='r1'))
    store.add_ledger(row('pod', usd(before), {'input': 10}, day='2026-11-11', run='r0'))
    d = Digest(store, admins=(ALICE,))

    # when
    one = sent_once(d)

    # then
    assert f'Change against the week before: {change} %.' in one['text']


def test_a_week_with_no_spend_still_goes_out_with_zero_counts(store: Store):
    # given
    d = Digest(store, admins=(ALICE,), base_url='')

    # when
    one = sent_once(d)

    # then
    assert 'AI spend last week: $0.00.' in lines(one) and '- Runs: 0' in lines(one) and '- Checks: 0' in lines(one) and '- Objections: 0' in lines(one)
    assert '- Answers held and waiting for an admin: 0' in lines(one) and 'Busiest day' not in one['text'] and 'Sources that cost most' not in one['text']
    assert '#t=costs' not in one['text'] and '#t=costs' not in one['html']


def test_a_week_that_spans_two_months_names_both(store: Store):
    # given
    d = Digest(store, admins=(ALICE,))

    # when
    d.digest.run_once(at(7, 9, month=12))

    # then
    assert d.box.sent[0]['subject'] == '[Skopax] Weekly digest, 30 Nov to 6 Dec' and store.has_run('weekly-digest:2026-W49')


def test_a_new_guard_category_shows_up_without_a_change_here(store: Store, monkeypatch):
    # given
    monkeypatch.setattr(costs, 'CATEGORIES', costs.CATEGORIES + ('novel',))
    monkeypatch.setattr(costs, 'GUARD_CATEGORIES', costs.GUARD_CATEGORIES + ('novel',))
    store.add_ledger(row('guard', usd(0.1), {'input': 10}, day='2026-11-18', guardRun='g1', guardCategory='novel', guardFor='answer'))
    d = Digest(store, admins=(ALICE,))

    # when
    one = sent_once(d)

    # then
    assert '- Objections, novel: 1' in lines(one) and '- Objections: 1' in lines(one)


def test_the_mail_has_no_question_answer_chat_card_title_or_name(store: Store):
    # given
    seed(store)
    hold(store, 'h1', 'held')
    store.add_ledger(row('chat', usd(0.5), {'input': 10}, day='2026-11-18', run='h1', by=CANARY_PERSON, keys=(CANARY_TITLE,)))
    store.anomalies.insert_one({'_id': CANARY_TITLE, 'key': CANARY_TITLE, 'label': CANARY_TITLE, 'svc': 'checkout-service', 'sev': 'warn', 'status': 'open'})
    d = Digest(store)

    # when
    d.digest.run_once(MON_0800)

    # then
    assert d.box.sent
    for one in d.box.sent:
        everything = json.dumps([one['subject'], one['text'], one['html']])
        for canary in (CANARY_QUESTION, CANARY_ANSWER, CANARY_TITLE, CANARY_CHAT, CANARY_PERSON, 'canary'):
            assert canary not in everything


def test_a_ledger_read_that_hits_its_row_cap_is_logged_and_the_mail_still_goes(store: Store, caplog, monkeypatch):
    # given
    seed(store)
    monkeypatch.setattr(weekdigest, 'LEDGER_ROW_LIMIT', 1)
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')
    d = Digest(store)

    # when
    sent = d.digest.run_once(MON_0800)

    # then
    assert sent == 2 and 'row cap' in caplog.text


def test_a_ledger_read_under_its_row_cap_logs_no_warning(store: Store, caplog):
    # given
    seed(store)
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')
    d = Digest(store)

    # when
    sent = d.digest.run_once(MON_0800)

    # then
    assert sent == 2 and 'row cap' not in caplog.text


def test_a_failed_send_never_raises_keeps_the_week_claimed_and_is_not_tried_again(store: Store, caplog):
    # given
    d = Digest(store, box=Box(down=True))
    caplog.set_level(logging.WARNING)

    # when
    first = d.digest.run_once(MON_0800)
    second = d.digest.run_once(MON_0805)

    # then
    assert first == 0 and second == 0 and d.box.tried == [ALICE] and store.has_run(KEY) and ALICE not in caplog.text and BOB not in caplog.text


def test_a_build_that_fails_logs_the_kind_only_and_releases_the_claim_for_the_next_pass(store: Store, caplog, monkeypatch):
    # given
    d = Digest(store)
    monkeypatch.setattr(store, 'ledger_between', lambda *a: (_ for _ in ()).throw(RuntimeError('secret-detail-7731')))
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')

    # when
    out = d.digest.run_once(MON_0800)
    claimed = store.has_run(KEY)
    monkeypatch.undo()
    d.digest.run_once(MON_0805)

    # then
    assert out == 0 and claimed is False and 'secret-detail-7731' not in caplog.text and 'RuntimeError' in caplog.text and len(d.box.sent) == 2


def test_a_store_that_fails_never_escapes_the_job(store: Store, caplog, monkeypatch):
    # given
    d = Digest(store)
    monkeypatch.setattr(store, 'claim_run', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('db-down-7731')))
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')

    # when
    out = d.digest.run_once(MON_0800)

    # then
    assert out == 0 and d.box.tried == [] and 'db-down-7731' not in caplog.text and caplog.messages


def test_one_refused_recipient_does_not_stop_the_others(store: Store):
    # given
    d = Digest(store, box=Box(refuse=(ALICE,)))

    # when
    d.digest.run_once(MON_0800)

    # then
    assert d.box.tried == [ALICE, BOB] and [m['to'] for m in d.box.sent] == [[BOB]]


def test_an_activity_line_records_the_count_and_nothing_else(store: Store):
    # given
    seed(store)
    d = Digest(store)

    # when
    d.digest.run_once(MON_0800)

    # then
    found = [a for a in store.list_activity(None, 20) if 'Weekly digest' in str(a)]
    assert len(found) == 1 and 'mailed' in str(found[0]) and '2 of 2 admins' in str(found[0]) and ALICE not in str(found[0])


def test_the_mail_follows_the_language_of_the_install(store: Store):
    # given
    pack = json.loads((LOCALES / 'de' / 'messages.json').read_text(encoding='utf-8'))
    messages.set_catalogs([('de', {k: v for k, v in pack.items() if k.startswith(('mail.weekdigest.', 'mail.footer'))})])
    seed(store)
    d = Digest(store, admins=(ALICE,))

    # when
    with messages.speaking('de'):
        one = sent_once(d)

    # then
    assert one['subject'] == '[Skopax] ' + pack['mail.weekdigest.title'].format(first='16', last='22 Nov')
    assert pack['mail.weekdigest.spend'].format(spent='12.40') in one['text'] and pack['mail.weekdigest.source.pod'] in one['text']
    assert pack['mail.weekdigest.category'].format(label=pack['mail.weekdigest.category.leak'], n=2) in one['text'] and 'Weekly digest' not in one['text']


def test_every_pack_words_the_mail_with_the_same_placeholders():
    # given
    keys = [k for k in messages.MESSAGES if k.startswith('mail.weekdigest.')]
    names = {k: {f[1] for f in string.Formatter().parse(messages.MESSAGES[k]) if f[1]} for k in keys}
    packs = {lang: json.loads((LOCALES / lang / 'messages.json').read_text(encoding='utf-8')) for lang in ('de', 'es', 'fr', 'tr')}

    # then
    assert len(keys) == 34
    for lang, pack in packs.items():
        for k in keys:
            assert {f[1] for f in string.Formatter().parse(pack[k]) if f[1]} == names[k], (lang, k)
            assert pack[k] != messages.MESSAGES[k] or k in SAME, (lang, k)


def test_every_source_and_guard_category_the_costs_page_knows_has_a_label():
    # then
    from skopax.investigator.pricing import SOURCES
    assert all(f'mail.weekdigest.source.{s}' in messages.MESSAGES for s in SOURCES)
    assert all(f'mail.weekdigest.category.{c}' in messages.MESSAGES for c in costs.GUARD_CATEGORIES)


def test_the_docs_describe_the_setting_in_ascii():
    # given
    root = Path(weekdigest.__file__).parent.parent / 'docs'
    configuration = (root / 'configuration.md').read_text(encoding='utf-8')
    line = next(x for x in configuration.splitlines() if x.startswith('- `INVESTIGATE_WEEKLY_DIGEST`'))

    # then
    assert '`investigate.weekly-digest`' in line and 'default `false`' in line and 'Monday 08:00' in line and 'Upgrading to' not in line and line.isascii()
