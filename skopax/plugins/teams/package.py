import io
import json
import uuid
import zipfile

from skopax.kit import brandmark
from skopax.messages import msg

SCHEMA_VERSION = '1.25'
SCHEMA = f'https://developer.microsoft.com/json-schemas/teams/v{SCHEMA_VERSION}/MicrosoftTeams.schema.json'
NAMESPACE = uuid.UUID('6f1c2a4e-3b7d-5c90-8e21-4d5a7b9c0e13')
COLOR_SIZE = 192
OUTLINE_SIZE = 32
NAME_MAX = 30
FULL_MAX = 100
SHORT_MAX = 80
LONG_MAX = 4000
FILE_DATE = (2026, 1, 1, 0, 0, 0)


def build_id(app_id: str) -> str:
    return str(uuid.uuid5(NAMESPACE, f'skopax-teams-app:{app_id.strip().lower()}'))


def manifest(app_id: str, buttons: bool = False) -> dict:
    name = msg('routes.bot_pkg_title')[:NAME_MAX]
    site = brandmark.SITE
    return {
        '$schema': SCHEMA, 'manifestVersion': SCHEMA_VERSION, 'version': '1.1.0', 'id': build_id(app_id),
        'developer': {'name': name, 'websiteUrl': site, 'privacyUrl': site, 'termsOfUseUrl': site},
        'name': {'short': name, 'full': msg('routes.bot_pkg_name')[:FULL_MAX]},
        'description': {'short': msg('routes.bot_pkg_short')[:SHORT_MAX], 'full': msg('routes.bot_pkg_full')[:LONG_MAX]},
        'icons': {'color': 'color.png', 'outline': 'outline.png'}, 'accentColor': brandmark.ACCENT,
        'bots': [{'botId': app_id.strip(), 'scopes': ['team'], 'isNotificationOnly': not buttons}],
    }


def build(app_id: str, buttons: bool = False) -> bytes:
    files = (('manifest.json', json.dumps(manifest(app_id, buttons), indent=2).encode()), ('color.png', brandmark.icon(COLOR_SIZE, False)), ('outline.png', brandmark.icon(OUTLINE_SIZE, True)))
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            info = zipfile.ZipInfo(name, FILE_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return out.getvalue()
