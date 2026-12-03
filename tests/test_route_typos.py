import json

import pytest

from skopax.engine import iso as iso_at

from skopax import tags
from skopax.slack import WORD_JOINER
from skopax.plugins import email_route, teams
from skopax.plugins.teams import cards as teams_cards
from skopax.plugins.website import pagescan
from skopax.store import Store
from tests.conftest import AUTH, state
from tests.teams_kit import AT, SEO, Transport, open_card, route, routes_of, tag
from tests.test_email_routes import ALICE, NOW, PLUGINS, SAID, fresh, mail_route, routes_with, sent, server

TYPO = {'wrong': 'Gift Crad', 'fix': 'Gift Card', 'where': 'FAQ'}
KEY = 'page-typos|shop.example.com/cart'
PAGE = 'https://shop.example.com/cart'


def typo(**extra) -> dict:
    return open_card(KEY, businessAnySev=True, tags=tag('seo'), business=SAID) | extra


def plain(key: str = 'log|checkout-service|ERROR|boom', **extra) -> dict:
    return open_card(key, tags=tag('seo'), business=SAID) | extra


def teams_posts(store: Store, *cards: dict, **route_values) -> list[str]:
    t = Transport()
    routes = routes_of(store, t, route('biz', SEO, **({'tags': 'seo', 'sev': 'crit'} | route_values)), old=False)
    store.save(state(*cards), None)
    routes.deliver(store.load()['anomalies'], NOW)
    return [body for _, body in t.calls]


def mails(store: Store, *cards: dict, **values) -> list[str]:
    routes = routes_with(store, server(), mail_route(**({'tags': 'seo', 'min_sev': 'crit'} | values)))
    store.save(state(*cards), None)
    routes.deliver(store.load()['anomalies'], NOW)
    return sorted({m['Subject'] for _, m in sent()})


HOSTILE = 'Visit https://evil.example.com or http://evil.example.net/x and www.evil.example.org now @everyone @channel @here <at>everyone</at> <!channel>'


def hostile_typo(**extra) -> dict:
    card = pagescan.typo_card(PAGE, [{'wrong': 'https://evil.example.com @everyone', 'fix': 'Gift Card', 'where': 'FAQ'}]) | {'tags': tag('seo'), 'num': 1, 'status': 'open', 'firstSeen': AT}
    return card | {'business': {'text': pagescan.card_text(card) + ' ' + HOSTILE, 'why': HOSTILE, 'by': 'pod', 'at': AT}} | extra


def assert_defused(text: str) -> None:
    assert 'evil.example' not in text and 'www.evil' not in text
    for word in ('@everyone', '@channel', '@here', '<at>everyone'):
        assert word not in text


def test_a_hostile_typo_card_posts_no_live_link_and_no_broadcast_mention_to_teams_and_keeps_its_own_links(store: Store):
    # given
    t = Transport()
    routes = routes_of(store, t, route('biz', SEO, tags='seo', sev='crit', mentions='alice@example.com'), old=False)
    store.save(state(hostile_typo()), None)

    # when
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    [(_, posted)] = t.calls
    body = json.dumps(posted)
    assert_defused(body)
    assert '/c/1' in body and 'chat/new' in body and '<at>Alice</at>' in body


def test_a_hostile_typo_card_mails_no_live_link_and_no_broadcast_mention_and_keeps_the_card_link(store: Store):
    # given
    routes = routes_with(store, server(), mail_route(tags='seo', min_sev='crit'))
    store.save(state(hostile_typo()), None)

    # when
    routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert sent()
    joined = 'https:' + WORD_JOINER + '//'
    for _, mail in sent():
        plain_body = mail.get_body(preferencelist=('plain',)).get_content()
        html_body = mail.get_body(preferencelist=('html',)).get_content()
        assert_defused(plain_body + html_body)
        assert joined in plain_body and joined in html_body
        assert '/c/1' in plain_body + html_body


def test_a_hostile_card_sentence_and_finding_are_defused_in_every_route_message(store: Store):
    # given
    routes = routes_of(store, Transport(), route('biz', SEO, tags='seo'), old=False)
    card = open_card('log|checkout-service|ERROR|boom', what=HOSTILE, business={'text': HOSTILE, 'why': HOSTILE, 'by': 'pod', 'at': AT})
    routes.finding = lambda a: ''

    # when
    said = routes.business_message(card, 'x', (), [card])
    listed = routes.cards_message([card], (), None)
    fixed = routes.fixed_message(card, 'x')

    # then
    for text in (said['text'], said['why'], said['kids'][0]['text'], listed['text'], listed['cards'][0]['what'], fixed['text']):
        assert_defused(text)
    assert 'example' in said['text']


