import logging
import re
import subprocess
import sys
import unicodedata
from contextlib import contextmanager
import secrets
from minio import Minio
from minio.error import S3Error
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from urllib3 import PoolManager, Timeout
from app.api.auth_dependencies import fail
from app.core.config import get_settings
from app.db.models import Attachment

logger = logging.getLogger(__name__)
CHUNK = 64 * 1024


def safe_filename(value):
    value = unicodedata.normalize('NFC', (value or '').replace('\\', '/').split('/')[-1])
    value = ''.join(c for c in value if unicodedata.category(c)[0] != 'C')
    value = re.sub(r'[^\w. ()-]', '_', value, flags=re.UNICODE).strip(' .')
    stem = value[:-4] if value.lower().endswith('.pdf') else value
    return (stem[:240].strip(' .') or 'attachment') + '.pdf'


def validate_pdf(path):
    try:
        result = subprocess.run([sys.executable, '-m', 'app.services.pdf_worker', path],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=10, check=False)
    except subprocess.TimeoutExpired:
        fail(422, 'invalid_pdf', 'PDF validation failed or exceeded resource limits')
    except OSError:
        fail(503, 'pdf_validation_unavailable', 'PDF validation temporarily unavailable')
    if result.returncode != 0:
        fail(422, 'invalid_pdf', 'PDF validation failed or exceeded resource limits')


@contextmanager
def storage():
    settings = get_settings()
    http = PoolManager(timeout=Timeout(connect=3, read=10), retries=False, cert_reqs='CERT_REQUIRED')
    try:
        yield Minio(settings.minio_endpoint,
                    access_key=settings.minio_access_key.get_secret_value(),
                    secret_key=settings.minio_secret_key.get_secret_value(),
                    secure=settings.minio_secure, http_client=http)
    finally:
        http.clear()


def ensure_private_bucket(client, bucket):
    try:
        client.make_bucket(bucket)
    except S3Error as exc:
        if exc.code not in ('BucketAlreadyOwnedByYou', 'BucketAlreadyExists'):
            raise
    # Never silently use a previously public bucket. No policy is installed.
    try:
        client.get_bucket_policy(bucket)
    except S3Error as exc:
        if exc.code == 'NoSuchBucketPolicy':
            return
        raise
    raise ValueError('Bucket has a policy; private storage required')


def upload_and_commit(db, client, bucket, page_id, user_id, filename, path, size):
    key = secrets.token_hex(32)
    try:
        ensure_private_bucket(client, bucket)
        with open(path, 'rb') as stream:
            client.put_object(bucket, key, stream, size, content_type='application/pdf',
                              part_size=5 * 1024 * 1024, num_parallel_uploads=1)
    except Exception:
        # PUT can succeed remotely before a connection error is received.
        try:
            client.remove_object(bucket, key)
        except Exception:
            logger.warning('Attachment upload cleanup failed; orphan reconciliation required')
        fail(503, 'storage_unavailable', 'Attachment storage unavailable')
    obj = Attachment(page_id=page_id, uploaded_by=user_id, filename=filename,
                     object_key=key, content_type='application/pdf', size_bytes=size)
    try:
        db.add(obj)
        db.commit()
    except SQLAlchemyError:
        try:
            db.rollback()
        except SQLAlchemyError:
            logger.warning('Attachment rollback failed; reconciliation required')
            fail(503, 'attachment_commit_failed', 'Attachment could not be confirmed; reconciliation required')
        # A lost commit acknowledgement is ambiguous. Reconcile before deleting
        # to avoid removing an object whose metadata actually committed.
        try:
            committed = db.scalar(select(Attachment.id).where(Attachment.object_key == key))
        except SQLAlchemyError:
            logger.warning('Attachment commit outcome unknown; reconciliation required')
            fail(503, 'attachment_commit_failed', 'Attachment could not be confirmed; reconciliation required')
        if committed is None:
            try:
                client.remove_object(bucket, key)
            except Exception:
                logger.warning('Attachment cleanup failed; orphan reconciliation required')
                fail(503, 'attachment_cleanup_failed', 'Attachment failed; storage reconciliation required')
        fail(503, 'attachment_commit_failed', 'Attachment could not be saved')
    return obj
