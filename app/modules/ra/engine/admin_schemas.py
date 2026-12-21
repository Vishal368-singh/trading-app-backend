from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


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


class CreateRALeg(BaseModel):
    instrument_id: UUID
    action: Literal["BUY", "SELL"]
    lots: int = Field(1, ge=1)
    entry_price: Decimal = Field(gt=0)
    target_price: Decimal | None = Field(None, gt=0)
    stop_loss: Decimal | None = Field(None, gt=0)


class CreateRARequest(BaseModel):
    segment: Literal["EQUITY", "FO", "COMMODITY"]
    strategy: str = Field(min_length=2, max_length=100)
    sentiment: Literal["bullish", "bearish", "neutral"]
    symbol: str = Field(min_length=1, max_length=100)
    legs: list[CreateRALeg] = Field(min_length=1, max_length=10)
    logo_url: str | None = Field(None, max_length=500)
    time_horizon: str | None = Field(None, max_length=50)
    rationale: str | None = None
