from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AlgoConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["BUY", "SELL"] = "BUY"
    quantity: int = Field(default=1, ge=1, le=100000)


class AlgoCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    scanner_id: UUID
    config: AlgoConfig = Field(default_factory=AlgoConfig)


class AlgoUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    scanner_id: UUID | None = None
    config: AlgoConfig | None = None
    is_active: bool | None = None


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
