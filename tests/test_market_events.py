from dataclasses import replace
from datetime import datetime, timedelta, timezone, date
from uuid import uuid4

import pytest

from app.features.anomalies import AnomalyEvidence, MarketAnomaly
from app.features.events import (
    _historical_window_returns,
    _return,
    classify_market_regime,
    detect_anomaly_clusters,
    detect_market_events,
    detect_price_range_events,
)
from app.features.market import (
    MarketIndexHistoryPoint,
    PriceRangeChangeFeature,
    compute_market_features,
)


T0 = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)


def history_fn(*, pc_fn=lambda i: 100.0, ps_fn=lambda i: 100.0, count=49, interval_minutes=15):
    points = []
    for index in range(count):
        at = T0 - timedelta(minutes=(count - index - 1) * interval_minutes)
        points.append(MarketIndexHistoryPoint(uuid4(), "pc", pc_fn(index), 0.0, at))
        points.append(MarketIndexHistoryPoint(uuid4(), "ps", ps_fn(index), 0.0, at))
    return tuple(points)


def features_for(points, as_of=T0):
    return compute_market_features(points, [], as_of=as_of,
                                   expected_interval=timedelta(minutes=15),
                                   stale_after=timedelta(minutes=30))


def ramp(change_pc, change_ps, count=49):
    return history_fn(
        pc_fn=lambda i: 100 * (1 + change_pc * i / (count - 1)),
        ps_fn=lambda i: 100 * (1 + change_ps * i / (count - 1)), count=count,
    )


def anomaly(player_id, platform="pc", direction=1, at=T0, anomaly_id=None):
    return MarketAnomaly(
        anomaly_id=anomaly_id or uuid4(), anomaly_type="PRICE_MOVE_ANOMALY",
        player_id=player_id, platform=platform, detected_at=T0, anomaly_score=60,
        severity="medium", confidence=55, confidence_status="moderate",
        primary_metric="15m_return_percent", baseline_value=0, actual_value=10 * direction,
        deviation=10 * direction,
        supporting_evidence=(AnomalyEvidence("price_return", "15m", 10 * direction,
                                             0, 8, at, "test"),),
        feature_timestamps=(at,), data_sufficiency="heuristic",
    )


def range_row(*, at=T0, player_id="506", delta=50_000):
    return PriceRangeChangeFeature(
        capture_id=uuid4(), event_index=0, player_id=player_id, player_name="Test",
        rating=90, position="ST", version="special", platform=None,
        observed_at=at, source_updated_on=date(2026, 10, 8),
        old_min=500_000, old_max=200_000, new_min=500_000 + delta, new_max=200_000,
        minimum_change=delta, maximum_change=0,
        minimum_change_percent=delta / 500_000 * 100, maximum_change_percent=0,
        direction="contracted", magnitude_coins=abs(delta), seconds_since_change=0,
        platform_status="not_available_in_source_contract",
    )


def test_calm_and_sustained_bullish_bearish_regimes():
    calm_points = history_fn(count=49)
    calm = classify_market_regime(features_for(calm_points), calm_points, as_of=T0)
    assert calm.current_state == "CALM"
    assert {item.state for item in calm.platforms} == {"CALM"}

    bull_points = ramp(0.25, 0.25)
    bull = classify_market_regime(features_for(bull_points), bull_points, as_of=T0)
    assert bull.current_state == "BULLISH"

    bear_points = ramp(-0.25, -0.25)
    bear = classify_market_regime(features_for(bear_points), bear_points, as_of=T0)
    assert bear.current_state == "BEARISH"


def test_platform_conflict_is_transition_without_averaging():
    points = ramp(0.0, 0.25)
    result = classify_market_regime(features_for(points), points, as_of=T0)
    assert result.current_state == "TRANSITION"
    assert [item.state for item in result.platforms] == ["CALM", "BULLISH"]


def test_missing_platform_cannot_be_counted_as_global_agreement():
    pc_only = tuple(item for item in ramp(0.25, 0.0) if item.platform == "pc")
    result = classify_market_regime(features_for(pc_only), pc_only, as_of=T0)
    assert result.platforms[0].state == "BULLISH"
    assert result.platforms[1].state == "INSUFFICIENT_HISTORY"
    assert result.current_state == "INSUFFICIENT_HISTORY"


