"""Add browser capture runs and historical player market snapshots.

Revision ID: 0003_market_player_capture
Revises: 0002_observation_identity
Create Date: 2026-10-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0003_market_player_capture"
down_revision: Union[str, None] = "0002_observation_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "market_player_capture_runs",
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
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
        "ix_market_player_capture_runs_observed_at",
        "market_player_capture_runs",
        ["observed_at"],
    )
    op.create_index(
        "ix_market_player_capture_runs_status_observed_at",
        "market_player_capture_runs",
        ["status", "observed_at"],
    )
    op.create_table(
        "market_player_snapshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("capture_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("player_id", sa.String(length=100), nullable=False),
        sa.Column("player_name", sa.String(length=255), nullable=False),
        sa.Column("player_url", sa.Text(), nullable=False),
        sa.Column("platform", sa.String(length=20), nullable=False),
        sa.Column("current_price", sa.Integer(), nullable=True),
        sa.Column("updated_text", sa.String(length=255), nullable=True),
        sa.Column("updated_age_seconds", sa.Integer(), nullable=True),
        sa.Column("trend_percent", sa.Float(), nullable=True),
        sa.Column("ea_average", sa.Integer(), nullable=True),
        sa.Column("difference_percent", sa.Float(), nullable=True),
        sa.Column("difference_coins", sa.Integer(), nullable=True),
        sa.Column("ea_tax", sa.Integer(), nullable=True),
        sa.Column("after_tax", sa.Integer(), nullable=True),
        sa.Column("sales_url", sa.Text(), nullable=True),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "current_price IS NULL OR current_price > 0",
            name="ck_market_player_snapshots_price_positive",
        ),
        sa.CheckConstraint(
            "updated_age_seconds IS NULL OR updated_age_seconds >= 0",
            name="ck_market_player_snapshots_age_nonnegative",
        ),
        sa.ForeignKeyConstraint(
            ["capture_id"], ["market_player_capture_runs.capture_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "capture_id", "player_id", "platform",
            name="uq_market_player_snapshots_capture_player_platform",
        ),
    )
    op.create_index(
        "ix_market_player_snapshots_player_platform_time",
        "market_player_snapshots",
        ["player_id", "platform", "observed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_market_player_snapshots_player_platform_time",
        table_name="market_player_snapshots",
    )
    op.drop_table("market_player_snapshots")
    op.drop_index(
        "ix_market_player_capture_runs_status_observed_at",
        table_name="market_player_capture_runs",
    )
    op.drop_index(
        "ix_market_player_capture_runs_observed_at",
        table_name="market_player_capture_runs",
    )
    op.drop_table("market_player_capture_runs")
