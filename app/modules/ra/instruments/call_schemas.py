from datetime import date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, field_serializer

IST = ZoneInfo("Asia/Kolkata")


def _ist(value: datetime | None):
    # e.g. 2026-11-17T09:30:00+05:30
    if value is None:
        return None
    return value.astimezone(IST).isoformat(timespec="seconds")


class CallLegResponse(BaseModel):
    instrument_id: UUID
    instrument_type: str
    action: str
    expiry_date: date | None = None
    strike_price: float | None = None
    option_type: str | None = None
    entry_price: float
    target_price: float | None = None
    stop_loss: float | None = None
    current_price: float | None = None
    exit_price: float | None = None


class CallResponse(BaseModel):
    id: UUID
    strategy: str
    sentiment: str
    status: str
    symbol: str
    logo_url: str | None = None
    legs: list[CallLegResponse]
    pnl: float | None = None
    return_pct: float | None = None
    time_horizon: str | None = None
    rationale: str | None = None
    price_updated_at: datetime | None = None
    recommended_at: datetime
    exited_at: datetime | None = None
    # engine / admin / backfill. "backfill" = historical simulation, not a real recommendation.
    source: str = "engine"

    @field_serializer("price_updated_at", "recommended_at", "exited_at")
    def _to_ist(self, value: datetime | None):
        return _ist(value)


class CallListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    page_size: int
    data: list[CallResponse]


class AdminCallResponse(CallResponse):
    approval_status: str
    approved_at: datetime | None = None
    reviewed_by: str | None = None
    rejection_reason: str | None = None
    created_at: datetime | None = None

    @field_serializer("approved_at", "created_at")
    def _admin_to_ist(self, value: datetime | None):
        return _ist(value)


class AdminCallListResponse(BaseModel):
    success: bool = True
    total: int
    page: int
    page_size: int
    data: list[AdminCallResponse]