def test_high_volatility_and_bullish_to_bearish_regime_change():
    volatile = []
    for index in range(49):
        at = T0 - timedelta(minutes=(48 - index) * 15)
        hour_bucket = index // 4
        value = 100.0 if hour_bucket % 2 == 0 else 103.0
        volatile.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                         MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    volatile_regime = classify_market_regime(features_for(volatile), tuple(volatile), as_of=T0)
    assert {item.state for item in volatile_regime.platforms} == {"HIGH_VOLATILITY"}

    turning = []
    for index in range(49):
        at = T0 - timedelta(minutes=(48 - index) * 15)
        value = 100.0 if index < 45 else {45: 100.0, 46: 95.0, 47: 90.0, 48: 85.0}[index]
        turning.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                        MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    turning_features = features_for(turning)
    regime = classify_market_regime(turning_features, tuple(turning), as_of=T0)
    assert regime.current_state == "BEARISH"
    assert regime.previous_state == "CALM"
    events = detect_market_events(turning_features, tuple(turning), (), (), as_of=T0)
    assert any(item.event_type == "MARKET_REGIME_CHANGE"
               and item.previous_regime == "CALM" and item.current_regime == "BEARISH"
               for item in events)

    fast_reversal = []
    for index in range(49):
        at = T0 - timedelta(minutes=(48 - index) * 15)
        value = 100 + (50 * index / 44) if index < 45 else {45: 110.0, 46: 100.0, 47: 95.0, 48: 90.0}[index]
        fast_reversal.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                              MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    reversal_features = features_for(fast_reversal)
    reversal = classify_market_regime(reversal_features, tuple(fast_reversal), as_of=T0)
    assert reversal.current_state == "BEARISH"
    assert reversal.previous_state == "BULLISH"


def test_sudden_shock_requires_and_uses_historical_baseline():
    points = []
    for index in range(31):
        at = T0 - timedelta(hours=30 - index)
        pc = 100.0 if index < 30 else 115.0
        ps = 100.0
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", pc, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", ps, 0, at)))
    features = compute_market_features(points, [], as_of=T0,
                                       expected_interval=timedelta(hours=3),
                                       stale_after=timedelta(hours=4))
    events = detect_market_events(features, tuple(points), (), (), as_of=T0)
    shock = next(item for item in events if item.event_type == "MARKET_SHOCK")
    assert shock.platform == "pc"
    assert shock.magnitude == pytest.approx(15)
    assert shock.data_sufficiency == "historical_baseline_6_plus"
    regime = classify_market_regime(features, tuple(points), as_of=T0, shocks=(shock,))
    assert regime.platforms[0].state == "SHOCK"

    short_history = points[-8:]
    short_features = compute_market_features(short_history, [], as_of=T0,
                                             expected_interval=timedelta(hours=3),
                                             stale_after=timedelta(hours=4))
    assert not any(item.event_type == "MARKET_SHOCK" for item in detect_market_events(
        short_features, tuple(short_history), (), (), as_of=T0
    ))


def test_missing_and_stale_history_are_explicit():
    empty = classify_market_regime(features_for(()), (), as_of=T0)
    assert empty.current_state == "INSUFFICIENT_HISTORY"

    old = history_fn(count=49)
    stale_as_of = T0 + timedelta(days=2)
    stale = classify_market_regime(features_for(old, stale_as_of), old, as_of=stale_as_of)
    assert {item.state for item in stale.platforms} == {"STALE_DATA"}

    sparse = history_fn(count=2, interval_minutes=180)
    insufficient = classify_market_regime(features_for(sparse), sparse, as_of=T0)
    assert insufficient.current_state == "INSUFFICIENT_HISTORY"


def test_invalid_market_capture_quality_suppresses_regime_and_market_move_events():
    points = ramp(0.25, 0.25)
    features = features_for(points)
    low_quality = replace(features, quality=replace(features.quality,
                                                     invalid_quality_capture_count=1))
    events = detect_market_events(low_quality, points, (), (), as_of=T0)
    assert not any(item.event_type in {"MARKET_WIDE_MOVE", "MARKET_SHOCK"} for item in events)
    regime = classify_market_regime(low_quality, points, as_of=T0)
    assert regime.current_state == "INSUFFICIENT_HISTORY"
    assert regime.data_quality == "low"


def test_market_wide_move_requires_pc_ps_alignment_and_is_deterministic():
    points = ramp(0.25, 0.25)
    features = features_for(points)
    first = detect_market_events(features, points, (), (), as_of=T0)
    second = detect_market_events(features, points, (), (), as_of=T0)
    event = next(item for item in first if item.event_type == "MARKET_WIDE_MOVE")
    assert event.platforms_involved == ("pc", "ps")
    assert event.direction == "bullish"
    assert first == second

    conflicting = ramp(0.25, -0.25)
    no_global_move = detect_market_events(features_for(conflicting), conflicting, (), (), as_of=T0)
    assert not any(item.event_type == "MARKET_WIDE_MOVE" for item in no_global_move)


