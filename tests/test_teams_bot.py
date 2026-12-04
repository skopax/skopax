import io
import json
import logging
import struct
import urllib.parse
import zipfile
import zlib

import pytest

from skopax.instances import validate
from skopax.messages import msg
from skopax.plugins import teams
from skopax.kit import brandmark
from skopax.plugins.teams import bot, package
from skopax.remote import HttpError, Reply, TimedOut, Unreachable
from skopax.store import Store
from tests.conftest import AUTH, state
from tests.teams_kit import Transport as WebhookTransport, open_card, routes_of, runtime_of, texts

NOW = 1_794_240_000.0
APP = '11111111-2222-3333-4444-555555555555'
TENANT = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
GROUP = '99999999-8888-7777-6666-555555555555'
SECRET = 'aaaa-bbbb-cccc'
AT = chr(64)
CHANNEL = f'19:abcdef0123456789abcdef0123456789{AT}thread.tacv2'
LINK = f'https://teams.microsoft.com/l/channel/{urllib.parse.quote(CHANNEL, safe="")}/General?groupId={GROUP}&tenantId={TENANT}'
SERVICE = 'https://smba.trafficmanager.net/teams'
CONVERSATION = f'{CHANNEL};messageid=1700000000001'
ACTIVITY = '1700000000001'
TOKEN = 'tok-xxxx-yyyy'
BOT = {'method': 'bot', 'app-id': APP, 'tenant-id': TENANT, 'client-secret': SECRET, 'channel-link': LINK, 'tags': 'infra'}
KEY = 'log|checkout-service|ERROR|slug'


@pytest.fixture(autouse=True)
def fresh_tokens():
    bot.TOKENS.clear()
    yield
    bot.TOKENS.clear()


class Calls:
    def __init__(self, post=None, token=None, expires=3600, later=None, bare=False):
        self.bare = bare
        self.calls: list[tuple[str, str, dict, object]] = []
        self.post = post
        self.token = token
        self.expires = expires
        self.later = later

    def __call__(self, method, url, headers, data, timeout):
        body = data.decode() if isinstance(data, bytes) and 'login.microsoftonline.com' in url else json.loads(data) if data else None
        self.calls.append((method, url, dict(headers), body))
        if 'login.microsoftonline.com' in url:
            if self.token is not None:
                raise self.token
            return Reply({'token_type': 'Bearer', 'expires_in': self.expires, 'access_token': TOKEN}, {})
        failing = self.post if method == 'POST' and url.endswith('/v3/conversations') else self.later
        if failing is not None:
            raise failing
        if method == 'POST' and url.endswith('/v3/conversations'):
            if self.bare:
                return Reply({}, {})
            return Reply({'id': CONVERSATION, 'activityId': ACTIVITY}, {})
        return Reply({'id': ACTIVITY}, {})

    def to(self, part: str) -> list:
        return [c for c in self.calls if part in c[1]]

    def tokens(self) -> list:
        return self.to('login.microsoftonline.com')


def ctx_of(store: Store, transport, now: float = NOW, **over):
    runtime = runtime_of(store, transport, ('bot1', BOT | over))
    return runtime.context(teams.PLUGIN, runtime.instances.get('teams', 'bot1'), now)


DOT = chr(183)


def message(text: str = 'ERROR lines are up') -> dict:
    return {'kind': 'test', 'title': f'Skopax {DOT} test', 'text': text}


def png_size(data: bytes) -> tuple[int, int]:
    return struct.unpack('>II', data[16:24])


def pixels(data: bytes) -> list[tuple[int, int, int, int]]:
    width, height = png_size(data)
    found, at = [], 8
    while at < len(data):
        size = struct.unpack('>I', data[at:at + 4])[0]
        if data[at + 4:at + 8] == b'IDAT':
            found.append(data[at + 8:at + 8 + size])
        at += 12 + size
    raw = zlib.decompress(b''.join(found))
    stride = width * 4 + 1
    return [tuple(raw[y * stride + 1 + x * 4:y * stride + 5 + x * 4]) for y in range(height) for x in range(width)]


def refused(code: int, headers: dict | None = None) -> HttpError:
    return HttpError(code, 'https://example.com/x', 'no', headers)


def test_the_bot_form_has_a_mode_and_keeps_a_webhook_instance_valid_as_it_was():
    # given
    fields = {f.key: f for f in teams.PLUGIN.fields}

    # when
    old = validate(teams.PLUGIN, {'webhook': 'https://hooks.example.com/w/1?sig=A', 'tags': 'infra'})
    made = validate(teams.PLUGIN, BOT)

    # then
    assert (fields['method'].default, fields['method'].choices) == ('webhook', ('webhook', 'bot'))
    assert old == {'webhook': 'https://hooks.example.com/w/1?sig=A', 'tags': 'infra'}
    assert made['app-id'] == APP and 'webhook' not in made
    assert {k for k, f in fields.items() if f.kind == 'secret'} == {'webhook', 'client-secret'}
    assert set(teams.PLUGIN.capabilities.secrets) == {'webhook', 'client-secret'}
    assert 'login.microsoftonline.com' in teams.PLUGIN.capabilities.hosts and '@service-url' in teams.PLUGIN.capabilities.hosts
    assert 'smba.trafficmanager.net' in teams.PLUGIN.capabilities.hosts


