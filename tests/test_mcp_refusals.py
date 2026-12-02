import logging

import pytest

from skopax import clock as clocks
from skopax.mcpauth import Forbidden, McpAuth, McpUser
from skopax.mcpserver import RefusalLog
from skopax.messages import msg
from skopax.oidc import AuthError
from skopax.signin import Refused
from skopax.store import Store
from skopax.users import Users
from tests.conftest import AUTH
from tests.sso_kit import FakeIdp, app_client
from tests.test_mcp_identity import ALICE, BOB, DANA, NINA, PAUL, SETTINGS, Clock, challenge, mcp_settings, mint, rpc

SSO = '/api/admin/sso'
SUB = 'subject-4471'
STRICT = {'key': 'sso.require-verified-email', 'value': 'true'}


def local_account(store: Store, idp: FakeIdp):
    Users(store.db).create(ALICE, 'Alice', 'operator')
    return {}, mint(idp, email=ALICE, sub=SUB, email_verified=True)


def disabled_account(store: Store, idp: FakeIdp):
    users = Users(store.db)
    users.create(NINA, 'Nina', 'operator', source='sso')
    users.update(NINA, {'disabled': True})
    return {}, mint(idp, email=NINA, sub=SUB)


CASES = {
    'no-email': (lambda store, idp: ({}, mint(idp, email=None, sub=SUB)), 'mcp.no_email'),
    'unverified': (lambda store, idp: ({}, mint(idp, email=DANA, sub=SUB, email_verified=False)), 'mcp.unverified'),
    'local-account': (local_account, 'mcp.local_account'),
    'disabled': (disabled_account, 'mcp.disabled'),
    'not-added': (lambda store, idp: ({'sso_new_accounts': 'added-only'}, mint(idp, email=DANA, sub=SUB, email_verified=True)), 'mcp.not_allowed'),
    'domain': (lambda store, idp: ({'sso_allowed_domains': ('example.org',)}, mint(idp, email=DANA, sub=SUB, email_verified=True)), 'mcp.not_allowed'),
    'unconfirmed': (lambda store, idp: ({'sso_new_accounts': 'added-only'}, mint(idp, email=DANA, sub=SUB, email_verified=False)), 'mcp.unconfirmed_false'),
}


def refused(store: Store, kind: str, **extra):
    idp = FakeIdp()
    over, bearer = CASES[kind][0](store, idp)
    client = app_client(store, idp, mcp_settings(idp, **over | extra))
    return idp, client, bearer


@pytest.mark.parametrize('kind', list(CASES))
def test_a_refused_mcp_token_logs_its_kind_and_who_it_was_and_never_the_token(store: Store, caplog, kind: str):
    # given
    idp, client, bearer = refused(store, kind)

    # when
    with caplog.at_level(logging.INFO), client as c:
        res = rpc(c, 'tools/list', bearer)

    # then
    lines = [r.getMessage() for r in caplog.records if 'mcp token refused' in r.getMessage()]
    assert res.status_code == 403 and len(lines) == 1, lines
    assert f'kind="{kind}"' in lines[0] and f'sub="{SUB}"' in lines[0], lines
    assert bearer not in caplog.text and 'Forbidden' not in lines[0]
    if kind != 'no-email':
        assert 'email="' in lines[0]


def test_a_missing_required_role_logs_role_missing_with_the_subject_and_email(store: Store, caplog):
    # given
    idp = FakeIdp()
    client = app_client(store, idp, mcp_settings(idp))
    bearer = mint(idp, email=PAUL, sub=SUB, roles=('PUBLIC',), secret_claim='aaaa-bbbb-cccc')

    # when
    with caplog.at_level(logging.INFO), client as c:
        res = rpc(c, 'tools/list', bearer)

    # then
    lines = [r.getMessage() for r in caplog.records if 'mcp token refused' in r.getMessage()]
    assert res.status_code == 403 and len(lines) == 1
    assert 'kind="role-missing"' in lines[0] and f'sub="{SUB}"' in lines[0] and f'email="{PAUL}"' in lines[0], lines
    assert bearer not in caplog.text and 'aaaa-bbbb-cccc' not in caplog.text


def test_a_token_claim_with_control_characters_cannot_split_the_log_line(store: Store, caplog):
    # given
    idp = FakeIdp()
    client = app_client(store, idp, mcp_settings(idp))
    bearer = mint(idp, email=PAUL, sub='a\nmcp token refused: kind fake', roles=('PUBLIC',))

    # when
    with caplog.at_level(logging.INFO), client as c:
        rpc(c, 'tools/list', bearer)

    # then
    assert '\n' not in ''.join(r.getMessage() for r in caplog.records if 'mcp token refused' in r.getMessage())


