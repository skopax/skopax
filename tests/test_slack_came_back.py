import datetime as dt

import pytest

from tests.conftest import anomaly, settings, state
from tests.fake_slack import fake_slack
from tests.test_slack_clicks import CALL, Applier, action_ask, action_payload, clicks, ephemerals
from tests.test_slackevents import KEY, NOW, card_with_post
from skopax import actions
from skopax.messages import msg
from skopax.operators import Operators
from skopax.slack import CARD_ACTION, local_time
from skopax.slackevents import Clicks
from skopax.store import Store

AGAIN = '2099-01-01T19:47:00Z'
STOPPED = '2099-01-01T21:02:00Z'
LOGIN = 'adam.baker@example.com'


def fire_again(store: Store, **over) -> None:
    store.save(state(anomaly(KEY, firstSeen=AGAIN, **over)), None)


def applied_ask(store: Store, box, call: dict = CALL) -> dict:
    act = action_ask(store, call)
    assert box.handle(action_payload(act['id'], call=call)) == 'applied'
    return act


def blocks_of(api) -> list[dict]:
    return next(p['blocks'] for m, p in api.calls if m == 'chat.postEphemeral')


def came_back_text(store: Store, act: dict, label: str = 'Resolve · Fixed') -> str:
    return msg('slackevents.click.came_back', label=label, login=LOGIN, at=local_time(store.get_action(act['id'])['cardActionApplied']['at']), since=local_time(AGAIN))


def test_a_stale_resolve_button_after_the_card_fired_again_says_so_and_offers_a_button_that_resolves_now(store: Store):
    # given
    card_with_post(store)
    box, applier, api = clicks(store)
    act = applied_ask(store, box)
    fire_again(store)
    applier.calls.clear()

    # when
    first = box.handle(action_payload(act['id']))

    # then
    text = ephemerals(api)[-1]
    [button] = blocks_of(api)[-1]['elements']
    assert first == 'came-back' and applier.calls == []
    assert text == came_back_text(store, act, msg('slack.label.resolve_as', kind='Fixed'))
    assert local_time(AGAIN) in text and button['action_id'] == CARD_ACTION and button['text']['text'] == msg('slack.label.resolve_as', kind='Fixed')

    # when
    second = box.handle(action_payload(button['value']))

    # then
    assert second == 'applied'
    assert [(c['type'], c['key'], c.get('kind'), c['askId'], c['requestedBy']) for c in applier.calls] == [('resolve', KEY, 'fixed', button['value'], LOGIN)]
    assert button['value'] != act['id']


def test_the_new_button_resolves_the_current_occurrence_through_the_real_actions_once(store: Store):
    # given
    card_with_post(store)
    box, _, api = clicks(store)
    box.apply = lambda action: actions.apply(store, action)
    act = applied_ask(store, box)
    fire_again(store)
    box.handle(action_payload(act['id']))
    value = blocks_of(api)[-1]['elements'][0]['value']

    # when
    first = box.handle(action_payload(value))
    second = box.handle(action_payload(value))

    # then
    assert (first, second) == ('applied', 'claimed')
    assert store.anomaly(KEY)['triage'] == 'handled'
    done = [a for a in store.list_actions('done', 20) if a['type'] == 'resolve']
    assert len(done) == 2 and done[0]['label'].endswith(KEY)


@pytest.mark.parametrize('over', [{'triage': 'handled'}, {'muted': {'until': AGAIN}}, {'status': 'cleared', 'expired': True, 'clearedAt': STOPPED}])
def test_a_card_handled_muted_or_expired_again_keeps_the_already_applied_reply(store: Store, over):
    # given
    card_with_post(store)
    box, applier, api = clicks(store)
    act = applied_ask(store, box)
    fire_again(store, **over)

    # when
    got = box.handle(action_payload(act['id']))

    # then
    assert got == 'claimed'
    assert ephemerals(api) == [msg('slackevents.click.applied', label=msg('slack.label.resolve_as', kind='Fixed'), login=LOGIN)]
    assert 'blocks' not in next(p for m, p in api.calls if m == 'chat.postEphemeral')


