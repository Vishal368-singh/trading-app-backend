"""Add saved chart layouts.

Revision ID: 20261223c001
Revises: b5c7d9e1a3f4
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20261223c001"
down_revision: Union[str, Sequence[str], None] = "b5c7d9e1a3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chart_layouts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_chart_layouts_owner_id", "chart_layouts", ["owner_id"])
    op.create_index("ix_chart_layouts_owner_updated", "chart_layouts", ["owner_id", "updated_at"])


def downgrade() -> None:
    op.drop_index("ix_chart_layouts_owner_updated", table_name="chart_layouts")
    op.drop_index("ix_chart_layouts_owner_id", table_name="chart_layouts")
    op.drop_table("chart_layouts")
