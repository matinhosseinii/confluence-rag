from datetime import datetime
from uuid import UUID
from pydantic import BaseModel, ConfigDict


class AttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    page_id: UUID
    filename: str
    content_type: str
    size_bytes: int
    uploaded_by: UUID
    created_at: datetime
    deleted_at: datetime | None
