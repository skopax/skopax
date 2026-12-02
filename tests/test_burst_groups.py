import copy

import pytest

from skopax import bursts
from skopax.autoassign import open_and_free
from skopax.autosend import Fallback
from skopax.engine import PassResult, apply, burst_text, group_bursts, iso, merge, parse_iso
from skopax.investigator import select
from skopax.store import Store
from tests.conftest import state
from tests.test_autosend import FB_NOW, FIRED, crit, drafted_keys, fired
from tests.test_engine import NOW, ago, item, stored

SERVICES = ('orders-service', 'payments-service', 'listing-service', 'catalog-service', 'search-service', 'media-service', 'users-service')
BASE_MIN = 20


def card(svc: str, minute: float, sev: str = 'crit', cluster: str | None = 'prod-a', label: str = '5xx responses', **extra) -> dict:
    key = f'{label.split()[0]}|{svc}'
    base = stored(key, src='prom', sev=sev, svc=svc, ns='shop', label=label, firstSeen=iso(NOW - (BASE_MIN - minute) * 60), pushedAt=None, pushedSev=None, pushedPeak=None, **extra)
    if cluster:
        base['cluster'] = cluster
    return base


def five(**extra) -> list[dict]:
    return [card(svc, i, **extra) for i, svc in enumerate(SERVICES[:5])]


def st(*cards: dict) -> dict:
    return {'anomalies': list(cards), 'history': [], 'initialized': True}


def parents(s: dict) -> dict:
    return {a['key']: a.get('parent') for a in s['anomalies'] if a.get('parent')}


def test_five_cards_of_three_services_in_ten_minutes_of_one_cluster_become_one_group_under_the_worst_earliest_card():
    # given
    cards = [card('orders-service', 0, sev='high'), card('payments-service', 2), card('listing-service', 4), card('orders-service', 5, label='ERROR pattern'), card('payments-service', 9, label='ERROR pattern')]
    s = st(*cards)

    # when
    lines = group_bursts(s, NOW)

    # then
    head = '5xx|payments-service'
    assert head == s['anomalies'][1]['key']
    assert parents(s) == {a['key']: head for a in cards if a['key'] != head}
    burst = s['anomalies'][1]['burst']
    assert (burst['cluster'], burst['count'], burst['services']) == ('prod-a', 5, ['listing-service', 'orders-service', 'payments-service'])
    assert burst['start'] == cards[0]['firstSeen'] and burst['end'] == cards[4]['firstSeen']
    assert lines[0] == ('burst', head, '') and sorted(k for kind, k, _ in lines if kind == 'grouped') == sorted(a['key'] for a in cards if a['key'] != head)


def test_four_cards_do_not_make_a_burst():
    # given
    s = st(*[card(svc, i) for i, svc in enumerate(SERVICES[:3])], card('orders-service', 3, label='ERROR pattern'))

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and parents(s) == {}


def test_five_cards_of_two_services_do_not_make_a_burst():
    # given
    s = st(*[card('orders-service', i, label=f'ERROR pattern {i}') for i in range(3)], card('payments-service', 3), card('payments-service', 4, label='ERROR pattern'))

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and parents(s) == {}


def test_five_cards_spread_over_fifteen_minutes_do_not_make_a_burst():
    # given
    s = st(*[card(svc, i * 3.75) for i, svc in enumerate(SERVICES[:5])])

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and parents(s) == {}


def test_a_dense_ten_minute_subset_of_a_wider_spread_groups_and_the_stragglers_stay_alone():
    # given
    early, late = card('media-service', -15), card('users-service', 20)
    dense = [card(svc, 5 + i) for i, svc in enumerate(SERVICES[:5])]
    s = st(early, *dense, late)

    # when
    group_bursts(s, NOW)

    # then
    assert set(parents(s)) == {a['key'] for a in dense[1:]}
    assert 'parent' not in early and 'parent' not in late and 'burst' not in early


