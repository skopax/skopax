import pytest

from skopax.contract import Download
from skopax.messages import msg
from skopax.registry import Registry
from tests.plugins.base import minimal


def build(ctx) -> bytes:
    return b'PK'


GOOD = Download('app-package', 'app-package.zip', 'application/zip', build)


def state_of(*downloads):
    return Registry.of(minimal('demo', 'Demo', downloads=tuple(downloads))).get('demo')


def test_a_plugin_may_declare_a_download_of_a_zip():
    # when
    found = state_of(GOOD)

    # then
    assert found.state == 'ok' and found.plugin.downloads == (GOOD,)


@pytest.mark.parametrize('bad', [
    Download('App', 'a.zip', 'application/zip', build),
    Download('app-package', '../a.zip', 'application/zip', build),
    Download('app-package', 'a.zip', 'text/html', build),
    Download('app-package', 'a.zip', 'application/zip', 'x'),
    'x',
])
def test_a_malformed_download_leaves_the_plugin_out_with_a_plain_reason(bad):
    # when
    found = state_of(bad)

    # then
    assert found.state != 'ok' and msg('plugins.why.downloads') in (found.reason or '')


def test_two_downloads_cannot_share_an_id():
    # when
    found = state_of(GOOD, GOOD)

    # then
    assert found.state != 'ok'
