from tests.fake_slack import fake_slack
from tests.test_engine import CART, NOW, ago, item, seeded, stored, waiting
from tests.test_slack_layout import BASE, posted, rewrites
from skopax.actors import POD_BY
from skopax.autosend import armed_for, draft_hash
from skopax.cardposts import CardPosts, summary_body
from skopax.engine import PassResult, apply, draft_current
from skopax.investigator.tools import draft_problem
from skopax.store import Store

H = 3600
TS = '1792224000.000200'
MORNING = 'The pods of payments-service were killed for memory, this is the same incident.'
HEADLINE = 'Same incident as the memory kill card'
EVENING = 'The payment provider answered 503 and one request hit an empty link.'
DRAFT = {'text': MORNING, 'headline': HEADLINE, 'by': POD_BY}


def draft_at(hours: float) -> dict:
    return DRAFT | {'at': ago(hours * H)}


def fires() -> PassResult:
    return PassResult('logs', True, 'ok', [item(CART, src='logs', label='ERROR pattern')], {}, ('logs',))


def auto_resolved(**extra) -> dict:
    return waiting(CART, cleared=6 * H + 60, slackDraft=draft_at(10), **extra)


def hand_resolved(**extra) -> dict:
    return stored(CART, status='cleared', src='logs', label='ERROR pattern', clearedAt=ago(2 * H), slackDraft=draft_at(10), triage='handled', triagedBy='alice@example.com',
                  resolution={'kind': 'handled', 'by': 'alice@example.com', 'at': ago(2 * H)}, **extra)


def reopen(store: Store, card: dict) -> dict:
    seeded(store, card)
    apply(store, [], NOW, auto_resolve_hours=6)
    apply(store, [fires()], NOW + 600, auto_resolve_hours=6)
    return store.anomaly(CART)


def cardposts(store: Store) -> CardPosts:
    slack, _, api = fake_slack()
    posts = CardPosts(store, slack, BASE, autostart=False, check=lambda: lambda text: draft_problem(text, ('example.com',)))
    posts.api = api
    return posts


def body_of(update: dict) -> str:
    return update['blocks'][2]['text']['text']


def test_an_auto_resolved_card_that_fires_again_drops_the_draft_nobody_posted(store: Store):
    # given
    card = auto_resolved()

    # when
    again = reopen(store, card)

    # then
    assert again['status'] == 'open' and again['triage'] is None
    assert 'slackDraft' not in again and 'autoSend' not in again


def test_a_hand_resolved_card_that_fires_again_drops_the_draft_nobody_posted(store: Store):
    # given
    card = hand_resolved(autoSend={'at': ago(10 * H), 'draftAt': ago(10 * H)})

    # when
    again = reopen(store, card)

    # then
    assert again['status'] == 'open' and again['triage'] is None
    assert 'slackDraft' not in again and 'autoSend' not in again


def test_the_reopen_keeps_everything_else_it_carried_before(store: Store):
    # given
    card = auto_resolved(num=138, tags=[{'id': 'developer', 'by': 'rule', 'at': ago(9 * H)}], recommend='Roll back the release.', recommendBy='pod')

    # when
    again = reopen(store, card)

    # then
    assert again['num'] == 138 and again['recommend'] == 'Roll back the release.' and again['tags'][0]['id'] == 'developer'


def test_a_reopened_echo_post_is_filled_from_the_new_note_and_not_from_the_old_draft(store: Store):
    # given
    again = reopen(store, auto_resolved())
    store.note(CART, EVENING, by='pod')
    posted(store, CART, TS)
    posts = cardposts(store)
    posts.api.calls.clear()

    # when
    posts.reconcile()
    posts.run_batch()
    sent = rewrites(posts.api)

    # then
    assert 'slackDraft' not in again
    assert len(sent) == 1 and body_of(sent[0]) == EVENING
    assert MORNING not in str(sent) and HEADLINE not in str(sent)


def test_a_draft_older_than_the_occurrence_is_never_the_body_of_the_post(store: Store):
    # given
    card = stored(CART, src='logs', label='ERROR pattern', firstSeen=ago(H), resolvedBackAt=ago(H), slackDraft=draft_at(10), note={'text': EVENING, 'at': ago(60)}, noteBy='pod')

    # when
    body = summary_body(card, lambda text: None)

    # then
    assert body['text'] == EVENING and 'headline' not in body