def test_two_clusters_never_mix_and_each_needs_its_own_burst():
    # given
    a = [card(svc, i, cluster='prod-a') for i, svc in enumerate(SERVICES[:3])]
    b = [card(svc, i, cluster='prod-b', label='ERROR pattern') for i, svc in enumerate(SERVICES[:3])]
    mixed = st(*a, *b)
    both = st(*[card(svc, i, cluster='prod-a') for i, svc in enumerate(SERVICES[:5])], *[card(svc, i, cluster='prod-b', label='ERROR pattern') for i, svc in enumerate(SERVICES[:5])])

    # when
    group_bursts(mixed, NOW)
    group_bursts(both, NOW)

    # then
    assert parents(mixed) == {}
    heads = [x for x in both['anomalies'] if x.get('burst')]
    assert sorted(h['burst']['cluster'] for h in heads) == ['prod-a', 'prod-b']
    assert all(both['anomalies'][i].get('parent') in ('5xx|orders-service', 'ERROR|orders-service') for i in range(10) if both['anomalies'][i].get('parent'))
    assert len(parents(both)) == 8


def test_pod_ordinals_count_as_one_service():
    # given
    twos = st(*[card(f'orders-service-{i}', i) for i in range(4)], card('payments-service', 4))
    threes = st(*[card(f'orders-service-{i}', i) for i in range(3)], card('payments-service', 3), card('listing-service', 4))

    # when
    group_bursts(twos, NOW)
    group_bursts(threes, NOW)

    # then
    assert parents(twos) == {}
    assert len(parents(threes)) == 4
    assert next(a for a in threes['anomalies'] if a.get('burst'))['burst']['services'] == ['listing-service', 'orders-service', 'payments-service']


def test_cards_without_a_cluster_group_on_an_install_with_one_cluster_and_never_with_two():
    # given
    plain = st(*[card(svc, i, cluster=None) for i, svc in enumerate(SERVICES[:5])])
    one = st(*[card(svc, i, cluster=None) for i, svc in enumerate(SERVICES[:4])], card('media-service', 4, cluster='prod-a'))
    two = st(*[card(svc, i, cluster=None) for i, svc in enumerate(SERVICES[:5])], card('media-service', -30, cluster='prod-a'), card('users-service', -30, cluster='prod-b'))
    mapped = st(*[card(svc, i, cluster=None) for i, svc in enumerate(SERVICES[:5])])

    # when
    group_bursts(plain, NOW)
    group_bursts(one, NOW)
    group_bursts(two, NOW)
    group_bursts(mapped, NOW, {'prom': (None, 'prod-a', 'prod-b')})

    # then
    assert len(parents(plain)) == 4 and next(a for a in plain['anomalies'] if a.get('burst'))['burst']['cluster'] is None
    assert len(parents(one)) == 4 and next(a for a in one['anomalies'] if a.get('burst'))['burst']['cluster'] == 'prod-a'
    assert parents(two) == {} and parents(mapped) == {}


def test_a_later_card_within_ten_minutes_of_the_latest_start_joins_the_group_and_a_distant_one_does_not():
    # given
    s = st(*five())
    group_bursts(s, NOW)
    joiner, far = card('media-service', 13), card('users-service', 40)
    s['anomalies'] += [joiner, far]
    head = next(a for a in s['anomalies'] if a.get('burst'))

    # when
    lines = group_bursts(s, NOW + 41 * 60)

    # then
    assert joiner['parent'] == head['key'] and 'parent' not in far
    assert (head['burst']['count'], head['burst']['end']) == (6, joiner['firstSeen'])
    assert 'media-service' in head['burst']['services']
    assert lines == [('grouped', joiner['key'], head['key'])]


def test_a_second_pass_on_the_same_state_changes_nothing():
    # given
    s = st(*five())
    group_bursts(s, NOW)
    after = copy.deepcopy(s)

    # when
    lines = group_bursts(s, NOW + 60)

    # then
    assert lines == [] and s == after


def test_a_state_without_a_burst_is_left_exactly_as_it_was():
    # given
    s = st(card('orders-service', 0), card('payments-service', 3), card('listing-service', 6), card('media-service', 100))
    before = copy.deepcopy(s)

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and s == before


def test_the_first_pass_after_connecting_never_forms_a_burst():
    # given
    s = st(*five())

    # when
    lines = group_bursts(s, NOW, first=True)

    # then
    assert lines == [] and parents(s) == {}


def test_cards_older_than_two_hours_are_not_a_burst_any_more():
    # given
    s = st(*five())

    # when
    lines = group_bursts(s, NOW + 3 * 3600)

    # then
    assert lines == [] and parents(s) == {}


