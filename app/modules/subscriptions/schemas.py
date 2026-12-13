from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


Segment = Literal["EQUITY", "FO", "COMMODITY"]
BillingPeriod = Literal["monthly", "quarterly", "yearly"]


class SubscriptionPlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    segment: Segment
    plan_type: str
    billing_period: BillingPeriod
    name: str
    duration_days: int
    list_price: Decimal | None
    price: Decimal | None
    discount_percent: int
    currency: str
    coupon_code: str | None
    is_best_selling: bool
    description: str | None
    is_active: bool


class SubscriptionPlanUpdate(BaseModel):
    plan_type: str | None = Field(default=None, min_length=1, max_length=30)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    duration_days: int | None = Field(default=None, gt=0, le=3660)
    price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    list_price: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)
    discount_percent: int | None = Field(default=None, ge=0, le=100)
    coupon_code: str | None = Field(default=None, max_length=50)
    is_best_selling: bool | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    description: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None


class UserSubscriptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    plan: SubscriptionPlanResponse
    status: Literal["pending", "active", "cancelled", "expired"]
    source: Literal["manual", "development", "payment_gateway"]
    payment_reference: str | None
    starts_at: datetime
    expires_at: datetime
    created_at: datetime


class SubscriptionGrantRequest(BaseModel):
    user_id: UUID
    plan_id: UUID
    starts_at: datetime | None = None
    payment_reference: str | None = Field(default=None, max_length=200)


class SubscriptionStatusUpdate(BaseModel):
    status: Literal["pending", "active", "cancelled", "expired"]


class SubscriptionCheckoutRequest(BaseModel):
    plan_id: UUID


class SubscriptionCheckoutResponse(BaseModel):
    subscription: UserSubscriptionResponse
    payment_mode: Literal["development_auto", "provider"]
    message: str
