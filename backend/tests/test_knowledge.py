"""Commit 3 tests use the shared PostgreSQL/savepoint fixture, never SQLite."""
from uuid import UUID, uuid4
import pytest
from sqlalchemy import select, update, text, inspect
from sqlalchemy.exc import IntegrityError
from app.db.models import Page, Space, Group, User, UserGroup
from test_auth import login


def space(client, key='KB', mode='all_authenticated'):
    response = client.post('/api/v1/spaces', json={'key': key, 'name': 'دانش‌نامه', 'access_mode': mode})
    assert response.status_code == 201, response.text
    return response.json()['id']


def page(client, sid, parent=None, title='صفحه'):
    response = client.post(f'/api/v1/spaces/{sid}/pages', json={
        'parent_id': parent, 'title': title, 'content': '# فارسی\nمی‌روم <script>alert(1)</script>'})
    assert response.status_code == 201, response.text
    return response.json()['id']


def restrict(client, pid, groups, enabled=True):
    response = client.put(f'/api/v1/pages/{pid}/restrictions', json={
        'restriction_enabled': enabled, 'group_ids': groups})
    assert response.status_code == 200, response.text


@pytest.fixture
def tree(client, database):
    login(client)
    sid = space(client)
    root = page(client, sid)
    child = page(client, sid, root)
    leaf = page(client, sid, child)
    with database[0]() as db:
        hr, eng = Group(name='HR'), Group(name='Engineering')
        db.add_all([hr, eng])
        db.flush()
        editor = db.scalar(select(User).where(User.username == 'editor'))
        viewer = db.scalar(select(User).where(User.username == 'viewer'))
        db.add_all([UserGroup(user_id=editor.id, group_id=hr.id),
                    UserGroup(user_id=viewer.id, group_id=eng.id)])
        db.commit()
        return sid, root, child, leaf, str(hr.id), str(eng.id)


def test_space_modes_and_hidden_metadata(client, tree):
    sid, root, child, leaf, hr, eng = tree
    private = client.post('/api/v1/spaces', json={'key': 'PRIVATE', 'name': 'secret'})
    assert private.status_code == 201 and private.json()['access_mode'] == 'private'
    private_id = private.json()['id']
    restricted = space(client, 'HR', 'restricted')
    assert client.put(f'/api/v1/spaces/{restricted}/permissions', json={'group_ids': [hr]}).status_code == 200
    login(client, 'editor')
    assert client.get(f'/api/v1/spaces/{sid}').status_code == 200
    assert client.get(f'/api/v1/spaces/{restricted}').status_code == 200
    hidden = client.get(f'/api/v1/spaces/{private_id}')
    missing = client.get(f'/api/v1/spaces/{uuid4()}')
    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()
    ids = [s['id'] for s in client.get('/api/v1/spaces').json()]
    assert private_id not in ids and restricted in ids
    login(client, 'viewer')
    assert client.get(f'/api/v1/spaces/{restricted}').status_code == 404
    login(client)
    assert client.put(f'/api/v1/spaces/{restricted}/permissions', json={'group_ids': []}).status_code == 200
    login(client, 'editor')
    assert client.get(f'/api/v1/spaces/{restricted}').status_code == 404


def test_ancestor_and_filters(client, tree):
    sid, root, child, leaf, hr, eng = tree
    restrict(client, root, [hr])
    restrict(client, child, [eng])
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{root}').status_code == 200
    assert client.get(f'/api/v1/pages/{child}').status_code == 404
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 404
    assert client.get(f'/api/v1/pages/{root}/children').json() == []
    assert [p['id'] for p in client.get(f'/api/v1/spaces/{sid}/pages').json()] == [root]
    assert client.get(f'/api/v1/spaces/{sid}/pages?offset=1&limit=1').json() == []
    login(client, 'viewer')
    assert client.get(f'/api/v1/pages/{child}').status_code == 404
    login(client)
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 200
    restrict(client, child, [])
    assert client.get(f'/api/v1/pages/{child}/restrictions').json() == {'restriction_enabled': True, 'group_ids': []}
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 404
    login(client)
    restrict(client, child, [], False)
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 200


def test_multiple_levels_and_membership_revocation(client, tree, database):
    sid, root, child, leaf, hr, eng = tree
    restrict(client, root, [hr])
    restrict(client, child, [eng])
    with database[0]() as db:
        editor = db.scalar(select(User).where(User.username == 'editor'))
        uid = str(editor.id)
    assert client.put(f'/api/v1/users/{uid}/groups', json={'group_ids': [hr, eng]}).status_code == 200
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 200
    login(client)
    assert client.put(f'/api/v1/users/{uid}/groups', json={'group_ids': [eng]}).status_code == 200
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 404