@pytest.mark.parametrize('extra', [
    {'muted': 'known noise'}, {'parent': 'other|host'}, {'triage': 'progress', 'triagedBy': 'alice@example.com'}, {'triage': 'handled'}, {'triage': 'investigating'},
    {'owner': 'alice@example.com'}, {'assigned': {'name': 'Alice', 'at': '2026-10-26T06:00:00Z'}}, {'ticket': 'OPS-123'}, {'sev': 'info'},
    {'slackDraft': {'text': 'x', 'at': FIRED, 'by': 'Claude'}}, {'alreadyActive': {'since': FIRED, 'source': 'prom'}}, {'burstOut': 'SAME'}, {'status': 'cleared'},
])
def test_a_card_a_person_or_the_pipeline_already_holds_is_never_pulled_in(extra: dict):
    # given
    odd = card('media-service', 5, **{k: v for k, v in extra.items() if k not in ('sev', 'status')})
    odd.update({k: v for k, v in extra.items() if k in ('sev', 'status')})
    if odd.get('burstOut') == 'SAME':
        odd['burstOut'] = odd['firstSeen']
    s = st(*five(), odd)

    # when
    group_bursts(s, NOW)

    # then
    assert len(parents(s)) == 4 + (1 if extra.get('parent') else 0)
    assert odd.get('parent') == extra.get('parent')
    assert 'burstIn' not in odd


def test_a_card_posted_to_slack_for_this_occurrence_is_left_alone_and_a_posted_worst_card_may_still_head_the_group():
    # given
    posted = {'at': iso(NOW), 'ts': '1.2', 'channel': 'C1'}
    left = card('media-service', 6, sev='crit', slackPost=posted)
    s = st(*five(), left)
    head_posted = st(card('orders-service', 0, slackPost=posted), *[card(svc, i + 1, sev='high') for i, svc in enumerate(SERVICES[1:5])])

    # when
    group_bursts(s, NOW)
    group_bursts(head_posted, NOW)

    # then
    assert 'parent' not in left and 'burstIn' not in left and len(parents(s)) == 4
    assert head_posted['anomalies'][0].get('burst') and len(parents(head_posted)) == 4 and set(parents(head_posted).values()) == {'5xx|orders-service'}


def test_three_posted_cards_among_five_still_count_the_burst_but_only_the_unposted_join_and_count_and_services_describe_the_same_cards():
    # given
    posted = {'at': iso(NOW), 'ts': '1.2', 'channel': 'C1'}
    cards = [card(svc, i, slackPost=posted if i < 3 else None) for i, svc in enumerate(SERVICES[:5])]
    for c in cards:
        if c['slackPost'] is None:
            del c['slackPost']
    s = st(*cards)

    # when
    group_bursts(s, NOW)

    # then
    head = cards[0]
    assert parents(s) == {cards[3]['key']: head['key'], cards[4]['key']: head['key']}
    assert head['burst']['count'] == 3 and head['burst']['services'] == ['catalog-service', 'orders-service', 'search-service'] and head['burst']['end'] == cards[4]['firstSeen']


def test_a_child_taken_out_of_the_group_by_hand_is_not_pulled_back_in(store: Store):
    # given
    store.save({**state(), 'initialized': True}, None)
    found = [item(f'5xx|{svc}', src='prom', sev='crit', cluster='prod-a', svc=svc, ns='shop') for svc in SERVICES[:5]]
    apply(store, [PassResult('prom', True, 'ok', found)], NOW)
    kids = [a['key'] for a in store.load()['anomalies'] if a.get('parent')]
    other = next(a['key'] for a in store.load()['anomalies'] if a.get('burst'))
    taken, moved = kids[0], kids[1]
    store.anomalies.update_one({'_id': taken}, {'$unset': {'parent': ''}})
    store.group(kids[2], [moved])

    # when
    apply(store, [PassResult('prom', True, 'ok', found)], NOW + 60)
    apply(store, [PassResult('prom', True, 'ok', found + [item('5xx|media-service', src='prom', sev='crit', cluster='prod-a', svc='media-service', ns='shop')])], NOW + 120)

    # then
    saved = {a['key']: a for a in store.load()['anomalies']}
    assert not saved[taken].get('parent') and not saved[taken].get('burstIn') and saved[taken]['burstOut'] == saved[taken]['firstSeen']
    assert saved[moved]['parent'] == kids[2] and not saved[moved].get('burstIn')
    assert saved['5xx|media-service']['parent'] == other


