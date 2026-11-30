"""Fail-closed synthetic ownership and explicit logical reset. No startup hooks."""
import enum
import hashlib
import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4
from sqlalchemy import select, text, or_, update
from sqlalchemy.exc import SQLAlchemyError
from app.core.security import password_hasher
from app.db.models import (User, Group, Space, Page, Attachment, UserGroup,
                           SpacePermission, PageRestriction, AuditLog, Session, now)
from app.services import attachments as objects
from app.seed.dataset import (VERSION, DATASET_ID, USERS, GROUPS, SPACES, PAGES, PDFS,
                              identity, markdown)
from app.seed.pdfs import generate_pdf

MANIFEST_ACTION = 'seed.fixture.manifest.v1'
STATE_ACTION = 'seed.fixture.state.v1'
CONFIRM = 'RESET mock-kb-persian-v1'
MODELS = {'user': User, 'group': Group, 'space': Space, 'page': Page, 'attachment': Attachment}


class SeedError(Exception):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     default=str).encode()).hexdigest()


def inventory():
    return {kind: [str(identity(kind, name)) for name in names] for kind, names in (
        ('user', [u[0] for u in USERS]), ('group', GROUPS), ('space', [s[0] for s in SPACES]),
        ('page', [p[0] for p in PAGES]), ('attachment', [p[0] for p in PDFS]))}


def lock(db):
    db.execute(text('SELECT pg_advisory_xact_lock(42007001)'))
    # Maintenance-only: prevent app writes between ownership checks and changes.
    db.execute(text('LOCK TABLE users, groups, spaces, pages, attachments, user_groups, '
                    'space_permissions, page_restrictions, sessions IN SHARE ROW EXCLUSIVE MODE'))
    db.execute(text("SELECT set_config('mock_kb.actor_user', '', true), "
                    "set_config('mock_kb.actor_service', '', true)"))


def load(db):
    result = {}
    for kind, ids in inventory().items():
        model = MODELS[kind]
        result[kind] = list(db.scalars(select(model).where(model.id.in_([UUID(i) for i in ids]))))
    return result


def snapshot(db, rows):
    data = {}
    for kind, values in rows.items():
        data[kind] = []
        for row in sorted(values, key=lambda v: str(v.id)):
            safe = {}
            for column in row.__table__.columns:
                key = column.name
                if key == 'password_hash':
                    continue  # Existing passwords are never adopted as fixture credentials or overwritten.
                value = getattr(row, key)
                if isinstance(value, enum.Enum): value = value.value
                safe[key] = digest(value) if key in ('content', 'object_key') else str(value)
            data[kind].append(safe)
    uid = [r.id for r in rows['user']]; gid = [r.id for r in rows['group']]
    sid = [r.id for r in rows['space']]; pid = [r.id for r in rows['page']]
    for model, condition in (
        (UserGroup, or_(UserGroup.user_id.in_(uid), UserGroup.group_id.in_(gid))),
        (SpacePermission, or_(SpacePermission.space_id.in_(sid), SpacePermission.group_id.in_(gid))),
        (PageRestriction, or_(PageRestriction.page_id.in_(pid), PageRestriction.group_id.in_(gid))),
    ):
        data[model.__tablename__] = sorted([tuple(str(getattr(row, c.name)) for c in model.__table__.columns)
                                          for row in db.scalars(select(model).where(condition))])
    return digest(data)


def verify_no_external_dependents(db, rows):
    uid = [r.id for r in rows['user']]; sid = [r.id for r in rows['space']]
    pid = [r.id for r in rows['page']]; aid = [r.id for r in rows['attachment']]
    if db.scalar(select(Page.id).where(or_(Page.space_id.in_(sid), Page.parent_id.in_(pid),
                     Page.author_id.in_(uid)), Page.id.not_in(pid)).limit(1)):
        raise SeedError('Non-fixture pages depend on fixture records; no changes made')
    if db.scalar(select(Attachment.id).where(or_(Attachment.page_id.in_(pid),
                     Attachment.uploaded_by.in_(uid)), Attachment.id.not_in(aid)).limit(1)):
        raise SeedError('Non-fixture attachments depend on fixture records; no changes made')


