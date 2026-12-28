from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class PaperOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    instrument_id: UUID
    side: Literal["BUY", "SELL"]
    quantity: int = Field(gt=0, le=10_000_000)
    order_type: Literal["MARKET", "LIMIT"] = "MARKET"
    limit_price: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)
    stop_loss: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)
    target: Decimal | None = Field(default=None, gt=0, max_digits=20, decimal_places=8)

    @model_validator(mode="after")
    def validate_limit(self):
        if self.order_type == "LIMIT" and self.limit_price is None:
            raise ValueError("limit_price is required for LIMIT orders")
        if self.order_type == "MARKET" and self.limit_price is not None:
            raise ValueError("limit_price is only valid for LIMIT orders")
        return self


class PaperCancelResponse(BaseModel):
    id: UUID
    status: str


class PaperResetRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: Literal["RESET"]
