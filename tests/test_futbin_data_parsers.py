from datetime import date, datetime, timezone
import re
from typing import get_type_hints
from pathlib import Path

import pytest

from app.models.market_data import (
    ConsumableSnapshot,
    HistoricalPricePoint,
    ManagerPriceSnapshot,
    MarketIndexSnapshot,
    MarketPlayerSnapshot,
    PlayerPageSnapshot,
    PriceRangeEvent,
    SalesObservation,
)
from app.parsers._futbin_values import FutbinHtmlParseError, parse_coin_value, parse_graph_timestamp, parse_relative_age
from app.parsers.futbin_consumables import parse_consumables
from app.parsers.futbin_manager_prices import parse_manager_prices
from app.parsers.futbin_market_index import parse_market_index
from app.parsers.futbin_market_player_list import parse_market_player_list
from app.parsers.futbin_price_ranges import parse_price_ranges
from app.providers.market_sources import (
    ConsumableProvider,
    ManagerPriceProvider,
    MarketIndexProvider,
    MarketPlayerListProvider,
    PlayerPageProvider,
    PriceRangeProvider,
    SalesHistoryProvider,
)


FIXTURES = Path(__file__).parents[1] / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_market_player_list_extracts_pc_and_ps_columns_and_secondary_table() -> None:
    snapshots = parse_market_player_list(
        _fixture("market_player_list.html"),
        observed_at=datetime(2026, 10, 7, tzinfo=timezone.utc),
    ).records
    by_key = {(item.player_id, item.platform): item for item in snapshots}

    assert len(snapshots) == 116
    assert len(by_key) == len(snapshots)
    zidane_pc = by_key[("21493", "pc")]
    zidane_ps = by_key[("21493", "ps")]
    assert isinstance(zidane_pc, MarketPlayerSnapshot)
    assert zidane_pc.player_name == "Zidane"
    assert zidane_pc.player_url == "/27/player/21493/zidane"
    assert zidane_pc.current_price == 5_200_000
    assert zidane_pc.updated_text == "1 mins ago"
    assert zidane_pc.updated_age_seconds == 60
    assert zidane_pc.ea_average == 153_000
    assert zidane_pc.difference_percent == 3298.69
    assert zidane_pc.difference_coins == 5_050_000
    assert zidane_pc.ea_tax == 260_000
    assert zidane_pc.after_tax == 4_940_000
    assert zidane_pc.sales_url == "/27/sales/21493/zidane?platform=pc"
    assert zidane_pc.observed_at == datetime(2026, 10, 7, tzinfo=timezone.utc)
    assert zidane_ps.current_price == 3_910_000
    assert zidane_ps.ea_average == 3_400_000
    assert zidane_ps.sales_url.endswith("platform=ps")


def test_market_player_list_maps_no_price_and_unavailable_values_to_none() -> None:
    saleh_pc = next(
        item for item in parse_market_player_list(_fixture("market_player_list.html")).records
        if item.player_id == "17102" and item.platform == "pc"
    )

    assert saleh_pc.current_price is None  # Observed page renders no PC price as 0.
    assert saleh_pc.ea_average is None
    assert saleh_pc.difference_percent is None
    assert saleh_pc.sales_url.endswith("platform=pc")


def test_market_player_numeric_and_relative_time_formats_are_explicit() -> None:
    assert parse_coin_value("3.9K") == 3_900
    assert parse_coin_value("3.91M") == 3_910_000
    assert parse_coin_value("11,000") == 11_000
    assert parse_coin_value("-") is None
    assert parse_coin_value("Unavailable") is None
    assert parse_relative_age("12 mins ago") == ("12 mins ago", 720)
    assert parse_relative_age("unknown") == ("unknown", None)
    with pytest.raises(FutbinHtmlParseError, match="ambiguous"):
        parse_coin_value("1.2")


