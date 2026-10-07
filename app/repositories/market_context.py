"""PostgreSQL persistence for normalized market-context capture reports."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    MarketContextCaptureRunRecord,
    MarketIndexPointRecord,
    MarketIndexSnapshotRecord,
    MarketIndexTopMoverRecord,
    PriceRangeEventRecord,
)
from app.models.market_context import MarketContextCaptureRun
from app.models.market_data import MarketIndexSnapshot, PriceRangeEvent


@dataclass(frozen=True, slots=True)
class MarketContextPersistenceResult:
    stored_records: int
    duplicate_capture: bool
    observed_at: datetime


class MarketContextRepository:
    """Stores context-page results without depending on HTML parser details."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_price_ranges(
        self,
        capture: MarketContextCaptureRun,
        events: tuple[PriceRangeEvent, ...],
    ) -> MarketContextPersistenceResult:
        inserted, duplicate = await self._insert_capture(capture)
        if duplicate:
            return await self._duplicate_result(capture.capture_id, capture.observed_at)

        values = []
        if capture.status == "success":
            values = [
                {
                    "capture_id": capture.capture_id,
                    "event_index": index,
                    "player_id": event.player_id,
                    "player_name": event.player_name,
                    "rating": event.rating,
                    "position": event.position,
                    "version": event.version,
                    "old_min": event.old_min,
                    "old_max": event.old_max,
                    "new_min": event.new_min,
                    "new_max": event.new_max,
                    "updated_on": event.updated_on,
                    "source": event.source,
                    "observed_at": capture.observed_at,
                }
                for index, event in enumerate(events)
            ]
        count = await self._insert_many(
            PriceRangeEventRecord,
            values,
            conflict_columns=(PriceRangeEventRecord.capture_id, PriceRangeEventRecord.event_index),
        )
        await self._session.commit()
        return MarketContextPersistenceResult(count, False, capture.observed_at)

    async def save_market_index(
        self,
        capture: MarketContextCaptureRun,
        snapshot: MarketIndexSnapshot,
    ) -> MarketContextPersistenceResult:
        _, duplicate = await self._insert_capture(capture)
        if duplicate:
            return await self._duplicate_result(capture.capture_id, capture.observed_at)

        snapshot_rows: list[dict[str, Any]] = []
        point_rows: list[dict[str, Any]] = []
        mover_rows: list[dict[str, Any]] = []
        if capture.status == "success":
            for platform in ("pc", "ps"):
                snapshot_rows.append({
                    "capture_id": capture.capture_id,
                    "platform": platform,
                    "current_index": snapshot.current_index[platform],
                    "momentum_percent": snapshot.momentum_percent[platform],
                    "source": snapshot.source,
                    "observed_at": capture.observed_at,
                })
                for series_type, series in (
                    ("intraday", snapshot.intraday_series[platform]),
                    ("daily", snapshot.daily_series[platform]),
                ):
                    for point_index, point in enumerate(series):
                        point_rows.append({
                            "capture_id": capture.capture_id,
                            "platform": platform,
                            "series_type": series_type,
                            "point_index": point_index,
                            "point_at": point.timestamp,
                            "value": point.value,
                            "source": point.source,
                            "observed_at": capture.observed_at,
                        })
            mover_rows = [
                {
                    "capture_id": capture.capture_id,
                    "mover_index": index,
                    "player_id": mover.player_id,
                    "player_name": mover.player_name,
                    "player_url": mover.player_url,
                    "period": mover.period,
                    "direction": mover.direction,
                    "change_percent": mover.change_percent,
                    "current_price": mover.current_price,
                    "platform": mover.platform,
                    "source": mover.source,
                    "observed_at": capture.observed_at,
                }
                for index, mover in enumerate(snapshot.top_movers)
            ]

        snapshot_count = await self._insert_many(
            MarketIndexSnapshotRecord,
            snapshot_rows,
            conflict_columns=(MarketIndexSnapshotRecord.capture_id, MarketIndexSnapshotRecord.platform),
        )
        point_count = await self._insert_many(
            MarketIndexPointRecord,
            point_rows,
            conflict_columns=(
                MarketIndexPointRecord.capture_id,
                MarketIndexPointRecord.platform,
                MarketIndexPointRecord.series_type,
                MarketIndexPointRecord.point_index,
            ),
        )
        mover_count = await self._insert_many(
            MarketIndexTopMoverRecord,
            mover_rows,
            conflict_columns=(MarketIndexTopMoverRecord.capture_id, MarketIndexTopMoverRecord.mover_index),
        )
        await self._session.commit()
        return MarketContextPersistenceResult(
            snapshot_count + point_count + mover_count,
            False,
            capture.observed_at,
        )

    async def save_parser_failure(
        self, capture: MarketContextCaptureRun
    ) -> MarketContextPersistenceResult:
        _, duplicate = await self._insert_capture(capture)
        if duplicate:
            return await self._duplicate_result(capture.capture_id, capture.observed_at)
        await self._session.commit()
        return MarketContextPersistenceResult(0, False, capture.observed_at)

    async def monitoring_status(
        self, page_type: str
    ) -> tuple[MarketContextCaptureRunRecord | None, MarketContextCaptureRunRecord | None]:
        successful = await self._session.scalar(
            select(MarketContextCaptureRunRecord)
            .where(
                MarketContextCaptureRunRecord.page_type == page_type,
                MarketContextCaptureRunRecord.status == "success",
            )
            .order_by(MarketContextCaptureRunRecord.observed_at.desc())
            .limit(1)
        )
        failed = await self._session.scalar(
            select(MarketContextCaptureRunRecord)
            .where(
                MarketContextCaptureRunRecord.page_type == page_type,
                MarketContextCaptureRunRecord.status != "success",
            )
            .order_by(MarketContextCaptureRunRecord.observed_at.desc())
            .limit(1)
        )
        return successful, failed

    async def _insert_capture(self, capture: MarketContextCaptureRun) -> tuple[bool, bool]:
        values = {
            "capture_id": capture.capture_id,
            "page_type": capture.page_type,
            "url": capture.url,
            "title": capture.title,
            "captured_at": capture.captured_at,
            "observed_at": capture.observed_at,
            "status": capture.status,
            "quality_valid": capture.quality_valid,
            "total_rows": capture.total_rows,
            "accepted_rows": capture.accepted_rows,
            "rejected_rows": capture.rejected_rows,
            "parsed_records": capture.parsed_records,
            "rejections": [item.model_dump(mode="json") for item in capture.rejections],
            "error_message": capture.error_message,
        }
        inserted_id = await self._session.scalar(
            insert(MarketContextCaptureRunRecord)
            .values(**values)
            .on_conflict_do_nothing(index_elements=[MarketContextCaptureRunRecord.capture_id])
            .returning(MarketContextCaptureRunRecord.capture_id)
        )
        if inserted_id is not None:
            return True, False
        return False, True

    async def _duplicate_result(
        self, capture_id: UUID, fallback_observed_at: datetime
    ) -> MarketContextPersistenceResult:
        record = await self._session.get(MarketContextCaptureRunRecord, capture_id)
        stored_records = await self._count_records(capture_id)
        observed_at = record.observed_at if record is not None else fallback_observed_at
        await self._session.rollback()
        return MarketContextPersistenceResult(stored_records, True, observed_at)

    async def _count_records(self, capture_id: UUID) -> int:
        total = 0
        for model in (
            PriceRangeEventRecord,
            MarketIndexSnapshotRecord,
            MarketIndexPointRecord,
            MarketIndexTopMoverRecord,
        ):
            statement = select(func.count()).select_from(model).where(model.capture_id == capture_id)
            total += int(await self._session.scalar(statement) or 0)
        return total

    async def _insert_many(
        self,
        model: type[Any],
        rows: list[dict[str, Any]],
        *,
        conflict_columns: tuple[Any, ...],
    ) -> int:
        if not rows:
            return 0
        result = await self._session.scalars(
            insert(model)
            .values(rows)
            .on_conflict_do_nothing(index_elements=list(conflict_columns))
            .returning(model.__table__.primary_key.columns.values()[0])
        )
        return len(result.all())


__all__ = ["MarketContextPersistenceResult", "MarketContextRepository"]
