"""Bounded raw-history reads needed by deterministic historical replay."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    MarketContextCaptureRunRecord,
    MarketIndexSnapshotRecord,
    MarketPlayerCaptureRunRecord,
    MarketPlayerSnapshotRecord,
)
from app.features.market import MarketIndexHistoryPoint, PriceHistoryPoint


@dataclass(frozen=True, slots=True)
class ReplayDecisionPoint:
    player_id: str | None
    platform: str | None
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class DecisionPointBatch:
    points: tuple[ReplayDecisionPoint, ...]
    truncated: bool


class BacktestRepository:
    """Read-only persistence adapter; does not calculate signals or outcomes."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @property
    def session(self) -> AsyncSession:
        return self._session

    async def player_decision_points(
        self, *, start: datetime, end: datetime, player_id: str | None,
        platform: str | None, limit: int,
    ) -> DecisionPointBatch:
        statement = (
            select(MarketPlayerSnapshotRecord.player_id, MarketPlayerSnapshotRecord.platform,
                   MarketPlayerSnapshotRecord.observed_at)
            .join(MarketPlayerCaptureRunRecord,
                  MarketPlayerCaptureRunRecord.capture_id == MarketPlayerSnapshotRecord.capture_id)
            .where(MarketPlayerSnapshotRecord.observed_at >= start,
                   MarketPlayerSnapshotRecord.observed_at <= end,
                   MarketPlayerSnapshotRecord.current_price.is_not(None),
                   MarketPlayerCaptureRunRecord.status == "success",
                   MarketPlayerCaptureRunRecord.quality_valid.is_not(False))
        )
        if player_id is not None:
            statement = statement.where(MarketPlayerSnapshotRecord.player_id == player_id)
        if platform is not None:
            statement = statement.where(MarketPlayerSnapshotRecord.platform == platform)
        statement = statement.distinct().order_by(
            MarketPlayerSnapshotRecord.observed_at,
            MarketPlayerSnapshotRecord.player_id,
            MarketPlayerSnapshotRecord.platform,
        ).limit(limit + 1)
        rows = (await self._session.execute(statement)).all()
        points = tuple(ReplayDecisionPoint(row.player_id, row.platform, row.observed_at)
                       for row in rows[:limit])
        return DecisionPointBatch(points, len(rows) > limit)

    async def market_decision_times(
        self, *, start: datetime, end: datetime, limit: int,
    ) -> DecisionPointBatch:
        player_times = select(MarketPlayerCaptureRunRecord.observed_at.label("observed_at")).where(
            MarketPlayerCaptureRunRecord.observed_at >= start,
            MarketPlayerCaptureRunRecord.observed_at <= end,
            MarketPlayerCaptureRunRecord.status == "success",
            MarketPlayerCaptureRunRecord.quality_valid.is_not(False),
        )
        context_times = select(MarketContextCaptureRunRecord.observed_at.label("observed_at")).where(
            MarketContextCaptureRunRecord.observed_at >= start,
            MarketContextCaptureRunRecord.observed_at <= end,
            MarketContextCaptureRunRecord.status == "success",
            MarketContextCaptureRunRecord.quality_valid.is_not(False),
        )
        statement = player_times.union(context_times).order_by("observed_at").limit(limit + 1)
        rows = list((await self._session.execute(statement)).scalars())
        unique_times = sorted(set(rows))
        return DecisionPointBatch(tuple(ReplayDecisionPoint(None, None, item)
                                        for item in unique_times[:limit]),
                                  len(unique_times) > limit)

    async def player_prices(
        self, player_id: str, platform: str, *, start: datetime, end: datetime,
    ) -> tuple[PriceHistoryPoint, ...]:
        statement = (
            select(MarketPlayerSnapshotRecord, MarketPlayerCaptureRunRecord)
            .join(MarketPlayerCaptureRunRecord,
                  MarketPlayerCaptureRunRecord.capture_id == MarketPlayerSnapshotRecord.capture_id)
            .where(MarketPlayerSnapshotRecord.player_id == player_id,
                   MarketPlayerSnapshotRecord.platform == platform,
                   MarketPlayerSnapshotRecord.observed_at >= start,
                   MarketPlayerSnapshotRecord.observed_at <= end,
                   MarketPlayerSnapshotRecord.current_price.is_not(None),
                   MarketPlayerCaptureRunRecord.status == "success",
                   MarketPlayerCaptureRunRecord.quality_valid.is_not(False))
            .order_by(MarketPlayerSnapshotRecord.observed_at,
                      MarketPlayerSnapshotRecord.capture_id)
        )
        rows = (await self._session.execute(statement)).all()
        return tuple(PriceHistoryPoint(
            player_id=snapshot.player_id, platform=snapshot.platform,
            price=snapshot.current_price, observed_at=snapshot.observed_at,
            capture_id=snapshot.capture_id, source=snapshot.source,
            captured_at=capture.captured_at, capture_status=capture.status,
            quality_valid=capture.quality_valid, rejected_rows=capture.rejected_rows,
        ) for snapshot, capture in rows)

    async def market_prices(
        self, platform: str, *, start: datetime, end: datetime,
    ) -> tuple[MarketIndexHistoryPoint, ...]:
        statement = (
            select(MarketIndexSnapshotRecord)
            .where(MarketIndexSnapshotRecord.platform == platform,
                   MarketIndexSnapshotRecord.observed_at >= start,
                   MarketIndexSnapshotRecord.observed_at <= end)
            .order_by(MarketIndexSnapshotRecord.observed_at,
                      MarketIndexSnapshotRecord.capture_id)
        )
        rows = (await self._session.scalars(statement)).all()
        return tuple(MarketIndexHistoryPoint(item.capture_id, item.platform, item.current_index,
                                             item.momentum_percent, item.observed_at)
                     for item in rows)


__all__ = ["BacktestRepository", "DecisionPointBatch", "ReplayDecisionPoint"]
