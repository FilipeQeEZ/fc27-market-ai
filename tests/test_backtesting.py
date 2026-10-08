from dataclasses import replace
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.backtesting.engine import (
    chronological_split,
    simulate_outcome,
    summarize_outcomes,
    threshold_sample,
)
from app.backtesting.models import (
    BacktestConfiguration,
    BacktestOutcome,
    BacktestSignal,
    ThresholdSet,
)
from app.features.market import MarketIndexHistoryPoint, PriceHistoryPoint
from app.features.signals import TradingSignal


T0 = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)


def _signal(at=T0):
    return TradingSignal(
        uuid4(), "UNDERVALUED_DIP", "card-1", "pc", "BUY", 80, 70, "MEDIUM",
        1_000, 1_100, "up", None, "SHORT", ("test entry",), ("test invalidation",),
        (), at, at, "available", "synthetic signal",
    )


def _price(at, value, *, player="card-1", platform="pc"):
    return PriceHistoryPoint(player, platform, value, at, uuid4(), "test")


def _market(at, value, platform="pc"):
    return MarketIndexHistoryPoint(uuid4(), platform, value, 0, at)


def _config(horizon=5, **kwargs):
    values = {"horizons_minutes": (horizon,), "exit_tolerance_seconds": 0,
              "market_match_tolerance_seconds": 3600}
    values.update(kwargs)
    return BacktestConfiguration(**values)


def test_tax_and_exact_horizon_boundary_include_boundary_price():
    signal = _signal()
    result = simulate_outcome(signal, (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 1_100),
                                       _price(T0 + timedelta(minutes=5, seconds=1), 5_000)),
                              (_market(T0, 100), _market(T0 + timedelta(minutes=5), 105)),
                              5, _config())
    assert result.status == "complete"
    assert result.entry_price == 1_000
    assert result.exit_price == result.future_price == 1_100
    assert result.gross_return_pct == pytest.approx(10)
    assert result.tax_cost == 55
    assert result.net_return_pct == pytest.approx(4.5)
    assert result.market_return_pct == pytest.approx(5)
    assert result.excess_vs_market_pct == pytest.approx(-0.5)
    assert result.hold_baseline_return_pct == pytest.approx(4.5)


def test_positive_negative_and_flat_outcomes_and_tax_losses():
    signal = _signal()
    config = _config()
    positive = simulate_outcome(signal, (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 1_100)), (), 5, config)
    negative = simulate_outcome(signal, (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 900)), (), 5, config)
    flat = simulate_outcome(signal, (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 1_000)), (), 5, config)
    assert positive.net_return_pct == pytest.approx(4.5)
    assert negative.gross_return_pct == pytest.approx(-10)
    assert negative.net_return_pct == pytest.approx(-14.5)
    assert flat.gross_return_pct == 0
    assert flat.net_return_pct == pytest.approx(-5)


def test_slippage_is_adverse_at_entry_and_exit():
    signal = _signal()
    result = simulate_outcome(
        signal, (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 1_100)), (), 5,
        _config(slippage_rate=0.01),
    )
    assert result.entry_price == 1_010
    assert result.exit_price == 1_089
    assert result.tax_cost == 54
    assert result.net_return_pct == pytest.approx(((1_089 - 54) / 1_010 - 1) * 100)


def test_execution_delay_uses_first_observed_quote_after_delay():
    signal = _signal()
    prices = (
        _price(T0, 1_000),
        _price(T0 + timedelta(seconds=30), 1_050),
        _price(T0 + timedelta(minutes=1), 1_100),
        _price(T0 + timedelta(minutes=6), 1_200),
    )
    result = simulate_outcome(
        signal, prices, (), 5,
        _config(execution_delay_seconds=60, entry_wait_tolerance_seconds=60),
    )
    assert result.status == "complete"
    assert result.entry_observed_at == T0 + timedelta(minutes=1)
    assert result.raw_entry_price == 1_100
    assert result.raw_exit_price == 1_200
    assert result.entry_delay_seconds == 60