def test_the_siblings_of_a_grouped_host_follow_it_under_the_burst_parent_and_return_to_it_when_it_is_released():
    # given
    cards = five()
    kid = card('orders-service-2', 1, parent=cards[1]['key'], label='ERROR pattern')
    s = st(*cards, kid)

    # when
    group_bursts(s, NOW)
    head = next(a for a in s['anomalies'] if a.get('burst'))
    under = (kid['parent'], kid['burstVia'])
    bursts.release(cards[1], s['anomalies'], head['key'])

    # then
    assert under == (head['key'], cards[1]['key'])
    assert kid['parent'] == cards[1]['key'] and 'burstVia' not in kid
    assert not cards[1].get('parent')


def test_an_investigation_auto_assign_and_the_slack_fallback_skip_the_children_of_a_burst(store: Store):
    # given
    cards = [crit(f'5xx|platform/{svc}', svc=svc, firstSeen=iso(parse_iso(FIRED) + i * 60), cluster='prod-a', src='prom') for i, svc in enumerate(('a-service', 'b-service', 'c-service', 'd-service', 'e-service'))]
    s = {**state(*cards), 'history': [{'t': c['firstSeen'], 'key': c['key'], 'ev': 'new', 'sev': 'crit'} for c in cards], 'initialized': True}
    group_bursts(s, FB_NOW)
    store.save(s, None)
    head = next(a for a in s['anomalies'] if a.get('burst'))['key']

    # when
    picked = [a['key'] for a in select.eligible(store.load(), 'live', [], FB_NOW, 20)]
    free = [a['key'] for a in store.load()['anomalies'] if open_and_free(a)]
    Fallback(store, 15).run_once(FB_NOW)

    # then
    assert picked == [head]
    assert free == [head]
    assert drafted_keys(store) == [head]


def test_a_new_burst_through_apply_groups_in_one_save_and_pushes_only_the_parent(store: Store):
    # given
    store.save({**state(), 'initialized': True}, None)
    found = [item(f'5xx|{svc}', src='prom', sev='crit', cluster='prod-a', svc=svc, ns='shop') for svc in SERVICES[:5]]

    # when
    out = apply(store, [PassResult('prom', True, 'ok', found)], NOW)
    again = apply(store, [PassResult('prom', True, 'ok', found)], NOW + 60)

    # then
    saved = {a['key']: a for a in store.load()['anomalies']}
    heads = [k for k, a in saved.items() if a.get('burst')]
    assert len(heads) == 1 and sum(1 for a in saved.values() if a.get('parent') == heads[0]) == 4
    assert [a['key'] for a in out.push] == heads
    assert again.events == [] and again.push == []


def release_state(total: int = 10, cleared: int = 8, minutes: int = 0) -> tuple[dict, dict]:
    cards = [card(f'{SERVICES[i % 7]}', 0.5 * i, label=f'5xx responses {i}') for i in range(total)]
    for i, c in enumerate(cards):
        c['key'] = f'5xx|{c["svc"]}|{i}'
    s = st(*cards)
    group_bursts(s, NOW)
    head = next(a for a in s['anomalies'] if a.get('burst'))
    return s, head


def clear(s: dict, head: dict, n: int) -> list[dict]:
    kids = [a for a in s['anomalies'] if a.get('parent') == head['key']]
    for a in kids[:n]:
        a['status'] = 'cleared'
        a['clearedAt'] = iso(NOW)
    return kids[n:]


