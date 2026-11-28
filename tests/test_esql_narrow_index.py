from types import SimpleNamespace

import pytest

from skopax.contract import ReadError
from skopax.kit import elastic
from skopax.plugins.elasticsearch.esql import HINT_ROOM, run_esql
from skopax.remote import HttpError
from tests.fake_http import FakeHttp
from tests.test_elasticsearch_plugin import ES_URL, QUERY

RESOLVE = f'{ES_URL}/_resolve/index/*'
ASKED = 'FROM k8s-team-a-logs-* | WHERE @timestamp >= NOW() - 1 hour | LIMIT 5'
CONFIG = {'url': ES_URL, 'api-key': 'esql-test-key-0123456789', 'log-index': 'k8s-*-logs-*', 'apm-index': 'traces-apm*', 'service-field': 'kubernetes.container.name'}
NOT_FOUND = HttpError(404, QUERY, '{"error": {"type": "index_not_found_exception", "reason": "no such index [k8s-team-a-logs-*]"}}')
UNKNOWN = HttpError(400, QUERY, '{"error": {"type": "verification_exception", "reason": "Found 1 problem\\nline 1:6: Unknown index [k8s-team-a-logs-*]"}}')
LISTED = {'indices': [{'name': 'k8s-team-b-logs-2026.11.01'}, {'name': 'zzz-unrelated'}], 'aliases': [], 'data_streams': []}
FAR = {'indices': [{'name': 'zzz-unrelated'}], 'aliases': [], 'data_streams': []}


@pytest.fixture(autouse=True)
def fresh_cache():
    elastic.PATTERNS.clear()
    yield
    elastic.PATTERNS.clear()


def direct(failure, resolve):
    http = FakeHttp({('POST', QUERY): failure, ('GET', RESOLVE): resolve})
    return SimpleNamespace(instance=SimpleNamespace(config=dict(CONFIG)), http=lambda: http, now=1_794_207_600.0)


def through_node(kind, reason, status=400):
    def read(op, args):
        raise ReadError(502, f'ES|QL HTTP {status}: {kind}: {reason}')

    return SimpleNamespace(instance=SimpleNamespace(config={**CONFIG, 'via-node': 'test'}), node_read=read)


def text_of(ctx, query=ASKED):
    with pytest.raises(ReadError) as raised:
        run_esql(ctx, {'query': query})
    return raised.value.message


LISTS = pytest.param(lambda: direct(UNKNOWN, LISTED), id='direct-listed')
REFUSED = pytest.param(lambda: direct(UNKNOWN, HttpError(403, RESOLVE, 'no')), id='direct-refused')
FAR_ONES = pytest.param(lambda: direct(UNKNOWN, FAR), id='direct-far')
NODE_UNKNOWN = pytest.param(lambda: through_node('verification_exception', 'Found 1 problem line 1:6: Unknown index [k8s-team-a-logs-*]'), id='node-unknown')
NODE_GONE = pytest.param(lambda: through_node('index_not_found_exception', 'no such index [k8s-team-a-logs-*]', 404), id='node-gone')
DIRECT_GONE = pytest.param(lambda: direct(NOT_FOUND, FAR), id='direct-gone')


@pytest.mark.parametrize('make', [LISTS, REFUSED, FAR_ONES, NODE_UNKNOWN, NODE_GONE, DIRECT_GONE])
def test_a_narrower_form_of_the_configured_pattern_is_told_to_use_the_pattern_and_filter(make):
    # given
    ctx = make()

    # when
    message = text_of(ctx)

    # then
    assert 'k8s-team-a-logs-*' in message
    gone = min(x for x in (message.find('Unknown index'), message.find('no such index')) if x >= 0)
    configured = message.find('k8s-*-logs-*')
    advice = message.find('query the configured pattern k8s-*-logs-*')
    assert 0 <= gone < configured < advice, message
    assert 'kubernetes.container.name' in message[advice:], message
    assert 'instead of guessing an index name' in message
    assert len(message) <= HINT_ROOM


def test_real_close_indices_are_still_listed_before_the_advice_to_filter():
    # given
    ctx = direct(UNKNOWN, LISTED)

    # when
    message = text_of(ctx)

    # then
    assert message.find('closest existing patterns: k8s-team-b-logs-*') < message.find('query the configured pattern'), message
    assert 'zzz-unrelated' not in message


@pytest.mark.parametrize('make', [FAR_ONES, NODE_UNKNOWN])
def test_a_missing_pattern_that_is_not_narrower_gets_no_filter_advice(make):
    # given
    ctx = make()

    # when
    message = text_of(ctx, 'FROM k8s-*-logs-* | WHERE @timestamp >= NOW() - 1 hour | LIMIT 5')

    # then
    assert 'logs are in k8s-*-logs-*' in message or 'daily index names' in message
    assert 'query the configured pattern' not in message


def test_the_advice_stays_within_the_hint_room_for_long_names():
    # given
    long = ', '.join(f"k8s-{'x' * 120}{n}-logs-*" for n in range(3))
    ctx = direct(UNKNOWN, FAR)

    # when
    message = text_of(ctx, f'FROM {long} | WHERE @timestamp >= NOW() - 1 hour | LIMIT 5')

    # then
    assert len(message) <= HINT_ROOM
    assert 'instead of guessing an index name' in message


def test_an_index_outside_the_configured_patterns_is_still_refused():
    # given
    ctx = direct(UNKNOWN, FAR)

    # when
    with pytest.raises(ReadError) as raised:
        run_esql(ctx, {'query': 'FROM secret-index-* | WHERE @timestamp >= NOW() - 1 hour | LIMIT 5'})

    # then
    assert 'query the configured pattern' not in raised.value.message
    assert len(ctx.http().hits(QUERY)) == 0


def test_a_dated_index_name_that_is_missing_keeps_the_daily_index_hint_without_the_filter_advice():
    # given
    ctx = direct(NOT_FOUND, FAR)

    # when
    message = text_of(ctx, 'FROM k8s-team-a-logs-2026.11.20 | LIMIT 5')

    # then
    assert 'query the configured pattern' not in message
