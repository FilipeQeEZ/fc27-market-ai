"""Offline parser for the observed FUTBIN FC27 market-player-list page."""

from datetime import datetime
import re
from urllib.parse import parse_qs, urlsplit

from app.models.market_data import MarketPlayerSnapshot
from app.parsers._futbin_values import (
    SOURCE,
    FutbinHtmlParseError,
    clean_text,
    parse_coin_value,
    parse_percent,
    parse_player_href,
    parse_relative_age,
)
from app.parsers._html import HtmlNode, parse_html
from app.parsers._quality import ParseReport, RowRejection, make_parse_report
from pydantic import ValidationError


_DIFFERENCE = re.compile(r"(?P<percent>-?\s*[0-9]+(?:\.[0-9]+)?%)\s*(?P<coins>.*)")


def _cell(row: HtmlNode, metric: str, platform: str) -> HtmlNode | None:
    matches = [
        child for child in row.direct_children("td")
        if metric in child.classes and f"platform-{platform}-only" in child.classes
    ]
    if len(matches) > 1:
        raise FutbinHtmlParseError(f"Duplicate {metric} cells for platform {platform}")
    return matches[0] if matches else None


def _difference(text: str) -> tuple[float | None, int | None]:
    value = clean_text(text)
    match = _DIFFERENCE.fullmatch(value)
    if match is None:
        return None, None
    percent = parse_percent(match.group("percent"))
    coins = parse_coin_value(match.group("coins")) if match.group("coins") else None
    return percent, coins


def _tax_columns(table: HtmlNode) -> dict[str, tuple[int, ...]]:
    """Align tax/history body cells to semantic header classes, not fixed groups."""
    headers = [
        row.direct_children("th")
        for row in table.descendants("tr")
        if any("table-ea-tax" in cell.classes or "table-ea-after-tax" in cell.classes
               or "table-sales-link" in cell.classes for cell in row.direct_children("th"))
    ]
    if len(headers) != 1:
        raise FutbinHtmlParseError(f"Expected one semantic tax/history header; found {len(headers)}")
    columns: dict[str, list[int]] = {role: [] for role in ("ea_tax", "after_tax", "sales")}
    role_classes = {
        "table-ea-tax": "ea_tax",
        "table-ea-after-tax": "after_tax",
        "table-sales-link": "sales",
    }
    for index, header in enumerate(headers[0]):
        marked_roles = [role for class_name, role in role_classes.items() if class_name in header.classes]
        if not marked_roles:
            continue
        if len(marked_roles) != 1:
            raise FutbinHtmlParseError("Ambiguous tax/history header role")
        role = marked_roles[0]
        columns[role].append(index)
    if any(len(columns[role]) != 2 for role in columns):
        raise FutbinHtmlParseError("Semantic tax/history headers are incomplete")
    return {role: tuple(indexes) for role, indexes in columns.items()}


