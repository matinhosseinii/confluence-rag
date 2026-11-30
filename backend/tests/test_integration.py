"""Producer/API regression tests against the shared disposable PostgreSQL fixture."""
from uuid import uuid4, UUID
import pytest
from sqlalchemy import select, func
from app.db.models import ChangeEvent, AuditLog, ServiceAccount, User, Page, Group
from app.core.security import new_token, token_hash
from test_auth import login
from test_knowledge import space, page, restrict
from test_attachments import storage, pdf, upload


@pytest.fixture
def credential(database):
    token = new_token()
    with database[0]() as db:
        db.add(ServiceAccount(name='integration', token_hash=token_hash(token)))
        db.commit()
    return {'Authorization': f'Bearer {token}'}


def test_service_separation(client, credential, database):
    assert client.get('/api/v1/integration/documents').status_code == 401
    login(client)
    assert client.get('/api/v1/integration/documents').status_code == 401
    assert client.get('/api/v1/integration/documents', headers=credential).status_code == 200
    client.cookies.clear()
    assert client.post('/api/v1/spaces', headers=credential, json={'key': 'bad', 'name': 'bad'}).status_code == 401
    with database[0]() as db:
        db.scalar(select(ServiceAccount)).is_active = False
        db.commit()
    assert client.get('/api/v1/integration/documents', headers=credential).status_code == 401


def test_documents_replay_and_pdf(client, credential, database, storage, pdf):
    login(client)
    checkpoint = client.get('/api/v1/integration/changes', headers=credential).json()['checkpoint']
    sid = space(client, mode='private')
    root = page(client, sid)
    child = page(client, sid, root)
    restrict(client, root, [])
    aid = upload(client, child, pdf).json()['id']
    items = []
    cursor = None
    while True:
        params = {'limit': 1}
        if cursor:
            params['cursor'] = cursor
        data = client.get('/api/v1/integration/documents', headers=credential, params=params).json()
        items.extend(data['items'])
        cursor = data['next_cursor']
        if cursor is None:
            break
    assert {d['id'] for d in items} == {root, child, aid}
    assert 'object_key' not in str(items) and 'content' not in items[0]
    assert client.get(f'/api/v1/integration/documents/page/{root}/content', headers=credential).text.startswith('# فارسی')
    response = client.get(f'/api/v1/integration/documents/attachment/{aid}/content', headers=credential)
    assert response.content == pdf and storage.last_response.released
    events = client.get('/api/v1/integration/changes', headers=credential, params={'after': checkpoint}).json()
    assert {e['resource_id'] for e in events['items']} >= {root, child, aid}
    assert [e['sequence'] for e in events['items']] == sorted(e['sequence'] for e in events['items'])
    replay = client.get('/api/v1/integration/changes', headers=credential, params={'after': checkpoint}).json()
    assert replay == events
    assert client.delete(f'/api/v1/pages/{root}').status_code == 204
    assert client.get('/api/v1/integration/documents', headers=credential).json()['items'] == []
    deleted = client.get('/api/v1/integration/changes', headers=credential,
                         params={'after': events['next_after']}).json()['items']
    assert {e['resource_id'] for e in deleted if e['event_type'].endswith('.delete')} == {root, child, aid}
    assert client.get('/api/v1/integration/documents/invalid/' + root, headers=credential).status_code == 422


@pytest.mark.parametrize('role', ['admin', 'editor', 'viewer'])
def test_batch_current_access(client, credential, database, role):
    login(client)
    sid = space(client)
    root = page(client, sid)
    child = page(client, sid, root)
    with database[0]() as db:
        uid = str(db.scalar(select(User.id).where(User.username == role)))
    body = {'user_id': uid, 'documents': [{'type': 'page', 'id': child}, {'type': 'page', 'id': str(uuid4())}]}
    response = client.post('/api/v1/integration/permissions/check-batch', headers=credential, json=body)
    assert response.status_code == 200 and [r['allowed'] for r in response.json()['results']] == [True, False]
    restrict(client, root, [])
    response = client.post('/api/v1/integration/permissions/check-batch', headers=credential, json=body)
    assert response.json()['results'][0]['allowed'] == (role == 'admin')
    with database[0]() as db:
        user = db.get(User, UUID(uid))
        user.is_active = False
        db.commit()
    assert not client.post('/api/v1/integration/permissions/check-batch', headers=credential, json=body).json()['results'][0]['allowed']
    assert client.get(f'/api/v1/integration/users/{uid}', headers=credential).json()['is_active'] is False


