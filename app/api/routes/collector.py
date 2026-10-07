"""Local browser collector endpoints. These endpoints never fetch source pages."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.models.market_context import MarketContextPage
from app.models.market_data import MarketPlayerCaptureStatus
from app.parsers._futbin_values import FutbinHtmlParseError
from app.parsers.futbin_market_index import parse_market_index
from app.parsers.futbin_market_player_list import parse_market_player_list
from app.parsers.futbin_price_ranges import parse_price_ranges
from app.repositories.market_context import MarketContextRepository
from app.repositories.market_player_snapshots import MarketPlayerSnapshotRepository
from app.schemas.collector import MarketContextCaptureRequest, MarketContextCaptureResponse
from app.services.market_context_capture import MarketContextCaptureService
from app.services.market_player_capture import MarketPlayerCaptureService
from app.schemas.collector import (
    CaptureStatusItemResponse,
    CollectorMonitoringResponse,
    CollectorRunStatusResponse,
    CollectorSourceMonitoringResponse,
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


def get_market_context_capture_service(
    session: AsyncSession = Depends(get_db_session),
) -> MarketContextCaptureService:
    return MarketContextCaptureService(MarketContextRepository(session))


def get_market_context_repository(
    session: AsyncSession = Depends(get_db_session),
) -> MarketContextRepository:
    return MarketContextRepository(session)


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


@router.get("/monitoring/status", response_model=CollectorMonitoringResponse)
async def collector_monitoring_status(
    player_service: MarketPlayerCaptureService = Depends(get_market_player_capture_service),
    context_repository: MarketContextRepository = Depends(get_market_context_repository),
) -> CollectorMonitoringResponse:
    player_success, player_failed = await player_service.monitoring_status()
    ranges_success, ranges_failed = await context_repository.monitoring_status("priceranges")
    market_success, market_failed = await context_repository.monitoring_status("market")

    def as_run(item):
        if item is None:
            return None
        return CollectorRunStatusResponse(
            capture_id=item.capture_id,
            captured_at=item.captured_at,
            observed_at=item.observed_at,
            status=item.status,
            quality_valid=item.quality_valid,
            accepted_rows=item.accepted_rows,
            rejected_rows=item.rejected_rows,
            parsed_records=item.parsed_records,
            error_message=item.error_message,
        )

    return CollectorMonitoringResponse(sources={
        "market-player-list": CollectorSourceMonitoringResponse(
            last_successful_capture=as_run(player_success),
            last_failed_capture=as_run(player_failed),
        ),
        "priceranges": CollectorSourceMonitoringResponse(
            last_successful_capture=as_run(ranges_success),
            last_failed_capture=as_run(ranges_failed),
        ),
        "market": CollectorSourceMonitoringResponse(
            last_successful_capture=as_run(market_success),
            last_failed_capture=as_run(market_failed),
        ),
    })


@router.post("/priceranges", response_model=MarketContextCaptureResponse)
async def capture_price_ranges(
    payload: MarketContextCaptureRequest,
    service: MarketContextCaptureService = Depends(get_market_context_capture_service),
) -> MarketContextCaptureResponse:
    return await _capture_market_context(payload, expected_page_type="priceranges", service=service)


@router.post("/market", response_model=MarketContextCaptureResponse)
async def capture_market_index(
    payload: MarketContextCaptureRequest,
    service: MarketContextCaptureService = Depends(get_market_context_capture_service),
) -> MarketContextCaptureResponse:
    return await _capture_market_context(payload, expected_page_type="market", service=service)


async def _capture_market_context(
    payload: MarketContextCaptureRequest,
    *,
    expected_page_type: MarketContextPage,
    service: MarketContextCaptureService,
) -> MarketContextCaptureResponse:
    if payload.page_type != expected_page_type:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "page_type_mismatch",
                "message": f"This endpoint accepts page_type={expected_page_type!r} only",
            },
        )
    expected_path = f"/27/{expected_page_type}"
    if not _is_supported_context_url(payload.url, expected_path):
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_page",
                "message": f"Only https://www.futbin.com{expected_path} is supported",
            },
        )
    _validate_capture_time(payload.captured_at)
    observed_at = datetime.now(timezone.utc)

    try:
        if expected_page_type == "priceranges":
            report = parse_price_ranges(payload.html, observed_at=observed_at)
            result = await service.persist_price_ranges(
                capture_id=payload.capture_id,
                url=payload.url,
                title=payload.title,
                captured_at=payload.captured_at,
                observed_at=observed_at,
                report=report,
            )
        else:
            report = parse_market_index(payload.html, observed_at=observed_at)
            result = await service.persist_market_index(
                capture_id=payload.capture_id,
                url=payload.url,
                title=payload.title,
                captured_at=payload.captured_at,
                observed_at=observed_at,
                report=report,
            )
    except FutbinHtmlParseError as error:
        await service.persist_parser_failure(
            capture_id=payload.capture_id,
            page_type=expected_page_type,
            url=payload.url,
            title=payload.title,
            captured_at=payload.captured_at,
            observed_at=observed_at,
            error_message=str(error),
        )
        raise HTTPException(
            status_code=422,
            detail={"code": "parser_error", "message": str(error)},
        ) from error

    quality = report.quality
    return MarketContextCaptureResponse(
        page_type=expected_page_type,
        url=payload.url,
        captured_at=payload.captured_at,
        title=payload.title,
        parser_status="success" if quality.is_valid else "invalid_quality",
        quality=ParseQualityResponse(
            is_valid=quality.is_valid,
            total_rows=quality.total_rows,
            accepted_rows=quality.accepted_rows,
            rejected_rows=quality.rejected_rows,
            rejections=[
                RejectedRowResponse(row_number=item.row_number, reason=item.reason)
                for item in quality.rejections
            ],
        ),
        success=quality.is_valid,
        capture_id=payload.capture_id,
        observed_at=result.observed_at,
        parsed_records=len(report.records),
        accepted=quality.accepted_rows,
        rejected=quality.rejected_rows,
        persisted=quality.is_valid and result.stored_records > 0,
        persistence_status=(
            "skipped_invalid_quality" if not quality.is_valid
            else "duplicate_capture" if result.duplicate_capture
            else "persisted"
        ),
        stored_records=result.stored_records,
    )


def _is_supported_context_url(value: str, expected_path: str) -> bool:
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme == "https"
            and parsed.hostname is not None
            and parsed.hostname.casefold() == "www.futbin.com"
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {expected_path, expected_path + "/"}
            and not parsed.fragment
        )
    except ValueError:
        return False


def _status_item(status: MarketPlayerCaptureStatus) -> CaptureStatusItemResponse:
    return CaptureStatusItemResponse(**status.model_dump())