def test_entry_wait_is_bounded_from_signal_time_and_never_uses_later_quote():
    signal = _signal()
    boundary = simulate_outcome(
        signal, (_price(T0 + timedelta(minutes=30), 1_100),), (), 5,
        _config(entry_wait_tolerance_seconds=1800),
    )
    after_boundary = simulate_outcome(
        signal, (_price(T0 + timedelta(minutes=30, seconds=1), 900),), (), 5,
        _config(entry_wait_tolerance_seconds=1800),
    )
    impossible_delay = simulate_outcome(
        signal, (_price(T0 + timedelta(hours=1), 500),), (), 5,
        _config(execution_delay_seconds=3600, entry_wait_tolerance_seconds=1800),
    )
    assert boundary.status == "insufficient_future_data"
    assert boundary.entry_observed_at == T0 + timedelta(minutes=30)
    assert boundary.entry_delay_seconds == 1800
    assert after_boundary.status == "no_entry_data"
    assert after_boundary.entry_price is None
    assert impossible_delay.status == "no_entry_data"
    assert impossible_delay.reason is not None


def test_missing_entry_future_and_stale_horizon_are_explicit():
    signal = _signal()
    no_entry = simulate_outcome(signal, (_price(T0 - timedelta(seconds=1), 1_000),), (), 5, _config())
    no_future = simulate_outcome(signal, (_price(T0, 1_000),), (), 5, _config())
    partial = simulate_outcome(
        signal, (_price(T0, 1_000), _price(T0 + timedelta(minutes=3), 1_050)), (), 5,
        _config(exit_tolerance_seconds=60),
    )
    assert no_entry.status == "no_entry_data" and no_entry.net_return_pct is None
    assert no_future.status == "insufficient_future_data" and no_future.future_price is None
    assert partial.status == "partial" and partial.future_price == 1_050


def test_mfe_mae_and_times_use_the_observed_path():
    signal = _signal()
    result = simulate_outcome(signal, (
        _price(T0, 1_000),
        _price(T0 + timedelta(minutes=2), 1_200),
        _price(T0 + timedelta(minutes=5), 900),
    ), (), 5, _config())
    assert result.max_favorable_excursion_pct == pytest.approx(20)
    assert result.max_adverse_excursion_pct == pytest.approx(-10)
    assert result.time_to_peak_seconds == 120
    assert result.time_to_drawdown_seconds == 300


def test_empty_and_tiny_samples_are_explicit_not_profitable_claims():
    empty = summarize_outcomes((), minimum_sample_size=30)
    one = simulate_outcome(_signal(), (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 1_100)), (), 5, _config())
    tiny = summarize_outcomes((one,), minimum_sample_size=30)
    assert empty.status == "insufficient_history" and empty.sample_size == 0
    assert tiny.status == "insufficient_sample" and tiny.sample_size == 1
    assert tiny.mean_net_return_pct == pytest.approx(4.5)
    incomplete = replace(one, status="partial", net_return_pct=100.0)
    mixed = summarize_outcomes((one, incomplete), minimum_sample_size=2)
    assert mixed.sample_size == 1
    assert mixed.incomplete_sample_size == 1
    assert mixed.win_rate_pct == pytest.approx(100)
    assert mixed.mean_net_return_pct == pytest.approx(4.5)


def _bt_signal(at, score):
    signal = replace(_signal(at), signal_id=uuid4(), score=score)
    outcome = BacktestOutcome(5, "complete", at, 1_000, 1_000,
                              at + timedelta(minutes=5), 1_050, 1_050, 1_050,
                              5, 53, -0.3, 5, 0, 300, 0, None, None, 5)
    return BacktestSignal(signal, (outcome,), "CALM", ("PRICE_MOVE_ANOMALY",))


