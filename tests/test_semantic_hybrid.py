import dataclasses
import datetime as dt
import json
import re
import time

import numpy as np
import pytest

from skopax.contract import Knowledge
from skopax.investigator import similar
from skopax.semantic import hybrid, uishape
from skopax.semantic import search as sr
from skopax.semantic.search import SearchContext
from tests.fake_embedder import embed_text
from tests.test_semantic_search import KEY, QUERY, SVC, Box, add_card, add_closed, add_run, conf, refs
from tests.test_semantic_brief import Stub, block, run_hit
from tests.test_semantic_search import blended
from tests.test_semantic_tool import toolbox

UI = SearchContext.ui('viewer')
FORBIDDEN = {'guard', 'held', 'vec', 'screenshots', 'secrets'}


@pytest.fixture
def box(store) -> Box:
    b = Box(store)
    b.s = conf(search_hybrid=True)
    return b


def put_run(box, run_id, cosine=None, text='nothing alike', **extra):
    add_run(box.store, run_id, **extra)
    if cosine is not None:
        box.put('run', run_id, svc=SVC, trigger='review', vec=blended(np.array(embed_text(text)), cosine))


def test_rrf_merges_two_lists_with_k_sixty():
    # given
    meaning = [('run', 'a'), ('run', 'b'), ('run', 'c')]
    words = [('run', 'c'), ('run', 'b'), ('run', 'd')]

    # when
    fused = hybrid.fuse(meaning, words)

    # then
    assert hybrid.K == 60
    assert fused[('run', 'a')] == pytest.approx(1 / 61)
    assert fused[('run', 'b')] == pytest.approx(1 / 62 + 1 / 62)
    assert fused[('run', 'c')] == pytest.approx(1 / 63 + 1 / 61)
    assert fused[('run', 'd')] == pytest.approx(1 / 63)
    assert sorted(fused, key=lambda k: -fused[k]) == [('run', 'c'), ('run', 'b'), ('run', 'a'), ('run', 'd')]


def test_ties_are_ordered_by_recency_then_by_id():
    # given
    scored = {('run', 'a'): 0.5, ('run', 'b'): 0.5, ('run', 'c'): 0.5, ('run', 'd'): 0.9}
    when = {('run', 'a'): '2026-11-01', ('run', 'b'): '2026-11-03', ('run', 'c'): '2026-11-03', ('run', 'd'): '2026-10-01'}

    # when
    order = hybrid.ordered(scored, when)

    # then
    assert order == [('run', 'd'), ('run', 'b'), ('run', 'c'), ('run', 'a')]


@pytest.mark.parametrize('query, exact', [
    ('why #42 failed', ['#42']),
    ('error E1042 on login', ['E1042']),
    ('got 503 from upstream', ['503']),
    ('see OPS-123 please', ['OPS-123']),
    ('upgrade to 2.14.0 broke it', ['2.14.0']),
    ('Checkout-Service is slow', ['Checkout-Service']),
    ('shop-api-2 is slow', ['shop-api-2']),
    ('retry_count_v2 grew', ['retry_count_v2']),
    ('node.js crashed', ['node.js']),
    ('edit config.yaml now', ['config.yaml']),
    ('OPS-12 and OPS-123', ['OPS-12', 'OPS-123']),
    ('#4 then #42', ['#4', '#42']),
    ('E1042 and E10420', ['E1042', 'E10420']),
    ('503 and 5030', ['503']),
    ('checkout-service is slow', []),
    ('well-known, built-in, re-run, e-mail, e.g. and i.e. things', []),
    ('db.internal.example.com timeout', ['db.internal.example.com']),
    ('"retry storm" again', ['retry storm']),
    ('why is checkout slow', []),
    ('100 users in 3.5 seconds', []),
])
def test_exact_looking_tokens_are_found(query, exact):
    # then
    assert hybrid.exact_tokens(query) == exact


