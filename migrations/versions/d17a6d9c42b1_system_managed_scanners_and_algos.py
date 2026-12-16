"""Allow internal system-managed scanner and algo definitions.

Revision ID: d17a6d9c42b1
Revises: c8e1a44f2b90
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d17a6d9c42b1"
down_revision: Union[str, Sequence[str], None] = "c8e1a44f2b90"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("scanners", "owner_id", existing_type=sa.Uuid(), nullable=True)
    op.alter_column("algos", "owner_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column(
        "scanners",
        sa.Column("is_system_managed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "algos",
        sa.Column("is_system_managed", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.create_index("ix_scanners_is_system_managed", "scanners", ["is_system_managed"])
    op.create_index("ix_algos_is_system_managed", "algos", ["is_system_managed"])


def downgrade() -> None:
    op.execute("DELETE FROM algos WHERE is_system_managed IS TRUE")
    op.execute("DELETE FROM scanners WHERE is_system_managed IS TRUE")
    op.drop_index("ix_algos_is_system_managed", table_name="algos")
    op.drop_index("ix_scanners_is_system_managed", table_name="scanners")
    op.drop_column("algos", "is_system_managed")
    op.drop_column("scanners", "is_system_managed")
    op.alter_column("algos", "owner_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column("scanners", "owner_id", existing_type=sa.Uuid(), nullable=False)
