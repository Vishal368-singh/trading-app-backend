from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field


class ScannerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    owner_id: UUID | None
    name: str
    description: str | None
    criteria: dict[str, Any]
    is_active: bool
    is_system_managed: bool = False
    matched_count: int = 0
    last_run_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def owner_type(self) -> str:
        return "RA" if self.is_system_managed else "MINE"


class ScannerRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    scanner_id: UUID
    status: str
    matched_count: int
    results: list[dict[str, Any]]
    quote_summary: dict[str, Any]
    data_status: str = "LIVE"
    created_at: datetime


class ScannerListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    page_size: int
    data: list[ScannerResponse]


class ScannerRule(BaseModel):
    field: Literal[
        "price", "volume", "change_percent", "gap_percent", "volatility_percent",
        "rsi", "sma", "ema", "vwap", "oi", "oi_change_percent", "iv", "pcr",
        "instrument_type", "segment", "symbol",
    ]
    operator: Literal["gt", "gte", "lt", "lte", "eq", "neq", "contains"]
    value: str | float | int


class ScannerDefinition(BaseModel):
    name: str
    description: str | None = None
    criteria: dict[str, Any] = Field(default_factory=dict)
    preset: Literal[
        "custom", "breakout", "breakdown", "momentum", "volume_spike",
        "vwap_reclaim", "gap",
    ] = "custom"
    rule_logic: Literal["AND", "OR"] = "AND"
    rules: list[ScannerRule] = Field(default_factory=list)
    schedule_enabled: bool = False
    schedule_interval_minutes: int = Field(default=15, ge=1, le=1440)
    alerts_enabled: bool = False


class ScannerUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    criteria: dict[str, Any] | None = None
    preset: Literal[
        "custom", "breakout", "breakdown", "momentum", "volume_spike",
        "vwap_reclaim", "gap",
    ] | None = None
    rule_logic: Literal["AND", "OR"] | None = None
    rules: list[ScannerRule] | None = None
    is_active: bool | None = None
    schedule_enabled: bool | None = None
    schedule_interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    alerts_enabled: bool | None = None
