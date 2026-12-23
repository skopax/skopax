import logging

import pytest

from skopax.engine import iso as iso_at
from skopax.messages import msg, speaking
from skopax.plugins import teams
from skopax.plugins.teams import bot
from skopax.remote import Reply
from skopax.store import Store
from skopax.teamsposts import BASELINE, GIVE_UP_S, PER_RUN, TeamsPosts
from tests.conftest import state
from tests.teams_kit import Transport as WebhookTransport, open_card, route, routes_of, tag, texts
from tests.test_teams_bot import ACTIVITY, BOT, CONVERSATION, KEY, NOW, Calls, refused

OTHER = 'log|checkout-service|ERROR|other'
KEYROUTE = BOT | {'tags': '', 'keys': 'log|checkout-*', 'min-sev': 'warn'}
SAID = {'text': 'Orders cannot be finished right now; engineering is fixing it.', 'by': 'pod', 'at': '2026-11-09T16:00:00Z', 'kind': 'info'}


@pytest.fixture(autouse=True)
def fresh_tokens():
    bot.TOKENS.clear()
    yield
    bot.TOKENS.clear()


class Pods:
    def __init__(self, store: Store, routes, at: float = NOW + 600, holder: str = 'pod-a'):
        self.store = store
        self.at = at
        self.pod = TeamsPosts(store, routes, clock_=lambda: self.at, name_of=lambda email: {'ali.veli@example.com': 'Ali Veli'}.get(email, ''), pause=lambda s: None, holder=holder)

    def run(self, later: float = 0) -> int:
        return self.pod.run_once(self.at + later)


def posted(store: Store, *cards: dict, spec: dict = KEYROUTE, transport=None, **values):
    store.save({**state(*cards), 'initialized': True}, None)
    t = transport or Calls()
    routes = routes_of(store, t, ('bot1', spec), old=False, **values)
    routes.push(store.load()['anomalies'], now=NOW)
    t.calls.clear()
    return routes, t


def change(store: Store, key: str, **fields) -> None:
    unset = {k: '' for k, v in fields.items() if v is None}
    update: dict = {'$set': {k: v for k, v in fields.items() if v is not None}}
    if unset:
        update['$unset'] = unset
    store.anomalies.update_one({'_id': key}, update)
    store._teams_due({'_id': key})


def entries(store: Store, key: str = KEY) -> list:
    return [p for p in store.anomalies.find_one({'_id': key})['teamsPosts'] if p.get('ref')]


def puts(t: Calls) -> list:
    return [c for c in t.calls if c[0] == 'PUT']


def replies(t: Calls) -> list:
    return [c for c in t.calls if c[0] == 'POST' and c[1].endswith('/activities')]


HEADS = ('Taken by', 'Resolved', 'Marked as known', 'Muted', 'Unmuted', 'Stopped firing', 'Fired again', 'Reopened')


def status(body: dict) -> list[str]:
    return [t for t in texts(body) if t.startswith(HEADS)]


def taken(store: Store, key: str = KEY, num: int = 7) -> None:
    change(store, key, num=num, triage='progress', owner='ali.veli@example.com', triagedAt='2026-11-09T14:02:00Z')


def test_a_taken_card_redraws_its_bot_post_with_a_status_line_and_says_so_once_in_the_thread(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)
    pods = Pods(store, routes)

    # when
    first = pods.run()
    again = pods.run(120)

    # then
    assert (first, again) == (1, 0)
    assert len(puts(t)) == 1 and len(replies(t)) == 1
    body = puts(t)[0][3]
    assert status(body) == ['Taken by Ali Veli, 14:02']
    said_in_thread = replies(t)[0][3]
    assert said_in_thread['replyToId'] == ACTIVITY and 'Ali Veli took [#7](' in said_in_thread['text'] and '@' not in said_in_thread['text']
    assert puts(t)[0][1].endswith(f'/activities/{ACTIVITY}')


