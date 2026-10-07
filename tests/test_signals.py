from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.features.anomalies import AnomalyEvidence, MarketAnomaly, detect_player_anomalies
from app.features.events import (
    EventEvidence,
    MarketEvent,
    MarketRegimeAnalysis,
    RegimePlatform,
    classify_market_regime,
    detect_market_events,
)
from app.features.market import (
    MarketIndexHistoryPoint,
    PriceHistoryPoint,
    PriceRangeChangeFeature,
    compute_market_features,
    compute_player_features,
)
from app.features.signals import (
    _action,
    _confidence,
    _score,
    generate_market_signals,
    generate_player_signals,
)


T0 = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)


def _player(prices, *, latest_offset=timedelta(0)):
    return tuple(PriceHistoryPoint(
        "card-506", "pc", value,
        T0 - timedelta(minutes=15 * (len(prices) - index - 1)) + latest_offset,
        uuid4(), "signal-test", quality_valid=True,
    ) for index, value in enumerate(prices))


def _market(mode="calm"):
    points = []
    for index in range(33):
        at = T0 - timedelta(hours=8) + timedelta(minutes=15 * index)
        if mode == "bullish":
            value = 100 + 0.5 * index
        elif mode == "bearish":
            value = 116 - 0.5 * index
        else:
            value = 100.0
        for platform in ("pc", "ps"):
            points.append(MarketIndexHistoryPoint(uuid4(), platform, value, 0, at))
    return tuple(points)


def _range(at=T0):
    return PriceRangeChangeFeature(
        capture_id=uuid4(), event_index=0, player_id="card-506", player_name="Card",
        rating=90, position="ST", version="special", platform=None,
        observed_at=at, source_updated_on=date(2026, 10, 8), old_min=100_000,
        old_max=500_000, new_min=130_000, new_max=500_000,
        minimum_change=30_000, maximum_change=0,
        minimum_change_percent=30.0, maximum_change_percent=0.0,
        direction="expanded", magnitude_coins=30_000,
        seconds_since_change=int((T0 - at).total_seconds()),
        platform_status="not_available_in_source_contract",
    )


def _context(prices, *, mode="calm", ranges=(), latest_offset=timedelta(0)):
    rows = _player(prices, latest_offset=latest_offset)
    market_rows = _market(mode)
    player = compute_player_features("card-506", "pc", rows, [], as_of=T0)
    market = compute_market_features(market_rows, [], as_of=T0)
    anomalies = detect_player_anomalies(player, market=market, price_ranges=tuple(ranges)).anomalies
    market_anomalies = ()
    events = detect_market_events(market, market_rows, (*market_anomalies, *anomalies),
                                  tuple(ranges), as_of=T0)
    shocks = tuple(item for item in events if item.event_type == "MARKET_SHOCK")
    regime = classify_market_regime(market, market_rows, as_of=T0, shocks=shocks)
    return rows, market_rows, player, market, anomalies, events, regime


def _signal(result, kind):
    return next(item for item in result.signals if item.signal_type == kind)


def test_strong_undervalued_dip_requires_level_move_and_market_relative_evidence():
    context = _context([130_000] * 12 + [90_000])
    rows, market_rows, player, market, anomalies, events, regime = context
    result = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    signal = _signal(result, "UNDERVALUED_DIP")
    assert signal.action == "BUY"
    assert signal.expected_direction == "up"
    assert signal.reference_price == 130_000
    assert signal.expected_move_percent is None
    assert signal.entry_conditions and signal.invalidation_conditions
    assert {item.anomaly_type for item in anomalies} >= {
        "PRICE_MOVE_ANOMALY", "PRICE_LEVEL_ANOMALY", "RELATIVE_MARKET_ANOMALY"
    }


