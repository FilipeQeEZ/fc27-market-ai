"""Pure execution simulation, outcome metrics, and chronological evaluation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from statistics import mean, median, pstdev

from app.backtesting.models import (
    BacktestConfiguration,
    BacktestOutcome,
    BacktestSignal,
    MetricSummary,
    ThresholdSet,
)
from app.features.market import MarketIndexHistoryPoint, PriceHistoryPoint
from app.features.signals import TradingSignal


@dataclass(frozen=True, slots=True)
class ChronologicalSplit:
    development: tuple[BacktestSignal, ...]
    out_of_sample: tuple[BacktestSignal, ...]
    split_at: datetime | None
    purged_count: int = 0


def _utc(value: datetime, field: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _coins(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _empty_outcome(horizon: int, status: str) -> BacktestOutcome:
    return BacktestOutcome(horizon, status, None, None, None, None, None, None, None,
                           None, None, None, None, None, None, None, None, None, None)


def _market_value_at(points: tuple[MarketIndexHistoryPoint, ...], platform: str | None,
                     at: datetime, tolerance: int) -> float | None:
    if platform is None:
        return None
    eligible = [item for item in points if item.platform == platform
                and _utc(item.observed_at, "market observation") <= at]
    if not eligible:
        return None
    latest = max(eligible, key=lambda item: (_utc(item.observed_at, "market observation"), str(item.capture_id)))
    age = (at - _utc(latest.observed_at, "market observation")).total_seconds()
    if age < 0 or age > tolerance or latest.current_index <= 0:
        return None
    return float(latest.current_index)


def simulate_outcome(
    signal: TradingSignal,
    prices: tuple[PriceHistoryPoint, ...],
    market_points: tuple[MarketIndexHistoryPoint, ...],
    horizon_minutes: int,
    configuration: BacktestConfiguration,
) -> BacktestOutcome:
    """Simulate a long entry/exit using only observable quotes and assumptions.

    Entry is the first valid same-card quote at/after signal time plus optional
    delay. Exit is the last observed quote at or before the horizon boundary;
    it is complete only when that quote is within the configured exit tolerance.
    """
    if horizon_minutes not in configuration.horizons_minutes:
        raise ValueError("horizon_minutes is not enabled by this configuration")
    decision_at = _utc(signal.generated_at, "signal.generated_at")
    rows = sorted((item for item in prices if item.player_id == signal.player_id
                   and item.platform == signal.platform and item.price is not None and item.price > 0
                   and _utc(item.observed_at, "price observation") <= decision_at + timedelta(
                       seconds=configuration.entry_wait_tolerance_seconds,
                       minutes=max(configuration.horizons_minutes))),
                  key=lambda item: (_utc(item.observed_at, "price observation"), str(item.capture_id)))
    entry_due = decision_at + timedelta(seconds=configuration.execution_delay_seconds)
    entry_deadline = decision_at + timedelta(seconds=configuration.entry_wait_tolerance_seconds)
    if entry_due > entry_deadline:
        return replace(_empty_outcome(horizon_minutes, "no_entry_data"),
                       reason="Configured execution delay falls beyond the post-signal entry window.")
    entries = [item for item in rows if entry_due <= _utc(item.observed_at, "price observation") <= entry_deadline]
    if not entries:
        return replace(_empty_outcome(horizon_minutes, "no_entry_data"),
                       reason="No valid same-card quote was observed within the post-signal entry window.")
    entry = entries[0]
    entry_at = _utc(entry.observed_at, "entry observation")
    raw_entry = int(entry.price)
    entry_fill = _coins(raw_entry * (1 + configuration.slippage_rate))
    target = entry_at + timedelta(minutes=horizon_minutes)
    path = [item for item in rows if entry_at <= _utc(item.observed_at, "price observation") <= target]
    future_path = [item for item in path if _utc(item.observed_at, "price observation") > entry_at]
    if not future_path:
        return BacktestOutcome(
            horizon_minutes, "insufficient_future_data", entry_at, entry_fill, raw_entry,
            None, None, None, None, None, None, None, None, None, None, None,
            None, None, None,
            entry_delay_seconds=int((entry_at - decision_at).total_seconds()),
            reason="No later price observation was available within the requested horizon.",
        )
    exit_point = future_path[-1]
    exit_at = _utc(exit_point.observed_at, "exit observation")
    raw_exit = int(exit_point.price)
    exit_fill = _coins(raw_exit * (1 - configuration.slippage_rate))
    tax_cost = _coins(exit_fill * configuration.transaction_tax_rate)
    gross = (exit_fill / entry_fill - 1) * 100
    net = ((exit_fill - tax_cost) / entry_fill - 1) * 100
    status = ("complete" if (target - exit_at).total_seconds()
              <= configuration.exit_tolerance_seconds else "partial")
    reason = (None if status == "complete" else
              "The last observation before the horizon was outside the configured exit tolerance.")

    peak = max(path, key=lambda item: (item.price, -_utc(item.observed_at, "price observation").timestamp()))
    trough = min(path, key=lambda item: (item.price, _utc(item.observed_at, "price observation").timestamp()))
    mfe = (int(peak.price) / entry_fill - 1) * 100
    mae = (int(trough.price) / entry_fill - 1) * 100
    peak_at = _utc(peak.observed_at, "peak observation")
    trough_at = _utc(trough.observed_at, "drawdown observation")

    market_start = _market_value_at(market_points, signal.platform, entry_at,
                                    configuration.market_match_tolerance_seconds)
    market_end = _market_value_at(market_points, signal.platform, exit_at,
                                  configuration.market_match_tolerance_seconds)
    market_return = ((market_end / market_start - 1) * 100
                     if market_start and market_end is not None else None)
    excess = net - market_return if market_return is not None else None
    return BacktestOutcome(
        horizon_minutes, status, entry_at, entry_fill, raw_entry, exit_at, exit_fill,
        raw_exit, raw_exit, gross, tax_cost, net, mfe, mae,
        int((peak_at - entry_at).total_seconds()), int((trough_at - entry_at).total_seconds()),
        market_return, excess, net,
        entry_delay_seconds=int((entry_at - decision_at).total_seconds()),
        reason=reason,
    )


def summarize_outcomes(outcomes: tuple[BacktestOutcome, ...], minimum_sample_size: int) -> MetricSummary:
    complete = [item for item in outcomes if item.status == "complete" and item.net_return_pct is not None]
    incomplete = len(outcomes) - len(complete)
    returns = [float(item.net_return_pct) for item in complete]
    sample_size = len(returns)
    if not returns:
        status = "insufficient_history" if not outcomes or incomplete else "insufficient_sample"
        return MetricSummary(status, 0, incomplete, None, None, None, None, None, None, None,
                             None, None, None, None, None, None)
    wins = [value for value in returns if value > 0]
    losses = [value for value in returns if value < 0]
    win_rate = len(wins) / sample_size * 100
    loss_rate = len(losses) / sample_size * 100
    expectancy = (len(wins) / sample_size * mean(wins) if wins else 0.0) + (
        len(losses) / sample_size * mean(losses) if losses else 0.0
    )
    market = [float(item.market_return_pct) for item in complete if item.market_return_pct is not None]
    excess = [float(item.excess_vs_market_pct) for item in complete if item.excess_vs_market_pct is not None]
    hold = [float(item.hold_baseline_return_pct) for item in complete if item.hold_baseline_return_pct is not None]
    status = "available" if sample_size >= minimum_sample_size else "insufficient_sample"
    return MetricSummary(
        status, sample_size, incomplete, mean(returns), median(returns), win_rate, loss_rate,
        expectancy, min(returns), max(returns),
        mean([float(item.max_adverse_excursion_pct) for item in complete
              if item.max_adverse_excursion_pct is not None]),
        mean([float(item.max_favorable_excursion_pct) for item in complete
              if item.max_favorable_excursion_pct is not None]),
        pstdev(returns) if sample_size > 1 else None,
        mean(market) if market else None, mean(excess) if excess else None,
        mean(hold) if hold else None,
    )


def chronological_split(
    signals: tuple[BacktestSignal, ...], fraction: float, *, embargo: timedelta = timedelta(0),
) -> ChronologicalSplit:
    if not 0 < fraction < 1:
        raise ValueError("fraction must be between zero and one")
    if embargo < timedelta(0):
        raise ValueError("embargo must be nonnegative")
    ordered = tuple(sorted(signals, key=lambda item: (
        _utc(item.signal.generated_at, "signal.generated_at"), str(item.signal.signal_id)
    )))
    times = sorted({_utc(item.signal.generated_at, "signal.generated_at") for item in ordered})
    split_index = int(len(times) * fraction)
    if split_index <= 0 or split_index >= len(times):
        return ChronologicalSplit(ordered, (), None)
    split_at = times[split_index]
    development = tuple(item for item in ordered
                        if _utc(item.signal.generated_at, "signal.generated_at") < split_at - embargo)
    purged_count = sum(1 for item in ordered
                       if split_at - embargo <= _utc(item.signal.generated_at, "signal.generated_at") < split_at)
    return ChronologicalSplit(
        development,
        tuple(item for item in ordered if _utc(item.signal.generated_at, "signal.generated_at") >= split_at),
        split_at, purged_count,
    )


def threshold_sample(signals: tuple[BacktestSignal, ...], thresholds: ThresholdSet) -> tuple[BacktestSignal, ...]:
    return tuple(item for item in signals
                 if item.signal.score >= thresholds.minimum_score
                 and item.signal.confidence >= thresholds.minimum_confidence)


__all__ = ["ChronologicalSplit", "chronological_split", "simulate_outcome", "summarize_outcomes",
           "threshold_sample"]
