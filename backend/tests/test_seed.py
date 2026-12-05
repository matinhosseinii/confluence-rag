"""Seed/reset tests: disposable PostgreSQL fixture and isolated mock object store."""
import os
from uuid import uuid4
from unittest.mock import Mock
import pytest
from sqlalchemy import select, func, delete
from sqlalchemy.exc import SQLAlchemyError
from app.core.security import verify_password, password_hasher
from app.db.models import (User, Group, Space, Page, Attachment, UserGroup,
                           SpacePermission, PageRestriction,
                           AuditLog, ChangeEvent, Session, now)
from app.seed import runner
from app.seed.dataset import USERS, GROUPS, SPACES, PAGES, PDFS, identity, DATASET_ID
from app.services.access import visible_pages
from test_attachments import Storage
from test_auth import PASSWORD


@pytest.fixture
def seeded_tools(database):
    return database[0], Storage(), database[1]


def apply(tools, password=PASSWORD):
    factory, client, settings = tools
    return runner.apply(factory, client, settings, password)


def test_inventory_idempotency_and_authentication(seeded_tools, client):
    factory, store, _ = seeded_tools
    assert 'Created 8' in apply(seeded_tools)
    with factory() as db:
        before = {u.username: u.password_hash for u in db.scalars(select(User).where(
            User.id.in_([identity('user', u[0]) for u in USERS])))}
        for name, role, groups in USERS:
            user = db.get(User, identity('user', name))
            assert user.is_active and user.role.value == role
            assert verify_password(user.password_hash, PASSWORD)
            actual = set(db.scalars(select(Group.name).join(UserGroup).where(UserGroup.user_id == user.id)))
            assert actual == set(groups)
        assert len(set(before.values())) == 8  # Independently salted hashes.
        rows = runner.load(db)
        assert {kind: len(items) for kind, items in rows.items()} == {
            'user': 8, 'group': 3, 'space': 4, 'page': 20, 'attachment': 5}
        count = db.scalar(select(func.count()).select_from(ChangeEvent))
        audits = db.scalar(select(func.count()).select_from(AuditLog))
        assert 'می‌روم' in db.get(Page, identity('page', 'writing')).content
    assert 'already present' in apply(seeded_tools, 'different-valid-password')
    with factory() as db:
        assert count == db.scalar(select(func.count()).select_from(ChangeEvent))
        assert audits == db.scalar(select(func.count()).select_from(AuditLog))
        assert all(db.get(User, identity('user', name)).password_hash == hashed for name, hashed in before.items())
    response = client.post('/api/v1/auth/login', json={'username': 'hr-viewer', 'password': PASSWORD})
    assert response.status_code == 200
    assert response.json()['role'] == 'viewer'
    assert len(store.objects) == 5


def test_bundled_attachments_and_permissions_survive_reapply(seeded_tools, monkeypatch, tmp_path):
    # The real apply path uses the shipped files, even with no renderer installed.
    import sys
    for module in ('pymupdf', 'reportlab', 'arabic_reshaper', 'bidi'):
        monkeypatch.setitem(sys.modules, module, None)
    monkeypatch.delenv('TEST_SEED_FONT', raising=False)
    factory, store, _ = seeded_tools
    apply(seeded_tools)
    def permissions(db):
        return {
            'spaces': {(row.space_id, row.group_id) for row in db.scalars(select(SpacePermission))},
            'pages': {(row.page_id, row.group_id) for row in db.scalars(select(PageRestriction))},
        }
    with factory() as db:
        before = permissions(db)
        assert before == {
            'spaces': {(identity('space', key), identity('group', group))
                       for key, _, _, groups in SPACES for group in groups},
            'pages': {(identity('page', slug), identity('group', group))
                      for slug, _, _, groups, _, _ in PAGES for group in (groups or ())},
        }
        for slug, parent, filename, *_ in PDFS:
            attachment = db.get(Attachment, identity('attachment', slug))
            content = (runner.PDF_DIRECTORY / f'{slug}.pdf').read_bytes()
            assert attachment.page_id == identity('page', parent)
            assert attachment.filename == filename
            assert attachment.content_type == 'application/pdf'
            assert attachment.uploaded_by == identity('user', 'seed-admin')
            assert attachment.size_bytes == len(content)
            assert store.objects[attachment.object_key] == content
    original = dict(store.objects)
    # Existing installations keep their recorded objects, independently of
    # which PDF bytes were originally generated or bundled on that installation.
    monkeypatch.setattr(runner, 'PDF_DIRECTORY', tmp_path / 'absent-fixtures')
    assert 'already present' in apply(seeded_tools)
    assert store.objects == original
    assert store.put_calls == len(PDFS)
    with factory() as db:
        assert permissions(db) == before