def _parse_player_row(
    row: HtmlNode,
    columns: dict[str, tuple[int, ...]],
    *,
    observed_at: datetime | None,
    platform: str | None,
) -> list[MarketPlayerSnapshot]:
    name_cells = [cell for cell in row.direct_children("td") if "market-table-name" in cell.classes]
    if len(name_cells) != 1:
        raise FutbinHtmlParseError(f"Expected one player-name cell; found {len(name_cells)}")
    links = [
        (link, parse_player_href(link.attrs.get("href")))
        for link in name_cells[0].descendants("a")
    ]
    player_links = [(link, parsed) for link, parsed in links if parsed and clean_text(link.text())]
    if len(player_links) != 1:
        raise FutbinHtmlParseError(f"Expected one player identity link; found {len(player_links)}")
    player_link, parsed_identity = player_links[0]
    if parsed_identity is None:
        raise FutbinHtmlParseError("Player identity link is malformed")
    player_id, player_url = parsed_identity
    player_name = clean_text(player_link.text())
    row_cells = row.direct_children("td")
    tax_by_role: dict[str, dict[str, HtmlNode]] = {role: {} for role in columns}
    for role, indexes in columns.items():
        for index in indexes:
            if index >= len(row_cells):
                raise FutbinHtmlParseError(f"Player row is missing semantic {role} cell")
            cell = row_cells[index]
            expected_role = {"ea_tax": "table-ea-tax", "after_tax": "table-ea-tax", "sales": "table-ea-tax"}[role]
            platforms = [key for key in ("pc", "ps") if f"platform-{key}-only" in cell.classes]
            if expected_role not in cell.classes or len(platforms) != 1 or platforms[0] in tax_by_role[role]:
                raise FutbinHtmlParseError(f"Player row does not match semantic {role} cells")
            tax_by_role[role][platforms[0]] = cell
    if any(set(platform_cells) != {"pc", "ps"} for platform_cells in tax_by_role.values()):
        raise FutbinHtmlParseError("Player row has incomplete semantic tax/history platform cells")

    snapshots: list[MarketPlayerSnapshot] = []
    for market_platform in ("pc", "ps"):
        if platform is not None and platform != market_platform:
            continue
        price_cell = _cell(row, "table-price", market_platform)
        updated_cell = _cell(row, "table-updated", market_platform)
        trend_cell = _cell(row, "table-trend", market_platform)
        average_cell = _cell(row, "table-ea-average", market_platform)
        difference_cell = _cell(row, "table-difference", market_platform)
        raw_price = parse_coin_value(price_cell.text()) if price_cell else None
        current_price = raw_price if raw_price and raw_price > 0 else None
        updated_text, updated_age = parse_relative_age(updated_cell.text() if updated_cell else None)
        trend = parse_percent(trend_cell.text()) if trend_cell else None
        average = parse_coin_value(average_cell.text()) if average_cell else None
        difference_percent, difference_coins = _difference(difference_cell.text() if difference_cell else "")
        ea_tax = parse_coin_value(tax_by_role["ea_tax"][market_platform].text())
        after_tax = parse_coin_value(tax_by_role["after_tax"][market_platform].text())
        sales_cell = tax_by_role["sales"][market_platform]
        sales_links = [link for link in sales_cell.descendants("a")]
        sales_url = sales_links[0].attrs.get("href") if len(sales_links) == 1 else None
        if sales_url:
            query_platform = parse_qs(urlsplit(sales_url).query).get("platform", [])
            if query_platform != [market_platform]:
                raise FutbinHtmlParseError(f"Sales link platform does not match {market_platform} for player {player_id}")
        snapshots.append(MarketPlayerSnapshot(
            player_id=player_id, player_name=player_name, player_url=player_url,
            platform=market_platform, current_price=current_price, updated_text=updated_text,
            updated_age_seconds=updated_age, trend_percent=trend, ea_average=average,
            difference_percent=difference_percent, difference_coins=difference_coins,
            ea_tax=ea_tax, after_tax=after_tax, sales_url=sales_url,
            source=SOURCE, observed_at=observed_at,
        ))
    return snapshots


def parse_market_player_list(
    html: str,
    *,
    observed_at: datetime | None = None,
    platform: str | None = None,
) -> ParseReport[MarketPlayerSnapshot]:
    """Return one normalized record per player and explicitly marked platform."""
    if platform is not None and platform not in {"pc", "ps"}:
        raise FutbinHtmlParseError(f"Unsupported market platform filter: {platform!r}")
    root = parse_html(html)
    mains = [node for node in root.descendants("main") if "market-player-list-page" in node.classes]
    if len(mains) != 1:
        raise FutbinHtmlParseError(f"Expected one FUTBIN market-player-list main element; found {len(mains)}")

    tables = [node for node in mains[0].descendants("table") if "market-player-list-table" in node.classes]
    if not tables:
        raise FutbinHtmlParseError("No market-player-list tables found")

    snapshots: dict[tuple[str, str], MarketPlayerSnapshot] = {}
    total_rows = 0
    rejections: list[RowRejection] = []
    for table in tables:
        rows = [row for row in table.descendants("tr") if "player-row" in row.classes]
        columns = _tax_columns(table)
        for row in rows:
            total_rows += 1
            try:
                row_snapshots = _parse_player_row(row, columns, observed_at=observed_at, platform=platform)
            except (FutbinHtmlParseError, ValidationError) as error:
                rejections.append(RowRejection(total_rows, str(error)))
                continue
            conflict = next((
                item for item in row_snapshots
                if (item.player_id, item.platform) in snapshots
                and snapshots[(item.player_id, item.platform)] != item
            ), None)
            if conflict is not None:
                rejections.append(RowRejection(
                    total_rows,
                    f"Conflicting duplicate market row for {conflict.player_id}/{conflict.platform}",
                ))
                continue
            for item in row_snapshots:
                snapshots[(item.player_id, item.platform)] = item

    if not snapshots and not rejections:
        raise FutbinHtmlParseError("No player market rows were parsed")
    return make_parse_report(list(snapshots.values()), total_rows=total_rows, rejections=rejections)
