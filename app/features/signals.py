"""Pure, deterministic M4.1 signal rules over M3 feature/anomaly/event contracts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from app.features.anomalies import (
    MOVE_THRESHOLDS_PERCENT,
    RELATIVE_DIVERGENCE_PERCENT,
    MarketAnomaly,
)
from app.features.events import MarketEvent, MarketRegimeAnalysis
from app.features.market import (
    MarketFeatures,
    PlayerMarketFeatures,
    PriceHistoryPoint,
    PriceRangeChangeFeature,
    WindowChange,
)


SignalType = Literal[
    "UNDERVALUED_DIP", "MOMENTUM_ENTRY", "MARKET_PANIC",
    "RANGE_CHANGE_OPPORTUNITY", "MARKET_RECOVERY", "RELATIVE_STRENGTH",
]
Action = Literal["BUY", "SELL", "WATCH", "AVOID"]
Risk = Literal["LOW", "MEDIUM", "HIGH", "UNKNOWN"]
Direction = Literal["up", "down", "flat", "unknown"]
TimeHorizon = Literal["VERY_SHORT", "SHORT", "MEDIUM", "LONG", "UNKNOWN"]
SignalStatus = Literal[
    "available", "no_signal", "insufficient_history", "insufficient_quality",
    "stale_data", "partial",
]

MIN_SIGNAL_OBSERVATIONS = 6
MAX_SIGNAL_AGE = timedelta(minutes=30)
BUY_SCORE = 75
BUY_CONFIDENCE = 60
WATCH_SCORE = 50


@dataclass(frozen=True, slots=True)
class SignalEvidence:
    metric: str
    platform: str | None
    value: float | int | str | None
    observed_at: datetime
    source_id: str | None
    note: str


@dataclass(frozen=True, slots=True)
class SignalCheck:
    signal_type: SignalType
    status: Literal["generated", "not_generated", "insufficient_history", "stale_data",
                    "insufficient_quality", "conflicting_evidence"]
    reason: str


@dataclass(frozen=True, slots=True)
class TradingSignal:
    signal_id: UUID
    signal_type: SignalType
    player_id: str | None
    platform: str | None
    action: Action
    score: int
    confidence: int
    risk: Risk
    current_price: int | None
    reference_price: float | None
    expected_direction: Direction
    expected_move_percent: float | None
    time_horizon: TimeHorizon
    entry_conditions: tuple[str, ...]
    invalidation_conditions: tuple[str, ...]
    evidence: tuple[SignalEvidence, ...]
    generated_at: datetime
    observed_at: datetime | None
    data_status: str
    reason: str


@dataclass(frozen=True, slots=True)
class SignalAnalysis:
    as_of: datetime
    status: SignalStatus
    player_id: str | None
    platform: str | None
    signals: tuple[TradingSignal, ...]
    checks: tuple[SignalCheck, ...]
    input_coverage: Literal["complete", "truncated"] = "complete"
    truncated_sources: tuple[str, ...] = ()


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _score(*, movement_ratio: float = 0, level_ratio: float = 0,
           context: int = 0, confirmation: int = 0,
           contradiction: int = 0, quality_penalty: int = 0) -> int:
    """Score = 25 + max(movement(0..30), level(0..25)) + context(0..25)
    + independent confirmation(0..20) - contradiction(0..30) - quality(0..25).
    Movement and level are correlated views of one card-price series, so only
    the stronger component contributes. Ratios use raw M3 evidence against
    that rule's trigger; M3.2 anomaly_score is intentionally not used.
    """
    movement = min(30, round(15 * max(0.0, movement_ratio - 1)))
    level = min(25, round(12.5 * max(0.0, level_ratio - 1)))
    context_points = max(0, min(25, context))
    confirmation_points = max(0, min(20, confirmation))
    contradiction_points = max(0, min(30, contradiction))
    quality_points = max(0, min(25, quality_penalty))
    return max(0, min(100, 25 + max(movement, level) + context_points + confirmation_points
                      - contradiction_points - quality_points))


def _move(anomalies: tuple[MarketAnomaly, ...], direction: Direction | None = None):
    candidates = []
    for anomaly in anomalies:
        if anomaly.anomaly_type != "PRICE_MOVE_ANOMALY" or anomaly.deviation is None:
            continue
        sign = "up" if anomaly.deviation > 0 else "down" if anomaly.deviation < 0 else "flat"
        if direction is not None and sign != direction:
            continue
        window = anomaly.primary_metric.split("_", 1)[0]
        threshold = MOVE_THRESHOLDS_PERCENT.get(window)
        if threshold is None:
            continue
        candidates.append((abs(float(anomaly.deviation)) / threshold, anomaly, window, sign))
    return max(candidates, key=lambda row: (row[0], row[2], str(row[1].anomaly_id)), default=None)


def _anomaly(anomalies: tuple[MarketAnomaly, ...], kind: str, sign: str | None = None):
    candidates = []
    for anomaly in anomalies:
        if anomaly.anomaly_type != kind or anomaly.deviation is None:
            continue
        direction = "up" if anomaly.deviation > 0 else "down" if anomaly.deviation < 0 else "flat"
        if sign is None or direction == sign:
            candidates.append(anomaly)
    return min(candidates, key=lambda item: (-abs(float(item.deviation or 0)), str(item.anomaly_id)),
               default=None)


def _level_ratio(item: MarketAnomaly | None) -> float:
    if item is None or item.deviation is None:
        return 0.0
    if item.primary_metric == "distance_from_prior_median_percent":
        return abs(float(item.deviation)) / 25.0
    if item.primary_metric == "prior_history_z_score":
        return abs(float(item.deviation)) / 3.0
    return 0.0


def _relative(anomalies: tuple[MarketAnomaly, ...], direction: str):
    return _anomaly(anomalies, "RELATIVE_MARKET_ANOMALY", direction)


def _window_for(anomaly: MarketAnomaly | None) -> str | None:
    return anomaly.primary_metric.split("_", 1)[0] if anomaly else None


def _horizon(window: str | None) -> TimeHorizon:
    if window in {"5m", "15m"}:
        return "VERY_SHORT"
    if window == "1h":
        return "SHORT"
    if window in {"3h", "24h"}:
        return "MEDIUM"
    return "UNKNOWN"


def _evidence_from_anomaly(anomaly: MarketAnomaly | None, platform: str | None = None) -> list[SignalEvidence]:
    if anomaly is None:
        return []
    return [SignalEvidence(
        item.metric, platform or anomaly.platform, item.actual_value, item.observed_at,
        str(anomaly.anomaly_id), item.note,
    ) for item in anomaly.supporting_evidence]


def _quality_penalty(features: PlayerMarketFeatures) -> int:
    q = features.quality
    return min(25, q.invalid_quality_capture_count * 12 + q.parser_error_capture_count * 12
               + q.conflicting_timestamp_count * 8 + min(q.rejected_row_count, 5)
               + min(5, q.missing_interval_count * 2)
               + (8 if q.latest_capture_quality_valid is False else 0))


def _confidence(features: PlayerMarketFeatures, *, independent: int = 0,
                contradiction: bool = False) -> int:
    count = features.quality.priced_observation_count
    depth = min(20, max(0, count - MIN_SIGNAL_OBSERVATIONS) * 2)
    age = features.freshness_seconds
    freshness = 20 if age is not None and age <= 300 else 15 if age is not None and age <= 900 else 5 if age is not None and age <= 1800 else 0
    penalty = _quality_penalty(features)
    conflict_penalty = 15 if contradiction else 0
    return max(0, min(90, 20 + depth + freshness + min(16, independent * 8)
                      - penalty - conflict_penalty))


def _platform_conflicts(regime: MarketRegimeAnalysis, platform: str) -> bool:
    current = next((item.state for item in regime.platforms if item.platform == platform), None)
    other_states = [item.state for item in regime.platforms if item.platform != platform
                    and item.state not in {"INSUFFICIENT_HISTORY", "STALE_DATA"}]
    return current not in {None, "INSUFFICIENT_HISTORY", "STALE_DATA"} and any(
        state != current for state in other_states
    )


def _risk(features: PlayerMarketFeatures, regime: str, *, independent: int,
          contradiction: bool = False, platform_unknown: bool = False) -> Risk:
    if platform_unknown:
        return "UNKNOWN"
    if (features.is_stale is not False or features.quality.priced_observation_count < MIN_SIGNAL_OBSERVATIONS
            or features.quality.latest_capture_quality_valid is False
            or features.quality.parser_error_capture_count or features.quality.conflicting_timestamp_count
            or regime in {"SHOCK", "HIGH_VOLATILITY", "STALE_DATA"} or contradiction):
        return "HIGH"
    if (features.quality.priced_observation_count >= 12 and (features.freshness_seconds or 0) <= 300
            and independent >= 2 and regime in {"BULLISH", "CALM"}
            and _quality_penalty(features) == 0):
        return "LOW"
    return "MEDIUM"


def _action(score: int, confidence: int, risk: Risk, *, eligible_to_buy: bool,
            contradiction: bool = False) -> Action:
    if contradiction:
        return "AVOID"
    if eligible_to_buy and score >= BUY_SCORE and confidence >= BUY_CONFIDENCE and risk in {"LOW", "MEDIUM"}:
        return "BUY"
    return "WATCH" if score >= WATCH_SCORE or eligible_to_buy else "AVOID"


def _make_signal(
    *, kind: SignalType, player_id: str | None, platform: str | None, action: Action,
    score: int, confidence: int, risk: Risk, current_price: int | None,
    reference_price: float | None, direction: Direction, horizon: TimeHorizon,
    entry: tuple[str, ...], invalidation: tuple[str, ...], evidence: list[SignalEvidence],
    as_of: datetime, observed_at: datetime | None, data_status: str, reason: str,
) -> TradingSignal:
    normalized_evidence = tuple(sorted(evidence, key=lambda item: (
        _utc(item.observed_at, "signal evidence"), item.metric, item.platform or "", item.source_id or ""
    )))
    identity = "|".join((kind, player_id or "market", platform or "unknown", as_of.isoformat()))
    return TradingSignal(
        uuid5(NAMESPACE_URL, "fc27-market-ai:m4.1:" + identity), kind, player_id, platform,
        action, max(0, min(100, score)), max(0, min(100, confidence)), risk,
        current_price, reference_price, direction, None, horizon, entry, invalidation,
        normalized_evidence, as_of, observed_at, data_status, reason,
    )


def _fresh_valid(features: PlayerMarketFeatures, as_of: datetime) -> tuple[bool, str | None]:
    if features.latest_price is None or features.latest_observed_at is None or features.quality.priced_observation_count < 2:
        return False, "insufficient_history"
    if features.latest_observed_at > as_of:
        raise ValueError("player features contain a future observation")
    if features.is_stale is not False or as_of - features.latest_observed_at > MAX_SIGNAL_AGE:
        return False, "stale_data"
    if features.quality.latest_capture_quality_valid is False:
        return False, "insufficient_quality"
    return True, None


def _platform_state(regime: MarketRegimeAnalysis, platform: str) -> tuple[str, str]:
    item = next((row for row in regime.platforms if row.platform == platform), None)
    return (item.state, item.previous_state) if item else ("INSUFFICIENT_HISTORY", "INSUFFICIENT_HISTORY")


def _reference_price(observations: tuple[PriceHistoryPoint, ...], anomaly: MarketAnomaly | None,
                     window: str | None) -> float | None:
    if anomaly is None:
        return None
    baselines = [item.observed_at for item in anomaly.supporting_evidence
                 if item.metric == "price_baseline_observation" and item.window == window]
    if not baselines:
        return None
    baseline_at = baselines[-1]
    return next((float(item.price) for item in observations
                 if item.price is not None and item.observed_at == baseline_at), None)


def _sustained_positive_points(observations: tuple[PriceHistoryPoint, ...],
                               as_of: datetime) -> tuple[PriceHistoryPoint, ...]:
    by_timestamp: dict[datetime, set[int]] = {}
    point_by_timestamp: dict[datetime, PriceHistoryPoint] = {}
    for item in observations:
        stamp = _utc(item.observed_at, "momentum observation")
        if stamp <= as_of and item.price is not None:
            by_timestamp.setdefault(stamp, set()).add(item.price)
            point_by_timestamp[stamp] = item
    stamps = sorted(by_timestamp)
    if len(stamps) < 3:
        return ()
    recent = stamps[-3:]
    if any(len(by_timestamp[stamp]) != 1 for stamp in recent):
        return ()
    if any(later - earlier > MAX_SIGNAL_AGE for earlier, later in zip(recent, recent[1:])):
        return ()
    prices = [next(iter(by_timestamp[stamp])) for stamp in recent]
    if not prices[0] < prices[1] < prices[2]:
        return ()
    return tuple(point_by_timestamp[stamp] for stamp in recent)


def _event_evidence(events: tuple[MarketEvent, ...]) -> list[SignalEvidence]:
    return [SignalEvidence(row.metric, row.platform, row.value, row.observed_at, row.source_id, row.note)
            for event in events for row in event.supporting_evidence]


def generate_player_signals(
    features: PlayerMarketFeatures,
    anomalies: tuple[MarketAnomaly, ...],
    market: MarketFeatures,
    regime: MarketRegimeAnalysis,
    events: tuple[MarketEvent, ...],
    ranges: tuple[PriceRangeChangeFeature, ...],
    observations: tuple[PriceHistoryPoint, ...],
    *, as_of: datetime,
) -> SignalAnalysis:
    cutoff = _utc(as_of, "as_of")
    if _utc(features.as_of, "player feature as_of") > cutoff or _utc(market.as_of, "market as_of") > cutoff or _utc(regime.as_of, "regime as_of") > cutoff:
        raise ValueError("signal inputs must not be calculated after as_of")
    visible_observations = tuple(row for row in observations
                                 if _utc(row.observed_at, "signal observation") <= cutoff)
    sustained_up_points = _sustained_positive_points(visible_observations, cutoff)
    visible_anomalies = tuple(item for item in anomalies if item.detected_at <= cutoff
                              and all(evidence.observed_at <= cutoff for evidence in item.supporting_evidence)
                              and all(stamp <= cutoff for stamp in item.feature_timestamps))
    visible_events = tuple(item for item in events if item.detected_at <= cutoff and item.end_time <= cutoff
                           and all(stamp <= cutoff for stamp in item.source_timestamps))
    visible_ranges = tuple(item for item in ranges if item.observed_at <= cutoff)
    okay, failure = _fresh_valid(features, cutoff)
    if not okay:
        kind_status = failure or "insufficient_history"
        checks = tuple(SignalCheck(kind, kind_status, "Fresh, quality-valid player history is required.")
                       for kind in ("UNDERVALUED_DIP", "MOMENTUM_ENTRY", "RANGE_CHANGE_OPPORTUNITY",
                                    "MARKET_RECOVERY", "RELATIVE_STRENGTH"))
        return SignalAnalysis(cutoff, kind_status, features.player_id, features.platform, (), checks)  # type: ignore[arg-type]

    move_down = _move(visible_anomalies, "down")
    move_up = _move(visible_anomalies, "up")
    level_down = _anomaly(visible_anomalies, "PRICE_LEVEL_ANOMALY", "down")
    level_up = _anomaly(visible_anomalies, "PRICE_LEVEL_ANOMALY", "up")
    relative_down = _relative(visible_anomalies, "down")
    relative_up = _relative(visible_anomalies, "up")
    state, previous_state = _platform_state(regime, features.platform)
    platform_states = {item.platform: item.state for item in regime.platforms}
    known_states = {value for value in platform_states.values()
                    if value not in {"INSUFFICIENT_HISTORY", "STALE_DATA"}}
    cross_platform_conflict = len(known_states) > 1
    platform_market = next((item for item in market.platforms if item.platform == features.platform), None)
    market_1h = next((item for item in platform_market.index_changes if item.window == "1h"), None) if platform_market else None
    broad_bear = any(item.event_type == "MARKET_WIDE_MOVE" and item.direction == "bearish"
                     and features.platform in item.platforms_involved for item in visible_events)
    panic = state in {"SHOCK", "BEARISH"} or broad_bear
    supports_bull = state == "BULLISH" or any(
        item.event_type == "MARKET_WIDE_MOVE" and item.direction == "bullish"
        and features.platform in item.platforms_involved for item in visible_events
    )
    benchmark_available = platform_market is not None and platform_market.is_stale is False and market_1h is not None and market_1h.status == "available"
    movement_ratio, move_anomaly, move_window, move_direction = move_down or (0.0, None, None, "down")
    signals: list[TradingSignal] = []
    checks: list[SignalCheck] = []
    count = features.quality.priced_observation_count
    q_penalty = _quality_penalty(features)

    # A falling card is only interesting when its own level is abnormal and
    # either relative underperformance or a non-bearish market rules out a
    # purely broad-market explanation.
    known_non_bearish_context = state in {"BULLISH", "CALM", "TRANSITION"}
    dip_supported = (move_down is not None and level_down is not None and benchmark_available
                     and (not panic and known_non_bearish_context or relative_down is not None))
    if dip_supported:
        level_ratio = _level_ratio(level_down)
        independent = 2 + int(relative_down is not None)
        context = 15 if known_non_bearish_context and not panic else 8
        dip_conflict = cross_platform_conflict
        score = _score(movement_ratio=movement_ratio, level_ratio=level_ratio,
                       context=context, confirmation=15 if relative_down else 0,
                       contradiction=20 if dip_conflict else 0, quality_penalty=q_penalty)
        risk = _risk(features, state, independent=independent,
                     contradiction=(panic and relative_down is None) or dip_conflict)
        confidence = _confidence(features, independent=independent, contradiction=dip_conflict)
        observed = features.latest_observed_at
        baseline = features.rolling_24h.prior_median
        evidence = _evidence_from_anomaly(move_anomaly) + _evidence_from_anomaly(level_down) + _evidence_from_anomaly(relative_down)
        evidence.extend([SignalEvidence("market_regime", features.platform, state, cutoff, None,
                                       "Same-platform market context."),
                         SignalEvidence("price_below_prior_median", features.platform,
                                        features.rolling_24h.distance_from_prior_median_percent,
                                        observed, None, "Player-only prior median baseline.")])
        action = _action(score, confidence, risk, eligible_to_buy=True,
                         contradiction=cross_platform_conflict)
        signals.append(_make_signal(kind="UNDERVALUED_DIP", player_id=features.player_id,
            platform=features.platform, action=action, score=score, confidence=confidence, risk=risk,
            current_price=features.latest_price, reference_price=baseline, direction="up",
            horizon=_horizon(move_window), entry=("negative price-move anomaly", "price-level anomaly below prior baseline",
            "same-platform benchmark available", "broad bearish move does not fully explain the card move"),
            invalidation=("price returns to or above its prior median", "price-move or level anomaly clears",
            "market context becomes stale", "required evidence fails quality checks"), evidence=evidence,
            as_of=cutoff, observed_at=observed, data_status="available",
            reason="Card fell unusually relative to its own prior history, with same-platform market context."))
        checks.append(SignalCheck(
            "UNDERVALUED_DIP", "conflicting_evidence" if cross_platform_conflict else "generated",
            "PC/PS regimes conflict; treat this as avoid." if cross_platform_conflict else
            "Independent level, movement, and market-context evidence aligned.",
        ))
    else:
        reason = ("Market benchmark is missing or stale." if not benchmark_available else
                  "A card drop alone, without both a below-baseline level and movement, is insufficient." if move_down is None or level_down is None else
                  "Market context is insufficient or explains the move; no extra relative underperformance is available.")
        checks.append(SignalCheck("UNDERVALUED_DIP", "not_generated", reason))

    # Level and movement both derive from the card price series; only relative
    # benchmark evidence or a second positive window counts as confirmation.
    if move_up is not None and count >= MIN_SIGNAL_OBSERVATIONS:
        other_positive_moves = [item for item in visible_anomalies
                                if item.anomaly_type == "PRICE_MOVE_ANOMALY"
                                and item.anomaly_id != move_up[1].anomaly_id
                                and item.deviation is not None and item.deviation > 0
                                and item.primary_metric.split("_", 1)[0] != move_up[2]]
        second_move = min(other_positive_moves,
                          key=lambda item: (-abs(float(item.deviation or 0)), str(item.anomaly_id)),
                          default=None)
        independent_up = int(relative_up is not None) + int(second_move is not None)
        contradiction = state in {"BEARISH", "SHOCK", "STALE_DATA"} or cross_platform_conflict
        qualified = (supports_bull and independent_up > 0 and bool(sustained_up_points)
                     and features.is_stale is False)
        context = 20 if supports_bull else 0
        score = _score(movement_ratio=move_up[0], level_ratio=_level_ratio(level_up),
                       context=context, confirmation=min(15, independent_up * 8),
                       contradiction=20 if contradiction else 0, quality_penalty=q_penalty)
        risk = _risk(features, state, independent=independent_up + int(supports_bull), contradiction=contradiction)
        confidence = _confidence(features, independent=independent_up + int(supports_bull),
                                 contradiction=contradiction)
        action = _action(score, confidence, risk, eligible_to_buy=qualified, contradiction=contradiction)
        evidence = (_evidence_from_anomaly(move_up[1]) + _evidence_from_anomaly(second_move)
                    + _evidence_from_anomaly(level_up) + _evidence_from_anomaly(relative_up))
        evidence.extend(SignalEvidence("consecutive_rising_observation", features.platform,
                                       point.price, point.observed_at, str(point.capture_id),
                                       "Three distinct recent observations show two consecutive price increases.")
                        for point in sustained_up_points)
        evidence.append(SignalEvidence("market_regime", features.platform, state, cutoff, None,
                                       "Same-platform market context."))
        if qualified or contradiction:
            signals.append(_make_signal(kind="MOMENTUM_ENTRY", player_id=features.player_id,
                platform=features.platform, action=action, score=score, confidence=confidence, risk=risk,
                current_price=features.latest_price,
                reference_price=_reference_price(visible_observations, move_up[1], move_up[2]), direction="up",
                horizon=_horizon(move_up[2]), entry=("positive movement anomaly", "at least six priced observations",
                "bullish market regime or aligned bullish market event", "independent relative/second-window confirmation",
                "two consecutive increases across three distinct recent observations"),
                invalidation=("price momentum turns negative", "market loses bullish support", "data becomes stale",
                "independent confirmation disappears"), evidence=evidence, as_of=cutoff,
                observed_at=features.latest_observed_at, data_status="available",
                reason="Positive card momentum has separate market and price-history confirmation." if qualified
                else "Positive card momentum conflicts with a bearish/shock market regime; avoid treating it as an entry."))
            checks.append(SignalCheck("MOMENTUM_ENTRY", "generated" if qualified and not contradiction else "conflicting_evidence",
                                      "Momentum setup is confirmed." if qualified and not contradiction else "Positive card movement conflicts with market context."))
        else:
            checks.append(SignalCheck("MOMENTUM_ENTRY", "not_generated",
                                      "Positive movement lacks supportive market conditions or independent confirmation."))
    else:
        checks.append(SignalCheck("MOMENTUM_ENTRY", "insufficient_history" if count < MIN_SIGNAL_OBSERVATIONS else "not_generated",
                                  "Requires six observations and a qualifying positive movement anomaly."))

    relative_strength = relative_up
    if relative_strength is not None and benchmark_available:
        score = _score(movement_ratio=abs(float(relative_strength.deviation or 0))
                       / RELATIVE_DIVERGENCE_PERCENT, context=12,
                       contradiction=20 if cross_platform_conflict else 0,
                       quality_penalty=q_penalty)
        confidence = _confidence(features, independent=2,
                                 contradiction=cross_platform_conflict)
        risk = _risk(features, state, independent=2, contradiction=cross_platform_conflict)
        evidence = _evidence_from_anomaly(relative_strength)
        signals.append(_make_signal(kind="RELATIVE_STRENGTH", player_id=features.player_id,
            platform=features.platform, action="WATCH", score=score, confidence=confidence, risk=risk,
            current_price=features.latest_price, reference_price=None, direction="unknown", horizon="UNKNOWN",
            entry=("positive timestamp-aligned card-minus-market return divergence", "same-platform benchmark is fresh"),
            invalidation=("relative divergence falls below its trigger", "benchmark becomes stale", "timestamps no longer align"),
            evidence=evidence, as_of=cutoff, observed_at=features.latest_observed_at,
            data_status="available", reason="Historical relative outperformance; forward return is not estimated."))
        checks.append(SignalCheck("RELATIVE_STRENGTH", "generated", "Positive aligned divergence is available."))
    else:
        checks.append(SignalCheck("RELATIVE_STRENGTH", "not_generated",
                                  "No positive timestamp-aligned benchmark divergence is available."))

    recent_bearish_shock = any(
        item.event_type == "MARKET_SHOCK" and item.platform == features.platform
        and item.direction == "bearish" and timedelta(0) <= cutoff - item.end_time <= timedelta(hours=3)
        for item in visible_events
    )
    recovery = ((previous_state in {"BEARISH", "SHOCK"} or recent_bearish_shock)
                and state in {"TRANSITION", "BULLISH"} and move_up is not None)
    if recovery:
        confirmation = int(relative_up is not None)
        recovery_conflict = cross_platform_conflict
        score = _score(movement_ratio=move_up[0], level_ratio=_level_ratio(level_up),
                       context=15 if state == "BULLISH" else 8,
                       confirmation=15 if confirmation else 0,
                       contradiction=20 if recovery_conflict else 0,
                       quality_penalty=q_penalty)
        risk = _risk(features, state, independent=1 + confirmation,
                     contradiction=recovery_conflict)
        confidence = _confidence(features, independent=1 + confirmation,
                                 contradiction=recovery_conflict)
        action = _action(score, confidence, risk,
                         eligible_to_buy=(state == "BULLISH" and confirmation > 0
                                          and bool(sustained_up_points)),
                         contradiction=recovery_conflict)
        signals.append(_make_signal(kind="MARKET_RECOVERY", player_id=features.player_id,
            platform=features.platform, action=action, score=score, confidence=confidence, risk=risk,
            current_price=features.latest_price,
            reference_price=_reference_price(visible_observations, move_up[1], move_up[2]),
            direction="up", horizon=_horizon(move_up[2]),
            entry=("previous regime was bearish/shock", "current regime is transition/bullish",
                   "card move is positive", "BUY also requires relative confirmation and two consecutive increases"),
            invalidation=("regime returns to bearish/shock", "card move turns negative", "market data becomes stale"),
            evidence=_evidence_from_anomaly(move_up[1]) + [SignalEvidence("regime_transition", features.platform,
                f"{previous_state}->{state}", cutoff, None, "Platform-specific prior/current regime."),
                *_evidence_from_anomaly(level_up), *_evidence_from_anomaly(relative_up),
                *(SignalEvidence("consecutive_rising_observation", features.platform, point.price,
                    point.observed_at, str(point.capture_id),
                    "Three distinct recent observations show two consecutive price increases.")
                  for point in sustained_up_points)],
            as_of=cutoff, observed_at=features.latest_observed_at, data_status="available",
            reason="Prior bearish/shock conditions weakened while card behavior turned positive."))
        checks.append(SignalCheck(
            "MARKET_RECOVERY", "conflicting_evidence" if cross_platform_conflict else "generated",
            "PC/PS regimes conflict; recovery entry is avoided." if cross_platform_conflict else
            "Regime transition and card behavior align.",
        ))
    else:
        checks.append(SignalCheck("MARKET_RECOVERY", "not_generated",
                                  "Requires prior bearish/shock state, current transition/bullish state, and a positive card move."))

    range_anomaly = next((item for item in visible_anomalies
                          if item.anomaly_type == "PRICE_RANGE_ANOMALY" and item.player_id == features.player_id), None)
    range_match = next((item for item in visible_ranges if item.player_id == features.player_id
                        and 0 <= (cutoff - item.observed_at).total_seconds() <= 3 * 3600), None)
    range_support = move_up or move_down
    if range_anomaly and range_match and range_support:
        score = _score(movement_ratio=range_support[0], context=8, confirmation=8,
                       quality_penalty=q_penalty)
        confidence = min(55, _confidence(features, independent=1))
        evidence = _evidence_from_anomaly(range_anomaly, None) + _evidence_from_anomaly(range_support[1])
        evidence.append(SignalEvidence("range_platform", None, None, range_match.observed_at,
                                       f"{range_match.capture_id}:{range_match.event_index}",
                                       "Source contract does not identify a platform."))
        signals.append(_make_signal(kind="RANGE_CHANGE_OPPORTUNITY", player_id=features.player_id,
            platform=None, action="WATCH", score=score, confidence=confidence, risk="UNKNOWN",
            current_price=features.latest_price, reference_price=None, direction="unknown",
            horizon=_horizon(range_support[2]), entry=("M3.2 price-range threshold exceeded", "card has a qualifying price move"),
            invalidation=("range event is older than three hours", "supporting card move disappears", "platform identity remains unavailable"),
            evidence=evidence, as_of=cutoff, observed_at=range_match.observed_at,
            data_status="platform_unknown", reason="Range change has supporting card behavior, but the source does not identify its platform."))
        checks.append(SignalCheck("RANGE_CHANGE_OPPORTUNITY", "generated", "Range event and card movement align; platform remains unknown."))
    else:
        checks.append(SignalCheck("RANGE_CHANGE_OPPORTUNITY", "not_generated",
                                  "Requires a recent range anomaly and supporting card movement."))

    signals.sort(key=lambda item: (-item.score, item.signal_type, item.platform or "", str(item.signal_id)))
    checks.sort(key=lambda item: item.signal_type)
    status: SignalStatus = "available" if signals else "no_signal"
    if count < MIN_SIGNAL_OBSERVATIONS and not signals:
        status = "insufficient_history"
    elif features.is_stale and not signals:
        status = "stale_data"
    elif features.quality.latest_capture_quality_valid is False and not signals:
        status = "insufficient_quality"
    return SignalAnalysis(cutoff, status, features.player_id, features.platform, tuple(signals), tuple(checks))


def generate_market_signals(
    events: tuple[MarketEvent, ...], regime: MarketRegimeAnalysis, *, as_of: datetime,
    input_coverage: Literal["complete", "truncated"] = "complete",
    truncated_sources: tuple[str, ...] = (),
) -> SignalAnalysis:
    cutoff = _utc(as_of, "as_of")
    if _utc(regime.as_of, "regime as_of") > cutoff:
        raise ValueError("regime must not be calculated after as_of")
    visible = tuple(item for item in events if item.detected_at <= cutoff and item.end_time <= cutoff
                    and all(stamp <= cutoff for stamp in item.source_timestamps))
    candidates: list[TradingSignal] = []
    checks: list[SignalCheck] = []
    for platform in ("pc", "ps"):
        bearish = [item for item in visible if item.platform == platform and item.direction == "bearish"
                   and item.event_type in {"MARKET_SHOCK", "MARKET_WIDE_MOVE"}]
        clusters = [item for item in visible if item.event_type == "ANOMALY_CLUSTER"
                    and item.platform == platform and item.direction == "bearish"
                    and item.magnitude is not None and item.magnitude >= 5]
        pair = next(((move, cluster) for move in bearish for cluster in clusters
                     if abs(move.end_time - cluster.start_time) <= timedelta(minutes=30)), None)
        if pair is None:
            checks.append(SignalCheck("MARKET_PANIC", "not_generated",
                                      f"{platform.upper()} requires a bearish market event and a five-card bearish cluster."))
            continue
        move, cluster = pair
        platform_conflict = _platform_conflicts(regime, platform)
        severity_points = {"low": 8, "moderate": 15, "high": 25}[move.severity]
        score = _score(movement_ratio=1 + severity_points / 15,
                       context=min(20, round(cluster.magnitude or 0)), confirmation=15,
                       contradiction=20 if platform_conflict else 0)
        confidence = min(move.confidence or 0, cluster.confidence or 0)
        risk: Risk = "HIGH" if platform_conflict or move.event_type == "MARKET_SHOCK" or move.severity == "high" else "MEDIUM"
        candidates.append(_make_signal(kind="MARKET_PANIC", player_id=None, platform=platform,
            action="WATCH", score=score,
            confidence=max(0, confidence - (15 if input_coverage == "truncated" else 0)
                           - (15 if platform_conflict else 0)),
            risk="HIGH" if input_coverage == "truncated" else risk, current_price=None,
            reference_price=None, direction="down", horizon="SHORT", entry=(
                "bearish market-wide move or shock", "five or more distinct cards have bearish anomalies",
                "market event and card cluster are within 30 minutes"), invalidation=(
                "bearish event expires from its evidence window", "bearish card cluster no longer qualifies",
                "market regime ceases to be bearish/shock"), evidence=_event_evidence((move, cluster)),
            as_of=cutoff, observed_at=max(move.end_time, cluster.end_time),
            data_status="partial" if input_coverage == "truncated" else "available",
            reason="Broad downside and a multi-card bearish cluster coincide; this does not predict a rebound."))
        checks.append(SignalCheck("MARKET_PANIC", "generated", f"{platform.upper()} has aligned broad and card-level downside."))
    candidates.sort(key=lambda item: (-item.score, item.platform or "", str(item.signal_id)))
    checks.sort(key=lambda item: (item.signal_type, item.reason))
    status: SignalStatus = "partial" if input_coverage == "truncated" else "available" if candidates else (
        "stale_data" if regime.current_state == "STALE_DATA" else
        "insufficient_history" if regime.current_state == "INSUFFICIENT_HISTORY" else "no_signal")
    return SignalAnalysis(cutoff, status, None, None, tuple(candidates), tuple(checks),
                          input_coverage, truncated_sources)


__all__ = [
    "Action", "Risk", "SignalAnalysis", "SignalCheck", "SignalEvidence", "SignalType",
    "TimeHorizon", "TradingSignal", "generate_market_signals", "generate_player_signals",
]
