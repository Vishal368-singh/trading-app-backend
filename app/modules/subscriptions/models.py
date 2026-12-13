import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric,
    String, UniqueConstraint, Uuid, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class SubscriptionPlan(Base):
    __tablename__ = "subscription_plans"
    __table_args__ = (
        UniqueConstraint("segment", "billing_period", name="uq_subscription_plan_segment_period"),
        CheckConstraint("segment IN ('EQUITY', 'FO', 'COMMODITY')", name="ck_subscription_plan_segment"),
        CheckConstraint("billing_period IN ('monthly', 'quarterly', 'yearly')", name="ck_subscription_plan_period"),
        CheckConstraint("price IS NULL OR price >= 0", name="ck_subscription_plan_price_nonnegative"),
        CheckConstraint("duration_days > 0", name="ck_subscription_plan_duration_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    segment: Mapped[str] = mapped_column(String(20), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(30), nullable=False, default="basic", server_default="basic")
    billing_period: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    duration_days: Mapped[int] = mapped_column(Integer, nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    list_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    discount_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    coupon_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_best_selling: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR", server_default="INR")
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class UserSubscription(Base):
    __tablename__ = "user_subscriptions"
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'active', 'cancelled', 'expired')", name="ck_user_subscription_status"),
        CheckConstraint("source IN ('manual', 'development', 'payment_gateway')", name="ck_user_subscription_source"),
        Index("ix_user_subscriptions_access", "user_id", "status", "starts_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("subscription_plans.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="manual", server_default="manual")
    payment_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    plan: Mapped[SubscriptionPlan] = relationship()