def test_ordinary_dip_and_missing_benchmark_do_not_generate_undervalued_signal():
    rows, market_rows, player, market, anomalies, events, regime = _context([130_000] * 12 + [115_000])
    result = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    assert not any(item.signal_type == "UNDERVALUED_DIP" for item in result.signals)

    empty_market = compute_market_features((), [], as_of=T0)
    player_rows = _player([130_000] * 12 + [90_000])
    player_features = compute_player_features("card-506", "pc", player_rows, [], as_of=T0)
    player_anomalies = detect_player_anomalies(player_features, market=empty_market).anomalies
    no_benchmark = generate_player_signals(
        player_features, player_anomalies, empty_market,
        classify_market_regime(empty_market, (), as_of=T0), (), (), player_rows, as_of=T0,
    )
    assert not any(item.signal_type == "UNDERVALUED_DIP" for item in no_benchmark.signals)

    broad_decline = _context([130_000] * 12 + [90_000], mode="bearish")
    without_relative = tuple(item for item in broad_decline[4]
                             if item.anomaly_type != "RELATIVE_MARKET_ANOMALY")
    explained_by_market = generate_player_signals(
        broad_decline[2], without_relative, broad_decline[3], broad_decline[6],
        broad_decline[5], (), broad_decline[0], as_of=T0,
    )
    assert not any(item.signal_type == "UNDERVALUED_DIP" for item in explained_by_market.signals)


def test_strong_momentum_requires_market_support_and_noise_does_not_trigger():
    rows, market_rows, player, market, anomalies, events, regime = _context([100_000] * 11 + [110_000, 130_000], mode="bullish")
    result = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    signal = _signal(result, "MOMENTUM_ENTRY")
    assert signal.action == "BUY"
    assert signal.risk == "LOW"
    assert signal.reference_price == 110_000
    assert signal.time_horizon == "VERY_SHORT"

    noisy = _context([100_000] * 12 + [103_000], mode="bullish")
    noisy_result = generate_player_signals(noisy[2], noisy[4], noisy[3], noisy[6], noisy[5], (), noisy[0], as_of=T0)
    assert not any(item.signal_type == "MOMENTUM_ENTRY" for item in noisy_result.signals)
    single_spike = _context([100_000] * 12 + [130_000], mode="bullish")
    spike_result = generate_player_signals(single_spike[2], single_spike[4], single_spike[3],
                                           single_spike[6], single_spike[5], (), single_spike[0], as_of=T0)
    assert not any(item.signal_type == "MOMENTUM_ENTRY" and item.action == "BUY"
                   for item in spike_result.signals)


def _event(kind, platform, direction, *, magnitude=10, severity="high", at=T0):
    evidence = (EventEvidence("test_metric", platform, magnitude, at, "test", "synthetic"),)
    return MarketEvent(uuid4(), kind, platform, (platform,) if platform else (), at, at, T0,
                       direction, magnitude, "percent", severity, 80, "high", None, None,
                       "test_evidence", evidence, (at,))


def _regime(current="BEARISH", previous="BEARISH", as_of=T0):
    platforms = tuple(RegimePlatform(platform, current, previous, None, 75, "high", ())
                      for platform in ("pc", "ps"))
    return MarketRegimeAnalysis(as_of, current, previous, None, 75, "high", "available", platforms, ())


def test_market_panic_requires_broad_bearish_evidence_and_five_card_cluster():
    shock = _event("MARKET_SHOCK", "pc", "bearish", magnitude=18)
    cluster = _event("ANOMALY_CLUSTER", "pc", "bearish", magnitude=5, severity="moderate",
                     at=T0 - timedelta(minutes=10))
    result = generate_market_signals((shock, cluster), _regime(), as_of=T0)
    panic = _signal(result, "MARKET_PANIC")
    assert panic.action == "WATCH"
    assert panic.player_id is None and panic.platform == "pc"
    assert "does not predict a rebound" in panic.reason
    assert not generate_market_signals((shock,), _regime(), as_of=T0).signals
    future_pair = (
        _event("MARKET_SHOCK", "pc", "bearish", magnitude=18, at=T0 + timedelta(seconds=1)),
        _event("ANOMALY_CLUSTER", "pc", "bearish", magnitude=5,
               at=T0 + timedelta(seconds=2)),
    )
    assert not generate_market_signals(future_pair, _regime(), as_of=T0).signals


