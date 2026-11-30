"""Fail-closed faults: pure stream tests plus opt-in PostgreSQL API tests."""
import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from starlette.requests import ClientDisconnect

from app.api.routes import attachments as routes
from app.db.models import Attachment, ChangeEvent, User
from app.db.session import get_db
from app.main import app
from app.services import attachments as service
from test_attachments import Object, Storage, pdf, storage, upload
from test_auth import login
from test_integration import credential
from test_knowledge import page, space

PRIVATE = 'private-host private-key private-password SELECT confidential'
DB_ERROR = {'error': {'code': 'database_unavailable', 'message': 'Database operation failed'}}


def test_postgres_outage_returns_sanitized_503(monkeypatch):
    # No configured PostgreSQL connection is touched by this test.
    def unavailable():
        raise OperationalError('SELECT secret', {'password': PRIVATE}, Exception(PRIVATE))
        yield  # Keep the dependency's generator lifecycle.
    with monkeypatch.context() as patch:
        patch.setitem(app.dependency_overrides, get_db, unavailable)
        with TestClient(app) as browser:
            for path, kwargs in [('/auth/me', {}), ('/integration/documents', {
                'headers': {'Authorization': 'Bearer private-token'}})]:
                response = browser.get('/api/v1' + path, **kwargs)
                assert response.status_code == 503 and response.json() == DB_ERROR
                assert PRIVATE not in response.text and 'private-token' not in response.text
    # Dependency restoration is checked by the API/query recovery tests below.


def test_authentication_database_failure_denies_both_credentials_until_recovery(client, database, credential, monkeypatch):
    login(client)
    with monkeypatch.context() as patch:
        patch.setattr(database[0].class_, 'scalar', Mock(side_effect=OperationalError(
            'authentication lookup', {}, Exception(PRIVATE))))
        for response in [client.get('/api/v1/auth/me'),
                         client.get('/api/v1/integration/documents', headers=credential)]:
            assert response.status_code == 503 and response.json() == DB_ERROR
            assert PRIVATE not in response.text
    assert client.get('/api/v1/auth/me').status_code == 200
    assert client.get('/api/v1/integration/documents', headers=credential).status_code == 200


def test_permission_query_failure_never_grants_access(client, database, credential, storage, pdf, monkeypatch):
    login(client)
    sid = space(client)
    pid = page(client, sid)
    aid = upload(client, pid, pdf).json()['id']
    with database[0]() as db:
        uid = str(db.scalar(select(User.id).where(User.username == 'viewer')))
    login(client, 'viewer')
    session_class = database[0].class_
    original_scalar, original_scalars = session_class.scalar, session_class.scalars
    def intercept(original):
        def query(db, statement, *args, **kwargs):
            if 'visible_pages' in str(statement):
                raise OperationalError(str(statement), {}, Exception(PRIVATE))
            return original(db, statement, *args, **kwargs)
        return query
    batch = {'user_id': uid, 'documents': [{'type': 'page', 'id': pid},
                                          {'type': 'attachment', 'id': aid}]}
    assert client.get(f'/api/v1/attachments/{aid}/download').status_code == 200
    previous = storage.last_response
    with monkeypatch.context() as patch:
        patch.setattr(session_class, 'scalar', intercept(original_scalar))
        patch.setattr(session_class, 'scalars', intercept(original_scalars))
        for response in [client.get(f'/api/v1/pages/{pid}'),
                         client.get(f'/api/v1/attachments/{aid}/download'),
                         client.post('/api/v1/integration/permissions/check-batch',
                                     headers=credential, json=batch)]:
            assert response.status_code == 503 and response.json() == DB_ERROR
            assert 'allowed' not in response.text and PRIVATE not in response.text
        assert storage.last_response is previous
    assert client.get(f'/api/v1/attachments/{aid}/download').status_code == 200
    response = client.post('/api/v1/integration/permissions/check-batch', headers=credential, json=batch)
    assert response.status_code == 200 and all(r['allowed'] for r in response.json()['results'])