def test_a_draft_older_than_the_occurrence_is_not_armed_for_auto_send(store: Store):
    # given
    auto = {'at': ago(10 * H), 'draftAt': ago(10 * H), 'draftHash': draft_hash(MORNING)}
    old = stored(CART, src='logs', firstSeen=ago(H), resolvedBackAt=ago(H), slackDraft=draft_at(10), autoSend=auto)
    same = stored(CART, src='logs', firstSeen=ago(H), slackDraft=draft_at(10), autoSend=auto)

    # when
    got = (armed_for(old), armed_for(same))

    # then
    assert got[0] is None and got[1]['text'] == MORNING


def test_a_posted_draft_leaves_the_thread_and_the_reopen_shows_no_stale_body(store: Store):
    # given
    card = auto_resolved(slackPost={'channel': 'C1', 'ts': TS, 'at': ago(10 * H), 'by': 'server', 'draft': True, 'body': {'text': MORNING, 'headline': HEADLINE, 'by': POD_BY}})

    # when
    again = reopen(store, card)
    store.note(CART, EVENING, by='pod')
    posts = cardposts(store)
    posts.api.calls.clear()
    posts.reconcile()
    posts.run_batch()

    # then
    assert again['slackPost']['ts'] == TS and 'slackDraft' not in again and 'autoSend' not in again
    assert store.anomaly(CART)['slackPost']['body']['text'] == MORNING
    assert not [m for m, _ in posts.api.calls if m == 'chat.postMessage']


def test_a_card_that_never_resolved_keeps_the_draft_of_its_own_occurrence(store: Store):
    # given
    card = stored(CART, src='logs', label='ERROR pattern', firstSeen=ago(12 * H), slackDraft=draft_at(10), autoSend={'at': ago(10 * H), 'draftAt': ago(10 * H)})
    seeded(store, card)

    # when
    apply(store, [fires()], NOW + 600, auto_resolve_hours=6)
    got = store.anomaly(CART)

    # then
    assert got['slackDraft']['text'] == MORNING and got['autoSend']['draftAt'] == ago(10 * H)
    assert summary_body(got, lambda text: None)['text'] == MORNING


def test_a_card_that_flapped_without_a_resolve_keeps_and_uses_its_draft(store: Store):
    # given
    card = waiting(CART, cleared=300, slackDraft=draft_at(1), autoSend={'at': ago(H), 'draftAt': ago(H)})
    seeded(store, card)

    # when
    apply(store, [fires()], NOW + 120, auto_resolve_hours=6)
    got = store.anomaly(CART)

    # then
    assert got['status'] == 'open' and 'resolvedBackAt' not in got
    assert got['slackDraft']['text'] == MORNING and got['autoSend']['draftAt'] == ago(H)
    assert summary_body(got, lambda text: None)['text'] == MORNING


def test_a_resolved_reopen_marks_the_moment_and_a_draft_from_before_it_is_ignored_even_if_kept(store: Store):
    # given
    again = reopen(store, auto_resolved())

    # when
    kept = again | {'slackDraft': draft_at(10)}

    # then
    assert again['resolvedBackAt'] and draft_current(kept) == {}
    assert draft_current(kept | {'slackDraft': DRAFT | {'at': again['resolvedBackAt']}})['text'] == MORNING


def test_a_card_that_follows_a_muted_original_stays_resolved_and_gets_no_mark_and_keeps_its_draft(store: Store):
    # given
    other = 'log|payments-api|ERROR|root'
    dup = stored(CART, status='cleared', src='logs', label='ERROR pattern', clearedAt=ago(2 * H), slackDraft=draft_at(10), triage='handled', triagedBy='alice@example.com',
                 resolution={'kind': 'duplicate', 'ref': '#7', 'by': 'alice@example.com', 'at': ago(2 * H)})
    original = stored(other, src='logs', label='ERROR pattern', num=7)
    store.save({'initialized': True, 'anomalies': [dup, original], 'sources': {'logs': 'ok'}, 'sweptIso': ago(300),
                'muted': [{'pattern': other, 'until': None, 'reason': 'noise', 'kind': 'mute', 'at': ago(H)}]}, None)

    # when
    apply(store, [fires()], NOW + 600, auto_resolve_hours=6)
    got = store.anomaly(CART)

    # then
    assert got['triage'] == 'handled' and 'resolvedBackAt' not in got
    assert got['slackDraft']['text'] == MORNING


