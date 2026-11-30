"""Session security regressions; PostgreSQL is opt-in via conftest.py."""
from http.cookies import SimpleCookie

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.auth_dependencies import COOKIE
from app.core.security import token_hash
from app.db.models import AuditLog, Session
from app.main import app
from test_auth import login, PASSWORD, ORIGIN


@pytest.mark.parametrize('origin', [None, 'null', 'https://evil.example',
                                   ORIGIN + '.evil.example', ORIGIN + '/'])
def test_login_requires_exact_trusted_origin(client, origin):
    client.headers.pop('Origin')
    headers = {} if origin is None else {'Origin': origin}
    response = client.post('/api/v1/auth/login', headers=headers,
                           json={'username': 'admin', 'password': PASSWORD})
    assert response.status_code == 403
    assert COOKIE not in response.cookies
    assert PASSWORD not in response.text


@pytest.mark.parametrize('case', ['missing_origin', 'cross_site', 'missing_csrf', 'wrong_csrf'])
def test_unsafe_request_cannot_bypass_browser_checks(client, database, case):
    login(client)
    digest = token_hash(client.cookies[COOKIE])
    if case == 'missing_origin':
        client.headers.pop('Origin')
    elif case == 'cross_site':
        client.headers['Sec-Fetch-Site'] = 'cross-site'
    elif case == 'missing_csrf':
        client.headers.pop('X-CSRF-Token')
    else:
        client.headers['X-CSRF-Token'] = 'wrong'
    assert client.post('/api/v1/auth/logout').status_code == 403
    with database[0]() as db:
        assert db.scalar(select(Session).where(Session.token_hash == digest)).revoked_at is None
    assert client.get('/api/v1/auth/me').status_code == 200


def test_login_rotates_session_and_old_csrf_is_unusable(client, database):
    first = login(client)
    old_cookie = client.cookies[COOKIE]
    second = login(client)
    assert client.cookies[COOKIE] != old_cookie
    assert first.json()['csrf_token'] != second.json()['csrf_token']
    assert client.post('/api/v1/auth/logout', headers={
        'X-CSRF-Token': first.json()['csrf_token']}).status_code == 403
    with TestClient(app, headers={'Origin': ORIGIN}) as replay:
        replay.cookies.set(COOKIE, old_cookie)
        assert replay.get('/api/v1/auth/me').status_code == 401
    with database[0]() as db:
        assert db.scalar(select(Session).where(Session.token_hash == token_hash(old_cookie))).revoked_at
    # The replacement session still works; the CSRF token alone is not a session.
    assert client.get('/api/v1/auth/me').status_code == 200
    with TestClient(app) as replay:
        replay.cookies.set(COOKIE, second.json()['csrf_token'])
        assert replay.get('/api/v1/auth/me').status_code == 401


def test_https_cookie_attributes_on_login_and_logout(client, database):
    database[1].session_cookie_secure = True
    with TestClient(app, base_url='https://localhost', headers={'Origin': ORIGIN}) as browser:
        response = login(browser)
        cookie = SimpleCookie(response.headers['set-cookie'])[COOKIE]
        assert cookie['secure'] and cookie['httponly']
        assert cookie['samesite'].lower() == 'strict' and cookie['path'] == '/api/v1'
        assert int(cookie['max-age']) == database[1].session_ttl_seconds
        raw = cookie.value
        response = browser.post('/api/v1/auth/logout')
        assert response.status_code == 204
        expired = SimpleCookie(response.headers['set-cookie'])[COOKIE]
        assert expired['secure'] and expired['httponly'] and expired['max-age'] == '0'
        assert expired['samesite'].lower() == 'strict' and expired['path'] == '/api/v1'
        browser.cookies.set(COOKIE, raw)
        assert browser.get('/api/v1/auth/me').status_code == 401


def test_authentication_failures_never_echo_credentials(client, database, caplog):
    secret = 'SENSITIVE-password-marker'
    responses = [client.post('/api/v1/auth/login', json={
        'username': 'admin', 'password': secret}),
        client.post('/api/v1/auth/login', json={'username': 'admin', 'password': {'secret': secret}})]
    assert [r.status_code for r in responses] == [401, 422]
    with database[0]() as db:
        details = str([record.details for record in db.scalars(select(AuditLog))])
    assert secret not in details + caplog.text + ''.join(r.text for r in responses)