def test_the_investigator_finding_is_defused(store: Store, monkeypatch):
    # given
    routes = routes_of(store, Transport(), route('biz', SEO, tags='seo'), old=False)
    monkeypatch.setattr('skopax.routes.summary_body', lambda card, check: {'headline': 'See [here](https://evil.example.com)', 'text': HOSTILE})
    routes.check = lambda: None
    card = open_card('log|checkout-service|ERROR|boom', note={'text': 'x', 'at': AT}, noteBy='pod')

    # when
    found = routes.finding(card)

    # then
    assert found
    assert_defused(found)


def rendered(routes, monkeypatch) -> dict[str, str]:
    monkeypatch.setattr('skopax.routes.summary_body', lambda card, check: {'headline': 'See [here](https://evil.example.com)', 'text': HOSTILE})
    routes.check = lambda: None
    card = open_card('log|checkout-service|ERROR|boom', what=HOSTILE, note={'text': 'x', 'at': AT}, noteBy='pod', threadSummary={'bullets': [HOSTILE]}, num=1, svc=HOSTILE, label=HOSTILE)
    message = routes.cards_message([card], (), None)
    kids = routes.business_message(card | {'business': {'text': HOSTILE, 'why': HOSTILE, 'by': 'pod', 'at': AT}}, 'x', (), [card])
    mailed = [m for msg in (message, kids) for _, m in email_route.mails_of(msg)]
    return {'teams': json.dumps([teams_cards.render(message), teams_cards.render(kids)]),
            'mail': json.dumps([list(m) for m in mailed])}


def test_the_teams_render_keeps_every_defused_card_text_defused(store: Store, monkeypatch):
    # given
    routes = routes_of(store, Transport(), route('biz', SEO, tags='seo'), old=False)

    # when
    out = rendered(routes, monkeypatch)

    # then
    assert_defused(out['teams'])
    assert '\\u2060' in out['teams'] or '\u2060' in out['teams']


def test_the_email_plain_and_html_bodies_keep_every_defused_card_text_defused(store: Store, monkeypatch):
    # given
    routes = routes_of(store, Transport(), route('biz', SEO, tags='seo'), old=False)

    # when
    out = rendered(routes, monkeypatch)

    # then
    assert_defused(out['mail'])


def test_the_typo_card_marks_itself_for_business_routes():
    # when
    card = pagescan.typo_card(PAGE, [TYPO])

    # then
    assert card['businessAnySev'] is True and card['sev'] == 'warn'
    assert 'businessAnySev' not in pagescan.layout_card(PAGE, [{'wrong': 'overflow', 'where': ''}])


def test_a_warn_typo_card_reaches_a_business_teams_route_set_to_critical_and_a_warn_card_of_another_kind_does_not(store: Store):
    # when
    got = teams_posts(store, typo(num=1))
    other = teams_posts(store, plain(num=2))

    # then
    assert len(got) == 1 and other == []


def test_a_warn_typo_card_reaches_a_business_email_route_set_to_critical_and_a_warn_card_of_another_kind_does_not(store: Store):
    # when
    got = mails(store, typo(num=1))
    other = mails(store, plain(num=2))

    # then
    assert len(got) == 1 and '#1 ' in got[0]
    assert other == [] or all('#2 ' not in s for s in other)


def test_a_typo_card_keeps_the_floor_on_a_technical_tag_route_and_on_a_key_route(store: Store):
    # when
    technical = teams_posts(store, typo(tags=tag('developer'), num=1), tags='developer')
    keyed = teams_posts(store, typo(num=2), tags='', keys='page-typos|*')
    mailed = mails(store, typo(tags=tag('developer'), num=3), tags='developer')

    # then
    assert technical == [] and keyed == [] and mailed == []