def test_atomic_rollback_and_audit(client, database):
    login(client)
    with database[0]() as db:
        before = db.scalar(select(func.count()).select_from(ChangeEvent))
        db.add(Group(name='rolled-back'))
        db.flush()
        assert db.scalar(select(func.count()).select_from(ChangeEvent)) == before + 1
        db.rollback()
    with database[0]() as db:
        assert db.scalar(select(func.count()).select_from(ChangeEvent)) == before
    sid = space(client)
    pid = page(client, sid)
    assert client.patch(f'/api/v1/pages/{pid}', json={'expected_version': 1, 'content': 'PRIVATE-BODY'}).status_code == 200
    assert client.post('/api/v1/auth/login', json={'username': 'missing', 'password': 'PRIVATE-PASSWORD'}).status_code == 401
    with database[0]() as db:
        audits = db.scalars(select(AuditLog)).all()
        assert any(a.action == 'login.failed' for a in audits)
        assert any(a.actor_user_id is not None and a.resource_id == UUID(pid) for a in audits)
        rendered = str([a.details for a in audits]) + str([e.payload for e in db.scalars(select(ChangeEvent))])
        assert 'PRIVATE-BODY' not in rendered and 'PRIVATE-PASSWORD' not in rendered


def test_administration_event_coverage(client, credential, database):
    login(client)
    sid = space(client)
    pid = page(client, sid)
    group = client.post('/api/v1/groups', json={'name': 'HR-integration'}).json()['id']
    user = client.post('/api/v1/users', json={'username': 'member', 'password': 'long-test-password', 'role': 'viewer'}).json()['id']
    assert client.put(f'/api/v1/users/{user}/groups', json={'group_ids': [group]}).status_code == 200
    assert client.patch(f'/api/v1/users/{user}', json={'role': 'editor', 'is_active': False}).status_code == 200
    assert client.patch(f'/api/v1/spaces/{sid}', json={'access_mode': 'restricted'}).status_code == 200
    assert client.put(f'/api/v1/spaces/{sid}/permissions', json={'group_ids': [group]}).status_code == 200
    restrict(client, pid, [group])
    events = client.get('/api/v1/integration/changes', headers=credential, params={'limit': 500}).json()['items']
    pairs = {(e['resource_type'], e['event_type']) for e in events}
    assert {('user', 'user.insert'), ('user', 'user.update'), ('user', 'user.permissions_changed'),
            ('space', 'space.update'), ('space', 'space.permissions_changed'), ('page', 'page.update')} <= pairs
    with database[0]() as db:
        before = db.scalar(select(func.count()).select_from(ChangeEvent))
    assert client.put(f'/api/v1/spaces/{sid}/permissions', json={'group_ids': [str(uuid4())]}).status_code == 404
    with database[0]() as db:
        assert db.scalar(select(func.count()).select_from(ChangeEvent)) == before


def test_batch_attachment_hr_revocation(client, credential, database, storage, pdf):
    login(client)
    sid = space(client)
    root = page(client, sid)
    child = page(client, sid, root)
    aid = upload(client, child, pdf).json()['id']
    gid = client.post('/api/v1/groups', json={'name': 'HR-check'}).json()['id']
    with database[0]() as db:
        editor = str(db.scalar(select(User.id).where(User.username == 'editor')))
        viewer = str(db.scalar(select(User.id).where(User.username == 'viewer')))
    restrict(client, root, [gid])
    assert client.put(f'/api/v1/users/{editor}/groups', json={'group_ids': [gid]}).status_code == 200
    def check(uid):
        return client.post('/api/v1/integration/permissions/check-batch', headers=credential, json={
            'user_id': uid, 'documents': [{'type': 'attachment', 'id': aid}]}).json()['results'][0]['allowed']
    assert check(editor) is True and check(viewer) is False
    assert client.put(f'/api/v1/users/{editor}/groups', json={'group_ids': []}).status_code == 200
    assert check(editor) is False
    assert check(str(uuid4())) is False
    assert client.delete(f'/api/v1/attachments/{aid}').status_code == 204
    assert check(editor) is False



def test_change_feed_bounded_cursor(client, credential):
    login(client)
    sid = space(client)
    page(client, sid)
    page(client, sid)
    after = 0
    seen = []
    while True:
        response = client.get('/api/v1/integration/changes', headers=credential,
                              params={'after': after, 'limit': 1})
        assert response.status_code == 200
        body = response.json()
        if not body['items']:
            break
        assert len(body['items']) == 1 and body['items'][0]['sequence'] > after
        after = body['next_after']
        seen.append(after)
    assert len(seen) >= 3 and seen == sorted(set(seen))
    assert client.get('/api/v1/integration/changes?limit=501', headers=credential).status_code == 422
    assert client.get('/api/v1/integration/documents?cursor=bad', headers=credential).status_code == 422
    assert client.post('/api/v1/integration/permissions/check-batch', headers=credential,
                       json={'user_id': str(uuid4()), 'documents': [], 'role': 'admin'}).status_code == 422
