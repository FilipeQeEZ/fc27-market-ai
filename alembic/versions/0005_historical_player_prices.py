"""Persist FUTBIN historical player graph points separately from live snapshots."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_historical_player_prices"
down_revision: Union[str, None] = "0004_market_context_data"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "historical_player_price_points",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("player_id", sa.String(length=100), nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("resolution", sa.String(length=20), nullable=False),
        sa.Column("graph_range", sa.String(length=20), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("source_url", sa.String(length=2048), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("price > 0", name="ck_historical_player_price_points_price_positive"),
        sa.CheckConstraint(
            "platform IN ('pc', 'ps')", name="ck_historical_player_price_points_platform"
        ),
        sa.CheckConstraint(
            "graph_range IN ('14_days', 'daily')",
            name="ck_historical_player_price_points_graph_range",
        ),
        sa.CheckConstraint(
            "resolution IN ('hourly_like', 'daily')",
            name="ck_historical_player_price_points_resolution",
        ),
        sa.CheckConstraint(
            "(graph_range = '14_days' AND resolution = 'hourly_like') OR "
            "(graph_range = 'daily' AND resolution = 'daily')",
            name="ck_historical_player_price_points_range_resolution",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "player_id", "platform", "observed_at", "graph_range", "source",
            name="uq_historical_player_price_point_identity",
        ),
    )
    op.create_index(
        "ix_historical_player_price_points_player_platform_time",
        "historical_player_price_points",
        ["player_id", "platform", "observed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_historical_player_price_points_player_platform_time",
        table_name="historical_player_price_points",
    )
    op.drop_table("historical_player_price_points")