def ownership(db):
    records = list(db.scalars(select(AuditLog).where(AuditLog.resource_id == DATASET_ID,
                                                     AuditLog.action.like('seed.fixture.%'))))
    if not records:
        return None
    roots = [r for r in records if r.action == MANIFEST_ACTION]
    if len(roots) != 1 or roots[0].id != identity('manifest', VERSION):
        raise SeedError('Missing or ambiguous fixture ownership manifest')
    root = roots[0]
    if root.resource_type != 'seed_fixture' or root.details.get('version') != VERSION or root.details.get('inventory') != inventory() or root.details.get('definition') != digest([USERS, GROUPS, SPACES, PAGES, PDFS]):
        raise SeedError('Fixture ownership manifest conflicts with this dataset version')
    hashes = root.details.get('pdf_sha256')
    if not isinstance(hashes, dict) or set(hashes) != set(inventory()['attachment']) or any(
            not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value)
            for value in hashes.values()):
        raise SeedError('Fixture PDF ownership information is missing or invalid')
    if root.details.get('state') != 'active':
        raise SeedError('Invalid initial fixture ownership state')
    leaf = root
    pending = [r for r in records if r.id != root.id]
    while pending:
        children = [r for r in pending if r.action == STATE_ACTION and r.resource_type == 'seed_fixture'
                    and r.details.get('previous') == str(leaf.id)]
        if len(children) != 1:
            raise SeedError('Fixture ownership history is incomplete or branched')
        child = children[0]
        if child.details.get('state') not in ('active', 'retired') or child.details['state'] == leaf.details['state']:
            raise SeedError('Inconsistent fixture ownership state transition')
        leaf = child; pending.remove(leaf)
    if leaf.details.get('state') not in ('active', 'retired'):
        raise SeedError('Invalid fixture ownership state')
    rows = load(db)
    if any(len(rows[k]) != len(ids) for k, ids in inventory().items()):
        raise SeedError('Fixture resources are missing; automatic adoption/recovery refused')
    # Check identities as well as the stored content/relationship fingerprint.
    for name, _, _ in USERS:
        if next(r for r in rows['user'] if r.id == identity('user', name)).username != name:
            raise SeedError(f'Fixture user identity changed: {name}')
    for name in GROUPS:
        if next(r for r in rows['group'] if r.id == identity('group', name)).name != name:
            raise SeedError(f'Fixture group identity changed: {name}')
    for key, *_ in SPACES:
        if next(r for r in rows['space'] if r.id == identity('space', key)).key != key:
            raise SeedError(f'Fixture space identity changed: {key}')
    for slug, key, parent, _, _, _ in PAGES:
        row = next(r for r in rows['page'] if r.id == identity('page', slug))
        if row.space_id != identity('space', key) or row.parent_id != (identity('page', parent) if parent else None):
            raise SeedError(f'Fixture hierarchy identity changed: {slug}')
    for slug, page_slug, filename, *_ in PDFS:
        row = next(r for r in rows['attachment'] if r.id == identity('attachment', slug))
        if row.page_id != identity('page', page_slug) or row.filename != filename:
            raise SeedError(f'Fixture attachment identity changed: {slug}')
    active = leaf.details['state'] == 'active'
    if any(u.is_active != active for u in rows['user']) or any(
            (p.deleted_at is None) != active for p in rows['page']) or any(
            (a.deleted_at is None) != active for a in rows['attachment']):
        raise SeedError('Fixture ownership state conflicts with actual resources')
    if snapshot(db, rows) != leaf.details.get('fingerprint'):
        raise SeedError('Fixture data or relationships changed; refusing to overwrite or reset')
    verify_no_external_dependents(db, rows)
    return root, leaf, rows


