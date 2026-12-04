import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from skopax.bodylimit import CAPS, DEFAULT_MAX, BodyLimit
from tests.conftest import AUTH, ready_app, settings

MIB = 1024 * 1024


def scope_of(method: str, path: str, headers: dict, kind: str = 'http') -> dict:
    return {'type': kind, 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(), 'query_string': b'', 'root_path': '',
            'headers': [(k.lower().encode(), v.encode()) for k, v in headers.items()], 'client': ('127.0.0.1', 1), 'server': ('test', 80)}


def drive(app, method: str, path: str, headers: dict, chunks: list[bytes], kind: str = 'http') -> dict:
    pending = list(chunks)
    seen = {'reads': 0, 'sent': []}

    async def receive():
        seen['reads'] += 1
        if pending:
            piece = pending.pop(0)
            return {'type': 'http.request', 'body': piece, 'more_body': bool(pending)}
        return {'type': 'http.disconnect'}

    async def send(message):
        seen['sent'].append(message)

    asyncio.run(app(scope_of(method, path, headers, kind), receive, send))
    start = next((m['status'] for m in seen['sent'] if m['type'] == 'http.response.start'), None)
    return {'status': start, 'reads': seen['reads'], 'body': b''.join(m.get('body', b'') for m in seen['sent'] if m['type'] == 'http.response.body'), 'sent': seen['sent']}


def reader(count: dict):
    async def app(scope, receive, send):
        total = 0
        more = True
        while more:
            message = await receive()
            if message['type'] != 'http.request':
                raise RuntimeError('client gone')
            total += len(message['body'])
            more = message.get('more_body', False)
        count['bytes'] = total
        await send({'type': 'http.response.start', 'status': 200, 'headers': [(b'content-type', b'text/plain')]})
        await send({'type': 'http.response.body', 'body': str(total).encode()})
    return app


def refuse(code: int = 413):
    async def answer(scope, receive, send):
        await send({'type': 'http.response.start', 'status': code, 'headers': [(b'content-type', b'application/json')]})
        await send({'type': 'http.response.body', 'body': b'{"detail": "too large"}'})
    return answer


def guarded(count: dict, **over):
    return BodyLimit(reader(count), lambda scope: refuse(), **over)


def test_a_declared_length_over_the_limit_is_refused_at_once_without_reading_the_body():
    # given
    count = {}
    app = guarded(count)

    # when
    got = drive(app, 'POST', '/api/anything', {'content-length': str(DEFAULT_MAX + 1)}, [b'x' * 10])

    # then
    assert got['status'] == 413 and got['reads'] == 0 and count == {}
    assert json.loads(got['body']) == {'detail': 'too large'}


def test_a_chunked_body_that_grows_past_the_limit_is_cut_with_413_and_nothing_is_processed():
    # given
    count = {}
    app = guarded(count)
    piece = b'x' * (256 * 1024)

    # when
    got = drive(app, 'POST', '/api/anything', {'transfer-encoding': 'chunked'}, [piece] * 40)

    # then
    assert got['status'] == 413 and count == {}
    assert got['reads'] <= 10
    assert [m['status'] for m in got['sent'] if m['type'] == 'http.response.start'] == [413]


def test_a_body_of_exactly_the_limit_and_a_small_body_pass_unchanged():
    # given
    count = {}
    app = guarded(count)

    # when
    exact = drive(app, 'POST', '/api/anything', {'content-length': str(DEFAULT_MAX)}, [b'x' * DEFAULT_MAX])
    small = drive(app, 'POST', '/api/anything', {'content-length': '2'}, [b'{}'])

    # then
    assert exact['status'] == 200 and exact['body'] == str(DEFAULT_MAX).encode()
    assert small['status'] == 200 and small['body'] == b'2'


