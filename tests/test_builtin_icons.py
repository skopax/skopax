import importlib
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from skopax.app import create_app
from skopax.registry import ATTR, BUILTIN, ICON_MAX_BYTES, Registry, _read_icon
from tests.conftest import AUTH, settings

PLUGINS = Path(importlib.import_module('skopax.plugins').__file__).parent
LOGO_MAX_BYTES = 8192
VANISH_BELOW = 1.5
TEMPLATE = Path(importlib.import_module('skopax').__file__).parent / 'web' / 'template.html'
LICENCES = {'kafka': 'Apache-2.0', 'umami': 'MIT'}
ICONS_NOTE = (PLUGINS / 'ICONS.md').read_text(encoding='ascii')
LOGOS = frozenset(re.findall(r'^- `([a-z0-9_]+)`', ICONS_NOTE.split('## Logos', 1)[1].split('## Glyphs', 1)[0], re.M))
GLYPHS = frozenset(re.findall(r'^- `([a-z0-9_]+)`', ICONS_NOTE.split('## Glyphs', 1)[1], re.M))
TILE = re.compile(r'^<svg [^>]*viewBox="0 0 64 64"[^>]*><rect width="64" height="64" rx="12" fill="#[0-9a-f]{6}"(?: stroke="#c9d2da" stroke-width="2")?/><path transform="translate\(12\.8 12\.8\) scale\(1\.6\)" fill="#(?:ffffff|111111|[0-9a-f]{6})" d="[^"]+"/></svg>\n$')


def dirs() -> list[str]:
    return [path.rsplit('.', 1)[1] for path in BUILTIN]


def ids() -> list[str]:
    return [getattr(importlib.import_module(path), ATTR).id for path in BUILTIN]


@pytest.mark.parametrize('path', BUILTIN)
def test_every_built_in_plugin_has_an_icon_the_registry_accepts(path):
    # given
    registry = Registry.load({})
    plugin = getattr(importlib.import_module(path), ATTR)

    # when
    text = registry.icon(plugin.id)

    # then
    assert text is not None and len(text.encode('utf-8')) <= ICON_MAX_BYTES
    assert _read_icon(PLUGINS / path.rsplit('.', 1)[1], plugin.icon) == text


def test_the_note_lists_every_built_in_plugin_once_as_a_logo_or_a_glyph():
    # then
    assert LOGOS.isdisjoint(GLYPHS)
    assert LOGOS | GLYPHS == set(dirs())


@pytest.mark.parametrize('plugin', sorted(LOGOS))
def test_a_logo_icon_stays_within_its_size_cap(plugin):
    # then
    assert (PLUGINS / plugin / 'icon.svg').stat().st_size <= LOGO_MAX_BYTES


def test_each_logo_carries_the_licence_the_simple_icons_data_names():
    # given
    listed = dict(re.findall(r'^- `([a-z0-9_]+)` \([^)]*\): (\S+)$', ICONS_NOTE.split('## Logos', 1)[1].split('## Licence notices', 1)[0], re.M))

    # then
    assert listed == {plugin: LICENCES.get(plugin, 'CC0-1.0') for plugin in LOGOS}
    assert 'examples/hello-plugin/LICENSE' in ICONS_NOTE and 'MIT' in ICONS_NOTE


@pytest.mark.parametrize('plugin', sorted(LOGOS))
def test_a_plugin_listed_as_a_logo_uses_the_tile_style_with_one_path(plugin):
    # given
    svg = (PLUGINS / plugin / 'icon.svg').read_text(encoding='utf-8')

    # then
    assert TILE.fullmatch(svg)


@pytest.mark.parametrize('plugin', sorted(GLYPHS))
def test_a_plugin_listed_as_a_glyph_does_not_use_the_logo_tile(plugin):
    # given
    svg = (PLUGINS / plugin / 'icon.svg').read_text(encoding='utf-8')

    # then
    assert not TILE.fullmatch(svg)


def test_the_integration_list_and_the_picker_source_send_icon_true_for_every_built_in_plugin(store):
    # given
    with TestClient(create_app(settings(), store, registry=Registry.load({})), base_url='https://testserver') as c:
        # when
        rows = c.get('/api/integrations', headers=AUTH).json()['plugins']
        admin = c.get('/api/admin/plugins', headers=AUTH).json()['plugins']

    # then
    built = {p['id']: p for p in rows if p['origin'] == 'builtin'}
    assert set(built) == set(ids())
    assert [i for i, p in built.items() if p['icon'] is not True] == []
    assert [p['id'] for p in admin if p['id'] in built and p['icon'] is not True] == []


def luminance(hex6: str) -> float:
    c = [int(hex6[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    c = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_the_dark_backplate_list_holds_exactly_the_tiles_that_vanish_on_the_dark_theme():
    # given
    source = (Path(importlib.import_module('skopax').__file__).parent / 'web' / 'static' / 'integrations.js').read_text(encoding='utf-8')
    listed = set(re.findall(r"'([a-z0-9-]+)'", re.search(r'var INT_DARK_ICONS = \[([^\]]*)\];', source).group(1)))
    raised = re.search(r':root\[data-theme="dark"\] \{[^}]*?--raised: #([0-9a-f]{6})', TEMPLATE.read_text(encoding='utf-8')).group(1)
    vanish = set()

    # when
    for path in BUILTIN:
        plugin = getattr(importlib.import_module(path), ATTR)
        svg = (PLUGINS / path.rsplit('.', 1)[1] / plugin.icon).read_text(encoding='utf-8')
        fill = re.search(r'rx="12" fill="#([0-9a-f]{6})"', svg)
        if fill and contrast(fill.group(1), raised) < VANISH_BELOW:
            vanish.add(plugin.id)

    # then
    assert listed == vanish
