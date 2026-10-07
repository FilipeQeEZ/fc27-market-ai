"""Quality-gated persistence and monitoring for bulk player-list captures."""

from datetime import datetime
from uuid import UUID

from app.models.market_data import (
    CaptureRowRejection,
    MarketPlayerCaptureRun,
    MarketPlayerCaptureStatus,
    MarketPlayerSnapshot,
)
from app.parsers._quality import ParseReport
from app.repositories.market_player_snapshots import (
    CapturePersistenceResult,
    MarketPlayerSnapshotRepository,
)
from app.db.models import MarketPlayerCaptureRunRecord


class MarketPlayerCaptureService:
    def __init__(self, repository: MarketPlayerSnapshotRepository) -> None:
        self._repository = repository

    async def persist_report(
        self,
        *,
        capture_id: UUID,
        url: str,
        title: str | None,
        captured_at: datetime,
        observed_at: datetime,
        report: ParseReport[MarketPlayerSnapshot],
    ) -> CapturePersistenceResult:
        quality = report.quality
        capture = MarketPlayerCaptureRun(
            capture_id=capture_id,
            url=url,
            title=title,
            captured_at=captured_at,
            observed_at=observed_at,
            status="success" if quality.is_valid else "invalid_quality",
            quality_valid=quality.is_valid,
            total_rows=quality.total_rows,
            accepted_rows=quality.accepted_rows,
            rejected_rows=quality.rejected_rows,
            parsed_records=len(report.records),
            rejections=tuple(
                CaptureRowRejection(row_number=item.row_number, reason=item.reason)
                for item in quality.rejections
            ),
        )
        # Invalid quality is retained only as capture telemetry, never as market rows.
        snapshots = report.records if quality.is_valid else ()
        return await self._repository.save_capture(capture, snapshots)

    async def persist_parser_failure(
        self,
        *,
        capture_id: UUID,
        url: str,
        title: str | None,
        captured_at: datetime,
        observed_at: datetime,
        error_message: str,
    ) -> CapturePersistenceResult:
        capture = MarketPlayerCaptureRun(
            capture_id=capture_id,
            url=url,
            title=title,
            captured_at=captured_at,
            observed_at=observed_at,
            status="parser_error",
            error_message=error_message,
        )
        return await self._repository.save_capture(capture)

    async def monitoring_status(self) -> tuple[MarketPlayerCaptureStatus | None, MarketPlayerCaptureStatus | None]:
        successful = await self._repository.latest_successful_capture()
        failed = await self._repository.latest_failed_capture()
        return (
            await self._as_status(successful) if successful else None,
            await self._as_status(failed) if failed else None,
        )

    async def _as_status(self, record: MarketPlayerCaptureRunRecord) -> MarketPlayerCaptureStatus:
        stored_records = await self._repository.count_records(record.capture_id)
        return MarketPlayerCaptureStatus(
            capture_id=record.capture_id,
            captured_at=record.captured_at,
            observed_at=record.observed_at,
            status=record.status,
            quality_valid=record.quality_valid,
            accepted_rows=record.accepted_rows,
            rejected_rows=record.rejected_rows,
            parsed_records=record.parsed_records,
            stored_records=stored_records,
            error_message=record.error_message,
        )
