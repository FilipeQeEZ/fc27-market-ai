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
from app.parsers._html import HtmlNode, has_classes, parse_html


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


def parse_market_player_list(
    html: str,
    *,
    observed_at: datetime | None = None,
    platform: str | None = None,
) -> tuple[MarketPlayerSnapshot, ...]:
    """Return one normalized record per player and explicitly marked platform."""
    root = parse_html(html)
    mains = [node for node in root.descendants("main") if "market-player-list-page" in node.classes]
    if len(mains) != 1:
        raise FutbinHtmlParseError(f"Expected one FUTBIN market-player-list main element; found {len(mains)}")

    tables = [node for node in mains[0].descendants("table") if "market-player-list-table" in node.classes]
    if not tables:
        raise FutbinHtmlParseError("No market-player-list tables found")

    snapshots: dict[tuple[str, str], MarketPlayerSnapshot] = {}
    for table in tables:
        rows = [row for row in table.descendants("tr") if "player-row" in row.classes]
        for row in rows:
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
            assert parsed_identity is not None
            player_id, player_url = parsed_identity
            player_name = clean_text(player_link.text())

            tax_cells = [cell for cell in row.direct_children("td") if "table-ea-tax" in cell.classes]
            tax_by_role: dict[str, dict[str, HtmlNode]] = {role: {} for role in ("ea_tax", "after_tax", "sales")}
            if len(tax_cells) == 6:
                for role_index, role in enumerate(tax_by_role):
                    for cell in tax_cells[role_index * 2:role_index * 2 + 2]:
                        platform_key = next(
                            (key for key in ("pc", "ps") if f"platform-{key}-only" in cell.classes),
                            None,
                        )
                        if platform_key is None or platform_key in tax_by_role[role]:
                            raise FutbinHtmlParseError(f"Ambiguous tax/after-tax/history columns for player {player_id}")
                        tax_by_role[role][platform_key] = cell
            else:
                raise FutbinHtmlParseError(
                    f"Expected six tax/after-tax/history cells in observed order; found {len(tax_cells)}"
                )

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
                ea_tax_cell = tax_by_role["ea_tax"].get(market_platform)
                after_tax_cell = tax_by_role["after_tax"].get(market_platform)
                sales_cell = tax_by_role["sales"].get(market_platform)
                ea_tax = parse_coin_value(ea_tax_cell.text()) if ea_tax_cell else None
                after_tax = parse_coin_value(after_tax_cell.text()) if after_tax_cell else None
                sales_links = [link for link in sales_cell.descendants("a")] if sales_cell else []
                sales_url = sales_links[0].attrs.get("href") if len(sales_links) == 1 else None
                if sales_url:
                    query_platform = parse_qs(urlsplit(sales_url).query).get("platform", [])
                    if query_platform != [market_platform]:
                        raise FutbinHtmlParseError(
                            f"Sales link platform does not match {market_platform} for player {player_id}"
                        )

                item = MarketPlayerSnapshot(
                    player_id=player_id,
                    player_name=player_name,
                    player_url=player_url,
                    platform=market_platform,
                    current_price=current_price,
                    updated_text=updated_text,
                    updated_age_seconds=updated_age,
                    trend_percent=trend,
                    ea_average=average,
                    difference_percent=difference_percent,
                    difference_coins=difference_coins,
                    ea_tax=ea_tax,
                    after_tax=after_tax,
                    sales_url=sales_url,
                    source=SOURCE,
                    observed_at=observed_at,
                )
                key = (player_id, market_platform)
                previous = snapshots.get(key)
                if previous is not None and previous != item:
                    raise FutbinHtmlParseError(f"Conflicting duplicate market row for player {player_id}/{market_platform}")
                snapshots[key] = item

    if not snapshots:
        raise FutbinHtmlParseError("No player market rows were parsed")
    return tuple(snapshots.values())
