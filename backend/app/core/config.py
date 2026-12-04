from functools import lru_cache
import math

from pydantic import SecretStr, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL
from urllib.parse import urlsplit


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    postgres_db: str
    postgres_user: str
    postgres_password: SecretStr
    postgres_host: str = "db"
    postgres_port: int = 5432
    minio_endpoint: str
    minio_access_key: SecretStr
    minio_secret_key: SecretStr
    minio_secure: bool = False
    minio_bucket: str

    attachment_max_bytes: int = Field(default=10485760, ge=1024, le=104857600)

    password_min_length: int = Field(default=12, ge=8, le=128)
    session_ttl_seconds: int = Field(default=28800, ge=60, le=604800)
    session_cookie_secure: bool = False
    trusted_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:8000", "http://127.0.0.1:8000"]

    webhook_url: str | None = None
    webhook_signing_secrets: list[SecretStr] = Field(default_factory=list)
    webhook_allowed_hosts: list[str] = Field(default_factory=list)
    webhook_allow_private_dev: bool = False
    webhook_timestamp_window_seconds: int = Field(default=300, ge=30, le=3600)
    webhook_concurrency: int = Field(default=4, ge=1, le=32)
    webhook_max_attempts: int = Field(default=8, ge=1, le=100)
    webhook_backoff_base_seconds: float = Field(default=1, ge=.1, le=3600)
    webhook_backoff_max_seconds: float = Field(default=300, ge=1, le=86400)
    webhook_poll_seconds: float = Field(default=1, ge=.1, le=60)
    webhook_lease_seconds: int = Field(default=60, ge=5, le=3600)
    # Covers bounded pool acquisition + statement timeout and scheduling slack
    # after the network deadline, before the claim completion commits.
    webhook_lease_cleanup_margin_seconds: int = Field(default=10, ge=10, le=300)
    webhook_connect_timeout_seconds: float = Field(default=3, gt=0, le=60)
    webhook_read_timeout_seconds: float = Field(default=5, gt=0, le=300)
    webhook_write_timeout_seconds: float = Field(default=5, gt=0, le=300)
    webhook_total_timeout_seconds: float = Field(default=10, gt=0, le=600)

    rag_api_origin: str = "http://api:8000"
    rag_identity_jwt_secret: SecretStr | None = None
    rag_identity_jwt_issuer: str = "mock-kb"
    rag_identity_jwt_audience: str = "rag-api"
    rag_jwt_lifetime_seconds: int = Field(default=30, ge=1, le=60)
    rag_connect_timeout_seconds: float = Field(default=3, gt=0, le=30)
    rag_read_timeout_seconds: float = Field(default=130, gt=0, le=180)
    rag_response_max_bytes: int = Field(default=1048576, ge=1024, le=4194304)

    @field_validator('rag_identity_jwt_secret', mode='before')
    @classmethod
    def empty_rag_secret(cls, value):
        return None if value == '' else value

    @model_validator(mode='after')
    def validate_webhook_pair(self):
        if self.webhook_url and not self.webhook_signing_secrets:
            raise ValueError('WEBHOOK_SIGNING_SECRETS is required when WEBHOOK_URL is set')
        if self.webhook_url and not self.webhook_allowed_hosts:
            raise ValueError('WEBHOOK_ALLOWED_HOSTS is required when WEBHOOK_URL is set')
        numeric = (self.webhook_backoff_base_seconds, self.webhook_backoff_max_seconds,
                   self.webhook_poll_seconds, self.webhook_connect_timeout_seconds,
                   self.webhook_read_timeout_seconds, self.webhook_write_timeout_seconds,
                   self.webhook_total_timeout_seconds)
        if not all(math.isfinite(value) for value in numeric):
            raise ValueError('webhook timing values must be finite')
        if self.webhook_backoff_max_seconds < self.webhook_backoff_base_seconds:
            raise ValueError('webhook maximum backoff must not be smaller than base backoff')
        minimum_lease = self.webhook_total_timeout_seconds + self.webhook_lease_cleanup_margin_seconds
        if self.webhook_lease_seconds < minimum_lease:
            raise ValueError('webhook lease must cover overall timeout plus cleanup margin')
        origin = urlsplit(self.rag_api_origin)
        if (origin.scheme not in {'http', 'https'} or not origin.hostname or origin.username
                or origin.password or origin.query or origin.fragment
                or origin.path not in {'', '/'}):
            raise ValueError('RAG_API_ORIGIN must be an HTTP(S) origin without credentials or a path')
        if not all(math.isfinite(value) for value in (
                self.rag_connect_timeout_seconds, self.rag_read_timeout_seconds)):
            raise ValueError('RAG timing values must be finite')
        if (self.rag_identity_jwt_secret is not None
                and len(self.rag_identity_jwt_secret.get_secret_value()) < 32):
            raise ValueError('RAG_IDENTITY_JWT_SECRET must contain at least 32 characters')
        return self

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
