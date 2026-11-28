import datetime as dt
import json
import logging
import string
import time
from pathlib import Path

import pytest

from tests.conftest import AUTH
from tests.test_page_scan_seams import running
from tests.test_part_mail import WEEKLY, Box, outbox
from tests.fake_slack import fake_slack
from skopax import clock, costalert, mail, messages, partmail
from skopax.config import load_settings
from skopax.slack import SlackDown, SlackError
from skopax.store import Store

BASE = 'https://skopax.example.com'
ALICE, BOB = 'alice@example.com', 'bob@example.com'
MON_1000 = dt.datetime(2026, 11, 23, 10, 0, tzinfo=dt.timezone.utc).timestamp()
MON_2300 = dt.datetime(2026, 11, 23, 23, 0, tzinfo=dt.timezone.utc).timestamp()
TUE_0100 = dt.datetime(2026, 11, 24, 1, 0, tzinfo=dt.timezone.utc).timestamp()


class Closed:
    enabled = False


class Alert:
    def __init__(self, store: Store, percent=80, limit=10.0, slack=None, base_url=BASE, autosend=True, box=None, admins=(ALICE, BOB), mail_on=True):
        self.slack, self.post, self.api = slack or fake_slack()
        self.percent, self.limit, self.autosend, self.box, self.mail_on = percent, limit, autosend, box, mail_on
        self.people = list(admins)
        held = partmail.PartMail(lambda: self.box, lambda: self.mail_on, dict) if box is not None else None
        self.alert = costalert.CostAlert(store, self.slack, lambda: self.percent, lambda: self.limit, lambda: self.autosend, base_url, mail=held, admins=lambda: self.people)


def spend(store: Store, usd: float, now: float = MON_1000) -> None:
    store.add_spend(clock.day(now), usd)


def text_of(a: Alert) -> str:
    return a.post.posted[-1]['text']


def test_it_is_off_by_default(store: Store):
    # given
    spend(store, 50)
    a = Alert(store, percent=0)

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert a.alert.enabled is False and a.alert.scheduled is False and out is None and a.post.calls == []


def test_the_default_setting_is_zero_and_reads_its_environment_name():
    # when
    default = load_settings(env={})
    set_to = load_settings(env={'INVESTIGATE_COST_ALERT_PERCENT': '80'})
    high = load_settings(env={'INVESTIGATE_COST_ALERT_PERCENT': '250'})
    low = load_settings(env={'INVESTIGATE_COST_ALERT_PERCENT': '-5'})
    junk = load_settings(env={'INVESTIGATE_COST_ALERT_PERCENT': 'lots'})

    # then
    assert (default.investigate_cost_alert_percent, set_to.investigate_cost_alert_percent) == (0, 80)
    assert (high.investigate_cost_alert_percent, low.investigate_cost_alert_percent, junk.investigate_cost_alert_percent) == (100, 0, 0)


def test_the_tunable_sits_after_the_daily_limit_and_rejects_values_outside_zero_to_one_hundred(client):
    # when
    items = client.get('/api/admin/settings', headers=AUTH).json()['items']
    keys = [i['key'] for i in items]
    item = next(i for i in items if i['key'] == 'investigate.cost-alert-percent')
    too_high = client.put('/api/admin/settings', json={'key': 'investigate.cost-alert-percent', 'value': '101'}, headers=AUTH)
    negative = client.put('/api/admin/settings', json={'key': 'investigate.cost-alert-percent', 'value': '-1'}, headers=AUTH)
    fraction = client.put('/api/admin/settings', json={'key': 'investigate.cost-alert-percent', 'value': '2.5'}, headers=AUTH)
    fine = client.put('/api/admin/settings', json={'key': 'investigate.cost-alert-percent', 'value': '80'}, headers=AUTH)

    # then
    assert (item['label'], item['kind'], item['default'], item['low'], item['high'], item['group'], item['card'], item['unit']) == (
        'Cost alert (% of the daily limit)', 'int', '0', 0, 100, 'Investigator', 'Spend and limits', '%')
    assert item['help'] == "Sends one Slack message and one mail to the admins a day when today's spend reaches this share of the daily limit; 0 turns it off"
    assert keys.index('investigate.cost-alert-percent') == keys.index('investigate.daily-usd') + 1
    assert (too_high.status_code, negative.status_code, fraction.status_code, fine.status_code) == (422, 422, 422, 200)


