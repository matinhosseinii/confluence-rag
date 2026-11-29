from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from app.db.models import Role


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Login(Input):
    username: str = Field(min_length=1, max_length=100)
    password: SecretStr = Field(max_length=1024)


class UserCreate(Login):
    role: Role
    is_active: bool = True

    @field_validator('username')
    @classmethod
    def username_valid(cls, value):
        if value != value.strip() or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError('Username cannot contain whitespace or control characters')
        return value


class UserPatch(Input):
    username: str | None = Field(default=None, min_length=1, max_length=100)
    password: SecretStr | None = Field(default=None, max_length=1024)
    role: Role | None = None
    is_active: bool | None = None

    @field_validator('username')
    @classmethod
    def username_valid(cls, value):
        return UserCreate.username_valid(value) if value is not None else value


class GroupInput(Input):
    name: str = Field(min_length=1, max_length=100)

    @field_validator('name')
    @classmethod
    def name_valid(cls, value):
        if not value.strip() or value != value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError('Invalid group name')
        return value


class MembershipInput(Input):
    group_ids: list[UUID] = Field(max_length=1000)


class GroupOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str


class UserOut(BaseModel):
    id: UUID
    username: str
    role: Role
    is_active: bool
    created_at: datetime
    groups: list[GroupOut]


class MeOut(UserOut):
    csrf_token: str
