"""Offline parser for consumable market snapshots on FUTBIN FC27."""

from datetime import datetime
import re

from app.models.market_data import ConsumableSnapshot
from app.parsers._futbin_values import SOURCE, FutbinHtmlParseError, clean_text, parse_coin_value
from app.parsers._html import HtmlNode, parse_html


def _value_cell(row: HtmlNode, metric: str, platform: str) -> HtmlNode | None:
    found = [
        cell for cell in row.direct_children("td")
        if metric in cell.classes and f"platform-{platform}-only" in cell.classes
    ]
    if len(found) > 1:
        raise FutbinHtmlParseError(f"Duplicate consumable {metric} value for {platform}")
    return found[0] if found else None


def _value(cell: HtmlNode | None) -> int | None:
    if cell is None:
        return None
    # On narrow table cells the mobile label is prepended to the value.
    text = clean_text(cell.text())
    labels = [label for label in cell.descendants("span") if "consumable-mobile-label" in label.classes]
    for label in labels:
        label_text = clean_text(label.text())
        if text.startswith(label_text):
            text = text[len(label_text):].strip()
            break
    return parse_coin_value(text)


def parse_consumables(html: str, *, observed_at: datetime | None = None) -> tuple[ConsumableSnapshot, ...]:
    root = parse_html(html)
    mains = [node for node in root.descendants("main") if "consumablespage" in node.classes]
    if len(mains) != 1:
        raise FutbinHtmlParseError(f"Expected one consumablespage main element; found {len(mains)}")
    tables = [node for node in mains[0].descendants("table") if "consumables-table" in node.classes]
    if len(tables) != 1:
        raise FutbinHtmlParseError(f"Expected one consumables table; found {len(tables)}")

    snapshots: dict[tuple[str, str], ConsumableSnapshot] = {}
    for row in tables[0].descendants("tr"):
        names = [cell for cell in row.direct_children("td") if "consumable-name" in cell.classes]
        if not names:
            continue
        if len(names) != 1:
            raise FutbinHtmlParseError("Consumable row has duplicate name cells")
        name_cell = names[0]
        row_name = row.attrs.get("data-name")
        name = clean_text(row_name or name_cell.text())
        # Chemistry icons are shared by distinct items (e.g. Basic and GK Basic),
        # so the observed row's data-name is the stronger stable identifier.
        item_id = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
        if not item_id or not name:
            raise FutbinHtmlParseError("Consumable row is missing a usable name/identifier")

        boost_cells = [cell for cell in row.direct_children("td") if "consumable-boost" in cell.classes]
        position_cells = [cell for cell in row.direct_children("td") if "consumable-position" in cell.classes]
        if len(boost_cells) != 1 or len(position_cells) != 1:
            raise FutbinHtmlParseError(f"Consumable {item_id!r} has incomplete boost/position columns")
        boosts_list: list[str] = []
        for node in boost_cells[0].descendants("div"):
            if "consumable-boost-stat" not in node.classes or "boosted" not in node.classes:
                continue
            names = [child for child in node.descendants("span") if "consumable-boost-stat-name" in child.classes]
            if len(names) == 1 and clean_text(names[0].text()):
                boosts_list.append(clean_text(names[0].text()))
        boosts = tuple(boosts_list)
        positions = tuple(
            position.strip()
            for node in position_cells[0].descendants("span")
            if "consumable-position-pill" in node.classes
            for position in clean_text(node.text()).split(",")
            if position.strip()
        )

        for platform in ("pc", "ps"):
            item = ConsumableSnapshot(
                item_id=item_id,
                name=name,
                platform=platform,
                price=_positive_market_price(_value_cell(row, "consumable-price", platform)),
                min_price=_value(_value_cell(row, "consumable-min-price", platform)),
                max_price=_value(_value_cell(row, "consumable-max-price", platform)),
                boost=boosts,
                preferred_positions=positions,
                source=SOURCE,
                observed_at=observed_at,
            )
            key = (item_id, platform)
            if key in snapshots and snapshots[key] != item:
                raise FutbinHtmlParseError(f"Conflicting duplicate consumable row for {item_id}/{platform}")
            snapshots[key] = item
    if not snapshots:
        raise FutbinHtmlParseError("No consumable rows were parsed")
    return tuple(snapshots.values())


def _positive_market_price(cell: HtmlNode | None) -> int | None:
    value = _value(cell)
    return value if value is not None and value > 0 else None
