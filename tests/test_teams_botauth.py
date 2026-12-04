import logging
import threading
import time

import jwt
import pytest

from skopax import botauth
from skopax.botauth import BotAuthError, BotKeys, verify
from skopax.remote import Reply, Unreachable
from tests.teams_inbound_kit import KEY, KID, OTHER, SERVICE, Feed, public, token

APP = '11111111-2222-3333-4444-555555555555'


def reason_of(call) -> str:
    with pytest.raises(BotAuthError) as caught:
        call()
    return caught.value.reason


def keys_of(*entries: dict, clock=time.monotonic) -> tuple[BotKeys, Feed]:
    feed = Feed(*entries)
    return BotKeys(fetch=feed, clock=clock), feed


def test_a_token_from_the_bot_service_for_this_app_is_accepted():
    # given
    keys, _ = keys_of()

    # when
    claims = verify(token(APP), [APP], SERVICE, keys)

    # then
    assert claims['aud'] == APP and claims['iss'] == botauth.ISSUER


def test_the_service_url_may_differ_only_by_a_trailing_slash():
    # given
    keys, _ = keys_of()

    # when
    claims = verify(token(APP, service='https://smba.trafficmanager.net/teams'), [APP], SERVICE, keys)

    # then
    assert claims['aud'] == APP


@pytest.mark.parametrize('bad,reason', [
    (dict(issuer='https://sts.windows.net/aaaa/'), 'issuer'),
    (dict(audience='99999999-2222-3333-4444-555555555555'), 'audience'),
    (dict(exp=int(time.time()) - 3600), 'expired'),
    (dict(nbf=int(time.time()) + 3600), 'not-yet-valid'),
    (dict(service='https://smba.trafficmanager.net/other/'), 'service-url'),
    (dict(service=None), 'service-url'),
    (dict(drop=('exp',)), 'signature'),
    (dict(drop=('nbf',)), 'signature'),
])
def test_a_token_that_breaks_a_rule_is_refused(bad, reason):
    # given
    keys, _ = keys_of()
    args = {'audience': APP} | bad

    # when
    seen = reason_of(lambda: verify(token(**args), [APP], SERVICE, keys))

    # then
    assert seen == reason


def test_a_bad_signature_is_refused():
    # given
    keys, _ = keys_of()

    # when
    seen = reason_of(lambda: verify(token(APP, key=OTHER), [APP], SERVICE, keys))

    # then
    assert seen == 'signature'


def test_alg_none_and_hs256_are_refused_before_any_key_is_used():
    # given
    keys, feed = keys_of()
    unsigned = jwt.encode({'iss': botauth.ISSUER, 'aud': APP, 'exp': int(time.time()) + 600, 'nbf': 1, 'serviceurl': SERVICE}, None, algorithm='none', headers={'kid': KID})

    # when
    none = reason_of(lambda: verify(unsigned, [APP], SERVICE, keys))
    hs = reason_of(lambda: verify(token(APP, algorithm='HS256'), [APP], SERVICE, keys))

    # then
    assert (none, hs) == ('algorithm', 'algorithm')
    assert feed.calls == []


def test_a_token_without_a_key_id_is_refused():
    # given
    keys, _ = keys_of()

    # when
    seen = reason_of(lambda: verify(token(APP, kid=None), [APP], SERVICE, keys))

    # then
    assert seen == 'algorithm'


def test_garbage_is_refused():
    # given
    keys, _ = keys_of()

    # when
    seen = reason_of(lambda: verify('not.a.token', [APP], SERVICE, keys))

    # then
    assert seen == 'malformed'


def test_a_key_that_does_not_list_msteams_is_refused():
    # given
    keys, _ = keys_of(public(KEY, endorsements=('webchat',)))

    # when
    seen = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys))

    # then
    assert seen == 'endorsement'