def preflight(db):
    if any(load(db).values()):
        raise SeedError('Stable fixture IDs exist without ownership; no records adopted')
    for model, column, names in ((User, User.username, [u[0] for u in USERS]),
        (Group, Group.name, GROUPS), (Space, Space.key, [s[0] for s in SPACES])):
        row = db.scalar(select(model).where(column.in_(names)).limit(1))
        if row:
            raise SeedError(f'Existing manual resource conflicts: {model.__tablename__} {getattr(row, column.key)}')
    if db.get(AuditLog, identity('manifest', VERSION)):
        raise SeedError('Manifest identifier is already occupied')


def check_objects(client, bucket, root, rows):
    for row in rows['attachment']:
        response = client.get_object(bucket, row.object_key)
        try:
            hasher = hashlib.sha256(); total = 0
            while chunk := response.read(objects.CHUNK):
                total += len(chunk)
                if total > row.size_bytes:
                    raise SeedError('Fixture object size mismatch')
                hasher.update(chunk)
            if total != row.size_bytes or hasher.hexdigest() != root.details['pdf_sha256'].get(str(row.id)):
                raise SeedError('Fixture object is missing or modified; recovery refused')
        finally:
            try:
                response.close()
            finally:
                response.release_conn()


def state_record(db, leaf, rows, state):
    record = AuditLog(action=STATE_ACTION, resource_type='seed_fixture', resource_id=DATASET_ID,
        details={'previous': str(leaf.id), 'state': state, 'fingerprint': snapshot(db, rows)})
    db.add(record)


