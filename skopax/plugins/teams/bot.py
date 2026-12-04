import hashlib
import re
import threading
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass

from skopax.contract import Context, HttpError, call
from skopax.messages import msg
from skopax.remote import Unreachable
from skopax.plugins.teams import cards

TIMEOUT_S = 8
PRESS_TIMEOUT_S = 3
DEFAULT_SERVICE = 'https://smba.trafficmanager.net/teams/'
LOGIN = 'https://login.microsoftonline.com'
SCOPE = 'https://api.botframework.com/.default'
REFRESH_MARGIN_S = 300
RETRY_AFTER_MAX_S = 3600
TOKEN_SLOTS = 200
PLUGIN_ID = 'teams'
THREAD_MARK = ';messageid='
GUID = re.compile(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}')
CHANNEL_ID = re.compile(r'19:[A-Za-z0-9_-]{1,100}@thread\.(?:tacv2|skype)')
LINK_HOSTS = ('teams.microsoft.com', 'teams.cloud.microsoft', 'teams.microsoft.us', 'gov.teams.microsoft.us', 'dod.teams.microsoft.us')
SERVICE_HOSTS = ('smba.trafficmanager.net',)
SERVICE_SUFFIXES = ('.teams.microsoft.com', '.teams.microsoft.us')
SERVICE_PATH = re.compile(r'(?:/[A-Za-z0-9_-]{1,40}){0,3}')
ID_PART = re.compile(r'[A-Za-z0-9:@;=._-]{1,512}')
ACTIVITY_PART = re.compile(r'[A-Za-z0-9._-]{1,128}')
LINK_MAX = 2000
SAFE_PATH = ':@;='
REF_KEYS = ('service', 'conversation', 'activity')
KEYS = ('app-id', 'tenant-id', 'client-secret', 'channel-link')


class LinkError(ValueError):
    pass


@dataclass(frozen=True)
class Channel:
    channel: str
    group: str
    tenant: str


class Refused(Exception):
    def __init__(self, status: int, reason: str, final: bool, wait: int | None = None):
        super().__init__(reason)
        self.wait = wait
        self.status = status
        self.reason = reason
        self.final = final


def guid_problem(label: str):
    def check(value: str) -> str | None:
        return None if GUID.fullmatch(value.strip()) else msg('teams.bot.guid', field=label)

    return check


def parse_channel_link(text: object) -> Channel:
    raw = str(text or '').strip()
    wrong = LinkError(msg('teams.bot.channel_link'))
    if not raw or len(raw) > LINK_MAX:
        raise wrong
    try:
        parts = urllib.parse.urlsplit(raw)
        host = parts.hostname or ''
        port = parts.port
    except ValueError:
        raise wrong from None
    if parts.scheme != 'https' or host not in LINK_HOSTS or '@' in parts.netloc or port not in (None, 443):
        raise wrong
    path = [p for p in parts.path.split('/') if p]
    if len(path) < 3 or path[0] != 'l' or path[1] != 'channel':
        raise wrong
    channel = urllib.parse.unquote(path[2])
    query = urllib.parse.parse_qs(parts.query)
    group = (query.get('groupId') or [''])[0]
    tenant = (query.get('tenantId') or [''])[0]
    if not CHANNEL_ID.fullmatch(channel) or not GUID.fullmatch(group) or not GUID.fullmatch(tenant):
        raise wrong
    return Channel(channel, group.lower(), tenant.lower())


def channel_problem(value: str) -> str | None:
    try:
        parse_channel_link(value)
    except LinkError:
        return msg('teams.bot.channel_link')
    return None


def service_of(text: object) -> str | None:
    raw = str(text or '').strip() or DEFAULT_SERVICE
    try:
        parts = urllib.parse.urlsplit(raw)
        host = (parts.hostname or '').lower()
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != 'https' or port is not None or '@' in parts.netloc or parts.query or parts.fragment:
        return None
    if not (host in SERVICE_HOSTS or (host.startswith('smba.') and host.endswith(SERVICE_SUFFIXES))):
        return None
    base = parts.path.rstrip('/')
    if not SERVICE_PATH.fullmatch(base):
        return None
    return f'https://{host}{base}'


def service_problem(value: str) -> str | None:
    return None if service_of(value) else msg('teams.bot.service_url')


def config_of(ctx: Context) -> Mapping[str, str]:
    return ctx.instance.config if ctx.instance is not None else {}


def is_bot(config: Mapping[str, str]) -> bool:
    return str(config.get('method') or 'webhook') == 'bot'


def problem(config: Mapping[str, str]) -> str | None:
    if any(not str(config.get(k) or '').strip() for k in KEYS):
        return msg('teams.bot.unready')
    if not GUID.fullmatch(str(config['app-id']).strip()) or not GUID.fullmatch(str(config['tenant-id']).strip()) or service_of(config.get('service-url')) is None:
        return msg('teams.bot.unready')
    try:
        found = parse_channel_link(config['channel-link'])
    except LinkError:
        return msg('teams.bot.channel_link')
    if found.tenant != str(config['tenant-id']).strip().lower():
        return msg('teams.bot.channel_tenant')
    return None


