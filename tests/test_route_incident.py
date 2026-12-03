import smtplib

import pytest
from pymongo.errors import ExecutionTimeout

from skopax import incident, information
from skopax.remote import HttpError
from skopax.plugins import email_route, mail_server
from skopax.routes import Routes
from skopax.slack import WORD_JOINER
from skopax.store import Store
from tests.conftest import state
from tests.mail_kit import CONFIG, faked
from tests.teams_kit import AT, SEO, Transport, open_card, route, routes_of, tag, texts
from tests.test_email_routes import ALICE, BOB, Box, mail_route, routes_with, sent

NOW = 1_794_240_000.0
PROVIDER = 'provider.example.com'
FIRST = {'text': 'From 19:32 some users get errors from the card provider in checkout.', 'kind': 'info', 'by': 'pod', 'at': AT}
SECOND = {'text': 'From 19:33 because of an outage at the card provider some users get errors in wallet pairing.', 'kind': 'info', 'by': 'pod', 'at': AT}
ACTION = {'text': 'We recommend telling support about the card provider outage.', 'by': 'pod', 'at': AT}


@pytest.fixture(autouse=True)
def mail_faked(monkeypatch):
    faked(monkeypatch)
    Box.refuse, Box.down, Box.tried = set(), set(), []
    monkeypatch.setattr(smtplib, 'SMTP', Box)
    email_route.DELIVERED.clear()
    yield
    email_route.DELIVERED.clear()


def card(key: str, svc: str, num: int, said: dict = FIRST, host: str = PROVIDER, sev: str = 'high', investigated: bool = True, **extra) -> dict:
    base = open_card(key, sev, svc=svc, num=num, msg=f'calls to {host} time out', tags=tag('seo'), business=said, firstSeen='2026-11-09T10:00:00Z')
    if investigated:
        base |= {'suspects': [f'{host} answers with 5xx'], 'assessedAt': '2026-11-09T10:05:00Z', 'recommendBy': 'pod'}
    return base | extra


def one(key: str = 'log|checkout-bff|ERROR|provider'):
    return card(key, 'checkout-bff', 755)


def two(key: str = 'log|wallet-api|ERROR|provider', **extra):
    return card(key, 'wallet-api', 484, SECOND, **extra)


def saved(store: Store, *cards: dict) -> None:
    store.save(state(*cards), None)


def add(store: Store, extra: dict) -> dict:
    st = store.load()
    st['anomalies'].append(extra)
    store.save(st, None)
    return extra


def teams_routes(store: Store, transport: Transport, tags_: str = 'seo') -> Routes:
    return routes_of(store, transport, route('seo', SEO, tags=tags_), repeat_days=7)


def told(store: Store, key: str) -> list[dict]:
    return store.anomaly(key).get('teamsPosts') or []


def test_a_second_card_of_the_same_dependency_within_the_hour_is_told_with_the_first_post_and_not_posted(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 1, 'the business team hears the incident once'
    [post] = told(store, second['key'])
    assert (post['route'], post['plugin'], post.get('ok'), post.get('into')) == ('seo', 'teams', True, one()['key'])
    assert len(told(store, one()['key'])) == 1


def test_the_earlier_card_shows_the_card_that_was_told_with_it(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    rows = [r for r in store.activity.find({}) if r.get('kind') == 'routes' and second['key'] in (r.get('keys') or [])]
    [row] = rows
    assert one()['key'] in row['keys'] and '#484' in row['text'] and '#755' in row['text']
    assert 'wallet pairing' in row['text']


def test_a_told_with_card_stays_unposted_after_the_earlier_card_closes_and_when_it_fires_again(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())
    routes.deliver([second], NOW + 9 * 60)
    st = store.load()
    for a in st['anomalies']:
        if a['key'] == one()['key']:
            a.update(status='cleared', clearedAt='2026-11-09T11:00:00Z')
    store.save(st, None)

    # when
    routes.deliver(store.load()['anomalies'], NOW + 3 * 3600)

    # then
    assert len(t.calls) == 1


def test_a_card_told_with_another_gets_no_fixed_post_when_it_closes(store: Store):
    # given
    t = Transport()
    routes = routes_of(store, t, route('seo', SEO, tags='seo'), repeat_days=7, fixed_posts=True)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())
    routes.deliver([second], NOW + 9 * 60)
    st = store.load()
    for a in st['anomalies']:
        if a['key'] == second['key']:
            a.update(status='cleared', clearedAt='2026-11-09T11:00:00Z')
    store.save(st, None)

    # when
    routes.deliver(store.load()['anomalies'], NOW + 3 * 3600)

    # then
    assert len(t.calls) == 1, 'the channel was never told about this card on its own'


def test_cards_that_name_different_dependencies_are_posted_twice(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(host='other.example.net'))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2
    assert 'into' not in told(store, second['key'])[0]


def test_the_same_dependency_after_the_hour_is_posted_on_its_own(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    # when
    routes.deliver([second], NOW + 61 * 60)

    # then
    assert len(t.calls) == 2


@pytest.mark.parametrize('broken', [{'suspects': []}, {'suspects': 'broken'}, {'assessedAt': 'not a time'}, {'suspects': None, 'assessedAt': None}])
def test_a_missing_or_unreadable_investigation_on_both_cards_posts_both(store: Store, broken):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one() | broken)
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(**broken))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_an_investigation_from_an_earlier_firing_does_not_make_a_signal(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one() | {'assessedAt': '2026-11-08T10:05:00Z'})
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(investigated=False))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_a_host_only_in_the_investigation_and_not_in_the_cards_own_errors_is_no_signal(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(msg='calls to the card provider time out'))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_a_card_read_from_planted_text_is_never_told_with_another(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(noteFlagged=True))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_a_critical_card_after_a_calmer_post_is_still_posted_as_urgent(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(sev='crit'))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2
    assert any(line.startswith('\U0001F534') for line in texts(t.calls[1][1])), 'a critical card is never kept from the channel'
    assert 'into' not in told(store, second['key'])[0]


