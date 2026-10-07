"""Read-only M3.3 event and regime endpoints."""

from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.features.events import EventType, Severity
from app.repositories.market_features import MarketFeatureRepository
from app.schemas.events import EventAnalysisResponse, MarketEventResponse, MarketRegimeResponse
from app.services.events import MarketEventService


router = APIRouter(tags=["events and regimes"])


def get_market_event_service(session: AsyncSession = Depends(get_db_session)) -> MarketEventService:
    return MarketEventService(MarketFeatureRepository(session))


def _validate_as_of(value: datetime | None) -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise HTTPException(status_code=422, detail="as_of must include a timezone")
    return value


def _filter_events(events, *, as_of, lookback, platform, event_type, severity, minimum_confidence):
    cutoff = as_of
    start = cutoff - lookback
    return [item for item in events
            if item.end_time <= cutoff and item.end_time >= start
            and (platform is None or platform in item.platforms_involved or item.platform == platform)
            and (event_type is None or item.event_type == event_type)
            and (severity is None or item.severity == severity)
            and (minimum_confidence is None or (item.confidence is not None
                                                and item.confidence >= minimum_confidence))]


@router.get("/api/events/market", response_model=EventAnalysisResponse)
async def get_market_events(
    as_of: AwareDatetime | None = None,
    lookback_hours: int = Query(default=24, ge=1, le=168),
    platform: Literal["pc", "ps"] | None = None,
    event_type: EventType | None = None,
    severity: Severity | None = None,
    minimum_confidence: int | None = Query(default=None, ge=0, le=100),
    service: MarketEventService = Depends(get_market_event_service),
) -> EventAnalysisResponse:
    cutoff = _validate_as_of(as_of)
    point = cutoff or datetime.now(timezone.utc)
    result = await service.market_events(as_of=point)
    events = _filter_events(result.events, as_of=point,
                            lookback=timedelta(hours=lookback_hours), platform=platform,
                            event_type=event_type, severity=severity,
                            minimum_confidence=minimum_confidence)
    status = result.status if not events or result.status == "partial" else "available"
    return EventAnalysisResponse(as_of=point, status=status,
                                 input_coverage=result.input_coverage,
                                 truncated_sources=list(result.truncated_sources),
                                 events=[MarketEventResponse.model_validate(asdict(item)) for item in events])


@router.get("/api/events/anomalies", response_model=EventAnalysisResponse)
async def get_anomaly_clusters(
    as_of: AwareDatetime | None = None,
    lookback_hours: int = Query(default=24, ge=1, le=24),
    platform: Literal["pc", "ps"] | None = None,
    severity: Severity | None = None,
    minimum_confidence: int | None = Query(default=None, ge=0, le=100),
    service: MarketEventService = Depends(get_market_event_service),
) -> EventAnalysisResponse:
    cutoff = _validate_as_of(as_of)
    point = cutoff or datetime.now(timezone.utc)
    result = await service.anomaly_clusters(as_of=point, lookback=timedelta(hours=lookback_hours), platform=platform)
    events = _filter_events(result.events, as_of=point, lookback=timedelta(hours=lookback_hours),
                            platform=platform, event_type="ANOMALY_CLUSTER", severity=severity,
                            minimum_confidence=minimum_confidence)
    status = result.status if not events or result.status == "partial" else "available"
    return EventAnalysisResponse(as_of=point, status=status,
                                 input_coverage=result.input_coverage,
                                 truncated_sources=list(result.truncated_sources),
                                 events=[MarketEventResponse.model_validate(asdict(item)) for item in events])


@router.get("/api/events/price-ranges", response_model=EventAnalysisResponse)
async def get_price_range_events(
    as_of: AwareDatetime | None = None,
    lookback_hours: int = Query(default=24, ge=1, le=168),
    player_id: str | None = Query(default=None, min_length=1, max_length=100),
    severity: Severity | None = None,
    minimum_confidence: int | None = Query(default=None, ge=0, le=100),
    service: MarketEventService = Depends(get_market_event_service),
) -> EventAnalysisResponse:
    cutoff = _validate_as_of(as_of)
    point = cutoff or datetime.now(timezone.utc)
    result = await service.price_range_events(as_of=point, player_id=player_id)
    events = _filter_events(result.events, as_of=point, lookback=timedelta(hours=lookback_hours),
                            platform=None, event_type="PRICE_RANGE_EVENT", severity=severity,
                            minimum_confidence=minimum_confidence)
    status = result.status if not events or result.status == "partial" else "available"
    return EventAnalysisResponse(as_of=point, status=status,
                                 input_coverage=result.input_coverage,
                                 truncated_sources=list(result.truncated_sources),
                                 events=[MarketEventResponse.model_validate(asdict(item)) for item in events])


@router.get("/api/regimes/market", response_model=MarketRegimeResponse)
async def get_market_regime(
    as_of: AwareDatetime | None = None,
    service: MarketEventService = Depends(get_market_event_service),
) -> MarketRegimeResponse:
    point = _validate_as_of(as_of)
    result = await service.market_regime(as_of=point)
    return MarketRegimeResponse.model_validate(asdict(result))
