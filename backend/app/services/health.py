from minio import Minio
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool
from urllib3 import PoolManager, Timeout

from app.core.config import get_settings


def check_postgres() -> None:
    # A dedicated connection avoids pool waits and pre-ping/reconnect retries.
    engine = create_engine(
        get_settings().database_url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 3, "options": "-c statement_timeout=3000"},
        hide_parameters=True,
    )
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    finally:
        engine.dispose()


def check_minio() -> None:
    settings = get_settings()
    http = PoolManager(timeout=Timeout(connect=2, read=2, total=3), retries=False)
    try:
        client = Minio(
            settings.minio_endpoint,
            access_key=settings.minio_access_key.get_secret_value(),
            secret_key=settings.minio_secret_key.get_secret_value(),
            secure=settings.minio_secure,
            http_client=http,
        )
        # Authenticated connectivity; no bucket or public policy is created.
        client.list_buckets()
    finally:
        http.clear()