@pytest.mark.parametrize('missing', ['app-id', 'tenant-id', 'client-secret', 'channel-link'])
def test_a_bot_instance_needs_each_bot_field_and_a_webhook_instance_still_needs_its_webhook(missing):
    # when
    values = {k: v for k, v in BOT.items() if k != missing}

    # then
    with pytest.raises(Exception) as caught:
        validate(teams.PLUGIN, values)
    assert getattr(caught.value, 'field', '') == missing
    with pytest.raises(Exception) as webhook:
        validate(teams.PLUGIN, {'tags': 'infra'})
    assert getattr(webhook.value, 'field', '') == 'webhook'


@pytest.mark.parametrize('field, value, problem', [
    ('channel-link', 'https://evil.example.com/l/channel/' + CHANNEL + '/x?groupId=' + GROUP + '&tenantId=' + TENANT, msg('teams.bot.channel_link')),
    ('channel-link', 'http://teams.microsoft.com/l/channel/x', msg('teams.bot.channel_link')),
    ('channel-link', f'https://teams.microsoft.com/l/channel/{CHANNEL}/General?tenantId={TENANT}', msg('teams.bot.channel_link')),
    ('app-id', 'not-a-guid', msg('teams.bot.guid', field='Application (client) ID')),
    ('tenant-id', 'example.onmicrosoft.com', msg('teams.bot.guid', field='Directory (tenant) ID')),
    ('service-url', 'http://smba.trafficmanager.net/teams/', msg('teams.bot.service_url')),
    ('service-url', 'https://evil.example.com/teams/', msg('teams.bot.service_url')),
    ('service-url', 'https://smba.trafficmanager.net.evil.example.com/teams/', msg('teams.bot.service_url')),
    ('service-url', 'https://smba.trafficmanager.net:8443/teams/', msg('teams.bot.service_url')),
])
def test_the_server_refuses_a_bad_bot_value_with_a_plain_message(client, field, value, problem):
    # given

    # when
    sent = client.post('/api/admin/plugins/teams/instances', json={'name': 'bot1', 'values': BOT | {field: value}, 'enabled': True}, headers=AUTH)

    # then
    assert sent.status_code in (400, 422), sent.text
    assert problem in sent.text and SECRET not in sent.text


def test_a_channel_of_another_tenant_makes_the_route_unready_and_the_test_say_so(store: Store):
    # given
    other = LINK.replace(TENANT, '99999999-0000-0000-0000-000000000000')
    runtime = runtime_of(store, Calls(), ('bot1', BOT | {'channel-link': other}))

    # when
    result = runtime.connection_test(teams.PLUGIN, None, BOT | {'channel-link': other}, 5, NOW)

    # then
    assert runtime.routes() == []
    assert (result['ok'], result['summary']) == (False, msg('teams.bot.channel_tenant'))


@pytest.mark.parametrize('link', [LINK, LINK.replace('teams.microsoft.com', 'teams.cloud.microsoft'), LINK.replace('%3A', ':').replace('%40', AT),
                                  f'https://teams.microsoft.com/l/channel/{urllib.parse.quote(CHANNEL, safe="")}?tenantId={TENANT}&groupId={GROUP}',
                                  LINK.replace('thread.tacv2', 'thread.skype')])
def test_a_channel_link_gives_the_channel_group_and_tenant(link):
    # when
    found = bot.parse_channel_link(link)

    # then
    assert found.channel == CHANNEL.replace('tacv2', 'skype' if 'skype' in link else 'tacv2')
    assert (found.group, found.tenant) == (GROUP, TENANT)


@pytest.mark.parametrize('link', ['', 'teams.microsoft.com/l/channel/x', 'https://teams.microsoft.com/l/team/x?groupId=1',
                                  f'https://teams.microsoft.com/l/channel/19%3Aabc%40thread.v2/x?groupId={GROUP}&tenantId={TENANT}',
                                  f'https://teams.microsoft.com/l/channel/abc/x?groupId={GROUP}&tenantId={TENANT}',
                                  f'https://teams.microsoft.com.evil.example.com/l/channel/{CHANNEL}/x?groupId={GROUP}&tenantId={TENANT}',
                                  f'https://u{AT}teams.microsoft.com/l/channel/{CHANNEL}/x?groupId={GROUP}&tenantId={TENANT}',
                                  f'https://teams.microsoft.com/l/channel/{CHANNEL}/x?groupId=zz&tenantId={TENANT}'])
def test_a_link_that_is_not_a_channel_link_is_refused(link):
    # when
    with pytest.raises(bot.LinkError) as caught:
        bot.parse_channel_link(link)

    # then
    assert str(caught.value) == msg('teams.bot.channel_link')