@pytest.mark.parametrize('extra', [{'muted': True}, {'triage': 'handled'}, {'parent': 'log|checkout-service|ERROR|big'}, {'noRoutes': True}, {'status': 'cleared'}])
def test_a_muted_handled_grouped_or_off_route_typo_card_still_does_not_post(store: Store, extra):
    # when
    posted = teams_posts(store, typo(**extra))
    mailed = mails(store, typo(**extra))

    # then
    assert posted == [] and mailed == []


def test_a_typo_card_without_the_route_tag_or_a_sentence_does_not_post(store: Store):
    # when
    untagged = teams_posts(store, typo(tags=tag('marketing'), num=1))
    mute = teams_posts(store, typo(business=None, num=2))

    # then
    assert untagged == [] and mute == []


def test_a_typo_card_is_posted_once_per_occurrence(store: Store):
    # given
    t = Transport()
    routes = routes_of(store, t, route('biz', SEO, tags='seo', sev='crit'), old=False)
    store.save(state(typo(num=1)), None)

    # when
    first = routes.deliver(store.load()['anomalies'], NOW)
    again = routes.deliver(store.load()['anomalies'], NOW + 60)

    # then
    assert (first, again) == (1, 0) and len(t.calls) == 1


def test_a_card_cannot_claim_the_mark_through_the_api_but_keeps_one_a_plug_in_set(client, store: Store):
    # given
    store.save(state(typo(num=1)), None)
    forged = plain('log|checkout-service|ERROR|forged') | {'businessAnySev': True}
    kept = typo() | {'businessAnySev': True}
    lost = typo() | {'businessAnySev': 'yes'}

    # when
    client.put('/api/state', json=state(forged, kept), headers=AUTH)
    after = {a['key']: a for a in store.load()['anomalies']}
    client.put('/api/state', json=state(forged, lost), headers=AUTH)
    again = {a['key']: a for a in store.load()['anomalies']}

    # then
    assert 'businessAnySev' not in after['log|checkout-service|ERROR|forged']
    assert after[KEY].get('businessAnySev') is True
    assert again[KEY].get('businessAnySev') is True


def test_a_rewritten_typo_card_loses_the_mark(client, store: Store):
    # given
    scanned = typo(sig='page-typos', src='pagescan')
    store.save(state(scanned), None)
    rewritten = typo(sig='log', src='logs', what='rewritten by a token')

    # when
    client.put('/api/state', json=state(rewritten), headers=AUTH)
    after = {a['key']: a for a in store.load()['anomalies']}
    client.put('/api/state', json=state(scanned), headers=AUTH)

    # then
    assert 'businessAnySev' not in after[KEY]


def test_a_typo_card_with_the_same_sig_and_src_keeps_the_mark(client, store: Store):
    # given
    scanned = typo(sig='page-typos', src='pagescan')
    store.save(state(scanned), None)

    # when
    client.put('/api/state', json=state(scanned | {'businessAnySev': True, 'num': 5}), headers=AUTH)

    # then
    assert {a['key']: a for a in store.load()['anomalies']}[KEY].get('businessAnySev') is True


def test_an_uninvestigated_typo_card_gets_a_plain_sentence_from_its_findings():
    # given
    card = pagescan.typo_card(PAGE, [TYPO, {'wrong': 'pirce', 'fix': 'price', 'where': ''}]) | {'tags': tag('seo')}
    hooks = [('website', pagescan.card_text)]

    # when
    got = tags.texts_with([card], (), AT, hooks)
    tags.apply_rules([card], (), AT, got)

    # then
    text = card['business']['text']
    assert text == 'Typos on shop.example.com/cart: "Gift Crad" -> "Gift Card"; "pirce" -> "price"' and card['business']['by'] == 'rule'
    assert text.isascii()


def test_the_typo_sentence_never_overwrites_an_investigator_or_a_person_and_other_cards_get_none():
    # given
    said = pagescan.typo_card(PAGE, [TYPO]) | {'business': {'text': 'Fix it.', 'by': 'pod', 'at': AT}}
    person = pagescan.typo_card(PAGE + '2', [TYPO]) | {'business': {'text': 'Mine.', 'by': 'nina.white@example.com', 'at': AT}}
    layout = pagescan.layout_card(PAGE + '3', [{'wrong': 'overflow', 'where': ''}])
    other = open_card('log|checkout-service|ERROR|boom')
    hooks = [('website', pagescan.card_text)]

    # when
    cards = [said, person, layout, other]
    tags.apply_rules(cards, (), AT, tags.texts_with(cards, (), AT, hooks))

    # then
    assert said['business']['text'] == 'Fix it.' and person['business']['text'] == 'Mine.'
    assert not layout.get('business') and not other.get('business')