def test_a_child_still_firing_fifteen_minutes_after_most_of_the_group_recovered_is_taken_out_before_the_long_exit_and_gets_a_fresh_event():
    # given
    s, head = release_state()
    left = clear(s, head, 8)[0]
    group_bursts(s, NOW + 10 * 60)
    soon = group_bursts(s, NOW + 24 * 60)

    # when
    later = group_bursts(s, NOW + 25 * 60)
    events, push, _ = merge(s, [{k: v for k, v in left.items() if k not in ('firstSeen', 'status')} | {'now': 1, 'slack': 1, 'short': 'x', 'what': 'x'}], {'prom': True}, NOW + 26 * 60)

    # then
    assert soon == [] and later == [('recovered', left['key'], head['key'])]
    assert not left.get('parent') and not left.get('burstIn') and left['burstOut'] == left['firstSeen']
    assert 'burst' not in head
    assert [e['ev'] for e in events if e['key'] == left['key']] == ['escalated']
    assert [a['key'] for a in push if a['key'] == left['key']] == [left['key']]
    assert select.stamps(s['history'])[left['key']] == iso(NOW + 26 * 60)
    assert group_bursts(s, NOW + 27 * 60) == []
    assert not left.get('parent')


def test_a_released_card_is_not_grouped_again_while_the_same_firing_lasts_but_may_join_a_burst_on_a_new_occurrence():
    # given
    s, head = release_state()
    left = clear(s, head, 8)[0]
    group_bursts(s, NOW + 10 * 60)
    group_bursts(s, NOW + 25 * 60)
    stayed = bursts.free(left)

    # when
    again = group_bursts(s, NOW + 26 * 60)
    left['status'] = 'cleared'
    merge(s, [{k: v for k, v in left.items() if k not in ('firstSeen', 'status')} | {'now': 1, 'slack': 1, 'short': 'x', 'what': 'x'}], {'prom': True}, NOW + 70 * 60)

    # then
    assert again == [] and not stayed and not left.get('parent')
    assert bursts.free(left) and left['firstSeen'] == iso(NOW + 70 * 60)


def test_the_quarter_hour_starts_over_when_new_cards_pull_the_recovered_share_back_under_eighty_percent():
    # given
    s, head = release_state()
    left = clear(s, head, 8)[0]
    group_bursts(s, NOW + 10 * 60)
    for a in s['anomalies']:
        if a.get('status') == 'cleared':
            a['status'] = 'open'
    group_bursts(s, NOW + 12 * 60)

    # when
    lines = group_bursts(s, NOW + 26 * 60)

    # then
    assert lines == [] and left['parent'] == head['key'] and 'recovered' not in head['burst']


def test_when_the_parent_clears_the_earliest_firing_child_becomes_the_parent_and_the_group_follows():
    # given
    s, head = release_state()
    kids = [a for a in s['anomalies'] if a.get('parent') == head['key']]
    head['status'] = 'cleared'
    kids[0]['status'] = 'cleared'

    # when
    lines = group_bursts(s, NOW + 60)

    # then
    lead = kids[1]
    assert lines == [('promoted', lead['key'], head['key'])]
    assert lead['burst']['id'] == kids[2]['burstIn'] and 'burst' not in head and 'parent' not in lead and 'burstIn' not in lead
    assert {a['parent'] for a in kids if a is not lead} == {lead['key']}
    assert lead['pushedAt'] is None
    assert group_bursts(s, NOW + 120) == []


def test_when_the_parent_clears_and_nothing_else_fires_the_group_just_ends():
    # given
    s, head = release_state(total=5)
    for a in s['anomalies']:
        a['status'] = 'cleared'

    # when
    lines = group_bursts(s, NOW + 60)

    # then
    assert lines == [] and 'burst' not in head


def release_through_the_store(store: Store) -> tuple[str, str, list[str]]:
    store.save({**state(), 'initialized': True}, None)
    found = [item(f'5xx|{SERVICES[i % 7]}|{i}', src='prom', sev='crit', cluster='prod-a', svc=SERVICES[i % 7], ns='shop') for i in range(10)]
    apply(store, [PassResult('prom', True, 'ok', found)], NOW)
    saved = store.load()['anomalies']
    head = next(a['key'] for a in saved if a.get('burst'))
    kids = sorted(a['key'] for a in saved if a.get('parent') == head)
    return head, kids[0], found