def test_the_token_comes_from_the_tenant_with_the_client_credentials_and_the_bot_scope(store: Store):
    # given
    t = Calls()

    # when
    bot.post(ctx_of(store, t), message())

    # then
    method, url, headers, body = t.tokens()[0]
    form = urllib.parse.parse_qs(body)
    assert (method, url) == ('POST', f'https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token')
    assert headers['Content-Type'] == 'application/x-www-form-urlencoded'
    assert form == {'grant_type': ['client_credentials'], 'client_id': [APP], 'client_secret': [SECRET], 'scope': ['https://api.botframework.com/.default']}


def test_the_token_is_kept_per_instance_until_five_minutes_before_it_expires(store: Store):
    # given
    t = Calls(expires=3600)
    runtime = runtime_of(store, t, ('bot1', BOT), ('bot2', BOT))
    one, two = (runtime.instances.get('teams', n) for n in ('bot1', 'bot2'))

    # when
    for at in (NOW, NOW + 3000, NOW + 3299):
        bot.post(runtime.context(teams.PLUGIN, one, at), message())
    early = len(t.tokens())
    bot.post(runtime.context(teams.PLUGIN, one, NOW + 3300), message())
    renewed = len(t.tokens())
    bot.post(runtime.context(teams.PLUGIN, two, NOW + 3301), message())

    # then
    assert (early, renewed, len(t.tokens())) == (1, 2, 3)
    assert [c[2]['Authorization'] for c in t.to('/v3/conversations')] == [f'Bearer {TOKEN}'] * 5


def test_a_changed_secret_drops_the_cached_token(store: Store):
    # given
    t = Calls()
    bot.post(ctx_of(store, t), message())

    # when
    bot.post(ctx_of(store, t, **{'client-secret': 'cccc-dddd-eeee'}), message())
    bot.post(ctx_of(store, t, **{'client-secret': 'cccc-dddd-eeee'}), message())

    # then
    assert [urllib.parse.parse_qs(c[3])['client_secret'][0] for c in t.tokens()] == [SECRET, 'cccc-dddd-eeee']


def test_a_post_creates_the_channel_conversation_with_the_card_and_returns_its_ref(store: Store):
    # given
    t = Calls()

    # when
    answer = bot.post(ctx_of(store, t), message())

    # then
    method, url, headers, body = t.to('/v3/conversations')[0]
    assert (method, url) == ('POST', f'{SERVICE}/v3/conversations')
    assert body['isGroup'] is True and body['tenantId'] == TENANT and body['channelData']['channel'] == {'id': CHANNEL}
    assert body['bot'] == {'id': APP}
    assert body['activity'] == teams.cards.render(message()) and texts(body['activity']) == [f'Skopax {DOT} test', 'ERROR lines are up']
    assert answer == {'ok': True, 'status': 200, 'ref': {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}}


def test_a_service_url_of_the_instance_is_used_and_kept_in_the_ref(store: Store):
    # given
    t = Calls()
    regional = 'https://smba.trafficmanager.net/emea/'

    # when
    answer = bot.post(ctx_of(store, t, **{'service-url': regional}), message())

    # then
    assert t.to('/v3/conversations')[0][1] == 'https://smba.trafficmanager.net/emea/v3/conversations'
    assert answer['ref']['service'] == 'https://smba.trafficmanager.net/emea'


def test_the_plugin_posts_through_the_bot_in_bot_mode_and_through_the_webhook_otherwise(store: Store):
    # given
    t = Calls()
    hook = WebhookTransport()
    runtime = runtime_of(store, hook, ('seo', {'webhook': 'https://hooks.example.com/workflows/seo/invoke?sig=SEO', 'tags': 'seo'}))

    # when
    viabot = teams.post(ctx_of(store, t), message())
    viahook = teams.post(runtime.context(teams.PLUGIN, runtime.instances.get('teams', 'seo'), NOW), message())

    # then
    assert viabot['ref']['activity'] == ACTIVITY and viahook == {'ok': True, 'status': 200}
    assert len(hook.calls) == 1 and len(t.to('/v3/conversations')) == 1


@pytest.mark.parametrize('code, part', [(401, 'teams.bot.unauthorized'), (403, 'teams.bot.not_in_team'), (404, 'teams.bot.channel_gone')])
def test_a_refused_post_is_final_with_a_plain_reason(store: Store, code, part):
    # given
    t = Calls(post=refused(code))

    # when
    answer = bot.post(ctx_of(store, t), message())

    # then
    assert answer == {'ok': False, 'status': code, 'retry': False, 'reason': msg(part)}
    assert 'ref' not in answer


@pytest.mark.parametrize('code', [400, 401])
def test_a_refused_sign_in_is_final_and_names_the_three_values(store: Store, code):
    # given
    t = Calls(token=refused(code))

    # when
    answer = bot.post(ctx_of(store, t), message())

    # then
    assert (answer['ok'], answer['status'], answer['retry']) == (False, code, False)
    assert answer['reason'] == msg('teams.bot.sign_in', status=code) and not t.to('/v3/conversations')