@pytest.mark.parametrize('spent, fires', [(7.99, False), (8.0, True), (9.5, True)])
def test_it_fires_at_and_above_the_share_not_below(store: Store, spent: float, fires: bool):
    # given
    spend(store, spent)
    a = Alert(store)

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert (out is not None, len(a.post.posted)) == (fires, int(fires))


def test_one_hundred_percent_fires_when_the_limit_is_reached(store: Store):
    # given
    a = Alert(store, percent=100)
    spend(store, 9.99)

    # when
    below = a.alert.run_once(MON_1000)
    spend(store, 0.01)
    reached = a.alert.run_once(MON_1000 + 300)

    # then
    assert below is None and reached is not None and len(a.post.posted) == 1


def test_a_limit_of_zero_never_fires(store: Store):
    # given
    spend(store, 5)
    a = Alert(store, limit=0)

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert a.alert.enabled is False and out is None and a.post.calls == []


def test_it_is_off_while_slack_is_off(store: Store):
    # given
    spend(store, 9)
    a = Alert(store)
    a.slack = Closed()
    a.alert.slack = a.slack

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert a.alert.enabled is False and a.alert.scheduled is False and out is None and a.post.calls == []


def test_nothing_posts_or_is_claimed_while_slack_auto_send_is_off_and_it_still_posts_when_it_comes_on(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, autosend=False)

    # when
    off = a.alert.run_once(MON_1000)
    claimed = store.has_run(f'{costalert.RUN}:{clock.day(MON_1000)}')
    a.autosend = True
    on = a.alert.run_once(MON_1000 + 300)

    # then
    assert a.alert.scheduled is True and off is None and claimed is False and on is not None and len(a.post.posted) == 1


def test_it_fires_once_a_day_across_two_pods_and_passes(store: Store):
    # given
    spend(store, 9)
    one, two = Alert(store), Alert(store)

    # when
    outs = [one.alert.run_once(MON_1000), two.alert.run_once(MON_1000), one.alert.run_once(MON_1000 + 300), two.alert.run_once(MON_1000 + 600)]

    # then
    assert [o is not None for o in outs] == [True, False, False, False]
    assert len(one.post.posted) + len(two.post.posted) == 1


def test_changing_the_setting_during_the_day_does_not_send_it_again(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, percent=80)
    a.alert.run_once(MON_1000)

    # when
    a.percent = 95
    a.percent = 50
    again = a.alert.run_once(MON_1000 + 300)

    # then
    assert again is None and len(a.post.posted) == 1


def test_raising_the_share_after_it_fired_does_not_fire_it_again_that_day(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, percent=80)
    a.alert.run_once(MON_1000)

    # when
    a.percent = 100
    spend(store, 5)
    again = a.alert.run_once(MON_1000 + 300)

    # then
    assert again is None and len(a.post.posted) == 1


def test_it_turns_on_without_a_restart_and_fires_again_the_next_day(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, percent=0)
    a.alert.run_once(MON_1000)

    # when
    a.percent = 80
    first = a.alert.run_once(MON_1000 + 300)
    spend(store, 9, TUE_0100)
    next_day = a.alert.run_once(TUE_0100)

    # then
    assert first is not None and next_day is not None and len(a.post.posted) == 2


def test_the_day_is_the_local_day_the_spend_counter_uses(store: Store):
    # given
    clock.set_zone('Asia/Tokyo')
    spend(store, 9, MON_2300)
    a = Alert(store)

    # when
    same_local_day = a.alert.run_once(MON_2300)
    next_local_day = a.alert.run_once(TUE_0100)

    # then
    assert same_local_day is not None and next_local_day is None
    assert store.has_run(f'{costalert.RUN}:{clock.day(MON_2300)}')