def link_of(config: Mapping[str, str]) -> str:
    return str(config.get('channel-link') or '').strip() if is_bot(config) else str(config.get('webhook') or '').strip()


class Tokens:
    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._held: dict[tuple[str, str], tuple[str, str, float]] = {}

    def get(self, slot: tuple[str, str], digest: str, now: float) -> str | None:
        with self._guard:
            held = self._held.get(slot)
            return held[1] if held is not None and held[0] == digest and now < held[2] else None

    def put(self, slot: tuple[str, str], digest: str, token: str, until: float) -> None:
        with self._guard:
            self._held.pop(slot, None)
            self._held[slot] = (digest, token, until)
            while len(self._held) > TOKEN_SLOTS:
                del self._held[next(iter(self._held))]

    def drop(self, slot: tuple[str, str]) -> None:
        with self._guard:
            self._held.pop(slot, None)

    def keep_only(self, plugin: str, names: set[str]) -> None:
        with self._guard:
            for slot in [s for s in self._held if s[0] == plugin and s[1] not in names]:
                del self._held[slot]

    def clear(self) -> None:
        with self._guard:
            self._held.clear()


TOKENS = Tokens()


def refusal(error: HttpError, final: str = '') -> Refused:
    code = error.code
    if final:
        return Refused(code, final, True)
    if code == 401:
        return Refused(code, msg('teams.bot.unauthorized'), True)
    if code == 403:
        return Refused(code, msg('teams.bot.not_in_team'), True)
    if code == 404:
        return Refused(code, msg('teams.bot.channel_gone'), True)
    if code == 429:
        asked = str(error.headers.get('retry-after') or '').strip()
        seconds = min(int(asked), RETRY_AFTER_MAX_S) if asked.isdigit() else None
        return Refused(code, msg('teams.bot.limited', seconds=seconds) if seconds is not None else msg('teams.bot.limited_plain'), False, seconds)
    if code >= 500 or code == 408:
        return Refused(code, msg('teams.bot.unavailable', status=code), False)
    return Refused(code, msg('teams.bot.refused', status=code), True)


def slot_of(ctx: Context) -> tuple[str, str]:
    return PLUGIN_ID, ctx.instance.name if ctx.instance is not None else '-'


def forget_gone(ctx: Context) -> None:
    try:
        TOKENS.keep_only(PLUGIN_ID, {p.info.name for p in ctx.peers(PLUGIN_ID)})
    except Exception:
        return


def token_of(ctx: Context, config: Mapping[str, str], timeout: float = TIMEOUT_S) -> str:
    app, tenant, secret = (str(config.get(k) or '').strip() for k in ('app-id', 'tenant-id', 'client-secret'))
    slot = slot_of(ctx)
    digest = hashlib.sha256('\0'.join((app, tenant, secret)).encode()).hexdigest()
    held = TOKENS.get(slot, digest, ctx.now)
    if held is not None:
        return held
    forget_gone(ctx)
    form = urllib.parse.urlencode({'grant_type': 'client_credentials', 'client_id': app, 'client_secret': secret, 'scope': SCOPE}).encode('ascii')
    headers = {'Accept': 'application/json', 'Content-Type': 'application/x-www-form-urlencoded'}
    try:
        reply = ctx.http()('POST', f'{LOGIN}/{urllib.parse.quote(tenant, safe="")}/oauth2/v2.0/token', headers, form, timeout)
    except HttpError as e:
        if e.code in (400, 401, 403):
            raise Refused(e.code, msg('teams.bot.sign_in', status=e.code), True) from None
        raise refusal(e) from None
    except Unreachable:
        raise Refused(0, msg('teams.bot.unreachable'), False) from None
    body = reply.body if isinstance(reply.body, dict) else {}
    token = body.get('access_token')
    expires = body.get('expires_in')
    if not isinstance(token, str) or not token or isinstance(expires, bool) or not isinstance(expires, (int, float)):
        raise Refused(0, msg('teams.bot.sign_in_empty'), False)
    TOKENS.put(slot, digest, token, ctx.now + max(0.0, float(expires) - REFRESH_MARGIN_S))
    return token


def request(ctx: Context, method: str, url: str, body: dict | None, timeout: float = TIMEOUT_S) -> object:
    config = config_of(ctx)
    for again in (True, False):
        headers = {'Authorization': f'Bearer {token_of(ctx, config, timeout)}'}
        try:
            return call(ctx.http(), method, url, headers, body=body, timeout=timeout).body
        except HttpError as e:
            if e.code == 401:
                TOKENS.drop(slot_of(ctx))
                if again:
                    continue
            raise refusal(e) from None
        except Unreachable:
            raise Refused(0, msg('teams.bot.unreachable'), False) from None
    raise Refused(401, msg('teams.bot.unauthorized'), True)