def test_a_release_is_saved_and_the_next_pass_gives_the_card_a_fresh_event_a_push_and_an_investigator_pick(store: Store):
    # given
    head, left, found = release_through_the_store(store)
    still = [f for f in found if f['key'] in (head, left)]

    # when
    apply(store, [PassResult('prom', True, 'ok', still, ran=('prod-a',))], NOW + 60)
    released = apply(store, [PassResult('prom', True, 'ok', still, ran=('prod-a',))], NOW + 61 * 60)
    fresh = apply(store, [PassResult('prom', True, 'ok', still, ran=('prod-a',))], NOW + 62 * 60)

    # then
    saved = {a['key']: a for a in store.load()['anomalies']}
    assert not saved[left].get('parent') and not saved[left].get('burstIn') and 'burst' not in saved[head] and saved[left]['burstOut'] == saved[left]['firstSeen']
    assert released.push == [] and [(e['key'], e['ev']) for e in fresh.events] == [(left, 'escalated')] and [a['key'] for a in fresh.push] == [left]
    assert left in [a['key'] for a in select.eligible(store.load(), 'live', [], NOW + 62 * 60, 20)]


def test_a_promotion_is_saved_and_the_new_parent_gets_a_fresh_event(store: Store):
    # given
    head, left, found = release_through_the_store(store)
    rest = [f for f in found if f['key'] != head]

    # when
    apply(store, [PassResult('prom', True, 'ok', rest, ran=('prod-a',))], NOW + 60)
    fresh = apply(store, [PassResult('prom', True, 'ok', rest, ran=('prod-a',))], NOW + 120)

    # then
    saved = {a['key']: a for a in store.load()['anomalies']}
    lead = next(k for k, a in saved.items() if a.get('burst'))
    assert lead != head and 'burst' not in saved[head] and not saved[lead].get('parent')
    assert all(a['parent'] == lead for k, a in saved.items() if k not in (head, lead) and a.get('parent'))
    assert sum(1 for a in saved.values() if a.get('parent') == lead) == 8
    assert [(e['key'], e['ev']) for e in fresh.events] == [(lead, 'escalated')]
    assert lead in [a['key'] for a in select.eligible(store.load(), 'live', [], NOW + 120, 20)]


def grouped_five() -> tuple[dict, dict, list[dict]]:
    s = st(*five())
    group_bursts(s, NOW)
    head = next(a for a in s['anomalies'] if a.get('burst'))
    return s, head, [a for a in s['anomalies'] if a.get('parent') == head['key']]


def test_a_child_still_firing_an_hour_after_it_joined_is_released_whatever_the_share_of_the_group():
    # given
    s, head, kids = grouped_five()

    # when
    soon = group_bursts(s, NOW + 59 * 60)
    lines = group_bursts(s, NOW + 61 * 60)

    # then
    assert soon == [] and sorted(lines) == sorted(('long', k['key'], head['key']) for k in kids)
    assert all(not k.get('parent') and k['burstOut'] == k['firstSeen'] and k['pushedAt'] is None for k in kids) and 'burst' not in head


@pytest.mark.parametrize('before, after, why', [('warn', 'high', 'rose'), ('high', 'crit', 'rose'), ('crit', 'crit', None)])
def test_a_child_whose_severity_rises_above_its_own_at_join_or_above_the_parents_is_released(before: str, after: str, why: str | None):
    # given
    head = card('orders-service', 0, sev='crit' if after == 'crit' and before == 'crit' else 'high')
    cards = [head, card('payments-service', 1, sev=before), *[card(svc, i + 2, sev='high' if before != 'crit' else 'crit') for i, svc in enumerate(SERVICES[2:5])]]
    s = st(*cards)
    group_bursts(s, NOW)
    kid = cards[1]
    kid['sev'] = after

    # when
    lines = group_bursts(s, NOW + 60)

    # then
    assert [x for x in lines if x[1] == kid['key']] == ([(why, kid['key'], head['key'])] if why else [])
    assert bool(kid.get('parent')) == (why is None)


def test_a_five_card_group_releases_the_one_child_still_firing_fifteen_minutes_after_the_others_cleared():
    # given
    s, head, kids = grouped_five()
    for k in kids[:3]:
        k['status'] = 'cleared'
    group_bursts(s, NOW + 10 * 60)

    # when
    early = group_bursts(s, NOW + 24 * 60)
    lines = group_bursts(s, NOW + 25 * 60)

    # then
    assert early == [] and lines == [('recovered', kids[3]['key'], head['key'])] and not kids[3].get('parent')


