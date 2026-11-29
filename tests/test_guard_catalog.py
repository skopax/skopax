import json
from pathlib import Path

from skopax import brand, features, settingcards, tunables

CATALOG = Path(__file__).parent / 'page' / 'skopax-guard-catalog.json'


def built() -> dict:
    items = []
    for t in tunables.registry([]):
        if t.hidden:
            continue
        default = tunables.default_of(t)
        base = str(default) if default is not None else ''
        item = {'key': t.key, 'group': t.group, 'label': t.label, 'help': brand.fill(t.help), 'kind': t.kind, 'live': t.live, 'value': base, 'base': base, 'default': default, 'source': 'default', 'by': None, 'at': None}
        item.update(settingcards.placed(t))
        if t.low is not None:
            item['low'] = t.low
        if t.high is not None:
            item['high'] = t.high
        if t.choices and not callable(t.choices):
            item['choices'] = list(t.choices)
        if t.choice_labels:
            item['choiceLabels'] = dict(t.choice_labels)
        items.append(item)
    feats = [{'id': f.id, 'key': f.key, 'label': f.label, 'help': brand.fill(f.help), 'icon': f.icon, 'on': True, 'stored': True, 'locked': f.edition != 'community', 'edition': f.edition, 'needs': [],
              'restart': None, 'source': 'default', 'reason': None} for f in features.FEATURES]
    return {'settings': items, 'features': feats}


def texts(doc: dict) -> dict:
    return {'settings': [(i['key'], i['group'], i['label'], i['help'], i['kind']) for i in doc['settings'] if not i['key'].startswith('tags.')], 'features': [(f['id'], f['key'], f['label'], f['help']) for f in doc['features']]}


def test_the_page_guard_catalog_matches_the_real_settings_and_features():
    # given
    held = json.loads(CATALOG.read_text(encoding='utf-8'))

    # when
    fresh = json.loads(json.dumps(built()))

    # then
    assert texts(held) == texts(fresh), 'regenerate tests/page/skopax-guard-catalog.json from the settings registry and the feature list'