def test_the_message_says_the_amounts_the_stop_and_links_to_costs(store: Store):
    # given
    spend(store, 8.5)
    a = Alert(store)

    # when
    a.alert.run_once(MON_1000)

    # then
    assert text_of(a) == ("Today's AI spend is $8.50 of the $10.00 daily limit (85 %).\n"
                          'At the limit the investigator stops, and with the guard on questions are refused and answers are held.\n'
                          f'<{BASE}/#t=costs|Open Costs>')
    assert a.post.posted[-1]['channel'] == '#ops'


@pytest.mark.parametrize('base', ['https://a.example.com/x|y', 'https://a.example.com/<x', 'https://a.example.com/x>', 'https://a.example.com/a b', 'https://a.example.com/a\tb',
                                  'https://a.example.com/a\nb', 'https://a.example.com/a\x07b', 'https://a.example.com/a\u00a0b', 'https://a.example.com/a\u2028b'])
def test_a_base_url_that_would_break_the_slack_link_leaves_the_link_out(store: Store, base: str):
    # given
    spend(store, 9)
    a = Alert(store, base_url=base)

    # when
    a.alert.run_once(MON_1000)

    # then
    assert text_of(a).count('\n') == 1 and '<' not in text_of(a) and '|' not in text_of(a)


@pytest.mark.parametrize('base, link', [('https://skopax.example.com/', '<https://skopax.example.com/#t=costs|Open Costs>'), ('http://skopax.local:8080', '<http://skopax.local:8080/#t=costs|Open Costs>'),
                                        ('https://x.example.com/?a=1&b=2', '<https://x.example.com/?a=1&amp;b=2/#t=costs|Open Costs>')])
def test_a_normal_base_url_keeps_the_link(store: Store, base: str, link: str):
    # given
    spend(store, 9)
    a = Alert(store, base_url=base)

    # when
    a.alert.run_once(MON_1000)

    # then
    assert text_of(a).split('\n')[-1] == link


def test_the_share_is_a_whole_number_rounded_down(store: Store):
    # given
    spend(store, 8.99)
    a = Alert(store, limit=9.0, percent=50)

    # when
    a.alert.run_once(MON_1000)

    # then
    assert '(99 %)' in text_of(a)


def test_without_a_base_url_the_message_has_no_link(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, base_url='')

    # when
    a.alert.run_once(MON_1000)

    # then
    assert text_of(a).count('\n') == 1 and 'Open Costs' not in text_of(a) and '#t=costs' not in text_of(a)


def test_the_message_follows_the_language_of_the_install(store: Store):
    # given
    pack = json.loads(Path(costalert.__file__).parent.joinpath('locale', 'tr', 'messages.json').read_text(encoding='utf-8'))
    messages.set_catalogs([('tr', {k: v for k, v in pack.items() if k.startswith('costalert.')})])
    spend(store, 8.5)
    a = Alert(store)

    # when
    with messages.speaking('tr'):
        a.alert.run_once(MON_1000)

    # then
    expected = '\n'.join([pack['costalert.spend'].format(spent='8.50', limit='10.00', share=85), pack['costalert.stop'], pack['costalert.link'].format(link=f'{BASE}/#t=costs')])
    assert text_of(a) == expected and "Today's" not in text_of(a)


def test_every_pack_words_the_alert_with_the_same_placeholders():
    # given
    keys = [k for k in messages.MESSAGES if k.startswith('costalert.')]
    names = {k: {f[1] for f in string.Formatter().parse(messages.MESSAGES[k]) if f[1]} for k in keys}
    packs = {lang: json.loads(Path(costalert.__file__).parent.joinpath('locale', lang, 'messages.json').read_text(encoding='utf-8')) for lang in ('de', 'es', 'fr', 'tr')}

    # then
    assert 'costalert' in messages.OUTBOUND and len(keys) == 3
    for lang, pack in packs.items():
        for k in keys:
            assert {f[1] for f in string.Formatter().parse(pack[k]) if f[1]} == names[k], (lang, k)


def test_an_activity_line_records_the_amounts(store: Store):
    # given
    spend(store, 8.5)
    a = Alert(store)

    # when
    a.alert.run_once(MON_1000)

    # then
    assert any(row.get('text') == 'Cost alert posted · $8.50 of $10.00 (85 %)' for row in store.list_activity(None, 10))


