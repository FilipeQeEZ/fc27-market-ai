"""Persist price-range events and market-index history."""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0004_market_context_data"
down_revision: Union[str, None] = "0003_market_player_capture"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "market_context_capture_runs",
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("page_type", sa.String(length=30), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("quality_valid", sa.Boolean(), nullable=True),
        sa.Column("total_rows", sa.Integer(), nullable=False),
        sa.Column("accepted_rows", sa.Integer(), nullable=False),
        sa.Column("rejected_rows", sa.Integer(), nullable=False),
        sa.Column("parsed_records", sa.Integer(), nullable=False),
        sa.Column("rejections", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("capture_id"),
    )
    op.create_index(
        "ix_market_context_capture_runs_page_observed",
        "market_context_capture_runs",
        ["page_type", "observed_at"],
    )

    op.create_table(
        "price_range_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_index", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.String(length=100), nullable=False),
        sa.Column("player_name", sa.String(length=255), nullable=False),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("position", sa.String(length=30), nullable=False),
        sa.Column("version", sa.String(length=100), nullable=False),
        sa.Column("old_min", sa.Integer(), nullable=False),
        sa.Column("old_max", sa.Integer(), nullable=False),
        sa.Column("new_min", sa.Integer(), nullable=False),
        sa.Column("new_max", sa.Integer(), nullable=False),
        sa.Column("updated_on", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("old_min <= old_max", name="ck_price_range_events_old_range"),
        sa.CheckConstraint("new_min <= new_max", name="ck_price_range_events_new_range"),
        sa.ForeignKeyConstraint(
            ["capture_id"], ["market_context_capture_runs.capture_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("capture_id", "event_index", name="uq_price_range_events_capture_index"),
    )
    op.create_index(
        "ix_price_range_events_player_observed",
        "price_range_events",
        ["player_id", "observed_at"],
    )

    op.create_table(
        "market_index_snapshots",
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("current_index", sa.Float(), nullable=False),
        sa.Column("momentum_percent", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("platform IN ('pc', 'ps')", name="ck_market_index_snapshots_platform"),
        sa.ForeignKeyConstraint(
            ["capture_id"], ["market_context_capture_runs.capture_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("capture_id", "platform"),
    )
    op.create_index(
        "ix_market_index_snapshots_platform_observed",
        "market_index_snapshots",
        ["platform", "observed_at"],
    )

    op.create_table(
        "market_index_points",
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("series_type", sa.String(length=20), nullable=False),
        sa.Column("point_index", sa.Integer(), nullable=False),
        sa.Column("point_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("platform IN ('pc', 'ps')", name="ck_market_index_points_platform"),
        sa.CheckConstraint(
            "series_type IN ('intraday', 'daily')", name="ck_market_index_points_series"
        ),
        sa.ForeignKeyConstraint(
            ["capture_id"], ["market_context_capture_runs.capture_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("capture_id", "platform", "series_type", "point_index"),
    )
    op.create_index(
        "ix_market_index_points_history",
        "market_index_points",
        ["platform", "series_type", "point_at"],
    )

    op.create_table(
        "market_index_top_movers",
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("mover_index", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.String(length=100), nullable=False),
        sa.Column("player_name", sa.String(length=255), nullable=False),
        sa.Column("player_url", sa.Text(), nullable=False),
        sa.Column("period", sa.String(length=30), nullable=False),
        sa.Column("direction", sa.String(length=20), nullable=False),
        sa.Column("change_percent", sa.Float(), nullable=False),
        sa.Column("current_price", sa.Integer(), nullable=True),
        sa.Column("platform", sa.String(length=20), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["capture_id"], ["market_context_capture_runs.capture_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("capture_id", "mover_index"),
    )


def downgrade() -> None:
    op.drop_table("market_index_top_movers")
    op.drop_index("ix_market_index_points_history", table_name="market_index_points")
    op.drop_table("market_index_points")
    op.drop_index(
        "ix_market_index_snapshots_platform_observed", table_name="market_index_snapshots"
    )
    op.drop_table("market_index_snapshots")
    op.drop_index("ix_price_range_events_player_observed", table_name="price_range_events")
    op.drop_table("price_range_events")
    op.drop_index(
        "ix_market_context_capture_runs_page_observed", table_name="market_context_capture_runs"
    )
    op.drop_table("market_context_capture_runs")
