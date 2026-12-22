"""Create user-owned watchlists and instrument memberships.

Revision ID: b5c7d9e1a3f4
Revises: e4b2c3d6f807
Create Date: 2026-12-22
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b5c7d9e1a3f4"
down_revision: Union[str, Sequence[str], None] = "e4b2c3d6f807"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "watchlists",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_watchlists_user_id", "watchlists", ["user_id"], unique=False)
    op.create_index("ix_watchlists_user_updated", "watchlists", ["user_id", "updated_at"], unique=False)
    op.create_index(
        "uq_watchlists_user_name_lower", "watchlists", ["user_id", sa.text("lower(name)")], unique=True
    )

    op.create_table(
        "watchlist_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("watchlist_id", sa.Uuid(), nullable=False),
        sa.Column("instrument_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["instrument_id"], ["instruments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["watchlist_id"], ["watchlists.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_watchlist_items_watchlist_instrument", "watchlist_items",
        ["watchlist_id", "instrument_id"], unique=True,
    )
    op.create_index("ix_watchlist_items_instrument", "watchlist_items", ["instrument_id"], unique=False)

    # Preserve existing preference list names as empty watchlists for each user.
    op.execute("""
        INSERT INTO watchlists (id, user_id, name, created_at, updated_at)
        SELECT md5(user_id::text || ':' || lower(trim(name)))::uuid,
               user_id, left(trim(name), 60), now(), now()
        FROM (
            SELECT DISTINCT ON (user_id, lower(trim(name))) user_id, name
            FROM user_preferences,
                 LATERAL jsonb_array_elements_text(
                     CASE WHEN jsonb_typeof(watchlists) = 'array' THEN watchlists ELSE '[]'::jsonb END
                 ) AS names(name)
            WHERE trim(name) <> ''
            ORDER BY user_id, lower(trim(name))
        ) AS existing_lists
        ON CONFLICT DO NOTHING
    """)


def downgrade() -> None:
    op.drop_index("ix_watchlist_items_instrument", table_name="watchlist_items")
    op.drop_index("uq_watchlist_items_watchlist_instrument", table_name="watchlist_items")
    op.drop_table("watchlist_items")
    op.drop_index("uq_watchlists_user_name_lower", table_name="watchlists")
    op.drop_index("ix_watchlists_user_updated", table_name="watchlists")
    op.drop_index("ix_watchlists_user_id", table_name="watchlists")
    op.drop_table("watchlists")
