from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.api.schemas import Input, MembershipInput
from app.db.models import AccessMode


class SpaceCreate(Input):
    key: str = Field(min_length=1, max_length=50, pattern=r'^[A-Za-z0-9_-]+$')
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=100000)
    access_mode: AccessMode = AccessMode.private

    @field_validator('name')
    @classmethod
    def name_valid(cls, value):
        if not value.strip() or '\x00' in value:
            raise ValueError('Invalid name')
        return value

    @field_validator('description')
    @classmethod
    def text_valid(cls, value):
        if value is not None and '\x00' in value:
            raise ValueError('Invalid text')
        return value


class SpacePatch(Input):
    key: str | None = Field(default=None, min_length=1, max_length=50, pattern=r'^[A-Za-z0-9_-]+$')
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=100000)
    access_mode: AccessMode | None = None

    @field_validator('name')
    @classmethod
    def name_valid(cls, value):
        return SpaceCreate.name_valid(value) if value is not None else value

    @field_validator('description')
    @classmethod
    def text_valid(cls, value):
        return SpaceCreate.text_valid(value)


class SpaceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    key: str
    name: str
    description: str | None
    access_mode: AccessMode
    created_at: datetime


class PageCreate(Input):
    parent_id: UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(default='', max_length=2000000)

    @field_validator('title')
    @classmethod
    def title_valid(cls, value):
        return SpaceCreate.name_valid(value)

    @field_validator('content')
    @classmethod
    def content_valid(cls, value):
        return SpaceCreate.text_valid(value)


class PagePatch(Input):
    expected_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    content: str | None = Field(default=None, max_length=2000000)

    @field_validator('title')
    @classmethod
    def title_valid(cls, value):
        return PageCreate.title_valid(value) if value is not None else value

    @field_validator('content')
    @classmethod
    def content_valid(cls, value):
        return SpaceCreate.text_valid(value)


class PageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    space_id: UUID
    parent_id: UUID | None
    title: str
    content: str
    version: int
    author_id: UUID
    restriction_enabled: bool
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class Restrictions(MembershipInput):
    restriction_enabled: bool
