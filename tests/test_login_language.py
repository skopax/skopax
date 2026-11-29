import dataclasses
import json
from pathlib import Path

from fastapi.testclient import TestClient

from skopax import pagetext
from skopax.app import create_app
from skopax.store import Store
from tests.conftest import settings

HTML = {'Accept': 'text/html'}
LOCALES = Path(__file__).resolve().parent.parent / 'skopax' / 'locale'


def packed(lang: str, key: str) -> str:
    return json.loads((LOCALES / lang / 'page.json').read_text(encoding='utf-8'))['page'][key]


def client(store: Store) -> TestClient:
    return TestClient(create_app(dataclasses.replace(settings()), store), base_url='https://testserver', follow_redirects=False)


def test_the_login_page_follows_the_language_cookie(store: Store):
    # given
    c = client(store)

    # when
    c.cookies.set('skopax_lang', 'de')
    got = c.get('/login', headers=HTML)

    # then
    assert got.status_code == 200
    assert '<html lang="de">' in got.text
    assert 'Passwort' in got.text and 'Bei Skopax anmelden' in got.text and 'Password' not in got.text


def test_the_login_page_follows_the_browser_language_when_no_cookie_is_set(store: Store):
    # given
    c = client(store)

    # when
    got = c.get('/login', headers=HTML | {'Accept-Language': 'tr-TR,tr;q=0.9,en;q=0.5'})

    # then
    assert '<html lang="tr">' in got.text
    assert 'Skopax' in got.text and packed('tr', 'Log in') in got.text


def test_the_login_page_stays_english_for_english_and_unknown_languages(store: Store):
    # given
    c = client(store)

    # when
    plain = c.get('/login', headers=HTML)
    c.cookies.set('skopax_lang', 'en')
    english = c.get('/login', headers=HTML | {'Accept-Language': 'en-GB'})
    c.cookies.clear()
    unknown = c.get('/login', headers=HTML | {'Accept-Language': 'xx'})

    # then
    for got in (plain, english, unknown):
        assert 'Log in to Skopax' in got.text and 'Password' in got.text and '<html lang="en">' in got.text


def test_a_wrong_password_error_is_shown_in_the_chosen_language(store: Store):
    # given
    c = client(store)

    # when
    c.cookies.set('skopax_lang', 'fr')
    got = c.post('/login', data={'email': 'nobody@example.com', 'password': 'not the password'}, headers=HTML)

    # then
    assert 'E-mail ou mot de passe incorrect.' in got.text


def test_the_choice_prefers_the_cookie_and_reads_quality_values():
    # then
    assert pagetext.choose('skopax_lang=es', 'de') == 'es'
    assert pagetext.choose('', 'en;q=0.4,fr;q=0.9') == 'fr'
    assert pagetext.choose('', 'fr;q=0') == ''
    assert pagetext.choose('skopax_lang=; other=1', '') == ''


def test_a_custom_product_name_is_filled_back_into_the_translation(monkeypatch):
    # given
    monkeypatch.setattr(pagetext.brand, 'product', lambda: 'Acme')

    # when
    text = pagetext.shown('Log in to Acme', 'de')

    # then
    assert text == 'Bei Acme anmelden'


def test_hostile_language_inputs_fall_back_to_english(store: Store):
    # given
    c = client(store)
    hostile = ['"><script>alert(1)</script>', "de'; DROP", '../../etc/passwd', 'd' * 5000]

    # when
    pages = []
    for value in hostile:
        c.cookies.clear()
        c.cookies.set('skopax_lang', value)
        pages.append(c.get('/login', headers=HTML))
        c.cookies.clear()
        pages.append(c.get('/login', headers=HTML | {'Accept-Language': value}))

    # then
    for got in pages:
        assert got.status_code == 200
        assert '<html lang="en">' in got.text and 'Log in to Skopax' in got.text
        assert '<script>alert' not in got.text and 'DROP' not in got.text


def test_markup_in_a_pack_string_is_escaped_on_the_login_logout_and_message_pages(store: Store, monkeypatch):
    # given
    evil = '<img src=x onerror=alert(1)>"\''
    pack = dict(pagetext.held()['de'])
    for key in ('Log in to Skopax', 'Password', 'Log out of Skopax', 'Log out', 'Log in again', 'Back to the page', 'Wrong email or password.', 'The login could not be completed.'):
        pack[key] = evil
    monkeypatch.setattr(pagetext, 'held', lambda: {'de': pack})
    c = client(store)
    c.cookies.set('skopax_lang', 'de')

    # when
    login = c.post('/login', data={'email': 'nobody@example.com', 'password': 'wrong password value'}, headers=HTML)
    logout = c.get('/logout', headers=HTML)
    message = c.get('/login/sso', headers=HTML)

    # then
    for got in (login, logout, message):
        assert '<img src=x' not in got.text
    assert '&lt;img src=x onerror=alert(1)&gt;' in login.text
    assert '&lt;img src=x onerror=alert(1)&gt;' in logout.text