def test_an_exact_token_matches_only_as_a_whole_token_and_ignoring_case():
    # given
    token = hybrid.matcher('OPS-123')

    # then
    assert token.search('see ops-123 for details')
    assert not token.search('OPS-1234')
    assert not token.search('XOPS-123')
    assert not token.search('OPS-123-b')
    assert hybrid.matcher('#42').search('card #42 closed') and not hybrid.matcher('#42').search('card #420')


def test_terms_are_bounded_unique_lowercase_and_skip_filler_words():
    # given
    query = 'The Checkout checkout pool ' + ' '.join(f'word{n}' for n in range(30))

    # when
    terms = hybrid.terms_of(query)

    # then
    assert terms[:2] == ['checkout', 'pool'] and len(terms) == hybrid.TERMS_MAX
    assert 'the' not in terms


def test_the_word_pattern_escapes_everything_and_is_bounded():
    # given
    nasty = '(.*+?[]{}|^$\\ ' * 40

    # when
    pattern = hybrid.pattern_of(hybrid.terms_of(nasty), hybrid.exact_tokens(nasty))

    # then
    assert len(pattern) <= hybrid.PATTERN_MAX
    re.compile(pattern)


def test_relevance_counts_terms_and_weights_exact_tokens_and_titles():
    # given
    terms = ['checkout', 'slow']
    exact = ['OPS-123']

    # when
    body_only = hybrid.relevance(terms, exact, '', 'checkout is slow')
    in_title = hybrid.relevance(terms, exact, 'checkout', 'is slow')
    with_exact = hybrid.relevance(terms, exact, '', 'checkout OPS-123')
    one_term = hybrid.relevance(terms, exact, '', 'checkout')

    # then
    assert in_title > body_only > one_term
    assert with_exact > in_title
    assert hybrid.relevance(terms, exact, '', 'nothing here') == 0


def test_an_exact_token_ranks_first_even_when_its_meaning_score_is_lower(box, store):
    # given
    put_run(box, 'by-meaning', 0.95, text=QUERY, started='2026-11-25T10:00:00Z')
    put_run(box, 'by-token', 0.40, text=QUERY, started='2026-11-10T10:00:00Z', recap='Cause traced to OPS-123 in the pool')

    # when
    result = box.run(UI, text=QUERY + ' OPS-123', kinds=['run'])

    # then
    assert refs(result)[0] == 'by-token'
    assert dict((h.ref, h.why) for h in result.items)['by-token'] == ('words',)


def test_an_error_code_in_a_card_ranks_first(box, store):
    # given
    near = add_closed(store, key='cpu|shop/a|1', first='2026-11-25T09:00:00Z', label='retry storm')
    exact = add_closed(store, key='cpu|shop/b|2', first='2026-11-10T09:00:00Z', label='E1042 on login')
    box.put('card', near, svc=SVC, vec=embed_text('retry storm E1042'))

    # when
    result = box.run(UI, text='retry storm E1042', kinds=['card'])

    # then
    assert refs(result)[0] == exact


def test_both_lists_mark_an_item_found_both_ways(box, store):
    # given
    put_run(box, 'both', 0.95, text=QUERY, recap='The pool was exhausted by a retry storm.')
    put_run(box, 'meaning-only', 0.93, text=QUERY, recap='Something else entirely', ask={'text': 'unrelated'})

    # when
    result = box.run(UI, text=QUERY, kinds=['run'])

    # then
    why = {h.ref: h.why for h in result.items}
    assert why == {'both': ('meaning', 'words'), 'meaning-only': ('meaning',)}
    assert refs(result)[0] == 'both'


def test_equal_fused_scores_put_the_newer_item_first(box, store):
    # given
    put_run(box, 'older', None, recap='checkout pool exhausted', started='2026-11-01T10:00:00Z', ask={'text': 'x'})
    put_run(box, 'newer', None, recap='checkout pool exhausted', started='2026-11-20T10:00:00Z', ask={'text': 'x'})

    # when
    result = box.run(UI, text='checkout pool exhausted', kinds=['run'])

    # then
    assert refs(result) == ['newer', 'older']


