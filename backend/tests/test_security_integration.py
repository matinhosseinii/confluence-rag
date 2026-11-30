"""Negative integration contract and confidentiality regressions."""
import json
from uuid import uuid4, UUID

import pytest
from sqlalchemy import select

from app.api.auth_dependencies import COOKIE
from app.db.models import Attachment, AuditLog, ChangeEvent, ServiceAccount, User
from test_auth import login
from test_attachments import pdf, storage, upload
from test_integration import credential
from test_knowledge import page, restrict, space


def service_requests(client, headers):
    resource_id = uuid4()
    for path in ['/documents', '/changes', f'/users/{resource_id}',
                 f'/documents/page/{resource_id}', f'/documents/page/{resource_id}/content',
                 f'/documents/attachment/{resource_id}', f'/documents/attachment/{resource_id}/content']:
        yield client.get('/api/v1/integration' + path, headers=headers)
    yield client.post('/api/v1/integration/permissions/check-batch', headers=headers,
                      json={'user_id': str(resource_id), 'documents': []})


def test_all_service_endpoints_reject_human_missing_invalid_and_revoked_tokens(client, credential, database):
    login(client)
    human_token = client.cookies[COOKIE]
    for headers in [{}, {'Authorization': 'Bearer invalid-service-secret'},
                    {'Authorization': f'Bearer {human_token}'}]:
        for response in service_requests(client, headers):
            assert response.status_code == 401
            assert human_token not in response.text and 'invalid-service-secret' not in response.text
    with database[0]() as db:
        db.scalar(select(ServiceAccount)).is_active = False
        db.commit()
    assert all(r.status_code == 401 for r in service_requests(client, credential))


def test_service_credentials_never_replace_human_sessions(client, credential):
    # Bearer-only requests, then the same service secret forged as a cookie.
    token = credential['Authorization'].split(' ', 1)[1]
    for forged_cookie in [False, True]:
        client.cookies.clear()
        if forged_cookie:
            client.cookies.set(COOKIE, token)
        for method, path, body in [
            ('GET', '/auth/me', None), ('GET', '/users', None), ('GET', '/groups', None),
            ('POST', '/spaces', {'key': 'DENIED', 'name': 'denied'}),
            ('PATCH', f'/users/{uuid4()}', {'role': 'admin'}),
            ('PATCH', f'/pages/{uuid4()}', {'expected_version': 1, 'title': 'denied'}),
            ('DELETE', f'/attachments/{uuid4()}', None),
        ]:
            kwargs = {} if body is None else {'json': body}
            response = client.request(method, '/api/v1' + path, headers=credential, **kwargs)
            assert response.status_code == 401
            assert token not in response.text


@pytest.mark.parametrize('body', [
    {}, [], {'user_id': 'not-a-uuid', 'documents': []},
    {'documents': [], 'user_id': str(uuid4()), 'role': 'admin'},
    {'documents': None, 'user_id': str(uuid4())},
    {'documents': [{'type': 'space', 'id': str(uuid4())}], 'user_id': str(uuid4())},
    {'documents': [{'type': 'page', 'id': 'bad'}], 'user_id': str(uuid4())},
    {'documents': [{'type': 'page', 'id': str(uuid4()), 'allowed': True}], 'user_id': str(uuid4())},
    {'documents': [{'type': 'page', 'id': str(uuid4())}] * 101, 'user_id': str(uuid4())},
])
def test_malformed_permission_batches_are_rejected(client, credential, body):
    response = client.post('/api/v1/integration/permissions/check-batch', headers=credential, json=body)
    assert response.status_code == 422
    assert response.json() == {'error': {'code': 'validation_error', 'message': 'Invalid request'}}


def test_service_enumeration_content_and_events_preserve_storage_boundaries(client, credential, database, storage, pdf):
    login(client)
    sid = space(client, mode='private')
    root = page(client, sid)
    child = page(client, sid, root)
    aid = upload(client, child, pdf).json()['id']
    body_secret = 'CONFIDENTIAL-body-marker'
    assert client.patch(f'/api/v1/pages/{child}', json={
        'expected_version': 1, 'content': body_secret}).status_code == 200
    restrict(client, root, [])
    with database[0]() as db:
        obj = db.get(Attachment, UUID(aid))
        key = obj.object_key
        hashes = [db.scalar(select(ServiceAccount.token_hash)),
                  db.scalar(select(User.password_hash).where(User.username == 'admin'))]
    responses = [client.get('/api/v1/integration/documents', headers=credential),
                 client.get(f'/api/v1/integration/documents/page/{child}', headers=credential),
                 client.get(f'/api/v1/integration/documents/attachment/{aid}', headers=credential),
                 client.get('/api/v1/integration/changes', headers=credential)]
    assert all(r.status_code == 200 for r in responses)
    for response in responses:
        for secret in [key, body_secret, credential['Authorization'].split()[1], *hashes]:
            assert secret not in response.text
    response = client.get(f'/api/v1/integration/documents/attachment/{aid}/content', headers=credential)
    assert response.status_code == 200 and response.content == pdf
    assert response.headers['cache-control'] == 'private, no-store'
    assert 'location' not in response.headers and key not in str(response.headers)
    assert storage.last_response.closed and storage.last_response.released
    with database[0]() as db:
        serialized = json.dumps([a.details for a in db.scalars(select(AuditLog))])
        serialized += json.dumps([e.payload for e in db.scalars(select(ChangeEvent))])
        assert all(secret not in serialized for secret in [key, body_secret, *hashes])
    assert client.delete(f'/api/v1/pages/{root}').status_code == 204
    assert client.get('/api/v1/integration/documents', headers=credential).json()['items'] == []
    for kind, rid in [('page', root), ('page', child), ('attachment', aid)]:
        for suffix in ['', '/content']:
            assert client.get(f'/api/v1/integration/documents/{kind}/{rid}{suffix}',
                              headers=credential).status_code == 404
    # Admin bypass never grants access to tombstoned documents.
    with database[0]() as db:
        uid = str(db.scalar(select(User.id).where(User.username == 'admin')))
    response = client.post('/api/v1/integration/permissions/check-batch', headers=credential, json={
        'user_id': uid, 'documents': [{'type': 'page', 'id': child}, {'type': 'attachment', 'id': aid}]})
    assert response.status_code == 200
    assert [r['allowed'] for r in response.json()['results']] == [False, False]


def test_document_pagination_is_repeatable_across_type_boundary(client, credential, storage, pdf):
    login(client)
    sid = space(client)
    ids = [page(client, sid) for _ in range(3)]
    aids = [upload(client, pid, pdf).json()['id'] for pid in ids]
    def scan():
        cursor = None
        rows = []
        for _ in range(7):
            params = {'limit': 1}
            if cursor is not None:
                params['cursor'] = cursor
            response = client.get('/api/v1/integration/documents', headers=credential, params=params)
            assert response.status_code == 200
            data = response.json()
            rows.extend((item['type'], item['id']) for item in data['items'])
            cursor = data['next_cursor']
            if cursor is None:
                return rows
        pytest.fail('Document cursor did not terminate')
    expected = sorted([('page', pid) for pid in ids] + [('attachment', aid) for aid in aids])
    assert scan() == scan() == expected