def test_a_route_with_its_own_higher_cap_takes_more_and_has_its_own_ceiling():
    # given
    count = {}
    app = guarded(count)
    path, cap = CAPS[0]

    # when
    under = drive(app, 'POST', path, {'content-length': str(cap)}, [b'x' * cap])
    over = drive(app, 'POST', path, {'content-length': str(cap + 1)}, [b'x'])
    child = drive(app, 'POST', path + '/more', {'content-length': str(DEFAULT_MAX + 1)}, [b'x' * (DEFAULT_MAX + 1)])
    sibling = drive(app, 'POST', path + 'x', {'content-length': str(DEFAULT_MAX + 1)}, [b'x'])

    # then
    assert cap > DEFAULT_MAX
    assert under['status'] == 200 and over['status'] == 413 and child['status'] == 200
    assert sibling['status'] == 413


def test_websocket_and_lifespan_scopes_are_not_touched():
    # given
    seen = []

    async def inner(scope, receive, send):
        seen.append((scope['type'], await receive()))

    app = BodyLimit(inner, lambda scope: refuse())

    # when
    drive(app, 'GET', '/chat/ws', {'content-length': str(DEFAULT_MAX * 5)}, [b'x'], kind='websocket')

    # then
    assert seen == [('websocket', {'type': 'http.request', 'body': b'x', 'more_body': False})]


def test_a_streaming_response_to_a_bodyless_request_is_untouched():
    # given
    async def inner(scope, receive, send):
        await send({'type': 'http.response.start', 'status': 200, 'headers': []})
        for _ in range(3):
            await send({'type': 'http.response.body', 'body': b'x' * MIB, 'more_body': True})
        await send({'type': 'http.response.body', 'body': b'', 'more_body': False})

    app = BodyLimit(inner, lambda scope: refuse())

    # when
    got = drive(app, 'GET', '/events', {}, [])

    # then
    assert got['status'] == 200 and len(got['body']) == 3 * MIB


def test_the_app_is_limited_end_to_end_with_json_for_the_api_and_the_page_error_for_pages(store):
    # given
    with TestClient(ready_app(settings(), store), base_url='https://testserver', follow_redirects=False) as client:
        big = b'x' * (DEFAULT_MAX + 1)

        # when
        api = client.post('/api/notes', content=big, headers={**AUTH, 'content-type': 'application/json'})
        page = client.post('/login', content=big, headers={'accept': 'text/html', 'content-type': 'application/x-www-form-urlencoded'})
        chunked = client.post('/api/notes', content=iter([b'x' * (256 * 1024)] * 12), headers={**AUTH, 'content-type': 'application/json'})
        normal = client.post('/api/notes', json={'text': 'hi'}, headers=AUTH)

    # then
    assert api.status_code == 413 and api.json() == {'detail': 'request body too large'}
    assert page.status_code == 413 and 'request body too large' in page.text and page.headers['content-type'].startswith('text/html')
    assert chunked.status_code == 413
    assert normal.status_code != 413


def test_a_form_route_keeps_its_smaller_cap_under_the_app_wide_limit(store):
    # given
    with TestClient(ready_app(settings(), store), base_url='https://testserver', follow_redirects=False) as client:
        # when
        got = client.post('/login', content=b'email=' + b'a' * 20000, headers={'content-type': 'application/x-www-form-urlencoded'})

    # then
    assert got.status_code == 413


def test_duplicate_content_length_headers_use_the_largest_value():
    # given
    count = {}
    app = guarded(count)
    scope = scope_of('POST', '/api/anything', {})
    scope['headers'] = [(b'content-length', b'2'), (b'content-length', str(DEFAULT_MAX + 1).encode())]
    sent = []

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)

    # when
    asyncio.run(app(scope, receive, send))

    # then
    assert sent[0]['status'] == 413 and count == {}


def test_a_failing_refusal_is_not_silent_and_a_swallowed_error_after_a_cut_is_logged(caplog):
    # given
    count = {}

    async def failing(scope, receive, send):
        raise RuntimeError('refusal broke')

    broken = BodyLimit(reader(count), lambda scope: failing)
    piece = b'x' * (DEFAULT_MAX + 1)

    # when
    with pytest.raises(RuntimeError):
        drive(broken, 'POST', '/api/anything', {'transfer-encoding': 'chunked'}, [piece])
    caplog.clear()
    drive(guarded(count), 'POST', '/api/anything', {'transfer-encoding': 'chunked'}, [piece])

    # then
    assert 'a request cut for its size ended with an error' in caplog.text