@pytest.mark.parametrize('method,path,body', [
    ('post', '/spaces', {'key': 'DENIED', 'name': 'denied'}),
    ('patch', '/spaces/{sid}', {'name': 'denied'}),
    ('get', '/spaces/{sid}/permissions', None),
    ('put', '/spaces/{sid}/permissions', {'group_ids': []}),
    ('get', '/pages/{root}/restrictions', None),
    ('put', '/pages/{root}/restrictions', {'restriction_enabled': False, 'group_ids': []}),
])
def test_editor_cannot_administer(client, tree, method, path, body):
    sid, root, *_ = tree
    login(client, 'editor')
    kwargs = {'json': body} if body is not None else {}
    assert client.request(method, '/api/v1' + path.format(sid=sid, root=root), **kwargs).status_code == 403


def test_viewer_read_only_and_editor_writes(client, tree):
    sid, root, *_ = tree
    login(client, 'viewer')
    assert client.get(f'/api/v1/pages/{root}').status_code == 200
    assert client.post(f'/api/v1/spaces/{sid}/pages', json={'title': 'denied'}).status_code == 403
    assert client.patch(f'/api/v1/pages/{root}', json={'expected_version': 1, 'title': 'denied'}).status_code == 403
    assert client.delete(f'/api/v1/pages/{root}').status_code == 403
    login(client, 'editor')
    created = page(client, sid, root)
    response = client.patch(f'/api/v1/pages/{created}', json={'expected_version': 1, 'content': 'متن تازه'})
    assert response.status_code == 200 and response.json()['version'] == 2
    assert client.delete(f'/api/v1/pages/{created}').status_code == 204


def test_optimistic_lock_and_unicode(client, tree):
    sid, root, *_ = tree
    original = client.get(f'/api/v1/pages/{root}').json()
    assert original['version'] == 1 and 'می‌روم' in original['content']
    assert '<script>' in original['content']  # Plain JSON text, never rendered HTML.
    first = client.patch(f'/api/v1/pages/{root}', json={'expected_version': 1, 'title': 'اول'})
    assert first.status_code == 200 and first.json()['version'] == 2
    assert client.patch(f'/api/v1/pages/{root}', json={'expected_version': 1, 'title': 'دوم'}).status_code == 409
    assert client.get(f'/api/v1/pages/{root}').json()['title'] == 'اول'
    next_write = client.patch(f'/api/v1/pages/{root}', json={'expected_version': 2, 'content': 'تازه'})
    assert next_write.status_code == 200 and next_write.json()['version'] == 3


def test_parents_and_no_movement(client, tree):
    sid, root, child, *_ = tree
    other = space(client, 'OTHER')
    assert client.post(f'/api/v1/spaces/{other}/pages', json={'title': 'bad', 'parent_id': root}).status_code == 422
    assert client.post(f'/api/v1/spaces/{sid}/pages', json={'title': 'bad', 'parent_id': str(uuid4())}).status_code == 404
    assert client.patch(f'/api/v1/pages/{root}', json={'expected_version': 1, 'parent_id': child}).status_code == 422
    assert client.post(f'/api/v1/spaces/{sid}/pages', json={'title': 'bad', 'restriction_enabled': False}).status_code == 422


def test_cascade_and_deleted_parent(client, tree, database):
    sid, root, child, leaf, hr, eng = tree
    restrict(client, child, [])
    login(client, 'editor')
    assert client.delete(f'/api/v1/pages/{root}').status_code == 204
    for pid in [root, child, leaf]:
        assert client.get(f'/api/v1/pages/{pid}').status_code == 404
        assert client.patch(f'/api/v1/pages/{pid}', json={'expected_version': 1, 'title': 'bad'}).status_code == 404
    assert client.get(f'/api/v1/spaces/{sid}/pages').json() == []
    assert client.post(f'/api/v1/spaces/{sid}/pages', json={'title': 'bad', 'parent_id': root}).status_code == 404
    login(client)
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 404
    with database[0]() as db:
        rows = db.scalars(select(Page).where(Page.space_id == UUID(sid))).all()
        assert len(rows) == 3 and all(p.deleted_at is not None for p in rows)
        assert len({p.deleted_at for p in rows}) == 1


