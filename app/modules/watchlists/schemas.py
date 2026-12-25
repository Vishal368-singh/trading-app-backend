from datetime import datetime, date
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class WatchlistWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return value.strip() if isinstance(value, str) else value


class WatchlistItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instrument_id: UUID


class AdminWatchlistCreate(WatchlistWrite):
    user_id: UUID


class WatchlistItemResponse(BaseModel):
    id: UUID
    instrument_id: UUID
    symbol: str
    trading_symbol: str
    name: str | None = None
    exchange: str
    segment: str
    instrument_type: str
    logo_url: str | None = None
    expiry_date: date | None = None
    strike_price: Decimal | None = None
    option_type: str | None = None
    ltp: float | None = None
    change: float | None = None
    change_pct: float | None = None
    sparkline: list[float] = Field(default_factory=list)
    added_at: datetime


class WatchlistResponse(BaseModel):
    id: UUID
    name: str
    item_count: int
    items: list[WatchlistItemResponse]
    created_at: datetime
    updated_at: datetime


class AdminWatchlistResponse(WatchlistResponse):
    user_id: UUID
    user_name: str
    user_email: str
