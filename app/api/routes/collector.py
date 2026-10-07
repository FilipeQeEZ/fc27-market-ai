"""Local browser collector endpoints. These endpoints never fetch source pages."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.market_data import MarketPlayerCaptureStatus
from app.parsers._futbin_values import FutbinHtmlParseError
from app.parsers.futbin_market_player_list import parse_market_player_list
from app.repositories.market_player_snapshots import MarketPlayerSnapshotRepository
from app.services.market_player_capture import MarketPlayerCaptureService
from app.schemas.collector import (
    CaptureStatusItemResponse,
    MarketPlayerCaptureStatusResponse,
    MarketPlayerListCaptureRequest,
    MarketPlayerListCaptureResponse,
    ParseQualityResponse,
    RejectedRowResponse,
)


router = APIRouter(prefix="/api/collector/futbin", tags=["collector"])
MAX_CAPTURE_AGE = timedelta(hours=24)
MAX_FUTURE_SKEW = timedelta(minutes=5)


def get_market_player_capture_service(
    session: AsyncSession = Depends(get_db_session),
) -> MarketPlayerCaptureService:
    return MarketPlayerCaptureService(MarketPlayerSnapshotRepository(session))


def _is_supported_market_player_list_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.hostname.casefold() == "www.futbin.com"
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {"/27/market-player-list", "/27/market-player-list/"}
            and not parsed.fragment
        )
    except ValueError:
        return False


def _validate_capture_time(captured_at: datetime) -> None:
    now = datetime.now(timezone.utc)
    captured_utc = captured_at.astimezone(timezone.utc)
    if captured_utc < now - MAX_CAPTURE_AGE or captured_utc > now + MAX_FUTURE_SKEW:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_capture_timestamp",
                "message": "captured_at must be within the last 24 hours and no more than 5 minutes in the future",
            },
        )


@router.post(
    "/market-player-list",
    response_model=MarketPlayerListCaptureResponse,
)
async def capture_market_player_list(
    payload: MarketPlayerListCaptureRequest,
    service: MarketPlayerCaptureService = Depends(get_market_player_capture_service),
) -> MarketPlayerListCaptureResponse:
    """Parse HTML captured from the user's currently open FUTBIN page."""
    if not _is_supported_market_player_list_url(payload.url):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_page",
                "message": "Only https://www.futbin.com/27/market-player-list is supported",
            },
        )
    _validate_capture_time(payload.captured_at)
    received_at = datetime.now(timezone.utc)
    capture_id = payload.capture_id or uuid4()

    try:
        report = parse_market_player_list(payload.html, observed_at=received_at)
    except FutbinHtmlParseError as error:
        message = str(error)
        is_wrong_page = "market-player-list main element" in message or "market-player-list tables" in message
        await service.persist_parser_failure(
            capture_id=capture_id,
            url=payload.url,
            title=payload.title,
            captured_at=payload.captured_at,
            observed_at=received_at,
            error_message=message,
        )
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_page" if is_wrong_page else "parser_error",
                "message": message,
            },
        ) from error

    result = await service.persist_report(
        capture_id=capture_id,
        url=payload.url,
        title=payload.title,
        captured_at=payload.captured_at,
        observed_at=received_at,
        report=report,
    )
    quality_valid = report.quality.is_valid
    return MarketPlayerListCaptureResponse(
        url=payload.url,
        captured_at=payload.captured_at,
        title=payload.title,
        parser_status="success" if quality_valid else "invalid_quality",
        quality=ParseQualityResponse(
            is_valid=report.quality.is_valid,
            total_rows=report.quality.total_rows,
            accepted_rows=report.quality.accepted_rows,
            rejected_rows=report.quality.rejected_rows,
            rejections=[
                RejectedRowResponse(row_number=item.row_number, reason=item.reason)
                for item in report.quality.rejections
            ],
        ),
        records=[item.model_copy(update={"observed_at": result.observed_at}) for item in report.records],
        success=quality_valid,
        capture_id=capture_id,
        observed_at=result.observed_at,
        accepted=len(report.records),
        rejected=report.quality.rejected_rows,
        persisted=quality_valid and result.stored_records > 0,
        persistence_status=(
            "skipped_invalid_quality" if not quality_valid
            else "duplicate_capture" if result.duplicate_capture
            else "persisted"
        ),
        stored_records=result.stored_records,
    )


@router.get("/market-player-list/status", response_model=MarketPlayerCaptureStatusResponse)
async def market_player_capture_status(
    service: MarketPlayerCaptureService = Depends(get_market_player_capture_service),
) -> MarketPlayerCaptureStatusResponse:
    successful, failed = await service.monitoring_status()
    return MarketPlayerCaptureStatusResponse(
        last_successful_capture=_status_item(successful) if successful else None,
        last_failed_capture=_status_item(failed) if failed else None,
    )


def _status_item(status: MarketPlayerCaptureStatus) -> CaptureStatusItemResponse:
    return CaptureStatusItemResponse(**status.model_dump())
