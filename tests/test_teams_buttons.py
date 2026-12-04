import json
import logging

import jwt
import pytest

from skopax import locales, messages
from skopax.botauth import BotKeys
from skopax.messages import msg, speaking
from skopax.teamsbuttons import warm_loop
from skopax.plugins import teams
from skopax.plugins.teams import cards, package
from skopax.remote import HttpError
from skopax.store import Store
from tests.conftest import state
from tests.teams_buttons_kit import AAD, ALI, MEMBER, SPEC, Arena, Bus, texts_of
from tests.teams_inbound_kit import KID, OTHER as OTHER_KEY, SERVICE, token
from tests.teams_kit import open_card, routes_of, tag
from tests.test_teams_bot import APP, BOT, CONVERSATION, KEY, NOW, TENANT
from tests.test_teams_posts import Pods, change

OTHER = 'log|checkout-service|ERROR|other'
GOV = 'https://smba.infra.gov.teams.microsoft.us/teams'
STRANGER = '44444444-4444-5555-6666-777777777777'
VERB_NAMES = {'take': 'Take', 'resolve': 'Resolve', 'known': 'Mark as known noise', 'mute': 'Mute 24 h'}


def nothing_done(arena: Arena) -> bool:
    return arena.applied == [] and arena.card()['status'] == 'open' and not arena.card().get('triage') and not arena.store.muted_rules()


def refuse_cases() -> list:
    return [
        ('wrong issuer', {'claims': {'issuer': 'https://sts.windows.net/aaaa/'}}),
        ('wrong audience', {'claims': {'audience': '99999999-2222-3333-4444-555555555555'}}),
        ('expired', {'claims': {'exp': 1_600_000_000}}),
        ('not yet valid', {'claims': {'nbf': 4_000_000_000}}),
        ('service claim mismatch', {'claims': {'service': 'https://smba.trafficmanager.net/emea/'}}),
        ('bad signature', {'claims': {'key': OTHER_KEY}}),
        ('hs256', {'claims': {'algorithm': 'HS256'}}),
        ('unknown key id', {'claims': {'kid': 'kid-stranger'}}),
        ('government host', {'service': GOV, 'claims': {'service': GOV}}),
        ('wrong tenant', {'tenant': '99999999-8888-7777-6666-555555555555'}),
        ('no tenant', {'tenant': ''}),
    ]


@pytest.mark.parametrize('why, over', refuse_cases(), ids=[c[0] for c in refuse_cases()])
def test_a_call_that_breaks_a_rule_of_microsofts_is_refused_with_no_body_and_nothing_done(store: Store, why, over, caplog):
    # given
    arena = Arena(store)
    row = arena.row_id()
    caplog.set_level(logging.INFO, logger='skopax.teamsbuttons')
    calls = len(arena.t.calls)

    # when
    code, body = arena.send(arena.activity('take', row, **{k: v for k, v in over.items() if k != 'claims'}), **over.get('claims', {}))

    # then
    assert (code, body) == (401, None)
    assert nothing_done(arena)
    assert len(arena.t.calls) == calls
    lines = [r for r in caplog.records if r.name == 'skopax.teamsbuttons']
    assert len(lines) == 1 and lines[0].levelno == logging.INFO and 'eyJ' not in lines[0].getMessage() and row not in lines[0].getMessage()


