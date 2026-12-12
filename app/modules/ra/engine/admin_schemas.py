from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class LegIn(BaseModel):
    instrument_id: UUID
    action: Literal["BUY", "SELL"]
    lots: int = Field(1, ge=1, description="Lots (equity: number of shares)")
    entry_price: Decimal | None = Field(None, gt=0, description="Empty = live price from Angel One")
    target_price: Decimal | None = Field(None, gt=0)
    stop_loss: Decimal | None = Field(None, gt=0)
    exit_price: Decimal | None = Field(None, gt=0, description="Only for status=exited")


class CallCreate(BaseModel):
    segment: Literal["EQUITY", "FO", "COMMODITY"]
    strategy: str = Field(min_length=2, max_length=100,
                          description='Free text shown on the card, e.g. "Single strike option trade"')
    sentiment: Literal["bullish", "bearish", "neutral"]
    symbol: str = Field(min_length=1, max_length=100)
    logo_url: str | None = None
    time_horizon: str | None = Field(None, max_length=50)
    rationale: str | None = None
    status: Literal["live", "exited"] = "live"
    publish: bool = Field(True, description="true = visible in the app now, false = save as pending")
    recommended_at: datetime | None = None
    exited_at: datetime | None = None
    legs: list[LegIn] = Field(min_length=1)


class LegUpdate(BaseModel):
    id: UUID
    entry_price: Decimal | None = Field(None, gt=0)
    target_price: Decimal | None = Field(None, gt=0)
    stop_loss: Decimal | None = Field(None, gt=0)


class CallUpdate(BaseModel):
    strategy: str | None = Field(None, min_length=2, max_length=100)
    sentiment: Literal["bullish", "bearish", "neutral"] | None = None
    symbol: str | None = Field(None, min_length=1, max_length=100)
    logo_url: str | None = None
    time_horizon: str | None = Field(None, max_length=50)
    rationale: str | None = None
    legs: list[LegUpdate] | None = None


class RejectBody(BaseModel):
    reason: str | None = Field(None, max_length=300)


class ExitBody(BaseModel):
    exit_prices: dict[UUID, Decimal] | None = Field(
        None, description="{leg_id: price}. Empty = exit every leg at its current price."
    )