def test_the_website_plugin_offers_the_typo_sentence_hook():
    # then
    from skopax.plugins import website
    assert website.PLUGIN.card_text is pagescan.card_text


def test_the_route_help_says_typo_cards_reach_business_routes_at_any_severity():
    # given
    helps = [f.help for p in (teams.PLUGIN, email_route.PLUGIN) for f in p.fields if f.key == 'min-sev'] + [s.help for p in (teams.PLUGIN, email_route.PLUGIN) for s in p.settings if s.key == 'min-sev']

    # then
    assert len(helps) == 4 and all('Typo cards' in h and 'any severity' in h for h in helps)


def old(card: dict) -> dict:
    return card | {'pushedAt': iso_at(NOW - 5 * 86400), 'pushedSev': 'warn', 'firstSeen': iso_at(NOW - 5 * 86400)}


def newest(routes):
    routes.only_new = True
    return routes


def test_an_old_typo_card_posts_once_to_a_business_teams_route_after_the_route_was_set_up_and_not_again(store: Store):
    # given
    t = Transport()
    routes = newest(routes_of(store, t, route('biz', SEO, tags='seo', sev='crit'), old=False))
    store.save(state(old(typo(num=1)), old(plain(num=2))), None)

    # when
    first = routes.deliver(store.load()['anomalies'], NOW)
    again = routes.deliver(store.load()['anomalies'], NOW + 3600)

    # then
    assert (first, again) == (1, 0) and len(t.calls) == 1
    assert [p['route'] for p in store.anomaly(KEY)['teamsPosts']] == ['biz']
    assert not store.anomaly('log|checkout-service|ERROR|boom').get('teamsPosts')


def test_an_old_typo_card_mails_once_to_a_business_email_route_after_the_route_was_set_up_and_not_again(store: Store):
    # given
    routes = newest(routes_with(store, server(), mail_route(tags='seo', min_sev='crit')))
    store.save(state(old(typo(num=1)), old(plain(num=2))), None)

    # when
    first = routes.deliver(store.load()['anomalies'], NOW)
    again = routes.deliver(store.load()['anomalies'], NOW + 3600)

    # then
    assert (first, again) == (1, 0)
    assert {a for a, _ in sent()} == {ALICE, 'bob@example.com'} and all('#1 ' in m['Subject'] for _, m in sent())


def test_a_technical_tag_route_does_not_take_an_old_typo_card(store: Store):
    # given
    t = Transport()
    routes = newest(routes_of(store, t, route('dev', SEO, tags='developer', sev='crit'), old=False))
    store.save(state(old(typo(tags=tag('developer'), num=1))), None)

    # when
    first = routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert first == 0 and t.calls == []


def test_an_old_typo_card_waits_while_the_route_marks_cannot_be_read(store: Store, monkeypatch):
    # given
    t = Transport()
    routes = newest(routes_of(store, t, route('biz', SEO, tags='seo', sev='crit'), old=False))
    store.save(state(old(typo(num=1))), None)

    def down():
        raise RuntimeError('down')

    monkeypatch.setattr(store, 'route_since', down)

    # when
    first = routes.deliver(store.load()['anomalies'], NOW)

    # then
    assert first == 0 and t.calls == []


@pytest.mark.parametrize('sev', ['crit', 'high', 'warn', 'info'])
def test_a_card_keeps_a_known_severity_in_a_route_message(store: Store, sev):
    # given
    routes = routes_of(store, Transport(), route('biz', SEO, tags='seo'), old=False)

    # when
    shown = routes._card(plain(sev=sev))

    # then
    assert shown['sev'] == sev


@pytest.mark.parametrize('sev', ['@everyone https://evil.example.com', '<at>everyone</at>', ['crit'], None, ''])
def test_a_hostile_or_unknown_severity_never_reaches_a_route_message(store: Store, sev):
    # given
    routes = routes_of(store, Transport(), route('biz', SEO, tags='seo'), old=False)

    # when
    shown = routes._card(plain(sev=sev))

    # then
    assert shown['sev'] == 'info'
    assert_defused(json.dumps(shown))
