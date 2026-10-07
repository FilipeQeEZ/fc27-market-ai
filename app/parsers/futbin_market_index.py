"""Offline parser for FUTBIN FC27 market-index summaries and chart datasets."""

import json
from datetime import datetime
import re

from app.models.market_data import HistoricalPricePoint, MarketIndexSnapshot, MarketTopMover
from app.parsers._futbin_values import (
    SOURCE,
    FutbinHtmlParseError,
    clean_text,
    parse_coin_value,
    parse_graph_timestamp,
    parse_percent,
    parse_player_href,
)
from app.parsers._html import HtmlNode, parse_html


_NUMBER_PREFIX = re.compile(r"^([0-9]+(?:\.[0-9]+)?)")
_PERCENT = re.compile(r"([0-9]+(?:\.[0-9]+)?)%")


def _unique_by_platform(nodes: list[HtmlNode], label: str) -> dict[str, HtmlNode]:
    result: dict[str, HtmlNode] = {}
    for node in nodes:
        platforms = [
            platform for platform in ("pc", "ps")
            if f"platform-{platform}-only" in node.classes
            or f"market-graph-platform-{platform}" in node.classes
        ]
        if len(platforms) != 1:
            raise FutbinHtmlParseError(f"{label} has an unknown or ambiguous platform marker")
        platform = platforms[0]
        if platform in result:
            raise FutbinHtmlParseError(f"Duplicate {label} for platform {platform}")
        result[platform] = node
    return result


def _parse_series(node: HtmlNode, platform: str) -> tuple[HistoricalPricePoint, ...]:
    raw = node.attrs.get("data-graph-data")
    if raw is None:
        raise FutbinHtmlParseError(f"Missing data-graph-data for {platform} chart")
    try:
        points = json.loads(raw)
    except json.JSONDecodeError as error:
        raise FutbinHtmlParseError(f"Invalid JSON in {platform} data-graph-data") from error
    if not isinstance(points, list) or not points:
        raise FutbinHtmlParseError(f"Empty or malformed graph series for {platform}")
    normalized: list[HistoricalPricePoint] = []
    for point in points:
        if not isinstance(point, list) or len(point) != 2:
            raise FutbinHtmlParseError(f"Malformed {platform} graph point: {point!r}")
        timestamp, value = point
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise FutbinHtmlParseError(f"Invalid {platform} graph value: {value!r}")
        normalized.append(HistoricalPricePoint(
            timestamp=parse_graph_timestamp(timestamp),
            value=float(value),
            source=SOURCE,
            platform=platform,
        ))
    return tuple(normalized)


def _top_movers(main: HtmlNode) -> tuple[MarketTopMover, ...]:
    movers: list[MarketTopMover] = []
    wrappers = [node for node in main.descendants("div") if "market-players-wrapper" in node.classes]
    for wrapper in wrappers:
        period = next((token.removeprefix("market-") for token in wrapper.classes if token in {"market-24-hours", "market-4-hours"}), None)
        if period is None:
            continue
        for direction, wrapper_class in (("gainer", "market-gain"), ("loser", "market-losers")):
            groups = [node for node in wrapper.direct_children("div") if wrapper_class in node.classes]
            if len(groups) > 1:
                raise FutbinHtmlParseError(f"Duplicate {direction} group for market period {period}")
            if not groups:
                continue
            for card in groups[0].descendants("a"):
                if "market-player-card" not in card.classes:
                    continue
                identity = parse_player_href(card.attrs.get("href"))
                names = [
                    node for node in card.descendants("div")
                    if node.classes.intersection({"playercard-s-27-name", "playercard-s-27-holo-name"})
                ]
                changes = [node for node in card.descendants("div") if "market-player-change" in node.classes]
                if identity is None or len(names) != 1 or len(changes) != 1:
                    raise FutbinHtmlParseError("Top-mover card has incomplete player identity/change data")
                player_id, player_url = identity
                player_name = clean_text(names[0].text())
                match = _PERCENT.search(clean_text(changes[0].text()))
                if not player_name or match is None:
                    raise FutbinHtmlParseError("Top-mover card has missing name or percentage")
                percent = parse_percent(match.group(0))
                assert percent is not None
                price_nodes = [
                    node for node in card.descendants("span")
                    if "price-segment" in node.classes
                ]
                price = None
                if len(price_nodes) > 1:
                    raise FutbinHtmlParseError("Top-mover card has multiple price segments")
                if price_nodes:
                    price = parse_coin_value(price_nodes[0].text())
                    if price is not None and price <= 0:
                        price = None
                movers.append(MarketTopMover(
                    player_id=player_id,
                    player_name=player_name,
                    player_url=player_url,
                    period=period,
                    direction=direction,  # type: ignore[arg-type]
                    change_percent=percent,
                    current_price=price,
                    source=SOURCE,
                    # Platform is not encoded on the top-mover card in this fixture.
                    platform=None,
                ))
    return tuple(movers)


def parse_market_index(html: str, *, observed_at: datetime | None = None) -> MarketIndexSnapshot:
    root = parse_html(html)
    mains = [node for node in root.descendants("main") if node.attrs.get("id") == "content-container"]
    if len(mains) != 1:
        raise FutbinHtmlParseError(f"Expected market content main element; found {len(mains)}")
    main = mains[0]

    summaries = _unique_by_platform(
        [node for node in main.descendants("div") if "market-main-index-summary" in node.classes],
        "market index summary",
    )
    momentum_nodes = _unique_by_platform(
        [node for node in main.descendants("div") if "market-momentum" in node.classes],
        "market momentum",
    )
    current_index: dict[str, float] = {}
    momentum: dict[str, float] = {}
    for platform in ("pc", "ps"):
        summary = summaries.get(platform)
        if summary is None:
            raise FutbinHtmlParseError(f"Missing current {platform} index summary")
        match = _NUMBER_PREFIX.match(clean_text(summary.text()))
        if match is None:
            raise FutbinHtmlParseError(f"Could not parse current {platform} index")
        current_index[platform] = float(match.group(1))
        momentum_node = momentum_nodes.get(platform)
        if momentum_node is None:
            raise FutbinHtmlParseError(f"Missing {platform} market momentum")
        percent_match = _PERCENT.search(clean_text(momentum_node.text()))
        percent = parse_percent(percent_match.group(0)) if percent_match else None
        if percent is None:
            raise FutbinHtmlParseError(f"Could not parse {platform} market momentum")
        momentum[platform] = percent

    series: dict[str, dict[str, tuple[HistoricalPricePoint, ...]]] = {"intraday": {}, "daily": {}}
    for node in main.descendants("div"):
        if "market-graph" not in node.classes:
            continue
        kind = "intraday" if "market-live-graph" in node.classes else "daily" if "market-daily-graph" in node.classes else None
        if kind is None:
            continue
        platform_nodes = _unique_by_platform([node], f"{kind} graph")
        platform = next(iter(platform_nodes))
        if platform in series[kind]:
            raise FutbinHtmlParseError(f"Duplicate {kind} graph for platform {platform}")
        series[kind][platform] = _parse_series(node, platform)
    for kind in ("intraday", "daily"):
        missing = {"pc", "ps"} - series[kind].keys()
        if missing:
            raise FutbinHtmlParseError(f"Missing {kind} graph series for {sorted(missing)}")

    return MarketIndexSnapshot(
        current_index=current_index,
        intraday_series=series["intraday"],
        daily_series=series["daily"],
        momentum_percent=momentum,
        top_movers=_top_movers(main),
        source=SOURCE,
        observed_at=observed_at,
    )
