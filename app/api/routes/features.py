"""Read-only deterministic market feature endpoints."""

from dataclasses import asdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.repositories.market_features import MarketFeatureRepository
from app.schemas.market_features import (
    MarketFeaturesResponse,
    PlayerMarketFeaturesResponse,
    PriceRangeChangeFeatureResponse,
)
from app.services.market_features import MarketFeatureService


router = APIRouter(prefix="/api/features", tags=["features"])


def get_market_feature_service(
    session: AsyncSession = Depends(get_db_session),
) -> MarketFeatureService:
    return MarketFeatureService(MarketFeatureRepository(session))


def _as_of(value: datetime | None) -> datetime | None:
    if value is not None and (value.tzinfo is None or value.utcoffset() is None):
        raise HTTPException(status_code=422, detail="as_of must include a timezone")
    return value


@router.get("/players/{player_id}/{platform}", response_model=PlayerMarketFeaturesResponse)
async def get_player_market_features(
    player_id: str,
    platform: Literal["pc", "ps"],
    as_of: AwareDatetime | None = None,
    service: MarketFeatureService = Depends(get_market_feature_service),
) -> PlayerMarketFeaturesResponse:
    result = await service.player_features(player_id, platform, as_of=_as_of(as_of))
    return PlayerMarketFeaturesResponse.model_validate(asdict(result))


@router.get("/market", response_model=MarketFeaturesResponse)
async def get_market_features(
    as_of: AwareDatetime | None = None,
    service: MarketFeatureService = Depends(get_market_feature_service),
) -> MarketFeaturesResponse:
    result = await service.market_features(as_of=_as_of(as_of))
    return MarketFeaturesResponse.model_validate(asdict(result))


@router.get("/price-ranges", response_model=list[PriceRangeChangeFeatureResponse])
async def get_price_range_features(
    player_id: str | None = Query(default=None, min_length=1, max_length=100),
    as_of: AwareDatetime | None = None,
    limit: int = Query(default=500, ge=1, le=1000),
    service: MarketFeatureService = Depends(get_market_feature_service),
) -> list[PriceRangeChangeFeatureResponse]:
    events = await service.price_range_features(
        as_of=_as_of(as_of),
        player_id=player_id,
        limit=limit,
    )
    return [PriceRangeChangeFeatureResponse.model_validate(asdict(item)) for item in events]
