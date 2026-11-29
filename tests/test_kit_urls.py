import pytest

from skopax.kit.urls import split_url


@pytest.mark.parametrize('url', ['https://shop.example.com:99999/x', 'https://shop.example.com:abc', 'http://[::1', 'https://shop.example.com:-1'])
def test_a_url_with_a_bad_port_or_shape_is_none(url):
    # then
    assert split_url(url) is None


def test_a_good_url_comes_back_split():
    # given
    url = 'https://shop.example.com:8443/path?q=1'

    # when
    parts = split_url(url)

    # then
    assert (parts.scheme, parts.hostname, parts.port, parts.path, parts.query) == ('https', 'shop.example.com', 8443, '/path', 'q=1')
    assert split_url('shop.example.com').hostname is None and split_url('').port is None
