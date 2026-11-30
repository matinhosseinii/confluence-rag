"""PostgreSQL API tests with an isolated, in-memory MinIO substitute."""
import io
from contextlib import contextmanager
from uuid import UUID, uuid4
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from pypdf import PdfWriter
from sqlalchemy import select, inspect, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from minio.error import S3Error

from app.api.routes.attachments import ObjectResponse
from app.db.models import Attachment, User, UserGroup, Group
from app.services import attachments as service
from test_auth import login
from test_knowledge import space, page, restrict


@pytest.fixture
def pdf():
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class Object(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {'Content-Length': str(len(data))}
        self.released = False
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        assert 0 < size <= service.CHUNK
        return super().read(size)

    def release_conn(self):
        self.released = True


class Storage:
    def __init__(self):
        self.objects = {}
        self.last_response = None
        self.fail_put = False
        self.fail_cleanup = False
        self.put_calls = 0
        self.policy = None
        self.temporary_paths = []

    def make_bucket(self, bucket):
        pass

    def get_bucket_policy(self, bucket):
        if self.policy is not None:
            return self.policy
        # Use named SDK fields: positional order varies across SDK versions.
        # The old call put 'none' in .code, so every private bucket failed.
        raise S3Error(response=Mock(), code='NoSuchBucketPolicy', message='none',
                      resource=None, request_id=None, host_id=None)

    def put_object(self, bucket, key, stream, length, **kwargs):
        self.put_calls += 1
        self.temporary_paths.append(stream.name)
        if self.fail_put:
            raise OSError('private storage detail')
        self.objects[key] = stream.read(length)

    def remove_object(self, bucket, key):
        if self.fail_cleanup:
            raise OSError('private storage detail')
        self.objects.pop(key, None)

    def get_object(self, bucket, key):
        if key not in self.objects:
            raise OSError('private missing key')
        self.last_response = Object(self.objects[key])
        return self.last_response


@pytest.fixture
def storage(monkeypatch):
    obj = Storage()
    @contextmanager
    def fake():
        yield obj
    monkeypatch.setattr(service, 'storage', fake)
    return obj


@pytest.fixture
def target(client, storage):
    login(client)
    sid = space(client)
    root = page(client, sid)
    child = page(client, sid, root)
    return sid, root, child


def upload(client, pid, pdf, filename='گزارش.pdf', mime='application/pdf'):
    return client.post(f'/api/v1/pages/{pid}/attachments', files={'file': (filename, pdf, mime)})


def test_upload_download_and_privacy(client, target, storage, pdf, database):
    response = upload(client, target[2], pdf)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body['content_type'] == 'application/pdf' and body['size_bytes'] == len(pdf)
    assert 'object_key' not in body
    aid = body['id']
    with database[0]() as db:
        obj = db.get(Attachment, UUID(aid))
        assert len(obj.object_key) == 64 and obj.object_key not in response.text
        assert obj.object_key in storage.objects
    assert len(client.get(f'/api/v1/pages/{target[2]}/attachments').json()) == 1
    assert client.get(f'/api/v1/attachments/{aid}').status_code == 200
    downloaded = client.get(f'/api/v1/attachments/{aid}/download')
    assert downloaded.status_code == 200 and downloaded.content == pdf
    assert downloaded.headers['content-type'] == 'application/pdf'
    assert "filename*=UTF-8''" in downloaded.headers['content-disposition']
    assert downloaded.headers['cache-control'] == 'private, no-store'
    assert storage.last_response.closed and storage.last_response.released
    assert all(0 < size <= service.CHUNK for size in storage.last_response.read_sizes)
    assert client.patch(f'/api/v1/attachments/{aid}', json={'filename': 'new.pdf'}).status_code == 405
    replacement = upload(client, target[2], pdf)
    assert replacement.status_code == 201 and replacement.json()['id'] != aid


def test_viewer_read_only_and_csrf(client, target, pdf):
    created = upload(client, target[2], pdf).json()
    login(client, 'viewer')
    assert client.get(f"/api/v1/attachments/{created['id']}/download").status_code == 200
    assert upload(client, target[2], pdf).status_code == 403
    assert client.delete(f"/api/v1/attachments/{created['id']}").status_code == 403
    login(client, 'editor')
    assert upload(client, target[2], pdf).status_code == 201
    assert client.delete(f"/api/v1/attachments/{created['id']}", headers={'X-CSRF-Token': ''}).status_code == 403
    assert client.delete(f"/api/v1/attachments/{created['id']}").status_code == 204


def test_inheritance_isolation_and_revocation(client, target, pdf, database, storage):
    sid, root, child = target
    aid = upload(client, child, pdf).json()['id']
    with database[0]() as db:
        hr, eng = Group(name='HR-pdf'), Group(name='Engineering-pdf')
        db.add_all([hr, eng])
        db.flush()
        editor = db.scalar(select(User).where(User.username == 'editor'))
        viewer = db.scalar(select(User).where(User.username == 'viewer'))
        db.add_all([UserGroup(user_id=editor.id, group_id=hr.id), UserGroup(user_id=viewer.id, group_id=eng.id)])
        db.commit()
        hr_id, uid = str(hr.id), str(editor.id)
    restrict(client, root, [hr_id])
    login(client, 'viewer')
    for suffix in ['', '/download']:
        hidden = client.get(f'/api/v1/attachments/{aid}{suffix}')
        missing = client.get(f'/api/v1/attachments/{uuid4()}{suffix}')
        assert hidden.status_code == missing.status_code == 404
        assert hidden.json() == missing.json()
    assert storage.last_response is None  # No storage reads before authorization.
    assert client.get(f'/api/v1/pages/{child}/attachments').status_code == 404
    login(client, 'editor')
    assert client.get(f'/api/v1/attachments/{aid}/download').status_code == 200
    login(client)
    assert client.put(f'/api/v1/users/{uid}/groups', json={'group_ids': []}).status_code == 200
    login(client, 'editor')
    assert client.get(f'/api/v1/attachments/{aid}/download').status_code == 404
    assert upload(client, child, pdf).status_code == 404
    assert client.delete(f'/api/v1/attachments/{aid}').status_code == 404


@pytest.mark.parametrize('data,mime', [(b'', 'application/pdf'), (b'not PDF', 'application/pdf'),
    (b'%PDF-1.7\nmalformed\n%%EOF', 'application/pdf'), (b'fake', 'image/png')])
def test_invalid_files(client, target, storage, data, mime, database):
    assert upload(client, target[2], data, mime=mime).status_code == 422
    assert storage.put_calls == 0
    with database[0]() as db:
        assert db.scalar(select(Attachment)) is None


def test_mime_spoof_and_limits(client, target, storage, pdf, database):
    assert upload(client, target[2], pdf, mime='text/plain').status_code == 422
    database[1].attachment_max_bytes = 1024
    assert upload(client, target[2], b'x' * 1025).status_code == 413
    assert upload(client, target[2], b'x' * 100000).status_code == 413
    assert storage.put_calls == 0


def test_filename_safety(client, target, pdf):
    response = upload(client, target[2], pdf, '../../folder/evil.pdf')
    assert response.status_code == 201 and response.json()['filename'] == 'evil.pdf'
    for unsafe in ['../../a.pdf', '..\\evil.pdf', 'a\r\nInjected: yes.pdf', '\x00.pdf', '"a".pdf']:
        safe = service.safe_filename(unsafe)
        assert '/' not in safe and '\\' not in safe and '\r' not in safe and '\n' not in safe
        assert '\x00' not in safe and '"' not in safe and len(safe) <= 255


def test_soft_deletion_and_cascade(client, target, storage, pdf, database):
    sid, root, child = target
    first = upload(client, root, pdf).json()['id']
    second = upload(client, child, pdf).json()['id']
    assert client.delete(f'/api/v1/attachments/{first}').status_code == 204
    assert client.delete(f'/api/v1/attachments/{first}').status_code == 404
    assert client.get(f'/api/v1/pages/{root}/attachments').json() == []
    assert client.delete(f'/api/v1/pages/{root}').status_code == 204
    for aid in [first, second]:
        assert client.get(f'/api/v1/attachments/{aid}').status_code == 404
        assert client.get(f'/api/v1/attachments/{aid}/download').status_code == 404
    with database[0]() as db:
        assert all(row.deleted_at is not None for row in db.scalars(select(Attachment)))
    assert len(storage.objects) == 2  # Logical deletion never removes object bytes.
    assert upload(client, child, pdf).status_code == 404


def test_storage_failure_no_metadata(client, target, storage, pdf, database):
    storage.fail_put = True
    response = upload(client, target[2], pdf)
    assert response.status_code == 503 and 'private storage detail' not in response.text
    assert storage.objects == {}
    with database[0]() as db:
        assert db.scalar(select(Attachment)) is None


@pytest.mark.parametrize('cleanup_fails', [False, True])
def test_commit_failure_cleanup(client, target, storage, pdf, database, monkeypatch, cleanup_fails):
    storage.fail_cleanup = cleanup_fails
    session_class = database[0].class_
    original = session_class.commit
    commit_attempts = []
    def failing_commit(db):
        if any(isinstance(obj, Attachment) for obj in db.new):
            commit_attempts.append(True)
            raise SQLAlchemyError('private DB detail')
        return original(db)
    monkeypatch.setattr(session_class, 'commit', failing_commit)
    response = upload(client, target[2], pdf)
    assert response.status_code == 503 and 'private DB detail' not in response.text
    assert storage.put_calls == 1 and commit_attempts == [True]
    assert bool(storage.objects) == cleanup_fails
    if cleanup_fails:
        assert response.json()['error']['code'] == 'attachment_cleanup_failed'
    with database[0]() as db:
        assert db.scalar(select(Attachment)) is None


def test_missing_object(client, target, storage, pdf):
    aid = upload(client, target[2], pdf).json()['id']
    storage.objects.clear()
    response = client.get(f'/api/v1/attachments/{aid}/download')
    assert response.status_code == 503 and 'private missing key' not in response.text


def test_public_bucket_refused(client, target, storage, pdf):
    storage.policy = '{"Statement":[{"Principal":"*"}]}'
    assert upload(client, target[2], pdf).status_code == 503
    assert storage.put_calls == 0


def test_constraints(client, target, pdf, database):
    aid = upload(client, target[2], pdf).json()['id']
    with database[0]() as db:
        inspector = inspect(db.connection())
        assert any(i['column_names'] == ['page_id'] for i in inspector.get_indexes('attachments'))
        assert len(inspector.get_foreign_keys('attachments')) == 2
        with pytest.raises(IntegrityError):
            db.execute(update(Attachment).where(Attachment.id == UUID(aid)).values(size_bytes=0))
            db.commit()
        db.rollback()
        assert db.get(Attachment, UUID(aid)).size_bytes == len(pdf)


def test_unauthenticated(client):
    assert client.get(f'/api/v1/attachments/{uuid4()}').status_code == 401


def test_pdf_validation_limits(tmp_path, monkeypatch):
    import subprocess
    path = tmp_path / 'input.pdf'
    path.write_bytes(b'%PDF-1.7\n%%EOF')
    def timeout(*args, **kwargs):
        assert kwargs['timeout'] == 10
        raise subprocess.TimeoutExpired(args[0], 10)
    monkeypatch.setattr(service.subprocess, 'run', timeout)
    with pytest.raises(HTTPException) as exc:
        service.validate_pdf(str(path))
    assert exc.value.status_code == 422


def test_response_closes_on_send_failure():
    import asyncio
    close = Mock()
    response = ObjectResponse(iter([b'chunk']), close)
    async def receive():
        await asyncio.sleep(10)
        return {'type': 'http.disconnect'}
    async def send(message):
        raise OSError('client disconnected')
    with pytest.raises(Exception):
        asyncio.run(response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send))
    close.assert_called_once()


