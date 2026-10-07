"""Read-only M4.1 deterministic signal endpoints."""

from dataclasses import asdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.features.signals import Action, Risk, SignalType
from app.repositories.market_features import MarketFeatureRepository
from app.schemas.signals import SignalAnalysisResponse, SignalListResponse, TradingSignalResponse
from app.services.signals import SignalService


router = APIRouter(tags=["signals"])


def get_signal_service(session: AsyncSession = Depends(get_db_session)) -> SignalService:
    return SignalService(MarketFeatureRepository(session))


def _validate_as_of(value: datetime | None) -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise HTTPException(status_code=422, detail="as_of must include a timezone")
    return value


def _filter(signals, *, minimum_score, signal_type, action, risk, platform):
    return tuple(item for item in signals
                 if item.score >= minimum_score
                 and (signal_type is None or item.signal_type == signal_type)
                 and (action is None or item.action == action)
                 and (risk is None or item.risk == risk)
                 and (platform is None or item.platform == platform))


def _analysis_response(result, *, minimum_score, signal_type, action, risk, platform):
    selected = _filter(result.signals, minimum_score=minimum_score, signal_type=signal_type,
                       action=action, risk=risk, platform=platform)
    payload = asdict(result)
    payload["signals"] = [asdict(item) for item in selected]
    return SignalAnalysisResponse.model_validate(payload)


@router.get("/api/signals/players/{player_id}/{platform}", response_model=SignalAnalysisResponse)
async def get_player_signals(
    player_id: str,
    platform: Literal["pc", "ps"],
    as_of: AwareDatetime | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    signal_type: SignalType | None = None,
    action: Action | None = None,
    risk: Risk | None = None,
    service: SignalService = Depends(get_signal_service),
) -> SignalAnalysisResponse:
    result = await service.player_signals(player_id, platform, as_of=_validate_as_of(as_of))
    return _analysis_response(result, minimum_score=minimum_score, signal_type=signal_type,
                              action=action, risk=risk, platform=None)


@router.get("/api/signals/market", response_model=SignalAnalysisResponse)
async def get_market_signals(
    as_of: AwareDatetime | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    signal_type: SignalType | None = None,
    action: Action | None = None,
    risk: Risk | None = None,
    platform: Literal["pc", "ps"] | None = None,
    service: SignalService = Depends(get_signal_service),
) -> SignalAnalysisResponse:
    result = await service.market_signals(as_of=_validate_as_of(as_of))
    return _analysis_response(result, minimum_score=minimum_score, signal_type=signal_type,
                              action=action, risk=risk, platform=platform)


@router.get("/api/signals", response_model=SignalListResponse)
async def get_signals(
    as_of: AwareDatetime | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    signal_type: SignalType | None = None,
    action: Action | None = None,
    risk: Risk | None = None,
    platform: Literal["pc", "ps"] | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    service: SignalService = Depends(get_signal_service),
) -> SignalListResponse:
    result = await service.all_signals(as_of=_validate_as_of(as_of))
    selected = _filter(result.signals, minimum_score=minimum_score, signal_type=signal_type,
                       action=action, risk=risk, platform=platform)
    return SignalListResponse(
        as_of=result.as_of, status=result.status, input_coverage=result.input_coverage,
        truncated_sources=list(result.truncated_sources), total_count=len(selected),
        offset=offset, limit=limit,
        signals=[TradingSignalResponse.model_validate(asdict(item)) for item in selected[offset:offset + limit]],
    )
