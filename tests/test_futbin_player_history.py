"""Unit coverage for the FUTBIN player-page historical graph parser."""

from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path

import pytest

from app.models.historical_data import HistoricalGraphObservation, merge_historical_views
from app.parsers.futbin_player_history import (
    FutbinHistoricalParseError,
    parse_futbin_player_history,
)


FIXTURE = Path(__file__).parents[1] / "fixtures" / "futbin_kika_506_outer.html"
CAPTURED_AT = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def page_html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def _replace_array(html: str, attribute: str, index: int, value: str) -> str:
    matches = list(re.finditer(rf'{re.escape(attribute)}="[^"]*"', html))
    match = matches[index]
    return html[:match.start()] + f'{attribute}="{value}"' + html[match.end():]


def _json_array(html: str, attribute: str, index: int = 0) -> list[list[int]]:
    matches = list(re.finditer(rf'{re.escape(attribute)}="([^"]*)"', html))
    return json.loads(matches[index].group(1))


def test_fixture_parses_platforms_views_and_known_quality_issues(page_html: str) -> None:
    result = parse_futbin_player_history(page_html, captured_at=CAPTURED_AT, expected_player_id=506)

    assert result.player_id == "506"
    assert result.source_url == "https://www.futbin.com/27/player/506/francisca-ramos-nazareth-sousa"
    assert result.quality.total_rows == 693
    assert result.quality.accepted_rows == 689
    assert result.quality.rejected_rows == 4
    assert result.quality.is_valid is True
    counts = {}
    for item in result.observations:
        counts[(item.platform, item.graph_range)] = counts.get((item.platform, item.graph_range), 0) + 1
        assert item.observed_at.tzinfo is timezone.utc
        assert item.captured_at == CAPTURED_AT
        assert item.source == "futbin_player_page"
    assert counts == {
        ("pc", "daily"): 18,
        ("ps", "daily"): 18,
        ("pc", "14_days"): 324,
        ("ps", "14_days"): 329,
    }
    assert {item.reason for item in result.rejections} == {"price must be greater than zero, got 0"}
    assert {item.platform for item in result.rejections} == {"pc", "ps"}


def test_player_id_mismatch_is_rejected(page_html: str) -> None:
    with pytest.raises(FutbinHistoricalParseError, match="Expected FUTBIN player ID 507"):
        parse_futbin_player_history(page_html, captured_at=CAPTURED_AT, expected_player_id=507)


def test_malformed_json_fails_closed(page_html: str) -> None:
    changed = _replace_array(page_html, "data-pc-data", 0, "not-json")
    with pytest.raises(FutbinHistoricalParseError, match="Invalid JSON in data-pc-data"):
        parse_futbin_player_history(changed, captured_at=CAPTURED_AT)


def test_malformed_point_is_rejected_with_row_reason(page_html: str) -> None:
    points = _json_array(page_html, "data-pc-data")
    points[0] = [1]
    changed = _replace_array(page_html, "data-pc-data", 0, json.dumps(points, separators=(",", ":")))

    result = parse_futbin_player_history(changed, captured_at=CAPTURED_AT)

    assert result.quality.rejected_rows == 5
    assert any("point must be a [timestamp_ms, price] pair" in item.reason for item in result.rejections)


def test_invalid_timestamp_is_rejected(page_html: str) -> None:
    points = _json_array(page_html, "data-ps-data")
    points[0][0] = 1
    changed = _replace_array(page_html, "data-ps-data", 0, json.dumps(points, separators=(",", ":")))

    result = parse_futbin_player_history(changed, captured_at=CAPTURED_AT)

    assert any("outside the supported millisecond range" in item.reason for item in result.rejections)


def test_future_graph_timestamp_is_rejected(page_html: str) -> None:
    points = _json_array(page_html, "data-pc-data")
    points[0][0] = int((CAPTURED_AT + timedelta(seconds=1)).timestamp() * 1000)
    changed = _replace_array(page_html, "data-pc-data", 0, json.dumps(points, separators=(",", ":")))

    result = parse_futbin_player_history(changed, captured_at=CAPTURED_AT)

    assert any("outside the allowed range" in item.reason for item in result.rejections)


def test_duplicate_points_are_reported_and_deduplicated(page_html: str) -> None:
    points = _json_array(page_html, "data-ps-data")
    points.insert(1, points[0])
    changed = _replace_array(page_html, "data-ps-data", 0, json.dumps(points, separators=(",", ":")))

    result = parse_futbin_player_history(changed, captured_at=CAPTURED_AT)

    assert result.quality.total_rows == 694
    assert result.quality.rejected_rows == 5
    assert any("duplicate point; retained row 1" in item.reason for item in result.rejections)
    daily_ps = [item for item in result.observations if item.platform == "ps" and item.graph_range == "daily"]
    assert len(daily_ps) == 18


def test_capture_time_must_be_timezone_aware(page_html: str) -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        parse_futbin_player_history(page_html, captured_at=datetime(2026, 10, 8, 12))


def test_graph_range_and_resolution_cannot_be_mismatched() -> None:
    with pytest.raises(ValueError, match="resolution must match"):
        HistoricalGraphObservation(
            player_id="506", platform="pc", observed_at=CAPTURED_AT, price=1,
            resolution="daily", graph_range="14_days", source="futbin_player_page",
            captured_at=CAPTURED_AT,
        )


def _point(
    *, graph_range: str, resolution: str, observed_at: datetime, price: int,
) -> HistoricalGraphObservation:
    return HistoricalGraphObservation(
        player_id="506", platform="pc", observed_at=observed_at, price=price,
        resolution=resolution, graph_range=graph_range, source="futbin_player_page",
        captured_at=CAPTURED_AT,
    )


def test_overlap_prefers_hourly_at_exact_timestamp_and_keeps_unaligned_daily_points() -> None:
    midnight = datetime(2026, 9, 23, tzinfo=timezone.utc)
    hourly = _point(graph_range="14_days", resolution="hourly_like", observed_at=midnight, price=105)
    daily_collision = _point(graph_range="daily", resolution="daily", observed_at=midnight, price=100)
    daily_unaligned = _point(
        graph_range="daily", resolution="daily", observed_at=midnight + timedelta(minutes=30), price=99
    )
    older_daily = _point(
        graph_range="daily", resolution="daily", observed_at=midnight - timedelta(days=1), price=98
    )

    merged = merge_historical_views([daily_unaligned, daily_collision, older_daily, hourly])

    assert [(item.observed_at, item.price, item.resolution) for item in merged] == [
        (midnight - timedelta(days=1), 98, "daily"),
        (midnight, 105, "hourly_like"),
        (midnight + timedelta(minutes=30), 99, "daily"),
    ]
    assert merge_historical_views([hourly, older_daily, daily_collision, daily_unaligned]) == merged


def test_merge_rejects_conflicting_duplicate_source_points() -> None:
    at = datetime(2026, 9, 23, tzinfo=timezone.utc)
    first = _point(graph_range="14_days", resolution="hourly_like", observed_at=at, price=100)
    second = _point(graph_range="14_days", resolution="hourly_like", observed_at=at, price=101)
    with pytest.raises(ValueError, match="Conflicting historical prices"):
        merge_historical_views([first, second])
