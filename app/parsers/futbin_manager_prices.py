"""Offline parser for FUTBIN country/tier manager prices."""

from datetime import datetime
import re
from urllib.parse import urlsplit

from app.models.market_data import ManagerPriceSnapshot
from app.parsers._futbin_values import SOURCE, FutbinHtmlParseError, clean_text, parse_coin_value
from app.parsers._html import HtmlNode, parse_html
from app.parsers._quality import ParseReport, RowRejection, make_parse_report
from pydantic import ValidationError


_NATION_ID = re.compile(r"/nation/([0-9]+)\.")
_TIER = re.compile(r"_([a-z]+)\.(?:png|webp)(?:\?|$)", re.IGNORECASE)


def _parse_row(row: HtmlNode, tiers: list[str], observed_at: datetime | None) -> tuple[ManagerPriceSnapshot, ...]:
    country_cells = [cell for cell in row.direct_children("td") if "country-name" in cell.classes]
    if len(country_cells) != 1:
        raise FutbinHtmlParseError("Manager row has multiple country cells")
    country_cell = country_cells[0]
    country = clean_text(country_cell.text())
    country_images = [img for img in country_cell.descendants("img") if "manager-prices-nation-image" in img.classes]
    nation_ids: set[str] = set()
    for image in country_images:
        match = _NATION_ID.search(urlsplit(image.attrs.get("src") or "").path)
        if match:
            nation_ids.add(match.group(1))
    if len(nation_ids) > 1:
        raise FutbinHtmlParseError(f"Conflicting nation IDs for {country!r}")
    country_id = next(iter(nation_ids), None)
    cells = row.direct_children("td")
    country_index = cells.index(country_cell)
    snapshots: list[ManagerPriceSnapshot] = []
    current_tier = 0
    current_platforms: set[str] = set()
    for cell in cells[country_index + 1:]:
        if "no-price" in cell.classes:
            if current_tier >= len(tiers) or current_platforms:
                raise FutbinHtmlParseError(f"Unexpected no-price tier cell for {country!r}")
            snapshots.append(ManagerPriceSnapshot(
                country_id=country_id, country=country, card_tier=tiers[current_tier],
                platform=None, price=None, source=SOURCE, observed_at=observed_at,
            ))
            current_tier += 1
            continue
        platform = next((key for key in ("pc", "ps") if f"platform-{key}-only" in cell.classes), None)
        if platform is None:
            raise FutbinHtmlParseError(f"Manager price cell has unknown platform for {country!r}")
        if current_tier >= len(tiers):
            raise FutbinHtmlParseError(f"More manager price cells than card tiers for {country!r}")
        if platform in current_platforms:
            raise FutbinHtmlParseError(f"Duplicate {platform} price for {country!r}/{tiers[current_tier]}")
        price = parse_coin_value(cell.text())
        snapshots.append(ManagerPriceSnapshot(
            country_id=country_id, country=country, card_tier=tiers[current_tier],
            platform=platform, price=price if price and price > 0 else None,
            source=SOURCE, observed_at=observed_at,
        ))
        current_platforms.add(platform)
        if current_platforms == {"pc", "ps"}:
            current_tier += 1
            current_platforms.clear()
    if current_platforms:
        raise FutbinHtmlParseError(f"Incomplete platform pair for {country!r}/{tiers[current_tier]}")
    return tuple(snapshots)


def parse_manager_prices(html: str, *, observed_at: datetime | None = None) -> ParseReport[ManagerPriceSnapshot]:
    root = parse_html(html)
    mains = [node for node in root.descendants("main") if "managerpricepage" in node.classes]
    if len(mains) != 1:
        raise FutbinHtmlParseError(f"Expected one managerpricepage main element; found {len(mains)}")
    tables = [node for node in mains[0].descendants("table") if "manager-prices-table" in node.classes]
    if len(tables) != 1:
        raise FutbinHtmlParseError(f"Expected one manager prices table; found {len(tables)}")

    header_rows = [row for row in tables[0].descendants("tr") if row.direct_children("th")]
    if len(header_rows) != 1:
        raise FutbinHtmlParseError(f"Expected one manager tier header row; found {len(header_rows)}")
    tiers: list[str] = []
    for header in header_rows[0].direct_children("th"):
        if "table-manager-cards" not in header.classes:
            continue
        images = header.descendants("img")
        image = next(images, None)
        if image is None or not image.attrs.get("src"):
            raise FutbinHtmlParseError("Manager tier header has no card image identifier")
        match = _TIER.search(urlsplit(image.attrs["src"] or "").path)
        if match is None:
            raise FutbinHtmlParseError(f"Could not identify manager card tier from {image.attrs['src']!r}")
        tiers.append(match.group(1).casefold())
    if not tiers or len(tiers) != len(set(tiers)):
        raise FutbinHtmlParseError("Manager card tiers are missing or duplicated")

    snapshots: list[ManagerPriceSnapshot] = []
    total_rows = 0
    rejections: list[RowRejection] = []
    for row in tables[0].descendants("tr"):
        if not any("country-name" in cell.classes for cell in row.direct_children("td")):
            continue
        total_rows += 1
        try:
            snapshots.extend(_parse_row(row, tiers, observed_at))
        except (FutbinHtmlParseError, ValidationError) as error:
            rejections.append(RowRejection(total_rows, str(error)))
    if not snapshots and not rejections:
        raise FutbinHtmlParseError("No manager price rows were parsed")
    return make_parse_report(snapshots, total_rows=total_rows, rejections=rejections)
