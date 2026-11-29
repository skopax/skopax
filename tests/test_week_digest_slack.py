import json
import logging
from pathlib import Path

import pytest

from tests.conftest import AUTH
from tests.fake_slack import fake_slack
from tests.test_page_scan_seams import running
from tests.test_part_mail import Box
from tests.test_week_digest import (ALICE, BASE, CANARY_ANSWER, CANARY_CHAT, CANARY_PERSON, CANARY_QUESTION, CANARY_TITLE, KEY, MON_0759, MON_0800, NEXT_KEY, NEXT_MON, TUE, WED,
                                    hold, seed)
from skopax import messages, partmail, weekdigest
from skopax.config import load_settings
from skopax.slack import SlackDown, SlackError
from skopax.store import Store

SLACK_KEY = 'weekly-digest-slack:2026-W47'
NEXT_SLACK_KEY = 'weekly-digest-slack:2026-W48'
LOCALES = Path(weekdigest.__file__).parent / 'locale'


class Closed:
    enabled = False


class Both:
    def __init__(self, store: Store, mail_on=False, slack_on=True, autosend=True, box=None, slack=None, base_url=BASE):
        self.slack, self.post, self.api = slack or fake_slack()
        self.box = box if box is not None else Box()
        self.mail_on, self.slack_on, self.autosend = mail_on, slack_on, autosend
        held = partmail.PartMail(lambda: self.box, lambda: True, dict)
        self.digest = weekdigest.WeekDigest(store, lambda: self.mail_on, base_url, held, admins=lambda: [ALICE], slack=self.slack,
                                            on_slack=lambda: self.slack_on, autosend=lambda: self.autosend)

    def text(self) -> str:
        return self.post.posted[-1]['text']


def test_the_slack_setting_is_off_by_default_and_reads_its_environment_name():
    # when
    default = load_settings(env={})
    on = load_settings(env={'INVESTIGATE_WEEKLY_DIGEST_SLACK': 'true'})
    junk = load_settings(env={'INVESTIGATE_WEEKLY_DIGEST_SLACK': 'maybe'})
    mail_only = load_settings(env={'INVESTIGATE_WEEKLY_DIGEST': 'true'})

    # then
    assert (default.investigate_weekly_digest_slack, on.investigate_weekly_digest_slack, junk.investigate_weekly_digest_slack) == (False, True, False)
    assert mail_only.investigate_weekly_digest is True and mail_only.investigate_weekly_digest_slack is False


def test_the_slack_tunable_sits_next_to_the_mail_one_in_spend_and_limits(client):
    # when
    items = client.get('/api/admin/settings', headers=AUTH).json()['items']
    keys = [i['key'] for i in items]
    item = next(i for i in items if i['key'] == 'investigate.weekly-digest-slack')
    mail = next(i for i in items if i['key'] == 'investigate.weekly-digest')
    saved = client.put('/api/admin/settings', json={'key': 'investigate.weekly-digest-slack', 'value': 'true'}, headers=AUTH)

    # then
    assert (item['label'], item['kind'], item['group'], item['card']) == ('Weekly digest to Slack', 'bool', 'Investigator', 'Spend and limits')
    assert mail['label'] == 'Weekly digest by mail' and 'Everyone in the channel sees the spend and the guard counts' in item['help']
    assert keys.index('investigate.weekly-digest-slack') == keys.index('investigate.weekly-digest') + 1 and saved.status_code == 200


def test_off_by_default_nothing_is_posted_and_no_claim_is_taken(store: Store):
    # given
    seed(store)
    b = Both(store, slack_on=False)

    # when
    b.digest.run_once(MON_0800)

    # then
    assert b.digest.scheduled is False and b.post.calls == [] and not store.has_run(SLACK_KEY)


def test_on_with_autosend_off_nothing_is_posted_and_no_claim_is_taken(store: Store):
    # given
    seed(store)
    b = Both(store, autosend=False)

    # when
    b.digest.run_once(MON_0800)

    # then
    assert b.digest.scheduled is False and b.post.calls == [] and not store.has_run(SLACK_KEY)


def test_with_slack_not_configured_nothing_is_posted_and_no_claim_is_taken(store: Store):
    # given
    seed(store)
    b = Both(store, slack=(Closed(), None, None))

    # when
    b.digest.run_once(MON_0800)

    # then
    assert b.digest.scheduled is False and not store.has_run(SLACK_KEY)