def test_chronological_split_keeps_time_order_and_threshold_sets_filter_only():
    records = tuple(_bt_signal(T0 + timedelta(days=day), score)
                    for day, score in enumerate((40, 60, 80, 90, 95)))
    split = chronological_split(records, 0.6)
    assert split.split_at == T0 + timedelta(days=3)
    assert [item.signal.generated_at for item in split.development] == [
        T0, T0 + timedelta(days=1), T0 + timedelta(days=2)
    ]
    assert [item.signal.generated_at for item in split.out_of_sample] == [
        T0 + timedelta(days=3), T0 + timedelta(days=4)
    ]
    filtered = threshold_sample(records, ThresholdSet("candidate", 80, 60))
    assert [item.signal.score for item in filtered] == [80, 90, 95]


def test_chronological_split_purges_development_labels_that_reach_test_period():
    records = tuple(_bt_signal(T0 + timedelta(days=day), 80) for day in range(5))
    split = chronological_split(records, 0.6, embargo=timedelta(days=1))
    assert split.split_at == T0 + timedelta(days=3)
    assert [item.signal.generated_at for item in split.development] == [
        T0, T0 + timedelta(days=1)
    ]
    assert [item.signal.generated_at for item in split.out_of_sample] == [
        T0 + timedelta(days=3), T0 + timedelta(days=4)
    ]
    assert split.purged_count == 1


def test_overlapping_same_card_signals_are_reported_not_deduplicated():
    from app.services.backtesting import _add_overlap_counts

    first = _bt_signal(T0, 80)
    second = replace(_bt_signal(T0 + timedelta(minutes=4), 82),
                     signal=replace(_bt_signal(T0 + timedelta(minutes=4), 82).signal,
                                    signal_type="MOMENTUM_ENTRY"))
    unrelated = replace(_bt_signal(T0 + timedelta(minutes=1), 90),
                        signal=replace(_bt_signal(T0 + timedelta(minutes=1), 90).signal,
                                       player_id="card-2"))
    results = _add_overlap_counts([first, second, unrelated], 5)
    assert len(results) == 3
    assert results[0].overlapping_signal_count == 1
    assert results[1].overlapping_signal_count == 1
    assert results[2].overlapping_signal_count == 0


def test_overlap_window_includes_execution_wait_after_signal():
    from app.services.backtesting import _add_overlap_counts

    first = _bt_signal(T0, 80)
    second = _bt_signal(T0 + timedelta(minutes=20), 81)
    results = _add_overlap_counts([first, second], 5 + 30)
    assert results[0].overlapping_signal_count == 1
    assert results[1].overlapping_signal_count == 1


def test_aware_datetimes_are_required_and_repeated_outcomes_are_deterministic():
    signal = _signal()
    prices = (_price(T0, 1_000), _price(T0 + timedelta(minutes=5), 1_050))
    first = simulate_outcome(signal, prices, (), 5, _config())
    second = simulate_outcome(signal, prices, (), 5, _config())
    assert first == second
    naive = replace(prices[0], observed_at=T0.replace(tzinfo=None))
    with pytest.raises(ValueError, match="timezone-aware"):
        simulate_outcome(signal, (naive, prices[1]), (), 5, _config())


def test_backtest_api_schema_exposes_configuration_and_actual_entry_delay():
    from app.schemas.backtesting import BacktestConfigurationResponse, BacktestOutcomeResponse

    config = _config(execution_delay_seconds=30)
    config_payload = BacktestConfigurationResponse.model_validate(asdict(config))
    result = simulate_outcome(
        _signal(), (_price(T0 + timedelta(seconds=30), 1_000),
                    _price(T0 + timedelta(minutes=5, seconds=30), 1_050)), (), 5, config,
    )
    outcome_payload = BacktestOutcomeResponse.model_validate(asdict(result))
    assert config_payload.transaction_tax_rate == 0.05
    assert config_payload.execution_delay_seconds == 30
    assert outcome_payload.entry_delay_seconds == 30
