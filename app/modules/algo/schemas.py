from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class AlgoResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    owner_id: UUID | None
    name: str
    description: str | None
    scanner_id: UUID
    config: dict[str, Any]
    is_active: bool
    is_system_managed: bool = False
    created_at: datetime
    updated_at: datetime


class AlgoRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    algo_id: UUID
    status: str
    signal_count: int
    signals: list[dict[str, Any]]
    created_at: datetime


class AlgoListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    page_size: int
    data: list[AlgoResponse]
