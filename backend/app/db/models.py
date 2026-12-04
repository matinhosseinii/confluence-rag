import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


def now():
    return datetime.now(timezone.utc)


class Role(str, enum.Enum):
    admin = 'admin'
    editor = 'editor'
    viewer = 'viewer'


class User(Base):
    __tablename__ = 'users'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    username: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    role: Mapped[Role] = mapped_column(Enum(Role, name='user_role'))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Group(Base):
    __tablename__ = 'groups'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True)


class UserGroup(Base):
    __tablename__ = 'user_groups'
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('users.id'), primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('groups.id'), primary_key=True)


class Session(Base):
    __tablename__ = 'sessions'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('users.id'), index=True)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ServiceAccount(Base):
    __tablename__ = 'service_accounts'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AccessMode(str, enum.Enum):
    private = 'private'
    all_authenticated = 'all_authenticated'
    restricted = 'restricted'


class Space(Base):
    __tablename__ = 'spaces'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    access_mode: Mapped[AccessMode] = mapped_column(Enum(AccessMode, name='space_access_mode'), default=AccessMode.private, server_default='private')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


from sqlalchemy import CheckConstraint, ForeignKeyConstraint, UniqueConstraint, Index


class Page(Base):
    __tablename__ = 'pages'
    __table_args__ = (
        UniqueConstraint('id', 'space_id', name='uq_pages_id_space'),
        ForeignKeyConstraint(['parent_id', 'space_id'], ['pages.id', 'pages.space_id'], name='fk_pages_parent_space'),
        CheckConstraint('version >= 1', name='ck_pages_version'),
        CheckConstraint('parent_id IS NULL OR parent_id <> id', name='ck_pages_not_self'),
        Index('ix_pages_space_parent', 'space_id', 'parent_id'),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    space_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('spaces.id'))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    title: Mapped[str] = mapped_column(String(300))
    content: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(default=1)
    author_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('users.id'))
    restriction_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SpacePermission(Base):
    __tablename__ = 'space_permissions'
    space_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('spaces.id'), primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('groups.id'), primary_key=True)


class PageRestriction(Base):
    __tablename__ = 'page_restrictions'
    page_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('pages.id'), primary_key=True)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('groups.id'), primary_key=True)


from sqlalchemy import BigInteger


class Attachment(Base):
    __tablename__ = 'attachments'
    __table_args__ = (CheckConstraint('size_bytes > 0', name='ck_attachments_size'),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    page_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('pages.id'), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    object_key: Mapped[str] = mapped_column(Text, unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey('users.id'))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


from sqlalchemy.dialects.postgresql import JSONB


class ChangeEvent(Base):
    __tablename__ = 'change_events'
    sequence: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    event_type: Mapped[str] = mapped_column(String(80))
    resource_type: Mapped[str] = mapped_column(String(30))
    resource_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    payload: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WebhookDeliveryState(str, enum.Enum):
    pending = 'pending'
    in_progress = 'in_progress'
    succeeded = 'succeeded'
    terminal = 'terminal'


class WebhookOutbox(Base):
    __tablename__ = 'webhook_outbox'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    change_sequence: Mapped[int] = mapped_column(
        BigInteger, ForeignKey('change_events.sequence', ondelete='RESTRICT'), unique=True)
    event_created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[WebhookDeliveryState] = mapped_column(
        Enum(WebhookDeliveryState, name='webhook_delivery_state'),
        default=WebhookDeliveryState.pending, server_default='pending', index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, server_default='0')
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    claim_token: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    last_error_category: Mapped[str | None] = mapped_column(String(80))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditLog(Base):
    __tablename__ = 'audit_logs'
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey('users.id'))
    actor_service_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey('service_accounts.id'))
    action: Mapped[str] = mapped_column(String(100))
    resource_type: Mapped[str] = mapped_column(String(30))
    resource_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
