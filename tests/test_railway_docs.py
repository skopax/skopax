import re
from pathlib import Path

import skopax

ROOT = Path(__file__).resolve().parent.parent


def read(rel: str) -> str:
    path = ROOT / rel
    return path.read_text(encoding='utf-8') if path.is_file() else ''


def flat(rel: str) -> str:
    return ' '.join(read(rel).split())


def test_the_railway_page_exists_is_ascii_and_is_linked_from_the_readme_and_the_docs_index():
    # given
    page = read('docs/railway.md')

    # then
    assert page and page.isascii()
    assert '(docs/railway.md)' in read('README.md')
    assert '(railway.md)' in read('docs/README.md') and '](railway.md#publish-as-a-template)' in read('docs/README.md')


def test_the_railway_page_uses_the_port_and_health_path_of_the_dockerfile_and_pins_the_current_image():
    # given
    dockerfile = read('Dockerfile')
    port = re.search(r'^EXPOSE (\d+)$', dockerfile, re.MULTILINE)[1]
    health = re.search(r"c\.request\('GET', '(/[^']+)'\)", dockerfile)[1]
    text = flat('docs/railway.md')

    # then
    assert f'`{port}`' in text and health in text
    assert f'--port", "{port}"' in dockerfile
    assert f'ghcr.io/skopax/skopax:{skopax.__version__}' in text
    assert 'ghcr.io/skopax/skopax:latest' not in text
    assert 'not `latest`' in text


def test_the_railway_page_names_the_variables_the_proxy_and_the_secret_key_rules():
    # given
    text = flat('docs/railway.md')

    # then
    for said in ('${{MongoDB.MONGO_URL}}', '${{RAILWAY_PUBLIC_DOMAIN}}', '`MONGO_URI`', '`SKOPAX_BASE_URL`', '`SKOPAX_SECRET_KEY`', '`FORWARDED_ALLOW_IPS`',
                 'https://${{RAILWAY_PUBLIC_DOMAIN}}', 'one replica', 'Keep that key', 'cannot open the integration secrets sealed with the old one',
                 'secret(64', 'Publish as a template', 'mongodump'):
        assert said in text, said
    assert 'FORWARDED_ALLOW_IPS=*' not in text and 'FORWARDED_ALLOW_IPS="*"' not in text
    assert re.findall(r'\bSKOPAX_SECRET_KEY=(?!\$\{\{)\S+', text) == []


def test_the_railway_page_orders_the_proxy_steps_and_warns_about_over_trust_and_forks():
    # given
    text = flat('docs/railway.md')

    # then
    assert 'Deploy, visit, then trust the proxy' in text and 'all visitors share one login limit' in text
    assert 'Prefer listing the individual addresses you saw' in text and 'through the public domain' in text
    assert 'not defined in the template' in text and 'by hand; the repository holds no Railway config file' in text
