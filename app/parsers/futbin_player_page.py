"""Offline parser for the observed FUTBIN FC27 player-page HTML.

This is a parsing layer only. It performs no network access and treats FUTBIN
markup as an observed, changeable HTML format rather than a stable API.
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
import re
from typing import Iterable


class FutbinPageParseError(ValueError):
    """Base error for invalid pages and unparseable FUTBIN market markup."""


class InvalidPlayerPageError(FutbinPageParseError):
    """Input is not recognizably a FUTBIN player page."""


class IdentityMismatchError(FutbinPageParseError):
    """The parsed page identity differs from the identity requested by caller."""


class MarketUnavailableError(FutbinPageParseError):
    """The player page explicitly indicates that no market is available."""


class SchemaChangedError(FutbinPageParseError):
    """Expected market markup is missing or has changed shape."""


class DuplicatePriceBoxError(SchemaChangedError):
    """More than one original-player price box claims the same platform."""


class PartialMarketError(FutbinPageParseError):
    """No complete market could be parsed from otherwise recognized boxes."""


@dataclass(frozen=True, slots=True)
class ParseWarning:
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class FutbinMarketData:
    # Platform is the observed FUTBIN key; its external-domain meaning is not
    # normalized here (in particular, "ps" is not expanded to a domain enum).
    platform: str
    current_lowest_price: int
    recent_prices: tuple[int, ...]
    recent_prices_order: str
    price_update_text: str
    price_age_seconds: int | None
    price_range_min: int
    price_range_max: int


@dataclass(frozen=True, slots=True)
class FutbinPlayerPage:
    player_id: int
    player_name: str | None
    markets: dict[str, FutbinMarketData]
    warnings: tuple[ParseWarning, ...] = ()


@dataclass(slots=True)
class _Node:
    tag: str
    attrs: dict[str, str | None]
    children: list[_Node | str]

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def text(self) -> str:
        return "".join(child if isinstance(child, str) else child.text() for child in self.children)

    def descendants(self, tag: str | None = None) -> Iterable[_Node]:
        for child in self.children:
            if isinstance(child, _Node):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.descendants(tag)


class _TreeBuilder(HTMLParser):
    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("document", {}, [])
        self.stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _Node(tag, dict(attrs), [])
        self.stack[-1].children.append(node)
        if tag not in self._VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.stack[-1].children.append(_Node(tag, dict(attrs), []))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data: str) -> None:
        self.stack[-1].children.append(data)


def _require_one(nodes: Iterable[_Node], label: str) -> _Node:
    matches = list(nodes)
    if len(matches) != 1:
        raise SchemaChangedError(f"Expected exactly one {label}; found {len(matches)}")
    return matches[0]


_PRICE_RE = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:(?:,|\N{NO-BREAK SPACE})[0-9]{3})+)")
_RANGE_RE = re.compile(
    rf"({_PRICE_RE.pattern})\s*[-\u2013\u2014]\s*({_PRICE_RE.pattern})"
)
_RELATIVE_AGE_RE = re.compile(
    r"(?:price\s+updated:\s*)?(?P<count>[0-9]+)\s*"
    r"(?P<unit>secs?|seconds?|s|mins?|minutes?|m|hrs?|hours?|h|days?|d)\s+ago",
    re.IGNORECASE,
)
_SINGULAR_AGE_RE = re.compile(
    r"(?:price\s+updated:\s*)?(?:a|an)\s+"
    r"(?P<unit>second|sec|minute|min|hour|hr|day)\s+ago",
    re.IGNORECASE,
)


def _parse_price(text: str, label: str) -> int:
    normalized = text.strip()
    if not _PRICE_RE.fullmatch(normalized):
        raise SchemaChangedError(f"Could not identify {label} as an observed price format: {text!r}")
    value = int(normalized.replace(",", "").replace("\N{NO-BREAK SPACE}", ""))
    if value <= 0:
        raise SchemaChangedError(f"{label} must be greater than zero")
    return value


def _parse_age_seconds(update_text: str) -> int | None:
    normalized = " ".join(update_text.split())
    if normalized.casefold() in {"just now", "price updated: just now"}:
        return 0

    match = _RELATIVE_AGE_RE.fullmatch(normalized) or _SINGULAR_AGE_RE.fullmatch(normalized)
    if match is None:
        return None
    unit = match.group("unit").casefold()
    multiplier = (
        1 if unit in {"s", "sec", "secs", "second", "seconds"}
        else 60 if unit in {"m", "min", "mins", "minute", "minutes"}
        else 3600 if unit in {"h", "hr", "hrs", "hour", "hours"}
        else 86400
    )
    count = int(match.groupdict().get("count") or 1)
    return count * multiplier


def _direct_children(node: _Node, tag: str | None = None) -> list[_Node]:
    return [child for child in node.children if isinstance(child, _Node) and (tag is None or child.tag == tag)]


def _parse_market(box: _Node, platform: str) -> FutbinMarketData:
    graphs = [node for node in box.descendants() if "price-box-background-graph" in node.classes]
    graph = _require_one(graphs, f"{platform} recent-price graph")
    recent_raw = graph.attrs.get("data-recent-prices")
    if recent_raw is None or not recent_raw.strip():
        raise SchemaChangedError(f"Missing or empty data-recent-prices for {platform}")
    recent_parts = recent_raw.split(",")
    recent_prices = tuple(_parse_price(part.strip(), f"{platform} recent price") for part in recent_parts)

    prices = [
        node for node in box.descendants()
        if {"price", "inline-with-icon", "lowest-price-1"}.issubset(node.classes)
    ]
    price = _parse_price(_require_one(prices, f"{platform} current lowest price").text(), f"{platform} current lowest price")

    updates = [node for node in box.descendants() if "prices-updated" in node.classes]
    update_text = " ".join(_require_one(updates, f"{platform} price update text").text().split())
    if not update_text:
        raise SchemaChangedError(f"Empty price update text for {platform}")
    age_seconds = _parse_age_seconds(update_text)

    range_labels = [node for node in box.descendants() if " ".join(node.text().split()).casefold() == "price range:"]
    label = _require_one(range_labels, f"{platform} Price Range label")
    parent = next(
        (node for node in box.descendants() if any(child is label for child in _direct_children(node))),
        None,
    )
    if parent is None:
        raise SchemaChangedError(f"Could not locate {platform} price-range value beside its label")
    label_index = next(index for index, child in enumerate(parent.children) if child is label)
    following = [child for child in parent.children[label_index + 1:] if isinstance(child, _Node)]
    range_text = " ".join(following[0].text().split()) if following else ""
    range_match = _RANGE_RE.fullmatch(range_text)
    if range_match is None:
        raise SchemaChangedError(f"Could not identify {platform} price range: {range_text!r}")
    range_min = _parse_price(range_match.group(1), f"{platform} range minimum")
    range_max = _parse_price(range_match.group(2), f"{platform} range maximum")
    if range_min > range_max:
        raise SchemaChangedError(f"Invalid {platform} price range: minimum exceeds maximum")

    return FutbinMarketData(
        platform=platform,
        current_lowest_price=price,
        recent_prices=recent_prices,
        recent_prices_order="unverified",
        price_update_text=update_text,
        price_age_seconds=age_seconds,
        price_range_min=range_min,
        price_range_max=range_max,
    )


def _box_platform(box: _Node) -> str:
    markers = {token for token in box.classes if token.startswith("platform-") and token.endswith("-only")}
    if len(markers) != 1:
        raise SchemaChangedError(
            f"Price box must have exactly one platform-*-only marker; found {sorted(markers)}"
        )
    marker = next(iter(markers))
    platform = marker.removeprefix("platform-").removesuffix("-only")
    if not platform or not re.fullmatch(r"[a-z0-9_-]+", platform):
        raise SchemaChangedError(f"Unexpected platform marker: {marker!r}")
    if platform not in {"pc", "ps"}:
        raise SchemaChangedError(f"Unexpected FUTBIN platform marker: {marker!r}")
    return platform


def _explicitly_unavailable(root: _Node) -> bool:
    text = " ".join(root.text().casefold().split())
    unavailable_classes = {"untradeable", "market-unavailable", "price-unavailable"}
    has_unavailable_marker = any(node.classes.intersection(unavailable_classes) for node in root.descendants())
    return has_unavailable_marker or any(
        phrase in text for phrase in ("untradeable", "market unavailable", "price unavailable", "no market data")
    )


def parse_futbin_player_page(
    html: str,
    expected_player_id: int | None = None,
    expected_platforms: frozenset[str] = frozenset({"pc", "ps"}),
) -> FutbinPlayerPage:
    """Parse a raw player-page HTML string into the observed per-platform markets.

    The caller may pass browser ``document.documentElement.outerHTML``. Platform
    keys retain their observed FUTBIN spelling. Missing expected platform boxes
    are represented as warnings when another platform can still be parsed.
    """
    if not isinstance(html, str) or not html.strip():
        raise InvalidPlayerPageError("Input must be non-empty player-page HTML")
    if not isinstance(expected_platforms, frozenset) or not all(
        isinstance(platform, str) and platform for platform in expected_platforms
    ):
        raise ValueError("expected_platforms must be a frozenset of non-empty platform keys")

    parser = _TreeBuilder()
    parser.feed(html)
    root = parser.root
    player_mains = [node for node in root.descendants("main") if "player-page" in node.classes]
    if len(player_mains) != 1:
        raise InvalidPlayerPageError(f"Expected one main.player-page element; found {len(player_mains)}")

    candidate_boxes = [
        node for node in player_mains[0].descendants("div")
        if "price-box" in node.classes and "price-box-original-player" in node.classes
    ]
    if not candidate_boxes:
        if _explicitly_unavailable(player_mains[0]):
            raise MarketUnavailableError("Player page explicitly indicates that market data is unavailable")
        raise SchemaChangedError("No original-player market boxes are present and no unavailable marker was found")

    parsed_boxes: dict[str, _Node] = {}
    ids: set[int] = set()
    for box in candidate_boxes:
        platform = _box_platform(box)
        if platform in parsed_boxes:
            raise DuplicatePriceBoxError(f"Multiple original-player price boxes found for platform {platform!r}")
        data_id = box.attrs.get("data-id")
        if data_id is None or not data_id.isdecimal():
            raise SchemaChangedError(f"Missing numeric data-id on {platform} player price box")
        ids.add(int(data_id))
        parsed_boxes[platform] = box

    if len(ids) != 1:
        raise SchemaChangedError(f"Player price boxes disagree on data-id: {sorted(ids)}")
    player_id = ids.pop()
    if expected_player_id is not None and player_id != expected_player_id:
        raise IdentityMismatchError(
            f"Expected FUTBIN player ID {expected_player_id}, found {player_id}"
        )

    markets: dict[str, FutbinMarketData] = {}
    warnings: list[ParseWarning] = []
    for platform, box in parsed_boxes.items():
        try:
            market = _parse_market(box, platform)
        except FutbinPageParseError as error:
            warnings.append(ParseWarning("partial_market", f"{platform}: {error}"))
            continue
        markets[platform] = market
        if market.price_age_seconds is None:
            warnings.append(ParseWarning("unknown_price_age", f"Unrecognized update text for {platform}: {market.price_update_text!r}"))
        if not market.price_range_min <= market.current_lowest_price <= market.price_range_max:
            warnings.append(
                ParseWarning(
                    "price_outside_range",
                    f"{platform} current price {market.current_lowest_price} is outside "
                    f"{market.price_range_min}-{market.price_range_max}",
                )
            )

    if not markets:
        if _explicitly_unavailable(player_mains[0]):
            raise MarketUnavailableError("Player page explicitly indicates that market data is unavailable")
        raise PartialMarketError("Market boxes were found, but none contained a complete parseable market")

    for platform in sorted(expected_platforms - markets.keys()):
        warnings.append(ParseWarning("missing_platform_market", f"No parseable market box found for expected platform {platform!r}"))

    active_breadcrumbs = [
        node for node in root.descendants("li")
        if "breadcrumb" in node.classes and "active" in node.classes
    ]
    player_name: str | None = None
    if len(active_breadcrumbs) == 1:
        name_nodes = [child for child in _direct_children(active_breadcrumbs[0], "div") if child.text().strip()]
        if len(name_nodes) == 1:
            player_name = " ".join(name_nodes[0].text().split()) or None
    if player_name is None:
        warnings.append(ParseWarning("missing_player_name", "Could not identify a player name; player ID remains the identity"))

    return FutbinPlayerPage(player_id, player_name, markets, tuple(warnings))
