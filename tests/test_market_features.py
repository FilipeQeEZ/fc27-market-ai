from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.features.market import (
    CaptureQualityPoint,
    MarketIndexHistoryPoint,
    PriceHistoryPoint,
    PriceRangeHistoryPoint,
    compute_market_features,
    compute_player_features,
    compute_price_range_features,
)


T0 = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)


def price_point(minutes: int, price: int | None, *, capture_id=None, captured_at=None):
    return PriceHistoryPoint(
        player_id="506",
        platform="pc",
        price=price,
        observed_at=T0 + timedelta(minutes=minutes),
        capture_id=capture_id or uuid4(),
        source="futbin",
        captured_at=captured_at,
    )


def change(result, window: str):
    return next(item for item in result.window_changes if item.window == window)


def test_player_features_latest_and_exact_window_boundary() -> None:
    result = compute_player_features(
        "506", "pc", [price_point(0, 100_000), price_point(5, 110_000)], [],
        as_of=T0 + timedelta(minutes=5),
        expected_interval=timedelta(minutes=5),
    )
    five_minute = change(result, "5m")
    assert result.latest_price == 110_000
    assert five_minute.status == "available"
    assert five_minute.baseline_observed_at == T0
    assert five_minute.baseline_age_seconds == 0
    assert five_minute.absolute_change == 10_000
    assert five_minute.percentage_change == 10
    assert five_minute.rate_per_hour == 120


def test_insufficient_history_returns_null_changes_and_statistics() -> None:
    result = compute_player_features("506", "pc", [price_point(0, 100)], [], as_of=T0)
    assert result.latest_price == 100
    assert result.observation_count_24h == 1
    assert result.rolling_24h.status == "insufficient_history"
    assert result.rolling_24h.mean is None
    assert all(item.status == "insufficient_history" for item in result.window_changes)


def test_future_observations_and_future_quality_never_leak_into_as_of() -> None:
    future_quality = CaptureQualityPoint(T0 + timedelta(minutes=10), "parser_error", False, 9)
    result = compute_player_features(
        "506", "pc", [price_point(0, 100), price_point(5, 110), price_point(10, 900)],
        [future_quality], as_of=T0 + timedelta(minutes=5),
        expected_interval=timedelta(minutes=5),
    )
    assert result.latest_price == 110
    assert result.quality.raw_observation_count == 2
    assert result.quality.parser_error_capture_count == 0
    assert change(result, "5m").absolute_change == 10


def test_stale_latest_price_is_marked_and_windows_without_recent_points_are_null() -> None:
    result = compute_player_features(
        "506", "pc", [price_point(0, 100)], [],
        as_of=T0 + timedelta(hours=1), stale_after=timedelta(minutes=30),
    )
    assert result.latest_price == 100
    assert result.is_stale is True
    assert [item.status for item in result.window_changes] == [
        "missing_interval", "missing_interval", "missing_interval",
        "insufficient_history", "insufficient_history",
    ]


def test_duplicate_identical_observations_are_collapsed_but_conflicting_timestamp_is_excluded() -> None:
    duplicate_time = T0 + timedelta(minutes=5)
    first = price_point(5, 110, capture_id=uuid4())
    duplicate = price_point(5, 110, capture_id=uuid4())
    conflict = price_point(5, 111, capture_id=uuid4())
    result = compute_player_features(
        "506", "pc", [price_point(0, 100), first, duplicate], [], as_of=duplicate_time,
        expected_interval=timedelta(minutes=5),
    )
    assert result.latest_price == 110
    assert result.quality.duplicate_observation_count == 1
    assert result.quality.conflicting_timestamp_count == 0

    conflicted = compute_player_features(
        "506", "pc", [price_point(0, 100), first, duplicate, conflict], [], as_of=duplicate_time,
    )
    assert conflicted.latest_price == 100
    assert conflicted.quality.conflicting_timestamp_count == 1


def test_missing_intervals_null_short_window_and_are_reported() -> None:
    result = compute_player_features(
        "506", "pc", [price_point(0, 100), price_point(30, 120)], [],
        as_of=T0 + timedelta(minutes=30), expected_interval=timedelta(minutes=15),
    )
    assert result.quality.missing_interval_count == 1
    assert change(result, "5m").status == "missing_interval"
    assert change(result, "5m").absolute_change is None
    assert change(result, "15m").status == "available"
    assert change(result, "15m").absolute_change == 20


def test_flat_prices_have_zero_changes_and_no_division_by_zero_z_score() -> None:
    history = [price_point(step * 5, 100) for step in range(6)]
    result = compute_player_features(
        "506", "pc", history, [], as_of=T0 + timedelta(minutes=25),
        expected_interval=timedelta(minutes=5),
    )
    assert result.rolling_24h.status == "available"
    assert result.rolling_24h.high == result.rolling_24h.low == 100
    assert result.rolling_24h.z_score is None
    assert result.rolling_24h.z_score_status == "flat_history"
    assert change(result, "5m").absolute_change == 0
    assert change(result, "5m").percentage_change == 0


def test_outlier_z_score_is_computed_against_prior_history() -> None:
    prices = [100, 101, 99, 100, 102, 160]
    history = [price_point(step * 5, price) for step, price in enumerate(prices)]
    result = compute_player_features(
        "506", "pc", history, [], as_of=T0 + timedelta(minutes=25),
        expected_interval=timedelta(minutes=5),
    )
    assert result.rolling_24h.z_score_status == "available"
    assert result.rolling_24h.z_score is not None
    assert result.rolling_24h.z_score > 10


