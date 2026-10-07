"""Database-backed orchestration for the pure M3.2 anomaly rules."""

from datetime import datetime, timezone

from app.features.anomalies import (
    AnomalyAnalysis,
    AnomalyType,
    Severity,
    detect_market_anomalies,
    detect_player_anomalies,
    filter_anomalies,
)
from app.repositories.market_features import MarketFeatureRepository
from app.services.market_features import MarketFeatureService


class AnomalyService:
    def __init__(self, repository: MarketFeatureRepository) -> None:
        self._repository = repository
        self._features = MarketFeatureService(repository)

    async def player_analysis(
        self,
        player_id: str,
        platform: str,
        *,
        as_of: datetime | None = None,
        minimum_score: int = 0,
        severity: Severity | None = None,
        anomaly_type: AnomalyType | None = None,
    ) -> AnomalyAnalysis:
        point_in_time = _as_of(as_of)
        player = await self._features.player_features(player_id, platform, as_of=point_in_time)
        market = await self._features.market_features(as_of=point_in_time)
        ranges = await self._features.price_range_features(
            as_of=point_in_time, player_id=player_id, limit=100
        )
        analysis = detect_player_anomalies(
            player, market=market, price_ranges=ranges
        )
        return filter_anomalies(
            analysis, minimum_score=minimum_score, severity=severity, anomaly_type=anomaly_type
        )

    async def market_analysis(
        self,
        *,
        as_of: datetime | None = None,
        minimum_score: int = 0,
        severity: Severity | None = None,
        anomaly_type: AnomalyType | None = None,
    ) -> AnomalyAnalysis:
        point_in_time = _as_of(as_of)
        market = await self._features.market_features(as_of=point_in_time)
        ranges = await self._features.price_range_features(
            as_of=point_in_time, limit=1000
        )
        analysis = detect_market_anomalies(market, price_ranges=ranges)
        return filter_anomalies(
            analysis, minimum_score=minimum_score, severity=severity, anomaly_type=anomaly_type
        )


def _as_of(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


__all__ = ["AnomalyService"]
