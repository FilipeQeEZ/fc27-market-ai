"""SQLAlchemy persistence models."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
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