def failed(e: Refused) -> dict:
    out = {'ok': False, 'status': e.status, 'reason': e.reason} | ({'wait': e.wait} if e.wait is not None else {})
    return out if not e.final else {**out, 'retry': False}


def sendable_config(ctx: Context) -> tuple[Mapping[str, str], str]:
    config = config_of(ctx)
    found = problem(config)
    if found is not None:
        raise Refused(0, found, True)
    return config, service_of(config.get('service-url')) or ''


def post(ctx: Context, message: dict) -> dict:
    try:
        config, service = sendable_config(ctx)
        found = parse_channel_link(config['channel-link'])
        tenant = str(config['tenant-id']).strip()
        body = {'isGroup': True, 'bot': {'id': str(config['app-id']).strip()}, 'tenantId': tenant,
                'channelData': {'channel': {'id': found.channel}, 'tenant': {'id': tenant}}, 'activity': cards.render(message)}
        answer = request(ctx, 'POST', f'{service}/v3/conversations', body)
    except Refused as e:
        return failed(e)
    conversation, activity = (answer.get('id'), answer.get('activityId')) if isinstance(answer, dict) else (None, None)
    out = {'ok': True, 'status': 200}
    if isinstance(conversation, str) and isinstance(activity, str) and conversation and activity:
        out['ref'] = {'service': service, 'conversation': conversation, 'activity': activity}
    return out


def ref_parts(ref: object) -> tuple[str, str, str]:
    if not isinstance(ref, dict) or set(ref) != set(REF_KEYS) or any(not isinstance(ref[k], str) for k in REF_KEYS):
        raise Refused(0, msg('teams.bot.ref_bad'), True)
    service = service_of(ref['service']) if ref['service'].strip() else None
    conversation, activity = ref['conversation'], ref['activity']
    if service is None or not ID_PART.fullmatch(conversation) or '..' in conversation or not ACTIVITY_PART.fullmatch(activity) or not activity.strip('.'):
        raise Refused(0, msg('teams.bot.ref_bad'), True)
    if THREAD_MARK not in conversation:
        conversation = f'{conversation}{THREAD_MARK}{activity}'
    return service, urllib.parse.quote(conversation, safe=SAFE_PATH), activity


def update(ctx: Context, ref: object, message: dict) -> dict:
    try:
        service, conversation, activity = ref_parts(ref)
        sendable_config(ctx)
        request(ctx, 'PUT', f'{service}/v3/conversations/{conversation}/activities/{activity}', {**cards.render(message), 'id': activity})
    except Refused as e:
        return failed(e)
    return {'ok': True, 'status': 200}


def reply(ctx: Context, ref: object, text: str, buttons: dict | None = None) -> dict:
    try:
        service, conversation, activity = ref_parts(ref)
        sendable_config(ctx)
        body = {'type': 'message', 'text': str(text), 'replyToId': activity} if not buttons else {**cards.reply_card(str(text), buttons), 'replyToId': activity}
        answer = request(ctx, 'POST', f'{service}/v3/conversations/{conversation}/activities', body)
    except Refused as e:
        return failed(e)
    out = {'ok': True, 'status': 200}
    posted = answer.get('id') if isinstance(answer, dict) else None
    if isinstance(posted, str) and posted:
        out['ref'] = {'service': service, 'conversation': urllib.parse.unquote(conversation), 'activity': posted}
    return out


def warm(ctx: Context) -> dict:
    try:
        sendable_config(ctx)
        token_of(ctx, config_of(ctx), PRESS_TIMEOUT_S)
    except Refused as e:
        return failed(e)
    return {'ok': True, 'status': 200}


def field(answer: dict, name: str) -> str:
    return answer[name].strip() if isinstance(answer.get(name), str) else ''


def member(ctx: Context, service: str, conversation: str, person: str) -> dict:
    try:
        checked = service_of(service) if isinstance(service, str) and service.strip() else None
        if checked is None or not GUID.fullmatch(str(person)) or not ID_PART.fullmatch(str(conversation)) or '..' in conversation:
            raise Refused(0, msg('teams.bot.ref_bad'), True)
        sendable_config(ctx)
        answer = request(ctx, 'GET', f'{checked}/v3/conversations/{urllib.parse.quote(conversation, safe=SAFE_PATH)}/members/{person}', None, PRESS_TIMEOUT_S)
    except Refused as e:
        return failed(e)
    if not isinstance(answer, dict):
        return {'ok': False, 'status': 0, 'reason': msg('teams.bot.refused', status=0), 'retry': False}
    return {'ok': True, 'status': 200, 'email': field(answer, 'email'), 'upn': field(answer, 'userPrincipalName'), 'role': field(answer, 'userRole').lower(), 'tenant': field(answer, 'tenantId').lower(),
            'aad': field(answer, 'aadObjectId').lower(), 'name': field(answer, 'name')}
