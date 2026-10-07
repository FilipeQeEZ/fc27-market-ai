"""Read orchestration for M4.1; calculations remain in pure feature rules."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from app.features.anomalies import detect_market_anomalies, detect_player_anomalies
from app.features.events import classify_market_regime, detect_market_events
from app.features.market import (
    DEFAULT_EXPECTED_INTERVAL,
    DEFAULT_STALE_AFTER,
    MarketFeatures,
    PlayerMarketFeatures,
    PriceHistoryPoint,
    PriceRangeChangeFeature,
    compute_market_features,
    compute_player_features,
    compute_price_range_features,
)
from app.features.signals import (
    SignalAnalysis,
    TradingSignal,
    generate_market_signals,
    generate_player_signals,
)
from app.repositories.market_features import MarketFeatureRepository


class SignalService:
    """Loads persisted M3 inputs and produces read-time deterministic signals."""

    def __init__(self, repository: MarketFeatureRepository) -> None:
        self._repository = repository

    async def player_signals(
        self, player_id: str, platform: str, *, as_of: datetime | None = None
    ) -> SignalAnalysis:
        cutoff = _as_of(as_of)
        player_rows, player_quality = await self._repository.player_history(
            player_id, platform, as_of=cutoff
        )
        market_batch = await self._repository.market_history_with_coverage(as_of=cutoff)
        range_batch = await self._repository.price_range_history_with_coverage(
            as_of=cutoff, player_id=player_id, limit=1000
        )
        player_features = _player_features(player_id, platform, player_rows, player_quality, cutoff)
        market_features = compute_market_features(market_batch.observations, market_batch.quality,
                                                  as_of=cutoff)
        ranges = compute_price_range_features(range_batch.observations, as_of=cutoff)
        player_anomalies = detect_player_anomalies(
            player_features, market=market_features, price_ranges=ranges
        ).anomalies
        market_anomalies = detect_market_anomalies(market_features, price_ranges=ranges).anomalies
        events = detect_market_events(market_features, tuple(market_batch.observations),
                                      (*market_anomalies, *player_anomalies), ranges, as_of=cutoff)
        shocks = tuple(item for item in events if item.event_type == "MARKET_SHOCK")
        regime = classify_market_regime(market_features, tuple(market_batch.observations),
                                        as_of=cutoff, shocks=shocks)
        result = generate_player_signals(
            player_features, tuple(player_anomalies), market_features, regime, events,
            ranges, tuple(player_rows), as_of=cutoff,
        )
        sources = _truncated_sources(market=market_batch.truncated, ranges=range_batch.truncated)
        return _coverage(result, sources)

    async def market_signals(self, *, as_of: datetime | None = None) -> SignalAnalysis:
        cutoff = _as_of(as_of)
        # Market panic requires the multi-card anomaly cluster, so its source
        # evidence must include the bounded player snapshot batch.
        context = await self._market_context(cutoff, with_players=True)
        return generate_market_signals(context["events"], context["regime"], as_of=cutoff,
                                       input_coverage="truncated" if context["sources"] else "complete",
                                       truncated_sources=context["sources"])

    async def all_signals(self, *, as_of: datetime | None = None) -> SignalAnalysis:
        cutoff = _as_of(as_of)
        context = await self._market_context(cutoff, with_players=True)
        signals = list(generate_market_signals(
            context["events"], context["regime"], as_of=cutoff,
            input_coverage="truncated" if context["sources"] else "complete",
            truncated_sources=context["sources"],
        ).signals)
        checks = []
        for key, rows, quality in context["players"]:
            features = _player_features(key[0], key[1], rows, quality, cutoff)
            anomalies = detect_player_anomalies(features, market=context["market"],
                                                price_ranges=context["ranges"]).anomalies
            analysis = generate_player_signals(
                features, tuple(anomalies), context["market"], context["regime"],
                context["events"], context["ranges"], tuple(rows), as_of=cutoff,
            )
            analysis = _coverage(analysis, context["sources"])
            signals.extend(analysis.signals)
            checks.extend(analysis.checks)
        unique_signals: dict[str, TradingSignal] = {}
        for item in signals:
            current = unique_signals.get(str(item.signal_id))
            item_key = (-item.score, tuple((row.metric, row.platform or "", row.source_id or "")
                                           for row in item.evidence))
            current_key = ((-current.score, tuple((row.metric, row.platform or "", row.source_id or "")
                                                  for row in current.evidence)) if current else None)
            if current is None or item_key < current_key:
                unique_signals[str(item.signal_id)] = item
        signals = list(unique_signals.values())
        signals.sort(key=lambda item: (-item.score, item.signal_type, item.player_id or "",
                                       item.platform or "", str(item.signal_id)))
        checks.sort(key=lambda item: (item.signal_type, item.reason))
        sources = context["sources"]
        status = "partial" if sources else "available" if signals else (
            "stale_data" if context["regime"].current_state == "STALE_DATA" else
            "insufficient_history" if context["regime"].current_state == "INSUFFICIENT_HISTORY" else "no_signal")
        return SignalAnalysis(cutoff, status, None, None, tuple(signals), tuple(checks),
                              "truncated" if sources else "complete", sources)

    async def _market_context(self, cutoff: datetime, *, with_players: bool = False):
        market_batch = await self._repository.market_history_with_coverage(as_of=cutoff)
        range_batch = await self._repository.price_range_history_with_coverage(
            as_of=cutoff, limit=1000
        )
        market = compute_market_features(market_batch.observations, market_batch.quality, as_of=cutoff)
        ranges = compute_price_range_features(range_batch.observations, as_of=cutoff)
        market_anomalies = list(detect_market_anomalies(market, price_ranges=ranges).anomalies)
        player_rows = []
        players_truncated = False
        if with_players:
            batch = await self._repository.recent_player_histories_with_coverage(
                since=cutoff - timedelta(hours=24), as_of=cutoff
            )
            players_truncated = batch.truncated
            for key, (observations, quality) in sorted(batch.histories.items()):
                features = _player_features(key[0], key[1], observations, quality, cutoff)
                anomalies = detect_player_anomalies(features, market=market,
                                                    price_ranges=ranges).anomalies
                market_anomalies.extend(anomalies)
                player_rows.append((key, observations, quality))
        events = detect_market_events(market, tuple(market_batch.observations),
                                      tuple(market_anomalies), ranges, as_of=cutoff)
        shocks = tuple(item for item in events if item.event_type == "MARKET_SHOCK")
        regime = classify_market_regime(market, tuple(market_batch.observations),
                                        as_of=cutoff, shocks=shocks)
        sources = _truncated_sources(market=market_batch.truncated,
                                     players=players_truncated, ranges=range_batch.truncated)
        return {"market": market, "ranges": ranges, "events": events, "regime": regime,
                "players": player_rows, "sources": sources}


def _player_features(player_id: str, platform: str, observations: list[PriceHistoryPoint], quality,
                     as_of: datetime) -> PlayerMarketFeatures:
    return compute_player_features(player_id, platform, observations, quality, as_of=as_of,
                                   expected_interval=DEFAULT_EXPECTED_INTERVAL,
                                   stale_after=DEFAULT_STALE_AFTER)


def _truncated_sources(*, market: bool, players: bool = False, ranges: bool) -> tuple[str, ...]:
    sources = []
    if market:
        sources.append("market_index_history_limit_10000")
    if players:
        sources.append("player_snapshot_history_limit_20000_per_24h")
    if ranges:
        sources.append("price_range_history_limit_1000")
    return tuple(sources)


def _coverage(result: SignalAnalysis, sources: tuple[str, ...]) -> SignalAnalysis:
    if not sources:
        return result
    signals = tuple(replace(item, data_status="partial",
                            action="WATCH" if item.action == "BUY" else item.action,
                            risk="HIGH", confidence=max(0, item.confidence - 15))
                    for item in result.signals)
    return replace(result, status="partial", signals=signals,
                   input_coverage="truncated", truncated_sources=sources)


def _as_of(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    return value.astimezone(timezone.utc)


__all__ = ["SignalService"]
