from pathlib import Path

from skopax import guardmeasure, messages, tunables
from skopax.ai import compat_ai

DOCS = Path(__file__).resolve().parent.parent / 'docs'
PAGE = DOCS / 'local-models.md'


def test_the_local_model_page_is_ascii_and_linked_from_the_index_and_the_connection_docs():
    # when
    text = PAGE.read_text(encoding='utf-8')

    # then
    assert text.isascii() and text.startswith('# Run Skopax on a local model')
    assert '(local-models.md)' in (DOCS / 'README.md').read_text(encoding='utf-8')
    assert '(local-models.md)' in (DOCS / 'configuration.md').read_text(encoding='utf-8')


def test_the_setting_and_the_commands_the_page_names_exist():
    # given
    text = PAGE.read_text(encoding='utf-8')
    keys = {t.key for t in tunables.registry()}
    options = {o for a in guardmeasure.parser()._actions for o in a.option_strings}

    # then
    assert 'core.allow-private-ai' in text and 'core.allow-private-ai' in keys
    assert all(o in text and o in options for o in ('--endpoint', '--endpoint-model', '--allow-private', '--samples'))
    assert '--enable-auto-tool-choice' in text and '--tool-call-parser hermes' in text and 'OLLAMA_CONTEXT_LENGTH' in text


def test_a_price_of_zero_the_page_asks_for_is_accepted():
    # when
    found = compat_ai.price(0)

    # then
    assert found == 0.0


def test_the_page_uses_the_labels_and_texts_of_the_admin_form_and_the_connection_test():
    # given
    text = PAGE.read_text(encoding='utf-8')
    form = (Path(__file__).resolve().parent.parent / 'skopax' / 'web' / 'static' / 'aiuses.js').read_text(encoding='utf-8')
    labels = ('Add compatible connection', 'Base URL', 'Uses tools', 'Reads images', 'Who does what')

    # then
    assert all(label in text and label in form for label in labels[:4]) and labels[4] in text
    assert messages.MESSAGES['compat.test_tools'] in text and messages.MESSAGES['compat.test_no_tools'] in text
    assert '0.0.0.0' not in text and 'internal: true' in text and '--api-key' not in text