def test_the_meaning_floor_still_applies_to_the_meaning_list(box, store):
    # given
    put_run(box, 'strong', 0.86, text=QUERY, ask={'text': 'zzz'}, recap='zzz')
    put_run(box, 'weak', 0.50, text=QUERY, ask={'text': 'zzz'}, recap='zzz')

    # when
    result = box.run(UI, text=QUERY, kinds=['run'])

    # then
    assert refs(result) == ['strong']


def test_a_word_hit_below_the_floor_is_kept_for_its_words(box, store):
    # given
    put_run(box, 'weak-but-worded', 0.50, text=QUERY, recap='checkout pool exhausted by retry storm')

    # when
    result = box.run(UI, text=QUERY, kinds=['run'])

    # then
    assert refs(result) == ['weak-but-worded']
    assert result.items[0].why == ('words',) and result.items[0].score is None


def test_hybrid_off_gives_the_old_meaning_order_and_no_word_hits(store):
    # given
    off = Box(store)
    off.s = conf(search_hybrid=False)
    put_run(off, 'by-meaning', 0.95, text=QUERY, started='2026-11-25T10:00:00Z')
    put_run(off, 'by-token', 0.40, text=QUERY, started='2026-11-10T10:00:00Z', recap='OPS-123 checkout pool exhausted retry storm')

    # when
    result = off.run(UI, text=QUERY + ' OPS-123', kinds=['run'])

    # then
    assert refs(result) == ['by-meaning']
    assert result.items[0].why == () and result.items[0].fused is None


def test_the_fallback_is_ranked_by_relevance_before_date(box, store):
    # given
    put_run(box, 'newest-partial', None, started='2026-11-25T10:00:00Z', ask={'text': 'a'}, recap='the checkout was slow')
    put_run(box, 'older-full', None, started='2026-11-10T10:00:00Z', ask={'text': 'a'}, recap='checkout pool exhausted by a retry storm')
    put_run(box, 'oldest-title', None, started='2026-11-01T10:00:00Z', ask={'text': 'checkout pool exhausted retry storm'}, recap='b')
    box.on = False

    # when
    result = box.run(UI, text='checkout pool exhausted retry storm', kinds=['run'])

    # then
    assert refs(result) == ['oldest-title', 'older-full']
    assert result.semantic is False


def test_the_fallback_keeps_newest_first_when_hybrid_is_off(store):
    # given
    off = Box(store)
    off.s = conf(search_hybrid=False)
    put_run(off, 'new', None, started='2026-11-25T10:00:00Z', ask={'text': 'a'}, recap='the checkout slow today')
    put_run(off, 'old', None, started='2026-11-10T10:00:00Z', ask={'text': 'checkout slow'}, recap='checkout slow')
    off.on = False

    # when
    result = off.run(UI, text='checkout slow', kinds=['run'])

    # then
    assert refs(result) == ['new', 'old']


def test_the_fallback_finds_a_card_by_its_number_and_ranks_labels(box, store):
    # given
    first = add_closed(store, key='cpu|shop/a|1', first='2026-11-10T09:00:00Z', label='checkout cpu', num=42)
    add_closed(store, key='cpu|shop/b|2', first='2026-11-20T09:00:00Z', label='unrelated', num=43)
    box.on = False

    # when
    result = box.run(UI, text='#42', kinds=['card'])

    # then
    assert refs(result) == [first]


@pytest.mark.parametrize('query', ['(.*+?[', '\\', 'a' * 5000, ' '.join(['pool'] * 500), '"' * 50, '$where ' * 40])
def test_hostile_queries_are_safe_and_bounded(box, store, query):
    # given
    put_run(box, 'ok', 0.9, text=QUERY, recap='checkout pool')
    seen_queries: list = []
    real = store.investigations.find

    def spy(match, *a, **k):
        seen_queries.append(json.dumps(match, default=str))
        return real(match, *a, **k)

    store.investigations.find = spy
    box.on = False

    # when
    result = box.run(UI, text=query, kinds=['run'])

    # then
    assert result.semantic is False
    assert all(len(q) < 3000 for q in seen_queries)


