from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from pydantic import Field
from sqlalchemy import select, literal, union_all, func, and_, or_
from sqlalchemy.orm import Session as DB
from app.api.auth_dependencies import require_service, require_permission_service
from app.api.schemas import Input, UserOut
from app.api.routes.auth import user_data
from app.api.routes.knowledge import hidden
from app.api.routes.attachments import stream_attachment
from app.api.attachment_schemas import AttachmentOut
from app.api.knowledge_schemas import PageOut
from app.db.models import Page, Attachment, User, Role, ChangeEvent
from app.db.session import get_db
from app.services.access import visible_pages

router = APIRouter(prefix='/integration', tags=['integration'])
DocumentType = Literal['page', 'attachment']


class Document(Input):
    type: DocumentType
    id: UUID


class CheckBatch(Input):
    user_id: UUID
    documents: list[Document] = Field(max_length=100)


def privileged():
    # Only passed internally after dedicated service authentication, never persisted.
    return User(role=Role.admin)


def document(db, kind, resource_id):
    if kind == 'page':
        obj = db.scalar(select(Page).where(Page.id == resource_id, Page.id.in_(visible_pages(privileged()))))
    else:
        obj = db.scalar(select(Attachment).where(Attachment.id == resource_id,
            Attachment.deleted_at.is_(None), Attachment.page_id.in_(visible_pages(privileged()))))
    if obj is None:
        hidden()
    return obj


def metadata(kind, obj):
    schema = PageOut if kind == 'page' else AttachmentOut
    result = schema.model_validate(obj).model_dump(mode='json')
    if kind == 'page':
        result.pop('content')
    return {'type': kind, **result}


@router.get('/documents')
def documents(cursor: str | None = Query(None, max_length=64), limit: int = Query(50, ge=1, le=100),
              account=Depends(require_service), db: DB = Depends(get_db)):
    from app.api.auth_dependencies import fail
    def packed(model, names):
        args = []
        for name in names:
            args.extend([name, getattr(model, name)])
        return func.jsonb_build_object(*args).label('metadata')
    page_fields = ('id', 'space_id', 'parent_id', 'title', 'version', 'author_id',
                   'restriction_enabled', 'created_at', 'updated_at', 'deleted_at')
    attachment_fields = ('id', 'page_id', 'filename', 'content_type', 'size_bytes',
                         'uploaded_by', 'created_at', 'deleted_at')
    visible = visible_pages(privileged())
    query = union_all(select(literal('page').label('type'), Page.id, packed(Page, page_fields)).where(
        Page.id.in_(visible)),
        select(literal('attachment').label('type'), Attachment.id, packed(Attachment, attachment_fields)).where(
            Attachment.deleted_at.is_(None), Attachment.page_id.in_(visible))).subquery()
    statement = select(query)
    if cursor:
        try:
            kind, raw = cursor.split(':', 1)
            resource_id = UUID(raw)
            if kind not in ('page', 'attachment'):
                raise ValueError()
        except ValueError:
            fail(422, 'invalid_cursor', 'Invalid document cursor')
        statement = statement.where(or_(query.c.type > kind,
            and_(query.c.type == kind, query.c.id > resource_id)))
    rows = db.execute(statement.order_by(query.c.type, query.c.id).limit(limit + 1)).all()
    items = [{'type': row.type, **row.metadata} for row in rows[:limit]]
    next_cursor = f'{rows[limit-1].type}:{rows[limit-1].id}' if len(rows) > limit else None
    return {'items': items, 'next_cursor': next_cursor}


@router.get('/documents/{kind}/{resource_id}')
def get_document(kind: DocumentType, resource_id: UUID, account=Depends(require_service), db: DB = Depends(get_db)):
    return metadata(kind, document(db, kind, resource_id))


@router.get('/documents/{kind}/{resource_id}/content')
def content(kind: DocumentType, resource_id: UUID, account=Depends(require_service), db: DB = Depends(get_db)):
    obj = document(db, kind, resource_id)
    if kind == 'attachment':
        return stream_attachment(obj)
    return PlainTextResponse(obj.content, media_type='text/markdown', headers={'Cache-Control': 'no-store'})


@router.get('/changes')
def changes(after: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
            account=Depends(require_service), db: DB = Depends(get_db)):
    # Capture a committed high-water mark; later commits belong to the next poll.
    checkpoint = db.scalar(select(func.coalesce(func.max(ChangeEvent.sequence), 0)))
    events = db.scalars(select(ChangeEvent).where(ChangeEvent.sequence > after,
        ChangeEvent.sequence <= checkpoint).order_by(ChangeEvent.sequence).limit(limit)).all()
    return {'items': [dict(sequence=e.sequence, event_type=e.event_type, resource_type=e.resource_type,
             resource_id=e.resource_id, payload=e.payload, created_at=e.created_at) for e in events],
            'next_after': events[-1].sequence if events else after, 'checkpoint': checkpoint}


@router.post('/permissions/check-batch')
def check_batch(body: CheckBatch, account=Depends(require_permission_service), db: DB = Depends(get_db)):
    user = db.get(User, body.user_id)
    allowed_pages = set()
    allowed_attachments = set()
    if user is not None and user.is_active:
        ids = [d.id for d in body.documents]
        allowed_pages = set(
            db.scalars(select(Page.id).where(Page.id.in_(ids), Page.id.in_(visible_pages(user)))))
        allowed_attachments = set(db.scalars(select(Attachment.id).where(Attachment.id.in_(ids),
            Attachment.deleted_at.is_(None), Attachment.page_id.in_(visible_pages(user)))))
    return {'results': [{'type': d.type, 'id': d.id, 'allowed': d.id in (
        allowed_pages if d.type == 'page' else allowed_attachments)} for d in body.documents]}


@router.get('/users/{user_id}', response_model=UserOut)
def user_info(user_id: UUID, account=Depends(require_service), db: DB = Depends(get_db)):
    user = db.get(User, user_id)
    if user is None:
        hidden()
    return user_data(db, user)