def test_a_critical_card_after_a_critical_post_is_told_with_it(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, card('log|checkout-bff|ERROR|provider', 'checkout-bff', 755, sev='crit'))
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(sev='crit'))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 1


def test_a_technical_tag_route_posts_every_card(store: Store):
    # given
    t = Transport()
    routes = routes_of(store, t, route('tech', SEO, tags='developer'), repeat_days=7)
    first = one() | {'tags': tag('developer'), 'business': None}
    saved(store, first)
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two() | {'tags': tag('developer'), 'business': None})

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_an_earlier_post_that_was_never_delivered_does_not_swallow_the_card(store: Store):
    # given
    t = Transport(fail='hooks')
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())
    t.fail = None

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2
    assert 'into' not in told(store, second['key'])[0]


def test_a_second_card_to_an_email_route_is_told_with_the_first_mail_and_not_mailed(store: Store):
    # given
    routes = routes_with(store, (mail_server.PLUGIN, 'mail', dict(CONFIG)), mail_route(tags='seo'))
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert [to for to, _ in sent()] == [ALICE, BOB]
    [post] = told(store, second['key'])
    assert (post['route'], post['plugin'], post.get('into')) == ('ops', 'email', one()['key'])


def test_the_shared_dependency_is_read_from_the_cards_errors_and_the_investigation():
    # given
    first, second = one(), two()

    # then
    assert incident.shares(first, second) and incident.shares(second, first)
    assert not incident.shares(first, two(host='other.example.net'))
    assert not incident.shares(first, {'key': 'k'})
    assert not incident.shares(first, 'broken')
    assert not incident.shares(two(investigated=False), card('log|x|ERROR|y', 'x', 1, investigated=False))


def test_a_cause_the_investigator_set_names_the_dependency():
    # given
    cause = {'kind': 'recurring', 'what': f'outage at {PROVIDER}', 'firstSeen': '2026-11-09T10:00:00Z'}
    first = card('log|a|ERROR|x', 'a', 1, investigated=False, cause=cause, noteBy='pod', msg=f'calls to {PROVIDER} time out')
    second = card('log|b|ERROR|y', 'b', 2, investigated=False, cause=cause, noteBy='pod')

    # then
    assert incident.shares(first, second)


class FirstFails(Transport):
    def __call__(self, method, url, headers, data, timeout):
        if not self.calls:
            self.calls.append((url, {}))
            raise HttpError(400, url, 'refused')
        return super().__call__(method, url, headers, data, timeout)


def pair(store: Store, t: Transport, **extra) -> int:
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two(**extra))
    routes.deliver([second], NOW + 9 * 60)
    return len(t.calls)


@pytest.mark.parametrize('extra', [
    {'sevSet': {'sev': 'high', 'by': 'bob@example.com', 'at': AT}},
    {'triage': 'progress', 'triagedBy': 'bob@example.com'},
    {'recommendBy': 'alice@example.com'},
    {'firstSeen': '2026-11-09T14:00:00Z', 'assessedAt': '2026-11-09T14:05:00Z'},
    {information.MARK: True},
])
def test_a_hand_made_untrusted_or_far_apart_card_is_not_told_with_another(store: Store, extra):
    # given
    t = Transport()

    # when
    calls = pair(store, t, **extra)

    # then
    assert calls == 2


@pytest.mark.parametrize('name', ['com.example.checkout.OrderService', 'checkout.service.Handler', 'static.checkout.example.com.index.html', 'orders.checkout.js',
                                  'payments.default.svc.cluster.local', 'db.prod.internal', 'api.skopax.example.com'])