def test_permission_replacement_atomic_and_immediate(client, tree):
    sid, root, child, leaf, hr, eng = tree
    restrict(client, root, [hr])
    bad = client.put(f'/api/v1/pages/{root}/restrictions', json={'restriction_enabled': False, 'group_ids': [str(uuid4())]})
    assert bad.status_code == 404
    assert client.get(f'/api/v1/pages/{root}/restrictions').json() == {'restriction_enabled': True, 'group_ids': [hr]}
    assert client.patch(f'/api/v1/spaces/{sid}', json={'access_mode': 'restricted'}).status_code == 200
    assert client.put(f'/api/v1/spaces/{sid}/permissions', json={'group_ids': [hr, hr]}).status_code == 200
    assert client.put(f'/api/v1/spaces/{sid}/permissions', json={'group_ids': [str(uuid4())]}).status_code == 404
    assert client.get(f'/api/v1/spaces/{sid}/permissions').json()['group_ids'] == [hr]
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 200
    login(client)
    restrict(client, root, [eng])
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 404


def test_space_validation_and_uniqueness(client):
    login(client)
    space(client)
    assert client.post('/api/v1/spaces', json={'key': 'KB', 'name': 'duplicate'}).status_code == 409
    assert client.post('/api/v1/spaces', json={'key': 'bad key', 'name': 'bad'}).status_code == 422
    assert client.post('/api/v1/spaces', json={'key': 'X', 'name': '  '}).status_code == 422
    assert client.get('/api/v1/spaces?limit=101').status_code == 422


def test_unauthenticated(client):
    assert client.get('/api/v1/spaces').status_code == 401
    assert client.get(f'/api/v1/pages/{uuid4()}').status_code == 401


def test_database_constraints(client, tree, database):
    sid, root, child, leaf, *_ = tree
    other = space(client, 'OTHER')
    with database[0]() as db:
        author = db.scalar(select(User.id).where(User.username == 'admin'))
        db.add(Page(space_id=UUID(other), parent_id=UUID(root), author_id=author, title='bad', content=''))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        with pytest.raises(IntegrityError):
            db.execute(update(Page).where(Page.id == UUID(root)).values(version=0))
            db.commit()
        db.rollback()
        with pytest.raises(IntegrityError):
            db.execute(update(Page).where(Page.id == UUID(root)).values(parent_id=UUID(leaf)))
            db.commit()
        db.rollback()
        # Even direct SQL multi-row inserts cannot introduce a cycle.
        a, b = uuid4(), uuid4()
        with pytest.raises(IntegrityError):
            db.execute(text('''INSERT INTO pages
              (id, space_id, parent_id, title, content, version, author_id, restriction_enabled, created_at, updated_at)
              VALUES (:a,:s,:b,'a','',1,:u,false,now(),now()),
                     (:b,:s,:a,'b','',1,:u,false,now(),now())'''),
                       {'a': a, 'b': b, 's': UUID(sid), 'u': author})
            db.commit()
        db.rollback()
        assert db.get(Page, UUID(root)).version == 1
        inspector = inspect(db.connection())
        assert any(i['column_names'] == ['space_id', 'parent_id'] for i in inspector.get_indexes('pages'))
        assert len(inspector.get_foreign_keys('pages')) == 3


def test_hidden_write_and_acl_foreign_key_rollback(client, tree, database):
    sid, root, child, leaf, hr, eng = tree
    restrict(client, root, [hr])
    # An ACL-referenced group cannot be deleted; its existing membership remains.
    assert client.delete(f'/api/v1/groups/{hr}').status_code == 409
    with database[0]() as db:
        editor = db.scalar(select(User).where(User.username == 'editor'))
        assert db.scalar(select(UserGroup).where(UserGroup.user_id == editor.id,
                                                 UserGroup.group_id == UUID(hr))) is not None
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{leaf}').status_code == 200
    login(client)
    restrict(client, root, [eng])
    login(client, 'editor')
    assert client.patch(f'/api/v1/pages/{leaf}', json={'expected_version': 1, 'title': 'bad'}).status_code == 404
    assert client.delete(f'/api/v1/pages/{root}').status_code == 404
    assert client.post(f'/api/v1/spaces/{sid}/pages', json={'title': 'bad', 'parent_id': root}).status_code == 404


def test_deep_hierarchy_without_python_recursion(client, tree, database):
    sid, root, *_ = tree
    # Bulk fixture construction avoids hundreds of HTTP requests. PostgreSQL
    # traversal, not Python recursion, handles the resulting deep chain.
    with database[0]() as db:
        author = db.scalar(select(User.id).where(User.username == 'admin'))
        parent = UUID(root)
        for _ in range(1100):
            obj = Page(id=uuid4(), space_id=UUID(sid), parent_id=parent,
                       title='عمیق', content='', author_id=author)
            db.add(obj)
            db.flush()
            parent = obj.id
        db.commit()
        deepest = str(parent)
    login(client, 'editor')
    assert client.get(f'/api/v1/pages/{deepest}').status_code == 200
    assert client.delete(f'/api/v1/pages/{root}').status_code == 204
    assert client.get(f'/api/v1/pages/{deepest}').status_code == 404
