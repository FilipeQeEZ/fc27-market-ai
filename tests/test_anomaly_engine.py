from datetime import date, datetime, timedelta, timezone
from dataclasses import replace
from uuid import uuid4

import pytest

from app.features.anomalies import (
    _score,
    detect_market_anomalies,
    detect_player_anomalies,
    filter_anomalies,
)
from app.features.market import (
    CaptureQualityPoint,
    MarketIndexHistoryPoint,
    PriceHistoryPoint,
    PriceRangeChangeFeature,
    compute_market_features,
    compute_player_features,
    compute_price_range_features,
    PriceRangeHistoryPoint,
)


T0 = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)


def player_features(prices, *, interval=5, as_of=None, quality=()):
    points = [PriceHistoryPoint(
        "506", "pc", price, T0 + timedelta(minutes=step * interval), uuid4(), "futbin",
        captured_at=T0 + timedelta(minutes=step * interval),
    ) for step, price in enumerate(prices)]
    return compute_player_features(
        "506", "pc", points, quality,
        as_of=as_of or points[-1].observed_at,
        expected_interval=timedelta(minutes=interval),
        stale_after=timedelta(minutes=30),
    )


def market_features(indexes, *, interval=30, as_of=None, platform="pc", momentum=None):
    values = [MarketIndexHistoryPoint(
        uuid4(), platform, value,
        (momentum or [0.0] * len(indexes))[index],
        T0 + timedelta(minutes=index * interval),
    ) for index, value in enumerate(indexes)]
    return compute_market_features(
        values, [], as_of=as_of or values[-1].observed_at,
        expected_interval=timedelta(minutes=interval),
        stale_after=timedelta(hours=1),
    )


def range_feature(*, observed_at=T0, minimum_pct=-40, maximum_pct=50):
    return PriceRangeChangeFeature(
        capture_id=uuid4(), event_index=0, player_id="506", player_name="Test Player",
        rating=90, position="ST", version="special", platform=None,
        observed_at=observed_at, source_updated_on=date(2026, 10, 7),
        old_min=100_000, old_max=200_000, new_min=60_000, new_max=300_000,
        minimum_change=-40_000, maximum_change=100_000,
        minimum_change_percent=minimum_pct, maximum_change_percent=maximum_pct,
        direction="expanded", magnitude_coins=140_000,
        seconds_since_change=0, platform_status="not_available_in_source_contract",
    )


def types(result):
    return {item.anomaly_type for item in result.anomalies}


def test_flat_and_normal_noisy_history_does_not_raise_anomaly():
    flat = detect_player_anomalies(player_features([100_000] * 8))
    noisy = detect_player_anomalies(player_features([100_000, 101_000, 99_000, 100_500, 98_500, 101_000, 99_500, 100_000]))
    assert "PRICE_LEVEL_ANOMALY" not in types(flat)
    assert "PRICE_MOVE_ANOMALY" not in types(flat)
    assert not noisy.anomalies


@pytest.mark.parametrize("last, direction", [(160_000, "spike"), (60_000, "crash")])
def test_level_outlier_and_large_move_are_reported_with_weak_short_history_confidence(last, direction):
    result = detect_player_anomalies(player_features([100_000, 99_000, 101_000, 100_000, 102_000, last]))
    assert {"PRICE_LEVEL_ANOMALY", "PRICE_MOVE_ANOMALY"} <= types(result)
    level = next(item for item in result.anomalies if item.anomaly_type == "PRICE_LEVEL_ANOMALY")
    move = next(item for item in result.anomalies if item.anomaly_type == "PRICE_MOVE_ANOMALY")
    assert level.data_sufficiency == "statistical_baseline"
    assert level.confidence_status == "weak"
    assert move.confidence_status == "weak"
    assert move.actual_value > 0 if direction == "spike" else move.actual_value < 0