def test_a_busy_service_is_retried_and_says_how_long_it_asked_to_wait(store: Store):
    # given
    limited = Calls(post=refused(429, {'Retry-After': '17'}))
    bare = Calls(post=refused(429))
    down = Calls(post=refused(503))

    # when
    slow = bot.post(ctx_of(store, limited), message())
    plain = bot.post(ctx_of(store, bare), message())
    broken = bot.post(ctx_of(store, down), message())

    # then
    assert slow == {'ok': False, 'status': 429, 'reason': msg('teams.bot.limited', seconds=17), 'wait': 17}
    assert plain == {'ok': False, 'status': 429, 'reason': msg('teams.bot.limited_plain')}
    assert broken == {'ok': False, 'status': 503, 'reason': msg('teams.bot.unavailable', status=503)}


def test_a_post_the_service_took_without_ids_is_still_sent_but_has_no_ref(store: Store):
    # given
    t = Calls(bare=True)

    # when
    answer = bot.post(ctx_of(store, t), message())

    # then
    assert answer == {'ok': True, 'status': 200}


def test_an_update_puts_the_new_card_on_the_activity(store: Store):
    # given
    t = Calls()
    ref = {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}

    # when
    answer = bot.update(ctx_of(store, t), ref, message('Taken by alice'))

    # then
    method, url, headers, body = t.to('/v3/conversations/')[0]
    assert (method, url) == ('PUT', f'{SERVICE}/v3/conversations/{urllib.parse.quote(CONVERSATION, safe=":@;=")}/activities/{ACTIVITY}')
    assert body['id'] == ACTIVITY and texts(body) == [f'Skopax {DOT} test', 'Taken by alice'] and headers['Authorization'] == f'Bearer {TOKEN}'
    assert answer == {'ok': True, 'status': 200}


def test_a_reply_posts_into_the_thread_of_the_post(store: Store):
    # given
    t = Calls()
    ref = {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}

    # when
    answer = bot.reply(ctx_of(store, t), ref, 'Taken by alice')

    # then
    method, url, headers, body = t.to('/v3/conversations/')[0]
    assert (method, url) == ('POST', f'{SERVICE}/v3/conversations/{urllib.parse.quote(CONVERSATION, safe=":@;=")}/activities')
    assert body == {'type': 'message', 'text': 'Taken by alice', 'replyToId': ACTIVITY}
    assert answer == {'ok': True, 'status': 200, 'ref': {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}}


def test_a_reply_to_a_conversation_without_the_thread_mark_adds_it(store: Store):
    # given
    t = Calls()
    ref = {'service': SERVICE, 'conversation': CHANNEL, 'activity': ACTIVITY}

    # when
    bot.reply(ctx_of(store, t), ref, 'x')

    # then
    assert t.to('/v3/conversations/')[0][1] == f'{SERVICE}/v3/conversations/{urllib.parse.quote(CONVERSATION, safe=":@;=")}/activities'


@pytest.mark.parametrize('ref', [{'service': 'https://evil.example.com/teams', 'conversation': CONVERSATION, 'activity': ACTIVITY},
                                 {'service': SERVICE, 'conversation': 'a/../b', 'activity': ACTIVITY},
                                 {'service': SERVICE, 'conversation': CONVERSATION, 'activity': '1 2'},
                                 {'service': SERVICE, 'conversation': CONVERSATION, 'activity': '..'},
                                 {'service': SERVICE, 'conversation': CONVERSATION, 'activity': '.'},
                                 {'service': SERVICE, 'conversation': CONVERSATION}, None, 'x'])
def test_update_and_reply_refuse_a_ref_that_is_not_the_stored_shape_and_send_nothing(store: Store, ref):
    # given
    t = Calls()

    # when
    updated = bot.update(ctx_of(store, t), ref, message())
    replied = bot.reply(ctx_of(store, t), ref, 'x')

    # then
    assert updated['ok'] is False and replied['ok'] is False and updated['retry'] is False
    assert t.calls == []


def test_update_and_reply_report_a_missing_post_as_final(store: Store):
    # given
    t = Calls(later=refused(404))
    ref = {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}

    # when
    updated = bot.update(ctx_of(store, t), ref, message())
    replied = bot.reply(ctx_of(store, t), ref, 'x')

    # then
    assert updated == replied == {'ok': False, 'status': 404, 'retry': False, 'reason': msg('teams.bot.channel_gone')}


def test_the_plugin_exposes_update_and_reply_for_the_follow_up_machinery(store: Store):
    # given
    t = Calls()
    ref = {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}
    hook = runtime_of(store, WebhookTransport(), ('seo', {'webhook': 'https://hooks.example.com/w/seo?sig=SEO', 'tags': 'seo'}))

    # when
    updated = teams.update(ctx_of(store, t), ref, message())
    replied = teams.reply(ctx_of(store, t), ref, 'x')
    webhook = teams.update(hook.context(teams.PLUGIN, hook.instances.get('teams', 'seo'), NOW), ref, message())

    # then
    assert updated['ok'] is True and replied['ok'] is True
    assert webhook['ok'] is False and webhook['retry'] is False


