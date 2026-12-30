from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class JournalNoteWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fill_id: UUID | None = None
    strategy: str | None = Field(default=None, max_length=120)
    notes: str | None = Field(default=None, max_length=10000)
    screenshots: list[str] = Field(default_factory=list, max_length=10)
    tags: list[str] = Field(default_factory=list, max_length=30)