def test_market_wide_move_trigger_is_inclusive_at_exact_five_percent():
    values = []
    for index in range(17):
        at = T0 - timedelta(hours=4) + timedelta(minutes=15 * index)
        value = 105.0 if index == 16 else 100.0
        values.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    points = tuple(values)
    result = detect_market_events(features_for(points), points, (), (), as_of=T0)
    assert any(item.event_type == "MARKET_WIDE_MOVE" for item in result)


@pytest.mark.parametrize(("target", "severity"), [(105.0, "low"), (108.0, "moderate"), (112.0, "high")])
def test_market_wide_move_severity_boundaries_are_inclusive(target, severity):
    points = []
    for index in range(13):
        at = T0 - timedelta(hours=3) + timedelta(minutes=15 * index)
        value = target if index == 12 else 100.0
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    result = detect_market_events(features_for(points), tuple(points), (), (), as_of=T0)
    wide = next(item for item in result if item.event_type == "MARKET_WIDE_MOVE")
    assert wide.magnitude == target - 100
    assert wide.severity == severity


def test_regime_exact_two_percent_calm_boundary_is_inclusive():
    points = []
    start = T0 - timedelta(hours=8)
    for index in range(33):
        at = start + timedelta(minutes=15 * index)
        # The measured 3h move is exactly 2%; prior 30m confirmation is also
        # within the calm bound. Hourly changes remain below the 1.5% cap.
        value = 100.0 if index <= 20 else 100.0 + (2.0 * (index - 20) / 12)
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    result = classify_market_regime(features_for(points), tuple(points), as_of=T0)
    assert {item.state for item in result.platforms} == {"CALM"}


def test_high_volatility_exact_two_point_five_percent_hourly_boundary_is_inclusive():
    points = []
    # Six hourly returns alternate +2.5% and -2.5%, with 15m plateaus so the
    # window anchors and 30m confirmation are observed rather than interpolated.
    levels = [100.0]
    for index in range(8):
        previous = levels[-1]
        levels.append(previous * (1.025 if index % 2 == 0 else 0.975))
    for index in range(33):
        hour = index // 4
        at = T0 - timedelta(hours=8) + timedelta(minutes=15 * index)
        value = levels[hour]
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    result = classify_market_regime(features_for(points), tuple(points), as_of=T0)
    assert {item.state for item in result.platforms} == {"HIGH_VOLATILITY"}


def test_calm_exact_one_point_five_percent_hourly_boundary_is_inclusive():
    points = []
    levels = [100.0]
    for index in range(8):
        levels.append(levels[-1] * (1.015 if index % 2 == 0 else 0.985))
    for index in range(33):
        hour = index // 4
        at = T0 - timedelta(hours=8) + timedelta(minutes=15 * index)
        value = levels[hour]
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", value, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", value, 0, at)))
    result = classify_market_regime(features_for(points), tuple(points), as_of=T0)
    assert {item.state for item in result.platforms} == {"CALM"}


def test_market_shock_exact_twelve_percent_floor_is_inclusive():
    points = []
    for index in range(31):
        at = T0 - timedelta(hours=30 - index)
        pc = 112.0 if index == 30 else 100.0
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", pc, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", 100.0, 0, at)))
    events = detect_market_events(features_for(points), tuple(points), (), (), as_of=T0)
    shock = next(item for item in events if item.event_type == "MARKET_SHOCK")
    assert shock.magnitude == pytest.approx(12.0)
    assert shock.severity == "high"


def test_shock_baseline_rejects_resolved_windows_that_overlap_current_window():
    offsets = (-10, -3 * 60 - 14, -3 * 60 - 12, -6 * 60 - 10,
               -9 * 60 - 10, -12 * 60 - 10, -15 * 60 - 10)
    points = [MarketIndexHistoryPoint(
        uuid4(), "pc", 100.0 + index, 0.0,
        T0 + timedelta(minutes=offset),
    ) for index, offset in enumerate(offsets)]
    points.sort(key=lambda item: item.observed_at)
    current = _return(points, T0, timedelta(hours=3))
    assert current is not None
    baseline = _historical_window_returns(
        points, T0, timedelta(hours=3), current_window_start=current[1]
    )
    assert baseline
    assert all(older[2] <= newer[1] for newer, older in zip(baseline, baseline[1:]))


def test_overflowing_market_return_is_rejected_instead_of_emitting_non_finite_event():
    points = []
    for index in range(13):
        at = T0 - timedelta(hours=3) + timedelta(minutes=15 * index)
        pc = 1e308 if index == 12 else 1e-308
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", pc, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", 100.0, 0, at)))
    events = detect_market_events(features_for(points), tuple(points), (), (), as_of=T0)
    assert not any(item.event_type == "MARKET_WIDE_MOVE" for item in events)
    assert all(item.magnitude is None or abs(item.magnitude) != float("inf") for item in events)