def test_the_test_button_posts_updates_and_replies_and_says_each_step(store: Store):
    # given
    t = Calls()
    runtime = runtime_of(store, t)

    # when
    result = runtime.connection_test(teams.PLUGIN, None, dict(BOT), 5, NOW)

    # then
    assert (result['ok'], result['summary']) == (True, msg('teams.bot.test_ok'))
    assert [(c[0], c[1].rsplit('/v3/', 1)[-1].split('/')[0]) for c in t.to('/v3/')] == [('POST', 'conversations'), ('PUT', 'conversations'), ('POST', 'conversations')]
    assert len(t.tokens()) == 1
    updated = t.to('/v3/')[1][3]
    assert texts(updated) == [msg('routes.test_title'), msg('routes.bot_test_updated')]
    assert t.to('/v3/')[2][3]['text'] == msg('routes.bot_test_reply')


def test_the_test_button_names_the_step_that_failed_and_what_worked_before(store: Store):
    # given
    late = runtime_of(store, Calls(later=refused(403)))
    first = runtime_of(store, Calls(post=refused(404)))

    # when
    updating = late.connection_test(teams.PLUGIN, None, dict(BOT), 5, NOW)
    posting = first.connection_test(teams.PLUGIN, None, dict(BOT), 5, NOW)

    # then
    assert (updating['ok'], updating['summary']) == (False, msg('teams.bot.test_stopped', done=msg('teams.bot.step_post'), reason=msg('teams.bot.not_in_team')))
    assert (posting['ok'], posting['summary']) == (False, msg('teams.bot.channel_gone'))


def test_the_test_button_says_which_step_a_failed_reply_was(store: Store):
    # given
    t = Calls()
    original = t.__call__

    def reply_refused(method, url, headers, data, timeout):
        if method == 'POST' and url.endswith('/activities'):
            raise refused(403)
        return original(method, url, headers, data, timeout)

    # when
    result = runtime_of(store, reply_refused).connection_test(teams.PLUGIN, None, dict(BOT), 5, NOW)

    # then
    assert result['summary'] == msg('teams.bot.test_stopped', done=msg('teams.bot.step_post') + ', ' + msg('teams.bot.step_update'), reason=msg('teams.bot.not_in_team'))


def test_the_test_button_still_needs_a_card_tag_or_key_in_bot_mode(store: Store):
    # given
    runtime = runtime_of(store, Calls())

    # when
    result = runtime.connection_test(teams.PLUGIN, None, {k: v for k, v in BOT.items() if k != 'tags'}, 5, NOW)

    # then
    assert (result['ok'], result['summary']) == (False, msg('integrations.route_empty'))


def test_the_secret_and_the_token_never_reach_a_log_an_answer_or_a_summary(store: Store, caplog):
    # given
    caplog.set_level(logging.DEBUG)
    cases = [Calls(), Calls(post=refused(403)), Calls(token=refused(401)), Calls(post=refused(429, {'Retry-After': '3'})), Calls(later=refused(500))]
    seen = []

    # when
    for t in cases:
        seen.append(bot.post(ctx_of(store, t), message()))
        seen.append(runtime_of(store, t).connection_test(teams.PLUGIN, None, dict(BOT), 5, NOW))

    # then
    blob = json.dumps(seen) + caplog.text
    assert SECRET not in blob and TOKEN not in blob and 'tok-' not in blob


def test_a_bot_route_is_taken_only_when_its_values_are_complete_and_is_known_by_its_channel(store: Store):
    # given
    runtime = runtime_of(store, Calls(), ('ok', BOT), ('bad', {**BOT, 'channel-link': 'https://teams.microsoft.com/l/channel/x'}))
    found = {r.instance: r for r in runtime.routes()}

    # then
    assert set(found) == {'ok'} and found['ok'].link
    other = runtime_of(store, Calls(), ('ok', BOT | {'channel-link': LINK.replace(GROUP, '12345678-1234-1234-1234-123456789012')}))
    assert other.routes()[0].link != found['ok'].link


def test_a_delivered_bot_post_keeps_its_ref_on_the_card_and_a_webhook_post_keeps_none(store: Store):
    # given
    store.save({**state(open_card(KEY, sev='high')), 'initialized': True}, None)
    t = Calls()
    routes = routes_of(store, t, ('bot1', BOT | {'tags': '', 'keys': 'log|checkout-*', 'min-sev': 'warn'}), old=False)
    hook = WebhookTransport()
    plain = routes_of(store, hook, ('seo', {'webhook': 'https://hooks.example.com/w/seo?sig=SEO', 'keys': 'log|checkout-*', 'min-sev': 'warn'}), old=False)

    # when
    sent = routes.push(store.load()['anomalies'], now=NOW)
    card = {'teamsPosts': store.teams_refs(KEY)}
    plain.push(store.load()['anomalies'], now=NOW + 1)
    after = {'teamsPosts': store.anomalies.find_one({'_id': KEY})['teamsPosts']}

    # then
    assert sent == {'teams/bot1': [KEY]}
    posts = card['teamsPosts']
    assert [(p['route'], p['ok'], p['ref']) for p in posts] == [('bot1', True, {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY})]
    assert [p.get('ref') for p in after['teamsPosts']] == [posts[0]['ref'], None]
    assert store.teams_refs(KEY) == [posts[0]]


