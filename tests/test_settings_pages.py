import json
import re
from pathlib import Path

from skopax import features, tunables
from skopax.plugins import teams
from skopax.registry import Registry
from skopax.tunables import Tunable
from tests.teams_kit import live_of

MAP_FILE = Path(__file__).resolve().parent.parent / 'skopax' / 'web' / 'static' / 'settingpages.js'
PLUGIN_PAGE = 'integrations'


def page_map() -> dict:
    text = MAP_FILE.read_text(encoding='utf-8').strip()
    assert text.startswith('var SET_MAP = ') and text.endswith(';')
    return json.loads(text[len('var SET_MAP = '):-1])


def all_tunables() -> list[Tunable]:
    loaded = Registry.load({}, entry_points=False).loaded()
    extra = tuple(t for x in loaded if x.plugin is not None for t in tunables.plugin_tunables(x.plugin))
    return list(tunables.registry(extra))


def pages_of(table: dict, key: str, plugin: str | None = None) -> list[str]:
    found = [p['id'] for p in table['pages'] if key in p['keys']]
    found += [r['page'] for r in table['rules'] if re.search(r['match'], key)]
    if plugin:
        found.append(PLUGIN_PAGE)
    return found


def test_every_tunable_and_every_feature_key_has_exactly_one_page():
    # given
    table = page_map()
    wanted = {t.key: t.plugin for t in all_tunables()} | {f.key: None for f in features.FEATURES}

    # when
    homes = {key: pages_of(table, key, plugin) for key, plugin in wanted.items()}

    # then
    assert len(wanted) > 200
    assert [k for k, v in homes.items() if not v] == []
    assert {k: v for k, v in homes.items() if len(v) > 1} == {}


def test_the_check_notices_a_key_with_no_page_and_a_key_with_two_pages():
    # given
    table = page_map()

    # when
    none = pages_of(table, 'investigate.brand-new-setting')
    two = pages_of(table, 'tags.developer.rules') + ['ai-guard']
    twice = pages_of({**table, 'pages': table['pages'] + [{'id': 'extra', 'group': 'ai', 'label': 'Extra', 'keys': ['core.chat']}]}, 'core.chat')

    # then
    assert none == []
    assert len(two) == 2
    assert len(twice) == 2


def test_no_page_lists_a_key_that_does_not_exist():
    # given
    table = page_map()
    known = {t.key for t in all_tunables()} | {f.key for f in features.FEATURES}

    # when
    stray = [(p['id'], k) for p in table['pages'] for k in p['keys'] if k not in known]

    # then
    assert stray == []


def test_pages_have_unique_ids_known_groups_and_no_repeated_key():
    # given
    table = page_map()
    groups = {g['id'] for g in table['groups']}
    ids = [p['id'] for p in table['pages']]
    keys = [k for p in table['pages'] for k in p['keys']]

    # then
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r'[a-z]+(-[a-z]+)*', i) for i in ids)
    assert {p['group'] for p in table['pages']} <= groups
    assert len(keys) == len(set(keys))
    assert all(re.compile(r['match']) and r['page'] in ids for r in table['rules'])


def test_only_the_you_and_integrations_groups_are_open_to_everyone_signed_in():
    # given
    table = page_map()

    # when
    open_groups = sorted(g['id'] for g in table['groups'] if not g['admin'])

    # then
    assert open_groups == ['integrations', 'you']


def test_a_plugin_setting_says_which_plugin_owns_it_and_a_core_setting_does_not(store):
    # given
    live = live_of(store, [teams.PLUGIN], {})

    # when
    entries = {e['key']: e for e in live.entries()}
    owned = [e for e in entries.values() if e.get('plugin')]

    # then
    assert owned and {e['plugin'] for e in owned} == {'teams'}
    assert all(pages_of(page_map(), e['key'], e['plugin']) == [PLUGIN_PAGE] for e in owned)
    assert 'plugin' not in entries['general.timezone']