def test_a_key_with_an_unreadable_endorsement_list_is_refused():
    # given
    entry = {**public(KEY), 'endorsements': 'msteams'}
    keys, _ = keys_of(entry)

    # when
    seen = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys))

    # then
    assert seen == 'endorsement'


def test_a_key_that_lists_no_endorsements_at_all_is_refused():
    # given
    keys, _ = keys_of(public(KEY, endorsements=None))

    # when
    seen = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys))

    # then
    assert seen == 'endorsement'


def test_an_unknown_key_id_is_refused_and_looked_for_again_only_after_the_wait():
    # given
    clock = [1000.0]
    keys, feed = keys_of(clock=lambda: clock[0])
    verify(token(APP), [APP], SERVICE, keys)
    fetched = len(feed.calls)
    stranger = token(APP, kid='kid-unknown')

    # when
    first = reason_of(lambda: verify(stranger, [APP], SERVICE, keys))
    clock[0] += 10
    second = reason_of(lambda: verify(stranger, [APP], SERVICE, keys))
    clock[0] += botauth.UNKNOWN_KID_RETRY_S
    third = reason_of(lambda: verify(stranger, [APP], SERVICE, keys))

    # then
    assert (first, second, third) == ('key', 'key', 'key')
    assert len(feed.calls) == fetched + 2


def test_a_rotated_key_is_picked_up_after_the_wait():
    # given
    clock = [1000.0]
    keys, feed = keys_of(clock=lambda: clock[0])
    verify(token(APP), [APP], SERVICE, keys)
    feed.keys = [public(KEY), public(OTHER, kid='kid-two')]
    clock[0] += botauth.UNKNOWN_KID_RETRY_S + 1

    # when
    claims = verify(token(APP, key=OTHER, kid='kid-two'), [APP], SERVICE, keys)

    # then
    assert claims['aud'] == APP


def test_keys_are_refreshed_by_the_background_before_a_day_is_out_and_a_request_never_waits_for_it():
    # given
    clock = [1000.0]
    keys, feed = keys_of(clock=lambda: clock[0])
    verify(token(APP), [APP], SERVICE, keys)
    once = len(feed.calls)
    clock[0] += botauth.KEYS_TTL_S - 10
    assert keys.refresh() is False
    verify(token(APP), [APP], SERVICE, keys)
    held = len(feed.calls)
    clock[0] += 20

    # when
    refreshed = keys.refresh()
    verify(token(APP), [APP], SERVICE, keys)

    # then
    assert (once, held) == (2, 2) and refreshed is True and len(feed.calls) == 4


def test_the_key_set_must_come_from_the_bot_framework_host_whatever_the_metadata_says():
    # given
    feed = Feed()
    feed.jwks_uri = 'https://evil.example.com/keys'
    keys = BotKeys(fetch=feed)

    # when
    seen = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys))

    # then
    assert seen == 'key'
    assert feed.calls == [botauth.METADATA]


def test_old_keys_are_kept_while_the_fetch_fails_and_dropped_after_two_days():
    # given
    clock = [1000.0]
    keys, feed = keys_of(clock=lambda: clock[0])
    verify(token(APP), [APP], SERVICE, keys)

    def down(url, timeout=None):
        raise OSError('down')

    keys.fetch = down
    clock[0] += botauth.KEYS_TTL_S + 5

    # when
    kept = verify(token(APP), [APP], SERVICE, keys)
    clock[0] += botauth.STALE_MAX_S
    dropped = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys))

    # then
    assert kept['aud'] == APP and dropped == 'key'


def test_several_audiences_pick_the_one_the_token_names():
    # given
    keys, _ = keys_of()
    other = '99999999-2222-3333-4444-555555555555'

    # when
    claims = verify(token(other), [APP, other], SERVICE, keys)

    # then
    assert claims['aud'] == other


def test_no_audience_at_all_is_refused():
    # given
    keys, _ = keys_of()

    # when
    seen = reason_of(lambda: verify(token(APP), [], SERVICE, keys))

    # then
    assert seen == 'audience'