def test_market_panic_keeps_platform_scope_when_pc_and_ps_disagree():
    shock = _event("MARKET_SHOCK", "pc", "bearish", magnitude=18)
    cluster = _event("ANOMALY_CLUSTER", "pc", "bearish", magnitude=5, severity="moderate",
                     at=T0 - timedelta(minutes=10))
    conflicted = _regime()
    conflicted = replace(conflicted, current_state="TRANSITION", platforms=(
        conflicted.platforms[0],
        replace(conflicted.platforms[1], state="BULLISH", previous_state="CALM"),
    ))
    result = generate_market_signals((shock, cluster), conflicted, as_of=T0)
    assert len(result.signals) == 1
    assert result.signals[0].platform == "pc"
    assert result.signals[0].player_id is None
    aligned = generate_market_signals((shock, cluster), _regime(), as_of=T0).signals[0]
    assert result.signals[0].risk == "HIGH"
    assert result.signals[0].score < aligned.score
    assert result.signals[0].confidence < aligned.confidence


def test_truncated_coverage_is_visible_on_market_signal_and_increases_risk():
    shock = _event("MARKET_SHOCK", "pc", "bearish", magnitude=18)
    cluster = _event("ANOMALY_CLUSTER", "pc", "bearish", magnitude=5, severity="moderate",
                     at=T0 - timedelta(minutes=10))
    result = generate_market_signals((shock, cluster), _regime(), as_of=T0,
                                     input_coverage="truncated",
                                     truncated_sources=("player_snapshot_history_limit_20000_per_24h",))
    signal = _signal(result, "MARKET_PANIC")
    assert result.status == "partial"
    assert signal.data_status == "partial"
    assert signal.risk == "HIGH"


def test_range_change_opportunity_keeps_platform_unknown_and_watch_only():
    ranges = (_range(),)
    rows, market_rows, player, market, anomalies, events, regime = _context(
        [100_000] * 12 + [130_000], ranges=ranges
    )
    result = generate_player_signals(player, anomalies, market, regime, events, ranges, rows, as_of=T0)
    signal = _signal(result, "RANGE_CHANGE_OPPORTUNITY")
    assert signal.platform is None
    assert signal.risk == "UNKNOWN"
    assert signal.action == "WATCH"
    assert any(item.metric == "range_platform" and item.platform is None for item in signal.evidence)

    flat = _context([100_000] * 13, ranges=ranges)
    range_only = generate_player_signals(flat[2], flat[4], flat[3], flat[6], flat[5], ranges,
                                         flat[0], as_of=T0)
    assert not any(item.signal_type == "RANGE_CHANGE_OPPORTUNITY" for item in range_only.signals)


def test_market_recovery_requires_prior_bearish_regime_and_positive_card_behavior():
    rows, market_rows, player, market, anomalies, events, _ = _context([100_000] * 11 + [110_000, 130_000], mode="bullish")
    recovery_regime = _regime(current="BULLISH", previous="BEARISH")
    result = generate_player_signals(player, anomalies, market, recovery_regime, events, (), rows, as_of=T0)
    signal = _signal(result, "MARKET_RECOVERY")
    assert signal.action == "BUY"
    assert signal.expected_direction == "up"

    no_prior_bear = generate_player_signals(player, anomalies, market, _regime("BULLISH", "BULLISH"),
                                            events, (), rows, as_of=T0)
    assert not any(item.signal_type == "MARKET_RECOVERY" for item in no_prior_bear.signals)

    flat = _context([100_000] * 13, mode="bullish")
    transition_only = generate_player_signals(
        flat[2], flat[4], flat[3], _regime("BULLISH", "BEARISH"), flat[5], (), flat[0], as_of=T0
    )
    assert not any(item.signal_type == "MARKET_RECOVERY" for item in transition_only.signals)


