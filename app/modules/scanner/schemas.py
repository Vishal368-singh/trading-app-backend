from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ScannerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    owner_id: UUID | None
    name: str
    description: str | None
    criteria: dict[str, Any]
    is_active: bool
    is_system_managed: bool = False
    created_at: datetime
    updated_at: datetime


class ScannerRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    scanner_id: UUID
    status: str
    matched_count: int
    results: list[dict[str, Any]]
    quote_summary: dict[str, Any]
    created_at: datetime


class ScannerListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    page_size: int
    data: list[ScannerResponse]