def test_lost_commit_ack_does_not_delete_committed_object(client, target, storage, pdf, database, monkeypatch):
    session_class = database[0].class_
    original = session_class.commit
    def commit_then_fail(db):
        attachment_write = any(isinstance(obj, Attachment) for obj in db.new)
        original(db)
        if attachment_write:
            raise SQLAlchemyError('lost acknowledgement')
    monkeypatch.setattr(session_class, 'commit', commit_then_fail)
    assert upload(client, target[2], pdf).status_code == 503
    assert storage.put_calls == 1
    with database[0]() as db:
        obj = db.scalar(select(Attachment))
        assert obj is not None and obj.object_key in storage.objects


def test_ambiguous_commit_keeps_object_for_reconciliation(tmp_path):
    path = tmp_path / 'uploaded.pdf'
    path.write_bytes(b'pdf')
    client = Storage()
    db = Mock()
    db.commit.side_effect = SQLAlchemyError('lost commit')
    db.scalar.side_effect = SQLAlchemyError('cannot reconcile')
    with pytest.raises(HTTPException) as exc:
        service.upload_and_commit(db, client, 'private', uuid4(), uuid4(), 'a.pdf', str(path), 3)
    assert exc.value.status_code == 503 and len(client.objects) == 1
    assert client.put_calls == 1
    db.commit.assert_called_once()
    db.rollback.assert_called_once()
    db.scalar.assert_called_once()


