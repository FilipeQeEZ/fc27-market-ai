"""API response contracts for deterministic market features."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


FeatureStatus = Literal[
    "available", "no_data", "insufficient_history", "missing_interval"
]


class WindowChangeResponse(BaseModel):
    window: str
    status: FeatureStatus
    baseline_observed_at: datetime | None
    baseline_age_seconds: int | None
    absolute_change: float | None
    percentage_change: float | None
    rate_per_hour: float | None


class RollingStatisticsResponse(BaseModel):
    status: Literal["available", "insufficient_history"]
    observation_count: int
    high: float | None
    low: float | None
    mean: float | None
    median: float | None
    distance_from_mean_percent: float | None
    distance_from_median_percent: float | None
    z_score: float | None
    z_score_status: Literal["available", "insufficient_history", "flat_history"]


class PlayerFeatureQualityResponse(BaseModel):
    raw_observation_count: int
    priced_observation_count: int
    duplicate_observation_count: int
    conflicting_timestamp_count: int
    null_price_count: int
    missing_interval_count: int
    invalid_quality_capture_count: int
    parser_error_capture_count: int
    rejected_row_count: int
    inconsistent_timestamp_count: int
    latest_capture_quality_valid: bool | None
    latest_capture_rejected_rows: int | None


class PlayerMarketFeaturesResponse(BaseModel):
    player_id: str
    platform: str
    as_of: datetime
    latest_price: int | None
    latest_observed_at: datetime | None
    freshness_seconds: int | None
    is_stale: bool | None
    observation_count_24h: int
    window_changes: list[WindowChangeResponse]
    rolling_24h: RollingStatisticsResponse
    price_range_position_percent: float | None
    price_range_position_status: str
    quality: PlayerFeatureQualityResponse


class PlatformMarketFeaturesResponse(BaseModel):
    platform: str
    as_of: datetime
    current_index: float | None
    current_momentum_percent: float | None
    freshness_seconds: int | None
    is_stale: bool | None
    observation_count_24h: int
    index_changes: list[WindowChangeResponse]
    momentum_changes: list[WindowChangeResponse]


class MarketBreadthResponse(BaseModel):
    window: str
    comparison_count: int
    rising_count: int
    falling_count: int
    flat_count: int
    rising_ratio: float | None
    falling_ratio: float | None


class MarketQualityResponse(BaseModel):
    invalid_quality_capture_count: int
    parser_error_capture_count: int
    rejected_row_count: int
    duplicate_observation_count: int
    conflicting_timestamp_count: int
    missing_interval_count: int


class MarketFeaturesResponse(BaseModel):
    as_of: datetime
    platforms: list[PlatformMarketFeaturesResponse]
    breadth_1h: MarketBreadthResponse
    quality: MarketQualityResponse
    regime: None = None
    regime_status: str


class PriceRangeChangeFeatureResponse(BaseModel):
    capture_id: UUID
    event_index: int
    player_id: str
    player_name: str
    rating: int
    position: str
    version: str
    platform: str | None
    observed_at: datetime
    source_updated_on: date
    old_min: int
    old_max: int
    new_min: int
    new_max: int
    minimum_change: int
    maximum_change: int
    minimum_change_percent: float | None
    maximum_change_percent: float | None
    direction: Literal["expanded", "contracted", "mixed", "unchanged"]
    magnitude_coins: int
    seconds_since_change: int
    platform_status: str
