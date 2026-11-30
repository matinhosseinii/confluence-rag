"""Explicit opt-in real MinIO test: use ONLY a disposable MinIO deployment."""
import io
import os
from uuid import uuid4
import pytest
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from app.services import attachments as service
from app.services.attachments import storage, ensure_private_bucket


class MinioTestSettings(BaseSettings):
    """Only storage settings: never require or connect to PostgreSQL."""
    model_config = SettingsConfigDict(extra='ignore')
    minio_endpoint: str
    minio_access_key: SecretStr
    minio_secret_key: SecretStr
    minio_secure: bool = False


@pytest.fixture
def minio_settings_override(monkeypatch):
    # Override the service's lookup, not the production Settings model/cache.
    monkeypatch.setattr(service, 'get_settings', MinioTestSettings)



def test_real_private_bucket_roundtrip(minio_settings_override):
    if os.environ.get('TEST_DISPOSABLE_MINIO') != 'yes':
        pytest.skip('Requires explicit TEST_DISPOSABLE_MINIO=yes and disposable MinIO settings')
    bucket = 'mock-kb-test-' + uuid4().hex
    key = uuid4().hex
    # Uses MINIO_* settings, not a development bucket. Creates/removes only its
    # own random test bucket; never configure this against production storage.
    with storage() as client:
        # Establish ownership before cleanup is armed. A collision must never
        # lead to removal of an existing bucket or its objects.
        client.make_bucket(bucket)
        try:
            ensure_private_bucket(client, bucket)
            ensure_private_bucket(client, bucket)
            client.put_object(bucket, key, io.BytesIO(b'test-bytes'), 10, content_type='application/pdf')
            response = client.get_object(bucket, key)
            try:
                assert response.read(10) == b'test-bytes'
            finally:
                response.close()
                response.release_conn()
        finally:
            client.remove_object(bucket, key)
            client.remove_bucket(bucket)



def test_storage_configuration_without_postgres(monkeypatch, minio_settings_override):
    from unittest.mock import Mock
    for name in ('POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PASSWORD'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('MINIO_ENDPOINT', 'disposable-minio:9000')
    monkeypatch.setenv('MINIO_ACCESS_KEY', 'test-only-access')
    monkeypatch.setenv('MINIO_SECRET_KEY', 'test-only-secret')
    monkeypatch.setenv('MINIO_SECURE', 'false')
    constructor = Mock()
    monkeypatch.setattr(service, 'Minio', constructor)
    with storage() as client:
        assert client is constructor.return_value
    constructor.assert_called_once()
    assert constructor.call_args.args == ('disposable-minio:9000',)
    assert constructor.call_args.kwargs['secure'] is False