def test_a_post_that_did_not_reach_slack_is_tried_again_on_a_later_pass(store: Store):
    # given
    spend(store, 9)
    failure = SlackDown('Slack is down')
    failure.__cause__ = ConnectionRefusedError(61, 'refused')
    a = Alert(store, slack=fake_slack(post_fail=failure))

    # when
    first = a.alert.run_once(MON_1000)
    a.post.fail = False
    again = a.alert.run_once(MON_1000 + 300)
    later = a.alert.run_once(MON_1000 + 600)

    # then
    assert first is None and again is not None and later is None
    assert len(a.post.posted) == 1 and len(a.post.calls) == 2


def test_a_post_that_may_have_reached_slack_is_not_sent_again_today(store: Store):
    # given
    spend(store, 9)
    failure = SlackDown('Slack did not answer')
    failure.__cause__ = TimeoutError('read timed out')
    a = Alert(store, slack=fake_slack(post_fail=failure))

    # when
    first = a.alert.run_once(MON_1000)
    a.post.fail = False
    again = a.alert.run_once(MON_1000 + 300)

    # then
    assert (first, again) == (None, None) and len(a.post.calls) == 1


def test_a_refused_post_is_logged_and_not_retried_today(store: Store, caplog):
    # given
    spend(store, 9)
    a = Alert(store, slack=fake_slack(post_fail=SlackError('ratelimited', code='ratelimited')))
    caplog.set_level(logging.WARNING, 'skopax.costalert')

    # when
    first = a.alert.run_once(MON_1000)
    a.post.fail = False
    again = a.alert.run_once(MON_1000 + 300)

    # then
    assert (first, again) == (None, None) and len(a.post.calls) == 1
    assert len([m for m in caplog.messages if 'ratelimited' in m]) == 1


def test_an_unexpected_failure_never_escapes_the_job_and_is_not_retried_today(store: Store, caplog):
    # given
    spend(store, 9)
    a = Alert(store, slack=fake_slack(post_fail=RuntimeError('boom')))
    caplog.set_level(logging.WARNING, 'skopax.costalert')

    # when
    first = a.alert.run_once(MON_1000)
    a.post.fail = False
    again = a.alert.run_once(MON_1000 + 300)

    # then
    assert (first, again) == (None, None) and len(a.post.calls) == 1 and caplog.messages


def test_a_failing_store_never_escapes_the_job(store: Store, monkeypatch):
    # given
    a = Alert(store)
    monkeypatch.setattr(store, 'spent', lambda day: (_ for _ in ()).throw(RuntimeError('db down')))

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert out is None and a.post.calls == []


def test_the_job_is_registered_and_follows_the_setting(store: Store, tmp_path):
    # when
    with running(store, tmp_path, slack=fake_slack()[0]) as c:
        off = {j.name for j in c.app.state.scheduler.jobs}
        saved = c.put('/api/admin/settings', json={'key': 'investigate.cost-alert-percent', 'value': '80'}, headers=AUTH)
        on = {j.name for j in c.app.state.scheduler.jobs}
        live = c.app.state.cost_alert.percent()

    # then
    assert costalert.RUN not in off and saved.status_code == 200 and costalert.RUN in on and live == 80


def mails(a: Alert) -> list[dict]:
    return a.box.sent


def keys(store: Store) -> tuple[bool, bool]:
    day = clock.day(MON_1000)
    return store.has_run(f'{costalert.RUN}:{day}'), store.has_run(f'{costalert.MAIL_RUN}:{day}')


def test_mail_only_fires_once_to_the_admins_and_claims_only_the_mail_key(store: Store):
    # given
    spend(store, 8.5)
    a = Alert(store, slack=(Closed(), None, None), box=Box())

    # when
    a.alert.run_once(MON_1000)
    again = a.alert.run_once(MON_1000 + 300)

    # then
    assert a.alert.enabled is False and a.alert.mailing is True and a.alert.scheduled is True and again is None
    assert [m['to'] for m in mails(a)] == [[ALICE], [BOB]] and keys(store) == (False, True)
    assert all(m['subject'] == '[Skopax] AI spend reached 85 % of the daily limit' and m['kind'] == partmail.MAIL_KIND for m in mails(a))