@pytest.mark.parametrize('password', ['', 'short', 'x' * 1025])
def test_invalid_password_no_mutation(seeded_tools, password):
    with pytest.raises(runner.SeedError, match='SEED_PASSWORD'):
        apply(seeded_tools, password)
    assert not seeded_tools[1].objects
    with seeded_tools[0]() as db:
        assert not any(runner.load(db).values())


@pytest.mark.parametrize('model,values', [(User, {'username': 'hr-editor', 'role': 'viewer', 'password_hash': 'manual'}),
    (Group, {'name': 'HR'}), (Space, {'key': 'ENG', 'name': 'manual', 'access_mode': 'private'})])
def test_manual_collisions_are_never_adopted(seeded_tools, model, values):
    with seeded_tools[0]() as db:
        obj = model(**values); db.add(obj); db.commit(); original = obj.id
    with pytest.raises(runner.SeedError, match='manual resource conflicts'):
        apply(seeded_tools)
    with seeded_tools[0]() as db:
        assert db.get(model, original) is not None
        assert not any(runner.load(db).values())


def test_stable_id_without_manifest_refused(seeded_tools):
    with seeded_tools[0]() as db:
        db.add(Group(id=identity('group', 'HR'), name='HR')); db.commit()
    with pytest.raises(runner.SeedError, match='without ownership'):
        apply(seeded_tools)
    with pytest.raises(runner.SeedError, match='missing'):
        runner.reset(seeded_tools[0], runner.CONFIRM)


def test_roles_hierarchy_and_attachments(seeded_tools):
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        def allowed(name):
            return set(db.scalars(visible_pages(db.get(User, identity('user', name)))))
        assert identity('page','benefits') in allowed('hr-viewer')
        assert identity('page','benefits') not in allowed('eng-viewer-seed')
        assert identity('page','architecture') not in allowed('hr-viewer')
        assert identity('page','alpha') in allowed('project-viewer')
        assert identity('page','alpha') not in allowed('cross-viewer')
        assert identity('page','database') in allowed('cross-viewer')
        assert identity('page','database') not in allowed('eng-editor')
        assert identity('page','hr-closed') not in allowed('hr-editor')
        assert len(allowed('seed-admin')) == 20
        attachment = db.get(Attachment, identity('attachment', 'joint'))
        assert attachment.page_id == identity('page', 'database')
        assert attachment.page_id not in allowed('eng-viewer-seed')


def test_reset_preserves_manual_data_history_and_passwords(seeded_tools):
    factory, store, _ = seeded_tools
    with factory() as db:
        manual = User(username='local-admin', role='admin', password_hash=password_hasher.hash(PASSWORD))
        db.add(manual); db.flush()
        manual_id = manual.id; original_hash = manual.password_hash
        other = Space(key='MANUAL', name='دادهٔ دستی', access_mode='private')
        db.add(other); db.commit(); manual_space = other.id
    apply(seeded_tools)
    with factory() as db:
        before_audits = set(db.scalars(select(AuditLog.id)))
        seed_user = db.get(User, identity('user','hr-viewer'))
        seed_user.password_hash = password_hasher.hash('changed-valid-password')
        db.commit(); changed_hash = seed_user.password_hash
    with pytest.raises(runner.SeedError, match='confirmation'):
        runner.reset(factory, 'yes')
    assert 'retired' in runner.reset(factory, runner.CONFIRM)
    with factory() as db:
        assert all(not u.is_active for u in runner.load(db)['user'])
        assert all(p.deleted_at is not None for p in runner.load(db)['page'])
        assert all(a.deleted_at is not None for a in runner.load(db)['attachment'])
        assert before_audits <= set(db.scalars(select(AuditLog.id)))
        assert db.get(User, manual_id).password_hash == original_hash
        assert db.get(User, manual_id).is_active
        assert db.get(Space, manual_space).name == 'دادهٔ دستی'
    assert len(store.objects) == 5
    assert 'already retired' in runner.reset(factory, runner.CONFIRM)
    assert 'reactivated' in apply(seeded_tools)
    with factory() as db:
        assert db.get(User, identity('user','hr-viewer')).password_hash == changed_hash
        assert all(p.deleted_at is None for p in runner.load(db)['page'])


