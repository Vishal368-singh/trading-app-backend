from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ChartLayoutCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    config: dict[str, Any]


class ChartLayoutUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    config: dict[str, Any] | None = None


class ChartLayoutResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    owner_id: UUID
    name: str
    config: dict[str, Any]
    created_at: datetime
    updated_at: datetime