def test_a_draft_written_late_by_a_run_that_started_before_the_reopen_is_ignored():
    # given
    card = stored(CART, src='logs', resolvedBackAt=ago(30 * 60), slackDraft=DRAFT | {'at': ago(5 * 60), 'since': ago(H)})
    later = card | {'slackDraft': DRAFT | {'at': ago(5 * 60), 'since': ago(10 * 60)}}
    plain = card | {'slackDraft': DRAFT | {'at': ago(5 * 60)}}

    # when
    got = (draft_current(card), draft_current(later)['text'], draft_current(plain)['text'])

    # then
    assert got == ({}, MORNING, MORNING)


def test_the_slack_draft_tool_stamps_the_draft_with_the_start_of_its_run(store: Store):
    # given
    from tests.test_investigator_tools import KEY as TOOL_KEY, box
    from tests.conftest import anomaly, state
    store.save_state(state(anomaly(TOOL_KEY)), None)

    # when
    out, err = box(store).call('slack_draft', {'key': TOOL_KEY, 'text': 'Errors went up.'})

    # then
    assert not err, out
    assert store.anomaly(TOOL_KEY)['slackDraft']['since'] == ago(0)


def test_the_investigator_brief_and_the_announce_check_ignore_a_stale_draft():
    # given
    from skopax.investigator.prompt import card_brief
    from skopax.investigator.select import announced
    stale = stored(CART, src='logs', resolvedBackAt=ago(H), slackDraft=draft_at(10))
    fresh = stored(CART, src='logs', slackDraft=draft_at(10))
    twin = stored('log|checkout-service|ERROR|twin', src='logs', slackPost={'ts': '1.2', 'at': ago(600), 'channel': 'C1', 'by': 'auto'})

    # when
    briefs = (card_brief(stale, 'https://skopax.example.com'), card_brief(fresh, 'https://skopax.example.com'))
    got = (announced(stale, [stale, twin], NOW), announced(fresh, [fresh, twin], NOW))

    # then
    assert 'Slack post waiting or kept' not in briefs[0] and 'Slack post waiting or kept' in briefs[1]
    assert got[0]['key'] == twin['key'] and got[1] is None


def test_a_manual_reopen_of_a_resolved_card_marks_the_moment_and_drops_the_unposted_draft(store: Store):
    # given
    from tests.test_state_notes import KEY, Transport, act, app, card, seed
    seed(store, card(KEY, ts=None, triage='handled', slackDraft=draft_at(10), autoSend={'at': ago(10 * H), 'draftAt': ago(10 * H)}))

    # when
    with app(store, Transport()) as client:
        act(client, 'reopen')
    got = store.anomaly(KEY)

    # then
    assert got.get('triage') is None and got['resolvedBackAt']
    assert 'slackDraft' not in got and 'autoSend' not in got


def test_a_manual_reopen_of_a_card_that_was_not_resolved_keeps_its_draft(store: Store):
    # given
    from tests.test_state_notes import KEY, Transport, act, app, card, seed
    seed(store, card(KEY, ts=None, slackDraft=draft_at(10) | {'notAutoSent': 'held'}))

    # when
    with app(store, Transport()) as client:
        act(client, 'reopen')
    got = store.anomaly(KEY)

    # then
    assert 'resolvedBackAt' not in got and got['slackDraft']['text'] == MORNING


def test_the_current_draft_is_a_copy_of_the_stored_one():
    # given
    card = stored(CART, slackDraft=draft_at(1))

    # when
    got = draft_current(card)
    got['text'] = 'changed'

    # then
    assert card['slackDraft']['text'] == MORNING


def test_a_new_operator_draft_carries_screenshots_only_from_a_current_draft(store: Store):
    # given
    shots = [{'id': 'shot-1', 'url': 'https://example.com/'}]
    other = 'log|checkout-service|ERROR|Another failure'
    seeded(store, stored(CART, src='logs', resolvedBackAt=ago(H), slackDraft=draft_at(10) | {'screenshots': shots}),
           stored(other, src='logs', slackDraft=draft_at(1) | {'screenshots': shots}))

    # when
    _, from_stale, _ = store.slack_draft(CART, 'Fresh text.', 'oscar@example.com')
    _, from_current, _ = store.slack_draft(other, 'Fresh text.', 'oscar@example.com')

    # then
    assert 'screenshots' not in from_stale
    assert from_current['screenshots'] == shots
