"""Bounded read-only M4.2 replay and calibration endpoints."""

from dataclasses import asdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.backtesting.models import BacktestConfiguration
from app.backtesting.repository import BacktestRepository
from app.features.signals import Action, Risk, SignalType
from app.schemas.backtesting import (
    BacktestConfigurationResponse,
    BacktestSignalListResponse,
    BacktestSummaryResponse,
)
from app.services.backtesting import BacktestService
from app.db.session import get_db_session


router = APIRouter(prefix="/api/backtest", tags=["backtesting"])
HORIZONS = (5, 15, 30, 60, 180, 360, 720, 1440)


def get_backtest_service(session: AsyncSession = Depends(get_db_session)) -> BacktestService:
    return BacktestService(BacktestRepository(session))


async def _run(
    service: BacktestService,
    *,
    start: datetime,
    end: datetime,
    signal_type: SignalType | None,
    player_id: str | None,
    platform: Literal["pc", "ps"] | None,
    action: Action | None,
    risk: Risk | None,
    minimum_score: int,
    minimum_confidence: int,
    horizon_minutes: int | None,
    candidate_minimum_score: int | None,
    candidate_minimum_confidence: int | None,
    limit: int,
    tax_rate: float,
    slippage_rate: float,
    execution_delay_seconds: int,
    train_fraction: float,
):
    try:
        return await service.run(
            start=start, end=end, signal_type=signal_type, player_id=player_id,
            platform=platform, action=action, risk=risk, minimum_score=minimum_score,
            minimum_confidence=minimum_confidence, horizon_minutes=horizon_minutes,
            candidate_minimum_score=candidate_minimum_score,
            candidate_minimum_confidence=candidate_minimum_confidence, limit=limit,
            configuration=BacktestConfiguration(
                transaction_tax_rate=tax_rate, slippage_rate=slippage_rate,
                execution_delay_seconds=execution_delay_seconds,
                train_fraction=train_fraction, max_decision_points=limit,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _signal_list_response(run, *, horizon_minutes: int | None):
    signals = []
    for item in run.signals:
        payload = asdict(item)
        payload["signal"] = asdict(item.signal)
        if horizon_minutes is not None:
            payload["outcomes"] = [row for row in payload["outcomes"]
                                   if row["horizon_minutes"] == horizon_minutes]
        signals.append(payload)
    summary = run.summary
    return BacktestSignalListResponse(
        start=summary.start, end=summary.end, status=summary.status,
        decision_points=summary.decision_points, total_count=len(signals),
        limit=run.limit, truncated=run.truncated,
        configuration=BacktestConfigurationResponse.model_validate(asdict(run.configuration)),
        signals=signals, limitations=list(summary.limitations),
    )


def _query_parameters():
    """Marker for route-level parameter documentation; values live on handlers."""


@router.get("/signals", response_model=BacktestSignalListResponse)
async def list_backtest_signals(
    start: AwareDatetime,
    end: AwareDatetime,
    signal_type: SignalType | None = None,
    player_id: str | None = Query(default=None, min_length=1, max_length=100),
    platform: Literal["pc", "ps"] | None = None,
    action: Action | None = None,
    risk: Risk | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    minimum_confidence: int = Query(default=0, ge=0, le=100),
    horizon_minutes: int | None = Query(default=None, description="5, 15, 30, 60, 180, 360, 720, or 1440"),
    limit: int = Query(default=50, ge=1, le=100),
    tax_rate: float = Query(default=0.05, ge=0, lt=1),
    slippage_rate: float = Query(default=0, ge=0, lt=1),
    execution_delay_seconds: int = Query(default=0, ge=0, le=86400),
    service: BacktestService = Depends(get_backtest_service),
) -> BacktestSignalListResponse:
    if horizon_minutes is not None and horizon_minutes not in HORIZONS:
        raise HTTPException(status_code=422, detail=f"horizon_minutes must be one of {HORIZONS}")
    run = await _run(
        service, start=start, end=end, signal_type=signal_type, player_id=player_id,
        platform=platform, action=action, risk=risk, minimum_score=minimum_score,
        minimum_confidence=minimum_confidence, horizon_minutes=horizon_minutes,
        candidate_minimum_score=None, candidate_minimum_confidence=None, limit=limit,
        tax_rate=tax_rate, slippage_rate=slippage_rate,
        execution_delay_seconds=execution_delay_seconds, train_fraction=0.7,
    )
    return _signal_list_response(run, horizon_minutes=horizon_minutes)


@router.get("/summary", response_model=BacktestSummaryResponse)
async def get_backtest_summary(
    start: AwareDatetime,
    end: AwareDatetime,
    signal_type: SignalType | None = None,
    player_id: str | None = Query(default=None, min_length=1, max_length=100),
    platform: Literal["pc", "ps"] | None = None,
    action: Action | None = None,
    risk: Risk | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    minimum_confidence: int = Query(default=0, ge=0, le=100),
    horizon_minutes: int = Query(default=60, description="5, 15, 30, 60, 180, 360, 720, or 1440"),
    candidate_minimum_score: int | None = Query(default=None, ge=0, le=100),
    candidate_minimum_confidence: int | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=50, ge=1, le=100),
    tax_rate: float = Query(default=0.05, ge=0, lt=1),
    slippage_rate: float = Query(default=0, ge=0, lt=1),
    execution_delay_seconds: int = Query(default=0, ge=0, le=86400),
    train_fraction: float = Query(default=0.7, gt=0, lt=1),
    service: BacktestService = Depends(get_backtest_service),
) -> BacktestSummaryResponse:
    if horizon_minutes not in HORIZONS:
        raise HTTPException(status_code=422, detail=f"horizon_minutes must be one of {HORIZONS}")
    run = await _run(
        service, start=start, end=end, signal_type=signal_type, player_id=player_id,
        platform=platform, action=action, risk=risk, minimum_score=minimum_score,
        minimum_confidence=minimum_confidence, horizon_minutes=horizon_minutes,
        candidate_minimum_score=candidate_minimum_score,
        candidate_minimum_confidence=candidate_minimum_confidence, limit=limit,
        tax_rate=tax_rate, slippage_rate=slippage_rate,
        execution_delay_seconds=execution_delay_seconds, train_fraction=train_fraction,
    )
    return BacktestSummaryResponse.model_validate(asdict(run.summary))


@router.get("/signals/{signal_type}", response_model=BacktestSignalListResponse)
async def list_backtest_signal_type(
    signal_type: SignalType,
    start: AwareDatetime,
    end: AwareDatetime,
    player_id: str | None = Query(default=None, min_length=1, max_length=100),
    platform: Literal["pc", "ps"] | None = None,
    action: Action | None = None,
    risk: Risk | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    minimum_confidence: int = Query(default=0, ge=0, le=100),
    horizon_minutes: int | None = Query(default=None, description="5, 15, 30, 60, 180, 360, 720, or 1440"),
    limit: int = Query(default=50, ge=1, le=100),
    tax_rate: float = Query(default=0.05, ge=0, lt=1),
    slippage_rate: float = Query(default=0, ge=0, lt=1),
    execution_delay_seconds: int = Query(default=0, ge=0, le=86400),
    service: BacktestService = Depends(get_backtest_service),
) -> BacktestSignalListResponse:
    if horizon_minutes is not None and horizon_minutes not in HORIZONS:
        raise HTTPException(status_code=422, detail=f"horizon_minutes must be one of {HORIZONS}")
    run = await _run(
        service, start=start, end=end, signal_type=signal_type, player_id=player_id,
        platform=platform, action=action, risk=risk, minimum_score=minimum_score,
        minimum_confidence=minimum_confidence, horizon_minutes=horizon_minutes,
        candidate_minimum_score=None, candidate_minimum_confidence=None, limit=limit,
        tax_rate=tax_rate, slippage_rate=slippage_rate,
        execution_delay_seconds=execution_delay_seconds, train_fraction=0.7,
    )
    return _signal_list_response(run, horizon_minutes=horizon_minutes)


__all__ = ["router"]
