"""Create the price observations table.

Revision ID: 0001_price_observations
Revises:
Create Date: 2026-10-06
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0001_price_observations"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "price_observations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("card_id", sa.String(length=100), nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.CheckConstraint("price > 0", name="ck_price_observations_price_positive"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_price_observations_card_platform_time",
        "price_observations",
        ["card_id", "platform", "observed_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_price_observations_card_platform_time",
        table_name="price_observations",
    )
    op.drop_table("price_observations")
