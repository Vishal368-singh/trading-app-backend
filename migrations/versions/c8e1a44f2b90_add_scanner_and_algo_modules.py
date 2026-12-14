"""Add database-backed scanner and algo modules.

Revision ID: c8e1a44f2b90
Revises: b7c1d2e4f6a8
Create Date: 2026-12-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c8e1a44f2b90"
down_revision: Union[str, Sequence[str], None] = "b7c1d2e4f6a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scanners",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("criteria", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scanners_owner_id", "scanners", ["owner_id"])
    op.create_index("ix_scanners_owner_active", "scanners", ["owner_id", "is_active"])
    op.create_table(
        "scanner_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scanner_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="completed", nullable=False),
        sa.Column("matched_count", sa.Integer(), nullable=False),
        sa.Column("results", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("quote_summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["scanner_id"], ["scanners.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_scanner_runs_scanner_id", "scanner_runs", ["scanner_id"])
    op.create_index("ix_scanner_runs_scanner_created", "scanner_runs", ["scanner_id", "created_at"])
    op.create_table(
        "algos",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=2000), nullable=True),
        sa.Column("scanner_id", sa.Uuid(), nullable=False),
        sa.Column("config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["scanner_id"], ["scanners.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_algos_owner_id", "algos", ["owner_id"])
    op.create_index("ix_algos_scanner_id", "algos", ["scanner_id"])
    op.create_index("ix_algos_owner_active", "algos", ["owner_id", "is_active"])
    op.create_table(
        "algo_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("algo_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="completed", nullable=False),
        sa.Column("signal_count", sa.Integer(), nullable=False),
        sa.Column("signals", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["algo_id"], ["algos.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_algo_runs_algo_id", "algo_runs", ["algo_id"])
    op.create_index("ix_algo_runs_algo_created", "algo_runs", ["algo_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_algo_runs_algo_created", table_name="algo_runs")
    op.drop_index("ix_algo_runs_algo_id", table_name="algo_runs")
    op.drop_table("algo_runs")
    op.drop_index("ix_algos_owner_active", table_name="algos")
    op.drop_index("ix_algos_scanner_id", table_name="algos")
    op.drop_index("ix_algos_owner_id", table_name="algos")
    op.drop_table("algos")
    op.drop_index("ix_scanner_runs_scanner_created", table_name="scanner_runs")
    op.drop_index("ix_scanner_runs_scanner_id", table_name="scanner_runs")
    op.drop_table("scanner_runs")
    op.drop_index("ix_scanners_owner_active", table_name="scanners")
    op.drop_index("ix_scanners_owner_id", table_name="scanners")
    op.drop_table("scanners")
