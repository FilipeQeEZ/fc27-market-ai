"""Bounded historical replay service built over M4.1 and read-only repositories."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

from app.backtesting.engine import (
    chronological_split,
    simulate_outcome,
    summarize_outcomes,
    threshold_sample,
)
from app.backtesting.models import (
    BacktestBucketResult,
    BacktestConfiguration,
    BacktestOutcome,
    BacktestSignal,
    BacktestStatus,
    BacktestSummary,
    CURRENT_THRESHOLD_SET,
    MetricSummary,
    ThresholdEvaluation,
    ThresholdSet,
)
from app.backtesting.repository import BacktestRepository, ReplayDecisionPoint
from app.features.anomalies import detect_market_anomalies, detect_player_anomalies
from app.features.events import classify_market_regime, detect_market_events
from app.features.market import PriceHistoryPoint
from app.features.signals import (
    Action,
    Risk,
    SignalType,
    TradingSignal,
    generate_player_signals,
)
from app.repositories.market_features import MarketFeatureRepository
from app.services.signals import SignalService


MAX_BACKTEST_SPAN = timedelta(days=30)
MAX_API_DECISION_POINTS = 100
PLAYER_SIGNAL_TYPES: tuple[SignalType, ...] = (
    "UNDERVALUED_DIP", "MOMENTUM_ENTRY", "RANGE_CHANGE_OPPORTUNITY",
    "MARKET_RECOVERY", "RELATIVE_STRENGTH",
)
ANOMALY_TYPES_BY_SIGNAL: dict[SignalType, tuple[str, ...]] = {
    "UNDERVALUED_DIP": ("PRICE_MOVE_ANOMALY", "PRICE_LEVEL_ANOMALY"),
    "MOMENTUM_ENTRY": ("PRICE_MOVE_ANOMALY",),
    "MARKET_PANIC": (),
    "RANGE_CHANGE_OPPORTUNITY": ("PRICE_RANGE_ANOMALY", "PRICE_MOVE_ANOMALY"),
    "MARKET_RECOVERY": ("PRICE_MOVE_ANOMALY",),
    "RELATIVE_STRENGTH": ("RELATIVE_MARKET_ANOMALY",),
}


@dataclass(frozen=True, slots=True)
class BacktestRun:
    summary: BacktestSummary
    signals: tuple[BacktestSignal, ...]
    truncated: bool
    limit: int
    configuration: BacktestConfiguration


class BacktestService:
    """Replays signals at source observation times, then evaluates later prices."""

    def __init__(self, repository: BacktestRepository) -> None:
        self._repository = repository
        self._signal_service = SignalService(MarketFeatureRepository(repository.session))

    async def run(
        self,
        *,
        start: datetime,
        end: datetime,
        signal_type: SignalType | None = None,
        player_id: str | None = None,
        platform: str | None = None,
        action: Action | None = None,
        risk: Risk | None = None,
        minimum_score: int = 0,
        minimum_confidence: int = 0,
        horizon_minutes: int | None = None,
        candidate_minimum_score: int | None = None,
        candidate_minimum_confidence: int | None = None,
        limit: int = 50,
        configuration: BacktestConfiguration | None = None,
    ) -> BacktestRun:
        start_at, end_at = _validate_range(start, end)
        if end_at - start_at > MAX_BACKTEST_SPAN:
            raise ValueError("backtest interval may not exceed 30 days")
        if not 1 <= limit <= MAX_API_DECISION_POINTS:
            raise ValueError(f"limit must be between 1 and {MAX_API_DECISION_POINTS}")
        if not 0 <= minimum_score <= 100 or not 0 <= minimum_confidence <= 100:
            raise ValueError("minimum score and confidence must be between 0 and 100")

        config = configuration or BacktestConfiguration(max_decision_points=limit)
        if horizon_minutes is not None:
            if horizon_minutes not in config.horizons_minutes:
                raise ValueError("unsupported horizon")
            config = replace(config, horizons_minutes=(horizon_minutes,))
        candidate = ThresholdSet(
            "candidate", candidate_minimum_score if candidate_minimum_score is not None else 75,
            candidate_minimum_confidence if candidate_minimum_confidence is not None else 60,
        )
        if not 0 <= candidate.minimum_score <= 100 or not 0 <= candidate.minimum_confidence <= 100:
            raise ValueError("candidate thresholds must be between 0 and 100")

        include_player = signal_type != "MARKET_PANIC"
        include_market = signal_type in {None, "MARKET_PANIC"} and player_id is None
        player_batch = (await self._repository.player_decision_points(
            start=start_at, end=end_at, player_id=player_id, platform=platform, limit=limit
        ) if include_player else None)
        market_batch = (await self._repository.market_decision_times(
            start=start_at, end=end_at, limit=limit
        ) if include_market else None)

        timeline: dict[datetime, dict[str, object]] = {}
        for point in player_batch.points if player_batch else ():
            bucket = timeline.setdefault(point.observed_at, {"players": [], "market": False})
            bucket["players"].append(point)
        for point in market_batch.points if market_batch else ():
            bucket = timeline.setdefault(point.observed_at, {"players": [], "market": False})
            bucket["market"] = True
        ordered_times = sorted(timeline)
        truncated = bool((player_batch and player_batch.truncated)
                         or (market_batch and market_batch.truncated))
        # A combined replay may have two bounded source queues; keep the API's
        # total decision-time cost bounded and make any truncation visible.
        if len(ordered_times) > limit:
            ordered_times = ordered_times[:limit]
            truncated = True

        collected: dict[str, TradingSignal] = {}
        regimes: dict[str, str] = {}
        for decision_at in ordered_times:
            bucket = timeline[decision_at]
            if bucket["market"]:
                market_analysis = await self._signal_service.market_signals(as_of=decision_at)
                for signal in market_analysis.signals:
                    if _signal_matches(signal, signal_type, platform, action, risk,
                                       minimum_score, minimum_confidence):
                        key = str(signal.signal_id)
                        collected[key] = signal
                        regimes[key] = "unknown"
            for point in bucket["players"]:
                if signal_type == "MARKET_PANIC":
                    continue
                analysis = await self._signal_service.player_signals(
                    point.player_id, point.platform, as_of=decision_at
                )
                for signal in analysis.signals:
                    if _signal_matches(signal, signal_type, platform, action, risk,
                                       minimum_score, minimum_confidence):
                        key = str(signal.signal_id)
                        collected[key] = signal
                        regimes[key] = _regime_for(signal)

        ordered_signals = sorted(collected.items(), key=lambda item: (
            item[1].generated_at, item[1].signal_type, item[1].player_id or "",
            item[1].platform or "", item[0]
        ))
        if len(ordered_signals) > limit:
            ordered_signals = ordered_signals[:limit]
            truncated = True

        horizon_end = end_at + timedelta(
            seconds=config.entry_wait_tolerance_seconds,
            minutes=max(config.horizons_minutes),
        )
        records: list[BacktestSignal] = []
        for key, signal in ordered_signals:
            if signal.player_id is None or signal.platform is None:
                outcomes = tuple(_unavailable_outcome(h, _unavailable_reason(signal))
                                 for h in config.horizons_minutes)
            else:
                prices = await self._repository.player_prices(
                    signal.player_id, signal.platform,
                    start=signal.generated_at,
                    end=signal.generated_at + timedelta(
                        seconds=config.entry_wait_tolerance_seconds,
                        minutes=max(config.horizons_minutes),
                    ),
                )
                market_points = await self._repository.market_prices(
                    signal.platform,
                    start=signal.generated_at - timedelta(seconds=config.market_match_tolerance_seconds),
                    end=horizon_end,
                )
                outcomes = tuple(simulate_outcome(signal, prices, market_points, horizon, config)
                                 for horizon in config.horizons_minutes)
            records.append(BacktestSignal(signal, outcomes, regimes.get(key, "unknown"),
                                          ANOMALY_TYPES_BY_SIGNAL[signal.signal_type]))
        overlap_window_minutes = max(config.horizons_minutes) + config.entry_wait_tolerance_seconds / 60
        records = _add_overlap_counts(records, overlap_window_minutes)
        frozen = tuple(records)
        selected_horizon = horizon_minutes or max(config.horizons_minutes)
        label_window = timedelta(
            minutes=max(config.horizons_minutes),
            seconds=config.entry_wait_tolerance_seconds,
        )
        split = chronological_split(frozen, config.train_fraction, embargo=label_window)
        current_eval = _threshold_evaluation(
            frozen, split, CURRENT_THRESHOLD_SET, selected_horizon, config.minimum_sample_size
        )
        candidate_eval = _threshold_evaluation(
            frozen, split, candidate, selected_horizon, config.minimum_sample_size
        )
        groups = _group_results(frozen, selected_horizon, config.minimum_sample_size)
        complete_count = sum(
            1 for item in frozen for outcome in item.outcomes
            if outcome.horizon_minutes == selected_horizon and outcome.status == "complete"
            and outcome.net_return_pct is not None
        )
        if not ordered_times:
            status: BacktestStatus = "insufficient_history"
        elif truncated:
            status = "partial"
        elif complete_count < config.minimum_sample_size:
            status = "insufficient_sample"
        else:
            status = "available"
        limitations = [
            "Simulated historical outcome, not guaranteed execution; observed lowest prices do not prove a fill.",
            "Only successful, quality-accepted player captures are eligible for simulated fills.",
            "Return metrics include complete outcomes only; incomplete counts are exposed, but sparse-period exclusions can introduce selection bias.",
            "Threshold comparison filters replayed M4.1 signals; it does not rewrite M4.1 rules or choose a winner.",
            "Overlapping signal outcome windows are reported and are not statistically independent samples.",
            "Development signals inside the maximum outcome horizon before the chronological split are purged to prevent outcome leakage into out-of-sample time.",
            "HOLD baseline is the same card, entry, exit, and fee path; it is a reference, not an independent comparator.",
            "Matched non-signal samples are not included; sparse, selected collector snapshots do not support a defensible matched control yet.",
        ]
        if not any(item.signal.platform is not None for item in frozen):
            limitations.append("Market-index comparison is unavailable for these signals/platforms.")
        summary = BacktestSummary(
            start_at, end_at, selected_horizon, status, len(ordered_times), len(frozen),
            sum(item.overlapping_signal_count for item in frozen) // 2,
            sum(1 for item in frozen if item.overlapping_signal_count), split.split_at,
            split.purged_count, config,
            current_eval, candidate_eval, groups, tuple(limitations),
        )
        return BacktestRun(summary, frozen, truncated, limit, config)


def _validate_range(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    if start.tzinfo is None or start.utcoffset() is None or end.tzinfo is None or end.utcoffset() is None:
        raise ValueError("start and end must be timezone-aware")
    start_at, end_at = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    if end_at <= start_at:
        raise ValueError("end must be after start")
    return start_at, end_at


def _signal_matches(signal: TradingSignal, signal_type: SignalType | None, platform: str | None,
                    action: Action | None, risk: Risk | None, minimum_score: int,
                    minimum_confidence: int) -> bool:
    return (signal_type is None or signal.signal_type == signal_type) and (
        platform is None or signal.platform == platform
    ) and (action is None or signal.action == action) and (risk is None or signal.risk == risk) and (
        signal.score >= minimum_score
    ) and (
        signal.confidence >= minimum_confidence
    )


def _regime_for(signal: TradingSignal) -> str:
    evidence = next((item for item in signal.evidence if item.metric == "market_regime"), None)
    if evidence and isinstance(evidence.value, str):
        return evidence.value
    transition = next((item for item in signal.evidence if item.metric == "regime_transition"), None)
    if transition and isinstance(transition.value, str):
        return transition.value.split("->")[-1]
    return "unknown"


def _unavailable_reason(signal: TradingSignal) -> str:
    if signal.player_id is None:
        return "Market-level signal has no single player price series to execute against."
    if signal.platform is None:
        return "Source did not identify a platform; the backtest does not infer one."
    return "No matching historical price series is available."


def _unavailable_outcome(horizon: int, reason: str) -> BacktestOutcome:
    return replace(BacktestOutcome(
        horizon, "no_entry_data", None, None, None, None, None, None, None, None,
        None, None, None, None, None, None, None, None, None,
    ), reason=reason)


def _add_overlap_counts(records: list[BacktestSignal], max_horizon_minutes: float) -> list[BacktestSignal]:
    output = []
    for current in records:
        signal = current.signal
        if signal.player_id is None or signal.platform is None:
            output.append(current)
            continue
        window_start = signal.generated_at
        window_end = window_start + timedelta(minutes=max_horizon_minutes)
        count = sum(
            1 for other in records if other.signal.signal_id != signal.signal_id
            and other.signal.player_id == signal.player_id and other.signal.platform == signal.platform
            and other.signal.generated_at <= window_end
            and other.signal.generated_at + timedelta(minutes=max_horizon_minutes) >= window_start
        )
        output.append(replace(current, overlapping_signal_count=count))
    return output


def _outcome_for(item: BacktestSignal, horizon: int) -> BacktestOutcome | None:
    return next((row for row in item.outcomes if row.horizon_minutes == horizon), None)


def _metrics_for(records: tuple[BacktestSignal, ...], horizon: int, minimum_sample_size: int) -> MetricSummary:
    outcomes = tuple(row for item in records if (row := _outcome_for(item, horizon)) is not None)
    return summarize_outcomes(outcomes, minimum_sample_size)


def _threshold_evaluation(
    records: tuple[BacktestSignal, ...], split, thresholds: ThresholdSet,
    horizon: int, minimum_sample_size: int,
) -> ThresholdEvaluation:
    development = threshold_sample(split.development, thresholds)
    out_of_sample = threshold_sample(split.out_of_sample, thresholds)
    development_metrics = _metrics_for(development, horizon, minimum_sample_size)
    oos_metrics = _metrics_for(out_of_sample, horizon, minimum_sample_size)
    degradation = None
    if development_metrics.mean_net_return_pct is not None and oos_metrics.mean_net_return_pct is not None:
        degradation = oos_metrics.mean_net_return_pct - development_metrics.mean_net_return_pct
    return ThresholdEvaluation(thresholds, development_metrics, oos_metrics, degradation)


def _bucket(value: str | int, records: tuple[BacktestSignal, ...], horizon: int,
            minimum_sample_size: int) -> BacktestBucketResult:
    selected = tuple(item for item in records if value in _dimensions(item).values())
    return BacktestBucketResult("", str(value), _metrics_for(selected, horizon, minimum_sample_size))


def _dimensions(item: BacktestSignal) -> dict[str, tuple[str, ...]]:
    signal = item.signal
    confidence = "<40" if signal.confidence < 40 else "40-59" if signal.confidence < 60 else "60-79" if signal.confidence < 80 else "80+"
    score = "<50" if signal.score < 50 else "50-74" if signal.score < 75 else "75-89" if signal.score < 90 else "90+"
    return {
        "signal_type": (signal.signal_type,), "action": (signal.action,),
        "confidence_bucket": (confidence,), "score_bucket": (score,),
        "risk": (signal.risk,), "platform": (signal.platform or "unknown",),
        "market_regime": (item.market_regime,),
        "anomaly_type": item.anomaly_types or ("not_available",),
    }


def _group_results(records: tuple[BacktestSignal, ...], horizon: int,
                   minimum_sample_size: int) -> tuple[BacktestBucketResult, ...]:
    dimensions: dict[tuple[str, str], list[BacktestSignal]] = {}
    for item in records:
        for dimension, buckets in _dimensions(item).items():
            for bucket in buckets:
                dimensions.setdefault((dimension, bucket), []).append(item)
    return tuple(BacktestBucketResult(dimension, bucket,
                                      _metrics_for(tuple(items), horizon, minimum_sample_size))
                 for (dimension, bucket), items in sorted(dimensions.items()))


__all__ = ["BacktestRun", "BacktestService", "MAX_API_DECISION_POINTS", "MAX_BACKTEST_SPAN"]