def test_hidden_runs_and_secret_fields_never_come_through_the_word_list(box, store):
    # given
    put_run(box, 'ok', None, recap='checkout needle')
    for outcome in ('held', 'releasing', 'dropped', 'discarded'):
        put_run(box, f'hidden-{outcome}', None, outcome=outcome, recap='checkout needle', guard={'reason': 'secret', 'category': 'x'}, held={'text': 'draft'}, screenshots=['s1'])
    put_run(box, 'chat', None, trigger='chat', recap='checkout needle')
    put_run(box, 'no-trigger', None, trigger=None, recap='checkout needle')
    add_run(store, 'vec-too', recap='checkout needle')
    box.put('run', 'vec-too', svc=SVC, trigger='review')

    # when
    found = [box.run(ctx, text='checkout needle', kinds=['run'], limit=20) for ctx in (UI, SearchContext.ui('anonymous'), SearchContext.card_run())]

    # then
    for result in found:
        assert sorted(refs(result)) == ['ok', 'vec-too']
        assert not {k for h in result.items for k in h.row} & FORBIDDEN


@pytest.mark.parametrize('role', ['admin', 'viewer', 'anonymous'])
def test_word_hits_have_the_same_rows_as_the_old_word_fallback(store, role):
    # given
    old = Box(store)
    old.s = conf(search_hybrid=False)
    put_run(old, 'ok', None, recap='checkout pool exhausted', ask={'text': 'mail alice@example.com about checkout'})
    new = Box(store)
    new.s = conf(search_hybrid=True)
    add_closed(store, label='checkout cpu')
    old.on = False

    # when
    before = old.run(SearchContext.ui(role), text='checkout', kinds=['run', 'card'], limit=20)
    new.fake.down = None
    after = new.run(SearchContext.ui(role), text='checkout', kinds=['run', 'card'], limit=20)

    # then
    assert {h.ref: h.row for h in before.items} == {h.ref: h.row for h in after.items}


def test_anonymous_readers_still_get_no_pages_or_templates_in_the_word_list(box):
    # given
    box.items = [('shop', '', Knowledge('pool', 'Pool notes', 'checkout pool sizing', slack=True))]
    box.put('knowledge', 'shop:pool', 'checkout pool sizing', plugin='shop', slack=True)

    # when
    anonymous = box.run(SearchContext.ui('anonymous'), text='checkout pool sizing', limit=20)
    viewer = box.run(UI, text='checkout pool sizing', limit=20)

    # then
    assert anonymous.items == []
    assert [h.kind for h in viewer.items] == ['knowledge']


def test_a_service_filter_applies_to_word_hits(box, store):
    # given
    put_run(box, 'mine', None, recap='checkout needle')
    put_run(box, 'theirs', None, recap='checkout needle', keys=['cpu|shop/other-service|x'])

    # when
    result = box.run(UI, text='checkout needle', kinds=['run'], service=SVC)

    # then
    assert refs(result) == ['mine']