def test_slow_trend_and_zero_dispersion_do_not_claim_statistical_anomaly():
    flat_shift = detect_player_anomalies(player_features([100_000] * 6 + [110_000]))
    assert "PRICE_LEVEL_ANOMALY" not in types(flat_shift)
    assert any("zero" not in check.reason.lower() for check in flat_shift.checks)

    flat_outlier = detect_player_anomalies(player_features([100_000] * 6 + [140_000]))
    level = next(item for item in flat_outlier.anomalies
                 if item.anomaly_type == "PRICE_LEVEL_ANOMALY")
    assert level.data_sufficiency == "heuristic"
    assert level.confidence_status == "weak"

    slow = detect_player_anomalies(player_features([100_000, 101_000, 102_000, 103_000, 104_000, 105_000, 106_000, 107_000]))
    assert "PRICE_MOVE_ANOMALY" not in types(slow)


def test_level_median_baseline_excludes_current_observation():
    features = player_features([100_000, 100_000, 100_000, 100_000, 200_000, 125_000])
    level = next(item for item in detect_player_anomalies(features).anomalies
                 if item.anomaly_type == "PRICE_LEVEL_ANOMALY")
    assert level.primary_metric == "distance_from_prior_median_percent"
    assert level.baseline_value == 100_000
    assert level.deviation == pytest.approx(25.0)


def test_sudden_acceleration_is_detected_after_quiet_history():
    result = detect_player_anomalies(player_features([100_000, 100_100, 100_200, 100_300, 100_400, 100_500, 120_000]))
    move = next(item for item in result.anomalies if item.anomaly_type == "PRICE_MOVE_ANOMALY")
    assert move.anomaly_score >= 50
    assert move.primary_metric.endswith("_return_percent")


def test_exact_window_boundary_is_usable_but_a_wide_gap_is_not():
    exact = detect_player_anomalies(player_features([100_000, 110_000], interval=5))
    assert "PRICE_MOVE_ANOMALY" in types(exact)

    sparse = player_features([100_000, 110_000], interval=40)
    assert all(item.status != "available" for item in sparse.window_changes)
    sparse_result = detect_player_anomalies(sparse)
    move_check = next(item for item in sparse_result.checks if item.anomaly_type == "PRICE_MOVE_ANOMALY")
    assert move_check.status == "insufficient_history"

    trigger_only = detect_player_anomalies(player_features([100_000, 108_000], interval=5))
    trigger = next(item for item in trigger_only.anomalies
                   if item.anomaly_type == "PRICE_MOVE_ANOMALY")
    assert trigger.anomaly_score == 25
    assert trigger.severity == "low"


def test_card_divergence_from_market_index_is_detected_on_aligned_window():
    prices = player_features([100_000, 100_000, 120_000], interval=30)
    market = market_features([100.0, 99.0, 98.0], interval=30)
    result = detect_player_anomalies(prices, market=market)
    relative = next(item for item in result.anomalies if item.anomaly_type == "RELATIVE_MARKET_ANOMALY")
    assert relative.actual_value == pytest.approx(22.0)
    assert {item.metric for item in relative.supporting_evidence} >= {
        "card_return_percent", "market_index_return_percent"
    }

    misaligned_market = market_features([100.0, 98.0], interval=30, as_of=T0 + timedelta(hours=1))
    misaligned_result = detect_player_anomalies(prices, market=misaligned_market)
    assert "RELATIVE_MARKET_ANOMALY" not in types(misaligned_result)
    relative_check = next(item for item in misaligned_result.checks
                          if item.anomaly_type == "RELATIVE_MARKET_ANOMALY")
    assert relative_check.status == "insufficient_history"


def test_relative_market_rejects_market_features_from_after_as_of():
    prices = player_features([100_000, 100_000, 120_000], interval=30)
    future_market = market_features([100.0, 99.0], interval=30,
                                    as_of=prices.as_of + timedelta(minutes=5))
    with pytest.raises(ValueError, match="market feature timestamp"):
        detect_player_anomalies(prices, market=future_market)


def test_market_spike_and_crash_detected_but_flat_index_is_normal():
    spike = detect_market_anomalies(market_features([100.0, 111.0], interval=60))
    crash = detect_market_anomalies(market_features([100.0, 89.0], interval=60))
    flat = detect_market_anomalies(market_features([100.0, 100.0, 100.0], interval=30))
    assert "MARKET_ANOMALY" in types(spike)
    assert "MARKET_ANOMALY" in types(crash)
    assert not flat.anomalies

    noisy = detect_market_anomalies(
        market_features([100.0, 102.0, 99.0, 101.0, 100.0], interval=5,
                        momentum=[1.0, -1.0, 0.5, -0.5, 1.0])
    )
    assert not noisy.anomalies