def test_relative_strength_is_watch_and_does_not_claim_forward_return():
    rows, market_rows, player, market, anomalies, events, regime = _context([100_000] * 12 + [130_000], mode="calm")
    result = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    signal = _signal(result, "RELATIVE_STRENGTH")
    assert signal.action == "WATCH"
    assert signal.expected_direction == "unknown"
    assert signal.expected_move_percent is None
    conflicted = replace(regime, current_state="TRANSITION", platforms=(
        replace(regime.platforms[0], state="CALM"),
        replace(regime.platforms[1], state="BEARISH"),
    ))
    opposed = _signal(generate_player_signals(player, anomalies, market, conflicted, events, (), rows,
                                              as_of=T0), "RELATIVE_STRENGTH")
    assert opposed.score < signal.score
    assert opposed.confidence < signal.confidence
    assert opposed.risk == "HIGH"


def test_contradictory_market_context_produces_avoid_not_buy():
    rows, market_rows, player, market, anomalies, events, _ = _context([100_000] * 11 + [110_000, 130_000], mode="bearish")
    bearish = _regime(current="BEARISH", previous="BEARISH")
    result = generate_player_signals(player, anomalies, market, bearish, events, (), rows, as_of=T0)
    signal = _signal(result, "MOMENTUM_ENTRY")
    assert signal.action == "AVOID"
    assert signal.risk == "HIGH"

    conflicted = replace(bearish, current_state="TRANSITION", platforms=(
        replace(bearish.platforms[0], state="BULLISH"),
        replace(bearish.platforms[1], state="BEARISH"),
    ))
    conflict_result = generate_player_signals(player, anomalies, market, conflicted,
                                              events, (), rows, as_of=T0)
    assert _signal(conflict_result, "MOMENTUM_ENTRY").action == "AVOID"


def test_stale_and_insufficient_history_have_explicit_statuses():
    old_rows = _player([100_000] * 6, latest_offset=-timedelta(minutes=31))
    stale = compute_player_features("card-506", "pc", old_rows, [], as_of=T0)
    market_rows = _market()
    market = compute_market_features(market_rows, [], as_of=T0)
    regime = classify_market_regime(market, market_rows, as_of=T0)
    stale_result = generate_player_signals(stale, (), market, regime, (), (), old_rows, as_of=T0)
    assert stale_result.status == "stale_data"
    assert all(check.status == "stale_data" for check in stale_result.checks)

    one_row = _player([100_000])
    insufficient = compute_player_features("card-506", "pc", one_row, [], as_of=T0)
    result = generate_player_signals(insufficient, (), market, regime, (), (), one_row, as_of=T0)
    assert result.status == "insufficient_history"


def test_future_data_is_excluded_and_repeat_calls_are_deterministic():
    context = _context([130_000] * 12 + [90_000])
    rows, _, player, market, anomalies, events, regime = context
    baseline = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    future_row = replace(rows[-1], price=1_000_000, observed_at=T0 + timedelta(seconds=1))
    future_anomaly = replace(anomalies[0], detected_at=T0 + timedelta(seconds=1),
                             supporting_evidence=tuple(replace(item, observed_at=T0 + timedelta(seconds=1))
                                                       for item in anomalies[0].supporting_evidence),
                             feature_timestamps=(T0 + timedelta(seconds=1),))
    future_shock = _event("MARKET_SHOCK", "pc", "bearish", magnitude=30, at=T0 + timedelta(seconds=1))
    augmented = generate_player_signals(player, (*anomalies, future_anomaly), market, regime,
                                        (*events, future_shock), (), (*rows, future_row), as_of=T0)
    repeated = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    assert augmented == baseline == repeated
    assert len({item.signal_id for item in baseline.signals}) == len(baseline.signals)
    assert len({item.signal_type for item in baseline.signals}) == len(baseline.signals)
    assert list(baseline.signals) == sorted(baseline.signals,
        key=lambda item: (-item.score, item.signal_type, item.platform or "", str(item.signal_id)))
    assert all(stamp <= T0 for signal in baseline.signals for stamp in [
        signal.generated_at, *(item.observed_at for item in signal.evidence)
    ])


