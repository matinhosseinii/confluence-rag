"""Opt-in integration tests against a dedicated disposable PostgreSQL database.
TEST_DATABASE_URL must never point at development or production data.
"""
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.core.config import Settings, get_settings
from app.core.security import password_hasher, token_hash, new_token
from app.api.auth_dependencies import COOKIE, require_service
from app.db.models import User, Role, Group, UserGroup, Session, ServiceAccount, now
from app.db.session import get_db

PASSWORD = 'test-password-long-enough'
ORIGIN = 'http://localhost:5173'


@pytest.fixture
def database(monkeypatch):
    url = os.environ.get('TEST_DATABASE_URL')
    if not url:
        pytest.skip('Set TEST_DATABASE_URL to a dedicated disposable PostgreSQL database')
    engine = create_engine(url)
    assert engine.dialect.name == 'postgresql', 'PostgreSQL is required'
    schema = 'auth_test_' + uuid4().hex
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA {schema}'))
    connection = engine.connect()
    connection.execute(text(f'SET search_path TO {schema}'))
    connection.commit()
    cfg = Config('alembic.ini')
    cfg.attributes['connection'] = connection
    command.upgrade(cfg, 'head')
    inspector = inspect(connection)
    assert set(inspector.get_table_names()) == {'alembic_version', 'users', 'groups', 'user_groups', 'sessions', 'service_accounts'}
    assert any(i['column_names'] == ['user_id'] for i in inspector.get_indexes('sessions'))
    assert inspector.get_pk_constraint('user_groups')['constrained_columns'] == ['user_id', 'group_id']
    # Inspector SELECTs autobegin a connection transaction. End it before
    # creating the deliberate test-owned outer transaction.
    connection.commit()
    outer_transaction = connection.begin()
    # Default conditional_savepoint would join the outer transaction in
    # rollback_only mode: Session.commit() would not commit it, while a failed
    # flush / Session.rollback() could erase every preceding request's data.
    # Each Session instead owns a savepoint; commit releases that savepoint
    # and rollback affects only that Session's work. The outer transaction
    # remains alive for the whole test, including successive HTTP requests.
    factory = sessionmaker(bind=connection, expire_on_commit=False,
                           join_transaction_mode='create_savepoint')
    settings = Settings(postgres_db='unused', postgres_user='unused', postgres_password='unused',
                        minio_endpoint='unused', minio_access_key='unused',
                        minio_secret_key='unused', minio_bucket='unused')
    app.dependency_overrides[get_settings] = lambda: settings
    monkeypatch.setattr('app.api.auth_dependencies.get_settings', lambda: settings)
    monkeypatch.setattr('app.api.routes.auth.get_settings', lambda: settings)
    monkeypatch.setattr('app.api.routes.administration.get_settings', lambda: settings)
    def db_override():
        with factory() as db:
            yield db
    app.dependency_overrides[get_db] = db_override
    try:
        with factory() as db:
            for role in Role:
                db.add(User(username=role.value, password_hash=password_hasher.hash(PASSWORD), role=role))
            db.commit()
        yield factory, settings, cfg
    finally:
        app.dependency_overrides.clear()
        assert outer_transaction.is_active
        outer_transaction.rollback()
        command.downgrade(cfg, 'base')
        assert set(inspect(connection).get_table_names()) == {'alembic_version'}
        connection.close()
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA {schema} CASCADE'))
        engine.dispose()


@pytest.fixture
def client(database):
    with TestClient(app, headers={'Origin': ORIGIN}) as client:
        yield client


def login(client, username='admin'):
    response = client.post('/api/v1/auth/login', json={'username': username, 'password': PASSWORD})
    assert response.status_code == 200
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response


