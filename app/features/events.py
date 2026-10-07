"""Point-in-time deterministic market events and regime rules (M3.3)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from math import isclose, isfinite
from statistics import median
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from app.features.anomalies import MarketAnomaly
from app.features.market import MarketFeatures, MarketIndexHistoryPoint, PriceRangeChangeFeature


EventType = Literal[
    "MARKET_WIDE_MOVE", "MARKET_REGIME_CHANGE", "ANOMALY_CLUSTER",
    "PRICE_RANGE_EVENT", "MARKET_SHOCK", "POSSIBLE_EXTERNAL_EVENT",
]
Direction = Literal["bullish", "bearish", "neutral"]
Severity = Literal["low", "moderate", "high"]
Regime = Literal[
    "CALM", "BULLISH", "BEARISH", "HIGH_VOLATILITY", "SHOCK",
    "TRANSITION", "INSUFFICIENT_HISTORY", "STALE_DATA",
]
DataQuality = Literal["high", "moderate", "low", "insufficient"]

WIDE_MOVE_TRIGGER_PERCENT = 5.0
WIDE_MOVE_MODERATE_PERCENT = 8.0
WIDE_MOVE_HIGH_PERCENT = 12.0
SHOCK_ABSOLUTE_FLOOR_PERCENT = 12.0
SHOCK_MIN_BASELINE_RETURNS = 6
SHOCK_BASELINE_MULTIPLIER = 3.0
REGIME_BULL_BEAR_TRIGGER_PERCENT = 5.0
REGIME_CALM_LIMIT_PERCENT = 2.0
HIGH_VOLATILITY_AVG_ABS_HOURLY_RETURN_PERCENT = 2.5
CALM_AVG_ABS_HOURLY_RETURN_LIMIT_PERCENT = 1.5
REGIME_CONFIRMATION_AGE = timedelta(minutes=30)
EVENT_CLUSTER_WINDOW = timedelta(minutes=15)
EVENT_CLUSTER_MIN_CARDS = 5
RANGE_CLUSTER_WINDOW = timedelta(minutes=30)
RANGE_CLUSTER_MIN_EVENTS = 3
MAX_HISTORY_AGE = timedelta(minutes=15)
MAX_REGIME_AGE = timedelta(minutes=30)


def _at_least(value: float, threshold: float) -> bool:
    """Inclusive threshold check resilient to floating-point representation noise."""
    return value >= threshold or isclose(value, threshold, rel_tol=1e-12, abs_tol=1e-12)


def _at_most(value: float, threshold: float) -> bool:
    return value <= threshold or isclose(value, threshold, rel_tol=1e-12, abs_tol=1e-12)


@dataclass(frozen=True, slots=True)
class EventEvidence:
    metric: str
    platform: str | None
    value: float | int | str | None
    observed_at: datetime
    source_id: str | None
    note: str


@dataclass(frozen=True, slots=True)
class MarketEvent:
    event_id: UUID
    event_type: EventType
    platform: str | None
    platforms_involved: tuple[str, ...]
    start_time: datetime
    end_time: datetime
    detected_at: datetime
    direction: Direction
    magnitude: float | None
    magnitude_unit: str | None
    severity: Severity
    confidence: int | None
    data_quality: DataQuality
    current_regime: Regime | None
    previous_regime: Regime | None
    data_sufficiency: str
    supporting_evidence: tuple[EventEvidence, ...]
    source_timestamps: tuple[datetime, ...]
    cause_unknown: bool = True
    external_confirmation_required: bool = False


@dataclass(frozen=True, slots=True)
class RegimePlatform:
    platform: str
    state: Regime
    previous_state: Regime
    changed_at: datetime | None
    confidence: int | None
    data_quality: DataQuality
    evidence: tuple[EventEvidence, ...]


@dataclass(frozen=True, slots=True)
class MarketRegimeAnalysis:
    as_of: datetime
    current_state: Regime
    previous_state: Regime
    changed_at: datetime | None
    confidence: int | None
    data_quality: DataQuality
    status: str
    platforms: tuple[RegimePlatform, ...]
    supporting_evidence: tuple[EventEvidence, ...]
    input_coverage: Literal["complete", "truncated"] = "complete"
    truncated_sources: tuple[str, ...] = ()


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _visible_history(
    history: tuple[MarketIndexHistoryPoint, ...], as_of: datetime
) -> dict[str, list[MarketIndexHistoryPoint]]:
    cutoff = _utc(as_of, "as_of")
    grouped: dict[str, list[MarketIndexHistoryPoint]] = {"pc": [], "ps": []}
    dedup: dict[tuple[str, datetime], list[MarketIndexHistoryPoint]] = {}
    for item in history:
        at = _utc(item.observed_at, "market observation")
        if (at <= cutoff and item.platform in grouped and isfinite(item.current_index)
                and isfinite(item.momentum_percent)):
            dedup.setdefault((item.platform, at), []).append(item)
    for (platform, _), copies in dedup.items():
        if len({(item.current_index, item.momentum_percent) for item in copies}) > 1:
            continue  # conflicting same-time captures are excluded, never arbitrarily selected
        grouped[platform].append(min(copies, key=lambda item: str(item.capture_id)))
    for values in grouped.values():
        values.sort(key=lambda item: (_utc(item.observed_at, "market observation"), str(item.capture_id)))
    return grouped


def _at_or_before(
    points: list[MarketIndexHistoryPoint], target: datetime, *, tolerance: timedelta = MAX_HISTORY_AGE
) -> MarketIndexHistoryPoint | None:
    matches = [item for item in points if _utc(item.observed_at, "market observation") <= target]
    if not matches:
        return None
    item = matches[-1]
    if target - _utc(item.observed_at, "market observation") > tolerance:
        return None
    return item


def _return(
    points: list[MarketIndexHistoryPoint], end: datetime, window: timedelta
) -> tuple[float, datetime, datetime] | None:
    latest = _at_or_before(points, end)
    baseline = _at_or_before(points, end - window)
    if latest is None or baseline is None or baseline.current_index <= 0:
        return None
    if latest.observed_at <= baseline.observed_at:
        return None
    change = (latest.current_index - baseline.current_index) / baseline.current_index * 100
    if not isfinite(change):
        return None
    return (change, _utc(baseline.observed_at, "baseline observed_at"),
            _utc(latest.observed_at, "latest observed_at"))


def _historical_window_returns(
    points: list[MarketIndexHistoryPoint], as_of: datetime, window: timedelta, count: int = 8,
    *, current_window_start: datetime | None = None,
) -> list[tuple[float, datetime, datetime]]:
    if not points:
        return []
    last_at = min(_utc(points[-1].observed_at, "market observation"), _utc(as_of, "as_of"))
    result: list[tuple[float, datetime, datetime]] = []
    # Compare resolved source timestamps, not only target boundaries: sparse
    # observations can shift adjacent target windows into a small overlap.
    non_overlap_boundary = (_utc(current_window_start, "current window start")
                            if current_window_start is not None else last_at - window)
    # Non-overlapping windows keep the baseline samples from merely repeating
    # one underlying market move. The current window is intentionally excluded.
    for index in range(1, count + 1):
        end = last_at - window * index
        measured = _return(points, end, window)
        if measured is not None and measured[2] <= non_overlap_boundary:
            result.append(measured)
            non_overlap_boundary = measured[1]
    return result


def _severity(magnitude_percent: float, *, moderate: float, high: float) -> Severity:
    if _at_least(magnitude_percent, high):
        return "high"
    if _at_least(magnitude_percent, moderate):
        return "moderate"
    return "low"


def _event_id(kind: str, identity: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"fc27-market-ai:m3.3:{kind}:{identity}")


def _event(
    *, kind: EventType, identity: str, platform: str | None, platforms: tuple[str, ...],
    start: datetime, end: datetime, detected: datetime, direction: Direction,
    magnitude: float | None, magnitude_unit: str | None, severity: Severity,
    confidence: int | None, quality: DataQuality, sufficiency: str,
    evidence: tuple[EventEvidence, ...], current_regime: Regime | None = None,
    previous_regime: Regime | None = None, external: bool = False,
) -> MarketEvent:
    normalized_evidence = tuple(sorted(
        evidence,
        key=lambda item: (_utc(item.observed_at, "evidence timestamp"), item.metric,
                          item.platform or "", item.source_id or ""),
    ))
    return MarketEvent(
        event_id=_event_id(kind, identity), event_type=kind, platform=platform,
        platforms_involved=platforms, start_time=_utc(start, "start_time"),
        end_time=_utc(end, "end_time"), detected_at=_utc(detected, "detected_at"),
        direction=direction, magnitude=magnitude, magnitude_unit=magnitude_unit,
        severity=severity, confidence=confidence, data_quality=quality,
        current_regime=current_regime, previous_regime=previous_regime,
        data_sufficiency=sufficiency, supporting_evidence=normalized_evidence,
        source_timestamps=tuple(sorted({_utc(item.observed_at, "source timestamp")
                                        for item in normalized_evidence})),
        cause_unknown=True, external_confirmation_required=external,
    )


def _market_quality(features: MarketFeatures) -> DataQuality:
    if features.quality.invalid_quality_capture_count or features.quality.parser_error_capture_count:
        return "low"
    if (features.quality.rejected_row_count or features.quality.missing_interval_count
            or features.quality.conflicting_timestamp_count):
        return "moderate"
    return "high"


def _market_confidence(platforms: int, quality: DataQuality, baseline_count: int = 0) -> int:
    # Evidence coverage bands only; this is not a probability.
    base = 80 if platforms >= 2 else 60
    base = min(90, base + min(10, max(0, baseline_count - 2) * 2))
    return max(20, base - {"high": 0, "moderate": 10, "low": 25, "insufficient": 60}[quality])


def _wide_move_events(
    features: MarketFeatures,
    history: dict[str, list[MarketIndexHistoryPoint]],
    as_of: datetime,
) -> list[MarketEvent]:
    if features.quality.invalid_quality_capture_count or features.quality.parser_error_capture_count:
        return []
    returns: dict[str, tuple[float, datetime, datetime]] = {}
    for platform in ("pc", "ps"):
        points = history[platform]
        if not points or not points[-1].observed_at >= as_of - MAX_REGIME_AGE:
            return []
        measured = _return(points, as_of, timedelta(hours=3))
        if measured is None or not _at_least(abs(measured[0]), WIDE_MOVE_TRIGGER_PERCENT):
            return []
        returns[platform] = measured
    signs = {"bullish" if item[0] > 0 else "bearish" for item in returns.values()}
    if len(signs) != 1:
        return []
    direction = next(iter(signs))
    magnitude = min(abs(item[0]) for item in returns.values())
    evidence = tuple(
        EventEvidence("3h_index_return_percent", platform, value[0], value[2],
                      "market-index", "Both PC and PS independently exceeded the broad-move threshold.")
        for platform, value in sorted(returns.items())
    )
    quality = _market_quality(features)
    return [_event(
        kind="MARKET_WIDE_MOVE", identity=f"{as_of.isoformat()}|{direction}|pc|ps",
        platform=None, platforms=("pc", "ps"), start=min(item[1] for item in returns.values()),
        end=max(item[2] for item in returns.values()), detected=as_of,
        direction=direction, magnitude=magnitude, magnitude_unit="percent",
        severity=_severity(magnitude, moderate=WIDE_MOVE_MODERATE_PERCENT, high=WIDE_MOVE_HIGH_PERCENT),
        confidence=_market_confidence(2, quality), quality=quality,
        sufficiency="both_platforms_aligned", evidence=evidence,
    )]


def _shock_events(
    features: MarketFeatures,
    history: dict[str, list[MarketIndexHistoryPoint]],
    as_of: datetime,
) -> list[MarketEvent]:
    result: list[MarketEvent] = []
    quality = _market_quality(features)
    if quality == "low":
        return result
    window = timedelta(hours=3)
    for platform in ("pc", "ps"):
        points = history[platform]
        current = _return(points, as_of, window)
        baseline_returns = (_historical_window_returns(
            points, as_of, window, current_window_start=current[1]
        ) if current is not None else [])
        if current is None or len(baseline_returns) < SHOCK_MIN_BASELINE_RETURNS:
            continue
        absolute_returns = [abs(value) for value, _, _ in baseline_returns]
        median_magnitude = median(absolute_returns)
        mad = median(abs(value - median_magnitude) for value in absolute_returns)
        threshold = max(SHOCK_ABSOLUTE_FLOOR_PERCENT,
                        median_magnitude + SHOCK_BASELINE_MULTIPLIER * 1.4826 * mad)
        magnitude = abs(current[0])
        if not _at_least(magnitude, threshold):
            continue
        direction: Direction = "bullish" if current[0] > 0 else "bearish"
        evidence = (
            EventEvidence("current_3h_return_percent", platform, current[0], current[2],
                          "market-index", f"Current non-overlapping three-hour move exceeded the {threshold:.2f}% robust historical threshold."),
            EventEvidence("historical_median_absolute_3h_return_percent", platform, median_magnitude,
                          baseline_returns[0][2], "market-index",
                          f"Baseline uses {len(baseline_returns)} prior non-overlapping windows."),
        )
        result.append(_event(
            kind="MARKET_SHOCK", identity=f"{platform}|{current[2].isoformat()}|{direction}",
            platform=platform, platforms=(platform,), start=current[1], end=current[2], detected=as_of,
            direction=direction, magnitude=magnitude, magnitude_unit="percent",
            severity="high", confidence=_market_confidence(1, quality, len(baseline_returns)),
            quality=quality, sufficiency="historical_baseline_6_plus", evidence=evidence,
            current_regime="SHOCK",
        ))
    return result


def _direction(anomaly: MarketAnomaly) -> Direction | None:
    value = anomaly.deviation if anomaly.deviation is not None else anomaly.actual_value
    if not isinstance(value, (float, int)) or value == 0:
        return None
    return "bullish" if value > 0 else "bearish"


def _anomaly_source_time(anomaly: MarketAnomaly, cutoff: datetime) -> datetime | None:
    source_times = [*anomaly.feature_timestamps,
                    *(item.observed_at for item in anomaly.supporting_evidence)]
    normalized = [_utc(item, "anomaly source timestamp") for item in source_times]
    if any(item > cutoff for item in normalized):
        return None
    return max(normalized, default=_utc(anomaly.detected_at, "anomaly detected_at"))


def detect_anomaly_clusters(
    anomalies: tuple[MarketAnomaly, ...], *, as_of: datetime, lookback: timedelta = timedelta(hours=24)
) -> tuple[MarketEvent, ...]:
    cutoff = _utc(as_of, "as_of")
    eligible_types = {"PRICE_MOVE_ANOMALY", "RELATIVE_MARKET_ANOMALY", "PRICE_LEVEL_ANOMALY"}
    candidates_by_id: dict[UUID, list[MarketAnomaly]] = {}
    for anomaly in anomalies:
        at = _anomaly_source_time(anomaly, cutoff)
        if (at is None or _utc(anomaly.detected_at, "anomaly detected_at") > cutoff
                or anomaly.anomaly_type not in eligible_types
                or anomaly.player_id is None or anomaly.platform not in {"pc", "ps"}
                or at > cutoff or at < cutoff - lookback or _direction(anomaly) is None):
            continue
        candidates_by_id.setdefault(anomaly.anomaly_id, []).append(anomaly)
    dedup = {key: values[0] for key, values in candidates_by_id.items()
             if all(item == values[0] for item in values)}
    # One card can contribute at most once, even if M3.2 emitted several
    # related rule types for it. Keep its strongest deterministic anomaly.
    by_card: dict[tuple[str, str, Direction], MarketAnomaly] = {}
    for anomaly in dedup.values():
        key = (anomaly.player_id or "", anomaly.platform or "", _direction(anomaly))
        current = by_card.get(key)
        if current is None or (-anomaly.anomaly_score, str(anomaly.anomaly_id)) < (
            -current.anomaly_score, str(current.anomaly_id)
        ):
            by_card[key] = anomaly
    candidates = sorted(by_card.values(), key=lambda item: (_anomaly_source_time(item, cutoff), item.platform or "",
                                                              item.player_id or "", str(item.anomaly_id)))
    used: set[UUID] = set()
    clusters: list[MarketEvent] = []
    for seed in candidates:
        if seed.anomaly_id in used:
            continue
        direction = _direction(seed)
        seed_time = _anomaly_source_time(seed, cutoff)
        window_end = seed_time + EVENT_CLUSTER_WINDOW
        group = [item for item in candidates if item.anomaly_id not in used
                 and item.platform == seed.platform and _direction(item) == direction
                 and seed_time <= _anomaly_source_time(item, cutoff) <= window_end]
        if len({item.player_id for item in group}) < EVENT_CLUSTER_MIN_CARDS:
            continue
        used.update(item.anomaly_id for item in group)
        evidence = tuple(
            EventEvidence(item.anomaly_type, item.platform, item.deviation,
                          _anomaly_source_time(item, cutoff),
                          str(item.anomaly_id), "Original M3.2 anomaly; grouping does not imply causality.")
            for item in group
        )
        cluster_start = min(_anomaly_source_time(item, cutoff) for item in group)
        cluster_end = max(_anomaly_source_time(item, cutoff) for item in group)
        clusters.append(_event(
            kind="ANOMALY_CLUSTER",
            identity=f"{seed.platform}|{direction}|" + "|".join(sorted(str(item.anomaly_id) for item in group)),
            platform=seed.platform, platforms=(seed.platform,), start=cluster_start, end=cluster_end,
            detected=cutoff, direction=direction,
            magnitude=float(len({item.player_id for item in group})), magnitude_unit="distinct_cards",
            severity="high" if len({item.player_id for item in group}) >= 10 else "moderate",
            confidence=min(item.confidence for item in group),
            quality=("high" if min(item.confidence for item in group) >= 75
                     else "moderate" if min(item.confidence for item in group) >= 50 else "low"),
            sufficiency="five_or_more_distinct_cards_within_15m",
            evidence=evidence,
        ))
    return tuple(sorted(clusters, key=lambda item: (item.start_time, item.platform or "", str(item.event_id))))


def detect_price_range_events(
    price_ranges: tuple[PriceRangeChangeFeature, ...], *, as_of: datetime
) -> tuple[MarketEvent, ...]:
    cutoff = _utc(as_of, "as_of")
    valid_by_id: dict[tuple[UUID, int], list[PriceRangeChangeFeature]] = {}
    for item in price_ranges:
        at = _utc(item.observed_at, "range observed_at")
        if at > cutoff or cutoff - at > timedelta(hours=3):
            continue
        min_trigger = abs(item.minimum_change) >= 50_000 or (
            item.minimum_change_percent is not None and _at_least(abs(item.minimum_change_percent), 25)
        )
        max_trigger = abs(item.maximum_change) >= 50_000 or (
            item.maximum_change_percent is not None and _at_least(abs(item.maximum_change_percent), 25)
        )
        if min_trigger or max_trigger:
            valid_by_id.setdefault((item.capture_id, item.event_index), []).append(item)
    valid = [items[0] for items in valid_by_id.values()
             if all(item == items[0] for item in items)]
    valid.sort(key=lambda item: (item.observed_at, item.player_id, str(item.capture_id), item.event_index))
    result: list[MarketEvent] = []
    consumed: set[tuple[UUID, int]] = set()
    for seed in valid:
        key = (seed.capture_id, seed.event_index)
        if key in consumed:
            continue
        group = [item for item in valid
                 if (item.capture_id, item.event_index) not in consumed
                 and seed.observed_at <= item.observed_at <= seed.observed_at + RANGE_CLUSTER_WINDOW]
        if len({(item.capture_id, item.event_index) for item in group}) >= RANGE_CLUSTER_MIN_EVENTS:
            group_keys = {(item.capture_id, item.event_index) for item in group}
            consumed.update(group_keys)
            evidence = tuple(EventEvidence("range_bound_change_coins", None,
                                           abs(item.minimum_change) + abs(item.maximum_change),
                                           item.observed_at, f"{item.capture_id}:{item.event_index}",
                                           f"Player {item.player_id}; source provides no platform identity.")
                            for item in group)
            result.append(_event(
                kind="PRICE_RANGE_EVENT",
                identity="range-cluster|" + "|".join(sorted(f"{cid}:{idx}" for cid, idx in group_keys)),
                platform=None, platforms=(), start=min(item.observed_at for item in group),
                end=max(item.observed_at for item in group), detected=cutoff,
                direction="neutral", magnitude=float(len(group)), magnitude_unit="range_events",
                severity="high" if len(group) >= 5 else "moderate", confidence=50,
                quality="moderate", sufficiency="three_or_more_changes_within_30m",
                evidence=evidence,
            ))
        else:
            consumed.add(key)
            direction: Direction = "neutral"
            ratios = [abs(seed.minimum_change) / 50_000,
                      abs(seed.maximum_change) / 50_000]
            if seed.minimum_change_percent is not None:
                ratios.append(abs(seed.minimum_change_percent) / 25)
            if seed.maximum_change_percent is not None:
                ratios.append(abs(seed.maximum_change_percent) / 25)
            strength = max(ratios)
            result.append(_event(
                kind="PRICE_RANGE_EVENT", identity=f"{seed.capture_id}|{seed.event_index}",
                platform=None, platforms=(), start=seed.observed_at, end=seed.observed_at,
                detected=cutoff, direction=direction,
                magnitude=strength, magnitude_unit="trigger_multiple",
                severity="high" if _at_least(strength, 3)
                else "moderate" if _at_least(strength, 2) else "low",
                confidence=45,
                quality="low", sufficiency="single_source_event_platform_unknown",
                evidence=(EventEvidence("minimum_bound_change", None, seed.minimum_change,
                                        seed.observed_at, f"{seed.capture_id}:{seed.event_index}",
                                        f"New minimum: {seed.new_min}."),
                          EventEvidence("maximum_bound_change", None, seed.maximum_change,
                                        seed.observed_at, f"{seed.capture_id}:{seed.event_index}",
                                        f"New maximum: {seed.new_max}.")),
            ))
    return tuple(sorted(result, key=lambda item: (item.start_time, str(item.event_id))))


def _platform_regime(
    platform: str, points: list[MarketIndexHistoryPoint], as_of: datetime,
    shocks: tuple[MarketEvent, ...],
) -> tuple[Regime, DataQuality, tuple[EventEvidence, ...]]:
    cutoff = _utc(as_of, "as_of")
    latest_candidates = [item for item in points if _utc(item.observed_at, "market observed_at") <= cutoff]
    latest = latest_candidates[-1] if latest_candidates else None
    if latest is None:
        return "INSUFFICIENT_HISTORY", "insufficient", ()
    if cutoff - _utc(latest.observed_at, "market observed_at") > MAX_REGIME_AGE:
        return "STALE_DATA", "low", ()
    if any(event.platform == platform and event.end_time <= cutoff for event in shocks):
        shock = next(event for event in shocks if event.platform == platform and event.end_time <= cutoff)
        return "SHOCK", shock.data_quality, shock.supporting_evidence
    three_hour = _return(points, cutoff, timedelta(hours=3))
    one_hour = _return(points, cutoff, timedelta(hours=1))
    if three_hour is None or one_hour is None:
        return "INSUFFICIENT_HISTORY", "insufficient", ()
    hourly_returns: list[float] = []
    for index in range(1, 7):
        measured = _return(points, cutoff - timedelta(hours=index - 1), timedelta(hours=1))
        if measured is not None:
            hourly_returns.append(measured[0])
    evidence = (
        EventEvidence("3h_index_return_percent", platform, three_hour[0], three_hour[2],
                      "market-index", "Direction uses the three-hour return and must agree with the latest one-hour return."),
        EventEvidence("1h_index_return_percent", platform, one_hour[0], one_hour[2],
                      "market-index", "Short-window direction confirmation."),
    )
    if _at_least(abs(three_hour[0]), REGIME_BULL_BEAR_TRIGGER_PERCENT) and three_hour[0] * one_hour[0] > 0:
        return ("BULLISH" if three_hour[0] > 0 else "BEARISH"), "high", evidence
    if len(hourly_returns) >= 4:
        avg_abs = sum(abs(value) for value in hourly_returns) / len(hourly_returns)
        # Persistently large hourly moves are high volatility; one isolated
        # spike is separately labelled SHOCK above.
        if _at_least(avg_abs, HIGH_VOLATILITY_AVG_ABS_HOURLY_RETURN_PERCENT):
            return "HIGH_VOLATILITY", "moderate", evidence
    else:
        avg_abs = None
    if avg_abs is not None:
        if (_at_most(abs(three_hour[0]), REGIME_CALM_LIMIT_PERCENT)
                and _at_most(avg_abs, CALM_AVG_ABS_HOURLY_RETURN_LIMIT_PERCENT)):
            return "CALM", "high", evidence
    return "TRANSITION", "moderate", evidence


def classify_market_regime(
    features: MarketFeatures,
    market_history: tuple[MarketIndexHistoryPoint, ...],
    *,
    as_of: datetime,
    shocks: tuple[MarketEvent, ...] = (),
) -> MarketRegimeAnalysis:
    cutoff = _utc(as_of, "as_of")
    if _utc(features.as_of, "market feature as_of") > cutoff:
        raise ValueError("market features must not be from after as_of")
    if any(_utc(item.as_of, "platform feature as_of") > cutoff for item in features.platforms):
        raise ValueError("platform market features must not be from after as_of")
    grouped = _visible_history(market_history, cutoff)
    platform_states: list[RegimePlatform] = []
    previous_values: list[Regime] = []
    for platform in ("pc", "ps"):
        invalid_quality = bool(features.quality.invalid_quality_capture_count
                               or features.quality.parser_error_capture_count)
        candidate, quality, evidence = (
            ("INSUFFICIENT_HISTORY", "low", ()) if invalid_quality
            else _platform_regime(platform, grouped[platform], cutoff, shocks)
        )
        if quality == "high" and _market_quality(features) == "moderate":
            quality = "moderate"
        confirmation_at = cutoff - REGIME_CONFIRMATION_AGE
        confirmation, _, confirmation_evidence = (
            ("INSUFFICIENT_HISTORY", "low", ()) if invalid_quality
            else _platform_regime(platform, grouped[platform], confirmation_at, ())
        )
        previous_at = cutoff - REGIME_CONFIRMATION_AGE * 2
        previous, _, previous_evidence = (
            ("INSUFFICIENT_HISTORY", "low", ()) if invalid_quality
            else _platform_regime(platform, grouped[platform], previous_at, ())
        )
        # Directional/calm regimes need confirmation at both evaluation times.
        # Otherwise report TRANSITION instead of allowing rapid flip-flops.
        stable_states: set[Regime] = {"CALM", "BULLISH", "BEARISH", "HIGH_VOLATILITY"}
        current = candidate
        if candidate in stable_states and confirmation != candidate:
            current = "TRANSITION"
        if candidate == "SHOCK":
            previous = confirmation
        changed_at = cutoff if current != previous and current not in {"INSUFFICIENT_HISTORY", "STALE_DATA", "TRANSITION"} else None
        confidence = {"high": 75, "moderate": 55, "low": 30, "insufficient": None}[quality]
        platform_states.append(RegimePlatform(
            platform=platform, state=current, previous_state=previous, changed_at=changed_at,
            confidence=confidence, data_quality=quality, evidence=evidence + tuple(
                item for item in (*confirmation_evidence, *previous_evidence) if item not in evidence
            ),
        ))
        previous_values.append(previous)

    states = [item.state for item in platform_states]
    if states[0] == states[1] == "SHOCK":
        current_global: Regime = "SHOCK"
    elif "INSUFFICIENT_HISTORY" in states:
        current_global = "INSUFFICIENT_HISTORY"
    elif "STALE_DATA" in states:
        current_global = "STALE_DATA"
    elif states[0] == states[1]:
        current_global = states[0]
    else:
        current_global = "TRANSITION"
    previous_global: Regime = previous_values[0] if previous_values[0] == previous_values[1] else "TRANSITION"
    quality: DataQuality = (
        ("low" if any(item.data_quality == "low" for item in platform_states) else "insufficient")
        if current_global == "INSUFFICIENT_HISTORY"
        else "low" if current_global == "STALE_DATA"
        else "high" if platform_states[0].data_quality == platform_states[1].data_quality == "high"
        else "moderate"
    )
    changed_at = cutoff if current_global != previous_global and current_global not in {
        "INSUFFICIENT_HISTORY", "STALE_DATA", "TRANSITION"
    } else None
    valid_confidences = [item.confidence for item in platform_states if item.confidence is not None]
    confidence = min(valid_confidences) if valid_confidences else None
    evidence = tuple(item for state in platform_states for item in state.evidence)
    status = "available" if current_global not in {"INSUFFICIENT_HISTORY", "STALE_DATA"} else current_global.lower()
    return MarketRegimeAnalysis(cutoff, current_global, previous_global, changed_at, confidence,
                                quality, status, tuple(platform_states), evidence)


def detect_market_events(
    features: MarketFeatures,
    market_history: tuple[MarketIndexHistoryPoint, ...],
    anomalies: tuple[MarketAnomaly, ...],
    price_ranges: tuple[PriceRangeChangeFeature, ...],
    *,
    as_of: datetime,
) -> tuple[MarketEvent, ...]:
    cutoff = _utc(as_of, "as_of")
    if _utc(features.as_of, "market feature as_of") > cutoff:
        raise ValueError("market features must not be from after as_of")
    if any(_utc(item.as_of, "platform feature as_of") > cutoff for item in features.platforms):
        raise ValueError("platform market features must not be from after as_of")
    grouped = _visible_history(market_history, cutoff)
    shocks = _shock_events(features, grouped, cutoff)
    wide = _wide_move_events(features, grouped, cutoff)
    market_anomalies = [item for item in anomalies
                        if item.anomaly_type == "MARKET_ANOMALY"
                        and _utc(item.detected_at, "anomaly detected_at") <= cutoff
                        and _anomaly_source_time(item, cutoff) is not None]

    def add_m32_evidence(event: MarketEvent) -> MarketEvent:
        corroborating = [item for item in market_anomalies
                         if item.platform == event.platform
                         or (event.platform is None and item.platform in event.platforms_involved)]
        extra = tuple(
            EventEvidence(f"M3.2:{item.primary_metric}", item.platform, item.actual_value,
                          _anomaly_source_time(item, cutoff), str(item.anomaly_id),
                          "Corroborating deterministic M3.2 market anomaly; it does not establish cause.")
            for item in corroborating
        )
        if not extra:
            return event
        evidence = tuple(sorted((*event.supporting_evidence, *extra),
                                key=lambda item: (_utc(item.observed_at, "evidence timestamp"),
                                                  item.metric, item.platform or "")))
        timestamps = tuple(sorted({_utc(item.observed_at, "evidence timestamp") for item in evidence}))
        return replace(event, supporting_evidence=evidence, source_timestamps=timestamps)

    shocks = [add_m32_evidence(item) for item in shocks]
    wide = [add_m32_evidence(item) for item in wide]
    ranges = detect_price_range_events(price_ranges, as_of=cutoff)
    clusters = detect_anomaly_clusters(anomalies, as_of=cutoff)
    regimes = classify_market_regime(features, market_history, as_of=cutoff, shocks=tuple(shocks))
    regime_events: list[MarketEvent] = []
    for platform in regimes.platforms:
        if platform.changed_at is not None and platform.state != platform.previous_state:
            regime_events.append(_event(
                kind="MARKET_REGIME_CHANGE",
                identity=f"{platform.platform}|{platform.previous_state}|{platform.state}|{cutoff.isoformat()}",
                platform=platform.platform, platforms=(platform.platform,),
                start=cutoff - REGIME_CONFIRMATION_AGE, end=cutoff, detected=cutoff,
                direction="bullish" if platform.state == "BULLISH" else "bearish" if platform.state == "BEARISH" else "neutral",
                magnitude=None, magnitude_unit=None, severity="moderate", confidence=70,
                quality=platform.data_quality, sufficiency="two_point_30m_hysteresis_confirmation",
                current_regime=platform.state, previous_regime=platform.previous_state,
                evidence=platform.evidence,
            ))
    all_events = [*wide, *shocks, *ranges, *clusters, *regime_events]
    # A possible external event is a conjunction of internal observations only.
    # Its name and evidence explicitly state that cause is unknown.
    for shock in shocks:
        matching_clusters = [item for item in clusters if item.platform == shock.platform
                             and abs(item.start_time - shock.end_time) <= timedelta(minutes=30)]
        if matching_clusters:
            evidence = shock.supporting_evidence + tuple(
                item for cluster in matching_clusters for item in cluster.supporting_evidence
            )
            all_events.append(_event(
                kind="POSSIBLE_EXTERNAL_EVENT",
                identity=f"{shock.platform}|{shock.event_id}|" + "|".join(str(item.event_id) for item in matching_clusters),
                platform=shock.platform, platforms=(shock.platform,), start=min(item.start_time for item in matching_clusters),
                end=shock.end_time, detected=cutoff, direction=shock.direction,
                magnitude=shock.magnitude, magnitude_unit="percent", severity="high",
                confidence=min(shock.confidence or 0, max(item.confidence or 0 for item in matching_clusters)),
                quality=shock.data_quality, sufficiency="internal_shock_plus_anomaly_cluster",
                evidence=evidence, current_regime="SHOCK", external=True,
            ))
    return tuple(sorted(all_events, key=lambda item: (item.start_time, item.event_type,
                                                       item.platform or "", str(item.event_id))))


__all__ = [
    "DataQuality", "Direction", "EventEvidence", "EventType", "MarketEvent",
    "MarketRegimeAnalysis", "Regime", "RegimePlatform", "Severity",
    "classify_market_regime", "detect_anomaly_clusters", "detect_market_events",
    "detect_price_range_events",
]
