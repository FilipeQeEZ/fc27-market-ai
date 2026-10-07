"""Read-only queries for the M3.1 feature engine."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    MarketContextCaptureRunRecord,
    MarketIndexSnapshotRecord,
    MarketPlayerCaptureRunRecord,
    MarketPlayerSnapshotRecord,
    PriceRangeEventRecord,
)
from app.features.market import (
    CaptureQualityPoint,
    MarketIndexHistoryPoint,
    PriceHistoryPoint,
    PriceRangeHistoryPoint,
)


@dataclass(frozen=True, slots=True)
class PlayerHistoryBatch:
    histories: dict[tuple[str, str], tuple[list[PriceHistoryPoint], list[CaptureQualityPoint]]]
    truncated: bool
    row_count: int
    limit: int


@dataclass(frozen=True, slots=True)
class MarketHistoryBatch:
    observations: list[MarketIndexHistoryPoint]
    quality: list[CaptureQualityPoint]
    truncated: bool
    row_count: int
    limit: int


@dataclass(frozen=True, slots=True)
class PriceRangeHistoryBatch:
    observations: list[PriceRangeHistoryPoint]
    truncated: bool
    row_count: int
    limit: int


class MarketFeatureRepository:
    """Loads only persisted source observations; it does not calculate features."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def recent_player_histories(
        self, *, since: datetime, as_of: datetime, limit: int = 20_000
    ) -> dict[tuple[str, str], tuple[list[PriceHistoryPoint], list[CaptureQualityPoint]]]:
        """Batch-load bounded card histories for M3.3 anomaly clustering."""
        return (await self.recent_player_histories_with_coverage(
            since=since, as_of=as_of, limit=limit
        )).histories

    async def recent_player_histories_with_coverage(
        self, *, since: datetime, as_of: datetime, limit: int = 20_000
    ) -> PlayerHistoryBatch:
        statement = (
            select(MarketPlayerSnapshotRecord, MarketPlayerCaptureRunRecord)
            .join(MarketPlayerCaptureRunRecord,
                  MarketPlayerCaptureRunRecord.capture_id == MarketPlayerSnapshotRecord.capture_id)
            .where(MarketPlayerSnapshotRecord.observed_at >= since,
                   MarketPlayerSnapshotRecord.observed_at <= as_of)
            .order_by(desc(MarketPlayerSnapshotRecord.observed_at),
                      MarketPlayerSnapshotRecord.player_id,
                      MarketPlayerSnapshotRecord.platform,
                      MarketPlayerSnapshotRecord.capture_id)
            .limit(limit + 1)
        )
        grouped: dict[tuple[str, str], list[PriceHistoryPoint]] = {}
        rows = (await self._session.execute(statement)).all()
        truncated = len(rows) > limit
        rows = rows[:limit]
        for snapshot, capture in rows:
            key = (snapshot.player_id, snapshot.platform)
            grouped.setdefault(key, []).append(PriceHistoryPoint(
                player_id=snapshot.player_id, platform=snapshot.platform,
                price=snapshot.current_price, observed_at=snapshot.observed_at,
                capture_id=snapshot.capture_id, source=snapshot.source,
                captured_at=capture.captured_at, capture_status=capture.status,
                quality_valid=capture.quality_valid, rejected_rows=capture.rejected_rows,
            ))
        quality_statement = select(MarketPlayerCaptureRunRecord).where(
            MarketPlayerCaptureRunRecord.observed_at >= since,
            MarketPlayerCaptureRunRecord.observed_at <= as_of,
        )
        quality_rows = list((await self._session.scalars(quality_statement)).all())
        quality = [CaptureQualityPoint(item.observed_at, item.status,
                                       item.quality_valid, item.rejected_rows)
                   for item in quality_rows]
        return PlayerHistoryBatch(
            histories={key: (points, quality) for key, points in grouped.items()},
            truncated=truncated, row_count=len(rows), limit=limit,
        )

    async def player_history(
        self,
        player_id: str,
        platform: str,
        *,
        as_of: datetime,
    ) -> tuple[list[PriceHistoryPoint], list[CaptureQualityPoint]]:
        since = as_of - timedelta(hours=24)
        recent_statement = (
            select(MarketPlayerSnapshotRecord, MarketPlayerCaptureRunRecord)
            .join(
                MarketPlayerCaptureRunRecord,
                MarketPlayerCaptureRunRecord.capture_id == MarketPlayerSnapshotRecord.capture_id,
            )
            .where(
                MarketPlayerSnapshotRecord.player_id == player_id,
                MarketPlayerSnapshotRecord.platform == platform,
                MarketPlayerSnapshotRecord.observed_at >= since,
                MarketPlayerSnapshotRecord.observed_at <= as_of,
            )
            .order_by(MarketPlayerSnapshotRecord.observed_at)
        )
        recent = list((await self._session.execute(recent_statement)).all())

        prior_statement = (
            select(MarketPlayerSnapshotRecord, MarketPlayerCaptureRunRecord)
            .join(
                MarketPlayerCaptureRunRecord,
                MarketPlayerCaptureRunRecord.capture_id == MarketPlayerSnapshotRecord.capture_id,
            )
            .where(
                MarketPlayerSnapshotRecord.player_id == player_id,
                MarketPlayerSnapshotRecord.platform == platform,
                MarketPlayerSnapshotRecord.current_price.is_not(None),
                MarketPlayerSnapshotRecord.observed_at < since,
                MarketPlayerSnapshotRecord.observed_at <= as_of,
            )
            .order_by(MarketPlayerSnapshotRecord.observed_at.desc())
            .limit(1)
        )
        prior = list((await self._session.execute(prior_statement)).all())
        rows = prior + recent
        observations = [
            PriceHistoryPoint(
                player_id=snapshot.player_id,
                platform=snapshot.platform,
                price=snapshot.current_price,
                observed_at=snapshot.observed_at,
                capture_id=snapshot.capture_id,
                source=snapshot.source,
                captured_at=capture.captured_at,
                capture_status=capture.status,
                quality_valid=capture.quality_valid,
                rejected_rows=capture.rejected_rows,
            )
            for snapshot, capture in rows
        ]

        quality_statement = select(MarketPlayerCaptureRunRecord).where(
            MarketPlayerCaptureRunRecord.observed_at >= since,
            MarketPlayerCaptureRunRecord.observed_at <= as_of,
        )
        quality_runs = list((await self._session.scalars(quality_statement)).all())
        quality = [
            CaptureQualityPoint(
                observed_at=item.observed_at,
                status=item.status,
                quality_valid=item.quality_valid,
                rejected_rows=item.rejected_rows,
            )
            for item in quality_runs
        ]
        return observations, quality

    async def market_history(
        self,
        *,
        as_of: datetime,
    ) -> tuple[list[MarketIndexHistoryPoint], list[CaptureQualityPoint]]:
        batch = await self.market_history_with_coverage(as_of=as_of)
        return batch.observations, batch.quality

    async def market_history_with_coverage(
        self, *, as_of: datetime, limit: int = 10_000
    ) -> MarketHistoryBatch:
        statement = (
            select(MarketIndexSnapshotRecord)
            .where(MarketIndexSnapshotRecord.observed_at <= as_of)
            .order_by(MarketIndexSnapshotRecord.observed_at.desc(),
                      MarketIndexSnapshotRecord.platform,
                      MarketIndexSnapshotRecord.capture_id)
            .limit(limit + 1)
        )
        snapshots = list((await self._session.scalars(statement)).all())
        truncated = len(snapshots) > limit
        snapshots = snapshots[:limit]
        observations = [
            MarketIndexHistoryPoint(
                capture_id=item.capture_id,
                platform=item.platform,
                current_index=item.current_index,
                momentum_percent=item.momentum_percent,
                observed_at=item.observed_at,
            )
            for item in snapshots
        ]
        since = as_of - timedelta(hours=24)
        quality_statement = select(MarketContextCaptureRunRecord).where(
            MarketContextCaptureRunRecord.page_type == "market",
            MarketContextCaptureRunRecord.observed_at >= since,
            MarketContextCaptureRunRecord.observed_at <= as_of,
        )
        quality_runs = list((await self._session.scalars(quality_statement)).all())
        quality = [
            CaptureQualityPoint(
                observed_at=item.observed_at,
                status=item.status,
                quality_valid=item.quality_valid,
                rejected_rows=item.rejected_rows,
            )
            for item in quality_runs
        ]
        return MarketHistoryBatch(observations, quality, truncated, len(observations), limit)

    async def price_range_history(
        self,
        *,
        as_of: datetime,
        player_id: str | None = None,
        limit: int = 500,
    ) -> list[PriceRangeHistoryPoint]:
        return (await self.price_range_history_with_coverage(
            as_of=as_of, player_id=player_id, limit=limit
        )).observations

    async def price_range_history_with_coverage(
        self, *, as_of: datetime, player_id: str | None = None, limit: int = 500
    ) -> PriceRangeHistoryBatch:
        statement = select(PriceRangeEventRecord).where(
            PriceRangeEventRecord.observed_at <= as_of
        )
        if player_id is not None:
            statement = statement.where(PriceRangeEventRecord.player_id == player_id)
        statement = statement.order_by(PriceRangeEventRecord.observed_at.desc(),
                                      PriceRangeEventRecord.capture_id,
                                      PriceRangeEventRecord.event_index).limit(limit + 1)
        rows = list((await self._session.scalars(statement)).all())
        truncated = len(rows) > limit
        rows = rows[:limit]
        observations = [
            PriceRangeHistoryPoint(
                capture_id=item.capture_id,
                event_index=item.event_index,
                player_id=item.player_id,
                player_name=item.player_name,
                rating=item.rating,
                position=item.position,
                version=item.version,
                old_min=item.old_min,
                old_max=item.old_max,
                new_min=item.new_min,
                new_max=item.new_max,
                updated_on=item.updated_on,
                observed_at=item.observed_at,
                source=item.source,
            )
            for item in rows
        ]
        return PriceRangeHistoryBatch(observations, truncated, len(observations), limit)


__all__ = ["MarketFeatureRepository", "MarketHistoryBatch", "PlayerHistoryBatch",
           "PriceRangeHistoryBatch"]