def test_login_hash_cookie_logout(client, database):
    response = login(client)
    cookie = response.headers['set-cookie'].lower()
    assert 'httponly' in cookie and 'samesite=strict' in cookie and 'path=/api/v1' in cookie
    assert 'secure;' not in cookie
    raw = client.cookies[COOKIE]
    with database[0]() as db:
        session = db.scalar(select(Session))
        assert session.token_hash == token_hash(raw) and session.token_hash != raw
        assert session.expires_at > now()
    assert 'password_hash' not in response.text and raw not in response.text
    assert client.get('/api/v1/auth/me').json()['role'] == 'admin'
    assert client.post('/api/v1/auth/logout').status_code == 204
    client.cookies.set(COOKIE, raw)
    assert client.get('/api/v1/auth/me').status_code == 401


@pytest.mark.parametrize('username,password', [('missing', PASSWORD), ('admin', 'wrong')])
def test_bad_login(client, username, password):
    response = client.post('/api/v1/auth/login', json={'username': username, 'password': password})
    assert response.status_code == 401
    assert response.json()['error']['code'] == 'invalid_credentials'


@pytest.mark.parametrize('change', ['expired', 'revoked', 'disabled'])
def test_session_invalidation(client, database, change):
    login(client)
    with database[0]() as db:
        session = db.scalar(select(Session))
        if change == 'expired':
            session.expires_at = now() - timedelta(seconds=1)
        elif change == 'revoked':
            session.revoked_at = now()
        else:
            db.get(User, session.user_id).is_active = False
        db.commit()
    assert client.get('/api/v1/auth/me').status_code == 401
    if change == 'disabled':
        assert client.post('/api/v1/auth/login', json={'username': 'admin', 'password': PASSWORD}).status_code == 401


@pytest.mark.parametrize('cookie', [None, 'invalid'])
def test_missing_invalid_session(client, cookie):
    if cookie:
        client.cookies.set(COOKIE, cookie)
    assert client.get('/api/v1/auth/me').status_code == 401
    assert client.get('/api/v1/users').status_code == 401


@pytest.mark.parametrize('role', ['editor', 'viewer'])
def test_nonadmin(client, role):
    login(client, role)
    for path in ['/api/v1/users', '/api/v1/groups']:
        assert client.get(path).status_code == 403
    assert client.post('/api/v1/groups', json={'name': 'denied'}).status_code == 403


def test_csrf(client):
    assert client.post('/api/v1/auth/login', headers={'Origin': 'https://evil.example'},
                       json={'username': 'admin', 'password': PASSWORD}).status_code == 403
    login(client)
    for token in ['', 'wrong']:
        assert client.post('/api/v1/auth/logout', headers={'X-CSRF-Token': token}).status_code == 403
    with TestClient(app, headers={'Origin': ORIGIN}) as other:
        response = login(other)
        assert client.post('/api/v1/auth/logout', headers={'X-CSRF-Token': response.json()['csrf_token']}).status_code == 403
    assert client.post('/api/v1/auth/logout', headers={'Origin': 'https://evil.example'}).status_code == 403
    assert client.post('/api/v1/auth/logout').status_code == 204


def test_users_groups_memberships(client, database):
    login(client)
    session_digest = token_hash(client.cookies[COOKIE])
    created = client.post('/api/v1/users', json={'username': 'new', 'password': PASSWORD, 'role': 'viewer'})
    assert created.status_code == 201
    uid = created.json()['id']
    assert 'password_hash' not in created.text
    assert client.post('/api/v1/users', json={'username': 'new', 'password': PASSWORD, 'role': 'viewer'}).status_code == 409
    # A failed administrative write must not erase an earlier login or user.
    with database[0]() as db:
        session = db.scalar(select(Session).where(Session.token_hash == session_digest))
        assert session is not None and session.revoked_at is None
        assert db.scalar(select(User).where(User.username == 'new')) is not None
    assert client.get('/api/v1/auth/me').status_code == 200
    assert client.get(f'/api/v1/users/{uid}').status_code == 200
    g = client.post('/api/v1/groups', json={'name': 'engineering'})
    assert g.status_code == 201
    gid = g.json()['id']
    assert client.post('/api/v1/groups', json={'name': 'engineering'}).status_code == 409
    assert client.patch(f'/api/v1/groups/{gid}', json={'name': 'renamed'}).status_code == 200
    assert client.put(f'/api/v1/users/{uid}/groups', json={'group_ids': [gid, gid]}).status_code == 200
    assert len(client.get(f'/api/v1/users/{uid}').json()['groups']) == 1
    assert client.put(f'/api/v1/users/{uid}/groups', json={'group_ids': [str(uuid4())]}).status_code == 404
    assert len(client.get(f'/api/v1/users/{uid}').json()['groups']) == 1
    assert client.get(f'/api/v1/users/{uuid4()}').status_code == 404
    assert client.patch(f'/api/v1/users/{uid}', json={'role': 'editor', 'password': 'another-long-password'}).status_code == 200
    assert client.delete(f'/api/v1/groups/{gid}').status_code == 204
    assert client.get(f'/api/v1/users/{uid}').json()['groups'] == []
    assert client.patch(f'/api/v1/users/{uid}', json={'is_active': False}).status_code == 200
    assert client.patch(f'/api/v1/users/{uid}', json={'is_active': True}).status_code == 200
    assert client.patch(f'/api/v1/users/{uid}', json={'role': None}).status_code == 422
    assert client.patch(f'/api/v1/users/{uid}', json={'password_hash': 'bad'}).status_code == 422


