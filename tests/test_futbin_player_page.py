from pathlib import Path
import re

import pytest

from app.parsers.futbin_player_page import (
    DuplicatePriceBoxError,
    FutbinPageParseError,
    IdentityMismatchError,
    InvalidPlayerPageError,
    MarketUnavailableError,
    SchemaChangedError,
    parse_futbin_player_page,
)


FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "futbin_kika_506_outer.html"
PC_BOX_MARKER = '<div class="price-box platform-pc-only price-box-original-player"'
PS_BOX_MARKER = '<div class="price-box platform-ps-only price-box-original-player"'


@pytest.fixture(scope="module")
def page_html() -> str:
    # This fixture is a normal reconstructed page HTML document, not view-source.
    return FIXTURE_PATH.read_text(encoding="utf-8")


def _div_block(html: str, marker: str) -> tuple[int, int]:
    start = html.index(marker)
    opening = re.compile(r"<div\b[^>]*>|</div>", re.IGNORECASE)
    depth = 0
    for match in opening.finditer(html, start):
        if match.group().lower().startswith("</div"):
            depth -= 1
            if depth == 0:
                return start, match.end()
        else:
            depth += 1
    raise AssertionError(f"Could not find closing div for {marker}")


def _without_box(html: str, marker: str) -> str:
    start, end = _div_block(html, marker)
    return html[:start] + html[end:]


def test_normal_html_fixture_extracts_expected_player_and_markets(page_html: str) -> None:
    page = parse_futbin_player_page(page_html, expected_player_id=506)

    assert page.player_id == 506
    assert page.player_name == "Francisca Ramos Nazareth Sousa"
    assert set(page.markets) == {"pc", "ps"}

    pc = page.markets["pc"]
    assert pc.current_lowest_price == 79_000
    assert pc.recent_prices == (80_000, 80_000, 80_000, 80_000, 79_000)
    assert pc.recent_prices_order == "unverified"
    assert pc.price_update_text == "Price Updated: 49 secs ago"
    assert pc.price_age_seconds == 49
    assert (pc.price_range_min, pc.price_range_max) == (9_100, 170_000)

    ps = page.markets["ps"]
    assert ps.current_lowest_price == 65_500
    assert ps.recent_prices == (66_000, 66_000, 66_000, 66_000, 65_500)
    assert ps.price_age_seconds == 55
    assert (ps.price_range_min, ps.price_range_max) == (7_700, 140_000)


def test_expected_player_id_mismatch_raises_typed_error(page_html: str) -> None:
    with pytest.raises(IdentityMismatchError, match="Expected FUTBIN player ID 507, found 506"):
        parse_futbin_player_page(page_html, expected_player_id=507)


def test_zero_price_is_rejected_as_a_partial_market(page_html: str) -> None:
    malformed = page_html.replace('lowest-price-1">79,000', 'lowest-price-1">0', 1)

    page = parse_futbin_player_page(malformed)

    assert "pc" not in page.markets
    assert "ps" in page.markets
    assert any(w.code == "partial_market" and "must be greater than zero" in w.message for w in page.warnings)


def test_inverted_price_range_is_rejected(page_html: str) -> None:
    malformed = page_html.replace("9,100 - 170,000", "170,000 - 9,100", 1)

    page = parse_futbin_player_page(malformed)

    assert "pc" not in page.markets
    assert any(w.code == "partial_market" and "minimum exceeds maximum" in w.message for w in page.warnings)


@pytest.mark.parametrize("dash", ["–", "—"])
def test_price_range_accepts_en_and_em_dash(page_html: str, dash: str) -> None:
    changed = page_html.replace("9,100 - 170,000", f"9,100 {dash} 170,000", 1)

    assert parse_futbin_player_page(changed).markets["pc"].price_range_max == 170_000


def test_price_outside_range_is_a_warning_not_a_hard_failure(page_html: str) -> None:
    changed = page_html.replace("9,100 - 170,000", "80,000 - 80,000", 1)

    page = parse_futbin_player_page(changed)

    assert page.markets["pc"].current_lowest_price == 79_000
    assert any(w.code == "price_outside_range" for w in page.warnings)


