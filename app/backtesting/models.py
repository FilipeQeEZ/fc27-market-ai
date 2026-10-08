"""Typed, non-persistent contracts for historical signal evaluation."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.features.signals import Action, Risk, SignalType, TradingSignal


OutcomeStatus = Literal["complete", "partial", "no_entry_data", "insufficient_future_data"]
BacktestStatus = Literal["available", "insufficient_history", "insufficient_sample", "partial"]


@dataclass(frozen=True, slots=True)
class ThresholdSet:
    name: str
    minimum_score: int = 75
    minimum_confidence: int = 60


@dataclass(frozen=True, slots=True)
class BacktestConfiguration:
    horizons_minutes: tuple[int, ...] = (5, 15, 30, 60, 180, 360, 720, 1440)
    transaction_tax_rate: float = 0.05
    slippage_rate: float = 0.0
    execution_delay_seconds: int = 0
    entry_wait_tolerance_seconds: int = 1800
    exit_tolerance_seconds: int = 300
    market_match_tolerance_seconds: int = 1800
    train_fraction: float = 0.7
    minimum_sample_size: int = 30
    max_decision_points: int = 100

    def __post_init__(self) -> None:
        if not self.horizons_minutes or any(value <= 0 for value in self.horizons_minutes):
            raise ValueError("horizons_minutes must contain positive durations")
        if len(set(self.horizons_minutes)) != len(self.horizons_minutes):
            raise ValueError("horizons_minutes must not contain duplicates")
        if not 0 <= self.transaction_tax_rate < 1:
            raise ValueError("transaction_tax_rate must be in [0, 1)")
        if not 0 <= self.slippage_rate < 1:
            raise ValueError("slippage_rate must be in [0, 1)")
        if self.execution_delay_seconds < 0 or self.entry_wait_tolerance_seconds < 0:
            raise ValueError("execution timing values must be nonnegative")
        if self.exit_tolerance_seconds < 0 or self.market_match_tolerance_seconds < 0:
            raise ValueError("observation tolerances must be nonnegative")
        if not 0 < self.train_fraction < 1:
            raise ValueError("train_fraction must be between zero and one")
        if self.minimum_sample_size < 1 or not 1 <= self.max_decision_points <= 100:
            raise ValueError("sample size and decision point limit are invalid")


DEFAULT_BACKTEST_CONFIGURATION = BacktestConfiguration()
CURRENT_THRESHOLD_SET = ThresholdSet("m4_1_current", minimum_score=75, minimum_confidence=60)


@dataclass(frozen=True, slots=True)
class BacktestOutcome:
    horizon_minutes: int
    status: OutcomeStatus
    entry_observed_at: datetime | None
    entry_price: int | None
    raw_entry_price: int | None
    exit_observed_at: datetime | None
    exit_price: int | None
    raw_exit_price: int | None
    future_price: int | None
    gross_return_pct: float | None
    tax_cost: int | None
    net_return_pct: float | None
    max_favorable_excursion_pct: float | None
    max_adverse_excursion_pct: float | None
    time_to_peak_seconds: int | None
    time_to_drawdown_seconds: int | None
    market_return_pct: float | None
    excess_vs_market_pct: float | None
    hold_baseline_return_pct: float | None
    reason: str | None = None
    simulated_label: str = "simulated historical outcome, not guaranteed execution"
    entry_delay_seconds: int | None = None


@dataclass(frozen=True, slots=True)
class BacktestSignal:
    signal: TradingSignal
    outcomes: tuple[BacktestOutcome, ...]
    market_regime: str
    anomaly_types: tuple[str, ...]
    overlapping_signal_count: int = 0


@dataclass(frozen=True, slots=True)
class MetricSummary:
    status: BacktestStatus
    sample_size: int
    incomplete_sample_size: int
    mean_net_return_pct: float | None
    median_net_return_pct: float | None
    win_rate_pct: float | None
    loss_rate_pct: float | None
    expectancy_pct: float | None
    worst_loss_pct: float | None
    best_gain_pct: float | None
    mean_max_adverse_excursion_pct: float | None
    mean_max_favorable_excursion_pct: float | None
    standard_deviation_pct: float | None
    mean_market_return_pct: float | None
    mean_excess_vs_market_pct: float | None
    mean_hold_baseline_return_pct: float | None


@dataclass(frozen=True, slots=True)
class BacktestBucketResult:
    dimension: str
    bucket: str
    metrics: MetricSummary


@dataclass(frozen=True, slots=True)
class ThresholdEvaluation:
    thresholds: ThresholdSet
    development: MetricSummary
    out_of_sample: MetricSummary
    degradation_pct: float | None


@dataclass(frozen=True, slots=True)
class BacktestSummary:
    start: datetime
    end: datetime
    horizon_minutes: int
    status: BacktestStatus
    decision_points: int
    generated_signal_count: int
    overlapping_signal_count: int
    signals_with_overlaps: int
    split_at: datetime | None
    purged_signal_count: int
    configuration: BacktestConfiguration
    current_thresholds: ThresholdEvaluation
    candidate_thresholds: ThresholdEvaluation
    grouped: tuple[BacktestBucketResult, ...]
    limitations: tuple[str, ...]