def test_nothing_is_posted_before_monday_eight(store: Store):
    # given
    seed(store)
    b = Both(store)

    # when
    b.digest.run_once(MON_0759)

    # then
    assert b.post.calls == [] and not store.has_run(SLACK_KEY)


def test_it_posts_once_on_mondays_first_run_and_a_second_pod_or_run_does_not_post_again(store: Store):
    # given
    seed(store)
    first = Both(store)
    second = Both(store, slack=(first.slack, first.post, first.api))

    # when
    first.digest.run_once(MON_0800)
    second.digest.run_once(MON_0800)
    first.digest.run_once(TUE)
    first.digest.run_once(WED)

    # then
    assert len(first.post.posted) == 1 and store.has_run(SLACK_KEY) and not store.has_run(KEY)
    assert first.digest.scheduled is True


def test_the_next_week_posts_again_under_its_own_claim(store: Store):
    # given
    seed(store)
    b = Both(store)

    # when
    b.digest.run_once(MON_0800)
    b.digest.run_once(NEXT_MON)

    # then
    assert len(b.post.posted) == 2 and store.has_run(NEXT_SLACK_KEY)


def test_the_message_has_the_numbers_of_the_week_and_the_costs_link(store: Store):
    # given
    seed(store)
    hold(store, 'h1', 'held')
    hold(store, 'h2', 'held')
    hold(store, 'h3', 'releasing')
    hold(store, 'h4', 'done')
    b = Both(store)

    # when
    b.digest.run_once(MON_0800)

    # then
    assert b.text().splitlines() == [
        'Weekly digest, 16 to 22 Nov', 'AI spend last week: $12.40. Change against the week before: +24 %.', '',
        'Activity', '- Runs: 4', '- Busiest day: 17 Nov, $6.00', '',
        'Sources that cost most', '- Investigator runs: $6.00', '- Slack requests: $3.00', '- Guard: $1.50', '- Chat: $1.00', '- Gate: $0.40', '',
        'Guard', '- Checks: 6', '- Objections: 3', '- Objections, leak: 2', '- Objections, contradicted: 1', '- Answers held and waiting for an admin: 3', '',
        f'<{BASE}/#t=costs/7d|Open Costs>']


def test_the_message_holds_no_question_answer_card_title_chat_or_person(store: Store):
    # given
    seed(store)
    hold(store, 'h1', 'held')
    store.investigations.update_one({'_id': 'h1'}, {'$set': {'title': CANARY_TITLE, 'cardTitle': CANARY_TITLE}})
    b = Both(store)

    # when
    b.digest.run_once(MON_0800)

    # then
    text = b.text()
    assert all(c not in text for c in (CANARY_QUESTION, CANARY_ANSWER, CANARY_TITLE, CANARY_CHAT, CANARY_PERSON, 'canary')) and 'shop:a' not in text
    assert 'canary' not in str(b.post.posted[-1])


def test_an_unsafe_base_url_leaves_the_link_out(store: Store):
    # given
    seed(store)
    b = Both(store, base_url='https://skopax.example.com/a b')

    # when
    b.digest.run_once(MON_0800)

    # then
    assert 'Open Costs' not in b.text() and len(b.post.posted) == 1


def test_an_ampersand_in_the_base_url_reaches_slack_escaped(store: Store):
    # given
    seed(store)
    b = Both(store, base_url='https://skopax.example.com/?a=1&b=2')

    # when
    b.digest.run_once(MON_0800)

    # then
    assert 'a=1&amp;b=2' in b.text() and 'a=1&b=2' not in b.text()


def test_a_heading_with_slack_markup_is_escaped(store: Store, monkeypatch):
    # given
    seed(store)
    monkeypatch.setitem(messages.MESSAGES, 'mail.weekdigest.h.guard', 'Guard <!channel>')
    b = Both(store)

    # when
    b.digest.run_once(MON_0800)

    # then
    assert 'Guard &lt;!channel&gt;' in b.text() and '<!channel>' not in b.text()


