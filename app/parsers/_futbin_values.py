"""Observed numeric/text conversions shared by FUTBIN HTML parsers."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re

from app.parsers._html import HtmlNode


SOURCE = "futbin"


class FutbinHtmlParseError(ValueError):
    """Fixture does not contain a recognized or internally consistent page shape."""


_PRICE = re.compile(
    r"(?P<number>(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)(?P<suffix>[kKmM]?)"
)
_RELATIVE = re.compile(
    r"(?:(?P<count>[0-9]+)\s*(?P<unit>secs?|seconds?|s|mins?|minutes?|m|hrs?|hours?|h|days?|d)|"
    r"(?P<article>a|an)\s*(?P<single>second|sec|minute|min|hour|hr|day))\s+ago",
    re.IGNORECASE,
)
_AGE_MULTIPLIERS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
}


def clean_text(value: str) -> str:
    return " ".join(value.replace("\xa0", " ").split())


def parse_coin_value(text: str) -> int | None:
    """Parse observed integer/grouped/K/M coin strings; placeholders become None."""
    value = clean_text(text).replace("\u202f", " ")
    if value.casefold() in {"", "-", "–", "—", "unavailable", "n/a", "na"}:
        return None
    value = value.replace(" ", "")
    match = _PRICE.fullmatch(value)
    if match is None:
        raise FutbinHtmlParseError(f"Unsupported coin value format: {text!r}")
    number_text = match.group("number")
    suffix = match.group("suffix").casefold()
    if "." in number_text and not suffix:
        raise FutbinHtmlParseError(f"Unabbreviated decimal coin value is ambiguous: {text!r}")
    if "," in number_text and "." in number_text:
        raise FutbinHtmlParseError(f"Mixed grouped decimal coin value is not an observed format: {text!r}")
    number = Decimal(number_text.replace(",", ""))
    multiplier = Decimal(1_000 if suffix == "k" else 1_000_000 if suffix == "m" else 1)
    normalized = number * multiplier
    if normalized != normalized.to_integral_value():
        raise FutbinHtmlParseError(f"Coin value does not normalize to an integer: {text!r}")
    return int(normalized)


def parse_percent(text: str) -> float | None:
    value = clean_text(text).replace(" ", "")
    match = re.fullmatch(r"(?P<sign>-?)(?P<number>[0-9]+(?:\.[0-9]+)?)%", value)
    if match is None:
        return None
    return float(match.group("number")) * (-1 if match.group("sign") else 1)


def parse_relative_age(text: str | None) -> tuple[str | None, int | None]:
    """Return cleaned raw age text and seconds only for unambiguous relative formats."""
    if text is None:
        return None, None
    raw = clean_text(text)
    normalized = re.sub(r"^updated:\s*", "", raw, flags=re.IGNORECASE)
    if normalized.casefold() in {"just now", "a moment ago"}:
        return raw, 0
    match = _RELATIVE.fullmatch(normalized)
    if match is None:
        return raw, None
    unit = (match.group("unit") or match.group("single") or "").casefold()
    count = int(match.group("count") or 1)
    return raw, count * _AGE_MULTIPLIERS[unit]


def platform_key(node: HtmlNode) -> str | None:
    markers = [
        marker for marker in ("pc", "ps")
        if f"platform-{marker}-only" in node.classes
    ]
    return markers[0] if len(markers) == 1 else None


def parse_player_href(href: str | None) -> tuple[str, str] | None:
    if not href:
        return None
    match = re.search(r"/27/player/([0-9]+)/([^/?#]+)", href)
    if match is None:
        return None
    return match.group(1), href


def parse_iso_date(text: str, label: str) -> date:
    try:
        return date.fromisoformat(clean_text(text))
    except ValueError as error:
        raise FutbinHtmlParseError(f"Invalid {label}: {text!r}") from error


def parse_graph_timestamp(
    value: object,
    *,
    reference_time: datetime | None = None,
    max_history: timedelta = timedelta(days=365 * 25),
    max_future: timedelta = timedelta(days=1),
) -> datetime:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FutbinHtmlParseError(f"Invalid graph timestamp: {value!r}")
    # The fixture uses 13-digit Unix milliseconds, as visible in data-graph-data.
    numeric_value = float(value)
    if (
        not numeric_value.is_integer()
        or numeric_value < 100_000_000_000
        or numeric_value > 100_000_000_000_000
    ):
        raise FutbinHtmlParseError(f"Graph timestamp is outside the supported millisecond range: {value!r}")
    timestamp_seconds = numeric_value / 1000
    try:
        parsed = datetime.fromtimestamp(timestamp_seconds, tz=timezone.utc)
    except (OverflowError, OSError, ValueError) as error:
        raise FutbinHtmlParseError(f"Invalid graph timestamp: {value!r}") from error
    if reference_time is not None:
        if reference_time.tzinfo is None or reference_time.utcoffset() is None:
            raise ValueError("reference_time must be timezone-aware")
        reference_utc = reference_time.astimezone(timezone.utc)
        if parsed < reference_utc - max_history or parsed > reference_utc + max_future:
            raise FutbinHtmlParseError(
                f"Graph timestamp {parsed.isoformat()} is outside the allowed range around "
                f"{reference_utc.isoformat()}"
            )
    return parsed