def test_anomaly_cluster_window_dedup_and_outside_window():
    close = tuple(anomaly(str(index), at=T0 - timedelta(minutes=15) + timedelta(seconds=225 * index))
                  for index in range(5))
    duplicate = close[0]
    duplicate_identity = replace(close[0], anomaly_id=uuid4())
    result = detect_anomaly_clusters((*close, duplicate, duplicate_identity), as_of=T0)
    assert len(result) == 1
    assert result[0].magnitude == 5
    assert len({item.source_id for item in result[0].supporting_evidence}) == 5

    spread = tuple(anomaly(str(index), at=T0 - timedelta(minutes=20) + timedelta(minutes=5 * index))
                   for index in range(5))
    assert not detect_anomaly_clusters(spread, as_of=T0)

    future_source = anomaly("future", at=T0 + timedelta(seconds=1))
    assert not detect_anomaly_clusters((future_source,), as_of=T0)


def test_conflicting_duplicate_market_timestamps_are_excluded_order_independently():
    conflicted = [*history_fn(count=49)]
    at = T0
    conflict = MarketIndexHistoryPoint(uuid4(), "pc", 999.0, 0.0, at)
    with_conflict_a = detect_market_events(features_for(conflicted), tuple([*conflicted, conflict]), (), (), as_of=T0)
    with_conflict_b = detect_market_events(features_for(conflicted), tuple([conflict, *conflicted]), (), (), as_of=T0)
    assert with_conflict_a == with_conflict_b


def test_price_range_event_cluster_has_unknown_platform_and_three_hour_limit():
    rows = tuple(range_row(at=T0 - timedelta(minutes=30) + timedelta(minutes=15 * i),
                           player_id=str(i)) for i in range(3))
    events = detect_price_range_events((*rows, rows[0]), as_of=T0)
    assert len(events) == 1
    assert events[0].event_type == "PRICE_RANGE_EVENT"
    assert events[0].platform is None
    assert events[0].direction == "neutral"

    too_old = detect_price_range_events((range_row(at=T0 - timedelta(hours=3, seconds=1)),), as_of=T0)
    assert not too_old
    exact_limit = detect_price_range_events((range_row(at=T0 - timedelta(hours=3)),), as_of=T0)
    assert len(exact_limit) == 1


def test_price_range_uses_25_percent_or_50000_coin_trigger():
    percent_only = replace(range_row(delta=25_000), minimum_change_percent=25.0,
                           new_min=525_000)
    assert len(detect_price_range_events((percent_only,), as_of=T0)) == 1
    below_both = replace(percent_only, minimum_change_percent=24.9999)
    assert not detect_price_range_events((below_both,), as_of=T0)


def test_as_of_excludes_future_shock_and_anomaly_without_mutating_result():
    points = ramp(0.02, 0.02)
    as_of = T0
    features = features_for(points, as_of)
    baseline = detect_market_events(features, points, (), (), as_of=as_of)
    future = tuple((*points, MarketIndexHistoryPoint(uuid4(), "pc", 1_000_000, 99,
                                                       as_of + timedelta(minutes=1))))
    with_future = detect_market_events(features, future,
                                       (anomaly("future", at=as_of + timedelta(minutes=1)),),
                                       (), as_of=as_of)
    assert baseline == with_future
    assert all(timestamp <= as_of for event in with_future for timestamp in event.source_timestamps)


def test_possible_external_event_reports_unknown_cause_and_requires_confirmation():
    points = []
    for index in range(31):
        at = T0 - timedelta(hours=30 - index)
        pc = 100.0 if index < 30 else 115.0
        points.extend((MarketIndexHistoryPoint(uuid4(), "pc", pc, 0, at),
                       MarketIndexHistoryPoint(uuid4(), "ps", 100.0, 0, at)))
    features = compute_market_features(points, [], as_of=T0,
                                       expected_interval=timedelta(hours=3),
                                       stale_after=timedelta(hours=4))
    cluster_rows = tuple(anomaly(str(index), at=T0) for index in range(5))
    events = detect_market_events(features, tuple(points), cluster_rows, (), as_of=T0)
    external = next(item for item in events if item.event_type == "POSSIBLE_EXTERNAL_EVENT")
    assert external.cause_unknown is True
    assert external.external_confirmation_required is True
    assert external.data_sufficiency == "internal_shock_plus_anomaly_cluster"
    weak_events = detect_market_events(features, tuple(points), cluster_rows[:1], (), as_of=T0)
    assert not any(item.event_type == "POSSIBLE_EXTERNAL_EVENT" for item in weak_events)


def test_timestamps_must_be_aware():
    with pytest.raises(ValueError, match="as_of must be timezone-aware"):
        detect_market_events(features_for(()), (), (), (), as_of=datetime(2026, 10, 8))
