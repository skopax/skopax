import re
import time
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass, field

from skopax import severity
from skopax.contract import HttpError, ReadError, Transport, Unreachable, anomaly, call
from skopax.kit.text import cut
from skopax.remote import PAGE_DEADLINE

NAME = 'Sentry'
CHECK = 'sentry'
SIG = 'sentry-issue'
DEFAULT_URL = 'https://sentry.io'
SLUG = re.compile(r'[A-Za-z0-9_-]{1,100}')
ISSUE_ID = re.compile(r'[0-9]{1,20}')
CURSOR = re.compile(r'[0-9A-Za-z:_-]{1,100}')
STAMP = re.compile(r'\d{4}-\d{2}-\d{2}T[0-9:.]{5,16}(?:Z|[+-]\d{2}:\d{2})?')
ENVIRONMENT = re.compile(r'[^\x00-\x1f\x7f&=#%?/\\]{1,64}')
ALLOW = re.compile(r'/api/0/organizations/[A-Za-z0-9_-]{1,100}/(?:projects/|releases/|issues/(?:[0-9]{1,20}/(?:events/latest/)?)?)')
PAGE = 100
PAGES = 3
PROJECT_PAGES = 10
MAX_PROJECTS = 100
MAX_ROWS = 300
MAX_CARDS = 50
TIMEOUT_S = 30
BUDGET_S = 200
TOOL_BUDGET_S = 100
TEST_BUDGET_S = 12
BODY_LIMIT = 8 * 1024 * 1024
TITLE_LIMIT = 200
CULPRIT_LIMIT = 150
TEXT_LIMIT = 300
FRAMES = 15
EXCEPTIONS = 3
MAX_PROJECT_NAMES = 20
MAX_PROJECT_SLUGS = 50
LEVELS = ('fatal', 'error', 'warning', 'info', 'debug')
DENIED_CODES = (401, 403)
TAGS = ('environment', 'release', 'level', 'transaction', 'handled', 'mechanism', 'runtime', 'browser', 'os')
RULES = {'window_hours': 1, 'volume_events': 100, 'crit_users': 20, 'new_events': 1}
RULE_HELP = {
    'window_hours': 'The window the checks look at, in hours (1 to 24). New and regressed issues, and the event counts, are read for this window.',
    'volume_events': 'An unresolved issue with at least this many events in the window gets a card, whatever its age.',
    'crit_users': 'A fatal issue is critical when this many users were hit in the window; below it is high.',
    'new_events': 'A new issue (first seen in the window) needs at least this many events in the window to get a card.',
}
KINDS = {'volume': 'errors up', 'regressed': 'regressed', 'new': 'new issue'}


class SentryError(ReadError):
    def __init__(self, reason: str, code: int | None = None, cause: Exception | None = None):
        super().__init__(code if code is not None else 502, reason)
        self.reason = reason
        self.code = code
        self.cause = cause

    @property
    def denied(self) -> bool:
        return self.code in DENIED_CODES


def slugs_of(raw: str) -> tuple[list[str], list[str]]:
    good, bad = [], []
    for part in (raw or '').split(','):
        item = part.strip()
        if item and SLUG.fullmatch(item):
            good.append(item)
        elif item:
            bad.append(item)
    return list(dict.fromkeys(good)), bad


def check_slug(value: str) -> str | None:
    return None if SLUG.fullmatch(value.strip()) else 'An organization slug has letters, digits, hyphens and underscores only, such as my-org.'


def check_projects(value: str) -> str | None:
    good, bad = slugs_of(value)
    if bad:
        return 'Project slugs have letters, digits, hyphens and underscores only, separated by commas.'
    return None if len(good) <= MAX_PROJECT_SLUGS else f'At most {MAX_PROJECT_SLUGS} project slugs.'


def check_environment(value: str) -> str | None:
    return None if not value.strip() or ENVIRONMENT.fullmatch(value.strip()) else 'An environment name has at most 64 printable characters and none of & = # % ? / \\.'


