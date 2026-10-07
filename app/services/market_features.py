"""Orchestrates feature history reads and pure calculations."""

from datetime import datetime, timedelta, timezone

from app.features.market import (
    DEFAULT_EXPECTED_INTERVAL,
    DEFAULT_STALE_AFTER,
    MarketFeatures,
    PlayerMarketFeatures,
    PriceRangeChangeFeature,
    compute_market_features,
    compute_player_features,
    compute_price_range_features,
)
from app.repositories.market_features import MarketFeatureRepository


class MarketFeatureService:
    def __init__(self, repository: MarketFeatureRepository) -> None:
        self._repository = repository

    async def player_features(
        self,
        player_id: str,
        platform: str,
        *,
        as_of: datetime | None = None,
    ) -> PlayerMarketFeatures:
        point_in_time = _point_in_time(as_of)
        observations, quality = await self._repository.player_history(
            player_id, platform, as_of=point_in_time
        )
        return compute_player_features(
            player_id,
            platform,
            observations,
            quality,
            as_of=point_in_time,
            expected_interval=DEFAULT_EXPECTED_INTERVAL,
            stale_after=DEFAULT_STALE_AFTER,
        )

    async def market_features(self, *, as_of: datetime | None = None) -> MarketFeatures:
        point_in_time = _point_in_time(as_of)
        observations, quality = await self._repository.market_history(as_of=point_in_time)
        return compute_market_features(observations, quality, as_of=point_in_time)

    async def price_range_features(
        self,
        *,
        as_of: datetime | None = None,
        player_id: str | None = None,
        limit: int = 500,
    ) -> tuple[PriceRangeChangeFeature, ...]:
        point_in_time = _point_in_time(as_of)
        events = await self._repository.price_range_history(
            as_of=point_in_time,
            player_id=player_id,
            limit=limit,
        )
        return compute_price_range_features(events, as_of=point_in_time)


def _point_in_time(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


__all__ = ["MarketFeatureService"]
