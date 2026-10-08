from datetime import datetime, timezone
import copy
import json
from pathlib import Path

import pytest

from app.models.data_hub import (
    DataHubFodderSnapshot,
    DataHubPricePremiumSnapshot,
    DataHubValuePickSnapshot,
)
from app.parsers._futbin_values import FutbinHtmlParseError
from app.parsers.futbin_data_hub import parse_fodder_prices, parse_price_premium, parse_value_picks


FIXTURES = Path(__file__).parents[1] / "fixtures" / "data_hub"
CAPTURED_AT = datetime(2026, 10, 8, 16, 0, tzinfo=timezone.utc)


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _page(html: str) -> dict:
    start = html.index("var page =") + len("var page =")
    start = html.index("{", start)
    return json.JSONDecoder().raw_decode(html[start:])[0]


def _with_page(html: str, page: dict) -> str:
    compact = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
    prefix = html[: html.index("var page =")]
    suffix = "\n</script>\n</body></html>\n"
    return prefix + "var page = " + compact + ";" + suffix


def test_value_picks_parses_real_live_fixture_and_keeps_platforms_separate() -> None:
    report = parse_value_picks(_fixture("futbin-value-picks-live.html"), captured_at=CAPTURED_AT)

    assert report.quality.is_valid
    assert report.quality.rejected_rows == 0
    assert [snapshot.platform for snapshot in report.records] == ["pc", "ps"]
    counts = {snapshot.platform: sum(len(value.records) for group in snapshot.groups for value in group.lists) for snapshot in report.records}
    assert counts == {"pc": 1381, "ps": 1392}
    assert all(len(snapshot.groups) == 12 for snapshot in report.records)
    pc_first = report.records[0].groups[0].lists[0].records[0]
    assert pc_first.card_id == "247819"
    assert pc_first.actual_price == 7_400
    assert pc_first.expected_price == 446_246
    assert pc_first.percent == pytest.approx(59.303522760878316)
    assert pc_first.percent_text == "+5,930%"
    assert report.records[0].captured_at == CAPTURED_AT
    assert report.records[0].source_url == "https://www.futbin.com/27/value-picks"


def test_price_premium_parses_real_fixture_and_preserves_raw_adjusted_uncertainty() -> None:
    report = parse_price_premium(_fixture("futbin-price-premium-live.html"), captured_at=CAPTURED_AT)

    assert report.quality.is_valid
    assert report.quality.rejected_rows == 0
    assert [snapshot.platform for snapshot in report.records] == ["pc", "ps"]
    assert all(len(snapshot.records) == 72 for snapshot in report.records)
    assert all(snapshot.dimension == "playstyles" for snapshot in report.records)
    finesse = next(record for record in report.records[0].records if record.category_key == "Finesse Shot" and record.variant == "base")
    assert finesse.raw is not None and finesse.adjusted is not None
    assert finesse.raw.percent == pytest.approx(3.6162373845040072)
    assert finesse.raw.percent_text == "+362%"
    assert finesse.raw.uncertain is True
    assert finesse.raw.range_text == "+242% to +523%"
    assert finesse.adjusted.uncertain is False
    plus = next(record for record in report.records[0].records if record.category_key == "Finesse Shot" and record.variant == "plus")
    assert plus.raw is not None
    assert plus.adjusted is None
    assert "adjusted" in plus.unsupported_notes


def test_fodder_parses_real_fixture_rating_points_releases_and_capture_time() -> None:
    report = parse_fodder_prices(_fixture("futbin-fodder-prices-live.html"), captured_at=CAPTURED_AT)

    assert report.quality.is_valid
    assert report.quality.rejected_rows == 0
    assert [snapshot.platform for snapshot in report.records] == ["pc", "ps"]
    assert all(isinstance(snapshot, DataHubFodderSnapshot) for snapshot in report.records)
    assert all(snapshot.rating == 77 for snapshot in report.records)
    assert all(len(snapshot.points) == 22 for snapshot in report.records)
    assert all(len(snapshot.releases) == 1 for snapshot in report.records)
    assert all(point.thin is False for snapshot in report.records for point in snapshot.points)
    first = report.records[0].points[0]
    assert first.source_date_text == "16 Sep 2026"
    assert first.source_point_at == datetime(2026, 9, 16, tzinfo=timezone.utc)
    assert first.fodder == pytest.approx(940.2)
    assert first.cheapest == 844
    assert report.records[0].captured_at == CAPTURED_AT