def test_a_text_that_is_not_ascii_safe_for_slack_is_escaped(store: Store, monkeypatch):
    # given
    seed(store)
    monkeypatch.setitem(messages.MESSAGES, 'mail.weekdigest.runs', 'Runs <b> & {runs}')
    b = Both(store)

    # when
    b.digest.run_once(MON_0800)

    # then
    assert '- Runs &lt;b&gt; &amp; 4' in b.text()


def test_mail_only_still_mails_and_posts_nothing(store: Store):
    # given
    seed(store)
    b = Both(store, mail_on=True, slack_on=False)

    # when
    sent = b.digest.run_once(MON_0800)

    # then
    assert sent == 1 and len(b.box.sent) == 1 and b.post.calls == [] and store.has_run(KEY) and not store.has_run(SLACK_KEY)


def test_slack_only_posts_and_sends_no_mail(store: Store):
    # given
    seed(store)
    b = Both(store)

    # when
    sent = b.digest.run_once(MON_0800)

    # then
    assert sent == 0 and b.box.tried == [] and len(b.post.posted) == 1 and store.has_run(SLACK_KEY) and not store.has_run(KEY)


def test_both_channels_each_go_out_once_under_their_own_claim(store: Store):
    # given
    seed(store)
    b = Both(store, mail_on=True)

    # when
    b.digest.run_once(MON_0800)
    b.digest.run_once(TUE)

    # then
    assert len(b.box.sent) == 1 and len(b.post.posted) == 1 and store.has_run(KEY) and store.has_run(SLACK_KEY)


def test_with_slack_on_and_no_mail_server_slack_posts_and_the_mail_goes_out_later_that_week(store: Store):
    # given
    seed(store)
    b = Both(store, mail_on=True, box=Box(ready=False))

    # when
    b.digest.run_once(MON_0800)
    unclaimed = not store.has_run(KEY)
    b.box.is_ready = True
    b.digest.run_once(TUE)
    b.digest.run_once(WED)

    # then
    assert unclaimed and len(b.post.posted) == 1 and len(b.box.sent) == 1 and store.has_run(KEY) and store.has_run(SLACK_KEY)


def test_with_mail_on_and_slack_off_until_tuesday_mail_goes_first_and_slack_follows(store: Store):
    # given
    seed(store)
    b = Both(store, mail_on=True, slack_on=False)

    # when
    b.digest.run_once(MON_0800)
    b.slack_on = True
    b.digest.run_once(TUE)

    # then
    assert len(b.box.sent) == 1 and len(b.post.posted) == 1


def test_a_refused_post_is_logged_and_not_retried_that_week(store: Store, caplog):
    # given
    seed(store)
    b = Both(store, slack=fake_slack(post_fail=SlackError('ratelimited', code='ratelimited')))
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')

    # when
    b.digest.run_once(MON_0800)
    b.post.fail = False
    b.digest.run_once(TUE)

    # then
    assert len(b.post.calls) == 1 and b.post.posted == [] and store.has_run(SLACK_KEY)
    assert len([m for m in caplog.messages if 'Slack refused it (ratelimited)' in m]) == 1


def test_a_post_that_may_have_reached_slack_is_logged_and_not_retried_that_week(store: Store, caplog):
    # given
    seed(store)
    failure = SlackDown('Slack did not answer')
    failure.__cause__ = TimeoutError('read timed out')
    b = Both(store, slack=fake_slack(post_fail=failure))
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')

    # when
    b.digest.run_once(MON_0800)
    b.post.fail = False
    b.digest.run_once(TUE)

    # then
    assert len(b.post.calls) == 1 and store.has_run(SLACK_KEY)
    assert len([m for m in caplog.messages if 'may have gone out' in m]) == 1


def test_a_post_that_did_not_reach_slack_is_tried_again_on_a_later_pass(store: Store, caplog):
    # given
    seed(store)
    failure = SlackDown('Slack is down')
    failure.__cause__ = ConnectionRefusedError(61, 'refused')
    b = Both(store, slack=fake_slack(post_fail=failure))
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')

    # when
    b.digest.run_once(MON_0800)
    unclaimed = not store.has_run(SLACK_KEY)
    b.post.fail = False
    b.digest.run_once(TUE)
    b.digest.run_once(WED)

    # then
    assert unclaimed and len(b.post.posted) == 1 and len(b.post.calls) == 2 and 'did not reach Slack' in caplog.text


