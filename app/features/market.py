"""Pure deterministic feature calculations over persisted market history."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from statistics import fmean, median, pstdev
from typing import Callable, Iterable, TypeVar
from uuid import UUID

T = TypeVar("T")
WINDOWS = (
    ("5m", timedelta(minutes=5)),
    ("15m", timedelta(minutes=15)),
    ("1h", timedelta(hours=1)),
    ("3h", timedelta(hours=3)),
    ("24h", timedelta(hours=24)),
)
ROLLING_WINDOW = timedelta(hours=24)
DEFAULT_EXPECTED_INTERVAL = timedelta(minutes=15)
DEFAULT_STALE_AFTER = timedelta(minutes=30)
MIN_ROLLING_OBSERVATIONS = 3
MIN_ZSCORE_BASELINE_OBSERVATIONS = 5
CAPTURE_CLOCK_TOLERANCE = timedelta(minutes=5)


@dataclass(frozen=True, slots=True)
class PriceHistoryPoint:
    player_id: str
    platform: str
    price: int | None
    observed_at: datetime
    capture_id: UUID
    source: str
    captured_at: datetime | None = None
    capture_status: str = "success"
    quality_valid: bool | None = True
    rejected_rows: int = 0


@dataclass(frozen=True, slots=True)
class CaptureQualityPoint:
    observed_at: datetime
    status: str
    quality_valid: bool | None
    rejected_rows: int


@dataclass(frozen=True, slots=True)
class PriceRangeHistoryPoint:
    capture_id: UUID
    event_index: int
    player_id: str
    player_name: str
    rating: int
    position: str
    version: str
    old_min: int
    old_max: int
    new_min: int
    new_max: int
    updated_on: date
    observed_at: datetime
    source: str


@dataclass(frozen=True, slots=True)
class MarketIndexHistoryPoint:
    capture_id: UUID
    platform: str
    current_index: float
    momentum_percent: float
    observed_at: datetime


@dataclass(frozen=True, slots=True)
class WindowChange:
    window: str
    status: str
    baseline_observed_at: datetime | None
    baseline_age_seconds: int | None
    absolute_change: float | None
    percentage_change: float | None
    rate_per_hour: float | None


@dataclass(frozen=True, slots=True)
class RollingStatistics:
    status: str
    observation_count: int
    high: float | None
    low: float | None
    mean: float | None
    median: float | None
    distance_from_mean_percent: float | None
    distance_from_median_percent: float | None
    z_score: float | None
    z_score_status: str
    prior_median: float | None = None
    distance_from_prior_median_percent: float | None = None


@dataclass(frozen=True, slots=True)
class FeatureQuality:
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


@dataclass(frozen=True, slots=True)
class PlayerMarketFeatures:
    player_id: str
    platform: str
    as_of: datetime
    latest_price: int | None
    latest_observed_at: datetime | None
    freshness_seconds: int | None
    is_stale: bool | None
    observation_count_24h: int
    window_changes: tuple[WindowChange, ...]
    rolling_24h: RollingStatistics
    price_range_position_percent: float | None
    price_range_position_status: str
    quality: FeatureQuality
    observation_timestamps_24h: tuple[datetime, ...] = ()


@dataclass(frozen=True, slots=True)
class PlatformMarketFeatures:
    platform: str
    as_of: datetime
    current_index: float | None
    current_momentum_percent: float | None
    freshness_seconds: int | None
    is_stale: bool | None
    observation_count_24h: int
    index_changes: tuple[WindowChange, ...]
    momentum_changes: tuple[WindowChange, ...]


@dataclass(frozen=True, slots=True)
class MarketBreadth:
    window: str
    comparison_count: int
    rising_count: int
    falling_count: int
    flat_count: int
    rising_ratio: float | None
    falling_ratio: float | None


@dataclass(frozen=True, slots=True)
class MarketQuality:
    invalid_quality_capture_count: int
    parser_error_capture_count: int
    rejected_row_count: int
    duplicate_observation_count: int
    conflicting_timestamp_count: int
    missing_interval_count: int


@dataclass(frozen=True, slots=True)
class MarketFeatures:
    as_of: datetime
    platforms: tuple[PlatformMarketFeatures, ...]
    breadth_1h: MarketBreadth
    quality: MarketQuality
    regime: str | None
    regime_status: str


@dataclass(frozen=True, slots=True)
class PriceRangeChangeFeature:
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
    direction: str
    magnitude_coins: int
    seconds_since_change: int
    platform_status: str


def _utc(value: datetime, *, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.astimezone(timezone.utc)


def _visible(items: Iterable[T], as_of: datetime, timestamp: Callable[[T], datetime]) -> list[T]:
    cutoff = _utc(as_of, name="as_of")
    visible: list[T] = []
    for item in items:
        if _utc(timestamp(item), name="observed_at") <= cutoff:
            visible.append(item)
    return visible


def _window_changes(
    values: list[tuple[datetime, float]],
    as_of: datetime,
    *,
    expected_interval: timedelta,
) -> tuple[WindowChange, ...]:
    cutoff = _utc(as_of, name="as_of")
    visible = []
    for timestamp, value in values:
        normalized = _utc(timestamp, name="observed_at")
        if normalized <= cutoff:
            visible.append((normalized, value))
    visible.sort(key=lambda item: item[0])
    latest = visible[-1] if visible else None
    results: list[WindowChange] = []
    for label, window in WINDOWS:
        if latest is None:
            results.append(WindowChange(label, "no_data", None, None, None, None, None))
            continue
        boundary = cutoff - window
        if latest[0] <= boundary:
            results.append(WindowChange(label, "missing_interval", None, None, None, None, None))
            continue
        baselines = [item for item in visible if item[0] <= boundary]
        if not baselines:
            results.append(WindowChange(label, "insufficient_history", None, None, None, None, None))
            continue
        baseline_time, baseline_value = baselines[-1]
        baseline_age = int((boundary - baseline_time).total_seconds())
        allowed_age = min(window, expected_interval)
        if baseline_age > allowed_age.total_seconds():
            results.append(WindowChange(label, "missing_interval", baseline_time, baseline_age, None, None, None))
            continue
        absolute = latest[1] - baseline_value
        percentage = absolute / baseline_value * 100 if baseline_value != 0 else None
        elapsed_hours = (latest[0] - baseline_time).total_seconds() / 3600
        rate = percentage / elapsed_hours if percentage is not None and elapsed_hours > 0 else None
        results.append(WindowChange(label, "available", baseline_time, baseline_age, absolute, percentage, rate))
    return tuple(results)


def _deduplicate_prices(points: list[PriceHistoryPoint]) -> tuple[list[PriceHistoryPoint], int, int]:
    groups: dict[datetime, list[PriceHistoryPoint]] = defaultdict(list)
    for point in points:
        groups[_utc(point.observed_at, name="observed_at")].append(point)
    unique: list[PriceHistoryPoint] = []
    duplicates = conflicts = 0
    for group in groups.values():
        priced = [item for item in group if item.price is not None]
        if len({item.price for item in priced}) > 1:
            conflicts += 1
            continue
        if not priced:
            continue
        duplicates += len(priced) - 1
        unique.append(sorted(priced, key=lambda item: (str(item.capture_id), item.source))[0])
    unique.sort(key=lambda item: _utc(item.observed_at, name="observed_at"))
    return unique, duplicates, conflicts


def compute_player_features(
    player_id: str,
    platform: str,
    observations: Iterable[PriceHistoryPoint],
    capture_quality: Iterable[CaptureQualityPoint],
    *,
    as_of: datetime,
    expected_interval: timedelta = DEFAULT_EXPECTED_INTERVAL,
    stale_after: timedelta = DEFAULT_STALE_AFTER,
) -> PlayerMarketFeatures:
    cutoff = _utc(as_of, name="as_of")
    raw = _visible(
        (item for item in observations if item.player_id == player_id and item.platform == platform),
        cutoff,
        lambda item: item.observed_at,
    )
    priced, duplicate_count, conflict_count = _deduplicate_prices(raw)
    latest = priced[-1] if priced else None
    freshness = (
        int((cutoff - _utc(latest.observed_at, name="observed_at")).total_seconds())
        if latest else None
    )
    within_24h = [
        item for item in priced
        if _utc(item.observed_at, name="observed_at") >= cutoff - ROLLING_WINDOW
    ]
    rolling_values = [float(item.price) for item in within_24h if item.price is not None]
    rolling_count = len(rolling_values)
    current = float(latest.price) if latest and latest.price is not None else None
    if rolling_count < MIN_ROLLING_OBSERVATIONS or current is None:
        rolling = RollingStatistics(
            "insufficient_history", rolling_count, None, None, None, None, None, None, None,
            "insufficient_history", None, None,
        )
    else:
        mean_value = fmean(rolling_values)
        median_value = median(rolling_values)
        previous_values = [
            float(item.price) for item in within_24h[:-1] if item.price is not None
        ]
        prior_median = (
            float(median(previous_values))
            if len(previous_values) >= MIN_ZSCORE_BASELINE_OBSERVATIONS
            else None
        )
        z_score = None
        if len(previous_values) < MIN_ZSCORE_BASELINE_OBSERVATIONS:
            z_status = "insufficient_history"
        else:
            deviation = pstdev(previous_values)
            if deviation > 0 and isfinite(deviation):
                z_score = (current - fmean(previous_values)) / deviation
                z_status = "available"
            else:
                z_status = "flat_history"
        rolling = RollingStatistics(
            "available",
            rolling_count,
            max(rolling_values),
            min(rolling_values),
            mean_value,
            median_value,
            (current - mean_value) / mean_value * 100 if mean_value else None,
            (current - median_value) / median_value * 100 if median_value else None,
            z_score if z_status == "available" else None,
            z_status,
            prior_median,
            (current - prior_median) / prior_median * 100
            if prior_median else None,
        )

    quality_rows = _visible(capture_quality, cutoff, lambda item: item.observed_at)
    quality_24h = [
        item for item in quality_rows
        if _utc(item.observed_at, name="observed_at") >= cutoff - ROLLING_WINDOW
    ]
    missing_intervals = sum(
        _utc(current.observed_at, name="observed_at")
        - _utc(previous.observed_at, name="observed_at")
        > expected_interval * 1.5
        for previous, current in zip(priced, priced[1:])
    )
    inconsistent_timestamps = sum(
        item.captured_at is not None
        and abs(_utc(item.observed_at, name="observed_at")
                - _utc(item.captured_at, name="captured_at")) > CAPTURE_CLOCK_TOLERANCE
        for item in raw
    )
    latest_quality = max(
        quality_rows, key=lambda item: _utc(item.observed_at, name="observed_at"), default=None
    )
    quality = FeatureQuality(
        raw_observation_count=len(raw),
        priced_observation_count=len(priced),
        duplicate_observation_count=duplicate_count,
        conflicting_timestamp_count=conflict_count,
        null_price_count=sum(item.price is None for item in raw),
        missing_interval_count=missing_intervals,
        invalid_quality_capture_count=sum(item.status == "invalid_quality" for item in quality_24h),
        parser_error_capture_count=sum(item.status == "parser_error" for item in quality_24h),
        rejected_row_count=sum(item.rejected_rows for item in quality_24h),
        inconsistent_timestamp_count=inconsistent_timestamps,
        latest_capture_quality_valid=(
            latest_quality.quality_valid if latest_quality
            else latest.quality_valid if latest else None
        ),
        latest_capture_rejected_rows=(
            latest_quality.rejected_rows if latest_quality
            else latest.rejected_rows if latest else None
        ),
    )
    changes = _window_changes(
        [
            (_utc(item.observed_at, name="observed_at"), float(item.price))
            for item in priced if item.price is not None
        ],
        cutoff,
        expected_interval=expected_interval,
    )
    return PlayerMarketFeatures(
        player_id=player_id,
        platform=platform,
        as_of=cutoff,
        latest_price=latest.price if latest else None,
        latest_observed_at=_utc(latest.observed_at, name="observed_at") if latest else None,
        freshness_seconds=freshness,
        is_stale=freshness > stale_after.total_seconds() if freshness is not None else None,
        observation_count_24h=len(within_24h),
        window_changes=changes,
        rolling_24h=rolling,
        # Current platform-specific bounds are not in the player snapshot schema.
        price_range_position_percent=None,
        price_range_position_status="unavailable_platform_specific_current_bounds",
        quality=quality,
        observation_timestamps_24h=tuple(
            _utc(item.observed_at, name="observed_at") for item in within_24h
        ),
    )


def _deduplicate_market(
    points: Iterable[MarketIndexHistoryPoint], as_of: datetime
) -> tuple[list[MarketIndexHistoryPoint], int, int]:
    visible = _visible(points, as_of, lambda item: item.observed_at)
    groups: dict[tuple[str, datetime], list[MarketIndexHistoryPoint]] = defaultdict(list)
    for point in visible:
        groups[(point.platform, _utc(point.observed_at, name="observed_at"))].append(point)
    unique: list[MarketIndexHistoryPoint] = []
    duplicates = conflicts = 0
    for group in groups.values():
        values = {(item.current_index, item.momentum_percent) for item in group}
        if len(values) > 1:
            conflicts += 1
            continue
        duplicates += len(group) - 1
        unique.append(sorted(group, key=lambda item: str(item.capture_id))[0])
    unique.sort(key=lambda item: (item.platform, _utc(item.observed_at, name="observed_at")))
    return unique, duplicates, conflicts


def compute_market_features(
    observations: Iterable[MarketIndexHistoryPoint],
    capture_quality: Iterable[CaptureQualityPoint],
    *,
    as_of: datetime,
    expected_interval: timedelta = DEFAULT_EXPECTED_INTERVAL * 3,
    stale_after: timedelta = DEFAULT_STALE_AFTER * 2,
) -> MarketFeatures:
    cutoff = _utc(as_of, name="as_of")
    unique, duplicate_count, conflict_count = _deduplicate_market(observations, cutoff)
    quality_rows = _visible(capture_quality, cutoff, lambda item: item.observed_at)
    quality_24h = [
        item for item in quality_rows
        if _utc(item.observed_at, name="observed_at") >= cutoff - ROLLING_WINDOW
    ]
    by_platform: dict[str, list[MarketIndexHistoryPoint]] = defaultdict(list)
    for item in unique:
        by_platform[item.platform].append(item)

    platform_features: list[PlatformMarketFeatures] = []
    for platform in ("pc", "ps"):
        series = by_platform.get(platform, [])
        latest = series[-1] if series else None
        index_changes = _window_changes(
            [(_utc(item.observed_at, name="observed_at"), item.current_index) for item in series],
            cutoff,
            expected_interval=expected_interval,
        )
        momentum_changes = _window_changes(
            [(_utc(item.observed_at, name="observed_at"), item.momentum_percent) for item in series],
            cutoff,
            expected_interval=expected_interval,
        )
        freshness = (
            int((cutoff - _utc(latest.observed_at, name="observed_at")).total_seconds())
            if latest else None
        )
        platform_features.append(PlatformMarketFeatures(
            platform=platform,
            as_of=cutoff,
            current_index=latest.current_index if latest else None,
            current_momentum_percent=latest.momentum_percent if latest else None,
            freshness_seconds=freshness,
            is_stale=freshness > stale_after.total_seconds() if freshness is not None else None,
            observation_count_24h=sum(
                _utc(item.observed_at, name="observed_at") >= cutoff - ROLLING_WINDOW
                for item in series
            ),
            index_changes=index_changes,
            momentum_changes=momentum_changes,
        ))

    rising = falling = flat = 0
    breadth_cutoff = cutoff - timedelta(hours=1)
    for series in by_platform.values():
        recent = [
            item for item in series
            if _utc(item.observed_at, name="observed_at") >= breadth_cutoff
        ]
        for previous, current in zip(recent, recent[1:]):
            delta = current.current_index - previous.current_index
            rising += int(delta > 0)
            falling += int(delta < 0)
            flat += int(delta == 0)
    comparisons = rising + falling + flat
    breadth = MarketBreadth(
        window="1h",
        comparison_count=comparisons,
        rising_count=rising,
        falling_count=falling,
        flat_count=flat,
        rising_ratio=rising / comparisons if comparisons else None,
        falling_ratio=falling / comparisons if comparisons else None,
    )
    quality = MarketQuality(
        invalid_quality_capture_count=sum(item.status == "invalid_quality" for item in quality_24h),
        parser_error_capture_count=sum(item.status == "parser_error" for item in quality_24h),
        rejected_row_count=sum(item.rejected_rows for item in quality_24h),
        duplicate_observation_count=duplicate_count,
        conflicting_timestamp_count=conflict_count,
        missing_interval_count=sum(
            _utc(current.observed_at, name="observed_at")
            - _utc(previous.observed_at, name="observed_at")
            > expected_interval * 1.5
            for series in by_platform.values()
            for previous, current in zip(series, series[1:])
        ),
    )
    return MarketFeatures(
        cutoff,
        tuple(platform_features),
        breadth,
        quality,
        regime=None,
        regime_status="not_defined_without_validated_thresholds",
    )


def compute_price_range_features(
    events: Iterable[PriceRangeHistoryPoint],
    *,
    as_of: datetime,
) -> tuple[PriceRangeChangeFeature, ...]:
    cutoff = _utc(as_of, name="as_of")
    visible = _visible(events, cutoff, lambda item: item.observed_at)
    results: list[PriceRangeChangeFeature] = []
    ordered = sorted(
        visible,
        key=lambda item: (
            _utc(item.observed_at, name="observed_at"), str(item.capture_id), item.event_index
        ),
    )
    for event in ordered:
        min_change = event.new_min - event.old_min
        max_change = event.new_max - event.old_max
        expanding = min_change < 0 or max_change > 0
        contracting = min_change > 0 or max_change < 0
        direction = (
            "mixed" if expanding and contracting
            else "expanded" if expanding
            else "contracted" if contracting
            else "unchanged"
        )
        age = int((cutoff - _utc(event.observed_at, name="observed_at")).total_seconds())
        results.append(PriceRangeChangeFeature(
            capture_id=event.capture_id,
            event_index=event.event_index,
            player_id=event.player_id,
            player_name=event.player_name,
            rating=event.rating,
            position=event.position,
            version=event.version,
            platform=None,
            observed_at=_utc(event.observed_at, name="observed_at"),
            source_updated_on=event.updated_on,
            old_min=event.old_min,
            old_max=event.old_max,
            new_min=event.new_min,
            new_max=event.new_max,
            minimum_change=min_change,
            maximum_change=max_change,
            minimum_change_percent=min_change / event.old_min * 100 if event.old_min else None,
            maximum_change_percent=max_change / event.old_max * 100 if event.old_max else None,
            direction=direction,
            magnitude_coins=abs(min_change) + abs(max_change),
            seconds_since_change=max(0, age),
            platform_status="not_available_in_source_contract",
        ))
    return tuple(results)