@pytest.mark.parametrize(
    ("name", "parser"),
    [
        ("futbin-value-picks-live.html", parse_value_picks),
        ("futbin-price-premium-live.html", parse_price_premium),
        ("futbin-fodder-prices-live.html", parse_fodder_prices),
    ],
)
def test_data_hub_parser_fails_closed_on_malformed_page_json(name: str, parser) -> None:
    damaged = _fixture(name).replace("var page = ", "var page = {broken: ", 1)
    with pytest.raises(FutbinHtmlParseError, match="Malformed `var page` JSON"):
        parser(damaged, captured_at=CAPTURED_AT)


@pytest.mark.parametrize(
    ("name", "parser", "mutate"),
    [
        (
            "futbin-value-picks-live.html",
            parse_value_picks,
            lambda page: page["groupsByPlatform"]["pc"][0]["lists"][0]["cards"][0].update(actualText="0"),
        ),
        (
            "futbin-price-premium-live.html",
            parse_price_premium,
            lambda page: page["categoriesByPlatform"]["pc"][0]["base"]["raw"].update(percent="broken"),
        ),
        (
            "futbin-fodder-prices-live.html",
            parse_fodder_prices,
            lambda page: page["ratingsByPlatform"]["pc"][0]["points"][0].update(fodder=-1),
        ),
    ],
)
def test_data_hub_row_rejections_have_explicit_reasons(name: str, parser, mutate) -> None:
    page = copy.deepcopy(_page(_fixture(name)))
    mutate(page)
    report = parser(_with_page(_fixture(name), page), captured_at=CAPTURED_AT)

    assert report.quality.rejected_rows == 1
    assert report.quality.is_valid
    assert report.quality.rejections[0].reason


def test_value_picks_rejects_conflicting_duplicate_identity() -> None:
    page = copy.deepcopy(_page(_fixture("futbin-value-picks-live.html")))
    cards = page["groupsByPlatform"]["pc"][0]["lists"][0]["cards"]
    duplicate = copy.deepcopy(cards[0])
    duplicate["actualText"] = "7,201"
    cards.append(duplicate)

    report = parse_value_picks(_with_page(_fixture("futbin-value-picks-live.html"), page), captured_at=CAPTURED_AT)

    assert report.quality.rejected_rows == 1
    assert "Conflicting duplicate value-pick record" in report.quality.rejections[0].reason




def test_value_picks_rejects_exact_duplicate_identity() -> None:
    page = copy.deepcopy(_page(_fixture("futbin-value-picks-live.html")))
    cards = page["groupsByPlatform"]["pc"][0]["lists"][0]["cards"]
    cards.append(copy.deepcopy(cards[0]))

    report = parse_value_picks(_with_page(_fixture("futbin-value-picks-live.html"), page), captured_at=CAPTURED_AT)

    assert report.quality.rejected_rows == 1
    assert "Duplicate value-pick record" in report.quality.rejections[0].reason

def test_fodder_preserves_thin_flag_and_release_text() -> None:
    page = copy.deepcopy(_page(_fixture("futbin-fodder-prices-live.html")))
    page["ratingsByPlatform"]["pc"][0]["points"][0]["thin"] = True
    page["ratingsByPlatform"]["pc"][0]["releases"][0]["text"] = "test release"

    report = parse_fodder_prices(_with_page(_fixture("futbin-fodder-prices-live.html"), page), captured_at=CAPTURED_AT)
    pc = next(snapshot for snapshot in report.records if snapshot.platform == "pc")
    assert pc.points[0].thin is True
    assert pc.releases[0].text == "test release"


def test_data_hub_output_is_deterministic() -> None:
    inputs = [
        (parse_value_picks, "futbin-value-picks-live.html"),
        (parse_price_premium, "futbin-price-premium-live.html"),
        (parse_fodder_prices, "futbin-fodder-prices-live.html"),
    ]
    for parser, name in inputs:
        first = parser(_fixture(name), captured_at=CAPTURED_AT)
        second = parser(_fixture(name), captured_at=CAPTURED_AT)
        assert first == second
