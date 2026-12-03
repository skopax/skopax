import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEPT = frozenset({'opentelemetry-instrumentation', 'opentelemetry-instrumentation-logging', 'opentelemetry-instrumentation-threading'})


def locked() -> set[str]:
    data = tomllib.loads((ROOT / 'uv.lock').read_text())
    return {p['name'] for p in data['package'] if p['name'].startswith('opentelemetry-instrumentation')}


def test_every_instrumentation_package_but_the_import_time_ones_is_overridden_away():
    # given
    overrides = tomllib.loads((ROOT / 'pyproject.toml').read_text())['tool']['uv']['override-dependencies']

    # when
    removed = {o.split(';')[0].strip() for o in overrides if "sys_platform == 'never'" in o}

    # then
    assert locked() - KEPT == removed