def test_price_ranges_preserve_distinct_rows_and_normalize_dates() -> None:
    observed_at = datetime(2026, 10, 7, 12, tzinfo=timezone.utc)
    report = parse_price_ranges(_fixture("priceranges.html"), observed_at=observed_at)
    events = report.records
    berger_events = [event for event in events if event.player_id == "68"]

    assert len(events) == 38  # Exact repeated rows are collapsed; distinct rows remain.
    assert all(isinstance(event, PriceRangeEvent) for event in events)
    assert len(berger_events) == 2
    first = berger_events[0]
    assert first.player_name == "Ann-Katrin Berger"
    assert first.rating == 87
    assert first.position == "GK"
    assert first.version == "Normal"
    assert (first.old_min, first.old_max, first.new_min, first.new_max) == (350, 11_000, 700, 11_000)
    assert first.updated_on == date(2026, 10, 7)
    assert first.observed_at == observed_at
    assert [event.old_min for event in berger_events] == [350, 650]
    assert report.quality.is_valid
    assert report.quality.total_rows == report.quality.accepted_rows


def test_market_index_extracts_platform_series_momentum_and_top_movers() -> None:
    report = parse_market_index(_fixture("market_index.html"))
    snapshot = report.records[0]

    assert isinstance(snapshot, MarketIndexSnapshot)
    assert snapshot.current_index == {"pc": 108.20, "ps": 115.48}
    assert snapshot.momentum_percent == {"pc": 87.04, "ps": 50.98}
    assert all(isinstance(point, HistoricalPricePoint) for points in snapshot.intraday_series.values() for point in points[:1])
    assert len(snapshot.intraday_series["pc"]) == 2880
    assert len(snapshot.intraday_series["ps"]) == 2880
    assert len(snapshot.daily_series["pc"]) == 20
    assert len(snapshot.daily_series["ps"]) == 20
    assert snapshot.intraday_series["pc"][0].timestamp == datetime(2026, 10, 5, 13, 6, 16, tzinfo=timezone.utc)
    assert snapshot.intraday_series["pc"][0].value == 95.57
    assert len(snapshot.top_movers) == 400
    assert snapshot.top_movers[0].player_id == "500"
    assert snapshot.top_movers[0].direction == "gainer"
    assert snapshot.top_movers[0].change_percent == 94.89
    assert snapshot.top_movers[0].current_price == 2_900
    assert snapshot.top_movers[0].platform is None
    assert report.quality.is_valid and report.quality.rejected_rows == 0


def test_market_index_keeps_snapshot_when_one_top_mover_is_malformed() -> None:
    html = _fixture("market_index.html")
    damaged = html.replace("/27/player/500/", "/27/not-player/500/", 1)
    assert damaged != html

    report = parse_market_index(damaged)

    assert report.quality.rejected_rows == 1
    assert report.quality.is_valid
    assert len(report.records[0].top_movers) == 399


def test_market_index_keeps_other_graph_points_when_one_timestamp_is_malformed() -> None:
    html = _fixture("market_index.html")
    damaged = html.replace(
        "[[1.791205576E12,108.01]", "[[1.791205576E3,108.01]", 1
    )
    assert damaged != html

    report = parse_market_index(damaged)

    assert report.quality.rejected_rows == 1
    assert report.quality.is_valid
    assert len(report.records[0].intraday_series["ps"]) == 2_879


def test_market_index_rejects_missing_graph_data_and_negative_index_points() -> None:
    html = _fixture("market_index.html")
    missing_graph, replacements = re.subn(r'\s+data-graph-data="[^"]+"', "", html, count=1)
    assert replacements == 1
    with pytest.raises(FutbinHtmlParseError, match="Missing data-graph-data"):
        parse_market_index(missing_graph)

    negative_point, replacements = re.subn(
        r'\[([0-9]+(?:\.[0-9]+)?E[0-9]+),([0-9]+\.[0-9]+)\]',
        r"[\g<1>,-0.01]",
        html,
        count=1,
    )
    assert replacements == 1
    report = parse_market_index(negative_point)
    assert report.quality.rejected_rows == 1
    assert "Negative" in report.quality.rejections[0].reason
    assert report.quality.is_valid