@pytest.mark.parametrize('fields, head, text', [
    ({'triage': 'handled', 'resolution': {'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z'}}, 'Resolved as fixed by Ali Veli', 'Ali Veli resolved [#7]'),
    ({'triage': 'handled', 'resolution': {'kind': 'handled', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z'}}, 'Resolved as no action needed by Ali Veli', 'as no action needed'),
    ({'triage': 'handled', 'resolution': {'kind': 'duplicate', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z', 'ref': '#3'}}, 'Resolved as a duplicate by Ali Veli', 'as a duplicate'),
    ({'triage': 'handled', 'triagedBy': 'auto', 'autoResolvedAt': '2026-11-09T14:02:00Z', 'resolution': {'kind': 'handled', 'by': 'auto', 'at': '2026-11-09T14:02:00Z'}}, 'Resolved automatically', 'was resolved automatically'),
    ({'status': 'cleared', 'clearedAt': '2026-11-09T13:40:00Z'}, 'Stopped firing', 'stopped firing'),
])
def test_each_state_change_gives_its_status_line_and_its_reply(store: Store, fields, head, text):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    change(store, KEY, num=7, **fields)

    # when
    Pods(store, routes).run()

    # then
    assert len(status(puts(t)[0][3])) == 1 and status(puts(t)[0][3])[0].startswith(head)
    assert text in replies(t)[0][3]['text'] and len(replies(t)) == 1 and '@' not in replies(t)[0][3]['text']


def test_known_noise_and_mutes_and_unmutes_are_told(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    pods = Pods(store, routes)
    change(store, KEY, num=7)

    # when
    store.mute(KEY, 'noise', iso_at(NOW + 90000), 'mute')
    pods.run()
    store.unmute(KEY)
    change(store, KEY, muted=None)
    pods.run(60)
    store.mute(KEY, 'known noise', None, 'known')
    pods.run(120)

    # then
    said_texts = [c[3]['text'] for c in replies(t)]
    assert 'was muted until' in said_texts[0] and said_texts[1].startswith('[#7](') and 'was unmuted' in said_texts[1] and 'known noise' in said_texts[2]
    assert [status(c[3])[0].split(',')[0].split(' until')[0] for c in puts(t)] == ['Muted', 'Unmuted', 'Marked as known noise']


def test_a_card_that_fires_again_or_is_reopened_is_told_by_what_it_was_before(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    pods = Pods(store, routes)
    change(store, KEY, num=7, status='cleared', clearedAt='2026-11-09T13:40:00Z')
    pods.run()
    change(store, KEY, status='open', clearedAt=None)
    pods.run(60)
    change(store, KEY, triage='handled', resolution={'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z'})
    pods.run(120)
    change(store, KEY, triage=None)

    # when
    pods.run(180)

    # then
    assert replies(t)[0][3]['text'].endswith('stopped firing.') and replies(t)[1][3]['text'].endswith('fired again.')
    assert replies(t)[2][3]['text'].endswith('as fixed.') and replies(t)[3][3]['text'].endswith('was reopened.') and len(replies(t)) == 4


def test_two_pods_and_repeated_passes_tell_a_change_exactly_once(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)
    one, two = Pods(store, routes, holder='pod-a'), Pods(store, routes, holder='pod-b')

    # when
    totals = [one.run(), two.run(), one.run(30), two.run(30)]

    # then
    assert totals == [1, 0, 0, 0] and len(puts(t)) == 1 and len(replies(t)) == 1


def test_a_pod_that_holds_the_claim_keeps_the_others_out_and_a_stale_claim_is_taken_over(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)
    entry = entries(store)[0]
    held = {'n': 1, 'sig': 'took|Ali Veli|', 'drew': False, 'tries': 0, 'next': 0, 'lease': NOW + 600 + 100, 'by': 'pod-x', 'since': iso_at(NOW + 590)}
    assert store.bot_post_swap(KEY, entry, None, None, {'pend': held})
    pods = Pods(store, routes)

    # when
    blocked = pods.run()
    taken_over = pods.run(200)

    # then
    assert blocked == 0 and taken_over == 1 and len(replies(t)) == 1


def test_a_failed_reply_is_tried_again_later_without_drawing_again_and_never_twice_after_it_worked(store: Store):
    # given
    class Flaky(Calls):
        def __call__(self, method, url, headers, data, timeout):
            if method == 'POST' and url.endswith('/activities') and not self.failed_once:
                self.failed_once = True
                self.calls.append((method, url, dict(headers), None))
                raise refused(500)
            return super().__call__(method, url, headers, data, timeout)

    flaky = Flaky()
    flaky.failed_once = False
    routes, t = posted(store, open_card(KEY, sev='high'), transport=flaky)
    taken(store)
    pods = Pods(store, routes)

    # when
    first = pods.run()
    soon = pods.run(10)
    later = pods.run(200)
    after = pods.run(400)

    # then
    assert (first, soon, later, after) == (1, 0, 1, 0)
    assert len(puts(t)) == 1, 'the card was drawn once; only the reply is tried again'
    assert len(replies(t)) == 2 and replies(t)[1][3]['text'].startswith('Ali Veli took')
    assert entries(store)[0]['told']['sig'].startswith('took|') and 'pend' not in entries(store)[0]


def test_a_post_that_kept_failing_for_a_day_is_given_up_once_and_a_refused_one_at_once(store: Store, caplog):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(OTHER, sev='high'), transport=Calls(later=refused(500)))
    taken(store)
    taken(store, OTHER, 8)
    pods = Pods(store, routes, at=NOW + 600)
    pods.run()
    caplog.clear()

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.teamsposts'):
        pods.run(GIVE_UP_S + 100)
        pods.run(GIVE_UP_S + 5000)

    # then
    assert [r.getMessage() for r in caplog.records if 'not brought up to date' in r.getMessage()].__len__() == 2
    assert all(p['told']['sig'].startswith('took|') for k in (KEY, OTHER) for p in entries(store, k))
    t.calls.clear()
    assert pods.run(GIVE_UP_S + 9000) == 0 and t.calls == []


def test_a_post_the_service_refuses_for_good_is_not_tried_again(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), transport=Calls(later=refused(404)))
    taken(store)
    pods = Pods(store, routes)

    # when
    pods.run()
    again = pods.run(100000)

    # then
    assert again == 0 and len(puts(t)) == 1 and replies(t) == []


def test_a_webhook_post_is_never_touched(store: Store):
    # given
    hook = WebhookTransport()
    store.save({**state(open_card(KEY, sev='high', tags=tag('seo'))), 'initialized': True}, None)
    routes = routes_of(store, hook, route('seo', 'https://hooks.example.com/w/seo?sig=SEO', tags='seo'), old=False)
    routes.tagged(store.load()['anomalies'], now=NOW)
    sent = len(hook.calls)
    taken(store)

    # when
    done = Pods(store, routes).run()

    # then
    assert done == 0 and len(hook.calls) == sent


def test_one_post_that_shows_several_cards_draws_the_right_row_and_the_reply_names_its_card(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(OTHER, sev='high'))
    change(store, KEY, num=7)
    change(store, OTHER, num=8, triage='handled', resolution={'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z'})

    # when
    Pods(store, routes).run()

    # then
    body = puts(t)[0][3]
    rows = texts(body)
    at = [i for i, x in enumerate(rows) if x.startswith('Resolved as fixed')]
    assert len(at) == 1 and '#8' in rows[at[0] - 1] and len(status(body)) == 1
    assert len(puts(t)) == 1 and len(replies(t)) == 1 and '[#8](' in replies(t)[0][3]['text'] and '[#7](' not in replies(t)[0][3]['text']


def test_each_card_of_a_shared_post_is_told_for_its_own_change(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(OTHER, sev='high'))
    change(store, KEY, num=7)
    taken(store)
    change(store, OTHER, num=8, status='cleared', clearedAt='2026-11-09T13:40:00Z')

    # when
    done = Pods(store, routes).run()

    # then
    assert done == 2 and len(puts(t)) == 2 and sorted(c[3]['text'].split('[')[1][:3] for c in replies(t)) == ['#7]', '#8]']
    assert sorted(x.split(' ')[0] for x in status(puts(t)[-1][3])) == ['Stopped', 'Taken']


def test_a_ref_whose_with_lacks_its_own_card_is_not_redrawn_for_that_card(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    entry = entries(store)[0]
    store.anomalies.update_one({'_id': KEY, 'teamsPosts.at': entry['at']}, {'$set': {'teamsPosts.$.with': [OTHER]}})
    taken(store)

    # when
    done = Pods(store, routes).run()

    # then
    assert done == 0 and t.calls == []


def test_a_business_post_draws_its_status_on_top_and_its_closing_is_said_by_the_fixed_reply_alone(store: Store):
    # given
    spec = BOT | {'tags': 'bizdev'}
    t = Calls()
    store.save({**state(open_card(KEY, tags=tag('bizdev'), business=SAID, sev='high')), 'initialized': True}, None)
    routes = routes_of(store, t, ('bot1', spec), old=False, fixed_posts=True)
    routes.tagged(store.load()['anomalies'], now=NOW)
    t.calls.clear()
    change(store, KEY, num=7, status='cleared', clearedAt=iso_at(NOW + 60))

    # when
    soon = routes.tagged(store.load()['anomalies'], now=NOW + 60 + 700)
    done = Pods(store, routes, at=NOW + 60 + 700).run()

    # then
    assert soon == {'teams/bot1:fixed': [KEY]}
    assert [c[3]['text'] for c in replies(t)][0].startswith('Fixed: Orders cannot be finished right now')
    assert not any(c[1].endswith('/v3/conversations') for c in t.calls)
    assert replies(t)[0][3]['replyToId'] == ACTIVITY and len(replies(t)) == 1
    assert done == 1 and texts(puts(t)[0][3])[1].startswith('Stopped firing')


def test_a_fixed_post_to_a_webhook_route_is_still_a_new_message(store: Store):
    # given
    hook = WebhookTransport()
    store.save({**state(open_card(KEY, tags=tag('bizdev'), business=SAID)), 'initialized': True}, None)
    routes = routes_of(store, hook, route('bizdev', 'https://hooks.example.com/w/biz?sig=BIZ', tags='bizdev'), old=False, fixed_posts=True)
    routes.tagged(store.load()['anomalies'], now=NOW)
    change(store, KEY, status='cleared', clearedAt=iso_at(NOW + 60))

    # when
    sent = routes.tagged(store.load()['anomalies'], now=NOW + 760)

    # then
    assert sent == {'teams/bizdev:fixed': [KEY]} and len(hook.calls) == 2


def test_nothing_changed_costs_one_query_and_no_call(store: Store, monkeypatch):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    pods = Pods(store, routes)
    asked = []
    real = store.bot_posts
    monkeypatch.setattr(store, 'bot_posts', lambda *a, **k: asked.append(1) or real(*a, **k))

    # when
    done = pods.run()

    # then
    assert done == 0 and len(asked) == 1 and t.calls == []


def test_a_rate_limit_pauses_the_instance_for_the_asked_time_and_a_run_has_a_cap(store: Store):
    # given
    class Limited(Calls):
        def __call__(self, method, url, headers, data, timeout):
            if method == 'PUT' and self.limited:
                self.limited = False
                self.calls.append((method, url, dict(headers), None))
                raise refused(429, {'Retry-After': '120'})
            return super().__call__(method, url, headers, data, timeout)

    limited = Limited()
    limited.limited = True
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(OTHER, sev='high'), transport=limited)
    taken(store)
    taken(store, OTHER, 8)
    pods = Pods(store, routes)

    # when
    first = pods.run()
    during = pods.run(60)
    after = pods.run(200)

    # then
    assert (first, during) == (1, 0) and after == 2
    assert len(replies(t)) == 2 and PER_RUN >= 2


def test_a_run_tells_at_most_its_cap_and_the_rest_waits_for_the_next_run(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(OTHER, sev='high'))
    taken(store)
    taken(store, OTHER, 8)
    pods = Pods(store, routes)
    pods.pod.per_run = 1

    # when
    first = pods.run()
    second = pods.run(30)
    third = pods.run(60)

    # then
    assert (first, second, third) == (1, 1, 0) and len(replies(t)) == 2


def test_every_status_and_reply_is_translated_in_every_language():
    # given
    from skopax import locales, messages

    names = ['took', 'resolved_fixed', 'resolved_handled', 'resolved_duplicate', 'known', 'muted', 'muted_open', 'unmuted', 'cleared', 'fired_again', 'reopened', 'auto']
    values = {'who': 'Ali Veli', 'at': '14:02', 'until': '10 Nov 14:02', 'card': '[#7](https://skopax.example.com/c/7)', 'text': 'Orders are slow.'}
    keys = [f'routes.bot_{kind}_{n}' for kind in ('status', 'reply') for n in names] + ['routes.bot_fixed_reply', 'routes.bot_card_word']
    english = [msg(k, **values) for k in keys]

    # when
    said = {}
    try:
        messages.set_catalogs([(lang, locales.read(lang).messages) for lang in ('de', 'es', 'fr', 'tr')])
        for lang in ('de', 'es', 'fr', 'tr'):
            with speaking(lang):
                said[lang] = [msg(k, **values) for k in keys]
    finally:
        messages.reset()

    # then
    for lang, found in said.items():
        assert all('{' not in x for x in found), lang
        assert [a == b for a, b in zip(found, english)] == [False] * len(keys), lang


def test_the_baseline_state_is_the_open_card_and_the_job_is_in_the_scheduler_list():
    # then
    assert BASELINE == 'open'
    assert teams.PLUGIN.outbound.update is teams.update and teams.PLUGIN.outbound.reply is teams.reply


def test_a_time_is_shown_in_the_install_zone(store: Store):
    # given
    from skopax import clock

    clock.set_zone('Asia/Tokyo')
    try:
        routes, t = posted(store, open_card(KEY, sev='high'))
        taken(store)

        # when
        Pods(store, routes).run()
    finally:
        clock.set_zone('UTC')

    # then
    assert status(puts(t)[0][3]) == ['Taken by Ali Veli, 9 Nov 23:02']


def test_the_time_of_an_event_comes_from_the_card_not_from_when_it_is_told(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)

    # when
    Pods(store, routes, at=NOW + 99999).run()

    # then
    assert status(puts(t)[0][3]) == ['Taken by Ali Veli, 9 Nov 14:02']


def test_a_pod_that_read_the_post_before_another_told_it_sends_nothing(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)
    stale = store.bot_posts()[0]
    first, second = Pods(store, routes, holder='pod-a'), Pods(store, routes, holder='pod-b')
    live = {r.instance: r for r in routes.routes()}
    first.pod._m = second.pod._m = []

    # when
    first.run()
    late = second.pod.one(stale['card'], stale['posts'][0], live, [], second.at)

    # then
    assert late[0] is False and len(puts(t)) == 1 and len(replies(t)) == 1


@pytest.mark.parametrize('field', ['update', 'reply'])
def test_a_plugin_whose_follow_up_hook_is_not_callable_is_left_out(field):
    # given
    import dataclasses

    from skopax.registry import Registry

    broken = dataclasses.replace(teams.PLUGIN, outbound=dataclasses.replace(teams.PLUGIN.outbound, **{field: 'x'}))

    # when
    found = Registry.of(broken).get('teams')

    # then
    assert found.state != 'ok'


def test_more_than_five_hundred_bot_cards_never_hide_the_newest_one(store: Store):
    # given
    old = [f'log|checkout-service|ERROR|n{i:04d}' for i in range(520)]
    store.save({**state(*[open_card(k, sev='high') for k in old]), 'initialized': True}, None)
    for k in old:
        store.teams_posted(k, {'route': 'bot1', 'plugin': 'teams', 'at': '2026-11-09T16:00:00Z', 'by': 'x', 'ok': True},
                           {'service': 'https://smba.trafficmanager.net/teams', 'conversation': f'{CONVERSATION}{k[-4:]}', 'activity': k[-4:]}, [k])
    t = Calls()
    routes = routes_of(store, t, ('bot1', KEYROUTE), old=False)
    pods = Pods(store, routes)
    pods.run()
    newest = old[-1]
    change(store, newest, num=9, triage='progress', owner='ali.veli@example.com', triagedAt='2026-11-09T14:02:00Z')

    # when
    done = pods.run(60)

    # then
    assert done == 1 and len(replies(t)) == 1 and 'Ali Veli took' in replies(t)[0][3]['text']
    assert store.anomalies.count_documents({'teamsDue': True}) == 0


def test_an_idle_pass_is_one_indexed_query_that_returns_nothing(store: Store, monkeypatch):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    pods = Pods(store, routes)
    pods.run()
    store.ensure_indexes()
    coll = store.anomalies
    asked = []

    class Spy:
        def __getattr__(self, name):
            return getattr(coll, name)

        def find(self, *a, **k):
            asked.append(a[0] if a else k.get('filter'))
            return coll.find(*a, **k)

    monkeypatch.setattr(store, 'anomalies', Spy())

    # when
    done = pods.run(60)

    # then
    assert done == 0 and asked == [{'$or': [{'teamsDue': True}, {'teamsDueAt': {'$lte': NOW + 660}}]}] and t.calls == []
    assert any(v.get('partialFilterExpression') == {'teamsDue': True} for v in coll.index_information().values())
    assert any(v.get('key') == [('teamsDueAt', 1)] for v in coll.index_information().values())


def test_the_real_writers_mark_a_bot_card_and_a_stale_settle_does_not_clear_a_newer_change(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    Pods(store, routes).run()
    assert store.anomalies.find_one({'_id': KEY}).get('teamsDue') is None
    seq = store.bot_posts()
    assert seq == []

    # when
    store.triage(KEY, 'progress', owner='ali.veli@example.com')
    flagged = store.anomalies.find_one({'_id': KEY})
    store.mute(KEY, 'noise', iso_at(NOW + 90000), 'mute')
    again = store.anomalies.find_one({'_id': KEY})
    late = store.bot_settled(KEY, flagged['teamsSeq'])

    # then
    assert flagged['teamsDue'] is True and again['teamsSeq'] == flagged['teamsSeq'] + 1 and late is False
    assert store.anomalies.find_one({'_id': KEY})['teamsDue'] is True


def test_a_state_change_saved_by_a_pass_marks_the_card_and_a_quiet_pass_leaves_the_entry_alone(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    pods = Pods(store, routes)
    taken(store)
    pods.run()
    before = entries(store)

    # when
    store.save(store.load(), None)
    store.save(store.load(), None)
    quiet = store.anomalies.find_one({'_id': KEY})
    loaded = store.load()
    loaded['anomalies'][0]['status'] = 'cleared'
    store.save(loaded, None)
    changed = store.anomalies.find_one({'_id': KEY})

    # then
    assert entries(store) == before and before[0]['ref']['activity'] == ACTIVITY and quiet.get('teamsDue') is None
    assert changed['teamsDue'] is True and 'teamsDue' not in str(store.load()) and 'teamsSeq' not in str(store.load())


def test_a_redraw_names_the_people_in_plain_text_with_no_mention_markup_or_entities(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), spec=KEYROUTE | {'mentions': 'alice@example.com'})
    taken(store)

    # when
    Pods(store, routes).run()

    # then
    body = puts(t)[0][3]
    content = body['attachments'][0]['content']
    assert 'entities' not in content['msteams'] and '<at>' not in str(content) and any('Alice' in x for x in texts(body))


def test_a_route_that_is_off_for_now_keeps_the_change_and_one_that_is_gone_drops_it(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)
    pods = Pods(store, routes)
    store.db['instances'].update_many({}, {'$set': {'enabled': False}})
    routes.runtime.refresh()

    # when
    off = pods.run()
    held = entries(store)[0].get('told')
    store.db['instances'].update_many({}, {'$set': {'enabled': True}})
    routes.runtime.refresh()
    back = pods.run(30)

    # then
    assert (off, held, back) == (0, None, 1) and len(replies(t)) == 1


def test_a_removed_route_ends_the_change_without_sending(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    taken(store)
    store.db['instances'].delete_many({})
    routes.runtime.refresh()

    # when
    done = Pods(store, routes).run()

    # then
    assert done == 0 and t.calls == [] and entries(store)[0]['told']['sig'].startswith('took|')


def test_a_person_without_a_known_name_is_someone_and_never_an_address_part(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    change(store, KEY, num=7, triage='progress', owner='bob.jones@example.com', triagedAt='2026-11-09T14:02:00Z')

    # when
    Pods(store, routes).run()

    # then
    assert status(puts(t)[0][3])[0].startswith('Taken by someone') and replies(t)[0][3]['text'].startswith('someone took')
    assert 'bob' not in str(puts(t)[0][3]).lower() and 'bob' not in replies(t)[0][3]['text'].lower()


def test_an_info_post_waits_for_its_fixed_reply_and_says_the_change_itself_when_none_comes(store: Store):
    # given
    t = Calls()
    store.save({**state(open_card(KEY, tags=tag('bizdev'), business=SAID, sev='high')), 'initialized': True}, None)
    routes = routes_of(store, t, ('bot1', BOT | {'tags': 'bizdev'}), old=False, fixed_posts=True)
    routes.tagged(store.load()['anomalies'], now=NOW)
    t.calls.clear()
    change(store, KEY, num=7, triage='handled', resolution={'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': iso_at(NOW + 60)}, triagedAt=iso_at(NOW + 60))
    pods = Pods(store, routes, at=NOW + 120)

    # when
    drawn = pods.run()
    waiting = pods.run(200)
    after = pods.run(1100)

    # then
    assert drawn == 1 and len(puts(t)) == 1 and waiting == 0
    assert after == 1 and len(replies(t)) == 1 and replies(t)[0][3]['text'].startswith('Ali Veli resolved')


def test_each_merged_card_row_of_a_business_post_shows_its_own_status(store: Store):
    # given
    t = Calls()
    kid = 'log|checkout-service|ERROR|kid'
    store.save({**state(open_card(KEY, tags=tag('bizdev'), business=SAID, sev='high'), open_card(kid, parent=KEY, business=SAID | {'text': 'Cart is slow.'})), 'initialized': True}, None)
    routes = routes_of(store, t, ('bot1', BOT | {'tags': 'bizdev'}), old=False)
    routes.tagged(store.load()['anomalies'], now=NOW)
    t.calls.clear()
    change(store, kid, num=8, triage='handled', resolution={'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z'}, triagedAt='2026-11-09T14:02:00Z')
    taken(store)

    # when
    Pods(store, routes).run()

    # then
    rows = texts(puts(t)[0][3])
    assert any('Cart is slow.' in x and 'Resolved as fixed by Ali Veli' in x for x in rows) and any(x.startswith('Taken by') for x in rows)


def test_a_follow_up_close_and_an_auto_assignment_mark_a_bot_card(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high', followUp={'closeAt': '2026-11-10T00:00:00Z'}, status='cleared'))
    change(store, KEY, status='cleared', clearedAt='2026-11-09T13:00:00Z', followUp={'closeAt': '2026-11-10T00:00:00Z'}, num=7)
    pods = Pods(store, routes)
    pods.run()
    assert store.anomalies.find_one({'_id': KEY}).get('teamsDue') is None

    # when
    closed = store.close_follow_up(KEY, '2026-11-10T00:00:00Z', {'kind': 'handled', 'by': 'auto'})
    done = pods.run(60)

    # then
    assert closed is True and store.anomalies.find_one({'_id': KEY}).get('teamsDue') is None
    assert done == 1 and replies(t)[-1][3]['text'].endswith('was resolved automatically.')


@pytest.mark.parametrize('how', ['diff', 'replace'])
def test_a_told_marker_written_between_the_read_and_the_write_of_a_state_save_survives(store: Store, monkeypatch, how):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    entry = entries(store)[0]
    snapshot = store.load()
    mine = store.load()
    mine['anomalies'][0]['status'] = 'cleared'
    mine['anomalies'][0]['clearedAt'] = '2026-11-09T13:00:00Z'
    real = store.anomalies.find
    done = []

    def find(*a, **k):
        found = list(real(*a, **k))
        if not done and a and isinstance(a[0], dict) and '_id' in a[0] and '$in' in a[0]['_id']:
            done.append(store.bot_post_swap(KEY, entry, None, None, {'told': {'sig': 'took|Ali Veli', 'at': '2026-11-09T14:00:00Z'}, 'with': [KEY]}))
        return iter(found)

    monkeypatch.setattr(store.anomalies, 'find', find)

    # when
    store.save_state(mine, None, loaded=snapshot) if how == 'diff' else store.save(mine, None)

    # then
    kept = entries(store)[0]
    assert done == [True] and kept['told']['sig'] == 'took|Ali Veli' and kept['ref']['activity'] == ACTIVITY
    assert store.anomalies.find_one({'_id': KEY})['teamsDue'] is True


def test_a_card_on_a_timed_mute_is_settled_once_told_and_picked_up_again_only_when_the_mute_ends(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(OTHER, sev='high'))
    store.mute(KEY, 'noise', None, 'mute')
    ends = NOW + 90000
    store.mute(OTHER, 'noise', iso_at(ends), 'mute')
    pods = Pods(store, routes)

    # when
    pods.run()
    quiet = pods.run(60)
    waiting = store.bot_posts(ends - 1)

    # then
    assert store.anomalies.find_one({'_id': KEY}).get('teamsDue') is None and store.anomalies.find_one({'_id': KEY}).get('teamsDueAt') is None
    other = store.anomalies.find_one({'_id': OTHER})
    assert other.get('teamsDue') is None and other['teamsDueAt'] == pytest.approx(ends, abs=1) and quiet == 0 and waiting == []
    assert len(store.bot_posts(ends + 1)) == 1
    store.unmute(KEY)
    assert store.anomalies.find_one({'_id': KEY})['teamsDue'] is True


def test_a_timed_mute_that_ends_is_told_once_by_one_of_two_pods_and_clears_the_due_time(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    ends = NOW + 3000
    store.mute(KEY, 'noise', iso_at(ends), 'mute')
    change(store, KEY, num=7)
    first, second = Pods(store, routes, holder='pod-a'), Pods(store, routes, holder='pod-b')
    first.run()
    t.calls.clear()
    first.at = second.at = ends + 30

    # when
    one = first.run()
    two = second.run()
    again = first.run(60)

    # then
    assert (one, two, again) == (1, 0, 0) and len(replies(t)) == 1 and 'was unmuted' in replies(t)[0][3]['text']
    done = store.anomalies.find_one({'_id': KEY})
    assert done.get('teamsDue') is None and done.get('teamsDueAt') is None


def test_a_mute_that_is_taken_off_early_is_told_at_once_and_forgets_the_old_due_time(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    store.mute(KEY, 'noise', iso_at(NOW + 90000), 'mute')
    change(store, KEY, num=7)
    pods = Pods(store, routes)
    pods.run()
    assert store.anomalies.find_one({'_id': KEY})['teamsDueAt'] > 0

    # when
    store.unmute(KEY)
    pods.run(60)

    # then
    assert 'was unmuted' in replies(t)[-1][3]['text'] and store.anomalies.find_one({'_id': KEY}).get('teamsDueAt') is None


KID = 'log|checkout-service|ERROR|kid'
KID_TWO = 'log|checkout-service|ERROR|kid2'
KID_SAID = SAID | {'text': 'Cart is slow.'}


def merged(store: Store, *kids: str, at: float = NOW):
    t = Calls()
    cards = [open_card(KEY, tags=tag('bizdev'), business=SAID, sev='high')] + [open_card(k, parent=KEY, business=KID_SAID, num=8 + i) for i, k in enumerate(kids)]
    store.save({**state(*cards), 'initialized': True}, None)
    routes = routes_of(store, t, ('bot1', BOT | {'tags': 'bizdev'}), old=False)
    routes.tagged(store.load()['anomalies'], now=at)
    t.calls.clear()
    return routes, t


def took(store: Store, key: str) -> None:
    store.triage(key, 'progress', owner='ali.veli@example.com', by='ali.veli@example.com', at='2026-11-09T14:02:00Z')


def test_a_merged_card_that_changes_on_its_own_redraws_the_parent_post_and_says_so_once_in_its_thread(store: Store):
    # given
    routes, t = merged(store, KID)
    pods = Pods(store, routes)
    pods.run()
    t.calls.clear()
    store.triage(KID, 'handled', by='ali.veli@example.com', at='2026-11-09T14:02:00Z', resolution={'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': '2026-11-09T14:02:00Z'})

    # when
    first = pods.run(60)
    again = pods.run(120)
    later = pods.run(900)

    # then
    assert (first, again, later) == (1, 0, 0) and len(puts(t)) == 1 and len(replies(t)) == 1
    rows = texts(puts(t)[0][3])
    assert any('Cart is slow.' in x and 'Resolved as fixed by Ali Veli' in x for x in rows) and not any(x.startswith(HEADS) and 'Cart' not in x for x in rows)
    text = replies(t)[0][3]
    assert text['replyToId'] == ACTIVITY and text['text'].startswith('Ali Veli resolved [#8](') and text['text'].endswith('as fixed.')
    assert store.anomalies.find_one({'_id': KEY}).get('teamsDue') is None


def test_each_change_of_a_merged_card_is_told_once_and_a_card_that_stopped_firing_is_named_too(store: Store):
    # given
    routes, t = merged(store, KID, KID_TWO)
    pods = Pods(store, routes)
    pods.run()
    t.calls.clear()

    # when
    took(store, KID)
    pods.run(60)
    store.mute(KID_TWO, 'noise', None, 'mute')
    pods.run(120)
    st = store.load()
    for a in st['anomalies']:
        if a['key'] == KID:
            a.update(status='cleared', clearedAt='2026-11-09T15:00:00Z')
    store.save(st, None)
    pods.run(180)
    pods.run(240)

    # then
    said_texts = [c[3]['text'] for c in replies(t)]
    assert len(said_texts) == 3 and said_texts[0].startswith('Ali Veli took [#8](') and said_texts[1].startswith('[#9](') and 'muted' in said_texts[1] and said_texts[2].startswith('[#8](') and 'stopped firing' in said_texts[2]


def test_two_pods_tell_a_merged_card_change_once(store: Store):
    # given
    routes, t = merged(store, KID)
    first, second = Pods(store, routes, holder='pod-a'), Pods(store, routes, holder='pod-b')
    first.run()
    t.calls.clear()
    took(store, KID)

    # when
    one = first.run(60)
    two = second.run(60)
    three = second.run(120)

    # then
    assert (one, two, three) == (1, 0, 0) and len(replies(t)) == 1 and len(puts(t)) == 1


def test_a_card_merged_later_or_unmerged_and_merged_again_is_never_told(store: Store):
    # given
    routes, t = merged(store)
    pods = Pods(store, routes)
    pods.run()
    t.calls.clear()
    st = store.load()
    st['anomalies'].append(open_card(KID, parent=KEY, business=KID_SAID, num=8, triage='progress', owner='ali.veli@example.com', triagedAt='2026-11-09T14:02:00Z'))
    store.save(st, None)
    store._teams_due({'_id': KEY})

    # when
    merged_later = pods.run(60)
    store.anomalies.update_one({'_id': KID}, {'$unset': {'parent': ''}})
    store._teams_due({'_id': KEY})
    unmerged = pods.run(120)
    store.anomalies.update_one({'_id': KID}, {'$set': {'parent': KEY, 'triage': 'handled', 'resolution': {'kind': 'fixed', 'by': 'ali.veli@example.com', 'at': '2026-11-09T15:00:00Z'}}})
    store._teams_due({'_id': KEY})
    again = pods.run(180)
    quiet = pods.run(240)

    # then
    assert (merged_later, unmerged, again, quiet) == (0, 0, 0, 0) and t.calls == []
    assert [e['key'] for e in entries(store)[0]['kids']] == [KID] and entries(store)[0]['kids'][0]['sig'].startswith('resolved_fixed')


def test_a_merged_card_changed_before_the_first_look_is_told_and_an_old_post_is_only_taken_stock_of(store: Store):
    # given
    routes, t = merged(store, KID, at=NOW)
    took(store, KID)
    store.anomalies.update_one({'_id': KID}, {'$set': {'triagedAt': iso_at(NOW + 30)}})

    # when
    fresh = Pods(store, routes, at=NOW + 60).run()
    old_routes, old_t = merged(store, KID_TWO, at=NOW - 7200)
    store.anomalies.update_one({'_id': KID_TWO}, {'$set': {'triage': 'progress', 'owner': 'ali.veli@example.com', 'triagedAt': iso_at(NOW - 3600)}})
    store._teams_due({'_id': KEY})
    stale = Pods(store, old_routes, at=NOW + 60).run()

    # then
    assert fresh == 1 and len(replies(t)) == 1 and replies(t)[0][3]['text'].startswith('Ali Veli took [#8](')
    assert stale == 0 and replies(old_t) == [] and puts(old_t) == []


def test_a_merged_card_reply_that_fails_is_tried_again_and_said_once(store: Store):
    # given
    routes, t = merged(store, KID)
    pods = Pods(store, routes)
    pods.run()
    t.calls.clear()
    took(store, KID)
    t.later = refused(500)

    # when
    failed = pods.run(60)
    t.later = None
    soon = pods.run(90)
    done = pods.run(200)
    after = pods.run(400)

    # then
    assert failed == 1 and soon == 0 and done == 1 and after == 0
    assert len([c for c in replies(t) if c[3] and 'took [#8](' in c[3]['text']]) == 1


def test_a_merged_card_never_asks_a_route_that_has_no_merged_rows(store: Store):
    # given
    unposted = 'log|other-service|ERROR|kid'
    routes, t = posted(store, open_card(KEY, sev='high'), open_card(unposted, sev='high', parent=KEY, svc='other-service'))
    pods = Pods(store, routes)
    took(store, unposted)

    # when
    done = pods.run()

    # then
    assert done == 0 and t.calls == [] and 'kids' not in entries(store)[0]


def test_a_card_recorded_into_history_keeps_no_post_reference_and_no_bot_marks(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    pods = Pods(store, routes)
    taken(store)
    pods.run()
    live = store.anomalies.find_one({'_id': KEY})
    assert live['teamsPosts'][0]['ref'] and live['teamsPosts'][0]['told'] and live['teamsPosts'][0]['with']

    # when
    store.record_card(live, 'cleared')

    # then
    kept = store.card_history.find_one({'key': KEY})['teamsPosts']
    assert len(kept) == 1 and set(kept[0]) <= {'route', 'at', 'into', 'by', 'plugin', 'fixed', 'ok'}
    assert kept[0]['route'] == live['teamsPosts'][0]['route'] and kept[0]['at'] == live['teamsPosts'][0]['at'] and kept[0]['ok'] is True
    assert 'ref' not in str(store.card_history.find_one({'key': KEY})['teamsPosts']) and ACTIVITY not in str(store.card_history.find_one({'key': KEY}))
    assert len(store.teams_refs(KEY)) == 1


def test_a_card_that_leaves_the_state_is_recorded_without_its_post_reference(store: Store):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    st = store.load()
    st['anomalies'] = []

    # when
    store.save(st, None)

    # then
    recorded = store.card_history.find_one({'key': KEY})
    assert recorded is not None and ACTIVITY not in str(recorded) and all('ref' not in p and 'told' not in p and 'pend' not in p for p in recorded['teamsPosts'])


def test_a_history_row_written_before_still_gives_no_reference_to_its_readers(store: Store):
    # given
    store.card_history.insert_one({'_id': 'old', 'key': KEY, 'firstSeen': '2026-11-01T10:00:00Z', 'teamsPosts': [{'route': 'bot1', 'at': '2026-11-01T10:00:00Z', 'ok': True, 'ref': {'activity': ACTIVITY}, 'with': [KEY], 'told': {'sig': 'open'}}]})

    # when
    found = store.past_teams_posts(KEY, '2026-11-09T10:00:00Z')

    # then
    assert found == [{'route': 'bot1', 'at': '2026-11-01T10:00:00Z', 'ok': True}]


def test_two_merged_cards_changing_in_one_minute_are_each_told_once_over_the_next_passes(store: Store):
    # given
    routes, t = merged(store, KID, KID_TWO)
    pods = Pods(store, routes)
    pods.run()
    t.calls.clear()
    took(store, KID)
    took(store, KID_TWO)

    # when
    first = pods.run(60)
    due = store.anomalies.find_one({'_id': KEY}).get('teamsDue')
    second = pods.run(120)
    third = pods.run(180)

    # then
    assert (first, second, third) == (1, 1, 0) and due is True
    said_texts = sorted(c[3]['text'][:20] for c in replies(t))
    assert len(replies(t)) == 2 and any('[#8](' in c[3]['text'] for c in replies(t)) and any('[#9](' in c[3]['text'] for c in replies(t))
    assert store.anomalies.find_one({'_id': KEY}).get('teamsDue') is None and said_texts


def test_the_parent_and_a_merged_card_changing_together_are_each_told_once(store: Store):
    # given
    routes, t = merged(store, KID)
    pods = Pods(store, routes)
    pods.run()
    t.calls.clear()
    taken(store)
    took(store, KID)

    # when
    first = pods.run(60)
    second = pods.run(120)
    third = pods.run(180)

    # then
    assert (first, second, third) == (1, 1, 0) and len(replies(t)) == 2
    assert any('[#7](' in c[3]['text'] for c in replies(t)) and any('[#8](' in c[3]['text'] for c in replies(t))


def test_marking_a_card_that_is_not_merged_asks_for_no_parent(store: Store, monkeypatch):
    # given
    routes, t = posted(store, open_card(KEY, sev='high'))
    asked = []
    real = store.anomalies.distinct
    monkeypatch.setattr(store.anomalies, 'distinct', lambda *a, **k: asked.append(a) or real(*a, **k), raising=False)

    # when
    store._teams_due({'_id': KEY})

    # then
    assert asked == [] and store.anomalies.find_one({'_id': KEY})['teamsDue'] is True


def business_bot(store: Store, **card):
    given = open_card(KEY, **{'tags': tag('bizdev'), 'business': SAID, 'sev': 'high'} | card)
    store.save({**state(given), 'initialized': True}, None)
    t = Calls()
    routes = routes_of(store, t, ('bot1', BOT | {'tags': 'bizdev'}), old=False)
    routes.tagged(store.load()['anomalies'], now=NOW)
    return routes, t


def earlier_of(body: dict) -> list[str]:
    return [t for t in texts(body) if t.startswith('**Fired again:**')]


def test_a_post_sent_with_the_earlier_line_is_redrawn_without_it_after_a_new_sentence(store: Store):
    # given
    routes, t = business_bot(store, firstSeen=iso_at(NOW + 1))
    [first] = [c for c in t.calls if c[1].endswith('/v3/conversations')]
    stale = earlier_of(first[3]['activity'])
    taken(store)
    Pods(store, routes).run()
    drawn_stale = earlier_of(puts(t)[-1][3])
    change(store, KEY, business=SAID | {'text': 'Orders are failing again today.', 'at': iso_at(NOW + 700)}, owner='bob@example.com', triagedAt='2026-11-09T14:03:00Z')

    # when
    Pods(store, routes, at=NOW + 900).run()

    # then
    assert len(stale) == 1 and len(drawn_stale) == 1 and len(puts(t)) == 2
    assert earlier_of(puts(t)[-1][3]) == [] and any('Orders are failing again today.' in x for x in texts(puts(t)[-1][3]))


def test_an_older_post_redrawn_while_the_sentence_is_from_an_earlier_firing_shows_the_line(store: Store):
    # given
    routes, t = business_bot(store)
    change(store, KEY, firstSeen=iso_at(NOW + 300))
    taken(store)

    # when
    Pods(store, routes).run()

    # then
    assert len(earlier_of(puts(t)[0][3])) == 1


def test_the_fixed_reply_of_a_bot_post_carries_the_earlier_line(store: Store):
    # given
    t = Calls()
    store.save({**state(open_card(KEY, tags=tag('bizdev'), business=SAID, sev='high', firstSeen=iso_at(NOW + 1))), 'initialized': True}, None)
    routes = routes_of(store, t, ('bot1', BOT | {'tags': 'bizdev'}), old=False, fixed_posts=True)
    routes.tagged(store.load()['anomalies'], now=NOW)
    t.calls.clear()
    change(store, KEY, num=7, status='cleared', clearedAt=iso_at(NOW + 60))

    # when
    routes.tagged(store.load()['anomalies'], now=NOW + 760)

    # then
    [reply] = [c[3]['text'] for c in replies(t)]
    assert reply.startswith('Fired again: on ') and 'and stopped on ' in reply.split('\n\n')[0]
    assert reply.split('\n\n')[1].startswith('Fixed: Orders cannot be finished right now')
