from tempfile import NamedTemporaryFile
from uuid import UUID
from urllib.parse import quote
from fastapi import APIRouter, Depends, Request, Query
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException
from python_multipart.exceptions import MultipartParseError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session as DB
from app.api.auth_dependencies import current_user, fail
from app.api.routes.knowledge import page_for, writer, hidden
from app.api.routes.administration import commit
from app.api.attachment_schemas import AttachmentOut
from app.core.config import get_settings
from app.db.models import Attachment, now
from app.db.session import get_db
from app.services import attachments as service

router = APIRouter(tags=['attachments'])


def attachment_for(db, user, attachment_id, lock=False):
    obj = db.scalar(select(Attachment).where(Attachment.id == attachment_id,
                                            Attachment.deleted_at.is_(None)))
    if obj is None:
        hidden()
    page_for(db, user, obj.page_id, lock=lock)
    # Re-read after waiting for a space lock: another deletion may have committed.
    db.refresh(obj)
    if obj.deleted_at is not None:
        hidden()
    return obj


@router.post('/pages/{page_id}/attachments', response_model=AttachmentOut, status_code=201,
    openapi_extra={'requestBody': {'required': True, 'content': {'multipart/form-data': {
        'schema': {'type': 'object', 'required': ['file'], 'properties': {
            'file': {'type': 'string', 'format': 'binary'}}}}}}})
async def upload(page_id: UUID, request: Request, user=Depends(current_user), db: DB = Depends(get_db)):
    # Parse the form explicitly AFTER authorization (not FastAPI's eager File parsing).
    page_for(db, user, page_id, lock=True)
    writer(user)
    settings = get_settings()
    maximum = settings.attachment_max_bytes
    received = 0
    oversized = False
    async def bounded_receive():
        nonlocal received, oversized
        message = await request.receive()
        received += len(message.get('body', b''))
        if received > maximum + 65536:
            oversized = True
            # The multipart parser closes its temporary files on this exception.
            raise MultiPartException('Upload too large')
        return message
    bounded = Request(request.scope, receive=bounded_receive)
    try:
        async with bounded.form(max_files=1, max_fields=0, max_part_size=65536) as form:
            values = list(form.multi_items())
            if len(values) != 1 or values[0][0] != 'file' or not isinstance(values[0][1], UploadFile):
                fail(422, 'invalid_upload', 'Exactly one file field is required')
            file = values[0][1]
            if file.content_type != 'application/pdf':
                fail(422, 'invalid_pdf', 'PDF Content-Type required')
            size = 0
            with NamedTemporaryFile(prefix='mock-kb-pdf-', suffix='.pdf') as temp:
                while chunk := await file.read(service.CHUNK):
                    size += len(chunk)
                    if size > maximum:
                        fail(413, 'upload_too_large', 'PDF exceeds configured maximum')
                    temp.write(chunk)
                if size == 0:
                    fail(422, 'invalid_pdf', 'Empty PDF')
                temp.flush()
                await run_in_threadpool(service.validate_pdf, temp.name)
                # Recheck current page permissions after parsing/validation.
                page_for(db, user, page_id)
                with service.storage() as client:
                    return await run_in_threadpool(service.upload_and_commit, db, client,
                        settings.minio_bucket, page_id, user.id,
                        service.safe_filename(file.filename), temp.name, size)
    except StarletteHTTPException as exc:
        if oversized:
            fail(413, 'upload_too_large', 'Upload exceeds configured maximum')
        # Preserve our intentional API errors; sanitize multipart parser errors.
        if isinstance(exc.detail, dict):
            raise
        fail(422, 'invalid_upload', 'Invalid multipart upload')
    except MultipartParseError:
        fail(422, 'invalid_upload', 'Invalid multipart upload')


@router.get('/pages/{page_id}/attachments', response_model=list[AttachmentOut])
def listing(page_id: UUID, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
            user=Depends(current_user), db: DB = Depends(get_db)):
    page_for(db, user, page_id)
    return db.scalars(select(Attachment).where(Attachment.page_id == page_id,
        Attachment.deleted_at.is_(None)).order_by(Attachment.created_at, Attachment.id)
        .offset(offset).limit(limit)).all()


@router.get('/attachments/{attachment_id}', response_model=AttachmentOut)
def metadata(attachment_id: UUID, user=Depends(current_user), db: DB = Depends(get_db)):
    return attachment_for(db, user, attachment_id)


class ObjectResponse(StreamingResponse):
    """Close even when disconnected before the iterator starts."""
    def __init__(self, body, close, **kwargs):
        super().__init__(body, **kwargs)
        self.close_storage = close

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.close_storage()


@router.get('/attachments/{attachment_id}/download')
def download(attachment_id: UUID, user=Depends(current_user), db: DB = Depends(get_db)):
    obj = attachment_for(db, user, attachment_id)
    return stream_attachment(obj)


def stream_attachment(obj):
    context = service.storage()
    response = None
    closed = False
    entered = False
    def close():
        nonlocal closed
        if closed:
            return
        closed = True
        try:
            if response is not None:
                try:
                    response.close()
                finally:
                    response.release_conn()
        except Exception:
            service.logger.warning('Attachment response cleanup failed')
        finally:
            if entered:
                try:
                    context.__exit__(None, None, None)
                except Exception:
                    service.logger.warning('Attachment connection cleanup failed')
    try:
        client = context.__enter__()
        entered = True
        response = client.get_object(get_settings().minio_bucket, obj.object_key)
        if int(response.headers.get('Content-Length', -1)) != obj.size_bytes:
            raise ValueError('Object size mismatch')
        first = response.read(service.CHUNK)
        if not first or len(first) > obj.size_bytes:
            raise ValueError('Missing or oversized object bytes')
    except Exception:
        close()
        fail(503, 'storage_unavailable', 'Attachment content unavailable')
    def chunks():
        try:
            total = len(first)
            yield first
            while chunk := response.read(service.CHUNK):
                total += len(chunk)
                if total > obj.size_bytes:
                    raise RuntimeError('Attachment stream failed')
                yield chunk
            if total != obj.size_bytes:
                raise RuntimeError('Attachment stream failed')
        except Exception:
            # Headers may already be sent: terminate, never append an error body.
            service.logger.warning('Attachment stream interrupted')
            raise RuntimeError('Attachment stream failed') from None
        finally:
            close()
    return ObjectResponse(chunks(), close, media_type='application/pdf', headers={
        'Content-Disposition': "attachment; filename=\"attachment.pdf\"; filename*=UTF-8''" + quote(obj.filename, safe=''),
        'Content-Length': str(obj.size_bytes), 'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'private, no-store'})


@router.delete('/attachments/{attachment_id}', status_code=204)
def remove(attachment_id: UUID, user=Depends(current_user), db: DB = Depends(get_db)):
    obj = attachment_for(db, user, attachment_id, lock=True)
    writer(user)
    obj.deleted_at = now()
    commit(db)