def test_quality_invalid_capture_rejections_and_client_timestamp_skew_are_reported() -> None:
    point = price_point(0, 100, captured_at=T0 - timedelta(minutes=10))
    quality = [
        CaptureQualityPoint(T0, "invalid_quality", False, 4),
        CaptureQualityPoint(T0, "parser_error", None, 0),
    ]
    result = compute_player_features("506", "pc", [point], quality, as_of=T0)
    assert result.quality.invalid_quality_capture_count == 1
    assert result.quality.parser_error_capture_count == 1
    assert result.quality.rejected_row_count == 4
    assert result.quality.inconsistent_timestamp_count == 1


def test_naive_as_of_and_observation_timestamps_are_rejected() -> None:
    with pytest.raises(ValueError, match="as_of must be timezone-aware"):
        compute_player_features("506", "pc", [], [], as_of=datetime(2026, 10, 1))
    with pytest.raises(ValueError, match="observed_at must be timezone-aware"):
        compute_player_features("506", "pc", [
            PriceHistoryPoint("506", "pc", 100, datetime(2026, 10, 1), uuid4(), "futbin")
        ], [], as_of=T0)


def test_market_index_changes_momentum_breadth_quality_and_future_filter() -> None:
    snapshots = []
    for minute, pc, ps, pc_momentum, ps_momentum in (
        (0, 100.0, 200.0, 1.0, -1.0),
        (30, 110.0, 190.0, 2.0, -2.0),
        (60, 110.0, 180.0, 2.0, -3.0),
        (90, 999.0, 999.0, 99.0, 99.0),
    ):
        for platform, index, momentum in (("pc", pc, pc_momentum), ("ps", ps, ps_momentum)):
            snapshots.append(MarketIndexHistoryPoint(
                uuid4(), platform, index, momentum, T0 + timedelta(minutes=minute)
            ))
    invalid = CaptureQualityPoint(T0 + timedelta(minutes=50), "invalid_quality", False, 2)
    result = compute_market_features(
        snapshots, [invalid], as_of=T0 + timedelta(minutes=60),
        expected_interval=timedelta(minutes=30),
    )
    pc = next(item for item in result.platforms if item.platform == "pc")
    ps = next(item for item in result.platforms if item.platform == "ps")
    assert pc.current_index == 110.0
    assert ps.current_index == 180.0
    assert next(item for item in pc.index_changes if item.window == "1h").absolute_change == 10
    assert next(item for item in ps.momentum_changes if item.window == "1h").absolute_change == -2
    assert result.breadth_1h.rising_count == 1
    assert result.breadth_1h.falling_count == 2
    assert result.breadth_1h.flat_count == 1
    assert result.breadth_1h.rising_ratio == 0.25
    assert result.breadth_1h.falling_ratio == 0.5
    assert result.quality.invalid_quality_capture_count == 1
    assert result.quality.missing_interval_count == 0
    assert result.regime is None


def test_market_duplicates_and_staleness_are_explicit() -> None:
    point = MarketIndexHistoryPoint(uuid4(), "pc", 100, 0, T0)
    duplicate = MarketIndexHistoryPoint(uuid4(), "pc", 100, 0, T0)
    result = compute_market_features(
        [point, duplicate], [], as_of=T0 + timedelta(hours=2),
    )
    pc = next(item for item in result.platforms if item.platform == "pc")
    assert result.quality.duplicate_observation_count == 1
    assert result.quality.missing_interval_count == 0
    assert pc.is_stale is True
    assert pc.current_index == 100
    assert result.breadth_1h.comparison_count == 0
    assert result.breadth_1h.rising_ratio is None


def range_event(*, old_min=100, old_max=200, new_min=80, new_max=250, minute=0):
    return PriceRangeHistoryPoint(
        capture_id=uuid4(), event_index=0, player_id="506", player_name="Test Player",
        rating=90, position="ST", version="special", old_min=old_min, old_max=old_max,
        new_min=new_min, new_max=new_max, updated_on=date(2026, 10, 1),
        observed_at=T0 + timedelta(minutes=minute), source="futbin",
    )


def test_price_range_expansion_features_platform_unknown_and_future_events_excluded() -> None:
    event = range_event()
    future = range_event(minute=10)
    result = compute_price_range_features([event, future], as_of=T0 + timedelta(minutes=5))
    assert len(result) == 1
    feature = result[0]
    assert feature.player_id == "506"
    assert feature.platform is None
    assert feature.platform_status == "not_available_in_source_contract"
    assert feature.minimum_change == -20
    assert feature.maximum_change == 50
    assert feature.minimum_change_percent == -20
    assert feature.maximum_change_percent == 25
    assert feature.direction == "expanded"
    assert feature.magnitude_coins == 70
    assert feature.seconds_since_change == 300


@pytest.mark.parametrize(
    ("old_min", "old_max", "new_min", "new_max", "direction"),
    [(100, 200, 120, 180, "contracted"), (100, 200, 120, 250, "mixed"), (100, 200, 100, 200, "unchanged")],
)
def test_price_range_direction_and_zero_baseline(
    old_min, old_max, new_min, new_max, direction
) -> None:
    event = range_event(
        old_min=old_min, old_max=old_max, new_min=new_min, new_max=new_max
    )
    feature = compute_price_range_features([event], as_of=T0)[0]
    assert feature.direction == direction
    zero = range_event(old_min=0, old_max=0, new_min=5, new_max=10)
    zero_feature = compute_price_range_features([zero], as_of=T0)[0]
    assert zero_feature.minimum_change_percent is None
    assert zero_feature.maximum_change_percent is None
