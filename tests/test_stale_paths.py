import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARROW = r'(?:>|&gt;|\\u203a|' + chr(0x203a) + ')'
OTHER_APPS = r'(?:IAM|Property|Access and security|User Management|Service accounts|Container column)'
STALE = [
    ('an Admin path', re.compile(rf'\bAdmin\s*{ARROW}(?!\s*{OTHER_APPS})')),
    ('the old Connect path to Integrations', re.compile(rf'\bConnect\s*{ARROW}\s*Integrations')),
    ('a Preferences path', re.compile(rf'\bPreferences\s*{ARROW}')),
    ('an Actions path to the Investigator', re.compile(rf'\bActions\s*{ARROW}\s*Investigator')),
    ('the Admin or Features tab', re.compile(r'\b(?:the )?(?:Admin|Features) (?:tab|page)\b')),
    ('a place called Admin', re.compile(r'\b(?:in|under|on|to|from) Admin\b(?!,\s*(?:Property|Access and|User Management|Container)|\s*(?:role|API|>|&gt;))')),
    ('the Preferences page', re.compile(r'\b(?:the )?Preferences (?:page|tab)\b')),
]
THIRD_PARTY = ('skopax/plugins/ga4', 'skopax/plugins/gtm', 'skopax/plugins/google_ads', 'skopax/plugins/crashlytics', 'skopax/plugins/app_stores')


def sources() -> list[Path]:
    found = [ROOT / 'README.md']
    found += sorted((ROOT / 'docs').glob('*.md'))
    found += sorted((ROOT / 'examples').rglob('README.md'))
    found += sorted((ROOT / 'skopax').rglob('*.py'))
    found += sorted((ROOT / 'skopax' / 'web' / 'static').glob('*.js'))
    found += [ROOT / 'skopax' / 'web' / 'template.html']
    return [p for p in found if not (set(p.parts) & {'node_modules', '__pycache__'}) and not str(p.relative_to(ROOT)).startswith(THIRD_PARTY)]


def locale_texts() -> list[tuple[str, str]]:
    out = []
    for path in sorted((ROOT / 'skopax' / 'locale').glob('*/*.json')):
        data = json.loads(path.read_text(encoding='utf-8'))
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                stack.extend(node.keys())
                stack.extend(node.values())
            elif isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, str):
                out.append((str(path.relative_to(ROOT)), node))
    return out


def hits(text: str) -> list[str]:
    return [f'{name}: {text[max(0, m.start() - 30):m.end() + 40]!r}' for name, rule in STALE for m in rule.finditer(text)]


def test_no_doc_message_or_page_text_names_a_path_that_no_longer_exists():
    # given
    found = []

    # when
    for path in sources():
        found += [f'{path.relative_to(ROOT)}: {hit}' for hit in hits(path.read_text(encoding='utf-8'))]

    # then
    assert found == []


def test_no_language_pack_text_names_a_path_that_no_longer_exists():
    # given
    texts = locale_texts()

    # when
    found = [f'{where}: {hit}' for where, text in texts for hit in hits(text)]

    # then
    assert len(texts) > 1000
    assert found == []


def test_the_check_recognises_the_paths_it_is_meant_to_stop():
    # given
    stale = ['Admin \u203a Features', 'saved in Admin > Settings', 'Connect \u203a Integrations', 'Connect &gt; Integrations', 'Change it in Preferences > Email', 'Resume under Actions \u203a Investigator',
             'turned off in Admin', 'the Features tab']
    fine = ['Settings \u203a Integrations', 'IAM & Admin > Service accounts', 'Admin, Property access management', 'the Admin role', 'GET /api/admin/plugins', 'Settings > You > Email']

    # when
    caught = [text for text in stale if hits(text)]
    quiet = [text for text in fine if not hits(text)]

    # then
    assert caught == stale
    assert quiet == fine