def test_a_steady_trickle_never_becomes_one_long_burst():
    # given
    cards = [card(SERVICES[i % 7], i * 2.5 - 100, label=f'5xx responses {i}') for i in range(40)]
    for i, c in enumerate(cards):
        c['key'] = f'5xx|{c["svc"]}|{i}'
    s = st(*cards)

    # when
    for step in range(4):
        group_bursts(s, NOW + step * 60)

    # then
    heads = [a for a in s['anomalies'] if a.get('burst')]
    assert len(heads) >= 2
    for h in heads:
        assert bursts.epoch(h['burst']['end']) - bursts.epoch(h['burst']['start']) <= bursts.BURST_MAX_SPAN_S
        kids = [a for a in s['anomalies'] if a.get('parent') == h['key']]
        assert max(started(a) for a in kids + [h]) - min(started(a) for a in kids + [h]) <= bursts.BURST_MAX_SPAN_S


def started(a: dict) -> float:
    return parse_iso(a['firstSeen'])


def test_a_late_card_joins_inside_the_thirty_minute_cap_and_not_past_it():
    # given
    s = st(*five())
    group_bursts(s, NOW)
    head = next(a for a in s['anomalies'] if a.get('burst'))
    steps = [card('media-service', 12), card('users-service', 21), card('media-service', 31, label='ERROR pattern'), card('users-service', 37, label='ERROR pattern')]
    s['anomalies'] += steps

    # when
    group_bursts(s, NOW + 40 * 60)

    # then
    assert steps[0]['parent'] == head['key'] and steps[1]['parent'] == head['key'] and not steps[2].get('parent') and not steps[3].get('parent')


def test_a_child_taken_by_a_person_leaves_the_group_and_is_not_grouped_again():
    # given
    s, head, kids = grouped_five()
    kids[0]['triage'] = 'progress'
    kids[0]['triagedBy'] = 'alice@example.com'
    kids[1]['owner'] = 'alice@example.com'
    pushed = kids[0]['pushedAt']

    # when
    lines = group_bursts(s, NOW + 60)
    again = group_bursts(s, NOW + 120)

    # then
    assert sorted(lines) == sorted([('taken', kids[0]['key'], head['key']), ('taken', kids[1]['key'], head['key'])]) and again == []
    assert not kids[0].get('parent') and kids[0]['burstOut'] == kids[0]['firstSeen'] and kids[0]['pushedAt'] == pushed
    assert kids[2]['parent'] == head['key'] and head['burst']['count'] == 3


def test_a_burst_formed_without_a_cluster_keeps_that_and_never_takes_a_joiner_once_a_cluster_exists():
    # given
    s = st(*[card(svc, i, cluster=None) for i, svc in enumerate(SERVICES[:5])])
    group_bursts(s, NOW)
    joiner = card('media-service', 8, cluster='prod-a')
    s['anomalies'].append(joiner)

    # when
    group_bursts(s, NOW + 60)

    # then
    head = next(a for a in s['anomalies'] if a.get('burst'))
    assert head['burst']['cluster'] is None and 'parent' not in joiner


def test_a_burst_head_grouped_under_another_card_makes_its_children_read_as_taken_out(store: Store):
    # given
    store.save({**state(), 'initialized': True}, None)
    found = [item(f'5xx|{svc}', src='prom', sev='crit', cluster='prod-a', svc=svc, ns='shop') for svc in SERVICES[:5]]
    apply(store, [PassResult('prom', True, 'ok', found)], NOW)
    saved = store.load()['anomalies']
    head = next(a['key'] for a in saved if a.get('burst'))
    kids = [a['key'] for a in saved if a.get('parent') == head]
    store.save({**store.load(), 'anomalies': store.load()['anomalies'] + [stored('log|other-service|ERROR|x', src='logs', sev='crit', svc='other-service', pushedAt=iso(NOW), cluster='prod-a')]}, None)
    store.group('log|other-service|ERROR|x', [head])

    # when
    apply(store, [PassResult('prom', True, 'ok', found)], NOW + 60)
    apply(store, [PassResult('prom', True, 'ok', found)], NOW + 120)

    # then
    after = {a['key']: a for a in store.load()['anomalies']}
    assert after[head]['parent'] == 'log|other-service|ERROR|x' and 'burst' not in after[head]
    assert all(after[k]['parent'] == 'log|other-service|ERROR|x' and after[k]['burstOut'] == after[k]['firstSeen'] and not after[k].get('burstIn') for k in kids)