def test_class_paths_file_names_internal_names_and_the_installs_own_host_are_not_a_shared_dependency(name):
    # given
    own = incident.own_hosts('https://skopax.example.com')
    first = card('log|a|ERROR|x', 'a', 1, host=name)
    second = card('log|b|ERROR|y', 'b', 2, host=name)

    # then
    assert not incident.shares(first, second, own=own)


def test_a_host_named_by_only_one_investigation_is_no_shared_dependency():
    # given
    first = card('log|a|ERROR|x', 'a', 1)
    second = card('log|b|ERROR|y', 'b', 2, investigated=False)

    # then
    assert not incident.shares(first, second) and not incident.shares(second, first)


def test_a_host_in_the_errors_of_three_open_cards_is_shared_infrastructure_and_folds_nothing(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one(), card('log|payments-service|ERROR|provider', 'payments-service', 9, tags=[], business=None))
    routes.deliver([store.anomaly(one()['key'])], NOW)
    second = add(store, two())

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_an_earlier_post_stamped_in_the_future_never_folds(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW + 7200)
    second = add(store, two())

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_two_cards_due_in_the_same_pass_are_posted_once_and_the_second_is_told_with_the_first(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one(), two())

    # when
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert len(t.calls) == 1
    assert [p.get('into') for p in told(store, two()['key'])] == [one()['key']]
    assert 'into' not in told(store, one()['key'])[0]


def test_when_the_first_post_of_a_same_pass_pair_fails_the_second_card_is_posted(store: Store):
    # given
    t = FirstFails()
    routes = teams_routes(store, t)
    saved(store, one(), two())

    # when
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert len(t.calls) == 2
    assert [p.get('into') for p in told(store, two()['key'])] == [None]
    assert told(store, one()['key']) == []


def test_a_critical_card_in_the_same_pass_is_not_held_back_for_a_calmer_one(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one(), two(sev='crit'))

    # when
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert len(t.calls) == 2


def test_a_told_with_record_does_not_silence_the_card_when_it_fires_again_as_a_new_incident(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())
    routes.deliver([second], NOW + 9 * 60)
    st = store.load()
    for a in st['anomalies']:
        if a['key'] == second['key']:
            a.update(firstSeen=incident_time(NOW + 3 * 3600), assessedAt=incident_time(NOW + 3 * 3600 + 60))
    store.save(st, None)

    # when
    routes.deliver([store.anomaly(second['key'])], NOW + 3 * 3600 + 120)

    # then
    assert len(t.calls) == 2


def incident_time(at: float) -> str:
    from skopax.engine import iso
    return iso(at)


