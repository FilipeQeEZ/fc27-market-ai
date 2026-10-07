"""Offline parser for the FUTBIN FC27 price-range changes page."""

from datetime import datetime
from pydantic import ValidationError

from app.models.market_data import PriceRangeEvent
from app.parsers._futbin_values import SOURCE, FutbinHtmlParseError, clean_text, parse_coin_value, parse_iso_date, parse_player_href
from app.parsers._html import HtmlNode, parse_html
from app.parsers._quality import ParseReport, RowRejection, make_parse_report


def _required_cell(row: HtmlNode, class_name: str) -> HtmlNode:
    cells = [cell for cell in row.direct_children("td") if class_name in cell.classes]
    if len(cells) != 1:
        raise FutbinHtmlParseError(f"Expected one {class_name} cell; found {len(cells)}")
    return cells[0]


def _required_coin(row: HtmlNode, class_name: str) -> int:
    text = clean_text(_required_cell(row, class_name).text())
    value = parse_coin_value(text)
    if value is None:
        raise FutbinHtmlParseError(f"Missing {class_name} value")
    return value


def _parse_row(row: HtmlNode, observed_at: datetime | None) -> PriceRangeEvent:
    info_cells = [cell for cell in row.direct_children("td") if "pr-player-info" in cell.classes]
    if len(info_cells) != 1:
        raise FutbinHtmlParseError("Expected one player name cell")
    links = [link for link in info_cells[0].descendants("a") if parse_player_href(link.attrs.get("href"))]
    if not links:
        raise FutbinHtmlParseError("Price-range player row has no player URL")
    identities = {parse_player_href(link.attrs.get("href")) for link in links}
    if len(identities) != 1:
        raise FutbinHtmlParseError("Price-range row contains conflicting player URLs")
    identity = next(iter(identities))
    if identity is None:
        raise FutbinHtmlParseError("Price-range player identity is invalid")
    player_id, _player_url = identity
    player_name = clean_text(info_cells[0].text())
    if not player_name:
        raise FutbinHtmlParseError(f"Missing player name for {player_id}")
    try:
        return PriceRangeEvent(
            player_id=player_id,
            player_name=player_name,
            rating=_required_coin(row, "pr-rating"),
            position=clean_text(_required_cell(row, "pr-position").text()),
            version=clean_text(_required_cell(row, "pr-version").text()),
            old_min=_required_coin(row, "pr-old-min"),
            old_max=_required_coin(row, "pr-old-max"),
            new_min=_required_coin(row, "pr-new-min"),
            new_max=_required_coin(row, "pr-new-max"),
            updated_on=parse_iso_date(_required_cell(row, "pr-updated").text(), "price-range updated_on"),
            source=SOURCE,
            observed_at=observed_at,
        )
    except ValidationError as error:
        raise FutbinHtmlParseError(f"Invalid price-range row for player {player_id}: {error}") from error


def parse_price_ranges(html: str, *, observed_at: datetime | None = None) -> ParseReport[PriceRangeEvent]:
    root = parse_html(html)
    mains = [node for node in root.descendants("div") if "playerpricerangespage" in node.classes]
    if len(mains) != 1:
        raise FutbinHtmlParseError(f"Expected one playerpricerangespage element; found {len(mains)}")
    tables = [node for node in mains[0].descendants("table") if "futbin-table" in node.classes]
    if len(tables) != 1:
        raise FutbinHtmlParseError(f"Expected one price-range table; found {len(tables)}")

    events: list[PriceRangeEvent] = []
    seen: set[PriceRangeEvent] = set()
    row_number = 0
    rejections: list[RowRejection] = []
    for row in tables[0].descendants("tr"):
        if not any("pr-player-info" in cell.classes for cell in row.direct_children("td")):
            continue
        row_number += 1
        try:
            event = _parse_row(row, observed_at)
        except (FutbinHtmlParseError, ValidationError) as error:
            rejections.append(RowRejection(row_number, str(error)))
            continue
        # A player may have several card versions in the same update. Preserve
        # distinct events; suppress only an exact repeated responsive-table row.
        if event not in seen:
            seen.add(event)
            events.append(event)
    if not events and not rejections:
        raise FutbinHtmlParseError("No price-range rows were parsed")
    return make_parse_report(events, total_rows=row_number, rejections=rejections)
