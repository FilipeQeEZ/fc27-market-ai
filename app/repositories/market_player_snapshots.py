"""Persistence boundary for browser capture runs and player market snapshots."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import MarketPlayerCaptureRunRecord, MarketPlayerSnapshotRecord
from app.models.market_data import MarketPlayerCaptureRun, MarketPlayerSnapshot


@dataclass(frozen=True, slots=True)
class CapturePersistenceResult:
    inserted_records: int
    stored_records: int
    duplicate_capture: bool
    observed_at: datetime


class MarketPlayerSnapshotRepository:
    """Write capture metadata and its accepted player rows atomically."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_capture(
        self,
        capture: MarketPlayerCaptureRun,
        snapshots: tuple[MarketPlayerSnapshot, ...] = (),
    ) -> CapturePersistenceResult:
        if capture.status != "success" and snapshots:
            raise ValueError("Only quality-valid captures may persist market player rows.")
        if capture.status == "success" and capture.quality_valid is not True:
            raise ValueError("A successful capture must have a valid quality report.")

        run_values = {
            "capture_id": capture.capture_id,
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
        inserted_capture_id = await self._session.scalar(
            insert(MarketPlayerCaptureRunRecord)
            .values(**run_values)
            .on_conflict_do_nothing(index_elements=[MarketPlayerCaptureRunRecord.capture_id])
            .returning(MarketPlayerCaptureRunRecord.capture_id)
        )
        if inserted_capture_id is None:
            existing_capture = await self._session.get(MarketPlayerCaptureRunRecord, capture.capture_id)
            stored_records = await self._count_capture_records(capture.capture_id)
            effective_observed_at = (
                existing_capture.observed_at if existing_capture else capture.observed_at
            )
            await self._session.rollback()
            return CapturePersistenceResult(
                inserted_records=0,
                stored_records=stored_records,
                duplicate_capture=True,
                observed_at=effective_observed_at,
            )

        inserted_count = 0
        if snapshots:
            values = [
                {
                    "capture_id": capture.capture_id,
                    "player_id": item.player_id,
                    "player_name": item.player_name,
                    "player_url": item.player_url,
                    "platform": item.platform,
                    "current_price": item.current_price,
                    "updated_text": item.updated_text,
                    "updated_age_seconds": item.updated_age_seconds,
                    "trend_percent": item.trend_percent,
                    "ea_average": item.ea_average,
                    "difference_percent": item.difference_percent,
                    "difference_coins": item.difference_coins,
                    "ea_tax": item.ea_tax,
                    "after_tax": item.after_tax,
                    "sales_url": item.sales_url,
                    "source": item.source,
                    # The backend receipt time, not the browser clock, anchors history.
                    "observed_at": capture.observed_at,
                }
                for item in snapshots
            ]
            inserted_ids = (
                await self._session.scalars(
                    insert(MarketPlayerSnapshotRecord)
                    .values(values)
                    .on_conflict_do_nothing(
                        constraint="uq_market_player_snapshots_capture_player_platform"
                    )
                    .returning(MarketPlayerSnapshotRecord.id)
                )
            ).all()
            inserted_count = len(inserted_ids)

        await self._session.commit()
        return CapturePersistenceResult(
            inserted_records=inserted_count,
            stored_records=inserted_count,
            duplicate_capture=False,
            observed_at=capture.observed_at,
        )

    async def get_for_player(
        self,
        player_id: str,
        platform: str,
    ) -> list[MarketPlayerSnapshotRecord]:
        statement: Select[tuple[MarketPlayerSnapshotRecord]] = (
            select(MarketPlayerSnapshotRecord)
            .where(
                MarketPlayerSnapshotRecord.player_id == player_id,
                MarketPlayerSnapshotRecord.platform == platform,
            )
            .order_by(MarketPlayerSnapshotRecord.observed_at, MarketPlayerSnapshotRecord.id)
        )
        return list((await self._session.scalars(statement)).all())

    async def latest_successful_capture(self) -> MarketPlayerCaptureRunRecord | None:
        return await self._latest_capture("success")

    async def latest_failed_capture(self) -> MarketPlayerCaptureRunRecord | None:
        statement: Select[tuple[MarketPlayerCaptureRunRecord]] = (
            select(MarketPlayerCaptureRunRecord)
            .where(MarketPlayerCaptureRunRecord.status != "success")
            .order_by(MarketPlayerCaptureRunRecord.observed_at.desc())
            .limit(1)
        )
        return await self._session.scalar(statement)

    async def _latest_capture(self, status: str) -> MarketPlayerCaptureRunRecord | None:
        statement: Select[tuple[MarketPlayerCaptureRunRecord]] = (
            select(MarketPlayerCaptureRunRecord)
            .where(MarketPlayerCaptureRunRecord.status == status)
            .order_by(MarketPlayerCaptureRunRecord.observed_at.desc())
            .limit(1)
        )
        return await self._session.scalar(statement)

    async def _count_capture_records(self, capture_id: UUID) -> int:
        statement = select(func.count()).select_from(MarketPlayerSnapshotRecord).where(
            MarketPlayerSnapshotRecord.capture_id == capture_id
        )
        return int(await self._session.scalar(statement) or 0)

    async def count_records(self, capture_id: UUID) -> int:
        return await self._count_capture_records(capture_id)
