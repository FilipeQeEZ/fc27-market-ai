"""Parse structured historical price graph data from a FUTBIN FC27 player page."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Iterable

from app.models.historical_data import (
    HistoricalGraphObservation,
    HistoricalGraphParseResult,
    HistoricalPointRejection,
)
from app.parsers._futbin_values import FutbinHtmlParseError, parse_graph_timestamp
from app.parsers._html import HtmlNode, parse_html
from app.parsers._quality import ParseQuality, RowRejection, make_parse_report


SOURCE = "futbin_player_page"
_VIEW_SPECS = (
    ("price-graph-tab-0", "daily", "daily"),
    ("price-graph-tab-2", "14_days", "hourly_like"),
)


class FutbinHistoricalParseError(ValueError):
    """The player page lacks the expected structured historical graph schema."""


def _one(nodes: Iterable[HtmlNode], label: str) -> HtmlNode:
    matches = list(nodes)
    if len(matches) != 1:
        raise FutbinHistoricalParseError(f"Expected exactly one {label}; found {len(matches)}")
    return matches[0]


def _player_identity(root: HtmlNode) -> tuple[str, str | None]:
    mains = [node for node in root.descendants("main") if "player-page" in node.classes]
    if len(mains) != 1:
        raise FutbinHistoricalParseError(f"Expected one main.player-page; found {len(mains)}")
    boxes = [
        node for node in mains[0].descendants("div")
        if {"price-box", "price-box-original-player"}.issubset(node.classes)
    ]
    if not boxes:
        raise FutbinHistoricalParseError("No original-player price box identifies the player")
    ids = {node.attrs.get("data-id") for node in boxes}
    if len(ids) != 1 or None in ids or not next(iter(ids)).isdecimal():
        raise FutbinHistoricalParseError("Player price boxes have missing or conflicting data-id values")
    player_id = next(iter(ids))
    canonicals = [
        node.attrs.get("href") for node in root.descendants("link")
        if "canonical" in (node.attrs.get("rel") or "").split()
    ]
    source_url = canonicals[0] if len(canonicals) == 1 else None
    if source_url and f"/27/player/{player_id}/" not in source_url:
        raise FutbinHistoricalParseError("Canonical player URL does not match price-box data-id")
    return player_id, source_url


def _selected_view(root: HtmlNode, tab_class: str, graph_range: str) -> HtmlNode:
    panels = [
        node for node in root.descendants("div")
        if {"full-width-mobile-box", tab_class}.issubset(node.classes)
    ]
    return _one(panels, f"{graph_range} historical graph panel")


def _platform_graphs(panel: HtmlNode, graph_range: str) -> dict[str, HtmlNode]:
    wrappers = [
        node for node in panel.descendants("div")
        if "highcharts-graph-wrapper" in node.classes and "market-prices-only" in node.classes
    ]
    graphs: dict[str, HtmlNode] = {}
    for node in wrappers:
        markers = {
            token.removeprefix("platform-").removesuffix("-only")
            for token in node.classes
            if token.startswith("platform-") and token.endswith("-only")
        }
        if markers != {"pc"} and markers != {"ps"}:
            raise FutbinHistoricalParseError(
                f"Unexpected or ambiguous platform marker in {graph_range} graph: {sorted(markers)}"
            )
        platform = next(iter(markers))
        if platform in graphs:
            raise FutbinHistoricalParseError(
                f"Duplicate {platform} {graph_range} graph wrapper"
            )
        graphs[platform] = node
    if set(graphs) != {"pc", "ps"}:
        raise FutbinHistoricalParseError(
            f"Expected PC and PS {graph_range} graph data; found {sorted(graphs)}"
        )
    return graphs


def parse_futbin_player_history(
    html: str,
    *,
    captured_at: datetime,
    expected_player_id: str | int | None = None,
) -> HistoricalGraphParseResult:
    """Parse daily and 14-day graph arrays from normal outerHTML.

    Row-level malformed values and zero prices are reported and excluded. A
    missing panel/platform, invalid JSON, or changed top-level graph shape fails
    closed. ``captured_at`` is required to keep the parse deterministic and to
    sanity-check source timestamps against the capture time.
    """
    if not isinstance(captured_at, datetime) or captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("captured_at must be a timezone-aware datetime")
    captured_at = captured_at.astimezone(timezone.utc)

    if not isinstance(html, str) or not html.strip():
        raise FutbinHistoricalParseError("Input must be non-empty FUTBIN player-page HTML")
    root = parse_html(html)
    player_id, source_url = _player_identity(root)
    if expected_player_id is not None and str(expected_player_id) != player_id:
        raise FutbinHistoricalParseError(
            f"Expected FUTBIN player ID {expected_player_id}, found {player_id}"
        )

    accepted: list[HistoricalGraphObservation] = []
    rejections: list[HistoricalPointRejection] = []
    total_rows = 0
    for tab_class, graph_range, resolution in _VIEW_SPECS:
        panel = _selected_view(root, tab_class, graph_range)
        for platform, wrapper in _platform_graphs(panel, graph_range).items():
            attribute = f"data-{platform}-data"
            raw = wrapper.attrs.get(attribute)
            if raw is None:
                raise FutbinHistoricalParseError(f"Missing {attribute} for {platform} {graph_range} graph")
            try:
                rows = json.loads(raw)
            except json.JSONDecodeError as error:
                raise FutbinHistoricalParseError(
                    f"Invalid JSON in {attribute} for {platform} {graph_range} graph"
                ) from error
            if not isinstance(rows, list) or not rows:
                raise FutbinHistoricalParseError(
                    f"Expected non-empty point array in {attribute} for {platform} {graph_range} graph"
                )
            total_rows += len(rows)
            candidates: dict[datetime, list[tuple[int, int]]] = {}
            for row_number, row in enumerate(rows, start=1):
                try:
                    if not isinstance(row, list) or len(row) != 2:
                        raise ValueError("point must be a [timestamp_ms, price] pair")
                    timestamp_raw, price = row
                    if isinstance(price, bool) or not isinstance(price, int):
                        raise ValueError(f"price must be an integer, got {price!r}")
                    if price <= 0:
                        raise ValueError(f"price must be greater than zero, got {price}")
                    observed_at = parse_graph_timestamp(
                        timestamp_raw, reference_time=captured_at, max_future=timedelta(0)
                    )
                    candidates.setdefault(observed_at, []).append((row_number, price))
                except (FutbinHtmlParseError, OverflowError, OSError, TypeError, ValueError) as error:
                    rejections.append(HistoricalPointRejection(
                        platform=platform, graph_range=graph_range, row_number=row_number,
                        reason=str(error),
                    ))

            for observed_at, same_time_rows in candidates.items():
                prices = {price for _, price in same_time_rows}
                if len(prices) > 1:
                    for row_number, _ in same_time_rows:
                        rejections.append(HistoricalPointRejection(
                            platform=platform, graph_range=graph_range, row_number=row_number,
                            reason=f"conflicting prices share timestamp {observed_at.isoformat()}",
                        ))
                    continue
                first_row, price = same_time_rows[0]
                accepted.append(HistoricalGraphObservation(
                    player_id=player_id,
                    platform=platform,
                    observed_at=observed_at,
                    price=price,
                    resolution=resolution,
                    graph_range=graph_range,
                    source=SOURCE,
                    source_url=source_url,
                    captured_at=captured_at,
                ))
                for row_number, _ in same_time_rows[1:]:
                    rejections.append(HistoricalPointRejection(
                        platform=platform, graph_range=graph_range, row_number=row_number,
                        reason=f"duplicate point; retained row {first_row}",
                    ))

    # The historical result has richer platform/range rejection context than
    # the shared row-report type, while retaining the same 50% quality rule.
    quality_rejections = [RowRejection(item.row_number, f"{item.platform}/{item.graph_range}: {item.reason}") for item in rejections]
    quality = make_parse_report(accepted, total_rows=total_rows, rejections=quality_rejections).quality
    accepted.sort(key=lambda item: (item.platform, item.observed_at, item.graph_range))
    return HistoricalGraphParseResult(
        player_id=player_id,
        observations=tuple(accepted),
        quality=quality,
        rejections=tuple(rejections),
        source_url=source_url,
    )