def test_reset_rejects_edited_resources_and_external_dependencies(seeded_tools):
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        page = db.get(Page, identity('page', 'welcome'))
        page.title = 'تغییر دستی'; db.commit()
    with pytest.raises(runner.SeedError, match='changed'):
        runner.reset(seeded_tools[0], runner.CONFIRM)
    with seeded_tools[0]() as db:
        assert db.get(Page, identity('page','welcome')).deleted_at is None


def test_reset_rejects_manual_child(seeded_tools):
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        db.add(Page(space_id=identity('space','GEN'), parent_id=identity('page','welcome'),
                    author_id=identity('user','seed-admin'), title='دستی', content='حفظ شود'))
        db.commit()
    with pytest.raises(runner.SeedError, match='Non-fixture pages'):
        runner.reset(seeded_tools[0], runner.CONFIRM)


def test_missing_or_branched_manifest_fails_closed(seeded_tools):
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        db.add(AuditLog(action=runner.STATE_ACTION, resource_type='seed_fixture', resource_id=DATASET_ID,
                        details={'previous': str(uuid4()), 'state': 'retired'})); db.commit()
    with pytest.raises(runner.SeedError, match='incomplete or branched'):
        runner.reset(seeded_tools[0], runner.CONFIRM)


def test_partial_upload_failure_rolls_back_and_retry_recovers(seeded_tools, monkeypatch):
    factory, store, _ = seeded_tools
    original = store.put_object
    def fail_second(*args, **kwargs):
        if store.put_calls == 1:
            raise OSError('private-storage-detail')
        return original(*args, **kwargs)
    monkeypatch.setattr(store, 'put_object', fail_second)
    with pytest.raises(runner.SeedError): apply(seeded_tools)
    assert store.objects == {}
    with factory() as db:
        assert not any(runner.load(db).values())
        assert db.get(AuditLog, identity('manifest', runner.VERSION)) is None
    monkeypatch.setattr(store, 'put_object', original)
    assert 'Created 8' in apply(seeded_tools)


def test_missing_pdf_blocks_repeated_seed_without_overwrite(seeded_tools):
    apply(seeded_tools)
    seeded_tools[1].objects.pop(next(iter(seeded_tools[1].objects)))
    with pytest.raises(runner.SeedError): apply(seeded_tools)
    with seeded_tools[0]() as db:
        assert len(runner.load(db)['attachment']) == 5


def test_database_failure_cleans_uploaded_objects(seeded_tools, monkeypatch):
    factory, store, _ = seeded_tools
    original = factory.class_.commit
    def fail(db):
        if any(isinstance(row, AuditLog) and row.action == runner.MANIFEST_ACTION for row in db.new):
            raise SQLAlchemyError('private-db-detail')
        return original(db)
    monkeypatch.setattr(factory.class_, 'commit', fail)
    with pytest.raises(runner.SeedError): apply(seeded_tools)
    assert store.objects == {}
    with factory() as db:
        assert not any(runner.load(db).values())


def test_reset_revokes_sessions_and_emits_tombstones(seeded_tools, client):
    from datetime import timedelta
    from app.core.security import token_hash
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        db.add(Session(user_id=identity('user','hr-viewer'), token_hash=token_hash('test-cookie'),
                       expires_at=now() + timedelta(hours=1)))
        db.commit()
        checkpoint = db.scalar(select(func.max(ChangeEvent.sequence)))
        manifest = db.get(AuditLog, identity('manifest', runner.VERSION))
        original_manifest = dict(manifest.details)
    runner.reset(seeded_tools[0], runner.CONFIRM)
    with seeded_tools[0]() as db:
        assert db.scalar(select(Session).where(Session.token_hash == token_hash('test-cookie'))).revoked_at is not None
        deleted = list(db.scalars(select(ChangeEvent).where(ChangeEvent.sequence > checkpoint,
                                                          ChangeEvent.event_type.like('%.delete'))))
        assert len([e for e in deleted if e.resource_type == 'page']) == 20
        assert len([e for e in deleted if e.resource_type == 'attachment']) == 5
        assert db.get(AuditLog, identity('manifest', runner.VERSION)).details == original_manifest