def test_a_self_set_claim_cannot_forge_another_field_of_the_log_line(store: Store, caplog):
    # given
    idp = FakeIdp()
    client = app_client(store, idp, mcp_settings(idp))
    forged = 'x", why="claim-false'
    bearer = mint(idp, email=PAUL, sub=forged, roles=('PUBLIC',))

    # when
    with caplog.at_level(logging.INFO), client as c:
        rpc(c, 'tools/list', bearer)

    # then
    lines = [r.getMessage() for r in caplog.records if 'mcp token refused' in r.getMessage()]
    assert len(lines) == 1
    assert lines[0].endswith('why="none"'), lines
    assert 'sub="x\\", why=\\"claim-false"' in lines[0], lines
    assert lines[0].count('why=') == 2


def refusal_lines(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if 'mcp token refused' in r.getMessage()]


def test_the_refusal_line_is_written_once_a_minute_per_kind_and_subject(caplog):
    # given
    now = [100.0]
    out = RefusalLog(clock=lambda: now[0])
    forbidden = Forbidden('x', 'y', 'unverified', SUB, PAUL, 'claim-missing')

    # when
    with caplog.at_level(logging.INFO):
        for _ in range(5):
            out.write(forbidden)
        other_kind = Forbidden('x', 'y', 'disabled', SUB, PAUL, None)
        out.write(other_kind)
        out.write(Forbidden('x', 'y', 'unverified', 'subject-9999', PAUL, 'claim-missing'))

    # then
    assert len(refusal_lines(caplog)) == 3
    assert all('suppressed' not in line for line in refusal_lines(caplog))


def test_the_next_line_after_the_minute_counts_the_suppressed_ones(caplog):
    # given
    now = [100.0]
    out = RefusalLog(clock=lambda: now[0])
    forbidden = Forbidden('x', 'y', 'unverified', SUB, PAUL, 'claim-missing')

    # when
    with caplog.at_level(logging.INFO):
        for _ in range(4):
            out.write(forbidden)
        now[0] += 59
        out.write(forbidden)
        now[0] += 2
        out.write(forbidden)
        now[0] += 61
        out.write(forbidden)

    # then
    lines = refusal_lines(caplog)
    assert len(lines) == 3
    assert 'suppressed' not in lines[0]
    assert lines[1].endswith('suppressed=4'), lines
    assert 'suppressed' not in lines[2]


def test_the_refusal_log_keeps_a_bounded_memory(caplog):
    # given
    now = [100.0]
    out = RefusalLog(clock=lambda: now[0])

    # when
    with caplog.at_level(logging.INFO):
        for n in range(5000):
            out.write(Forbidden('x', 'y', 'unverified', f'subject-{n}', PAUL, None))

    # then
    assert len(out.seen) <= 1000


def test_a_key_dropped_at_the_cap_still_counts_its_suppressed_lines_in_the_next_line(caplog):
    # given
    now = [100.0]
    out = RefusalLog(clock=lambda: now[0], keys=3)

    # when
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            out.write(Forbidden('x', 'y', 'unverified', 'subject-a', PAUL, None))
        for name in ('b', 'c', 'd'):
            out.write(Forbidden('x', 'y', 'unverified', f'subject-{name}', PAUL, None))
        out.write(Forbidden('x', 'y', 'unverified', 'subject-e', PAUL, None))
        out.write(Forbidden('x', 'y', 'unverified', 'subject-f', PAUL, None))

    # then
    lines = refusal_lines(caplog)
    assert len(out.seen) <= 3
    assert len(lines) == 6 and lines[3].endswith('suppressed=2'), lines
    assert not any('suppressed' in line for i, line in enumerate(lines) if i != 3)


def test_only_the_missing_role_asks_the_client_for_a_scope(store: Store):
    # given
    idp = FakeIdp()
    client = app_client(store, idp, mcp_settings(idp))

    # when
    with client as c:
        no_role = rpc(c, 'tools/list', mint(idp, email=PAUL, roles=('PUBLIC',)))

    # then
    head = challenge(no_role)
    assert no_role.status_code == 403 and head.startswith('Bearer error="insufficient_scope"') and 'scope="mcp"' in head
    assert no_role.json() == {'detail': msg('mcp.role_missing', role='SKOPAX_MCP')}


@pytest.mark.parametrize('kind', list(CASES))
def test_every_other_refusal_is_a_403_that_names_the_reason_and_asks_for_no_scope(store: Store, kind: str):
    # given
    idp, client, bearer = refused(store, kind)

    # when
    with client as c:
        res = rpc(c, 'tools/list', bearer)

    # then
    head = challenge(res)
    assert res.status_code == 403 and res.json() == {'detail': msg(CASES[kind][1])}
    assert head.startswith('Bearer error_description="') and 'error=' not in head.replace('error_description=', ''), head
    assert 'insufficient_scope' not in head and 'scope=' not in head.replace('error_description=', ''), head
    assert 'resource_metadata="' in head