def test_cards_are_posted_when_the_earlier_posts_cannot_be_read(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    def broken(at):
        raise RuntimeError('store down')

    monkeypatch.setattr(store, 'posted_since', broken)

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


@pytest.mark.parametrize('posts', [7, 'broken', {'route': 'seo'}, [None, 'x', 3]])
def test_a_malformed_post_list_on_an_earlier_card_folds_nothing_and_breaks_nothing(store: Store, monkeypatch, posts):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    second = add(store, two())
    monkeypatch.setattr(store, 'posted_since', lambda at: [one() | {'teamsPosts': posts}, 'junk'])

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 1


def test_a_record_that_cannot_be_kept_leaves_the_card_to_be_posted(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())
    real = store.teams_claim

    def claim(key, route, since, post, **rest):
        if post.get('into'):
            raise RuntimeError('store down')
        return real(key, route, since, post, **rest)

    monkeypatch.setattr(store, 'teams_claim', claim)

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_typo_cards_that_reach_business_routes_at_any_severity_are_never_told_with_each_other(store: Store):
    # given
    t = Transport()

    # when
    calls = pair(store, t, **{information.MARK: True})

    # then
    assert calls == 2


def test_a_told_with_record_is_no_post_in_the_history_rows_or_the_notified_line():
    # given
    from skopax import cardposts, history
    posts = [{'route': 'seo', 'plugin': 'teams', 'at': '2026-11-09T16:00:00Z', 'by': 'server', 'ok': True, 'into': 'log|a|ERROR|x'}, 'junk']
    held = one() | {'teamsPosts': posts}

    # when
    rows = history.card_rows(held, [], [], [])
    line = cardposts.notified_line(held, lambda p: p, NOW + 3600)

    # then
    assert [r for r in rows if r.get('kind') == 'teams'] == []
    assert line == ''


def test_the_repeat_window_ignores_a_told_with_record(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    live = routes.routes()
    folded = two() | {'teamsPosts': [{'route': 'seo', 'plugin': 'teams', 'at': incident_time(NOW), 'by': 'server', 'ok': True, 'into': one()['key']}]}
    plain = two() | {'teamsPosts': [{'route': 'seo', 'plugin': 'teams', 'at': incident_time(NOW), 'by': 'server', 'ok': True}]}

    # then
    assert not routes.recent(live, live[0], folded, NOW + 60, 7)
    assert routes.recent(live, live[0], plain, NOW + 60, 7)


def test_suspects_written_through_the_api_are_not_the_investigators(store: Store):
    # given
    saved(store, one())
    assert incident.dependencies(store.anomaly(one()['key'])) == {PROVIDER}

    # when
    store.assess(one()['key'], [f'{PROVIDER} is down'], None, None)

    # then
    held = store.anomaly(one()['key'])
    assert 'recommendBy' not in held and incident.dependencies(held) == set()


def test_a_card_that_rose_to_critical_after_its_post_does_not_hold_back_a_critical_card(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    st = store.load()
    for a in st['anomalies']:
        a['sev'] = 'crit'
    store.save(st, None)
    second = add(store, two(sev='crit'))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2
    assert told(store, one()['key'])[0]['sev'] == 'high'


def test_a_post_record_from_before_the_severity_was_kept_never_holds_back_a_critical_card(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one() | {'teamsPosts': [{'route': 'seo', 'plugin': 'teams', 'at': incident_time(NOW), 'by': 'server', 'ok': True}], 'sev': 'crit'})
    second = add(store, two(sev='crit'))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 1
    assert 'into' not in told(store, second['key'])[0]


def test_a_card_is_posted_when_the_open_cards_naming_its_host_cannot_be_counted(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    def broken(host, limit=10):
        raise RuntimeError('store down')

    monkeypatch.setattr(store, 'open_naming', broken)

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2


def test_the_also_affected_activity_text_keeps_a_hostile_sentence_inert(store: Store):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    hostile = {'text': 'From 19:33 see https://evil.example.com for the card provider outage @everyone', 'kind': 'info', 'by': 'pod', 'at': AT}
    second = add(store, card('log|wallet-api|ERROR|provider', 'wallet-api', 484, hostile))

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    [row] = [r for r in store.activity.find({}) if r.get('kind') == 'routes' and second['key'] in (r.get('keys') or [])]
    assert 'evil.example' not in row['text'] and '@everyone' not in row['text']
    assert WORD_JOINER in row['text'] and '#484' in row['text'] and '#755' in row['text']


def test_a_timed_out_host_count_posts_both_cards(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one())
    routes.deliver(store.load()['anomalies'], NOW)
    second = add(store, two())

    real = store.anomalies.find

    def slow(query=None, *args, **kwargs):
        if '$or' in (query or {}):
            raise ExecutionTimeout('operation exceeded time limit')
        return real(query, *args, **kwargs)

    monkeypatch.setattr(store.anomalies, 'find', slow)

    # when
    routes.deliver([second], NOW + 9 * 60)

    # then
    assert len(t.calls) == 2
    assert 'into' not in told(store, second['key'])[0]


def test_the_host_count_query_is_bounded_in_time_and_asks_only_for_the_naming_fields(store: Store, monkeypatch):
    # given
    saved(store, one())
    seen = []
    real = store.anomalies.find

    def spy(query=None, *args, **kwargs):
        seen.append(kwargs | {'projection': args[0]})
        return real(query, *args, **kwargs)

    monkeypatch.setattr(store.anomalies, 'find', spy)

    # when
    found = store.open_naming(PROVIDER)

    # then
    assert [c['key'] for c in found] == [one()['key']]
    assert seen[0]['max_time_ms'] > 0
    assert set(seen[0]['projection']) - {'_id'} == {'key', 'label', 'sub', 'msg'}


def test_one_pass_asks_for_the_cards_naming_a_host_once_per_host(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one(), two(), two('log|ledger-api|ERROR|provider'), card('log|other-api|ERROR|other', 'other-api', 9, host='other.example.com'),
          card('log|more-api|ERROR|other', 'more-api', 10, host='other.example.com'))
    asked = []
    real = store.open_naming

    def counting(host, limit=10):
        asked.append(host)
        return real(host, limit)

    monkeypatch.setattr(store, 'open_naming', counting)

    # when
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert asked and len(asked) == len(set(asked))


def test_a_timed_out_host_count_is_not_asked_again_in_the_same_pass_and_both_cards_post(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = teams_routes(store, t)
    saved(store, one(), two())
    asked = []

    def slow(host, limit=10):
        asked.append(host)
        raise ExecutionTimeout('operation exceeded time limit')

    monkeypatch.setattr(store, 'open_naming', slow)
    pool: dict = {}

    # when
    first = incident.shares(one(), two(), lambda h: routes.crowd(h, pool), frozenset())
    second = incident.shares(two(), one(), lambda h: routes.crowd(h, pool), frozenset())
    kept = len(asked)
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert (first, second) == (False, False)
    assert kept == 1
    assert len(t.calls) == 2
