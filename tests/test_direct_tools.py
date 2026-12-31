import dataclasses

import pytest
from fastapi.testclient import TestClient

from skopax import app as app_module
from skopax.apitokens import ApiTokens
from skopax.app import create_app
from skopax.config import load_settings
from skopax.contract import Capabilities, Field, ReadError, Tool
from skopax.registry import Registry
from tests.conftest import ADMIN_EMAIL, settings
from tests.plugin_kit import add_instance
from tests.plugins.base import minimal

SCHEMA = {'type': 'object', 'properties': {'what': {'type': 'string'}}, 'required': ['what'], 'additionalProperties': False}


def shown(ctx, args):
    if args['what'] == 'missing':
        raise ReadError(404, 'no such shelf')
    return {'instance': ctx.instance.name, 'what': args['what'], 'login': 'password=hunter2hunter2'}


def shelve(ctx, args):
    raise AssertionError('a write must never run')


SHOP = minimal('shop', 'Shop', capabilities=Capabilities(), fields=(Field('url', 'URL', 'url', required=True),),
               tools=(Tool('shop_read', 'Read the shop', SCHEMA, shown), Tool('shop_other', 'Read something else', SCHEMA, shown), Tool('shop_write', 'Change the shop', SCHEMA, shelve, kind='write')))


@pytest.fixture
def shop(store):
    opened = []

    def start(names=('shop_read', 'shop_write'), role='operator', **values):
        s = dataclasses.replace(settings(), direct_tools=names)
        add_instance(store, SHOP, 'main', primary=True, **({'url': 'https://shop.example.com'} | values))
        client = TestClient(create_app(s, store, registry=Registry.of(SHOP)), base_url='https://testserver')
        client.headers['Authorization'] = f'Bearer {ApiTokens(store.db).create(f"agent-{len(opened)}", role, ADMIN_EMAIL)[0]}'
        opened.append(client)
        return client.__enter__()

    yield start
    for client in opened:
        client.__exit__(None, None, None)


def call(client, name='shop_read', **args):
    return client.post(f'/api/direct-tools/{name}', json={'args': args})


def test_named_read_tool_is_listed_and_called(shop):
    # given
    client = shop()

    # when
    listed = client.get('/api/direct-tools').json()['tools']
    got = call(client, what='books')

    # then
    assert [t['name'] for t in listed] == ['shop_read']
    assert listed[0]['input_schema']['properties']['instance']['enum'] == ['main']
    assert got.status_code == 200
    assert got.json()['tool'] == 'shop_read' and '"what": "books"' in got.json()['text'] and got.json()['truncated'] is False
    assert 'hunter2hunter2' not in got.text


@pytest.mark.parametrize('name', ['shop_write', 'shop_other', 'jira_search', 'nothing'])
def test_other_tools_cannot_be_called(shop, name):
    # given
    client = shop()

    # when
    got = call(client, name, what='books')

    # then
    assert got.status_code == 404


def test_nothing_is_offered_by_default(shop):
    # given
    client = shop(names=())

    # then
    assert client.get('/api/direct-tools').json() == {'tools': []}
    assert call(client, what='books').status_code == 404


def test_viewer_and_a_missing_token_are_refused(shop):
    # given
    client = shop(role='viewer')

    # then
    assert (client.get('/api/direct-tools').status_code, call(client, what='books').status_code) == (403, 403)
    client.headers.pop('Authorization')
    assert call(client, what='books').status_code == 401


def test_instance_that_is_closed_for_questions_is_not_reached(shop):
    # given
    client = shop(**{'questions': 'none'})

    # then
    assert client.get('/api/direct-tools').json() == {'tools': []}
    assert call(client, what='books').status_code == 404


@pytest.mark.parametrize('args,said', [({}, 'what'), ({'what': 'x', 'other': 1}, 'other'), ({'what': 'missing'}, 'no such shelf'), ({'what': 'x', 'instance': 'west'}, 'main')])
def test_wrong_input_and_a_refused_read_say_why(shop, args, said):
    # given
    client = shop()

    # when
    got = call(client, **args)

    # then
    assert got.status_code == 422 and said in got.json()['detail']


def test_calls_are_limited_per_caller(shop, monkeypatch):
    # given
    monkeypatch.setattr(app_module, 'DIRECT_PER_MINUTE', 2)
    client = shop()

    # when
    codes = [call(client, what='books').status_code for _ in range(3)]

    # then
    assert codes == [200, 200, 429]


def test_names_come_from_the_environment():
    # when
    names = load_settings(env={'SKOPAX_DIRECT_TOOLS': ' shop_read, ,shop_other '}).direct_tools

    # then
    assert names == ('shop_read', 'shop_other')