def test_truncated_stream_closes_resources(client, target, storage, pdf, monkeypatch):
    aid = upload(client, target[2], pdf).json()['id']
    original = storage.get_object
    def truncated(bucket, key):
        response = original(bucket, key)
        response.seek(len(pdf) - 10)
        return response
    monkeypatch.setattr(storage, 'get_object', truncated)
    with pytest.raises(Exception):
        client.get(f'/api/v1/attachments/{aid}/download')
    assert storage.last_response.closed and storage.last_response.released


def test_encrypted_pdf_rejected(client, target, storage):
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt('test-only')
    output = io.BytesIO()
    writer.write(output)
    assert upload(client, target[2], output.getvalue()).status_code == 422
    assert storage.put_calls == 0


def test_temporary_upload_files_removed(client, target, storage, pdf):
    import os
    assert upload(client, target[2], pdf).status_code == 201
    assert all(not os.path.exists(path) for path in storage.temporary_paths)



def test_mock_private_bucket_matches_sdk_error_contract():
    client = Storage()
    with pytest.raises(S3Error) as exc:
        client.get_bucket_policy('private')
    assert exc.value.code == 'NoSuchBucketPolicy'
    # Missing policy is the one expected private-bucket outcome, not a 503.
    service.ensure_private_bucket(client, 'private')
    assert client.put_calls == 0