def test_open_cards_and_deploys_are_found_by_their_words(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    add_card(store, what='pool exhausted by retry storm')
    store.add_deploys([{'ns': 'shop', 'svc': 'billing-api', 'toImage': 'reg/billing-api:2.14.0', 'fromImage': 'reg/billing-api:2.13.0', 'at': '2026-11-20T08:00:00Z', 'tickets': ['OPS-123']}])

    # when
    cards = box.run(UI, text='pool exhausted retry storm', kinds=['card', 'open'])
    deploys = box.run(UI, text='OPS-123', kinds=['change'])

    # then
    assert [h.kind for h in cards.items] == ['open']
    assert [h.kind for h in deploys.items] == ['change']
    assert deploys.items[0].row['svc'] == 'billing-api'


def test_the_query_is_still_masked_before_it_reaches_the_embedder(box, store):
    # given
    put_run(box, 'ok', 0.9, text=QUERY)

    # when
    box.run(UI, text='checkout alice@example.com', kinds=['run'])

    # then
    assert all('alice@example.com' not in t for t in box.fake.texts)


def test_the_setting_is_read_at_each_search(box, store):
    # given
    put_run(box, 'by-token', 0.40, text=QUERY, recap='OPS-123 checkout pool exhausted retry storm')
    box.s = dataclasses.replace(box.s, search_hybrid=False)

    # when
    off = box.run(UI, text=QUERY + ' OPS-123', kinds=['run'])
    box.s = dataclasses.replace(box.s, search_hybrid=True)
    on = box.run(UI, text=QUERY + ' OPS-123', kinds=['run'])

    # then
    assert refs(off) == [] and refs(on) == ['by-token']


def test_find_similar_uses_the_hybrid_order_and_names_why(box, store):
    # given
    put_run(box, 'by-meaning', 0.95, text=QUERY, started='2026-11-25T10:00:00Z', recap='plain')
    put_run(box, 'by-token', 0.40, text=QUERY, started='2026-11-10T10:00:00Z', recap='Cause traced to OPS-123 in the pool')
    b = toolbox(box)

    # when
    out, err = b.call('find_similar', {'text': QUERY + ' OPS-123', 'kinds': ['incidents']})

    # then
    rows = json.loads(out)
    assert [r['id'] for r in rows] == ['by-token', 'by-meaning']
    assert [r['why'] for r in rows] == [['words'], ['meaning']]
    assert 'score' in rows[0] and rows[0]['score'] is None


def test_find_similar_rows_keep_the_old_shape_when_hybrid_is_off(store):
    # given
    off = Box(store)
    off.s = conf(search_hybrid=False)
    put_run(off, 'only', 0.95, text=QUERY)

    # when
    out, err = toolbox(off).call('find_similar', {'text': QUERY, 'kinds': ['incidents']})

    # then
    assert [set(r) for r in json.loads(out)] == [{'kind', 'id', 'at', 'cards', 'question', 'answer', 'score'}]


def test_the_brief_block_uses_the_hybrid_order(box, store):
    # given
    card = {'key': KEY, 'what': 'OPS-123 pool exhausted', 'label': 'db errors', 'svc': SVC, 'firstSeen': '2026-11-27T09:00:00Z'}
    put_run(box, 'by-meaning', 0.95, text=similar.query_of(card), started='2026-11-25T10:00:00Z', recap='plain meaning match', ask={'text': 'plain meaning'})
    put_run(box, 'by-token', 0.40, text=similar.query_of(card), started='2026-11-10T10:00:00Z', recap='Cause traced to OPS-123', ask={'text': 'token match'})

    # when
    out = similar.brief_block(toolbox(box), [card])

    # then
    assert out.index('token match') < out.index('plain meaning')


def test_a_word_only_hit_is_kept_in_the_brief_and_ordered_by_its_fused_score(store):
    # given
    hits = [dataclasses.replace(run_hit('low', None), why=('words',), fused=0.02), dataclasses.replace(run_hit('high', 0.8, answer='the high answer'), why=('meaning',), fused=0.09)]

    # when
    out = block(store, Stub(hits))

    # then
    assert out.index('the high answer') < out.index('The pool was exhausted')


def test_ui_items_say_which_way_they_matched():
    # given
    row = {'id': 'r1', 'ask': {'text': 'why slow'}, 'startedAt': '2026-11-20T10:00:00Z'}
    words = sr.Hit('run', 'r1', None, row, ('words',), 0.03)
    both = sr.Hit('run', 'r1', 0.9, row, ('meaning', 'words'), 0.03)
    old = sr.Hit('run', 'r1', 0.9, row)

    # then
    assert uishape.item_of(words, True)['match'] == 'words' and uishape.item_of(words, True)['why'] == ['words']
    assert uishape.item_of(both, True)['match'] == 'meaning' and uishape.item_of(both, True)['why'] == ['meaning', 'words']
    assert 'why' not in uishape.item_of(old, True)


def test_exact_tokens_match_whole_tokens_only():
    # then
    assert not hybrid.matcher('503').search('error 5030 seen') and hybrid.matcher('503').search('error 503 seen')
    assert not hybrid.matcher('OPS-12').search('see OPS-123') and not hybrid.matcher('#4').search('card #42')
    assert not hybrid.matcher('E1042').search('code E10420')


def test_turkish_capitals_fold_to_plain_letters():
    # given
    upper = chr(0x130) + 'stanbul'

    # then
    assert hybrid.fold(upper) == 'istanbul' and hybrid.terms_of(upper + ' ' + chr(0x131) + 'zmir') == ['istanbul', 'izmir']
    assert hybrid.relevance(['istanbul'], [], '', 'the ' + upper + ' office') == hybrid.BODY_WEIGHT


def test_control_characters_are_stripped_before_any_step():
    # given
    query = 'checkout\x00pool\x07 OPS-123\x00\x1b'

    # then
    assert hybrid.terms_of(query) == ['checkout', 'pool', 'ops', '123']
    assert hybrid.exact_tokens(query) == ['OPS-123']
    assert '\x00' not in hybrid.pattern_of(hybrid.terms_of(query), hybrid.exact_tokens(query))


@pytest.mark.parametrize('hostile', ['a' * 200, 'a-' * 100, 'a.' * 100, '#' * 200, 'A1-' * 70, ('"' + 'x ' * 3) * 30, '1.' * 100, 'E' + '1' * 199, 'a_' * 100 + '-'])
def test_the_token_regexes_stay_fast_on_hostile_input(hostile):
    # given
    started = time.perf_counter()

    # when
    hybrid.exact_tokens(hostile)
    hybrid.terms_of(hostile)

    # then
    assert time.perf_counter() - started < 0.05


def test_times_in_different_formats_are_compared_as_one():
    # given
    scored = {('run', 'a'): 0.5, ('run', 'b'): 0.5}
    when = {('run', 'a'): '2026-11-20T10:00:00Z', ('run', 'b'): '2026-11-20T12:00:00+03:00'}

    # then
    assert hybrid.ordered(scored, when) == [('run', 'a'), ('run', 'b')]
    assert hybrid.stamp(dt.datetime(2026, 11, 20, 10, 0)) == hybrid.stamp('2026-11-20T10:00:00Z') == '2026-11-20T10:00:00'


def test_an_older_strong_match_is_found_among_many_newer_weak_ones(box, store):
    # given
    for n in range(300):
        add_run(store, f'weak{n}', started=f'2026-11-2{n % 9}T10:{n % 60:02d}:00Z', ask={'text': 'x'}, recap='checkout was slow')
    add_run(store, 'strong', started='2026-01-05T10:00:00Z', ask={'text': 'x'}, recap='checkout pool exhausted retry storm timeout')
    box.on = False

    # when
    result = box.run(UI, text='checkout pool exhausted retry storm timeout deploy', kinds=['run'], limit=5)

    # then
    assert refs(result) == ['strong']


def test_an_exact_token_is_found_even_when_common_words_fill_the_newest(box, store):
    # given
    for n in range(300):
        add_run(store, f'weak{n}', started=f'2026-11-2{n % 9}T10:{n % 60:02d}:00Z', ask={'text': 'x'}, recap='checkout pool')
    add_run(store, 'strong', started='2026-01-05T10:00:00Z', ask={'text': 'x'}, recap='ticket OPS-123 only')
    box.on = False

    # when
    result = box.run(UI, text='checkout pool OPS-123', kinds=['run'], limit=5)

    # then
    assert refs(result)[0] == 'strong'


@pytest.mark.parametrize('role', ['viewer', 'anonymous'])
def test_masked_text_cannot_be_probed_through_the_word_list(box, store, role):
    # given
    put_run(box, 'ok', 0.9, text=QUERY, ask={'text': 'zzz'}, recap='mail alice@example.com about checkout')
    put_run(box, 'plain', None, ask={'text': 'zzz'}, recap='mail somebody about checkout')

    # when
    probed = box.run(SearchContext.ui(role), text='alice@example.com', kinds=['run'])
    again = box.run(SearchContext.ui(role), text='alice@example.com', kinds=['run'])

    # then
    assert refs(probed) == [] == refs(again)


def test_runs_have_an_index_on_start_time_for_the_word_search(store):
    # when
    store.ensure_indexes()
    keys = [list(v['key']) for v in store.investigations.index_information().values()]

    # then
    assert [('startedAt', -1), ('_id', -1)] in keys


def count_finds(store):
    counts = {'n': 0}
    for name in ('investigations', 'card_history', 'anomalies', 'deploys', 'deploy_reports'):
        coll = getattr(store, name)
        real = coll.find

        def spy(*a, _real=real, **k):
            counts['n'] += 1
            return _real(*a, **k)

        setattr(coll, 'find', spy)
    return counts


def test_a_rare_query_makes_at_most_twelve_finds(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    counts = count_finds(store)

    # when
    box.run(UI, text='#42 OPS-123 alpha beta gamma delta epsilon zeta eta theta', kinds=['run', 'card', 'open', 'change'], limit=20)

    # then
    assert 0 < counts['n'] <= 12


def test_a_query_without_exact_tokens_makes_fewer_finds(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    counts = count_finds(store)

    # when
    box.run(UI, text='alpha beta gamma delta epsilon zeta', kinds=['run', 'card', 'open', 'change'], limit=20)

    # then
    assert 0 < counts['n'] <= 9


def test_a_known_service_name_in_lowercase_is_an_exact_term(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    add_run(store, 'named', started='2026-11-01T10:00:00Z', ask={'text': 'x'}, recap='timeout seen', keys=[KEY])
    store.deploys.insert_one({'_id': 'd1', 'ns': 'shop', 'svc': SVC, 'toImage': 'reg/app:2', 'fromImage': 'reg/app:1', 'at': '2026-11-02T08:00:00Z'})
    add_run(store, 'newer', started='2026-11-20T10:00:00Z', ask={'text': 'x'}, recap='checkout slow and timeout seen')

    # when
    result = box.run(UI, text='checkout-service timeout', kinds=['run', 'change'], limit=5)

    # then
    assert result.items[0].kind == 'change' and result.items[0].row['svc'] == SVC
    assert hybrid.exact_tokens('built-in timeout') == []


def test_built_in_stays_inexact_even_when_a_service_has_another_name(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    add_run(store, 'a', started='2026-11-01T10:00:00Z', ask={'text': 'x'}, recap='built-in timeout')
    add_run(store, 'b', started='2026-11-20T10:00:00Z', ask={'text': 'x'}, recap='timeout and built in')

    # when
    result = box.run(UI, text='built-in timeout', kinds=['run'], limit=5)

    # then
    assert refs(result) == ['b', 'a']


def test_only_the_fields_a_surface_shows_are_scored(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    add_run(store, 'by-author', started='2026-11-01T10:00:00Z', ask={'text': 'zzz', 'by': 'zoltan'}, recap='zzz', keys=['cpu|shop/zoltan-svc|x'])
    add_run(store, 'by-tool', started='2026-11-02T10:00:00Z', ask={'text': 'zzz'}, recap='zzz', toolCalls=[{'name': 'zoltan', 'input': 'q', 'rows': 3}])
    box.on = False

    # when
    result = box.run(UI, text='zoltan', kinds=['run'], limit=5)

    # then
    assert refs(result) == []


def test_a_ticket_owner_and_note_of_a_card_still_match_outside_the_ui(box, store):
    # given
    put_run(box, 'filler', 0.9, text='holiday plans', ask={'text': 'zzz'}, recap='zzz')
    with_ticket = add_closed(store, key='cpu|shop/a|1', first='2026-11-10T09:00:00Z', label='disk full', ticket='OPS-777')
    with_note = add_closed(store, key='cpu|shop/b|2', first='2026-11-11T09:00:00Z', label='disk slow', note='caused by zebrafish batch', owner='bob@example.com')
    add_closed(store, key='cpu|shop/c|3', first='2026-11-12T09:00:00Z', label='disk quiet')
    b = toolbox(box)

    # when
    by_ticket, _ = b.call('find_similar', {'text': 'disk OPS-777', 'kinds': ['incidents']})
    by_note, _ = b.call('find_similar', {'text': 'zebrafish', 'kinds': ['incidents']})
    ui_ticket = box.run(UI, text='OPS-777', kinds=['card'])

    # then
    assert json.loads(by_ticket)[0]['key'] == 'cpu|shop/a|1'
    assert json.loads(by_note)[0]['key'] == 'cpu|shop/b|2'
    assert refs(ui_ticket) == [with_ticket]
    assert with_note


def test_scoring_one_hundred_sixty_masked_rows_stays_under_150_ms(box, store):
    # given
    rows = {}
    for n in range(160):
        row = {'id': f'r{n}', 'ask': {'text': f'why is checkout slow number {n}', 'by': 'alice@example.com'}, 'recap': 'The pool was exhausted by a retry storm after the deploy of reg/app:2.14.0 ' * 3,
               'startedAt': '2026-11-20T10:00:00Z', 'keys': [KEY], 'toolCalls': 3}
        rows[('run', f'r{n}')] = sr.Hit('run', f'r{n}', None, row)
    started = time.perf_counter()

    # when
    seen = {k: sr.seen_text(h) for k, h in rows.items()}
    ranked = box.searcher.scored_words(rows, seen, 'checkout pool retry storm OPS-123', hybrid.exact_tokens('checkout pool retry storm OPS-123'))

    # then
    assert time.perf_counter() - started < 0.15
    assert len(ranked) == 160


@pytest.mark.parametrize('meaning', [True, False])
@pytest.mark.parametrize('query', ['1.2.3', '#5 #6', '"a b"'])
def test_a_query_with_only_exact_tokens_answers_and_finds_the_item(box, store, meaning, query):
    # given
    put_run(box, 'holder', 0.40 if meaning else None, text=query, started='2026-11-10T10:00:00Z', ask={'text': 'z'}, recap='seen with 1.2.3 and #5 #6 and "a b" here')
    box.on = meaning

    # when
    result = box.run(UI, text=query, kinds=['run'])

    # then
    assert 'holder' in refs(result)


def slow_finds(monkeypatch, coll, seen):
    real = coll.find

    def find(*args, **kwargs):
        seen.append(kwargs.get('max_time_ms'))
        if kwargs.get('max_time_ms') is not None:
            raise sr.ExecutionTimeout('operation exceeded time limit')
        return real(*args, **kwargs)
    monkeypatch.setattr(coll, 'find', find)


@pytest.mark.parametrize('meaning', [True, False])
def test_a_word_search_that_runs_out_of_database_time_answers_with_what_it_has(box, store, monkeypatch, meaning):
    # given
    put_run(box, 'near', 0.95 if meaning else None, text='checkout latency spike', started='2026-11-10T10:00:00Z', ask={'text': 'z'}, recap='checkout latency spike after deploy')
    box.on = meaning
    seen = []
    slow_finds(monkeypatch, store.investigations, seen)

    # when
    result = box.run(UI, text='checkout latency spike', kinds=['run'])

    # then
    assert sr.WORD_TIME_MS in seen
    assert sr.WORD_TIME_MS == 2000
    assert ('near' in refs(result)) is meaning