def test_a_card_that_did_not_fire_again_keeps_the_already_applied_reply(store: Store):
    # given
    card_with_post(store)
    box, _, api = clicks(store)
    act = applied_ask(store, box)

    # when
    got = box.handle(action_payload(act['id']))

    # then
    assert got == 'claimed'
    assert ephemerals(api) == [msg('slackevents.click.applied', label=msg('slack.label.resolve_as', kind='Fixed'), login=LOGIN)]


def test_an_unreadable_card_keeps_the_already_applied_reply_and_applies_nothing(store: Store, monkeypatch):
    # given
    card_with_post(store)
    box, applier, api = clicks(store)
    act = applied_ask(store, box)
    fire_again(store)
    applier.calls.clear()
    read = store.anomaly
    reads = []

    def flaky(key):
        reads.append(key)
        if len(reads) > 1:
            raise RuntimeError('down')
        return read(key)

    monkeypatch.setattr(store, 'anomaly', flaky)

    # when
    got = box.handle(action_payload(act['id']))

    # then
    assert got == 'claimed' and applier.calls == []
    assert ephemerals(api) == [msg('slackevents.click.applied', label=msg('slack.label.resolve_as', kind='Fixed'), login=LOGIN)]


def test_a_viewer_cannot_use_the_came_back_button(store: Store):
    # given
    card_with_post(store)
    box, applier, api = clicks(store, emails={'U1': LOGIN, 'U9': 'viewer@example.com'})
    act = applied_ask(store, box)
    fire_again(store)
    box.handle(action_payload(act['id']))
    value = blocks_of(api)[-1]['elements'][0]['value']
    applier.calls.clear()

    # when
    got = box.handle(action_payload(value, user='U9'))

    # then
    assert got == 'not-operator' and applier.calls == []
    assert ephemerals(api)[-1] == msg('slackevents.click.action_non_operator')


def test_the_bare_resolve_button_in_a_thread_also_says_the_card_came_back(store: Store):
    # given
    card_with_post(store)
    box, applier, api = clicks(store)
    bare = {'key': KEY, 'action': 'resolve'}
    act = action_ask(store, bare)
    store.claim_card_action(act['id'], LOGIN, 'Resolve · Fixed', dict(bare, kind='fixed'))
    store.card_action_applied(act['id'])
    fire_again(store)

    # when
    got = box.handle(action_payload(act['id'], call=bare))

    # then
    assert got == 'came-back' and applier.calls == []
    assert ephemerals(api)[-1].endswith(local_time(AGAIN) + '.')


def test_a_stopped_but_unresolved_card_gets_the_came_back_reply_with_the_stop_time(store: Store):
    # given
    card_with_post(store)
    box, applier, api = clicks(store)
    act = applied_ask(store, box)
    fire_again(store, status='cleared', clearedAt=STOPPED)

    # when
    got = box.handle(action_payload(act['id']))

    # then
    at = store.get_action(act['id'])['cardActionApplied']['at']
    assert got == 'came-back'
    assert ephemerals(api)[-1] == msg('slackevents.click.came_back_stopped', label=msg('slack.label.resolve_as', kind='Fixed'), login=LOGIN, at=local_time(at), since=local_time(AGAIN), until=local_time(STOPPED))
    assert local_time(STOPPED) in ephemerals(api)[-1] and blocks_of(api)[-1]['elements'][0]['action_id'] == CARD_ACTION


def two_operators(store: Store):
    slack, _, api = fake_slack(emails={'U1': LOGIN, 'U2': 'alice@example.com'})
    applier = Applier()
    operators = Operators(lambda email: email in {LOGIN, 'alice@example.com'}, slack, settings(), lambda: NOW)
    return Clicks(store, slack, operators, applier), applier, api


