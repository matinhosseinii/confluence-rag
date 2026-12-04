"""Opt-in integration tests against a dedicated disposable PostgreSQL database.
TEST_DATABASE_URL must never point at development or production data.
"""
import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, inspect
from sqlalchemy.orm import sessionmaker

from app.main import app
from app.core.config import Settings, get_settings
from app.core.security import password_hasher
from app.db.models import User, Role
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
    assert set(inspector.get_table_names()) == {'alembic_version', 'users', 'groups', 'user_groups', 'sessions', 'service_accounts', 'spaces', 'pages', 'space_permissions', 'page_restrictions', 'attachments', 'change_events', 'audit_logs', 'webhook_outbox'}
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
    monkeypatch.setattr('app.api.routes.attachments.get_settings', lambda: settings)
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