def test_price_parsing_accepts_nbsp_grouping(page_html: str) -> None:
    changed = page_html.replace('lowest-price-1">79,000', 'lowest-price-1">79&nbsp;000', 1)

    assert parse_futbin_player_page(changed).markets["pc"].current_lowest_price == 79_000


def test_malformed_recent_price_values_make_only_that_platform_partial(page_html: str) -> None:
    malformed = page_html.replace(
        'data-recent-prices="80000,80000,80000,80000,79000"',
        'data-recent-prices="80000,,80000"',
        1,
    )

    page = parse_futbin_player_page(malformed)

    assert set(page.markets) == {"ps"}
    assert any(w.code == "partial_market" and "recent price" in w.message for w in page.warnings)


@pytest.mark.parametrize(("marker", "missing"), [(PC_BOX_MARKER, "pc"), (PS_BOX_MARKER, "ps")])
def test_missing_expected_platform_is_reported_without_discarding_other_market(
    page_html: str, marker: str, missing: str
) -> None:
    page = parse_futbin_player_page(_without_box(page_html, marker))

    assert set(page.markets) == ({"pc", "ps"} - {missing})
    assert any(w.code == "missing_platform_market" and repr(missing) in w.message for w in page.warnings)


def test_partial_platform_result_retains_good_market_and_warning(page_html: str) -> None:
    partial_html = page_html.replace('data-recent-prices="80000,80000,80000,80000,79000"', "", 1)

    page = parse_futbin_player_page(partial_html, expected_platforms=frozenset({"pc", "ps"}))

    assert set(page.markets) == {"ps"}
    assert {warning.code for warning in page.warnings} >= {"partial_market", "missing_platform_market"}


def test_duplicate_price_box_fails_explicitly(page_html: str) -> None:
    start, end = _div_block(page_html, PC_BOX_MARKER)
    duplicate = page_html[:end] + page_html[start:end] + page_html[end:]

    with pytest.raises(DuplicatePriceBoxError, match="Multiple original-player price boxes.*'pc'"):
        parse_futbin_player_page(duplicate)


def test_unexpected_platform_marker_fails_closed(page_html: str) -> None:
    changed = page_html.replace("platform-pc-only", "platform-xbox-only", 1)

    with pytest.raises(SchemaChangedError, match="Unexpected FUTBIN platform marker"):
        parse_futbin_player_page(changed)


@pytest.mark.parametrize(("text", "seconds"), [("Price Updated: 49 secs ago", 49), ("2 minutes ago", 120), ("an hour ago", 3600), ("just now", 0)])
def test_relative_update_formats_parse_to_seconds(text: str, seconds: int) -> None:
    from app.parsers.futbin_player_page import _parse_age_seconds

    assert _parse_age_seconds(text) == seconds


def test_unknown_update_format_is_warning_with_unknown_age(page_html: str) -> None:
    changed = page_html.replace("Price Updated: 49 secs ago", "Updated sometime recently", 1)

    page = parse_futbin_player_page(changed)

    assert page.markets["pc"].price_update_text == "Updated sometime recently"
    assert page.markets["pc"].price_age_seconds is None
    assert any(w.code == "unknown_price_age" for w in page.warnings)


def test_parsing_is_deterministic_and_does_not_mutate_input(page_html: str) -> None:
    original = page_html

    first = parse_futbin_player_page(page_html, expected_player_id=506)
    second = parse_futbin_player_page(page_html, expected_player_id=506)

    assert first == second
    assert page_html == original


def test_invalid_non_player_html_raises_typed_error() -> None:
    with pytest.raises(InvalidPlayerPageError):
        parse_futbin_player_page("<html><body>not a player</body></html>")


def test_explicitly_untradeable_page_is_market_unavailable(page_html: str) -> None:
    unavailable = _without_box(_without_box(page_html, PC_BOX_MARKER), PS_BOX_MARKER)
    unavailable = unavailable.replace('<main class="player-page medium-column displaying-market-prices"', '<main class="player-page medium-column">\n<div>Untradeable</div>', 1)

    with pytest.raises(MarketUnavailableError):
        parse_futbin_player_page(unavailable)