@pytest.mark.parametrize('ref', [None, {}, {'service': SERVICE}, {'service': SERVICE, 'conversation': 'c', 'activity': 'a', 'extra': 'x'}, {'service': SERVICE, 'conversation': 'c', 'activity': 5},
                                 {'service': SERVICE, 'conversation': 'c' * 600, 'activity': 'a'}, {'service': SERVICE, 'conversation': 'c d', 'activity': 'a'}, 'text'])
def test_the_store_keeps_only_a_ref_of_three_short_strings(store: Store, ref):
    # given
    store.save({**state(open_card(KEY)), 'initialized': True}, None)
    post = {'route': 'bot1', 'plugin': 'teams', 'at': '2026-12-04T10:00:00Z', 'by': 'server'}
    store.teams_claim(KEY, 'bot1', '', post, plugin='teams')

    # when
    marked = store.teams_delivered(KEY, post, ref)

    # then
    assert marked is True
    stored = store.anomaly(KEY)['teamsPosts'][0]
    assert stored['ok'] is True and 'ref' not in stored and store.teams_refs(KEY) == []


def test_the_app_package_has_the_manifest_and_both_icons():
    # when
    data = package.build(APP)

    # then
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ['color.png', 'manifest.json', 'outline.png']
        manifest = json.loads(z.read('manifest.json'))
        sizes = {n: png_size(z.read(n)) for n in ('color.png', 'outline.png')}
    assert sizes == {'color.png': (192, 192), 'outline.png': (32, 32)}
    assert manifest['manifestVersion'] == '1.25' and manifest['$schema'].endswith('/v1.25/MicrosoftTeams.schema.json')
    assert manifest['bots'] == [{'botId': APP, 'scopes': ['team'], 'isNotificationOnly': True}]
    assert manifest['icons'] == {'color': 'color.png', 'outline': 'outline.png'}
    assert manifest['id'] != APP and manifest['id'] == package.build_id(APP) and len(manifest['id']) == 36
    assert len(manifest['name']['short']) <= 30 and len(manifest['name']['full']) <= 100 and len(manifest['description']['short']) <= 80
    assert manifest['developer']['websiteUrl'].startswith('https://') and manifest['developer']['privacyUrl'].startswith('https://') and manifest['developer']['termsOfUseUrl'].startswith('https://')
    assert manifest['accentColor'].startswith('#') and manifest['version'] == '1.0.0'


def test_the_app_package_id_is_stable_for_a_bot_and_differs_between_bots():
    # then
    assert package.build_id(APP) == package.build_id(APP.upper()) != package.build_id(TENANT)
    assert package.build(APP) == package.build(APP)


def test_the_icons_are_real_pngs_with_the_brand_mark_drawn(store: Store):
    # when
    color, outline = brandmark.icon(192, False), brandmark.icon(32, True)

    # then
    assert color[:8] == outline[:8] == b'\x89PNG\r\n\x1a\n'
    assert png_size(color) == (192, 192) and png_size(outline) == (32, 32)
    assert pixels(color) != pixels(brandmark.icon(192, True)) and len(set(pixels(color))) > 2
    assert len(brandmark.mark()) == 3 and pixels(color)[143 * 192 + 96] == (15, 23, 32, 255), 'the two bars are separate shapes, with nothing between their feet'
    assert {p[3] for p in pixels(outline)} >= {0, 255} and {p[:3] for p in pixels(outline) if p[3] == 255} == {(255, 255, 255)}


def test_only_an_admin_downloads_the_app_package_of_a_bot_instance(client, store: Store):
    # given

    made = client.post('/api/admin/plugins/teams/instances', json={'name': 'bot1', 'values': BOT, 'enabled': True}, headers=AUTH)
    hook = client.post('/api/admin/plugins/teams/instances', json={'name': 'seo', 'values': {'webhook': 'https://hooks.example.com/w/seo?sig=SEO', 'tags': 'seo'}, 'enabled': True}, headers=AUTH)

    # when
    anon = client.get('/api/admin/plugins/teams/instances/bot1/downloads/app-package')
    got = client.get('/api/admin/plugins/teams/instances/bot1/downloads/app-package', headers=AUTH)
    webhook = client.get('/api/admin/plugins/teams/instances/seo/downloads/app-package', headers=AUTH)
    missing = client.get('/api/admin/plugins/teams/instances/nope/downloads/app-package', headers=AUTH)

    # then
    assert (made.status_code, hook.status_code) == (201, 201), (made.text, hook.text)
    assert anon.status_code in (401, 403)
    assert got.status_code == 200 and got.headers['content-type'] == 'application/zip' and 'attachment' in got.headers['content-disposition']
    assert got.content == package.build(APP)
    assert SECRET.encode() not in got.content
    assert (webhook.status_code, missing.status_code) == (409, 404)
    assert client.get('/api/admin/plugins/teams/instances/bot1/downloads/nope', headers=AUTH).status_code == 404