def test_stale_market_index_suppresses_market_anomaly():
    stale = detect_market_anomalies(
        market_features([100.0], as_of=T0 + timedelta(hours=2))
    )
    check = next(item for item in stale.checks if item.anomaly_type == "MARKET_ANOMALY"
                 and "pc" in item.reason)
    assert check.status == "stale_data"


def test_empty_market_with_parser_errors_reports_insufficient_quality():
    invalid = CaptureQualityPoint(T0, "parser_error", None, 4)
    market = compute_market_features([], [invalid], as_of=T0)
    result = detect_market_anomalies(market)
    assert result.status == "insufficient_quality"
    market_check = next(item for item in result.checks if item.anomaly_type == "MARKET_ANOMALY")
    assert market_check.status == "insufficient_quality"


def test_large_recent_price_range_change_is_detected_and_platform_remains_unknown():
    range_change = range_feature()
    result = detect_market_anomalies(market_features([100.0, 100.0]), price_ranges=(range_change,))
    anomaly = next(item for item in result.anomalies if item.anomaly_type == "PRICE_RANGE_ANOMALY")
    assert anomaly.player_id == "506"
    assert anomaly.platform is None
    assert anomaly.data_sufficiency == "single_event"
    assert anomaly.confidence < 50


def test_range_coin_trigger_edge_and_three_hour_cutoff_use_as_of():
    as_of = T0 + timedelta(hours=3)
    base = range_feature(observed_at=T0)
    edge = replace(base, old_min=500_000, new_min=450_000,
                   minimum_change=-50_000, minimum_change_percent=-10,
                   old_max=200_000, new_max=200_000, maximum_change=0,
                   maximum_change_percent=0, seconds_since_change=0)
    market = market_features([100.0, 100.0], as_of=as_of)
    result = detect_market_anomalies(market, price_ranges=(edge,))
    assert "PRICE_RANGE_ANOMALY" in types(result)  # exact 50,000 coin trigger, exactly 3h old

    below = replace(edge, minimum_change=-49_999, new_min=450_001,
                    minimum_change_percent=-9.9998)
    assert "PRICE_RANGE_ANOMALY" not in types(detect_market_anomalies(market, price_ranges=(below,)))
    outside_window = replace(edge, observed_at=T0 - timedelta(seconds=1))
    assert "PRICE_RANGE_ANOMALY" not in types(
        detect_market_anomalies(market, price_ranges=(outside_window,))
    )


def test_score_caps_extremes_and_has_defined_nonfinite_handling():
    assert _score(1.0) == 25
    assert _score(4.0) == 100
    assert _score(1e300) == 100
    assert _score(float("inf")) == 100
    assert _score(float("nan")) == 0


def test_insufficient_history_staleness_and_invalid_quality_are_explicit():
    short = detect_player_anomalies(player_features([100_000]))
    assert next(check for check in short.checks if check.anomaly_type == "PRICE_LEVEL_ANOMALY").status == "insufficient_history"

    stale_features = player_features([100_000], as_of=T0 + timedelta(hours=1))
    stale = detect_player_anomalies(stale_features)
    assert next(check for check in stale.checks if check.anomaly_type == "PRICE_LEVEL_ANOMALY").status == "stale_data"

    bad_capture = CaptureQualityPoint(T0 + timedelta(minutes=25), "invalid_quality", False, 3)
    quality_features = player_features([100_000, 100_000, 100_000, 100_000, 100_000, 160_000], quality=(bad_capture,))
    quality_result = detect_player_anomalies(quality_features)
    assert next(check for check in quality_result.checks if check.anomaly_type == "PRICE_LEVEL_ANOMALY").status == "insufficient_quality"