def test_slack_only_is_unchanged_when_mail_is_not_set_up(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, box=Box(ready=False))

    # when
    a.alert.run_once(MON_1000)

    # then
    assert len(a.post.posted) == 1 and mails(a) == [] and a.box.tried == [] and keys(store) == (True, False)


def test_both_paths_fire_once_each_with_their_own_claim(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, box=Box())

    # when
    a.alert.run_once(MON_1000)
    a.alert.run_once(MON_1000 + 300)

    # then
    assert len(a.post.posted) == 1 and len(mails(a)) == 2 and keys(store) == (True, True)


def test_a_slack_post_that_never_left_is_retried_without_mailing_again(store: Store):
    # given
    spend(store, 9)
    failure = SlackDown('Slack is down')
    failure.__cause__ = ConnectionRefusedError(61, 'refused')
    a = Alert(store, slack=fake_slack(post_fail=failure), box=Box())

    # when
    a.alert.run_once(MON_1000)
    a.post.fail = False
    a.alert.run_once(MON_1000 + 300)

    # then
    assert len(a.post.posted) == 1 and len(mails(a)) == 2 and keys(store) == (True, True)


def test_a_mail_that_fails_does_not_block_slack_and_is_not_tried_again_today(store: Store, caplog):
    # given
    spend(store, 9)
    a = Alert(store, box=Box(down=True))
    caplog.set_level(logging.WARNING, 'skopax.partmail')

    # when
    a.alert.run_once(MON_1000)
    a.alert.run_once(MON_1000 + 300)

    # then
    assert len(a.post.posted) == 1 and a.box.tried == [ALICE] and keys(store) == (True, True)
    assert len(caplog.messages) == 1 and ALICE not in caplog.text and BOB not in caplog.text


def test_one_refused_recipient_does_not_stop_the_others(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, box=Box(refuse=(ALICE,)))

    # when
    a.alert.run_once(MON_1000)

    # then
    assert a.box.tried == [ALICE, BOB] and [m['to'] for m in mails(a)] == [[BOB]]


def test_a_mail_stage_that_raises_never_escapes_the_job_and_slack_still_posts(store: Store, caplog):
    # given
    spend(store, 9)
    a = Alert(store, box=Box())
    a.alert.admins = lambda: (_ for _ in ()).throw(RuntimeError('db down'))
    caplog.set_level(logging.WARNING, 'skopax.costalert')

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert out is not None and len(a.post.posted) == 1 and mails(a) == [] and caplog.messages


def test_the_recipients_are_the_active_admins_with_an_address_and_nobody_else():
    # given
    users = [{'email': 'Carl@Example.com', 'role': 'admin'}, {'email': ALICE, 'role': 'admin'}, {'email': 'alice@example.com', 'role': 'admin'}, {'email': 'op@example.com', 'role': 'operator'},
             {'email': 'view@example.com', 'role': 'viewer'}, {'email': 'off@example.com', 'role': 'admin', 'disabled': True}, {'email': '', 'role': 'admin'}, {'role': 'admin'},
             {'email': 'not an address', 'role': 'admin'}, None]

    # when
    found = costalert.admin_addresses(users)

    # then
    assert found == ['carl@example.com', ALICE]


def test_the_mail_has_the_two_sentences_a_link_to_costs_and_no_names_or_cards(store: Store):
    # given
    spend(store, 8.5)
    a = Alert(store, box=Box(), admins=(ALICE,))

    # when
    a.alert.run_once(MON_1000)

    # then
    [one] = mails(a)
    assert "Today's AI spend is $8.50 of the $10.00 daily limit (85 %)." in one['text']
    assert 'At the limit the investigator stops, and with the guard on questions are refused and answers are held.' in one['text']
    assert f'{BASE}/#t=costs' in one['text'] and f'href="{BASE}/#t=costs"' in one['html']
    assert 'responsible' not in one['text'] and 'card tags' not in one['text']
    assert 'admin' in one['text']


def test_the_mail_has_no_link_without_a_base_url(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, box=Box(), base_url='', admins=(ALICE,))

    # when
    a.alert.run_once(MON_1000)

    # then
    [one] = mails(a)
    assert '#t=costs' not in one['text'] and '#t=costs' not in one['html']