def test_a_download_that_is_too_slow_answers_a_timeout_instead_of_hanging(client, monkeypatch):
    # given
    import threading

    release = threading.Event()
    monkeypatch.setattr('skopax.app.HOOK_TIMEOUT_S', 0.05)
    monkeypatch.setattr(package, 'build', lambda app_id: release.wait(5) and b'PK')
    client.post('/api/admin/plugins/teams/instances', json={'name': 'bot1', 'values': BOT, 'enabled': True}, headers=AUTH)

    # when
    slow = client.get('/api/admin/plugins/teams/instances/bot1/downloads/app-package', headers=AUTH)
    busy = client.get('/api/admin/plugins/teams/instances/bot1/downloads/app-package', headers=AUTH)
    release.set()

    # then
    assert slow.status_code == 504 and slow.json()['detail'] == msg('integrations.download_slow')
    assert busy.status_code == 504


def test_each_card_of_a_business_send_keeps_the_ref_of_its_own_post(store: Store):
    # given
    from tests.teams_kit import AT as WHEN, tag

    said = {'text': 'We recommend adding a redirect for shop.example.com/products.', 'by': 'pod', 'at': WHEN}
    one, two = 'log|checkout-service|ERROR|one', 'log|checkout-service|ERROR|two'
    store.save({**state(open_card(one, tags=tag('bizdev'), business=said), open_card(two, tags=tag('bizdev'), business=said)), 'initialized': True}, None)
    numbered = iter(range(1, 9))

    class Numbered(Calls):
        def __call__(self, method, url, headers, data, timeout):
            reply = super().__call__(method, url, headers, data, timeout)
            if method == 'POST' and url.endswith('/v3/conversations'):
                return Reply({'id': f'{CHANNEL}{";messageid="}{next(numbered)}', 'activityId': str(next(numbered))}, {})
            return reply

    routes = routes_of(store, Numbered(), ('bot1', BOT | {'tags': 'bizdev'}), old=False)

    # when
    sent = routes.push(store.load()['anomalies'], routes=routes.runtime.routes(), by='tester', now=NOW)

    # then
    assert sent == {'teams/bot1': [one, two]}
    refs = {k: store.teams_refs(k)[0]['ref'] for k in (one, two)}
    assert {k: store.teams_refs(k)[0]['with'] for k in (one, two)} == {one: [one], two: [two]}
    assert refs[one]['activity'] != refs[two]['activity'] and {r['conversation'].split('=')[1] for r in refs.values()} == {'1', '3'}


@pytest.mark.parametrize('headers', [{}, AUTH], ids=['anonymous', 'signed_in'])
def test_a_ref_never_leaves_the_server_in_a_card_payload(client, store: Store, headers):
    # given
    store.save({**state(open_card(KEY, sev='high')), 'initialized': True}, None)
    routes_of(store, Calls(), ('bot1', BOT | {'tags': '', 'keys': 'log|checkout-*', 'min-sev': 'warn'}), old=False).push(store.load()['anomalies'], now=NOW)
    number = store.anomaly(KEY)['num'] if store.anomaly(KEY).get('num') else None

    # when
    pages = [client.get('/api/state', headers=headers)] + ([client.get(f'/api/cards/{number}', headers=headers)] if number else [])

    # then
    assert store.teams_refs(KEY)[0]['ref']['activity'] == ACTIVITY
    assert all(r.status_code == 200 and 'teamsPosts' in r.text for r in pages[:1])
    assert all(CONVERSATION not in r.text and ACTIVITY not in r.text and '"ref"' not in r.text for r in pages)
    assert 'ref' not in repr(store.anomaly(KEY)) and 'ref' not in repr(store.posted_since(''))


def test_one_post_showing_several_cards_stores_which_cards_it_covers(store: Store):
    # given
    one, two = 'log|checkout-service|ERROR|one', 'log|checkout-service|ERROR|two'
    store.save({**state(open_card(one, sev='high'), open_card(two, sev='high')), 'initialized': True}, None)
    calls = Calls()
    routes = routes_of(store, calls, ('bot1', BOT | {'tags': '', 'keys': 'log|checkout-*', 'min-sev': 'warn'}), old=False)

    # when
    routes.push(store.load()['anomalies'], now=NOW)

    # then
    refs = [store.teams_refs(k)[0] for k in (one, two)]
    assert refs[0]['ref'] == refs[1]['ref'] and all(sorted(r['with']) == sorted([one, two]) for r in refs)


@pytest.mark.parametrize('bad', [None, [], 'x', [1], [''], ['k'] * 51 + ['z'] * 0 + [chr(10)], [chr(10)], ['a' * 600]])
def test_a_covers_list_that_is_not_bounded_and_printable_is_dropped(bad):
    from skopax.store import clean_with

    assert clean_with(bad) is None


def test_a_covers_list_is_deduplicated_and_capped():
    from skopax.store import WITH_MAX, clean_with

    assert clean_with(['a', 'b', 'a']) == ['a', 'b']
    assert clean_with(['k'] * (WITH_MAX + 1)) is None


