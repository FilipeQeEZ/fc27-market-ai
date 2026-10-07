"""Quality-gated ingestion for FUTBIN price-range and market-index pages."""

from datetime import datetime
from uuid import UUID

from app.models.market_context import (
    MarketContextCaptureRun,
    MarketContextPage,
    MarketContextRejection,
)
from app.models.market_data import MarketIndexSnapshot, PriceRangeEvent
from app.parsers._quality import ParseReport
from app.repositories.market_context import (
    MarketContextPersistenceResult,
    MarketContextRepository,
)


class MarketContextCaptureService:
    def __init__(self, repository: MarketContextRepository) -> None:
        self._repository = repository

    async def persist_price_ranges(
        self,
        *,
        capture_id: UUID,
        url: str,
        title: str | None,
        captured_at: datetime,
        observed_at: datetime,
        report: ParseReport[PriceRangeEvent],
    ) -> MarketContextPersistenceResult:
        capture = self._capture_run(
            page_type="priceranges",
            capture_id=capture_id,
            url=url,
            title=title,
            captured_at=captured_at,
            observed_at=observed_at,
            report=report,
        )
        events = report.records if report.quality.is_valid else ()
        return await self._repository.save_price_ranges(capture, events)

    async def persist_market_index(
        self,
        *,
        capture_id: UUID,
        url: str,
        title: str | None,
        captured_at: datetime,
        observed_at: datetime,
        report: ParseReport[MarketIndexSnapshot],
    ) -> MarketContextPersistenceResult:
        capture = self._capture_run(
            page_type="market",
            capture_id=capture_id,
            url=url,
            title=title,
            captured_at=captured_at,
            observed_at=observed_at,
            report=report,
        )
        snapshot = report.records[0]
        return await self._repository.save_market_index(capture, snapshot)

    async def persist_parser_failure(
        self,
        *,
        capture_id: UUID,
        page_type: MarketContextPage,
        url: str,
        title: str | None,
        captured_at: datetime,
        observed_at: datetime,
        error_message: str,
    ) -> MarketContextPersistenceResult:
        capture = MarketContextCaptureRun(
            capture_id=capture_id,
            page_type=page_type,
            url=url,
            title=title,
            captured_at=captured_at,
            observed_at=observed_at,
            status="parser_error",
            error_message=error_message,
        )
        return await self._repository.save_parser_failure(capture)

    @staticmethod
    def _capture_run(
        *,
        page_type: MarketContextPage,
        capture_id: UUID,
        url: str,
        title: str | None,
        captured_at: datetime,
        observed_at: datetime,
        report: ParseReport[object],
    ) -> MarketContextCaptureRun:
        quality = report.quality
        return MarketContextCaptureRun(
            capture_id=capture_id,
            page_type=page_type,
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
                MarketContextRejection(row_number=item.row_number, reason=item.reason)
                for item in quality.rejections
            ),
        )


__all__ = ["MarketContextCaptureService"]