def test_only_public_cloud_hosts_pass_the_service_check():
    # given
    def service_of(text):
        return text.rstrip('/')

    # when
    found = [botauth.public_service(u, service_of) for u in (SERVICE, 'https://smba.infra.gcc.teams.microsoft.com/teams/', 'https://smba.infra.gov.teams.microsoft.us/teams', '', None)]

    # then
    assert found == ['https://smba.trafficmanager.net/teams', None, None, None, None]


def test_bearer_parsing():
    # given / when
    parsed = [botauth.bearer_of(v) for v in ('Bearer abc', 'bearer abc', 'Basic abc', 'Bearer', 'Bearer a b', None, '')]

    # then
    assert parsed == ['abc', 'abc', None, None, None, None, None]


def test_the_keys_are_fetched_through_the_core_transport_and_a_failed_fetch_is_a_refusal():
    # given
    seen = []
    feed = Feed()

    def transport(method, url, headers, data, timeout):
        seen.append((method, url, timeout))
        return Reply(feed(url), {})

    def broken(method, url, headers, data, timeout):
        raise Unreachable('down')

    # when
    found = BotKeys(botauth.fetcher(transport)).key_for(KID)
    with pytest.raises(BotAuthError):
        BotKeys(botauth.fetcher(broken)).key_for(KID)

    # then
    assert found[0] is not None
    assert [(m, u) for m, u, _ in seen] == [('GET', botauth.METADATA), ('GET', 'https://login.botframework.com/v1/.well-known/keys')]
    assert all(t <= 8 for _, _, t in seen)


def test_a_token_a_few_minutes_past_its_time_is_accepted_within_the_documented_skew_and_refused_beyond_it():
    # given
    keys, _ = keys_of()
    soon = int(time.time())

    # when
    inside = verify(token(APP, exp=soon - 240), [APP], SERVICE, keys)
    outside = reason_of(lambda: verify(token(APP, exp=soon - 400), [APP], SERVICE, keys))

    # then
    assert botauth.LEEWAY_S == 300 and inside['aud'] == APP and outside == 'expired'


def test_the_lock_is_not_held_while_the_keys_are_fetched_and_only_one_fetch_runs():
    # given
    import threading
    entered, release = threading.Event(), threading.Event()
    feed = Feed()
    calls = []

    def slow(url, timeout=None):
        calls.append(url)
        entered.set()
        assert release.wait(5)
        return feed(url)

    keys = BotKeys(fetch=slow)
    done = []
    first = threading.Thread(target=lambda: done.append(verify(token(APP), [APP], SERVICE, keys)))
    first.start()
    assert entered.wait(5)

    # when
    free = keys.lock.acquire(timeout=1)
    if free:
        keys.lock.release()
    second = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys))
    release.set()
    first.join(5)

    # then
    assert free is True and second == 'key' and done[0]['aud'] == APP
    assert calls == [botauth.METADATA, 'https://login.botframework.com/v1/.well-known/keys']


def test_a_request_with_a_known_key_never_waits_for_a_refresh():
    # given
    clock = [1000.0]
    keys, feed = keys_of(clock=lambda: clock[0])
    verify(token(APP), [APP], SERVICE, keys)
    fetched = len(feed.calls)
    clock[0] += botauth.KEYS_TTL_S + 5

    # when
    claims = verify(token(APP), [APP], SERVICE, keys)

    # then
    assert claims['aud'] == APP and len(feed.calls) == fetched


def test_the_default_fetch_does_not_follow_redirects():
    # given
    import http.server
    import threading
    from skopax.remote import HttpError

    class Redirecting(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/go':
                self.send_response(302)
                self.send_header('Location', '/final')
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"reached": true}')

        def log_message(self, *args):
            return

    server = http.server.HTTPServer(('127.0.0.1', 0), Redirecting)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    # when
    try:
        with pytest.raises(HttpError) as refused:
            botauth.fetcher()(f'http://127.0.0.1:{server.server_port}/go')
    finally:
        server.shutdown()
        server.server_close()

    # then
    assert refused.value.code == 302 and botauth.FETCH_TIMEOUT_S <= 3


