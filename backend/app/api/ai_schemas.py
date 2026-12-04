from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from typing_extensions import Annotated

from app.api.schemas import Input


class EmptyInput(Input):
    pass


class AskInput(Input):
    conversation_id: UUID
    question: Annotated[str, StringConstraints(min_length=1, max_length=2000)]

    @field_validator('question')
    @classmethod
    def question_not_blank(cls, value):
        if not value.strip():
            raise ValueError('Question is blank')
        return value


class ConversationOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    created_at: datetime
    expires_at: datetime


class Citation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    citation_id: Annotated[str, StringConstraints(pattern=r'^E[1-9][0-9]*$', max_length=32)]
    document_type: Literal['page', 'attachment']
    document_id: UUID
    chunk_id: Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{64}$')]
    title: str | None = Field(default=None, max_length=300)
    filename: str | None = Field(default=None, max_length=1024)
    heading_path: list[str] = Field(max_length=100)
    page_number: int | None = Field(default=None, ge=1)
    page_numbers: list[int] | None = Field(default=None, max_length=100)


class TurnResponse(BaseModel):
    model_config = ConfigDict(extra='forbid')
    status: Literal['complete', 'partial', 'conflicting_evidence', 'insufficient_evidence', 'clarification']
    answer: str = Field(max_length=200000)
    generation_source: Literal['llm', 'system']
    citations: list[Citation] = Field(max_length=100)


class Message(BaseModel):
    model_config = ConfigDict(extra='forbid')
    sequence_number: int = Field(ge=1)
    question: str = Field(max_length=2000)
    created_at: datetime
    unavailable: bool
    response: TurnResponse | None


class TurnOut(Message):
    pass


class MessagesOut(BaseModel):
    model_config = ConfigDict(extra='forbid')
    messages: list[Message] = Field(max_length=20)
    next_after: int | None = Field(default=None, ge=1)
