"""Explicit APIs for controlled historical graph collection from the browser extension."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import HistoricalPlayerPricePointRecord
from app.db.session import get_db_session
from app.repositories.historical_player_prices import HistoricalPlayerPriceRepository
from app.schemas.historical_backfill import (
    HistoricalBackfillCaptureRequest,
    HistoricalBackfillCaptureResponse,
    HistoricalBackfillFailureRequest,
    HistoricalBackfillNextResponse,
    HistoricalBackfillRunResponse,
)
from app.services.historical_backfill import (
    HistoricalBackfillError,
    HistoricalBackfillService,
    summarize_card_points,
)
from app.parsers.futbin_player_history import (
    FutbinHistoricalParseError,
    parse_futbin_player_history,
)


router = APIRouter(prefix="/api/historical-backfill", tags=["historical-backfill"])


def _rejection_counts(result) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in result.rejections:
        reason = f"{item.platform}/{item.graph_range}: {item.reason}"
        counts[reason] = counts.get(reason, 0) + 1
    return counts


def _run_response(run) -> HistoricalBackfillRunResponse:
    return HistoricalBackfillRunResponse(
        run_id=run.run_id, status=run.status, selected_ids=run.selected_ids,
        cards=run.cards, started_at=run.started_at, completed_at=run.completed_at,
        total_duration_ms=run.total_duration_ms, report=run.report,
    )


def _service(session: AsyncSession = Depends(get_db_session)) -> HistoricalBackfillService:
    return HistoricalBackfillService(session)


@router.post("/runs", response_model=HistoricalBackfillRunResponse)
async def create_backfill_run(service: HistoricalBackfillService = Depends(_service)):
    try:
        run = await service.create_run()
    except HistoricalBackfillError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _run_response(run)


@router.get("/runs/{run_id}", response_model=HistoricalBackfillRunResponse)
async def get_backfill_run(run_id: UUID, service: HistoricalBackfillService = Depends(_service)):
    try:
        return _run_response(await service.get_run(run_id))
    except HistoricalBackfillError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/runs/{run_id}/stop", response_model=HistoricalBackfillRunResponse)
async def stop_backfill_run(run_id: UUID, service: HistoricalBackfillService = Depends(_service)):
    try:
        return _run_response(await service.stop(run_id))
    except HistoricalBackfillError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.get("/runs/{run_id}/next", response_model=HistoricalBackfillNextResponse)
async def get_next_backfill_card(run_id: UUID, service: HistoricalBackfillService = Depends(_service)):
    try:
        run, card = await service.next_card(run_id)
    except HistoricalBackfillError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return HistoricalBackfillNextResponse(run=_run_response(run), next_card=card)


@router.post("/runs/{run_id}/cards/{player_id}/capture", response_model=HistoricalBackfillCaptureResponse)
async def capture_historical_player_page(
    run_id: UUID,
    player_id: str,
    payload: HistoricalBackfillCaptureRequest,
    session: AsyncSession = Depends(get_db_session),
):
    service = HistoricalBackfillService(session)
    try:
        run = await service.get_run(run_id)
    except HistoricalBackfillError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    card = next((item for item in run.cards if item["player_id"] == player_id), None)
    if card is None:
        raise HTTPException(status_code=404, detail="Player is not part of this run")
    if card["url"] != payload.url:
        raise HTTPException(status_code=422, detail="URL does not match the selected player page")
    try:
        parsed_url = urlsplit(payload.url)
        page_port = parsed_url.port
    except ValueError as error:
        raise HTTPException(status_code=422, detail="Invalid selected FUTBIN player URL") from error
    selected_url = urlsplit(card["url"])
    same_page_path = parsed_url.path.rstrip("/") == selected_url.path.rstrip("/")
    if (
        parsed_url.scheme != "https" or parsed_url.hostname != "www.futbin.com"
        or page_port not in (None, 443) or parsed_url.username or parsed_url.password
        or parsed_url.query or parsed_url.fragment or not same_page_path
        or not parsed_url.path.startswith(f"/27/player/{player_id}/")
    ):
        raise HTTPException(status_code=422, detail="Only the selected FUTBIN FC27 player URL is allowed")
    if run.status != "running":
        if card["status"] == "success":
            return HistoricalBackfillCaptureResponse(
                run_id=run_id, player_id=player_id, status="success",
                accepted_points=card.get("accepted_points", 0),
                rejected_points=card.get("rejected_points", 0),
                duplicate_points=card.get("duplicate_points", 0),
                pc_points=card.get("pc_points", 0), ps_points=card.get("ps_points", 0),
                data_quality=card.get("platforms", {}),
            )
        raise HTTPException(status_code=409, detail="Backfill run is no longer active")

    captured_at = payload.captured_at.astimezone(timezone.utc)
    now = datetime.now(timezone.utc)
    if captured_at < now - timedelta(hours=24) or captured_at > now + timedelta(minutes=5):
        raise HTTPException(status_code=422, detail="captured_at is outside the accepted time range")
    started = datetime.now(timezone.utc)
    try:
        result = parse_futbin_player_history(
            payload.html, captured_at=captured_at, expected_player_id=player_id,
        )
    except FutbinHistoricalParseError as error:
        detail = str(error)
        await service.record_card(run, player_id, {
            "status": "failed", "error_code": "parser_error", "error_reason": detail,
            "duration_ms": payload.duration_ms or int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
            "retries": payload.retry_count,
        })
        return HistoricalBackfillCaptureResponse(run_id=run_id, player_id=player_id, status="failed")

    if not result.quality.is_valid:
        await service.record_card(run, player_id, {
            "status": "failed", "error_code": "invalid_quality", "error_reason": "Historical graph acceptance fell below 50%",
            "duration_ms": payload.duration_ms or int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
            "retries": payload.retry_count,
            "accepted_points": result.quality.accepted_rows,
            "rejected_points": result.quality.rejected_rows,
            "rejection_reason_counts": _rejection_counts(result),
        })
        return HistoricalBackfillCaptureResponse(
            run_id=run_id, player_id=player_id, status="failed",
            accepted_points=result.quality.accepted_rows,
            rejected_points=result.quality.rejected_rows,
        )

    persisted = await HistoricalPlayerPriceRepository(session).save_parse_result(result)
    points = list((await session.scalars(select(HistoricalPlayerPricePointRecord).where(
        HistoricalPlayerPricePointRecord.player_id == player_id,
        HistoricalPlayerPricePointRecord.source == "futbin_player_page",
    ))).all())
    platforms = summarize_card_points(points)
    rejection_reasons = [item.reason for item in result.rejections]
    zero_rejects = sum("greater than zero" in reason for reason in rejection_reasons)
    duplicate_points = sum("duplicate point" in reason for reason in rejection_reasons) + persisted.duplicate_records
    other_rejects = len(rejection_reasons) - sum("duplicate point" in reason for reason in rejection_reasons) - zero_rejects
    rejection_reason_counts = _rejection_counts(result)
    pc_points = sum(1 for item in result.observations if item.platform == "pc")
    ps_points = sum(1 for item in result.observations if item.platform == "ps")
    platform_dates = [
        datetime.fromisoformat(point["oldest_at"])
        for point in platforms.values() if point["oldest_at"]
    ] + [
        datetime.fromisoformat(point["newest_at"])
        for point in platforms.values() if point["newest_at"]
    ]
    span = (max(platform_dates) - min(platform_dates)).total_seconds() if len(platform_dates) > 1 else 0
    card_result = {
        "status": "success", "duration_ms": payload.duration_ms or int((datetime.now(timezone.utc) - started).total_seconds() * 1000),
        "retries": payload.retry_count, "accepted_points": result.quality.accepted_rows,
        "rejected_points": result.quality.rejected_rows, "zero_price_rejections": zero_rejects,
        "other_rejections": other_rejects, "duplicate_points": duplicate_points,
        "rejection_reason_counts": rejection_reason_counts,
        "pc_points": pc_points, "ps_points": ps_points,
        "hourly_points": sum(1 for item in result.observations if item.graph_range == "14_days"),
        "daily_points": sum(1 for item in result.observations if item.graph_range == "daily"),
        "historical_span_seconds": span, "platforms": platforms,
        "quality_valid": result.quality.is_valid,
    }
    await service.record_card(run, player_id, card_result)
    return HistoricalBackfillCaptureResponse(
        run_id=run_id, player_id=player_id, status="success",
        accepted_points=result.quality.accepted_rows, rejected_points=result.quality.rejected_rows,
        duplicate_points=duplicate_points, pc_points=pc_points, ps_points=ps_points,
        data_quality=platforms,
    )


@router.post("/runs/{run_id}/cards/{player_id}/failure", response_model=HistoricalBackfillCaptureResponse)
async def record_backfill_failure(
    run_id: UUID,
    player_id: str,
    payload: HistoricalBackfillFailureRequest,
    service: HistoricalBackfillService = Depends(_service),
):
    try:
        run = await service.get_run(run_id)
        card = next((item for item in run.cards if item["player_id"] == player_id), None)
        if card is None:
            raise HistoricalBackfillError("Player is not part of this run")
        await service.record_card(run, player_id, {
            "status": "failed", "error_code": payload.error_code,
            "error_reason": payload.error_reason, "duration_ms": payload.duration_ms,
            "retries": payload.retry_count,
        })
        card = next(item for item in run.cards if item["player_id"] == player_id)
    except HistoricalBackfillError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return HistoricalBackfillCaptureResponse(
        run_id=run_id, player_id=player_id,
        status="success" if card["status"] == "success" else "failed",
        accepted_points=card.get("accepted_points", 0),
        rejected_points=card.get("rejected_points", 0),
        duplicate_points=card.get("duplicate_points", 0),
        pc_points=card.get("pc_points", 0), ps_points=card.get("ps_points", 0),
        data_quality=card.get("platforms", {}),
    )
