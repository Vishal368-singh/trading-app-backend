"""Repair scanner_runs schema when quote_summary was omitted.

Revision ID: e4b2c3d6f807
Revises: d17a6d9c42b1
Create Date: 2026-12-16
"""
from typing import Sequence, Union

from alembic import op


revision: str = "e4b2c3d6f807"
down_revision: Union[str, Sequence[str], None] = "d17a6d9c42b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # The original scanner migration defines this column, but at least one
    # deployed database reached the later revision without it. IF NOT EXISTS
    # repairs that database and remains safe where the column already exists.
    op.execute(
        "ALTER TABLE scanner_runs "
        "ADD COLUMN IF NOT EXISTS quote_summary JSONB NOT NULL "
        "DEFAULT '{}'::jsonb"
    )


def downgrade() -> None:
    # Keep this column on downgrade because it belongs to the original
    # scanner_runs schema and may have predated this repair revision.
    pass