def test_the_activity_line_of_a_burst_names_a_missing_card_without_failing():
    # given
    hosts = {}

    # when
    text = burst_text('burst', 'gone|key', '', hosts)

    # then
    assert 'started failing' in text


def test_a_member_that_stopped_and_fires_again_is_released_as_a_fresh_event_when_it_reopens():
    # given
    s, head, kids = grouped_five()
    kid = kids[0]
    kid['status'] = 'cleared'
    group_bursts(s, NOW + 60)
    kid['status'] = 'open'
    kid['firstSeen'] = iso(NOW + 120)

    # when
    lines = group_bursts(s, NOW + 180)

    # then
    assert lines == [('reopened', kid['key'], head['key'])] and not kid.get('parent') and kid['pushedAt'] is None


def test_a_merge_reopen_leaves_the_group_and_is_a_reopened_event():
    # given
    s, head, kids = grouped_five()
    kid = kids[0]
    kid['status'] = 'cleared'
    kid['clearedAt'] = iso(NOW)

    # when
    events, _, _ = merge(s, [{k: v for k, v in kid.items() if k not in ('firstSeen', 'status')} | {'now': 1, 'slack': 1, 'short': 'x', 'what': 'x'}], {'prom': True}, NOW + 600)
    group_bursts(s, NOW + 600)

    # then
    assert [e['ev'] for e in events if e['key'] == kid['key']] == ['reopened'] and not kid.get('parent') and not kid.get('burstIn')


def test_when_a_group_loses_its_mark_no_cleared_member_stays_parented_to_it():
    # given
    s, head, kids = grouped_five()
    for k in kids:
        k['status'] = 'cleared'

    # when
    group_bursts(s, NOW + 60)

    # then
    assert 'burst' not in head and all(not k.get('parent') and not k.get('burstIn') for k in kids)


def test_a_cleared_parent_with_only_cleared_members_leaves_nothing_parented():
    # given
    s, head, kids = grouped_five()
    head['status'] = 'cleared'
    for k in kids:
        k['status'] = 'cleared'

    # when
    group_bursts(s, NOW + 60)

    # then
    assert 'burst' not in head and all(not k.get('parent') for k in kids)


def test_a_joiner_more_severe_than_the_parent_stays_a_normal_card():
    # given
    s = st(*[card(svc, i, sev='high') for i, svc in enumerate(SERVICES[:5])])
    group_bursts(s, NOW)
    worse, level = card('media-service', 8, sev='crit'), card('users-service', 9, sev='high')
    s['anomalies'] += [worse, level]

    # when
    group_bursts(s, NOW + 60)

    # then
    head = next(a for a in s['anomalies'] if a.get('burst'))
    assert not worse.get('parent') and level['parent'] == head['key']


def test_cards_without_a_namespace_never_make_a_burst():
    # given
    cards = [card(svc, i) for i, svc in enumerate(SERVICES[:6])] + [card('queue-service', 6)]
    for i, a in enumerate(cards):
        a['ns'] = ('-', '', None)[i % 3]
    s = st(*cards)

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and parents(s) == {}


def test_plug_in_cards_never_make_a_burst_even_with_a_namespace():
    # given
    cards = [card(svc, i) for i, svc in enumerate(SERVICES[:6])] + [card('queue-service', 6)]
    for i, a in enumerate(cards):
        a['src'] = ('cf', 'edge', 'varnish', 'mongo', 'pmm', 'qan', 'capacity')[i]
        a['ns'] = 'cloudflare'
    s = st(*cards)

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines == [] and parents(s) == {}


@pytest.mark.parametrize('src', ['prom', 'logs', 'logflow', 'apm', 'alert', 'grafana', 'kube'])
def test_cards_of_every_core_workload_source_can_make_a_burst(src: str):
    # given
    cards = five()
    for a in cards:
        a['src'] = src
    s = st(*cards)

    # when
    lines = group_bursts(s, NOW)

    # then
    assert lines[0][0] == 'burst'