def test_consumable_parser_distinguishes_shared_icons_and_platform_prices() -> None:
    report = parse_consumables(_fixture("consumables.html"))
    snapshots = report.records
    by_key = {(item.item_id, item.platform): item for item in snapshots}

    assert len(snapshots) == 48
    assert all(isinstance(item, ConsumableSnapshot) for item in snapshots)
    anchor_pc = by_key[("anchor", "pc")]
    anchor_ps = by_key[("anchor", "ps")]
    assert anchor_pc.name == "Anchor"
    assert (anchor_pc.price, anchor_pc.min_price, anchor_pc.max_price) == (4_000, 150, 5_000)
    assert anchor_ps.price == 2_400
    assert anchor_pc.boost == ("Pac", "Def", "Phy")
    assert anchor_pc.preferred_positions == ("Def",)
    assert by_key[("basic", "pc")].name == "Basic"
    assert by_key[("gk-basic", "pc")].name == "GK Basic"
    assert by_key[("basic", "pc")].item_id != by_key[("gk-basic", "pc")].item_id
    assert report.quality.is_valid and report.quality.rejected_rows == 0


def test_manager_prices_extract_country_tiers_platforms_and_no_price() -> None:
    report = parse_manager_prices(_fixture("manager_prices.html"))
    snapshots = report.records

    assert len(snapshots) == 462
    assert all(isinstance(item, ManagerPriceSnapshot) for item in snapshots)
    argentina_bronze = next(item for item in snapshots if item.country == "Argentina" and item.card_tier == "bronze")
    assert argentina_bronze.country_id == "52"
    assert argentina_bronze.platform is None
    assert argentina_bronze.price is None
    argentina_silver = [item for item in snapshots if item.country == "Argentina" and item.card_tier == "silver"]
    assert {(item.platform, item.price) for item in argentina_silver} == {("ps", 200), ("pc", 300)}
    brazil_gold = [item for item in snapshots if item.country == "Brazil" and item.card_tier == "gold"]
    assert {(item.platform, item.price) for item in brazil_gold} == {("ps", 2_400), ("pc", 2_400)}
    assert report.quality.is_valid and report.quality.rejected_rows == 0


def test_sales_contract_is_typed_without_inventing_a_sales_parser() -> None:
    sample = SalesObservation(
        player_id="506",
        platform="pc",
        price=79_000,
        observed_at=datetime(2026, 10, 7, tzinfo=timezone.utc),
        source="futbin",
    )

    assert sample.player_id == "506"
    assert sample.price == 79_000


def test_provider_protocols_are_available_as_collection_neutral_contracts() -> None:
    assert all((
        MarketPlayerListProvider,
        PriceRangeProvider,
        MarketIndexProvider,
        PlayerPageProvider,
        SalesHistoryProvider,
        ConsumableProvider,
        ManagerPriceProvider,
    ))
    assert get_type_hints(PlayerPageProvider.get_player_page)["return"] is PlayerPageSnapshot


def test_price_range_parser_keeps_valid_rows_and_reports_bad_row() -> None:
    html = _fixture("priceranges.html")
    damaged, replacements = re.subn(
        r'(<td class="pr-new-min">\s*<div[^>]*>)[0-9,]+', r'\1broken', html, count=1
    )
    assert replacements == 1
    assert damaged != html

    report = parse_price_ranges(damaged)

    assert report.quality.total_rows == report.quality.accepted_rows + report.quality.rejected_rows
    assert report.quality.rejected_rows == 1
    assert report.quality.is_valid  # One malformed source row does not discard the snapshot.
    assert report.records
    assert "Unsupported coin value" in report.quality.rejections[0].reason


