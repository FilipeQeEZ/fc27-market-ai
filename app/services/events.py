"""Database-backed orchestration for deterministic M3.3 events and regimes."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from app.features.anomalies import detect_market_anomalies, detect_player_anomalies
from app.features.events import (
    MarketEvent,
    MarketRegimeAnalysis,
    classify_market_regime,
    detect_anomaly_clusters,
    detect_market_events,
    detect_price_range_events,
)
from app.features.market import (
    MarketIndexHistoryPoint,
    compute_market_features,
    compute_player_features,
    compute_price_range_features,
)
from app.repositories.market_features import MarketFeatureRepository


@dataclass(frozen=True, slots=True)
class EventQueryResult:
    events: tuple[MarketEvent, ...]
    status: str
    input_coverage: str
    truncated_sources: tuple[str, ...]


class MarketEventService:
    def __init__(self, repository: MarketFeatureRepository) -> None:
        self._repository = repository

    async def market_events(self, *, as_of: datetime | None = None) -> EventQueryResult:
        cutoff = _as_of(as_of)
        market_batch = await self._repository.market_history_with_coverage(as_of=cutoff)
        history, quality = market_batch.observations, market_batch.quality
        features = compute_market_features(history, quality, as_of=cutoff)
        range_batch = await self._repository.price_range_history_with_coverage(
            as_of=cutoff, limit=1000
        )
        ranges = compute_price_range_features(range_batch.observations, as_of=cutoff)
        anomalies, player_batch = await self._market_and_player_anomalies(features, cutoff)
        events = detect_market_events(features, tuple(history), anomalies, ranges, as_of=cutoff)
        truncated_sources = self._truncated_sources(
            market=market_batch.truncated, players=player_batch.truncated,
            ranges=range_batch.truncated,
        )
        regime = classify_market_regime(features, tuple(history), as_of=cutoff)
        status = self._status(events, regime.status if not events else "available",
                              truncated_sources)
        return EventQueryResult(events, status,
                                "truncated" if truncated_sources else "complete",
                                truncated_sources)

    async def anomaly_clusters(
        self, *, as_of: datetime | None = None, lookback: timedelta = timedelta(hours=24),
        platform: str | None = None,
    ) -> EventQueryResult:
        cutoff = _as_of(as_of)
        market_batch = await self._repository.market_history_with_coverage(as_of=cutoff)
        history, quality = market_batch.observations, market_batch.quality
        market = compute_market_features(history, quality, as_of=cutoff)
        player_batch = await self._repository.recent_player_histories_with_coverage(
            since=cutoff - timedelta(hours=24), as_of=cutoff
        )
        anomalies = self._player_anomalies(player_batch.histories, cutoff, market, platform=platform)
        events = detect_anomaly_clusters(tuple(anomalies), as_of=cutoff, lookback=lookback)
        sources = self._truncated_sources(market=market_batch.truncated,
                                          players=player_batch.truncated)
        card_count = len({(item.player_id, item.platform) for item in anomalies
                          if item.player_id is not None and item.platform is not None})
        base_status = "available" if events else "insufficient_history" if card_count < 5 else "no_clusters"
        return EventQueryResult(events, self._status(events, base_status, sources),
                                "truncated" if sources else "complete", sources)

    async def price_range_events(
        self, *, as_of: datetime | None = None, player_id: str | None = None
    ) -> EventQueryResult:
        cutoff = _as_of(as_of)
        batch = await self._repository.price_range_history_with_coverage(
            as_of=cutoff, player_id=player_id, limit=1000
        )
        ranges = compute_price_range_features(batch.observations, as_of=cutoff)
        events = detect_price_range_events(ranges, as_of=cutoff)
        sources = self._truncated_sources(ranges=batch.truncated)
        base_status = "available" if events else "insufficient_history" if not batch.row_count else "no_events"
        return EventQueryResult(events, self._status(events, base_status, sources),
                                "truncated" if sources else "complete", sources)

    async def market_regime(self, *, as_of: datetime | None = None) -> MarketRegimeAnalysis:
        cutoff = _as_of(as_of)
        batch = await self._repository.market_history_with_coverage(as_of=cutoff)
        history, quality = batch.observations, batch.quality
        features = compute_market_features(history, quality, as_of=cutoff)
        range_batch = await self._repository.price_range_history_with_coverage(
            as_of=cutoff, limit=1000
        )
        ranges = compute_price_range_features(range_batch.observations, as_of=cutoff)
        market_anomalies = detect_market_anomalies(features, price_ranges=ranges).anomalies
        events = detect_market_events(features, tuple(history), market_anomalies, ranges, as_of=cutoff)
        shocks = tuple(item for item in events if item.event_type == "MARKET_SHOCK")
        result = classify_market_regime(features, tuple(history), as_of=cutoff, shocks=shocks)
        sources = self._truncated_sources(market=batch.truncated, ranges=range_batch.truncated)
        return replace(result, input_coverage="truncated" if sources else "complete",
                       truncated_sources=sources)

    @staticmethod
    def _truncated_sources(*, market=False, players=False, ranges=False) -> tuple[str, ...]:
        sources = []
        if market:
            sources.append("market_index_history_limit_10000")
        if players:
            sources.append("player_snapshot_history_limit_20000_per_24h")
        if ranges:
            sources.append("price_range_history_limit_1000")
        return tuple(sources)

    @staticmethod
    def _status(events, base_status: str, truncated_sources: tuple[str, ...]) -> str:
        if truncated_sources:
            return "partial"
        return "available" if events else base_status

    def _player_anomalies(self, histories, cutoff, market, *, platform=None):
        anomalies = []
        for (player_id, player_platform), (observations, quality) in sorted(histories.items()):
            if platform is not None and player_platform != platform:
                continue
            features = compute_player_features(
                player_id, player_platform, observations, quality, as_of=cutoff
            )
            anomalies.extend(detect_player_anomalies(features, market=market).anomalies)
        return anomalies

    async def _market_and_player_anomalies(self, market, cutoff):
        market_anomalies = list(detect_market_anomalies(market).anomalies)
        batch = await self._repository.recent_player_histories_with_coverage(
            since=cutoff - timedelta(hours=24), as_of=cutoff
        )
        return (tuple([*market_anomalies, *self._player_anomalies(batch.histories, cutoff, market)]), batch)


def _as_of(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


__all__ = ["EventQueryResult", "MarketEventService"]
