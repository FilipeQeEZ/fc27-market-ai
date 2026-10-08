"""SQLAlchemy persistence models."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PriceObservationRecord(Base):
    """Stored market observation, optimized for card/platform history reads."""

    __tablename__ = "price_observations"
    __table_args__ = (
        CheckConstraint("price > 0", name="ck_price_observations_price_positive"),
        UniqueConstraint(
            "card_id",
            "platform",
            "observed_at",
            "source",
            name="uq_price_observations_identity",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    card_id: Mapped[str] = mapped_column(String(100), nullable=False)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)


class MarketPlayerCaptureRunRecord(Base):
    """Durable parser quality and status metadata for one browser capture."""

    __tablename__ = "market_player_capture_runs"
    __table_args__ = (
        Index("ix_market_player_capture_runs_observed_at", "observed_at"),
        Index("ix_market_player_capture_runs_status_observed_at", "status", "observed_at"),
    )

    capture_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    quality_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    accepted_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    rejected_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    parsed_records: Mapped[int] = mapped_column(Integer, nullable=False)
    rejections: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class MarketPlayerSnapshotRecord(Base):
    """Historical normalized market-list record for one player/platform/capture."""

    __tablename__ = "market_player_snapshots"
    __table_args__ = (
        CheckConstraint("current_price IS NULL OR current_price > 0", name="ck_market_player_snapshots_price_positive"),
        CheckConstraint("updated_age_seconds IS NULL OR updated_age_seconds >= 0", name="ck_market_player_snapshots_age_nonnegative"),
        UniqueConstraint(
            "capture_id", "player_id", "platform",
            name="uq_market_player_snapshots_capture_player_platform",
        ),
        Index("ix_market_player_snapshots_player_platform_time", "player_id", "platform", "observed_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    capture_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("market_player_capture_runs.capture_id", ondelete="CASCADE"),
        nullable=False,
    )
    player_id: Mapped[str] = mapped_column(String(100), nullable=False)
    player_name: Mapped[str] = mapped_column(String(255), nullable=False)
    player_url: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    current_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_text: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_age_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trend_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    ea_average: Mapped[int | None] = mapped_column(Integer, nullable=True)
    difference_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    difference_coins: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ea_tax: Mapped[int | None] = mapped_column(Integer, nullable=True)
    after_tax: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sales_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MarketContextCaptureRunRecord(Base):
    """Quality and delivery metadata for a price-ranges or market-index capture."""

    __tablename__ = "market_context_capture_runs"
    __table_args__ = (
        Index("ix_market_context_capture_runs_page_observed", "page_type", "observed_at"),
    )

    capture_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    page_type: Mapped[str] = mapped_column(String(30), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    quality_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    accepted_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    rejected_rows: Mapped[int] = mapped_column(Integer, nullable=False)
    parsed_records: Mapped[int] = mapped_column(Integer, nullable=False)
    rejections: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class PriceRangeEventRecord(Base):
    """One normalized range-change event observed in a captured page."""

    __tablename__ = "price_range_events"
    __table_args__ = (
        UniqueConstraint("capture_id", "event_index", name="uq_price_range_events_capture_index"),
        Index("ix_price_range_events_player_observed", "player_id", "observed_at"),
        CheckConstraint("old_min <= old_max", name="ck_price_range_events_old_range"),
        CheckConstraint("new_min <= new_max", name="ck_price_range_events_new_range"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    capture_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("market_context_capture_runs.capture_id", ondelete="CASCADE"),
        nullable=False,
    )
    event_index: Mapped[int] = mapped_column(Integer, nullable=False)
    player_id: Mapped[str] = mapped_column(String(100), nullable=False)
    player_name: Mapped[str] = mapped_column(String(255), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[str] = mapped_column(String(30), nullable=False)
    version: Mapped[str] = mapped_column(String(100), nullable=False)
    old_min: Mapped[int] = mapped_column(Integer, nullable=False)
    old_max: Mapped[int] = mapped_column(Integer, nullable=False)
    new_min: Mapped[int] = mapped_column(Integer, nullable=False)
    new_max: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_on: Mapped[date] = mapped_column(Date, nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MarketIndexSnapshotRecord(Base):
    """Current market-index value and momentum for one platform per capture."""

    __tablename__ = "market_index_snapshots"
    __table_args__ = (
        CheckConstraint("platform IN ('pc', 'ps')", name="ck_market_index_snapshots_platform"),
        Index("ix_market_index_snapshots_platform_observed", "platform", "observed_at"),
    )

    capture_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("market_context_capture_runs.capture_id", ondelete="CASCADE"),
        primary_key=True,
    )
    platform: Mapped[str] = mapped_column(String(20), primary_key=True)
    current_index: Mapped[float] = mapped_column(Float, nullable=False)
    momentum_percent: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class MarketIndexPointRecord(Base):
    """A single intraday or daily graph point for time-series reconstruction."""

    __tablename__ = "market_index_points"
    __table_args__ = (
        CheckConstraint("platform IN ('pc', 'ps')", name="ck_market_index_points_platform"),
        CheckConstraint("series_type IN ('intraday', 'daily')", name="ck_market_index_points_series"),
        Index("ix_market_index_points_history", "platform", "series_type", "point_at"),
    )

    capture_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("market_context_capture_runs.capture_id", ondelete="CASCADE"),
        primary_key=True,
    )
    platform: Mapped[str] = mapped_column(String(20), primary_key=True)
    series_type: Mapped[str] = mapped_column(String(20), primary_key=True)
    point_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    point_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class HistoricalPlayerPricePointRecord(Base):
    """Aggregated historical price point parsed from a FUTBIN player graph."""

    __tablename__ = "historical_player_price_points"
    __table_args__ = (
        CheckConstraint("price > 0", name="ck_historical_player_price_points_price_positive"),
        CheckConstraint("platform IN ('pc', 'ps')", name="ck_historical_player_price_points_platform"),
        CheckConstraint(
            "graph_range IN ('14_days', 'daily')",
            name="ck_historical_player_price_points_graph_range",
        ),
        CheckConstraint(
            "resolution IN ('hourly_like', 'daily')",
            name="ck_historical_player_price_points_resolution",
        ),
        CheckConstraint(
            "(graph_range = '14_days' AND resolution = 'hourly_like') OR "
            "(graph_range = 'daily' AND resolution = 'daily')",
            name="ck_historical_player_price_points_range_resolution",
        ),
        UniqueConstraint(
            "player_id", "platform", "observed_at", "graph_range", "source",
            name="uq_historical_player_price_point_identity",
        ),
        Index(
            "ix_historical_player_price_points_player_platform_time",
            "player_id", "platform", "observed_at",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    player_id: Mapped[str] = mapped_column(String(100), nullable=False)
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    resolution: Mapped[str] = mapped_column(String(20), nullable=False)
    graph_range: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class HistoricalBackfillRunRecord(Base):
    """Small, explicit browser backfill runs and per-card collection telemetry."""

    __tablename__ = "historical_backfill_runs"
    __table_args__ = (Index("ix_historical_backfill_runs_started_at", "started_at"),)

    run_id: Mapped[UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    selected_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    cards: Mapped[list[dict[str, object]]] = mapped_column(JSONB, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    total_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    report: Mapped[dict[str, object] | None] = mapped_column(JSONB, nullable=True)


class MarketIndexTopMoverRecord(Base):
    """One top-gainer/loser card as reported by a market-index page capture."""

    __tablename__ = "market_index_top_movers"

    capture_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("market_context_capture_runs.capture_id", ondelete="CASCADE"),
        primary_key=True,
    )
    mover_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    player_id: Mapped[str] = mapped_column(String(100), nullable=False)
    player_name: Mapped[str] = mapped_column(String(255), nullable=False)
    player_url: Mapped[str] = mapped_column(Text, nullable=False)
    period: Mapped[str] = mapped_column(String(30), nullable=False)
    direction: Mapped[str] = mapped_column(String(20), nullable=False)
    change_percent: Mapped[float] = mapped_column(Float, nullable=False)
    current_price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    platform: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