def test_duplicate_observations_are_deduplicated_before_anomaly_confidence():
    observed = [T0 + timedelta(minutes=step * 5) for step in range(6)]
    points = [PriceHistoryPoint("506", "pc", price, at, uuid4(), "futbin")
              for at, price in zip(observed, [100_000] * 5 + [140_000])]
    duplicate = PriceHistoryPoint("506", "pc", 140_000, observed[-1], uuid4(), "futbin-replay")
    deduped = compute_player_features(
        "506", "pc", [*points, duplicate], [], as_of=observed[-1],
        expected_interval=timedelta(minutes=5),
    )
    assert deduped.quality.duplicate_observation_count == 1
    assert deduped.observation_count_24h == 6
    move = next(item for item in detect_player_anomalies(deduped).anomalies
                if item.anomaly_type == "PRICE_MOVE_ANOMALY")
    assert move.confidence == 45  # six distinct points, not seven rows including the duplicate


def test_future_prices_market_and_range_events_do_not_leak_at_as_of():
    as_of = T0 + timedelta(minutes=25)
    base = [PriceHistoryPoint("506", "pc", value, T0 + timedelta(minutes=step * 5), uuid4(), "futbin")
            for step, value in enumerate([100_000, 100_100, 100_000, 100_200, 100_000, 100_100])]
    before = compute_player_features("506", "pc", base, [], as_of=as_of,
                                     expected_interval=timedelta(minutes=5))
    future = PriceHistoryPoint("506", "pc", 500_000, as_of + timedelta(minutes=5), uuid4(), "futbin")
    after = compute_player_features("506", "pc", [*base, future], [], as_of=as_of,
                                    expected_interval=timedelta(minutes=5))
    assert detect_player_anomalies(before) == detect_player_anomalies(after)
    assert all(timestamp <= as_of for item in detect_player_anomalies(after).anomalies
               for timestamp in item.feature_timestamps)

    corrupted_features = replace(after, observation_timestamps_24h=(as_of + timedelta(seconds=1),))
    with pytest.raises(ValueError, match="feature timestamps must be at or before as_of"):
        detect_player_anomalies(corrupted_features)

    market_base = [
        MarketIndexHistoryPoint(uuid4(), "pc", 100.0, 0.0, as_of - timedelta(minutes=5)),
        MarketIndexHistoryPoint(uuid4(), "pc", 100.0, 0.0, as_of),
    ]
    earlier_market = compute_market_features(
        market_base, [], as_of=as_of, expected_interval=timedelta(minutes=5),
        stale_after=timedelta(hours=1),
    )
    future_market = MarketIndexHistoryPoint(uuid4(), "pc", 500.0, 90.0, as_of + timedelta(minutes=5))
    with_future = compute_market_features(
        [*market_base, future_market],
        [], as_of=as_of, expected_interval=timedelta(minutes=5), stale_after=timedelta(hours=1),
    )
    assert detect_market_anomalies(earlier_market).anomalies == detect_market_anomalies(with_future).anomalies
    assert all(timestamp <= as_of for item in detect_market_anomalies(with_future).anomalies
               for timestamp in item.feature_timestamps)
    bad_platform = replace(with_future.platforms[0], as_of=as_of + timedelta(seconds=1))
    with pytest.raises(ValueError, match="platform feature timestamp"):
        detect_market_anomalies(replace(with_future, platforms=(bad_platform, *with_future.platforms[1:])))

    range_event = PriceRangeHistoryPoint(uuid4(), 0, "506", "Test Player", 90, "ST", "special",
                                         100_000, 200_000, 100_000, 200_000, date(2026, 10, 7),
                                         as_of + timedelta(minutes=5), "futbin")
    assert not compute_price_range_features((range_event,), as_of=as_of)


def test_anomaly_identity_and_results_are_deterministic_and_filters_apply():
    features = player_features([100_000, 100_000, 100_000, 100_000, 100_000, 140_000])
    first = detect_player_anomalies(features)
    second = detect_player_anomalies(features)
    assert first == second
    filtered = filter_anomalies(first, minimum_score=101)
    assert not filtered.anomalies
    assert filtered.status == first.status


def test_timezone_awareness_is_enforced_by_upstream_features():
    with pytest.raises(ValueError, match="as_of must be timezone-aware"):
        compute_player_features("506", "pc", [], [], as_of=datetime(2026, 10, 7))
