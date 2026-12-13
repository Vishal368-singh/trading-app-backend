"""Add frontend display and discount fields to subscription plans."""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7c1d2e4f6a8"
down_revision: Union[str, Sequence[str], None] = "9a14c31b7e20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("subscription_plans", sa.Column("plan_type", sa.String(length=30), server_default="basic", nullable=False))
    op.add_column("subscription_plans", sa.Column("list_price", sa.Numeric(precision=10, scale=2), nullable=True))
    op.add_column("subscription_plans", sa.Column("discount_percent", sa.Integer(), server_default="0", nullable=False))
    op.add_column("subscription_plans", sa.Column("coupon_code", sa.String(length=50), nullable=True))
    op.add_column("subscription_plans", sa.Column("is_best_selling", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.execute("UPDATE subscription_plans SET list_price = price WHERE price IS NOT NULL")


def downgrade() -> None:
    op.drop_column("subscription_plans", "is_best_selling")
    op.drop_column("subscription_plans", "coupon_code")
    op.drop_column("subscription_plans", "discount_percent")
    op.drop_column("subscription_plans", "list_price")
    op.drop_column("subscription_plans", "plan_type")
