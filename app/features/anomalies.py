"""Transparent, deterministic anomaly rules over M3.1 feature results.

Thresholds below are conservative screening rules for this POC, not calibrated
statistical significance thresholds. Confidence is reported separately from
magnitude and is capped when only short history is available.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Literal
from uuid import UUID, NAMESPACE_URL, uuid5

from app.features.market import (
    MarketFeatures,
    PlayerMarketFeatures,
    PriceRangeChangeFeature,
    WindowChange,
)


AnomalyType = Literal[
    "PRICE_LEVEL_ANOMALY",
    "PRICE_MOVE_ANOMALY",
    "RELATIVE_MARKET_ANOMALY",
    "PRICE_RANGE_ANOMALY",
    "MARKET_ANOMALY",
]
Severity = Literal["low", "medium", "high"]
CheckStatus = Literal[
    "anomaly", "normal", "insufficient_history", "insufficient_quality", "stale_data"
]
AnalysisStatus = Literal[
    "anomaly", "normal", "insufficient_history", "insufficient_quality", "stale_data"
]

# Screening thresholds, expressed in market terms. They are deliberately
# labelled heuristic: M3.1 does not persist enough history to calibrate tails.
LEVEL_MEDIAN_DEVIATION_PERCENT = 25.0
LEVEL_Z_SCORE_THRESHOLD = 3.0
MOVE_THRESHOLDS_PERCENT = {"5m": 8.0, "15m": 12.0, "1h": 20.0, "3h": 35.0, "24h": 60.0}
RELATIVE_DIVERGENCE_PERCENT = 15.0
RELATIVE_OPPOSING_MIN_PERCENT = 5.0
MARKET_INDEX_THRESHOLDS_PERCENT = {"5m": 3.0, "15m": 5.0, "1h": 8.0, "3h": 12.0, "24h": 20.0}
MARKET_MOMENTUM_THRESHOLD_PERCENT = 5.0
RANGE_CHANGE_THRESHOLD_PERCENT = 25.0
RANGE_CHANGE_THRESHOLD_COINS = 50_000
RANGE_RECENCY = timedelta(hours=3)
MIN_LEVEL_OBSERVATIONS = 6  # current point plus five historical baselines
MIN_MOVE_OBSERVATIONS = 2
MIN_RELATIVE_MARKET_OBSERVATIONS = 2
MIN_MARKET_OBSERVATIONS = 2
MAX_RELATIVE_TIMESTAMP_SKEW = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class AnomalyEvidence:
    metric: str
    window: str | None
    actual_value: float | int | None
    reference_value: float | int | None
    threshold: float | int | None
    observed_at: datetime
    note: str


@dataclass(frozen=True, slots=True)
class MarketAnomaly:
    anomaly_id: UUID
    anomaly_type: AnomalyType
    player_id: str | None
    platform: str | None
    detected_at: datetime
    anomaly_score: int
    severity: Severity
    confidence: int
    confidence_status: Literal["weak", "moderate", "strong"]
    primary_metric: str
    baseline_value: float | int | None
    actual_value: float | int | None
    deviation: float | int | None
    supporting_evidence: tuple[AnomalyEvidence, ...]
    feature_timestamps: tuple[datetime, ...]
    data_sufficiency: Literal["heuristic", "statistical_baseline", "single_event"]


@dataclass(frozen=True, slots=True)
class AnomalyCheck:
    anomaly_type: AnomalyType
    status: CheckStatus
    reason: str


@dataclass(frozen=True, slots=True)
class AnomalyAnalysis:
    analyzed_at: datetime
    status: AnalysisStatus
    player_id: str | None
    platform: str | None
    anomalies: tuple[MarketAnomaly, ...]
    checks: tuple[AnomalyCheck, ...]


def _aware(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _assert_not_future(timestamps: tuple[datetime, ...], as_of: datetime) -> None:
    cutoff = _aware(as_of, "as_of")
    if any(_aware(value, "feature timestamp") > cutoff for value in timestamps):
        raise ValueError("feature timestamps must be at or before as_of")


def _player_feature_timestamps(features: PlayerMarketFeatures) -> tuple[datetime, ...]:
    return tuple(features.observation_timestamps_24h) + tuple(
        timestamp
        for timestamp in (
            features.latest_observed_at,
            *(item.baseline_observed_at for item in features.window_changes),
        )
        if timestamp is not None
    )


def _score(ratio: float) -> int:
    """A trigger maps to 25; 2x/3x/4x map to medium/high/capped magnitude."""
    if ratio != ratio:  # NaN is invalid magnitude, never a scoreable anomaly.
        return 0
    if not isfinite(ratio):
        return 100 if ratio > 0 else 0
    return max(0, min(100, round(25 * ratio)))


def _severity(score: int) -> Severity:
    if score >= 75:
        return "high"
    if score >= 50:
        return "medium"
    return "low"


def _confidence(
    observations: int,
    minimum: int,
    *,
    quality_penalty: int = 0,
    confidence_cap: int = 90,
) -> int:
    # At the minimum sample count evidence is intentionally weak. More history
    # raises confidence; bad capture quality lowers it without changing magnitude.
    return max(0, min(confidence_cap, 25 + max(0, observations - minimum) * 5 - quality_penalty))


def _confidence_status(value: int) -> Literal["weak", "moderate", "strong"]:
    if value >= 75:
        return "strong"
    if value >= 50:
        return "moderate"
    return "weak"


def _anomaly(
    *,
    anomaly_type: AnomalyType,
    detected_at: datetime,
    player_id: str | None,
    platform: str | None,
    score: int,
    confidence: int,
    primary_metric: str,
    baseline: float | int | None,
    actual: float | int | None,
    deviation: float | int | None,
    evidence: tuple[AnomalyEvidence, ...],
    data_sufficiency: Literal["heuristic", "statistical_baseline", "single_event"],
    identity: str,
    feature_timestamps: tuple[datetime, ...] = (),
) -> MarketAnomaly:
    times = tuple(sorted(
        {_aware(item.observed_at, "evidence observed_at") for item in evidence}
        | {_aware(item, "feature timestamp") for item in feature_timestamps}
    ))
    stable_key = "|".join((anomaly_type, player_id or "", platform or "", identity))
    return MarketAnomaly(
        anomaly_id=uuid5(NAMESPACE_URL, "fc27-market-ai:anomaly:" + stable_key),
        anomaly_type=anomaly_type,
        player_id=player_id,
        platform=platform,
        detected_at=_aware(detected_at, "detected_at"),
        anomaly_score=score,
        severity=_severity(score),
        confidence=confidence,
        confidence_status=_confidence_status(confidence),
        primary_metric=primary_metric,
        baseline_value=baseline,
        actual_value=actual,
        deviation=deviation,
        supporting_evidence=evidence,
        feature_timestamps=times,
        data_sufficiency=data_sufficiency,
    )


def _check_status(anomalies: list[MarketAnomaly], insufficient: list[AnomalyCheck]) -> AnalysisStatus:
    if anomalies:
        return "anomaly"
    if insufficient and all(item.status in {"insufficient_history", "insufficient_quality", "stale_data"} for item in insufficient):
        if any(item.status == "insufficient_quality" for item in insufficient):
            return "insufficient_quality"
        if any(item.status == "stale_data" for item in insufficient):
            return "stale_data"
        return "insufficient_history"
    return "normal"


def _quality_penalty(features: PlayerMarketFeatures) -> int:
    quality = features.quality
    return min(45, quality.invalid_quality_capture_count * 15
               + quality.parser_error_capture_count * 15
               + (10 if quality.conflicting_timestamp_count else 0)
               + min(10, quality.rejected_row_count)
               + min(10, quality.null_price_count * 2)
               + min(10, quality.inconsistent_timestamp_count * 5)
               + min(15, quality.missing_interval_count * 5))


def _range_strength(item: PriceRangeChangeFeature) -> tuple[float, str, int, int, float]:
    candidates: list[tuple[float, str, int, int, float]] = []
    if item.minimum_change_percent is not None:
        candidates.append((abs(item.minimum_change_percent) / RANGE_CHANGE_THRESHOLD_PERCENT,
                           "minimum_bound_change", item.old_min, item.new_min,
                           item.minimum_change_percent))
    if item.maximum_change_percent is not None:
        candidates.append((abs(item.maximum_change_percent) / RANGE_CHANGE_THRESHOLD_PERCENT,
                           "maximum_bound_change", item.old_max, item.new_max,
                           item.maximum_change_percent))
    candidates.append((abs(item.minimum_change) / RANGE_CHANGE_THRESHOLD_COINS,
                       "minimum_bound_change_coins", item.old_min, item.new_min,
                       item.minimum_change))
    candidates.append((abs(item.maximum_change) / RANGE_CHANGE_THRESHOLD_COINS,
                       "maximum_bound_change_coins", item.old_max, item.new_max,
                       item.maximum_change))
    return max(candidates, key=lambda candidate: candidate[0])


def detect_player_anomalies(
    features: PlayerMarketFeatures,
    *,
    market: MarketFeatures | None = None,
    price_ranges: tuple[PriceRangeChangeFeature, ...] = (),
) -> AnomalyAnalysis:
    as_of = _aware(features.as_of, "as_of")
    _assert_not_future(_player_feature_timestamps(features), as_of)
    player_id, platform = features.player_id, features.platform
    found: list[MarketAnomaly] = []
    checks: list[AnomalyCheck] = []
    penalty = _quality_penalty(features)
    fresh = features.is_stale is False
    valid_quality = features.quality.latest_capture_quality_valid is not False

    # Level anomaly uses prior-only median and z-score baselines. It requires
    # five earlier observations; the current value is never in its baseline.
    if features.latest_price is None or features.latest_observed_at is None:
        checks.append(AnomalyCheck("PRICE_LEVEL_ANOMALY", "insufficient_history", "No priced observation is available."))
    elif not fresh:
        checks.append(AnomalyCheck("PRICE_LEVEL_ANOMALY", "stale_data", "Latest price is stale."))
    elif not valid_quality:
        checks.append(AnomalyCheck("PRICE_LEVEL_ANOMALY", "insufficient_quality", "Latest capture quality is invalid."))
    elif features.rolling_24h.observation_count < MIN_LEVEL_OBSERVATIONS:
        checks.append(AnomalyCheck("PRICE_LEVEL_ANOMALY", "insufficient_history", "Requires at least six priced observations in 24h."))
    else:
        rolling = features.rolling_24h
        deviations: list[tuple[float, str, float | None, float, float, str]] = []
        if rolling.distance_from_prior_median_percent is not None:
            ratio = abs(rolling.distance_from_prior_median_percent) / LEVEL_MEDIAN_DEVIATION_PERCENT
            deviations.append((ratio, "distance_from_prior_median_percent", rolling.prior_median,
                               features.latest_price, rolling.distance_from_prior_median_percent,
                               f"Median deviation threshold is {LEVEL_MEDIAN_DEVIATION_PERCENT:.0f}%."))
        if rolling.z_score_status == "available" and rolling.z_score is not None:
            ratio = abs(rolling.z_score) / LEVEL_Z_SCORE_THRESHOLD
            deviations.append((ratio, "prior_history_z_score", None, features.latest_price,
                               rolling.z_score,
                               f"Prior-only z-score threshold is {LEVEL_Z_SCORE_THRESHOLD:.1f}."))
        peak = max(deviations, default=None, key=lambda item: item[0])
        if peak is not None and peak[0] >= 1:
            score = _score(peak[0])
            evidence = tuple(
                AnomalyEvidence(metric=name, window="24h", actual_value=deviation,
                                reference_value=reference,
                                threshold=LEVEL_MEDIAN_DEVIATION_PERCENT if name.startswith("distance") else LEVEL_Z_SCORE_THRESHOLD,
                                observed_at=features.latest_observed_at, note=note)
                for _, name, reference, _, deviation, note in deviations
            )
            found.append(_anomaly(
                anomaly_type="PRICE_LEVEL_ANOMALY", detected_at=as_of, player_id=player_id,
                platform=platform, score=score,
                confidence=_confidence(features.rolling_24h.observation_count,
                                        MIN_LEVEL_OBSERVATIONS, quality_penalty=penalty),
                primary_metric=peak[1], baseline=peak[2], actual=peak[3],
                deviation=peak[4], evidence=evidence,
                data_sufficiency=("statistical_baseline" if peak[1] == "prior_history_z_score"
                                  else "heuristic"),
                identity=f"{features.latest_observed_at.isoformat()}|24h",
                feature_timestamps=features.observation_timestamps_24h,
            ))
            checks.append(AnomalyCheck("PRICE_LEVEL_ANOMALY", "anomaly", "Historical level exceeded a documented screening threshold."))
        else:
            checks.append(AnomalyCheck("PRICE_LEVEL_ANOMALY", "normal", "Available level measures did not exceed thresholds."))

    # Movement anomalies use M3.1's window deltas. Select the strongest
    # normalized window once so correlated windows are not counted twice.
    available_moves = [
        item for item in features.window_changes
        if item.status == "available" and item.percentage_change is not None
        and item.window in MOVE_THRESHOLDS_PERCENT
    ]
    if not valid_quality:
        checks.append(AnomalyCheck("PRICE_MOVE_ANOMALY", "insufficient_quality", "Latest capture quality is invalid."))
    elif not features.window_changes or not available_moves:
        move_status: CheckStatus = "stale_data" if features.is_stale else "insufficient_history"
        checks.append(AnomalyCheck("PRICE_MOVE_ANOMALY", move_status, "No usable movement window is available."))
    elif features.quality.priced_observation_count < MIN_MOVE_OBSERVATIONS:
        checks.append(AnomalyCheck("PRICE_MOVE_ANOMALY", "insufficient_history", "Requires two distinct priced observations."))
    else:
        normalized = [
            (abs(item.percentage_change or 0) / MOVE_THRESHOLDS_PERCENT[item.window], item)
            for item in available_moves
        ]
        ratio, strongest = max(normalized, key=lambda item: item[0])
        if ratio >= 1:
            score = _score(ratio)
            assert features.latest_observed_at is not None
            evidence = tuple(
                evidence_item
                for ratio_value, item in normalized if ratio_value >= 1
                for evidence_item in (
                    AnomalyEvidence("price_baseline_observation", item.window, None, None, None,
                                    item.baseline_observed_at or features.latest_observed_at,
                                    "Baseline used for the return."),
                    AnomalyEvidence("price_return_percent", item.window, item.percentage_change, 0,
                                    MOVE_THRESHOLDS_PERCENT[item.window], features.latest_observed_at,
                                    "Heuristic move screen; not a significance test."),
                )
            )
            found.append(_anomaly(
                anomaly_type="PRICE_MOVE_ANOMALY", detected_at=as_of, player_id=player_id,
                platform=platform, score=score,
                confidence=_confidence(features.quality.priced_observation_count,
                                        MIN_MOVE_OBSERVATIONS, quality_penalty=penalty),
                primary_metric=f"{strongest.window}_return_percent",
                baseline=None, actual=strongest.percentage_change,
                deviation=strongest.percentage_change, evidence=evidence,
                data_sufficiency="heuristic",
                identity=f"{features.latest_observed_at.isoformat()}|{strongest.window}",
            ))
            checks.append(AnomalyCheck("PRICE_MOVE_ANOMALY", "anomaly", "A window move exceeded its heuristic threshold."))
        else:
            checks.append(AnomalyCheck("PRICE_MOVE_ANOMALY", "normal", "Available movement windows are within thresholds."))

    # Relative divergence compares like-for-like M3.1 price and platform-index
    # windows and requires both series to have a valid baseline.
    if market is not None:
        if _aware(market.as_of, "market as_of") > as_of:
            raise ValueError("market feature timestamp must be at or before as_of")
        for market_platform in market.platforms:
            if _aware(market_platform.as_of, "platform as_of") > as_of:
                raise ValueError("platform feature timestamp must be at or before as_of")
            _assert_not_future(
                tuple(change.baseline_observed_at for change in market_platform.index_changes
                      if change.baseline_observed_at is not None), as_of
            )
            if market_platform.freshness_seconds is not None:
                _assert_not_future((market_platform.as_of - timedelta(
                    seconds=market_platform.freshness_seconds
                ),), as_of)
    platform_market = next((item for item in market.platforms if item.platform == platform), None) if market else None
    market_changes = {item.window: item for item in platform_market.index_changes} if platform_market else {}
    relative_candidates: list[tuple[float, WindowChange, WindowChange, float]] = []
    player_latest_at = features.latest_observed_at
    market_latest_at = (
        platform_market.as_of - timedelta(seconds=platform_market.freshness_seconds)
        if platform_market is not None and platform_market.freshness_seconds is not None
        else None
    )

    def timestamps_aligned(player_move: WindowChange, index_move: WindowChange) -> bool:
        return not (
            player_move.baseline_observed_at is None
            or index_move.baseline_observed_at is None
            or player_latest_at is None
            or market_latest_at is None
            or abs(player_move.baseline_observed_at - index_move.baseline_observed_at) > MAX_RELATIVE_TIMESTAMP_SKEW
            or abs(player_latest_at - market_latest_at) > MAX_RELATIVE_TIMESTAMP_SKEW
        )

    for player_move in available_moves:
        index_move = market_changes.get(player_move.window)
        if index_move is None or index_move.status != "available" or index_move.percentage_change is None:
            continue
        if not timestamps_aligned(player_move, index_move):
            continue
        card_return = player_move.percentage_change or 0.0
        market_return = index_move.percentage_change
        divergence = card_return - market_return
        opposed = (card_return * market_return < 0
                   and abs(card_return) >= RELATIVE_OPPOSING_MIN_PERCENT
                   and abs(market_return) >= RELATIVE_OPPOSING_MIN_PERCENT)
        if abs(divergence) >= RELATIVE_DIVERGENCE_PERCENT or opposed:
            opposition_ratio = min(abs(card_return), abs(market_return)) / RELATIVE_OPPOSING_MIN_PERCENT
            relative_candidates.append((max(abs(divergence) / RELATIVE_DIVERGENCE_PERCENT,
                                            opposition_ratio if opposed else 0),
                                        player_move, index_move, divergence))
    if not valid_quality:
        checks.append(AnomalyCheck("RELATIVE_MARKET_ANOMALY", "insufficient_quality", "Latest player capture quality is invalid."))
    elif features.is_stale or (platform_market is not None and platform_market.is_stale):
        checks.append(AnomalyCheck("RELATIVE_MARKET_ANOMALY", "stale_data", "Player or market-index series is stale."))
    elif not relative_candidates:
        has_aligned = any(
            (market_changes.get(item.window) is not None
             and market_changes[item.window].status == "available"
             and market_changes[item.window].percentage_change is not None)
            and timestamps_aligned(item, market_changes[item.window])
            for item in available_moves
        )
        status: CheckStatus = "normal" if has_aligned else "insufficient_history"
        checks.append(AnomalyCheck("RELATIVE_MARKET_ANOMALY", status,
                                   "No aligned usable player/index window exceeded divergence criteria."))
    else:
        ratio, card_move, index_move, divergence = max(relative_candidates, key=lambda item: item[0])
        score = _score(ratio)
        used_count = min(features.quality.priced_observation_count,
                         platform_market.observation_count_24h if platform_market else 0)
        evidence = (
                AnomalyEvidence("card_return_baseline", card_move.window, None, None, None,
                                card_move.baseline_observed_at or as_of,
                                "Player return baseline."),
                AnomalyEvidence("card_return_percent", card_move.window, card_move.percentage_change,
                                0, None, features.latest_observed_at or as_of,
                                "Player return in the same window."),
                AnomalyEvidence("market_index_baseline", index_move.window, None, None, None,
                                index_move.baseline_observed_at or as_of,
                                "Market-index return baseline."),
                AnomalyEvidence("market_index_return_percent", index_move.window, index_move.percentage_change,
                                0, None, market_latest_at or as_of,
                                "Platform market-index return in the same window."),
                AnomalyEvidence("return_divergence_percent", card_move.window, divergence,
                                0, RELATIVE_DIVERGENCE_PERCENT, as_of,
                                "Heuristic divergence screen; opposing moves can also trigger when both returns are at least 5%."),
        )
        found.append(_anomaly(
                anomaly_type="RELATIVE_MARKET_ANOMALY", detected_at=as_of, player_id=player_id,
                platform=platform, score=score,
                confidence=_confidence(used_count, MIN_RELATIVE_MARKET_OBSERVATIONS,
                                        quality_penalty=penalty),
                primary_metric="return_divergence_percent", baseline=0,
                actual=divergence, deviation=divergence, evidence=evidence,
                data_sufficiency="heuristic",
                identity=f"{card_move.window}|{card_move.baseline_observed_at}|{features.latest_observed_at}",
        ))
        checks.append(AnomalyCheck("RELATIVE_MARKET_ANOMALY", "anomaly", "Card return diverged from the platform index."))

    recent_ranges = [
        item for item in price_ranges
        if timedelta(0) <= as_of - _aware(item.observed_at, "range observed_at") <= RANGE_RECENCY
    ]
    range_candidates: list[tuple[float, PriceRangeChangeFeature, str, int, int, float]] = []
    for item in recent_ranges:
        ratio, metric, baseline, actual, magnitude = _range_strength(item)
        if ratio >= 1:
            range_candidates.append((ratio, item, metric, baseline, actual, magnitude))
    if not range_candidates:
        checks.append(AnomalyCheck("PRICE_RANGE_ANOMALY", "normal" if price_ranges else "insufficient_history",
                                   "No recent price-range event exceeded its structural threshold."))
    else:
        ratio, item, metric, baseline, actual, magnitude = max(range_candidates, key=lambda candidate: candidate[0])
        score = _score(ratio)
        evidence = (
            AnomalyEvidence("minimum_bound_change", None, item.minimum_change,
                            item.old_min, RANGE_CHANGE_THRESHOLD_COINS, item.observed_at,
                            f"New minimum bound: {item.new_min}; percent change: {item.minimum_change_percent}."),
            AnomalyEvidence("maximum_bound_change", None, item.maximum_change,
                            item.old_max, RANGE_CHANGE_THRESHOLD_COINS, item.observed_at,
                            f"New maximum bound: {item.new_max}; percent change: {item.maximum_change_percent}."),
        )
        found.append(_anomaly(
            anomaly_type="PRICE_RANGE_ANOMALY", detected_at=as_of, player_id=player_id,
            platform=None, score=score, confidence=45, primary_metric=metric,
            baseline=baseline, actual=actual, deviation=magnitude,
            evidence=evidence, data_sufficiency="single_event",
            identity=f"{item.capture_id}|{item.event_index}|{metric}",
        ))
        checks.append(AnomalyCheck("PRICE_RANGE_ANOMALY", "anomaly", "A recent range event exceeded a structural threshold."))

    anomalies = sorted(found, key=lambda item: (-item.anomaly_score, item.anomaly_type, str(item.anomaly_id)))
    return AnomalyAnalysis(as_of, _check_status(anomalies, checks), player_id, platform,
                           tuple(anomalies), tuple(checks))


def detect_market_anomalies(
    features: MarketFeatures,
    *,
    price_ranges: tuple[PriceRangeChangeFeature, ...] = (),
) -> AnomalyAnalysis:
    as_of = _aware(features.as_of, "as_of")
    for platform in features.platforms:
        if _aware(platform.as_of, "platform as_of") > as_of:
            raise ValueError("platform feature timestamp must be at or before as_of")
        _assert_not_future(
            tuple(item.baseline_observed_at for item in platform.index_changes
                  if item.baseline_observed_at is not None)
            + tuple(item.baseline_observed_at for item in platform.momentum_changes
                    if item.baseline_observed_at is not None),
            as_of,
        )
        if platform.freshness_seconds is not None:
            latest_observed_at = platform.as_of - timedelta(seconds=platform.freshness_seconds)
            _assert_not_future((latest_observed_at,), as_of)
    found: list[MarketAnomaly] = []
    checks: list[AnomalyCheck] = []
    for platform in features.platforms:
        if platform.current_index is None:
            quality_status: CheckStatus = (
                "insufficient_quality"
                if features.quality.invalid_quality_capture_count or features.quality.parser_error_capture_count
                else "insufficient_history"
            )
            checks.append(AnomalyCheck("MARKET_ANOMALY", quality_status,
                                       f"No usable {platform.platform} market-index observation is available."))
            continue
        if platform.is_stale:
            checks.append(AnomalyCheck("MARKET_ANOMALY", "stale_data", f"{platform.platform} index is stale."))
            continue
        if platform.observation_count_24h < MIN_MARKET_OBSERVATIONS:
            checks.append(AnomalyCheck("MARKET_ANOMALY", "insufficient_history", f"{platform.platform} requires two observations."))
            continue
        candidates: list[tuple[float, str, float, float | None, datetime, datetime, str]] = []
        for change in platform.index_changes:
            threshold = MARKET_INDEX_THRESHOLDS_PERCENT.get(change.window)
            if change.status == "available" and change.percentage_change is not None and threshold:
                ratio = abs(change.percentage_change) / threshold
                if ratio >= 1:
                    candidates.append((ratio, f"{change.window}_index_return_percent",
                                       change.percentage_change, threshold,
                                       change.baseline_observed_at or as_of,
                                       platform.as_of - timedelta(seconds=platform.freshness_seconds or 0),
                                       "Heuristic index-move screen; not a significance test."))
        momentum = platform.current_momentum_percent
        if momentum is not None and abs(momentum) >= MARKET_MOMENTUM_THRESHOLD_PERCENT:
            observed_momentum_at = platform.as_of - timedelta(seconds=platform.freshness_seconds or 0)
            candidates.append((abs(momentum) / MARKET_MOMENTUM_THRESHOLD_PERCENT,
                               "current_momentum_percent", momentum,
                               MARKET_MOMENTUM_THRESHOLD_PERCENT, observed_momentum_at,
                               observed_momentum_at,
                               "Absolute source momentum threshold; not a calibrated tail probability."))
        if candidates:
            ratio, metric, actual, threshold, _, evidence_time, _ = max(candidates, key=lambda item: item[0])
            score = _score(ratio)
            evidence = tuple(
                item
                for _, name, value, limit, baseline_timestamp, actual_timestamp, detail in candidates
                for item in (
                    AnomalyEvidence(f"{name}_baseline", None, None, None, None,
                                    baseline_timestamp,
                                    "Baseline associated with the candidate measurement."),
                    AnomalyEvidence(name, None, value, 0, limit, actual_timestamp,
                                    detail),
                )
            )
            found.append(_anomaly(
                anomaly_type="MARKET_ANOMALY", detected_at=as_of, player_id=None,
                platform=platform.platform, score=score,
                confidence=_confidence(platform.observation_count_24h, MIN_MARKET_OBSERVATIONS,
                                        quality_penalty=min(45, features.quality.invalid_quality_capture_count * 15
                                                            + features.quality.parser_error_capture_count * 15
                                                            + min(10, features.quality.rejected_row_count)
                                                            + (10 if features.quality.conflicting_timestamp_count else 0)
                                                            + min(15, features.quality.missing_interval_count * 5))),
                primary_metric=metric,
                baseline=0 if metric.endswith("_index_return_percent") else None,
                actual=actual, deviation=actual,
                evidence=evidence, data_sufficiency="heuristic",
                identity=f"{platform.platform}|{metric}|{evidence_time.isoformat()}",
            ))
            checks.append(AnomalyCheck("MARKET_ANOMALY", "anomaly", f"{platform.platform} market movement exceeded a threshold."))
        else:
            checks.append(AnomalyCheck("MARKET_ANOMALY", "normal", f"{platform.platform} index and momentum were within thresholds."))

    # Global range anomalies retain the event's card identity and unknown platform.
    for item in price_ranges:
        if _aware(item.observed_at, "range observed_at") > as_of:
            continue
        age = as_of - _aware(item.observed_at, "range observed_at")
        if age < timedelta(0) or age > RANGE_RECENCY:
            continue
        ratio, metric, baseline, actual, magnitude = _range_strength(item)
        if ratio < 1:
            continue
        evidence = (
            AnomalyEvidence("minimum_bound_change", None, item.minimum_change, item.old_min,
                            RANGE_CHANGE_THRESHOLD_COINS, item.observed_at,
                            f"New minimum bound: {item.new_min}; percent change: {item.minimum_change_percent}."),
            AnomalyEvidence("maximum_bound_change", None, item.maximum_change, item.old_max,
                            RANGE_CHANGE_THRESHOLD_COINS, item.observed_at,
                            f"New maximum bound: {item.new_max}; percent change: {item.maximum_change_percent}."),
        )
        score = _score(ratio)
        found.append(_anomaly(
            anomaly_type="PRICE_RANGE_ANOMALY", detected_at=as_of, player_id=item.player_id,
            platform=None, score=score, confidence=45, primary_metric=metric,
            baseline=baseline, actual=actual, deviation=magnitude,
            evidence=evidence, data_sufficiency="single_event",
            identity=f"{item.capture_id}|{item.event_index}|{metric}",
        ))
    if not checks and not features.platforms:
        checks.append(AnomalyCheck("MARKET_ANOMALY", "insufficient_history", "No market-index observations are available."))
    if any(item.anomaly_type == "PRICE_RANGE_ANOMALY" for item in found):
        checks.append(AnomalyCheck("PRICE_RANGE_ANOMALY", "anomaly", "A recent range event exceeded a structural threshold."))
    elif price_ranges:
        checks.append(AnomalyCheck("PRICE_RANGE_ANOMALY", "normal", "No price-range event exceeded a structural threshold."))
    else:
        checks.append(AnomalyCheck("PRICE_RANGE_ANOMALY", "insufficient_history", "No price-range history is available."))
    anomalies = sorted(found, key=lambda item: (-item.anomaly_score, item.anomaly_type,
                                                  item.player_id or "", str(item.anomaly_id)))
    return AnomalyAnalysis(as_of, _check_status(anomalies, checks), None, None,
                           tuple(anomalies), tuple(checks))


def filter_anomalies(
    analysis: AnomalyAnalysis,
    *,
    minimum_score: int = 0,
    severity: Severity | None = None,
    anomaly_type: AnomalyType | None = None,
) -> AnomalyAnalysis:
    selected = tuple(
        item for item in analysis.anomalies
        if item.anomaly_score >= minimum_score
        and (severity is None or item.severity == severity)
        and (anomaly_type is None or item.anomaly_type == anomaly_type)
    )
    return AnomalyAnalysis(analysis.analyzed_at, analysis.status, analysis.player_id,
                           analysis.platform, selected, analysis.checks)


__all__ = [
    "AnomalyAnalysis", "AnomalyCheck", "AnomalyEvidence", "AnalysisStatus", "AnomalyType",
    "MarketAnomaly", "Severity", "detect_market_anomalies", "detect_player_anomalies",
    "filter_anomalies",
]
