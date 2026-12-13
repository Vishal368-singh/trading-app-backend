"""Allow pending subscription checkout and development activations."""
from typing import Sequence, Union

from alembic import op


revision: str = "9a14c31b7e20"
down_revision: Union[str, Sequence[str], None] = "6ab82c4d19ef"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_user_subscription_status", "user_subscriptions", type_="check")
    op.create_check_constraint(
        "ck_user_subscription_status", "user_subscriptions",
        "status IN ('pending', 'active', 'cancelled', 'expired')",
    )
    op.drop_constraint("ck_user_subscription_source", "user_subscriptions", type_="check")
    op.create_check_constraint(
        "ck_user_subscription_source", "user_subscriptions",
        "source IN ('manual', 'development', 'payment_gateway')",
    )


def downgrade() -> None:
    op.execute("UPDATE user_subscriptions SET status='cancelled' WHERE status='pending'")
    op.drop_constraint("ck_user_subscription_status", "user_subscriptions", type_="check")
    op.create_check_constraint(
        "ck_user_subscription_status", "user_subscriptions",
        "status IN ('active', 'cancelled', 'expired')",
    )
    op.execute("UPDATE user_subscriptions SET source='manual' WHERE source='development'")
    op.drop_constraint("ck_user_subscription_source", "user_subscriptions", type_="check")
    op.create_check_constraint(
        "ck_user_subscription_source", "user_subscriptions",
        "source IN ('manual', 'payment_gateway')",
    )