class Stale(Calls):
    def __init__(self, stale: int, **kw):
        super().__init__(**kw)
        self.stale = stale
        self.issued = 0

    def __call__(self, method, url, headers, data, timeout):
        if 'login.microsoftonline.com' in url:
            self.issued += 1
            super().__call__(method, url, headers, data, timeout)
            return Reply({'token_type': 'Bearer', 'expires_in': 3600, 'access_token': f'tok-{self.issued}'}, {})
        self.calls.append((method, url, dict(headers), None))
        if self.stale > 0:
            self.stale -= 1
            raise refused(401)
        return Reply({'id': CONVERSATION, 'activityId': ACTIVITY}, {})


def test_a_service_401_drops_the_token_and_retries_once_with_a_fresh_one(store: Store):
    # given
    t = Stale(1)

    # when
    answer = bot.post(ctx_of(store, t), message())

    # then
    assert answer['ok'] is True and t.issued == 2
    assert [c[2]['Authorization'] for c in t.to('/v3/conversations')] == ['Bearer tok-1', 'Bearer tok-2']


@pytest.mark.parametrize('call', ['post', 'update', 'reply'])
def test_a_second_service_401_is_final_after_one_retry(store: Store, call):
    # given
    t = Stale(5)
    ref = {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}
    ctx = ctx_of(store, t)

    # when
    answer = {'post': lambda: bot.post(ctx, message()), 'update': lambda: bot.update(ctx, ref, message()), 'reply': lambda: bot.reply(ctx, ref, 'hi')}[call]()

    # then
    assert answer == {'ok': False, 'status': 401, 'retry': False, 'reason': msg('teams.bot.unauthorized')}
    assert len(t.calls) == 4 and t.issued == 2


@pytest.mark.parametrize('error', [Unreachable('down'), TimedOut('slow')])
@pytest.mark.parametrize('call', ['post', 'update', 'reply'])
def test_an_unreachable_service_gives_one_retryable_shape_for_every_call(store: Store, call, error):
    # given
    t = Calls(post=error, later=error)
    ref = {'service': SERVICE, 'conversation': CONVERSATION, 'activity': ACTIVITY}
    ctx = ctx_of(store, t)

    # when
    answer = {'post': lambda: bot.post(ctx, message()), 'update': lambda: bot.update(ctx, ref, message()), 'reply': lambda: bot.reply(ctx, ref, 'hi')}[call]()

    # then
    assert answer == {'ok': False, 'status': 0, 'reason': msg('teams.bot.unreachable')}


def test_the_token_cache_is_keyed_by_plugin_and_instance_and_forgets_a_deleted_instance(store: Store):
    # given
    t = Calls(expires=3600)
    both = runtime_of(store, t, ('bot1', BOT), ('bot2', BOT))
    for name in ('bot1', 'bot2'):
        bot.post(both.context(teams.PLUGIN, both.instances.get('teams', name), NOW), message())
    held = set(bot.TOKENS._held)

    # when
    both.instances.delete('teams', 'bot1', 'tester')
    bot.post(both.context(teams.PLUGIN, both.instances.get('teams', 'bot2'), NOW + 3300), message())

    # then
    assert held == {('teams', 'bot1'), ('teams', 'bot2')} and set(bot.TOKENS._held) == {('teams', 'bot2')}


def test_the_brand_mark_is_three_polygons_with_their_exact_points():
    # when
    found = brandmark.mark()

    # then
    assert found == (
        (((2.6, 21.35), (16.0, 0.6), (22.0, 0.6), (3.8, 22.25)), (60, 200, 240)),
        (((20.2, 22.25), (2.0, 0.6), (8.0, 0.6), (21.4, 21.35)), (60, 200, 240)),
        (((9.92, 10.02), (12.0, 6.79), (14.08, 10.02), (12.0, 12.5)), (179, 238, 252)),
    )


@pytest.mark.parametrize('d', ['M0 0 L1 1 2 2Z', 'M0 0 l1 1 2 2z', 'M0 0 H4 V4Z', 'M0 0 C1 1 2 2 3 3Z', 'M0 0 A1 1 0 0 1 2 2Z', 'M0 0 1 1 2Z', 'M0 0 1 1Z'])
def test_a_path_command_other_than_move_and_implicit_lineto_is_refused(d):
    # when
    def draw():
        return brandmark.shapes(f'<path d="{d}" fill="#3cc8f0"/>')

    # then
    with pytest.raises(ValueError):
        draw()


def test_a_card_beyond_the_shown_rows_of_a_message_gets_no_ref(store: Store):
    # given
    from skopax.routes import MAX_CARDS

    keys = [f'log|checkout-service|ERROR|c{i:02d}' for i in range(MAX_CARDS + 2)]
    store.save({**state(*[open_card(k, sev='high') for k in keys]), 'initialized': True}, None)
    routes = routes_of(store, Calls(), ('bot1', BOT | {'tags': '', 'keys': 'log|checkout-*', 'min-sev': 'warn'}), old=False)

    # when
    routes.push(store.load()['anomalies'], now=NOW)

    # then
    held = [k for k in keys if store.teams_refs(k)]
    assert len(held) == MAX_CARDS and all(k in store.teams_refs(k)[0]['with'] for k in held)
    assert all(store.anomalies.find_one({'_id': k})['teamsPosts'][0]['ok'] is True for k in keys if k not in held)