def test_an_unsigned_call_and_a_call_without_a_token_are_refused(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()
    unsigned = jwt.encode({'iss': 'https://api.botframework.com', 'aud': APP, 'exp': 4_000_000_000, 'nbf': 1, 'serviceurl': SERVICE}, None, algorithm='none', headers={'kid': KID})
    raw = json.dumps(arena.activity('take', row)).encode()

    # when
    none = arena.buttons.handle(f'Bearer {unsigned}', raw)
    missing = arena.buttons.handle(None, raw)
    basic = arena.buttons.handle('Basic abc', raw)

    # then
    assert [none, missing, basic] == [(401, None)] * 3 and nothing_done(arena)


def test_a_key_without_the_msteams_endorsement_is_refused(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()
    arena.feed.keys[0]['endorsements'] = ['webchat']

    # when
    code, _ = arena.send(arena.activity('take', row))

    # then
    assert code == 401 and nothing_done(arena)


def test_a_call_for_an_app_that_is_unknown_is_refused(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()

    # when
    unknown = arena.send(arena.activity('take', row), token('99999999-2222-3333-4444-555555555555'))

    # then
    assert unknown == (401, None) and nothing_done(arena)


def test_a_call_for_an_instance_whose_buttons_are_switched_off_is_refused(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()
    arena.set_buttons(False)

    # when
    off = arena.send(arena.activity('take', row))

    # then
    assert off == (401, None) and nothing_done(arena)


def test_malformed_bodies_and_other_activity_types(store: Store):
    # given
    arena = Arena(store)

    # when
    garbage = arena.buttons.handle(f'Bearer {token(APP)}', b'not json')
    shapeless = arena.buttons.handle(f'Bearer {token(APP)}', b'[1]')
    huge = arena.buttons.handle(f'Bearer {token(APP)}', b'{"serviceUrl": "' + b'a' * 70000 + b'"}')
    message = arena.send({'type': 'message', 'text': 'hello', 'channelId': 'msteams', 'serviceUrl': SERVICE, 'channelData': {'tenant': {'id': TENANT}}})
    other = arena.send(arena.activity('take', 'x') | {'name': 'task/fetch'})

    # then
    assert [garbage[0], shapeless[0], huge[0]] == [400, 400, 400]
    assert message == (200, None) and other == (200, None)
    assert nothing_done(arena)


def test_buttons_appear_on_a_bot_post_when_the_switch_is_on_and_in_the_order_of_the_chat(store: Store):
    # given / when
    arena = Arena(store)

    # then
    first = arena.puts()[0][3]
    assert arena.verbs(first) == ['take', 'resolve', 'known', 'mute']
    assert [a['title'] for a in arena.actions_of(first)] == [VERB_NAMES[v] for v in ('take', 'resolve', 'known', 'mute')]
    assert all(a['type'] == 'Action.Execute' and set(a['data']) == {'id'} for a in arena.actions_of(first))
    assert first['attachments'][0]['content']['version'] == '1.5'
    assert len(arena.puts()) == 1 and arena.replies() == []


def test_a_post_with_the_switch_off_has_no_buttons_and_stays_a_plain_card(store: Store):
    # given
    arena = Arena(store, spec=SPEC | {'buttons': 'false'})
    change(store, KEY, num=7, triage='progress', owner=ALI, triagedAt='2026-11-09T14:02:00Z')

    # when
    arena.run(60)

    # then
    shown = arena.puts()[-1][3]
    assert arena.actions_of(shown) == [] and shown['attachments'][0]['content']['version'] == '1.4'
    assert 'Execute' not in json.dumps(shown)


def test_the_hide_rules_follow_the_chat_buttons(store: Store):
    # given
    arena = Arena(store)

    # when
    change(store, KEY, num=7, triage='progress', owner=ALI, triagedAt='2026-11-09T14:02:00Z')
    arena.run(60)
    took = arena.verbs()
    store.mute(KEY, 'noise', '2026-11-12T00:00:00Z', 'mute')
    arena.run(120)
    muted = arena.verbs()
    store.unmute(KEY)
    change(store, KEY, muted=None, triage=None, owner=None)
    store.mute(KEY, 'known noise', None, 'known')
    arena.run(180)
    known = arena.verbs()
    store.unmute(KEY)
    change(store, KEY, muted=None, triage='handled', resolution={'kind': 'fixed', 'by': ALI, 'at': '2026-11-09T14:02:00Z'})
    arena.run(240)
    resolved = arena.verbs()
    change(store, KEY, triage=None, resolution=None, status='cleared', clearedAt='2026-11-09T14:30:00Z')
    arena.run(300)
    cleared = arena.verbs()

    # then
    assert took == ['resolve', 'known', 'mute']
    assert muted == ['resolve']
    assert known == ['take', 'resolve']
    assert resolved == [] and cleared == []


def test_a_post_that_shows_several_cards_has_no_buttons(store: Store):
    # given
    arena = Arena(store, open_card(KEY, sev='high', num=7), open_card(OTHER, sev='high', num=8))

    # when
    drawn = arena.puts()

    # then
    posts = [p for p in store.anomalies.find_one({'_id': KEY})['teamsPosts'] if p.get('ref')]
    assert len(posts[0]['with']) == 2 and drawn
    assert all(arena.actions_of(c[3]) == [] for c in drawn) and posts[0]['btn'] is True


def test_a_business_post_carries_the_buttons_of_its_main_card_only(store: Store):
    # given
    said = {'text': 'Orders cannot be finished right now; engineering is fixing it.', 'by': 'pod', 'at': '2026-11-09T16:00:00Z', 'kind': 'info'}
    spec = BOT | {'tags': 'bizdev', 'buttons': 'true'}
    t = Bus()
    store.save({**state(open_card(KEY, tags=tag('bizdev'), business=said, sev='high', num=7)), 'initialized': True}, None)
    routes = routes_of(store, t, ('bot1', spec), old=False)
    routes.tagged(store.load()['anomalies'], now=NOW)
    t.calls.clear()

    # when
    Pods(store, routes).run()

    # then
    puts = [c for c in t.calls if c[0] == 'PUT']
    found = [a for b in puts[0][3]['attachments'][0]['content']['body'] if b.get('type') == 'ActionSet' for a in b['actions']]
    assert [a['verb'] for a in found] == ['take', 'resolve', 'known', 'mute']


def test_an_operator_press_applies_once_with_that_person_as_the_actor_and_refreshes_the_card_for_the_presser(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()

    # when
    body = arena.press('take', row)
    again = arena.press('take', row)

    # then
    card = arena.card()
    assert card['triage'] == 'progress' and card['owner'] == ALI
    assert len(arena.applied) == 1 and arena.applied[0]['requestedBy'] == ALI and arena.applied[0]['source'] == 'teams' and arena.applied[0]['type'] == 'take'
    assert body['statusCode'] == 200 and body['type'] == 'application/vnd.microsoft.card.adaptive' and body['value']['type'] == 'AdaptiveCard'
    shown = texts_of(body['value'])
    assert any(t.startswith('Taken by Ali Veli') for t in shown) and not any('@' in t for t in shown)
    assert [a['verb'] for b in body['value']['body'] if b.get('type') == 'ActionSet' for a in b['actions']] == ['resolve', 'known', 'mute']
    assert again['type'] == 'application/vnd.microsoft.activity.message' and again['value'].startswith('Already done by Ali Veli at ')
    rows = [a for a in store.actions.find({'type': 'take'})]
    assert len(rows) == 1 and rows[0]['requestedBy'] == ALI and rows[0]['status'] == 'done'


def test_a_press_never_posts_a_reply_of_its_own_and_the_job_tells_it_once(store: Store):
    # given
    arena = Arena(store)
    before = len(arena.t.calls)

    # when
    arena.press('take')
    pressed = arena.t.calls[before:]
    first = arena.run(60)
    second = arena.run(120)
    third = arena.run(180)

    # then
    assert not [c for c in pressed if c[0] in ('PUT', 'POST') and 'login' not in c[1]]
    assert (first, second, third) == (1, 0, 0)
    assert len(arena.replies()) == 1 and 'Ali Veli took' in arena.replies()[0][3]['text']
    assert len(arena.puts()) == 2
    assert arena.verbs() == ['resolve', 'known', 'mute']


@pytest.mark.parametrize('verb, applied, check', [
    ('known', 'known', lambda s, k: s.muted_rules() != []),
    ('mute', 'mute', lambda s, k: s.muted_rules() != []),
])
def test_known_noise_and_a_mute_of_24_hours_go_through_the_same_path_as_the_chat(store: Store, verb, applied, check):
    # given
    arena = Arena(store)

    # when
    body = arena.press(verb)

    # then
    assert body['type'] == 'application/vnd.microsoft.card.adaptive'
    assert arena.applied[0]['type'] == applied and arena.applied[0]['requestedBy'] == ALI
    assert (arena.applied[0].get('hours') == 24) == (verb == 'mute')
    assert check(store, KEY)


def test_someone_who_is_not_an_operator_is_refused_in_plain_words_and_nothing_changes(store: Store):
    # given
    arena = Arena(store, operators=('someone.else@example.com',))

    # when
    body = arena.press('take')

    # then
    assert body == {'statusCode': 200, 'type': 'application/vnd.microsoft.activity.message', 'value': 'Only the support team can do this.'}
    assert nothing_done(arena) and not list(store.actions.find({}))


def test_the_person_is_looked_up_in_the_channel_without_the_thread_mark_with_the_bot_token_at_the_checked_service_and_cached(store: Store):
    # given
    arena = Arena(store)

    # when
    arena.press('known')
    arena.press('known')
    found = arena.t.lookups()

    # then
    assert len(found) == 1
    method, url, headers, _ = found[0]
    assert url == f'{SERVICE.rstrip("/")}/v3/conversations/19:abcdef0123456789abcdef0123456789{chr(64)}thread.tacv2/members/{AAD}'
    assert headers['Authorization'].startswith('Bearer ') and headers['Authorization'] != 'Bearer ' + token(APP)


def test_the_person_is_looked_up_in_the_team_when_the_call_names_one(store: Store):
    # given
    arena = Arena(store)
    team = f'19:teamteamteamteamteamteamteam0000{chr(64)}thread.tacv2'
    activity = arena.activity('known', arena.row_id())
    activity['channelData']['team'] = {'id': team}

    # when
    code, _ = arena.send(activity)

    # then
    assert code == 200
    assert arena.t.lookups()[0][1] == f'{SERVICE.rstrip("/")}/v3/conversations/{team}/members/{AAD}'


def test_a_service_address_with_the_tenant_in_its_path_is_accepted(store: Store):
    # given
    arena = Arena(store)
    tenant_path = 'https://smba.trafficmanager.net/amer/11111111-2222-3333-4444-555555555555/'
    activity = arena.activity('known', arena.row_id(), service=tenant_path)

    # when
    code, body = arena.send(activity, serviceurl=tenant_path)

    # then
    assert code == 200 and body['type'] == 'application/vnd.microsoft.card.adaptive'


def test_an_empty_email_falls_back_to_the_user_principal_name(store: Store):
    # given
    arena = Arena(store, member=MEMBER | {'email': ''})

    # when
    body = arena.press('take')

    # then
    assert body['type'] == 'application/vnd.microsoft.card.adaptive' and arena.applied[0]['requestedBy'] == ALI


@pytest.mark.parametrize('why, member', [
    ('no email and no principal name', MEMBER | {'email': '', 'userPrincipalName': ''}),
    ('a guest role', MEMBER | {'userRole': 'guest'}),
    ('a guest principal name', MEMBER | {'email': '', 'userPrincipalName': 'ali.veli_example.com#EXT#@tenant.onmicrosoft.com'}),
    ('another tenant', MEMBER | {'tenantId': '99999999-8888-7777-6666-555555555555'}),
    ('another person than the one who pressed', MEMBER | {'aadObjectId': STRANGER}),
    ('an email that is no address', MEMBER | {'email': 'ali', 'userPrincipalName': 'ali'}),
])
def test_a_person_teams_cannot_vouch_for_is_refused(store: Store, why, member):
    # given
    arena = Arena(store, member=member)

    # when
    body = arena.press('take')

    # then
    assert body['value'] == 'Only the support team can do this.' and nothing_done(arena)


def test_an_unknown_person_or_a_lookup_that_fails_is_refused_and_never_acts(store: Store):
    # given
    arena = Arena(store)
    arena.t.member_error = HttpError(404, 'https://example.com/x', 'no')

    # when
    missing = arena.press('take')
    bad_id = arena.press('take', aad='not-a-guid')

    # then
    assert missing['value'] == 'This could not be checked right now. Please try again in a moment.'
    assert bad_id['value'] == 'Only the support team can do this.'
    assert nothing_done(arena)


def test_a_role_lookup_that_is_down_is_refused_and_asks_to_try_again(store: Store):
    # given
    arena = Arena(store)

    def down(email):
        raise RuntimeError('down')

    arena.operators.lookup = down

    # when
    body = arena.press('take')

    # then
    assert body['value'] == 'This could not be checked right now. Please try again in a moment.' and nothing_done(arena)


def test_resolve_asks_for_the_three_choices_first_and_applies_only_when_one_is_picked(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()

    # when
    asked = arena.press('resolve', row)
    after_ask = arena.card()
    fixed = arena.press('pick', row, kind='fixed')

    # then
    content = asked['value']
    boxes = [b for b in content['body'] if b.get('type') == 'Input.ChoiceSet']
    assert [c['title'] for c in boxes[0]['choices']] == ['Fixed', 'No action needed', 'Duplicate'] and [c['value'] for c in boxes[0]['choices']] == ['fixed', 'handled', 'duplicate']
    assert [a['verb'] for b in content['body'] if b.get('type') == 'ActionSet' for a in b['actions']] == ['pick', 'back']
    assert after_ask.get('triage') != 'handled' and arena.applied[0]['kind'] == 'fixed'
    assert arena.card()['triage'] == 'handled' and arena.card()['resolution']['kind'] == 'fixed' and arena.card()['resolution']['via'] == 'teams'
    assert any(t.startswith('Resolved as fixed by Ali Veli') for t in texts_of(fixed['value'])) and not [b for b in fixed['value']['body'] if b.get('type') == 'ActionSet']


def test_back_returns_the_card_and_picks_are_checked_on_the_server(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()

    # when
    asked = arena.press('resolve', row)
    back = arena.press('back', row)
    bad = arena.press('pick', row, kind='deleted')
    none = arena.press('pick', row)
    no_ref = arena.press('pick', row, kind='duplicate')
    self_ref = arena.press('pick', row, kind='duplicate', ref='#7')
    unknown = arena.press('pick', row, kind='duplicate', ref='#99')

    # then
    assert [a['verb'] for a in arena.actions_of(back['value'])] == ['take', 'resolve', 'known', 'mute']
    assert bad['value'] == msg('routes.btn_gone') and none['value'] == msg('routes.btn_gone')
    assert no_ref['value'] == msg('routes.btn_dup_missing') and self_ref['value'] == msg('routes.btn_dup_unknown') and unknown['value'] == msg('routes.btn_dup_unknown')
    assert nothing_done(arena) and asked['type'].endswith('adaptive')


def test_a_duplicate_names_the_other_card_and_no_action_needed_is_the_default_choice(store: Store):
    # given
    elsewhere = open_card('metric|checkout-service|latency|p99', sev='high', num=8)
    arena = Arena(store, open_card(KEY, sev='high', num=7), elsewhere, keep=False)
    store.card_ids.insert_one({'_id': elsewhere['key'], 'n': 8})
    arena.run()
    row = arena.row_id()

    # when
    asked = arena.press('resolve', row)
    done = arena.press('pick', row, kind='duplicate', ref='#8')

    # then
    box = [b for b in asked['value']['body'] if b.get('type') == 'Input.ChoiceSet'][0]
    assert box['value'] == 'handled'
    resolution = arena.card()['resolution']
    assert (resolution['kind'], resolution['ref'], resolution['by'], resolution['via']) == ('duplicate', '#8', ALI, 'teams')
    assert any(t.startswith('Resolved as a duplicate by Ali Veli') for t in texts_of(done['value']))


def test_an_old_button_says_who_did_it_and_when_and_a_button_of_a_changed_card_says_so(store: Store):
    # given
    arena = Arena(store)
    old = arena.row_id()
    arena.press('take', old)
    arena.run(60)
    new = arena.row_id()

    # when
    stale = arena.press('known', old)
    change(store, KEY, num=7, triage='handled', resolution={'kind': 'handled', 'by': 'bob@example.com', 'at': '2026-11-09T15:00:00Z'})
    changed = arena.press('known', new)

    # then
    assert stale['value'].startswith('Already done by Ali Veli at ') and changed['value'] == 'This card has changed since. Please use the current card.'
    assert len(arena.applied) == 1


def test_an_old_button_after_the_card_fired_again_says_so(store: Store):
    # given
    arena = Arena(store)
    old = arena.row_id()
    arena.press('take', old)

    # when
    change(store, KEY, num=7, triage=None, owner=None, status='open', firstSeen='2999-01-01T00:00:00Z')
    again = arena.press('take', old)

    # then
    assert 'already did this at' in again['value'] and 'fired again since' in again['value'] and 'Ali Veli' in again['value']
    assert len(arena.applied) == 1


def test_a_button_that_is_unknown_or_forged_is_refused_and_nothing_is_applied(store: Store):
    # given
    arena = Arena(store)

    # when
    unknown = arena.press('take', 'nope')
    odd = arena.press('take', '../etc')
    verb = arena.press('delete', arena.row_id())

    # then
    assert [x['value'] for x in (unknown, odd, verb)] == [msg('routes.btn_gone')] * 3 and nothing_done(arena)


def test_two_presses_at_once_apply_the_action_once(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()
    me = arena.store.claim_teams_button(row, 'someone@example.com', 'Take', {'key': KEY, 'action': 'take'})

    # when
    body = arena.press('take', row)

    # then
    assert me is not None and body['value'] == msg('routes.btn_busy') and arena.applied == []


def test_a_failed_action_gives_the_claim_back_and_says_so_plainly(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()

    def broken(action):
        raise RuntimeError('database fell over')

    arena.buttons.apply = broken

    # when
    body = arena.press('take', row)
    arena.buttons.apply = arena.apply
    retried = arena.press('take', row)

    # then
    assert body['value'] == 'This could not be done right now. Please try again.'
    assert retried['type'].endswith('adaptive') and arena.card()['triage'] == 'progress'
    failed = list(store.actions.find({'status': 'failed'}))
    assert len(failed) == 1 and 'database fell over' not in json.dumps(body)


def test_the_stopped_firing_reply_carries_a_resolve_button_and_it_works(store: Store):
    # given
    arena = Arena(store)
    change(store, KEY, num=7, status='cleared', clearedAt='2026-11-09T13:40:00Z')

    # when
    arena.run(60)
    reply = arena.replies()[0][3]
    again = arena.run(120)

    # then
    assert len(arena.replies()) == 1 and again == 0
    assert reply['replyToId'] and 'stopped firing' in json.dumps(reply)
    found = arena.actions_of(reply)
    assert [a['verb'] for a in found] == ['resolve'] and arena.verbs() == []
    asked = arena.press('resolve', found[0]['data']['id'])
    done = arena.press('pick', found[0]['data']['id'], kind='handled')
    assert [b['type'] for b in asked['value']['body']][-1] == 'ActionSet' and any(b.get('type') == 'Input.ChoiceSet' for b in asked['value']['body'])
    assert arena.card()['triage'] == 'handled' and arena.card()['resolution']['kind'] == 'handled'
    assert any(t.startswith('Resolved as no action needed by Ali Veli') for t in texts_of(done['value']))
    arena.run(180)
    assert len(arena.replies()) == 2


def test_the_stopped_firing_reply_is_plain_text_when_the_switch_is_off(store: Store):
    # given
    arena = Arena(store, spec=SPEC | {'buttons': 'false'})
    change(store, KEY, num=7, status='cleared', clearedAt='2026-11-09T13:40:00Z')

    # when
    arena.run(60)

    # then
    reply = arena.replies()[0][3]
    assert reply['type'] == 'message' and 'attachments' not in reply and 'stopped firing' in reply['text']


def test_switching_buttons_on_redraws_existing_posts_once_without_a_reply(store: Store):
    # given
    arena = Arena(store, spec=SPEC | {'buttons': 'false'})
    before = len(arena.puts())

    # when
    arena.set_buttons(True)
    first = arena.run(60)
    second = arena.run(120)

    # then
    assert (first, second) == (1, 0)
    assert len(arena.puts()) == before + 1 and arena.verbs() == ['take', 'resolve', 'known', 'mute'] and arena.replies() == []


def test_switching_buttons_off_takes_them_off_again_without_a_reply(store: Store):
    # given
    arena = Arena(store)
    assert arena.verbs()

    # when
    arena.set_buttons(False)
    first = arena.run(60)
    second = arena.run(120)

    # then
    assert (first, second) == (1, 0) and arena.verbs() == [] and arena.replies() == []


def test_a_redraw_that_keeps_failing_for_a_refused_post_is_given_up_once(store: Store):
    # given
    arena = Arena(store, spec=SPEC | {'buttons': 'false'})
    arena.set_buttons(True)
    arena.t.later = HttpError(403, 'https://example.com/x', 'no')

    # when
    first = arena.run(60)
    second = arena.run(120)

    # then
    assert first == 0 and second == 0
    post = [p for p in store.anomalies.find_one({'_id': KEY})['teamsPosts'] if p.get('ref')][0]
    assert post['btn'] is True


def test_the_app_package_is_notification_only_unless_buttons_are_on():
    # given / when
    import io
    import zipfile

    def manifest(buttons):
        with zipfile.ZipFile(io.BytesIO(package.build(APP, buttons))) as z:
            return json.loads(z.read('manifest.json'))

    plain, active = manifest(False), manifest(True)

    # then
    assert plain['bots'][0]['isNotificationOnly'] is True and active['bots'][0]['isNotificationOnly'] is False
    assert plain['bots'][0]['scopes'] == active['bots'][0]['scopes'] == ['team']
    assert plain['version'] == active['version'] == '1.1.0' and plain['id'] == active['id']
    assert package.build(APP) == package.build(APP, False)


def test_the_buttons_field_is_a_bot_only_switch_that_is_off_by_default():
    # given
    field = next(f for f in teams.PLUGIN.fields if f.key == 'buttons')

    # then
    assert field.kind == 'bool' and field.show_if == ('method', 'bot') and not field.default
    for word in ('messaging endpoint', '/api/teams/messages', 'inbound', 'app package'):
        assert word in field.help
    assert teams.listening(BOT) is False and teams.listening(BOT | {'buttons': 'true'}) is True and teams.listening({'method': 'webhook', 'buttons': 'true'}) is False


def test_every_new_text_is_translated_in_every_language():
    # given
    names = ['take', 'resolve', 'known', 'mute', 'how', 'kind_fixed', 'kind_handled', 'kind_duplicate', 'dup_ref', 'apply', 'back', 'refused', 'unavailable', 'gone', 'changed', 'busy', 'done_by', 'fired_again',
             'dup_missing', 'dup_unknown', 'failed', 'slow', 'done']
    values = {'who': 'Ali Veli', 'at': '14:02'}
    keys = [f'routes.btn_{n}' for n in names]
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
    assert english[names.index('refused')] == 'Only the support team can do this.'


def test_the_card_text_of_the_choice_and_the_buttons_are_in_the_install_language(store: Store):
    # given
    arena = Arena(store)
    row = arena.row_id()

    # when
    try:
        messages.set_catalogs([(lang, locales.read(lang).messages) for lang in ('de',)])
        with speaking('de'):
            german = cards.render({'kind': 'test', 'title': 't', 'text': 'x', 'buttons': {'id': row, 'verbs': ['take', 'resolve']}, 'quiet': True})
            asked = cards.render({'kind': 'test', 'title': 't', 'text': 'x', 'choose': {'id': row}})
    finally:
        messages.reset()

    # then
    assert [a['title'] for a in arena.actions_of(german)] == ['\u00dcbernehmen', 'L\u00f6sen']
    assert 'Wie wurde es gel\u00f6st?' in json.dumps(asked, ensure_ascii=False)


def test_a_person_who_may_not_act_learns_nothing_about_row_ids(store: Store):
    # given
    arena = Arena(store, operators=('someone.else@example.com',))
    real = arena.row_id()

    # when
    known = arena.press('take', real)
    unknown = arena.press('take', 'r' * len(real))

    # then
    assert known == unknown == {'statusCode': 200, 'type': 'application/vnd.microsoft.activity.message', 'value': 'Only the support team can do this.'}


def test_a_press_from_another_channel_than_the_post_is_refused_as_gone(store: Store):
    # given
    arena = Arena(store)
    activity = arena.activity('take', arena.row_id())
    activity['conversation']['id'] = f'19:other0000000000000000000000000000{chr(64)}thread.tacv2;messageid=1700000000009'

    # when
    code, body = arena.send(activity)

    # then
    assert code == 200 and body['type'] == 'application/vnd.microsoft.activity.message' and body['value'] == msg('routes.btn_gone')
    assert nothing_done(arena)


def test_a_press_in_a_reply_of_the_same_channel_is_accepted(store: Store):
    # given
    arena = Arena(store)
    activity = arena.activity('take', arena.row_id())
    activity['conversation']['id'] = CONVERSATION.split(chr(59))[0] + ';messageid=1700000000777'

    # when
    code, body = arena.send(activity)

    # then
    assert code == 200 and body['type'] == 'application/vnd.microsoft.card.adaptive'


def test_a_press_that_overruns_its_budget_before_anything_is_applied_says_try_again_and_changes_nothing(store: Store):
    # given
    arena = Arena(store)
    ticks = iter([0.0, 0.1, 9.0, 9.0, 9.0, 9.0, 9.0, 9.0])
    arena.buttons.mono = lambda: next(ticks, 9.0)

    # when
    body = arena.press('take')

    # then
    assert body == {'statusCode': 200, 'type': 'application/vnd.microsoft.activity.message', 'value': msg('routes.btn_slow')}
    assert msg('routes.btn_slow') == 'This took too long. Try again in a moment.'
    assert nothing_done(arena)


def test_the_member_lookup_and_the_token_use_short_timeouts(store: Store):
    # given
    arena = Arena(store)
    arena.t.timeouts.clear()

    # when
    arena.press('known')

    # then
    lookups = [t for u, t in arena.t.timeouts if '/members/' in u]
    assert lookups and all(t <= 3 for t in lookups)


def test_warming_refreshes_the_keys_and_the_bot_token_only_while_buttons_are_on(store: Store):
    # given
    arena = Arena(store)
    arena.t.calls.clear()
    arena.feed.calls.clear()

    # when
    on = arena.buttons.warm()
    arena.set_buttons(False)
    off = arena.buttons.warm()

    # then
    assert on == 1 and off == 0
    assert len(arena.feed.calls) == 2


def test_a_press_that_runs_out_of_time_after_the_claim_releases_the_button_and_applies_nothing(store: Store):
    # given
    arena = Arena(store)
    clock = [0.0]
    arena.buttons.mono = lambda: clock[0]
    claim = store.claim_teams_button

    def late(*args, **kw):
        found = claim(*args, **kw)
        clock[0] = 99.0
        return found

    store.claim_teams_button = late

    # when
    body = arena.press('take')

    # then
    assert body['value'] == msg('routes.btn_slow') and nothing_done(arena)
    assert not store.get_teams_button(arena.row_id()).get('claim')


def test_a_press_that_runs_out_of_time_after_the_apply_answers_done_in_plain_text_and_a_second_press_is_already_done(store: Store):
    # given
    arena = Arena(store)
    clock = [0.0]
    arena.buttons.mono = lambda: clock[0]
    row = arena.row_id()
    real = arena.apply

    def slow(action):
        done = real(action)
        clock[0] = 99.0
        return done

    arena.buttons.apply = slow

    # when
    first = arena.press('take', row)
    clock[0] = 0.0
    second = arena.press('take', row)

    # then
    assert first == {'statusCode': 200, 'type': 'application/vnd.microsoft.activity.message', 'value': 'Done.'}
    assert arena.card()['triage'] == 'progress' and len(arena.applied) == 1
    assert second['type'] == 'application/vnd.microsoft.activity.message' and 'Ali Veli' in second['value']


def test_the_render_and_the_member_lookup_get_only_the_time_that_is_left(store: Store):
    # given
    arena = Arena(store)
    seen = []
    hook = arena.routes.hook

    def watch(route, name, *args, **kw):
        seen.append((name, kw.get('within')))
        return hook(route, name, *args, **kw)

    arena.routes.hook = watch

    # when
    arena.press('known')

    # then
    named = dict(seen)
    assert 0 < named['member'] <= 4 and 0 < named['render'] <= 4


def test_a_cold_key_fetch_gets_only_the_remaining_time_and_none_when_there_is_none(store: Store):
    # given
    arena = Arena(store)
    arena.buttons.keys = BotKeys(fetch=arena.feed)
    activity = arena.activity('take', arena.row_id())

    # when
    arena.buttons.budget = 0.05
    code, _ = arena.send(activity)

    # then
    assert code == 401 and arena.feed.calls == []


def test_the_warm_up_backs_off_after_a_failure_and_doubles_up_to_an_hour(store: Store):
    # given
    arena = Arena(store)
    clock = [0.0]
    arena.buttons.mono = lambda: clock[0]
    asked = []

    def failing(route, name, *args, **kw):
        asked.append(clock[0])
        return {'ok': False, 'status': 401, 'reason': 'wrong secret'}

    arena.routes.hook = failing

    # when
    for minute in range(0, 400):
        clock[0] = minute * 60.0
        arena.buttons.warm()

    # then
    gaps = [b - a for a, b in zip(asked, asked[1:])]
    assert asked[0] == 0.0 and gaps[:4] == [60.0, 120.0, 240.0, 480.0] and max(gaps) == 3600.0 and len(asked) < 20


def test_the_warm_up_does_nothing_while_no_instance_has_buttons_on_and_runs_once_at_the_start(store: Store):
    # given
    import asyncio
    arena = Arena(store)
    runs = []
    arena.buttons.warm = lambda: runs.append(1) or 1

    async def loop_for(rounds: int) -> None:
        turns = []

        async def tick(period):
            turns.append(period)
            if len(turns) >= rounds:
                raise asyncio.CancelledError

        try:
            await warm_loop(arena.buttons, 60, tick)
        except asyncio.CancelledError:
            pass

    # when
    asyncio.run(loop_for(3))
    on = len(runs)
    arena.set_buttons(False)
    asyncio.run(loop_for(3))

    # then
    assert on == 3 and len(runs) == 3


def test_the_warm_up_backoff_starts_over_when_the_secret_of_the_instance_is_corrected(store: Store):
    # given
    arena = Arena(store)
    clock = [0.0]
    arena.buttons.mono = lambda: clock[0]
    asked = []

    def failing(route, name, *args, **kw):
        asked.append(clock[0])
        return {'ok': False, 'status': 401, 'reason': 'wrong secret'}

    arena.routes.hook = failing
    for minute in (0, 1, 2):
        clock[0] = minute * 60.0
        arena.buttons.warm()
    assert asked == [0.0, 60.0]

    # when
    values = {k: v for k, v in SPEC.items() if k != 'client-secret'}
    arena.routes.runtime.instances.put('teams', 'bot1', values, {'client-secret': 'corrected-secret-0000'}, 'tester')
    arena.routes.runtime.refresh()
    clock[0] = 150.0
    arena.buttons.warm()
    clock[0] = 160.0
    arena.buttons.warm()

    # then
    assert asked == [0.0, 60.0, 150.0], 'the corrected secret is tried at the next loop, then backs off from the start again'


@pytest.mark.parametrize('field, value', [('app-id', '99999999-2222-3333-4444-555555555555'), ('tenant-id', 'bbbbbbbb-bbbb-cccc-dddd-eeeeeeeeeeee')])
def test_the_warm_up_backoff_starts_over_when_the_application_or_the_tenant_changes(store: Store, field, value):
    # given
    arena = Arena(store)
    clock = [0.0]
    arena.buttons.mono = lambda: clock[0]
    asked = []
    arena.routes.hook = lambda route, name, *args, **kw: asked.append(clock[0]) or {'ok': False, 'status': 401, 'reason': 'x'}
    arena.buttons.warm()
    arena.buttons.warm()

    # when
    changed = SPEC | {field: value} | ({'channel-link': SPEC['channel-link'].replace(TENANT, value)} if field == 'tenant-id' else {})
    values = {k: v for k, v in changed.items() if k != 'client-secret'}
    arena.routes.runtime.instances.put('teams', 'bot1', values, {}, 'tester')
    arena.routes.runtime.refresh()
    clock[0] = 10.0
    arena.buttons.warm()

    # then
    assert asked == [0.0, 10.0]