def test_minio_download_outage_is_sanitized_and_retry_recovers(client, storage, pdf, monkeypatch):
    login(client)
    aid = upload(client, page(client, space(client)), pdf).json()['id']
    with monkeypatch.context() as patch:
        patch.setattr(storage, 'get_object', Mock(side_effect=OSError(PRIVATE)))
        response = client.get(f'/api/v1/attachments/{aid}/download')
        assert response.status_code == 503
        assert response.json() == {'error': {'code': 'storage_unavailable',
                                           'message': 'Attachment content unavailable'}}
        assert PRIVATE not in response.text
    response = client.get(f'/api/v1/attachments/{aid}/download')
    assert response.status_code == 200 and response.content == pdf


def test_post_flush_commit_failure_rolls_back_mutation_and_events(client, database, monkeypatch):
    login(client)
    pid = page(client, space(client))
    with database[0]() as db:
        before = list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence)))
    session_class = database[0].class_
    def fail_after_flush(db):
        db.flush()
        # The UPDATE and its trigger have executed; commit acknowledgement has not.
        raise OperationalError('COMMIT', {}, Exception(PRIVATE))
    with monkeypatch.context() as patch:
        patch.setattr(session_class, 'commit', fail_after_flush)
        response = client.patch(f'/api/v1/pages/{pid}', json={
            'expected_version': 1, 'content': 'uncommitted confidential marker'})
        assert response.status_code == 503 and response.json() == DB_ERROR
    assert client.get(f'/api/v1/pages/{pid}').json()['version'] == 1
    with database[0]() as db:
        assert list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence))) == before
    assert client.patch(f'/api/v1/pages/{pid}', json={
        'expected_version': 1, 'content': 'retry'}).status_code == 200


def test_event_insert_failure_rolls_back_document_change(client, database):
    login(client)
    pid = page(client, space(client))
    with database[0]() as db:
        before = list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence)))
        # Test-schema-only trigger: fail the event write inside the same real
        # PostgreSQL statement as the page mutation, rather than mocking capture.
        db.execute(text('''CREATE FUNCTION reject_security_event() RETURNS trigger
            LANGUAGE plpgsql AS $$ BEGIN
              IF NEW.resource_id::text = TG_ARGV[0] THEN
                RAISE EXCEPTION 'private event storage failure';
              END IF;
              RETURN NEW;
            END; $$'''))
        db.execute(text(f'''CREATE TRIGGER reject_security_event BEFORE INSERT ON change_events
            FOR EACH ROW EXECUTE FUNCTION reject_security_event('{pid}')'''))
        db.commit()
    response = client.patch(f'/api/v1/pages/{pid}', json={
        'expected_version': 1, 'content': 'must not commit without an event'})
    assert response.status_code == 503 and response.json() == DB_ERROR
    assert 'private event storage failure' not in response.text
    assert client.get(f'/api/v1/pages/{pid}').json()['version'] == 1
    with database[0]() as db:
        assert list(db.scalars(select(ChangeEvent.sequence).order_by(ChangeEvent.sequence))) == before
        db.execute(text('DROP TRIGGER reject_security_event ON change_events'))
        db.execute(text('DROP FUNCTION reject_security_event()'))
        db.commit()
    assert client.patch(f'/api/v1/pages/{pid}', json={
        'expected_version': 1, 'content': 'recovered'}).status_code == 200


@pytest.mark.parametrize('payload', [b'{', b'[]', b'null',
    b'{"username":"admin","password":{"private":"marker"}}'])
def test_unexpected_json_is_sanitized(client, payload):
    response = client.post('/api/v1/auth/login', content=payload,
                           headers={'Content-Type': 'application/json'})
    assert response.status_code == 422
    assert response.json() == {'error': {'code': 'validation_error', 'message': 'Invalid request'}}
    assert 'marker' not in response.text


@pytest.mark.parametrize('fault', ['rollback', 'reconciliation'])
def test_unconfirmable_upload_retains_private_bytes(tmp_path, fault, caplog):
    path = tmp_path / 'upload.pdf'
    path.write_bytes(b'pdf')
    store, db = Storage(), Mock()
    db.commit.side_effect = SQLAlchemyError(PRIVATE)
    if fault == 'rollback':
        db.rollback.side_effect = SQLAlchemyError(PRIVATE)
    else:
        db.scalar.side_effect = SQLAlchemyError(PRIVATE)
    with pytest.raises(HTTPException) as exc:
        service.upload_and_commit(db, store, 'private', uuid4(), uuid4(), 'a.pdf', str(path), 3)
    assert exc.value.status_code == 503
    assert exc.value.detail['code'] == 'attachment_commit_failed'
    assert len(store.objects) == 1
    assert PRIVATE not in str(exc.value.detail) + caplog.text
    assert next(iter(store.objects)) not in caplog.text