def test_price_range_parser_reports_invalid_date_and_inverted_range() -> None:
    html = _fixture("priceranges.html")
    bad_date, date_changes = re.subn(
        r'(<td class="pr-updated">)[0-9]{4}-[0-9]{2}-[0-9]{2}',
        r"\1not-a-date",
        html,
        count=1,
    )
    assert date_changes == 1
    date_report = parse_price_ranges(bad_date)
    assert date_report.quality.rejected_rows == 1
    assert "Invalid price-range updated_on" in date_report.quality.rejections[0].reason

    inverted, range_changes = re.subn(
        r'(<td class="pr-new-min">\s*<div[^>]*>)[0-9,]+', r"\g<1>9999999", html, count=1
    )
    assert range_changes == 1
    range_report = parse_price_ranges(inverted)
    assert range_report.quality.rejected_rows == 1
    assert "new_min must be less than or equal to new_max" in range_report.quality.rejections[0].reason


def test_price_range_parser_reports_missing_required_column_on_each_row() -> None:
    html = _fixture("priceranges.html")
    replacements = html.count('class="pr-new-min"')
    damaged = html.replace('class="pr-new-min"', 'class="missing-new-min"')
    assert replacements > 1
    assert damaged != html

    report = parse_price_ranges(damaged)

    assert report.quality.total_rows == replacements
    assert report.quality.rejected_rows == replacements
    assert not report.quality.is_valid
    assert not report.records
    assert all("Expected one pr-new-min cell" in item.reason for item in report.quality.rejections)


def test_market_player_list_keeps_rows_and_reports_a_malformed_row() -> None:
    html = _fixture("market_player_list.html")
    damaged, replacements = re.subn(
        r'(<td class="table-price[^"]*">\s*<div[^>]*>)[0-9,.]+', r'\1unknown', html, count=1
    )
    assert replacements == 1

    report = parse_market_player_list(damaged)

    assert report.quality.rejected_rows == 1
    assert report.quality.accepted_rows > 0
    assert report.quality.is_valid
    assert report.records


def test_consumables_and_manager_prices_keep_good_rows_when_one_row_is_malformed() -> None:
    consumables_html, consumable_changes = re.subn(
        r'(<td class="table-price[^\"]*consumable-price[^\"]*">\s*<div[^>]*>)[^<]+',
        r'\1unknown',
        _fixture("consumables.html"),
        count=1,
    )
    manager_html, manager_changes = re.subn(
        r'(<div class="manager-price-value[^>]*>)[0-9,]+',
        r'\1unknown',
        _fixture("manager_prices.html"),
        count=1,
    )
    assert consumable_changes == manager_changes == 1

    consumables = parse_consumables(consumables_html)
    managers = parse_manager_prices(manager_html)

    assert consumables.quality.rejected_rows == managers.quality.rejected_rows == 1
    assert consumables.quality.is_valid and consumables.records
    assert managers.quality.is_valid and managers.records


def test_price_range_parser_marks_snapshot_invalid_below_quality_threshold() -> None:
    html = _fixture("priceranges.html")
    # Corrupt the new-min value in each player row while preserving page structure.
    damaged, replacements = re.subn(r'(<td class="pr-new-min">\s*<div[^>]*>)[0-9,]+', r'\1broken', html)
    assert replacements > 1

    report = parse_price_ranges(damaged)

    assert report.quality.rejected_rows > report.quality.accepted_rows
    assert not report.quality.is_valid
    assert not report.records


def test_graph_timestamp_rejects_bad_units_and_reference_outliers() -> None:
    with pytest.raises(FutbinHtmlParseError, match="millisecond range"):
        parse_graph_timestamp(1_791_000_000)
    with pytest.raises(FutbinHtmlParseError, match="outside the allowed range"):
        parse_graph_timestamp(
            1_000_000_000_000,
            reference_time=datetime(2026, 10, 7, tzinfo=timezone.utc),
        )
    assert parse_graph_timestamp(1_791_000_000_000).year == 2026
