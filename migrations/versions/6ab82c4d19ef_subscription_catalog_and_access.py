"""Add editable subscription plans and user entitlements.

Revision ID: 6ab82c4d19ef
Revises: 504d3bfbf932
"""
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa


revision: str = "6ab82c4d19ef"
down_revision: Union[str, Sequence[str], None] = "504d3bfbf932"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "subscription_plans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("segment", sa.String(length=20), nullable=False),
        sa.Column("billing_period", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("duration_days", sa.Integer(), nullable=False),
        sa.Column("price", sa.Numeric(precision=10, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), server_default="INR", nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("segment IN ('EQUITY', 'FO', 'COMMODITY')", name="ck_subscription_plan_segment"),
        sa.CheckConstraint("billing_period IN ('monthly', 'quarterly', 'yearly')", name="ck_subscription_plan_period"),
        sa.CheckConstraint("price IS NULL OR price >= 0", name="ck_subscription_plan_price_nonnegative"),
        sa.CheckConstraint("duration_days > 0", name="ck_subscription_plan_duration_positive"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("segment", "billing_period", name="uq_subscription_plan_segment_period"),
    )

    op.create_table(
        "user_subscriptions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("source", sa.String(length=30), server_default="manual", nullable=False),
        sa.Column("payment_reference", sa.String(length=200), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'cancelled', 'expired')", name="ck_user_subscription_status"),
        sa.CheckConstraint("source IN ('manual', 'payment_gateway')", name="ck_user_subscription_source"),
        sa.ForeignKeyConstraint(["plan_id"], ["subscription_plans.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_user_subscriptions_access",
        "user_subscriptions",
        ["user_id", "status", "starts_at", "expires_at"],
        unique=False,
    )

    plan_table = sa.table(
        "subscription_plans",
        sa.column("id", sa.Uuid()),
        sa.column("segment", sa.String()),
        sa.column("billing_period", sa.String()),
        sa.column("name", sa.String()),
        sa.column("duration_days", sa.Integer()),
        sa.column("price", sa.Numeric(10, 2)),
        sa.column("currency", sa.String()),
        sa.column("description", sa.String()),
        sa.column("is_active", sa.Boolean()),
    )
    rows = []
    for segment in ("EQUITY", "FO", "COMMODITY"):
        for period, days in (("monthly", 30), ("quarterly", 90), ("yearly", 365)):
            rows.append({
                "id": uuid.uuid5(uuid.NAMESPACE_URL, f"bold-amc:subscription:{segment}:{period}"),
                "segment": segment,
                "billing_period": period,
                "name": f"{segment} {period.title()}",
                "duration_days": days,
                "price": None,
                "currency": "INR",
                "description": None,
                "is_active": False,
            })
    op.bulk_insert(plan_table, rows)


def downgrade() -> None:
    op.drop_index("ix_user_subscriptions_access", table_name="user_subscriptions")
    op.drop_table("user_subscriptions")
    op.drop_table("subscription_plans")