class Stuck(Feed):
    def __init__(self, *keys: dict, fail: Exception | None = None):
        super().__init__(*keys)
        self.entered = threading.Event()
        self.release = threading.Event()
        self.fail = fail

    def __call__(self, url: str, timeout: float | None = None) -> dict:
        self.entered.set()
        assert self.release.wait(10)
        if self.fail is not None:
            raise self.fail
        return super().__call__(url, timeout)


def test_a_cold_fetch_that_hangs_is_cut_at_the_remaining_time_and_is_not_counted_as_a_failure(caplog):
    # given
    feed = Stuck()
    keys = BotKeys(fetch=feed)
    started = time.monotonic()

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.botauth'):
        reason = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 0.5))
    spent = time.monotonic() - started
    feed.release.set()

    # then
    assert reason == 'deadline' and spent < 1.5
    assert keys.failing is False and keys.tried_at is None and caplog.records == []


def test_a_hung_fetch_that_later_ends_in_an_error_counts_as_a_failure_with_the_normal_retry_window(caplog):
    # given
    clock = [1000.0]
    feed = Stuck(fail=Unreachable('slow'))
    keys = BotKeys(fetch=feed, clock=lambda: clock[0])

    # when
    with caplog.at_level(logging.WARNING, logger='skopax.botauth'):
        reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 0.5))
        feed.release.set()
        for _ in range(100):
            if not keys.loading:
                break
            time.sleep(0.05)

    # then
    assert keys.failing is True and keys.tried_at == 1000.0 and len(caplog.records) == 1


def test_after_an_abort_no_new_fetch_starts_for_a_short_while_whoever_asks():
    # given
    clock = [1000.0]
    feed = Stuck()
    keys = BotKeys(fetch=feed, clock=lambda: clock[0])
    reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 0.5))
    feed.release.set()
    for _ in range(100):
        if not keys.loading:
            break
        time.sleep(0.05)
    keys.loaded_at = None
    keys.keys = {}
    keys.tried_at = None
    fetched = len(feed.calls)

    # when
    clock[0] += botauth.ABORT_COOLDOWN_S - 1
    held = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 2.0))
    during = len(feed.calls)
    clock[0] += 2
    claims = verify(token(APP), [APP], SERVICE, keys, 2.0)

    # then
    assert held == 'key' and during == fetched and claims['aud'] == APP and len(feed.calls) == fetched + 2


def test_a_hung_fetch_that_later_succeeds_warms_the_keys_for_the_next_request():
    # given
    feed = Stuck()
    keys = BotKeys(fetch=feed)
    reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 0.5))

    # when
    feed.release.set()
    for _ in range(100):
        if keys.loaded_at is not None:
            break
        time.sleep(0.05)
    claims = verify(token(APP), [APP], SERVICE, keys, 0.3)

    # then
    assert claims['aud'] == APP and keys.failing is False


def test_the_first_cold_fetch_is_cut_at_the_remaining_time_and_none_is_started_without_any():
    # given
    feed = Feed()
    keys = BotKeys(fetch=feed)

    # when
    nothing = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 0.1))
    claims = verify(token(APP), [APP], SERVICE, keys, 2.0)

    # then
    assert nothing == 'key' and feed.timeouts and all(t is not None and t <= 2.0 for t in feed.timeouts) and claims['aud'] == APP


def test_a_real_failure_inside_the_budget_still_counts():
    # given
    feed = Stuck(fail=Unreachable('down'))
    feed.release.set()
    keys = BotKeys(fetch=feed)

    # when
    reason = reason_of(lambda: verify(token(APP), [APP], SERVICE, keys, 2.0))

    # then
    assert reason == 'key' and keys.failing is True and keys.tried_at is not None