def test_the_mail_follows_the_language_of_the_install(store: Store):
    # given
    pack = json.loads(Path(costalert.__file__).parent.joinpath('locale', 'de', 'messages.json').read_text(encoding='utf-8'))
    messages.set_catalogs([('de', {k: v for k, v in pack.items() if k.startswith(('costalert.', 'mail.costalert.', 'mail.footer'))})])
    spend(store, 8.5)
    a = Alert(store, box=Box(), admins=(ALICE,))

    # when
    with messages.speaking('de'):
        a.alert.run_once(MON_1000)

    # then
    [one] = mails(a)
    assert one['subject'] == '[Skopax] ' + pack['mail.costalert.subject'].format(share=85)
    assert pack['costalert.spend'].format(spent='8.50', limit='10.00', share=85) in one['text'] and "Today's" not in one['text']


def test_every_pack_words_the_mail_with_the_same_placeholders():
    # given
    keys_ = [k for k in messages.MESSAGES if k.startswith('mail.costalert.')]
    names = {k: {f[1] for f in string.Formatter().parse(messages.MESSAGES[k]) if f[1]} for k in keys_}
    packs = {lang: json.loads(Path(costalert.__file__).parent.joinpath('locale', lang, 'messages.json').read_text(encoding='utf-8')) for lang in ('de', 'es', 'fr', 'tr')}

    # then
    assert len(keys_) == 4
    for lang, pack in packs.items():
        for k in keys_:
            assert {f[1] for f in string.Formatter().parse(pack[k]) if f[1]} == names[k], (lang, k)


def test_nothing_is_claimed_or_sent_when_neither_path_is_enabled(store: Store):
    # given
    spend(store, 9)
    a = Alert(store, autosend=False, box=Box(ready=False))

    # when
    out = a.alert.run_once(MON_1000)

    # then
    assert a.alert.scheduled is False and out is None and keys(store) == (False, False) and a.post.calls == [] and a.box.tried == []


def test_mail_stays_off_while_the_share_or_the_limit_is_off_and_below_the_share(store: Store):
    # given
    a = Alert(store, box=Box(), percent=0)
    spend(store, 7)

    # when
    off = a.alert.run_once(MON_1000)
    a.percent = 80
    below = a.alert.run_once(MON_1000)

    # then
    assert a.alert.mailing is True and off is None and below is None and a.box.tried == [] and keys(store) == (False, False)


def test_the_job_is_scheduled_when_only_mail_is_on(store: Store, tmp_path, outbox):
    # when
    with running(store, tmp_path, plugins=(WEEKLY,), investigate_cost_alert_percent=80, investigate_daily_usd=10.0) as c:
        names = {j.name for j in c.app.state.scheduler.jobs}
        state = c.app.state.cost_alert

    # then
    assert costalert.RUN in names and state.enabled is False and state.mailing is True


def test_the_admin_mail_goes_with_the_responsibles_mail_switch_off_and_a_ready_mail_server(store: Store, tmp_path, outbox):
    # given
    spend(store, 9, time.time())

    # when
    with running(store, tmp_path, plugins=(WEEKLY,), investigate_cost_alert_percent=80, investigate_daily_usd=10.0, tags_mail=False) as c:
        alert = c.app.state.cost_alert
        alert.admins = lambda: [ALICE]
        alert.run_once()

    # then
    assert [m['to'] for m in outbox.sent] == [[ALICE]] and store.has_run(f'{costalert.MAIL_RUN}:{clock.day(time.time())}')


def test_nothing_is_sent_or_claimed_with_the_switch_on_but_no_mail_server(store: Store, tmp_path, outbox):
    # given
    outbox.is_ready = False
    spend(store, 9, time.time())

    # when
    with running(store, tmp_path, plugins=(WEEKLY,), investigate_cost_alert_percent=80, investigate_daily_usd=10.0, tags_mail=True) as c:
        alert = c.app.state.cost_alert
        alert.admins = lambda: [ALICE]
        alert.run_once()
        scheduled = alert.scheduled

    # then
    assert outbox.tried == [] and scheduled is False and not store.has_run(f'{costalert.MAIL_RUN}:{clock.day(time.time())}')