def test_the_verified_email_warning_shows_only_with_both_switches_on(store: Store):
    # given
    idp = FakeIdp()
    client = app_client(store, idp, mcp_settings(idp))

    # when
    with client as c:
        plain = c.get(SSO, headers=AUTH).json()['mcp']
        c.put(SETTINGS, json=STRICT, headers=AUTH)
        strict = c.get(SSO, headers=AUTH).json()['mcp']
        c.put(SETTINGS, json={'key': 'core.mcp', 'value': 'false'}, headers=AUTH)
        off = c.get(SSO, headers=AUTH).json()['mcp']
        c.put(SETTINGS, json={'key': 'core.mcp', 'value': 'true'}, headers=AUTH)
        c.put(SETTINGS, json={'key': 'sso.require-verified-email', 'value': 'false'}, headers=AUTH)
        relaxed = c.get(SSO, headers=AUTH).json()['mcp']

    with app_client(store, idp, mcp_settings(idp, sso_new_accounts='added-only')) as c:
        limited = c.get(SSO, headers=AUTH).json()['mcp']
        c.put(SETTINGS, json={'key': 'core.mcp', 'value': 'false'}, headers=AUTH)
        limited_off = c.get(SSO, headers=AUTH).json()['mcp']
        c.put(SETTINGS, json={'key': 'core.mcp', 'value': 'true'}, headers=AUTH)
    with app_client(store, idp, mcp_settings(idp, sso_allowed_domains=('example.com',))) as c:
        c.put(SETTINGS, json=STRICT, headers=AUTH)
        domains = c.get(SSO, headers=AUTH).json()['mcp']

    # then
    assert plain['warnings'] == [] and off['warnings'] == [] and relaxed['warnings'] == []
    assert strict['warnings'] == ['verified-email-claim']
    assert limited['warnings'] == ['restricted-email-claim'] and limited_off['warnings'] == []
    assert domains['warnings'] == ['verified-email-claim', 'restricted-email-claim']


def test_the_status_shows_the_last_refusal_kind_and_time_without_an_email(store: Store):
    # given
    idp = FakeIdp()
    clock = Clock()
    client = app_client(store, idp, mcp_settings(idp), clock=clock)

    # when
    with client as c:
        before = c.get(SSO, headers=AUTH).json()
        rpc(c, 'tools/list', mint(idp, email=DANA, email_verified=False))
        first = c.get(SSO, headers=AUTH).json()
        anonymous = c.get(SSO)

    # then
    assert before['mcp']['refusal'] is None
    seen = first['mcp']['refusal']
    assert seen['kind'] == 'unverified' and seen['at'].endswith('Z') and set(seen) == {'kind', 'at'}
    assert DANA not in str(seen)
    assert 'refusal' not in anonymous.text


def test_the_last_refusal_is_noted_at_most_once_a_minute_unless_the_kind_changes():
    # given
    now = [1000.0]
    auth = McpAuth(None, None, None, 'https://h', wall=lambda: now[0])

    # when
    auth.note('unverified')
    now[0] += 10
    auth.note('unverified')
    held = auth.last_refusal()
    now[0] += 5
    auth.note('disabled')
    changed = auth.last_refusal()
    now[0] += 70
    auth.note('disabled')
    later = auth.last_refusal()

    # then
    assert held == {'kind': 'unverified', 'at': clocks.stamp(1000.0)}
    assert changed['kind'] == 'disabled' and changed['at'] == clocks.stamp(1015.0)
    assert later['at'] == clocks.stamp(1085.0)


class Signin:
    def __init__(self, error: Exception | None):
        self.error = error
        self.calls = 0

    def mcp(self, claims, issuer):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return McpUser(name=ALICE, sub=SUB, email=ALICE, role='viewer')


def test_a_refusal_is_never_cached_and_a_cached_success_is_still_stopped(monkeypatch):
    # given
    state = {'after': None}
    claims = {'iat': 100, 'exp': 10 ** 12, 'sub': SUB, 'email': ALICE}

    class Provider:
        def keys(self):
            return None

        def endpoints(self):
            return type('E', (), {'issuer': 'https://idp.example.com'})()

    class Signon:
        def active(self):
            return True

        def provider(self):
            return Provider()

    settings = type('S', (), {'mcp_required_role': '', 'sso_roles_claim': 'roles', 'mcp_allowed_clients': (), 'mcp_client_id': '', 'mcp_audience': '', 'mcp_issuer': 'https://idp.example.com',
                              'sso_authorize_url': '', 'sso_issuer': '', 'mcp_resource_url': '', 'mcp_scope': ''})()
    signin = Signin(Refused('unverified'))
    auth = McpAuth(settings, Signon(), signin, 'https://h', sessions_after=lambda: state['after'])

    monkeypatch.setattr('skopax.mcpauth.verify', lambda token, keys, **kw: dict(claims))

    # when
    with pytest.raises(Forbidden) as first:
        auth.user('tok')
    with pytest.raises(Forbidden):
        auth.user('tok')
    signin.error = None
    kept = auth.user('tok')
    again = auth.user('tok')
    state['after'] = 200
    with pytest.raises(AuthError) as stopped:
        auth.user('tok')

    # then
    assert first.value.kind == 'unverified'
    assert signin.calls == 3, 'two refusals were each checked, then one success was cached'
    assert kept == again and kept.email == ALICE
    assert 'stopped' in str(stopped.value)
