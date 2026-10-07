"""Read-only M3.2 anomaly-analysis API."""

from dataclasses import asdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.features.anomalies import AnomalyType, Severity
from app.repositories.market_features import MarketFeatureRepository
from app.schemas.anomalies import AnomalyAnalysisResponse
from app.services.anomalies import AnomalyService


router = APIRouter(prefix="/api/anomalies", tags=["anomalies"])


def get_anomaly_service(session: AsyncSession = Depends(get_db_session)) -> AnomalyService:
    return AnomalyService(MarketFeatureRepository(session))


@router.get("/players/{player_id}/{platform}", response_model=AnomalyAnalysisResponse)
async def get_player_anomalies(
    player_id: str,
    platform: Literal["pc", "ps"],
    as_of: AwareDatetime | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    severity: Severity | None = None,
    anomaly_type: AnomalyType | None = None,
    service: AnomalyService = Depends(get_anomaly_service),
) -> AnomalyAnalysisResponse:
    result = await service.player_analysis(
        player_id, platform, as_of=_as_of(as_of), minimum_score=minimum_score,
        severity=severity, anomaly_type=anomaly_type,
    )
    return AnomalyAnalysisResponse.model_validate(asdict(result))


@router.get("/market", response_model=AnomalyAnalysisResponse)
async def get_market_anomalies(
    as_of: AwareDatetime | None = None,
    minimum_score: int = Query(default=0, ge=0, le=100),
    severity: Severity | None = None,
    anomaly_type: AnomalyType | None = None,
    service: AnomalyService = Depends(get_anomaly_service),
) -> AnomalyAnalysisResponse:
    result = await service.market_analysis(
        as_of=_as_of(as_of), minimum_score=minimum_score,
        severity=severity, anomaly_type=anomaly_type,
    )
    return AnomalyAnalysisResponse.model_validate(asdict(result))


def _as_of(value: datetime | None) -> datetime | None:
    # AwareDatetime performs request validation; this guard documents the service contract.
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        from fastapi import HTTPException
        raise HTTPException(status_code=422, detail="as_of must include a timezone")
    return value