def apply(factory, client, settings, password, font_path):
    if not password or not settings.password_min_length <= len(password) <= 1024:
        raise SeedError('SEED_PASSWORD must satisfy the configured password policy')
    attempted = []
    with factory() as db:
        try:
            lock(db)
            owned = ownership(db)
            if owned:
                root, leaf, rows = owned
                objects.ensure_private_bucket(client, settings.minio_bucket)
                check_objects(client, settings.minio_bucket, root, rows)
                if leaf.details['state'] == 'active':
                    db.rollback()
                    return 'Fixture already present; no passwords or records changed'
                for row in rows['user']: row.is_active = True
                for row in rows['page']:
                    row.deleted_at = None; row.version += 1; row.updated_at = now()
                for row in rows['attachment']: row.deleted_at = None
                for key, _, mode, _ in SPACES:
                    next(r for r in rows['space'] if r.id == identity('space', key)).access_mode = mode
                db.flush()
                state_record(db, leaf, rows, 'active')
                db.commit()
                return 'Fixture reactivated; original passwords and retained objects preserved'
            preflight(db)
            with TemporaryDirectory(prefix='mock-kb-seed-') as folder:
                pdf_paths = []
                for slug, _, _, title, lines in PDFS:
                    path = Path(folder) / f'{slug}.pdf'
                    generate_pdf(path, title, lines, font_path)
                    if path.stat().st_size > settings.attachment_max_bytes:
                        raise SeedError('Generated PDF exceeds ATTACHMENT_MAX_BYTES')
                    objects.validate_pdf(str(path)); pdf_paths.append(path)
                for name, role, _ in USERS:
                    db.add(User(id=identity('user', name), username=name, role=role, is_active=True,
                                password_hash=password_hasher.hash(password)))
                db.add_all([Group(id=identity('group', name), name=name) for name in GROUPS]); db.flush()
                for key, name, mode, _ in SPACES:
                    db.add(Space(id=identity('space', key), key=key, name=name, access_mode=mode,
                                 description='دادهٔ کاملاً ساختگی؛ Mock KB fixture v1'))
                db.flush()
                for name, _, groups in USERS:
                    db.add_all([UserGroup(user_id=identity('user', name), group_id=identity('group', g)) for g in groups])
                for key, _, _, groups in SPACES:
                    db.add_all([SpacePermission(space_id=identity('space', key), group_id=identity('group', g)) for g in groups])
                for spec in PAGES:
                    slug, key, parent, restriction, title, _ = spec
                    db.add(Page(id=identity('page', slug), space_id=identity('space', key),
                        parent_id=identity('page', parent) if parent else None, title=title,
                        content=markdown(spec), author_id=identity('user', 'seed-admin'),
                        restriction_enabled=restriction is not None))
                    db.flush()  # Parent-before-child insertion is explicit.
                    if restriction is not None:
                        db.add_all([PageRestriction(page_id=identity('page', slug), group_id=identity('group', g)) for g in restriction])
                objects.ensure_private_bucket(client, settings.minio_bucket)
                pdf_hashes = {}
                for spec, path in zip(PDFS, pdf_paths):
                    slug, parent, filename, *_ = spec
                    key = secrets.token_hex(32)
                    attempted.append(key)  # Include uncertain PUT outcomes in cleanup.
                    size = path.stat().st_size
                    with path.open('rb') as stream:
                        client.put_object(settings.minio_bucket, key, stream, size,
                            content_type='application/pdf', part_size=5*1024*1024, num_parallel_uploads=1)
                    aid = identity('attachment', slug)
                    db.add(Attachment(id=aid, page_id=identity('page', parent), filename=filename,
                        object_key=key, content_type='application/pdf', size_bytes=size,
                        uploaded_by=identity('user', 'seed-admin')))
                    with path.open('rb') as stream:
                        pdf_hashes[str(aid)] = hashlib.file_digest(stream, 'sha256').hexdigest()
                db.flush()
                rows = load(db)
                db.add(AuditLog(id=identity('manifest', VERSION), action=MANIFEST_ACTION,
                    resource_type='seed_fixture', resource_id=DATASET_ID,
                    details={'version': VERSION, 'definition': digest([USERS, GROUPS, SPACES, PAGES, PDFS]), 'inventory': inventory(), 'state': 'active',
                        'fingerprint': snapshot(db, rows), 'pdf_sha256': pdf_hashes}))
                db.commit()
            return 'Created 8 users, 3 groups, 4 spaces, 20 pages and 5 PDF attachments'
        except Exception as exc:
            # Never delete bytes when commit acknowledgement/reconciliation is uncertain.
            try:
                db.rollback()
                for key in attempted:
                    if db.scalar(select(Attachment.id).where(Attachment.object_key == key)) is None:
                        client.remove_object(settings.minio_bucket, key)
            except Exception:
                raise SeedError('Seed failed; commit/cleanup outcome uncertain, private reconciliation required') from None
            if isinstance(exc, SeedError): raise
            raise SeedError('Seed failed; transaction rolled back or commit requires inspection') from None


def reset(factory, confirmation):
    if confirmation != CONFIRM:
        raise SeedError(f'Explicit confirmation required: {CONFIRM}')
    with factory() as db:
        try:
            lock(db)
            owned = ownership(db)
            if owned is None:
                raise SeedError('Ownership manifest missing; reset refused')
            _, leaf, rows = owned
            if leaf.details['state'] == 'retired':
                db.rollback(); return 'Fixture already retired; no changes made'
            timestamp = now()
            for row in rows['user']: row.is_active = False
            db.execute(update(Session).where(Session.user_id.in_([r.id for r in rows['user']]),
                       Session.revoked_at.is_(None)).values(revoked_at=timestamp))
            for row in rows['page']:
                row.deleted_at = timestamp; row.updated_at = timestamp; row.version += 1
            for row in rows['attachment']: row.deleted_at = timestamp
            for row in rows['space']: row.access_mode = 'private'
            db.flush()
            state_record(db, leaf, rows, 'retired')
            db.commit()
            return 'Fixture retired; metadata, groups, passwords, objects and audit history retained'
        except Exception as exc:
            db.rollback()
            if isinstance(exc, SeedError): raise
            raise SeedError('Reset failed; outcome requires inspection before retry') from None