def whole(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(value, 0)
    if isinstance(value, str) and value.strip().isdecimal() and len(value.strip()) <= 15:
        return int(value.strip())
    return 0


def stamp(value: object) -> str:
    text = str(value or '')
    return text if STAMP.fullmatch(text) else ''


def next_cursor(headers: Mapping[str, str]) -> str | None:
    link = next((str(v) for k, v in headers.items() if str(k).lower() == 'link'), '')
    for part in re.split(r',\s*(?=<)', link):
        if 'rel="next"' in part and 'results="true"' in part:
            m = re.search(r'cursor="([^"]*)"', part)
            if m and CURSOR.fullmatch(m.group(1)):
                return m.group(1)
    return None


class Sentry:
    def __init__(self, url: str, org: str, token: str, transport: Transport, projects: str = '', environment: str = '', budget: float = BUDGET_S, clock=time.monotonic):
        self.url = (url or DEFAULT_URL).strip().rstrip('/')
        self.org = (org or '').strip()
        self.token = token or ''
        self.transport = transport
        self.wanted, self.bad = slugs_of(projects)
        self.environment = (environment or '').strip()
        self.clock = clock
        self.budget = budget
        self.deadline = clock() + budget

    @classmethod
    def of(cls, config: Mapping[str, str], transport: Transport, budget: float = BUDGET_S) -> 'Sentry':
        return cls(config.get('url') or '', config.get('organization') or '', config.get('token') or '', transport, config.get('projects') or '', config.get('environment') or '', budget)

    def problem(self) -> str | None:
        if not SLUG.fullmatch(self.org):
            return check_slug(self.org)
        if self.bad:
            return check_projects(','.join(self.bad))
        if len(self.wanted) > MAX_PROJECT_SLUGS:
            return check_projects(','.join(self.wanted))
        return check_environment(self.environment)

    def path(self, tail: str) -> str:
        return f'/api/0/organizations/{self.org}/{tail}'

    def get(self, path: str, params=()) -> tuple[object, Mapping[str, str]]:
        if not ALLOW.fullmatch(path):
            raise ValueError(f'sentry: GET {path} is not on the read-only allowlist')
        left = self.deadline - self.clock()
        if left <= 0:
            raise SentryError(f'GET {path}: the {self.budget:g} s budget is spent')
        query = urllib.parse.urlencode(list(params))
        url = self.url + path + ('?' + query if query else '')
        try:
            reply = call(self.transport, 'GET', url, {'Authorization': 'Bearer ' + self.token}, timeout=min(TIMEOUT_S, left / PAGE_DEADLINE), limit=BODY_LIMIT)
        except HttpError as e:
            raise SentryError(f'GET {path} HTTP {e.code}', e.code, e) from None
        except Unreachable as e:
            raise SentryError(f'GET {path} unreachable', cause=e) from None
        return reply.body, reply.headers

    def listed(self, path: str, params=(), pages: int = PAGES, rows: int = MAX_ROWS, stop=None) -> tuple[list[dict], bool]:
        found: list[dict] = []
        cursor = None
        size = 'limit' if path.endswith('/issues/') else 'per_page'
        for _ in range(pages):
            body, headers = self.get(path, list(params) + [(size, str(PAGE))] + ([('cursor', cursor)] if cursor else []))
            if not isinstance(body, list):
                raise SentryError(f'GET {path} answered without a list')
            got = [r for r in body if isinstance(r, dict)]
            found += got
            cursor = next_cursor(headers)
            if not cursor or not got:
                return found[:rows], len(found) > rows
            if stop is not None and stop(got[-1]):
                return found[:rows], False
            if len(found) >= rows:
                return found[:rows], True
        return found[:rows], True

    def one(self, path: str) -> dict:
        body, _ = self.get(path)
        if not isinstance(body, dict):
            raise SentryError(f'GET {path} answered without an object')
        return body


@dataclass
class Scope:
    ids: dict[str, str] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    total: int = 0
    cut: bool = False

    def params(self) -> list[tuple[str, str]]:
        return [('project', i) for i in self.ids.values()]

    def names(self) -> str:
        shown = list(self.ids)[:MAX_PROJECT_NAMES]
        return ', '.join(shown) + (', ...' if len(self.ids) > len(shown) else '')


def scope_of(client: Sentry) -> Scope:
    rows, more = client.listed(client.path('projects/'), [], PROJECT_PAGES, PROJECT_PAGES * PAGE)
    by_slug = {}
    for r in rows:
        slug, pid = r.get('slug'), str(r.get('id') or '')
        if isinstance(slug, str) and SLUG.fullmatch(slug) and ISSUE_ID.fullmatch(pid):
            by_slug[slug] = pid
    if client.wanted:
        chosen = {s: by_slug[s] for s in client.wanted if s in by_slug}
        return Scope(chosen, [s for s in client.wanted if s not in by_slug], len(chosen))
    ids = dict(list(by_slug.items())[:MAX_PROJECTS])
    return Scope(ids, [], len(by_slug), len(by_slug) > len(ids) or more)


def filters(client: Sentry, scope: Scope, hours: int) -> list[tuple[str, str]]:
    return scope.params() + [('statsPeriod', f'{hours}h')] + ([('environment', client.environment)] if client.environment else [])


def version_of(value: object) -> str:
    return cut(str(value or '').replace('@', ' '), 100)


def release_of(row: dict) -> str:
    for key in ('lastRelease', 'firstRelease'):
        got = row.get(key)
        if isinstance(got, dict) and isinstance(got.get('version'), str) and got['version']:
            return version_of(got['version'])
    return ''


def issue_of(row: dict, scope: Scope) -> dict | None:
    pid = str(row.get('id') or '')
    project = row.get('project') if isinstance(row.get('project'), dict) else {}
    slug = project.get('slug')
    if not ISSUE_ID.fullmatch(pid) or not isinstance(slug, str) or slug not in scope.ids:
        return None
    level = str(row.get('level') or '').lower()
    return {'id': pid, 'project': slug, 'title': cut(row.get('title') or '', TITLE_LIMIT), 'culprit': cut(row.get('culprit') or '', CULPRIT_LIMIT),
            'level': level if level in LEVELS else 'error', 'status': cut(row.get('status') or '', 30), 'substatus': cut(row.get('substatus') or '', 30),
            'first': stamp(row.get('firstSeen')), 'last': stamp(row.get('lastSeen')), 'events': whole(row.get('count')), 'users': whole(row.get('userCount')),
            **({'release': release_of(row)} if release_of(row) else {})}


def read_window(client: Sentry, scope: Scope, hours: int, rules: Mapping[str, float]) -> tuple[dict[str, dict], bool]:
    base = filters(client, scope, hours)
    floor = max(int(rules['volume_events']), 1)
    plan = (('new', f'is:unresolved firstSeen:-{hours}h', 'date', None), ('regressed', f'is:regressed lastSeen:-{hours}h', 'date', None),
            ('volume', f'is:unresolved lastSeen:-{hours}h', 'freq', lambda r: whole(r.get('count')) < floor))
    found: dict[str, dict] = {}
    partial = False
    for kind, query, sort, stop in plan:
        rows, more = client.listed(client.path('issues/'), base + [('query', query), ('sort', sort)], stop=stop)
        partial = partial or more
        for r in rows:
            i = issue_of(r, scope)
            if i is not None:
                held = found.setdefault(i['id'], i | {'kinds': ()})
                held['kinds'] += (kind,)
    return found, partial


def kinds_of(issue: dict, rules: Mapping[str, float]) -> tuple[str, ...]:
    held = set(issue.get('kinds', ()))
    out = []
    if 'volume' in held and issue['events'] >= max(int(rules['volume_events']), 1):
        out.append('volume')
    if 'regressed' in held:
        out.append('regressed')
    if 'new' in held and issue['events'] >= max(int(rules['new_events']), 1):
        out.append('new')
    return tuple(out)


def severity_of(level: str, kinds: tuple[str, ...], users: int, rules: Mapping[str, float]) -> str:
    if 'volume' in kinds:
        if level == 'fatal':
            return severity.CRIT if users >= rules['crit_users'] else severity.HIGH
        return {'warning': severity.WARN, 'info': severity.INFO, 'debug': severity.INFO}.get(level, severity.HIGH)
    return severity.INFO if level in ('info', 'debug') else severity.WARN


def card(issue: dict, kinds: tuple[str, ...], hours: int, rules: Mapping[str, float]) -> dict:
    sev = severity_of(issue['level'], kinds, issue['users'], rules)
    reasons = {'volume': f"{issue['events']} events in the last {hours} h passes {int(rules['volume_events'])}", 'regressed': 'it was resolved and came back',
               'new': 'first seen in the window'}
    culprit = f" in {issue['culprit']}" if issue['culprit'] else ''
    what = (f"Sentry {issue['level']} issue in project {issue['project']}: {issue['title']}{culprit}. First seen {issue['first'] or '?'}, last seen {issue['last'] or '?'}. "
            f"{issue['events']} events and {issue['users']} users in the last {hours} h. Why a card: {'; '.join(reasons[k] for k in kinds)}.")
    label = KINDS[kinds[0]]
    short = f"{sev.upper()} {issue['project']} {label}: {issue['title'][:80]} \u00b7 {issue['events']} events"
    x = anomaly(CHECK, SIG, '-', issue['project'], issue['id'], sev, issue['events'], None, None, '', label, what, 3, short)
    x['ranKey'] = f"{CHECK}:{issue['id']}"
    x['issueId'] = issue['id']
    x['users'] = issue['users']
    return x


def cards_of(found: dict[str, dict], hours: int, rules: Mapping[str, float]) -> tuple[list[dict], bool]:
    cards = []
    for issue in found.values():
        kinds = kinds_of(issue, rules)
        if kinds:
            cards.append(card(issue, kinds, hours, rules))
    cards.sort(key=lambda c: (-severity.rank(c['sev']), -c['now'], c['key']))
    return cards[:MAX_CARDS], len(cards) > MAX_CARDS


def link_for(card_: Mapping, url: str, org: str) -> list[dict] | None:
    base = (url or DEFAULT_URL).rstrip('/')
    issue = str(card_.get('issueId') or '')
    if card_.get('src') != CHECK or card_.get('sig') != SIG or not base.startswith('https://') or not ISSUE_ID.fullmatch(issue) or not SLUG.fullmatch(org or ''):
        return None
    return [dict(label='Sentry issue', url=f'{base}/organizations/{org}/issues/{issue}/')]


def issue_link(client: Sentry, issue_id: str) -> str:
    found = link_for({'src': CHECK, 'sig': SIG, 'issueId': issue_id}, client.url, client.org)
    return found[0]['url'] if found else ''


def tag_rows(event: dict) -> dict:
    out = {}
    for t in event.get('tags') if isinstance(event.get('tags'), list) else []:
        if isinstance(t, dict) and t.get('key') in TAGS and isinstance(t.get('value'), str):
            out[t['key']] = cut(t['value'], 100)
    return out


def frame_view(f: dict) -> dict:
    row = {'file': cut(f.get('filename') or f.get('absPath') or '', CULPRIT_LIMIT), 'function': cut(f.get('function') or '', 100), 'line': whole(f.get('lineNo'))}
    return {k: v for k, v in row.items() if v} | {'inApp': f.get('inApp') is True}


def event_view(event: dict) -> dict:
    exceptions, message = [], ''
    for entry in event.get('entries') if isinstance(event.get('entries'), list) else []:
        if not isinstance(entry, dict):
            continue
        data = entry.get('data') if isinstance(entry.get('data'), dict) else {}
        if entry.get('type') == 'exception':
            for v in (data.get('values') if isinstance(data.get('values'), list) else [])[-EXCEPTIONS:]:
                if not isinstance(v, dict):
                    continue
                trace = v.get('stacktrace') if isinstance(v.get('stacktrace'), dict) else {}
                frames = [f for f in (trace.get('frames') if isinstance(trace.get('frames'), list) else []) if isinstance(f, dict)]
                exceptions.append({'type': cut(v.get('type') or '', 100), 'value': cut(v.get('value') or '', TEXT_LIMIT), 'frames': [frame_view(f) for f in frames[-FRAMES:]],
                                   'framesTotal': len(frames)})
        elif entry.get('type') == 'message':
            message = cut(data.get('formatted') or data.get('message') or '', TEXT_LIMIT)
    release = event.get('release') if isinstance(event.get('release'), dict) else {}
    out = {'eventId': cut(event.get('eventID') or event.get('id') or '', 64), 'created': stamp(event.get('dateCreated')), 'platform': cut(event.get('platform') or '', 30),
           'release': version_of(release.get('version')), 'message': message, 'tags': tag_rows(event), 'exceptions': exceptions}
    return {k: v for k, v in out.items() if v not in ('', {}, [])}


def read_issues(client: Sentry, scope: Scope, args: dict) -> dict:
    hours, limit = args['hours'], args['limit']
    params = filters(client, scope, hours) + [('query', args['query']), ('sort', args['sort'])]
    rows, more = client.listed(client.path('issues/'), params, pages=1, rows=limit)
    out = []
    for r in rows:
        i = issue_of(r, scope)
        if i is not None:
            out.append(i | {'link': issue_link(client, i['id'])})
    return {'project': args['project'] or scope.names(), 'window': f'{hours}h', 'query': args['query'], 'issues': out, 'more': more}


def read_issue(client: Sentry, scope: Scope, issue_id: str) -> dict:
    try:
        row = client.one(client.path(f'issues/{issue_id}/'))
    except SentryError as e:
        if e.code == 404:
            raise ReadError(404, 'that issue was not found, or the token cannot see it') from None
        raise
    i = issue_of(row, scope)
    if i is None:
        raise ReadError(403, 'that issue is outside the projects this instance reads')
    try:
        event = client.one(client.path(f'issues/{issue_id}/events/latest/'))
    except SentryError as e:
        if e.code != 404:
            raise
        event = {}
    return {'issue': i | {'link': issue_link(client, issue_id)}, 'latestEvent': event_view(event)}


def read_releases(client: Sentry, scope: Scope, args: dict) -> dict:
    rows, more = client.listed(client.path('releases/'), scope.params(), pages=1, rows=args['limit'])
    out = []
    for r in rows:
        slugs = [p.get('slug') for p in (r.get('projects') if isinstance(r.get('projects'), list) else []) if isinstance(p, dict) and p.get('slug') in scope.ids]
        if not slugs or not isinstance(r.get('version'), str):
            continue
        deploy = r.get('lastDeploy') if isinstance(r.get('lastDeploy'), dict) else {}
        row = {'version': version_of(r['version']), 'created': stamp(r.get('dateCreated')), 'released': stamp(r.get('dateReleased')), 'newIssues': whole(r.get('newGroups')),
               'projects': slugs, 'deployed': stamp(deploy.get('dateFinished')), 'deployEnvironment': cut(deploy.get('environment') or '', 64)}
        out.append({k: v for k, v in row.items() if v not in ('', 0, None)})
    return {'projects': args['project'] or scope.names(), 'releases': out, 'more': more}
