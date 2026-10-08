"""Read-only API schemas for M4.2 historical backtests."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.signals import TradingSignalResponse


OutcomeStatusSchema = Literal["complete", "partial", "no_entry_data", "insufficient_future_data"]
BacktestStatusSchema = Literal["available", "insufficient_history", "insufficient_sample", "partial"]


class BacktestOutcomeResponse(BaseModel):
    horizon_minutes: int
    status: OutcomeStatusSchema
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
    reason: str | None
    simulated_label: str
    entry_delay_seconds: int | None


class BacktestSignalResponse(BaseModel):
    signal: TradingSignalResponse
    outcomes: list[BacktestOutcomeResponse]
    market_regime: str
    anomaly_types: list[str]
    overlapping_signal_count: int = Field(ge=0)


class BacktestConfigurationResponse(BaseModel):
    horizons_minutes: list[int]
    transaction_tax_rate: float
    slippage_rate: float
    execution_delay_seconds: int
    entry_wait_tolerance_seconds: int
    exit_tolerance_seconds: int
    market_match_tolerance_seconds: int
    train_fraction: float
    minimum_sample_size: int
    max_decision_points: int


class ThresholdSetResponse(BaseModel):
    name: str
    minimum_score: int = Field(ge=0, le=100)
    minimum_confidence: int = Field(ge=0, le=100)


class MetricSummaryResponse(BaseModel):
    status: BacktestStatusSchema
    sample_size: int = Field(ge=0)
    incomplete_sample_size: int = Field(ge=0)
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


class ThresholdEvaluationResponse(BaseModel):
    thresholds: ThresholdSetResponse
    development: MetricSummaryResponse
    out_of_sample: MetricSummaryResponse
    degradation_pct: float | None


class BacktestBucketResponse(BaseModel):
    dimension: str
    bucket: str
    metrics: MetricSummaryResponse


class BacktestSummaryResponse(BaseModel):
    start: datetime
    end: datetime
    horizon_minutes: int
    status: BacktestStatusSchema
    decision_points: int
    generated_signal_count: int
    overlapping_signal_count: int
    signals_with_overlaps: int
    split_at: datetime | None
    purged_signal_count: int
    configuration: BacktestConfigurationResponse
    current_thresholds: ThresholdEvaluationResponse
    candidate_thresholds: ThresholdEvaluationResponse
    grouped: list[BacktestBucketResponse]
    limitations: list[str]


class BacktestSignalListResponse(BaseModel):
    start: datetime
    end: datetime
    status: BacktestStatusSchema
    decision_points: int
    total_count: int
    limit: int
    truncated: bool
    configuration: BacktestConfigurationResponse
    signals: list[BacktestSignalResponse]
    limitations: list[str]
