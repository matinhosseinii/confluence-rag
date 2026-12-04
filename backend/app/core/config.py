from functools import lru_cache
import math

from pydantic import SecretStr, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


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
