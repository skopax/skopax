import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skopax.app import create_app
from skopax.registry import Registry, _read_icon
from tests.conftest import AUTH, settings
from tests.plugins.base import minimal

ROOT = Path(__file__).resolve().parent.parent
ICON_OPEN = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">'
SVG = 'xmlns="http://www.w3.org/2000/svg"'
FORBIDDEN = {
    'script': '<script>alert(1)</script>',
    'script_upper': '<SCRIPT>alert(1)</SCRIPT>',
    'script_prefixed': '<x:script xmlns:x="http://www.w3.org/2000/svg">alert(1)</x:script>',
    'set_prefixed': '<svg:set xmlns:svg="http://www.w3.org/2000/svg" attributeName="href" to="x"/>',
    'foreign_prefixed': '<x:foreignObject xmlns:x="http://www.w3.org/2000/svg"/>',
    'foreign': '<foreignObject width="1" height="1"/>',
    'meta': '<meta http-equiv="refresh" content="0"/>',
    'unknown_element': '<blink/>',
    'other_namespace': '<path xmlns="http://example.com/ns" d="M0 0"/>',
    'handler': '<rect width="64" height="64" onload="x()"/>',
    'handler_upper': '<rect width="64" height="64" ONCLICK="x()"/>',
    'href_http': '<image href="https://example.com/a.png"/>',
    'href_fragment_on_use': '<use href="#p"/>',
    'href_on_path': '<path href="#a" d="M0 0"/>',
    'xlink': '<path xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="#a" d="M0 0"/>',
    'xml_base': '<path xml:base="https://example.com/" d="M0 0"/>',
    'style_attr': '<rect style="fill: red"/>',
    'style_escape': '<rect style="fill: u\\72l(http://example.com/x)"/>',
    'style_element': '<style>rect { fill: red }</style>',
    'url_external': '<rect fill="url(https://example.com/x)"/>',
    'url_encoded': '<rect fill="u&#114;l(http://example.com/x)"/>',
    'url_spaced': '<rect fill="URL( http://example.com/x )"/>',
    'url_data': '<rect fill="url(data:image/svg+xml;base64,AAAA)"/>',
    'javascript': '<rect fill="javascript:alert(1)"/>',
    'data_value': '<rect fill="data:text/html,x"/>',
    'import_value': '<rect fill="@import x"/>',
    'iframe': '<iframe src="x"/>',
    'embed': '<embed src="x"/>',
    'object': '<object data="x"/>',
    'animate': '<animate attributeName="href" values="javascript:alert(1)"/>',
    'set': '<set attributeName="href" to="javascript:alert(1)"/>',
    'text_in_shape': '<g>hello</g>',
    'text_after_shape': '<g/>hello',
    'doctype': '<!DOCTYPE svg [<!ENTITY a "b">]>',
    'entity': '<!ENTITY a "b">',
    'stylesheet': '<?xml-stylesheet href="x.css"?>',
}
PRE = ('doctype', 'entity', 'stylesheet')


def icon_in(tmp_path: Path, name: str, body: str) -> str | None:
    text = f'{body}{ICON_OPEN}<g/></svg>' if name in PRE else f'{ICON_OPEN}{body}</svg>'
    (tmp_path / 'icon.svg').write_text(text, encoding='utf-8')
    return _read_icon(tmp_path, 'icon.svg')


@pytest.mark.parametrize('name', sorted(FORBIDDEN))
def test_an_icon_with_active_or_external_content_is_refused(tmp_path, name):
    # when
    found = icon_in(tmp_path, name, FORBIDDEN[name])

    # then
    assert found is None


def test_the_forbidden_forms_are_refused_for_their_own_reason_and_not_a_parse_error(tmp_path):
    # given
    body = f'{ICON_OPEN}<x:script xmlns:x="http://www.w3.org/2000/svg">alert(1)</x:script></svg>'
    (tmp_path / 'icon.svg').write_text(body, encoding='utf-8')

    # when
    tags = [n.tag for n in ET.fromstring(body).iter()]

    # then
    assert tags == ['{http://www.w3.org/2000/svg}svg', '{http://www.w3.org/2000/svg}script'] and _read_icon(tmp_path, 'icon.svg') is None


def test_an_icon_with_gradients_clip_paths_text_and_same_document_urls_is_accepted(tmp_path):
    # given
    body = ('<title>Shop</title><desc>A shop mark</desc>'
            '<defs><linearGradient id="g" x1="0" y1="0"><stop offset="0" stop-color="#fff"/></linearGradient><clipPath id="c"><rect width="64" height="64" rx="12"/></clipPath></defs>'
            '<rect width="64" height="64" fill="url(#g)" clip-path="url( #c )"/><path d="M0 0h8v8z" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round"/>')

    # when
    found = icon_in(tmp_path, 'ok', body)

    # then
    assert found is not None and 'url(#g)' in found


def test_a_byte_order_mark_an_xml_declaration_and_leading_whitespace_are_accepted(tmp_path):
    # given
    text = f'\ufeff  \n<?xml version="1.0" encoding="UTF-8"?>\n<svg {SVG} viewBox="0 0 64 64"><path d="M0 0z"/></svg>\n'
    (tmp_path / 'icon.svg').write_text(text, encoding='utf-8')

    # when
    found = _read_icon(tmp_path, 'icon.svg')

    # then
    assert found == text


def test_every_icon_in_the_package_and_the_examples_passes_the_check():
    # given
    icons = sorted([*(ROOT / 'skopax').rglob('icon.svg'), *(ROOT / 'examples').rglob('icon.svg')])

    # when
    refused = [str(i.relative_to(ROOT)) for i in icons if _read_icon(i.parent, 'icon.svg') is None]

    # then
    assert len(icons) >= 52 and refused == []


def served_with(store, tmp_path, svg):
    (tmp_path / 'demo-icon.svg').write_text(svg, encoding='utf-8')
    registry = Registry.of(minimal('shop', 'Shop'), directory=tmp_path)
    return TestClient(create_app(settings(), store, registry=registry), base_url='https://testserver'), registry


def test_a_plugin_with_a_styled_icon_loads_reports_no_icon_shows_the_note_and_serves_nothing(store, tmp_path):
    # given
    styled = f'{ICON_OPEN}<rect width="64" height="64" style="fill: red"/></svg>'
    client, registry = served_with(store, tmp_path, styled)

    # when
    with client as c:
        rows = {p['id']: p for p in c.get('/api/admin/plugins', headers=AUTH).json()['plugins']}
        notices = [i['text'] for i in c.get('/api/admin/notices', headers=AUTH).json()['items']]
        served = c.get('/plugins/shop/icon.svg')
        named = c.get('/plugins/shop/demo-icon.svg')

    # then
    assert rows['shop']['state'] == 'ok' and rows['shop']['icon'] is False
    assert 'Icon not shown: demo-icon.svg must contain only plain SVG shapes (no script, styles, links or embedded content).' in notices
    assert served.status_code == 404 and named.status_code == 404


def test_a_plugin_with_a_plain_icon_serves_it_and_has_no_note(store, tmp_path):
    # given
    client, registry = served_with(store, tmp_path, f'{ICON_OPEN}<rect width="64" height="64"/></svg>')

    # when
    with client as c:
        rows = {p['id']: p for p in c.get('/api/admin/plugins', headers=AUTH).json()['plugins']}
        notices = [i['text'] for i in c.get('/api/admin/notices', headers=AUTH).json()['items']]
        served = c.get('/plugins/shop/icon.svg')

    # then
    assert rows['shop']['icon'] is True and served.status_code == 200
    assert [n for n in notices if 'Icon not shown' in n] == []
