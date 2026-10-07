"""Local browser collector endpoints. These endpoints never fetch source pages."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException

from app.parsers._futbin_values import FutbinHtmlParseError
from app.parsers.futbin_market_player_list import parse_market_player_list
from app.schemas.collector import (
    MarketPlayerListCaptureRequest,
    MarketPlayerListCaptureResponse,
    ParseQualityResponse,
    RejectedRowResponse,
)


router = APIRouter(prefix="/api/collector/futbin", tags=["collector"])
MAX_CAPTURE_AGE = timedelta(hours=24)
MAX_FUTURE_SKEW = timedelta(minutes=5)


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
def capture_market_player_list(
    payload: MarketPlayerListCaptureRequest,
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

    try:
        report = parse_market_player_list(payload.html, observed_at=payload.captured_at)
    except FutbinHtmlParseError as error:
        message = str(error)
        is_wrong_page = "market-player-list main element" in message or "market-player-list tables" in message
        raise HTTPException(
            status_code=422,
            detail={
                "code": "invalid_page" if is_wrong_page else "parser_error",
                "message": message,
            },
        ) from error

    return MarketPlayerListCaptureResponse(
        url=payload.url,
        captured_at=payload.captured_at,
        title=payload.title,
        parser_status="success" if report.quality.is_valid else "invalid_quality",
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
        records=list(report.records),
    )