def test_score_components_and_action_thresholds_are_bounded_and_deterministic():
    assert _score() == 25
    assert _action(25, 100, "LOW", eligible_to_buy=False) == "AVOID"
    # Movement and level share a price series, so their points are maxed, not summed.
    assert _score(movement_ratio=3, level_ratio=3) == 55
    qualifying_score = _score(movement_ratio=1 + (25 / 15), context=25, confirmation=20)
    contradicted_score = _score(movement_ratio=1 + (25 / 15), context=25, confirmation=20,
                               contradiction=20)
    assert qualifying_score == 95
    assert contradicted_score == 75
    assert _score(movement_ratio=3, level_ratio=3, context=25, confirmation=20,
                  quality_penalty=25) == 75
    assert _action(75, 60, "MEDIUM", eligible_to_buy=True) == "BUY"
    assert _action(74.999, 60, "MEDIUM", eligible_to_buy=True) == "WATCH"
    assert _action(74, 90, "LOW", eligible_to_buy=True) == "WATCH"
    assert _action(90, 59, "LOW", eligible_to_buy=True) == "WATCH"
    assert _action(100, 100, "LOW", eligible_to_buy=True, contradiction=True) == "AVOID"
    assert _score(movement_ratio=100, level_ratio=100, context=100, confirmation=100) == 100


def test_single_price_anomaly_and_high_risk_cannot_emit_buy():
    rows, _, player, market, anomalies, events, regime = _context(
        [100_000] * 11 + [110_000, 130_000], mode="bullish"
    )
    move_only = tuple(item for item in anomalies if item.anomaly_type == "PRICE_MOVE_ANOMALY")[:1]
    level_only = tuple(item for item in anomalies if item.anomaly_type == "PRICE_LEVEL_ANOMALY")[:1]
    for evidence in (move_only, level_only, anomalies[:1]):
        result = generate_player_signals(player, evidence, market, regime, events, (), rows, as_of=T0)
        assert all(item.action != "BUY" for item in result.signals)
        assert not any(item.signal_type == "MOMENTUM_ENTRY" and item.action == "BUY"
                       for item in result.signals)

    noisy_quality = replace(player.quality, parser_error_capture_count=1)
    poor = replace(player, quality=noisy_quality)
    poor_result = generate_player_signals(poor, anomalies, market, regime, events, (), rows, as_of=T0)
    momentum = _signal(poor_result, "MOMENTUM_ENTRY")
    assert momentum.risk == "HIGH"
    assert momentum.action != "BUY"
    assert _action(90, 80, "HIGH", eligible_to_buy=True) == "WATCH"


def test_shallow_history_and_conflicting_context_reduce_confidence_and_buyability():
    shallow = _context([100_000] * 6, mode="bullish")[2]
    assert _confidence(shallow, independent=2) < 60

    rows, _, player, market, anomalies, events, bullish = _context(
        [100_000] * 11 + [110_000, 130_000], mode="bullish"
    )
    clean = _signal(generate_player_signals(player, anomalies, market, bullish, events, (), rows,
                                            as_of=T0), "MOMENTUM_ENTRY")
    conflict = replace(bullish, current_state="TRANSITION", platforms=(
        replace(bullish.platforms[0], state="BULLISH"),
        replace(bullish.platforms[1], state="BEARISH"),
    ))
    opposed = _signal(generate_player_signals(player, anomalies, market, conflict, events, (), rows,
                                              as_of=T0), "MOMENTUM_ENTRY")
    assert opposed.action == "AVOID"
    assert opposed.score < clean.score
    assert opposed.confidence < clean.confidence
    assert opposed.risk == "HIGH"

    context = _context([100_000] * 11 + [110_000, 130_000], mode="bullish")
    rows, _, player, market, anomalies, events, regime = context
    first = generate_player_signals(player, anomalies, market, regime, events, (), rows, as_of=T0)
    changed_anomalies = tuple(replace(item, anomaly_score=100 - item.anomaly_score) for item in anomalies)
    second = generate_player_signals(player, changed_anomalies, market, regime, events, (), rows, as_of=T0)
    assert first.signals == second.signals
    assert all(item.action != "SELL" for item in first.signals)
    assert {item.signal_type for item in first.signals} <= {
        "UNDERVALUED_DIP", "MOMENTUM_ENTRY", "MARKET_PANIC",
        "RANGE_CHANGE_OPPORTUNITY", "MARKET_RECOVERY", "RELATIVE_STRENGTH",
    }