def test_cleanup_failure_reports_orphan_risk(seeded_tools, monkeypatch):
    factory, store, _ = seeded_tools
    original = store.put_object
    def fail_second(*args, **kwargs):
        if store.put_calls == 1: raise OSError('private-detail')
        return original(*args, **kwargs)
    monkeypatch.setattr(store, 'put_object', fail_second)
    store.fail_cleanup = True
    with pytest.raises(runner.SeedError, match='uncertain'):
        apply(seeded_tools)
    assert len(store.objects) == 1
    with factory() as db:
        assert not any(runner.load(db).values())


def test_ambiguous_commit_never_deletes_referenced_objects(seeded_tools, monkeypatch):
    factory, store, _ = seeded_tools
    original = factory.class_.commit
    def lost_ack(db):
        manifest = any(isinstance(row, AuditLog) and row.action == runner.MANIFEST_ACTION for row in db.new)
        original(db)
        if manifest: raise SQLAlchemyError('lost ack')
    monkeypatch.setattr(factory.class_, 'commit', lost_ack)
    with pytest.raises(runner.SeedError): apply(seeded_tools)
    assert len(store.objects) == 5
    with factory() as db:
        assert runner.ownership(db) is not None
    monkeypatch.setattr(factory.class_, 'commit', original)
    assert 'already present' in apply(seeded_tools)


def test_missing_owned_row_refuses_reset(seeded_tools):
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        # A corrupted partial state, deliberately manufactured only in the test schema.
        db.execute(delete(Attachment).where(Attachment.id == identity('attachment','joint')))
        db.commit()
    with pytest.raises(runner.SeedError, match='missing'):
        runner.reset(seeded_tools[0], runner.CONFIRM)


def test_extra_membership_refuses_reset(seeded_tools):
    apply(seeded_tools)
    with seeded_tools[0]() as db:
        manual_user = db.scalar(select(User).where(User.username == 'viewer'))
        db.add(UserGroup(user_id=manual_user.id, group_id=identity('group','HR'))); db.commit()
    with pytest.raises(runner.SeedError, match='relationships changed'):
        runner.reset(seeded_tools[0], runner.CONFIRM)


def test_seed_with_real_disposable_minio(database, monkeypatch):
    """Explicit opt-in roundtrip; random bucket, disposable DB schema, no manual data."""
    from types import SimpleNamespace
    from test_attachment_storage import MinioTestSettings
    from app.services import attachments as objects
    if os.environ.get('TEST_DISPOSABLE_MINIO') != 'yes':
        pytest.skip('Requires TEST_DISPOSABLE_MINIO=yes and disposable MINIO_*')
    monkeypatch.setattr(objects, 'get_settings', MinioTestSettings)
    bucket = 'mock-kb-seed-test-' + uuid4().hex
    settings = SimpleNamespace(password_min_length=12, attachment_max_bytes=10485760, minio_bucket=bucket)
    with objects.storage() as client:
        client.make_bucket(bucket)  # Collision errors abort before taking ownership.
        try:
            assert 'Created 8' in runner.apply(database[0], client, settings, PASSWORD)
            assert 'already present' in runner.apply(database[0], client, settings, PASSWORD)
            with database[0]() as db:
                root, _, rows = runner.ownership(db)
                runner.check_objects(client, bucket, root, rows)
            assert 'retired' in runner.reset(database[0], runner.CONFIRM)
            assert 'reactivated' in runner.apply(database[0], client, settings, PASSWORD)
        finally:
            # Only this test's freshly created random bucket, never configured development bucket.
            for obj in client.list_objects(bucket, recursive=True):
                client.remove_object(bucket, obj.object_name)
            client.remove_bucket(bucket)