def test_put_success_with_lost_ack_and_failed_cleanup_creates_no_metadata(client, database, storage, pdf, monkeypatch, caplog):
    login(client)
    pid = page(client, space(client))
    original = storage.put_object
    def put_then_fail(*args, **kwargs):
        original(*args, **kwargs)
        raise OSError(PRIVATE)
    monkeypatch.setattr(storage, 'put_object', put_then_fail)
    storage.fail_cleanup = True
    response = upload(client, pid, pdf)
    assert response.status_code == 503 and len(storage.objects) == 1
    assert PRIVATE not in response.text + caplog.text
    assert next(iter(storage.objects)) not in response.text + caplog.text
    with database[0]() as db:
        assert db.scalar(select(Attachment)) is None
        assert db.scalar(select(ChangeEvent).where(ChangeEvent.resource_type == 'attachment')) is None


@pytest.fixture
def stream_tools(monkeypatch):
    response = Object(b'abc')
    client = Mock()
    client.get_object.return_value = response
    exited = Mock()
    @contextmanager
    def storage_context():
        try:
            yield client
        finally:
            exited()
    monkeypatch.setattr(service, 'storage', storage_context)
    monkeypatch.setattr(routes, 'get_settings', lambda: SimpleNamespace(minio_bucket='private'))
    obj = SimpleNamespace(object_key='private-object-key', size_bytes=3,
                          filename='unsafe\r\nX-Injected: yes.pdf')
    return obj, response, client, exited


@pytest.mark.parametrize('fault', ['length', 'empty', 'initial_read', 'first_chunk_overflow'])
def test_download_setup_failure_releases_resources_before_headers(stream_tools, monkeypatch, fault):
    obj, response, client, exited = stream_tools
    if fault == 'length':
        response.headers['Content-Length'] = '4'
    elif fault == 'empty':
        response.seek(3)
    elif fault == 'initial_read':
        monkeypatch.setattr(response, 'read', Mock(side_effect=OSError(PRIVATE)))
    else:
        # Storage advertises metadata size but returns more bytes on its first read.
        monkeypatch.setattr(response, 'read', Mock(return_value=b'oversized'))
    with pytest.raises(HTTPException) as exc:
        routes.stream_attachment(obj)
    assert exc.value.status_code == 503
    assert PRIVATE not in str(exc.value.detail)
    assert response.closed and response.released
    exited.assert_called_once()


def test_interrupted_stream_does_not_append_error_details(stream_tools, monkeypatch, caplog):
    obj, response, client, exited = stream_tools
    obj.size_bytes = 6
    response.headers['Content-Length'] = '6'
    monkeypatch.setattr(response, 'read', Mock(side_effect=[b'abc', OSError(PRIVATE)]))
    outgoing = routes.stream_attachment(obj)
    assert '\r' not in outgoing.headers['content-disposition']
    assert '\n' not in outgoing.headers['content-disposition']
    assert 'x-injected' not in outgoing.headers
    chunks = []
    async def consume():
        async for chunk in outgoing.body_iterator:
            chunks.append(chunk)
    with pytest.raises(RuntimeError, match='^Attachment stream failed$'):
        asyncio.run(consume())
    assert chunks == [b'abc']
    assert PRIVATE not in caplog.text and obj.object_key not in caplog.text
    assert response.closed and response.released
    outgoing.close_storage()  # ASGI finalization can close a second time.
    exited.assert_called_once()


def test_disconnect_before_iterator_starts_releases_real_stream(stream_tools):
    obj, response, client, exited = stream_tools
    outgoing = routes.stream_attachment(obj)
    async def receive():
        return {'type': 'http.disconnect'}
    async def send(message):
        raise OSError('client disconnected')
    with pytest.raises(ClientDisconnect):
        # Starlette wraps send failures for ASGI 2.4 as ClientDisconnect.
        # Cleanup must run even before any body is read.
        asyncio.run(outgoing({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send))
    assert response.closed and response.released
    exited.assert_called_once()