def test_bucket_check_propagates_unexpected_storage_errors():
    client = Storage()
    client.get_bucket_policy = Mock(side_effect=S3Error(
        response=Mock(), code='AccessDenied', message='denied',
        resource=None, request_id=None, host_id=None))
    with pytest.raises(S3Error) as exc:
        service.ensure_private_bucket(client, 'private')
    assert exc.value.code == 'AccessDenied'


def test_valid_pdf_subprocess_independently(tmp_path, pdf):
    # Keep actual bounded parsing covered independently of mocked MinIO and DB.
    path = tmp_path / 'valid.pdf'
    path.write_bytes(pdf)
    service.validate_pdf(str(path))



@pytest.mark.parametrize('startup_error', [FileNotFoundError, PermissionError, OSError])
def test_pdf_subprocess_startup_failure_is_sanitized(client, target, storage, pdf,
                                                    database, monkeypatch, startup_error):
    def cannot_start(*args, **kwargs):
        assert kwargs['timeout'] == 10
        assert kwargs['check'] is False
        raise startup_error('private executable path and operating-system detail')
    monkeypatch.setattr(service.subprocess, 'run', cannot_start)
    response = upload(client, target[2], pdf)
    assert response.status_code == 503
    assert response.json() == {'error': {
        'code': 'pdf_validation_unavailable',
        'message': 'PDF validation temporarily unavailable'}}
    assert 'private' not in response.text
    assert storage.put_calls == 0
    with database[0]() as db:
        assert db.scalar(select(Attachment)) is None