def test_current_role_and_groups(client, database):
    login(client, 'editor')
    with database[0]() as db:
        user = db.scalar(select(User).where(User.username == 'editor'))
        user.role = Role.admin
        group = Group(name='current')
        db.add(group)
        db.flush()
        db.add(UserGroup(user_id=user.id, group_id=group.id))
        db.commit()
    assert client.get('/api/v1/users').status_code == 200
    assert client.get('/api/v1/auth/me').json()['groups'][0]['name'] == 'current'
    with database[0]() as db:
        user = db.scalar(select(User).where(User.username == 'editor'))
        user.role = Role.viewer
        db.commit()
    assert client.get('/api/v1/users').status_code == 403


def test_service_separation(client, database):
    # Test-only route; no integration REST endpoints are added to the application.
    from fastapi import FastAPI
    probe = FastAPI()
    @probe.get('/probe')
    def endpoint(account=Depends(require_service)):
        return {'name': account.name}
    probe.dependency_overrides[get_db] = app.dependency_overrides[get_db]
    raw = new_token()
    assert raw != new_token() and len(raw) >= 43
    with database[0]() as db:
        account = ServiceAccount(name='reader', token_hash=token_hash(raw))
        db.add(account)
        db.commit()
        assert account.token_hash != raw
    with TestClient(probe) as service:
        assert service.get('/probe', headers={'Authorization': f'Bearer {raw}'}).status_code == 200
        assert service.get('/probe').status_code == 401
        client.headers['Authorization'] = f'Bearer {raw}'
        assert client.get('/api/v1/users').status_code == 401
        client.cookies.set(COOKIE, raw)
        assert client.get('/api/v1/auth/me').status_code == 401
        with database[0]() as db:
            db.scalar(select(ServiceAccount)).is_active = False
            db.commit()
        assert service.get('/probe', headers={'Authorization': f'Bearer {raw}'}).status_code == 401


def test_constraints_and_rollback(database):
    with database[0]() as db:
        group = Group(name='unique')
        db.add(group)
        db.commit()
        group_id = group.id
        db.add(Group(name='unique'))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert db.scalar(select(Group).where(Group.name == 'unique')).id == group.id
        db.add(UserGroup(user_id=uuid4(), group_id=group.id))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        assert db.get(Group, group_id) is not None
    # A fresh Session must see the released savepoint's data after both failures.
    with database[0]() as db:
        assert db.get(Group, group_id).name == 'unique'
        db.add(Group(name='after-rollback'))
        db.commit()
    with database[0]() as db:
        assert db.scalar(select(Group).where(Group.name == 'after-rollback')) is not None
    # Explicit upgrade/downgrade is exercised by every fixture lifecycle.


def test_secure_cookie(client, database):
    database[1].session_cookie_secure = True
    response = login(client)
    assert 'secure' in response.headers['set-cookie'].lower()