def test_another_operator_who_presses_the_stale_button_gets_the_offer_and_applies_as_themselves(store: Store):
    # given
    card_with_post(store)
    box, applier, api = two_operators(store)
    act = applied_ask(store, box)
    fire_again(store)
    applier.calls.clear()

    # when
    box.handle(action_payload(act['id'], user='U2'))
    value = blocks_of(api)[-1]['elements'][0]['value']
    press = action_payload(value, user='U2') | {'container': {'is_ephemeral': True}}
    swaps = len([1 for m, _ in api.calls if m == 'chat.update'])
    got = box.handle(press)

    # then
    assert LOGIN in ephemerals(api)[-1] and got == 'applied'
    assert store.get_action(value)['requestedBy'] == 'alice@example.com'
    assert [(c['requestedBy'], c['askId']) for c in applier.calls] == [('alice@example.com', value)]
    assert len([1 for m, _ in api.calls if m == 'chat.update']) == swaps


def test_repeated_stale_presses_by_the_same_person_reuse_one_offer_until_the_card_fires_again(store: Store):
    # given
    card_with_post(store)
    box, _, api = two_operators(store)
    act = applied_ask(store, box)
    store.actions.update_one({'_id': act['id']}, {'$set': {'cardActionApplied.at': '2020-01-01T00:00:00Z'}})
    store.save(state(anomaly(KEY, firstSeen='2020-06-01T00:00:00Z')), None)
    values = lambda: [p['blocks'][-1]['elements'][0]['value'] for m, p in api.calls if m == 'chat.postEphemeral' and p.get('blocks')]

    # when
    box.handle(action_payload(act['id'], user='U2'))
    box.handle(action_payload(act['id'], user='U2'))
    box.handle(action_payload(act['id'], user='U1'))
    fire_again(store)
    box.handle(action_payload(act['id'], user='U2'))

    # then
    first, second, other, later = values()
    assert first == second and len({first, other, later}) == 3
    assert store.actions.count_documents({'type': 'came-back-offer'}) == 3


def offered(store: Store) -> tuple[dict, str]:
    card_with_post(store)
    box, _, api = clicks(store)
    act = applied_ask(store, box)
    fire_again(store)
    box.handle(action_payload(act['id']))
    return act, blocks_of(api)[-1]['elements'][0]['value']


def test_a_came_back_offer_is_hidden_from_the_card_activity_the_actions_lists_and_the_history_backfill(store: Store):
    # given
    _, offer = offered(store)
    assert store.get_action(offer)['type'] == 'came-back-offer'

    # when
    on_card = [a['id'] for a in store.card_actions(KEY, 50)]
    listed = [a['id'] for a in store.list_actions('done', 50)] + [a['id'] for a in store.list_actions(None, 50)]
    backfill = [a['_id'] for a in store.actions_since('2000-01-01T00:00:00Z')]
    tail = [row for row in store.card_history_tail(store.anomaly(KEY)) if offer in str(row)]

    # then
    assert on_card and offer not in on_card
    assert offer not in listed and offer not in backfill and tail == []


def test_a_came_back_offer_is_kept_until_its_expiry_and_then_cleaned_with_the_other_ttl_rows(store: Store):
    # given
    _, offer = offered(store)

    # when
    store.ensure_indexes()
    row = store.actions.find_one({'_id': offer})
    indexes = store.actions.index_information()

    # then
    assert isinstance(row['expireAt'], dt.datetime) and row['expireAt'].replace(tzinfo=dt.timezone.utc) > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)
    assert any(v['key'] == [('expireAt', 1)] and v.get('expireAfterSeconds') == 0 for v in indexes.values())


def test_a_click_on_an_offer_that_has_expired_gets_the_gone_reply_and_applies_nothing(store: Store):
    # given
    card_with_post(store)
    box, applier, api = clicks(store)
    act = applied_ask(store, box)
    fire_again(store)
    box.handle(action_payload(act['id']))
    value = blocks_of(api)[-1]['elements'][0]['value']
    store.actions.delete_one({'_id': value})
    applier.calls.clear()

    # when
    result = box.handle(action_payload(value))

    # then
    assert result == 'gone' and applier.calls == []
    assert ephemerals(api)[-1] == msg('slackevents.click.gone')