def test_an_unexpected_post_failure_never_escapes_and_is_not_retried_that_week(store: Store, caplog):
    # given
    seed(store)
    b = Both(store, mail_on=True, slack=fake_slack(post_fail=RuntimeError('boom')))
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')

    # when
    sent = b.digest.run_once(MON_0800)
    b.post.fail = False
    b.digest.run_once(TUE)

    # then
    assert sent == 1 and len(b.post.calls) == 1 and store.has_run(SLACK_KEY) and 'not posted this week' in caplog.text


def test_a_failed_post_does_not_hold_back_the_mail(store: Store):
    # given
    seed(store)
    b = Both(store, mail_on=True, slack=fake_slack(post_fail=SlackError('ratelimited', code='ratelimited')))

    # when
    sent = b.digest.run_once(MON_0800)

    # then
    assert sent == 1 and len(b.box.sent) == 1


def test_a_digest_that_cannot_be_built_releases_the_slack_claim_and_is_tried_again(store: Store, monkeypatch, caplog):
    # given
    seed(store)
    b = Both(store)
    caplog.set_level(logging.WARNING, 'skopax.weekdigest')
    real = store.ledger_between
    monkeypatch.setattr(store, 'ledger_between', lambda *a: (_ for _ in ()).throw(RuntimeError('boom')))

    # when
    b.digest.run_once(MON_0800)
    broken = (store.has_run(SLACK_KEY), len(b.post.calls))
    monkeypatch.setattr(store, 'ledger_between', real)
    b.digest.run_once(TUE)

    # then
    assert broken == (False, 0) and len(b.post.posted) == 1 and 'not built for Slack' in caplog.text


def test_the_post_is_noted_in_the_activity_log(store: Store):
    # given
    seed(store)
    b = Both(store)

    # when
    b.digest.run_once(MON_0800)

    # then
    assert any(a.get('text') == 'Weekly digest posted' for a in store.list_activity(None, 20))


def test_the_job_is_registered_once_slack_is_switched_on_with_no_mail_server(store: Store, tmp_path):
    # when
    with running(store, tmp_path, slack=fake_slack()[0]) as c:
        off = {j.name for j in c.app.state.scheduler.jobs}
        saved = c.put('/api/admin/settings', json={'key': 'investigate.weekly-digest-slack', 'value': 'true'}, headers=AUTH)
        on = {j.name for j in c.app.state.scheduler.jobs}

    # then
    assert weekdigest.RUN not in off and saved.status_code == 200 and weekdigest.RUN in on


@pytest.mark.parametrize('lang', ['de', 'es', 'fr', 'tr'])
def test_the_slack_message_reads_in_the_installed_language(store: Store, lang, monkeypatch):
    # given
    pack = json.loads((LOCALES / lang / 'messages.json').read_text(encoding='utf-8'))
    seed(store)
    messages.set_catalogs([(lang, {k: v for k, v in pack.items() if k.startswith(('mail.weekdigest.', 'costalert.'))})])
    b = Both(store)

    # when
    with messages.speaking(lang):
        b.digest.run_once(MON_0800)
    messages.set_catalogs([])

    # then
    assert pack['mail.weekdigest.spend'].format(spent='12.40') in b.text() and pack['costalert.link'].format(link=f'{BASE}/#t=costs/7d') in b.text()


def test_the_docs_describe_the_slack_setting_in_ascii():
    # given
    root = Path(weekdigest.__file__).parent.parent / 'docs'
    configuration = (root / 'configuration.md').read_text(encoding='utf-8')
    setup = (root / 'setup.md').read_text(encoding='utf-8')
    line = next(x for x in configuration.splitlines() if x.startswith('- `INVESTIGATE_WEEKLY_DIGEST_SLACK`'))
    paragraph = next(x for x in setup.splitlines() if x.startswith('**Weekly digest.**'))
    changelog = (root.parent / 'CHANGELOG.md').read_text(encoding='utf-8')

    # then
    assert '`investigate.weekly-digest-slack`' in line and 'default `false`' in line and 'everyone in the channel' in line.lower() and line.isascii()
    assert '`investigate.weekly-digest-slack`' in paragraph and 'everyone in the channel' in paragraph.lower() and paragraph.isascii()
    assert 'investigate.weekly-digest-slack' in changelog.split('\n## 0.7.11 ')[1].split('\n## ')[0]
