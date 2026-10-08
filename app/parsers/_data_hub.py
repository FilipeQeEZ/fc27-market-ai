"""Shared helpers for browser-captured FUTBIN Data Hub HTML."""

from __future__ import annotations

from html.parser import HTMLParser
import json
import re
from typing import Any

from app.parsers._futbin_values import FutbinHtmlParseError, clean_text, parse_coin_value, parse_graph_timestamp


_PAGE_ASSIGNMENT = re.compile(r"\bvar\s+page\s*=")


class _CanonicalLinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() != "link":
            return
        values = dict(attrs)
        rel = clean_text(values.get("rel") or "").casefold()
        href = values.get("href")
        if "canonical" in rel.split() and href:
            self.urls.append(href)


def extract_page_json(html: str) -> dict[str, Any]:
    if not isinstance(html, str) or not html.strip():
        raise FutbinHtmlParseError("Data Hub HTML input must be a non-empty string")
    matches = list(_PAGE_ASSIGNMENT.finditer(html))
    if len(matches) != 1:
        raise FutbinHtmlParseError(f"Expected exactly one `var page =` assignment, found {len(matches)}")
    start = html.find("{", matches[0].end())
    if start < 0:
        raise FutbinHtmlParseError("`var page =` does not contain a JSON object")
    try:
        value, _ = json.JSONDecoder().raw_decode(html[start:])
    except json.JSONDecodeError as exc:
        raise FutbinHtmlParseError(f"Malformed `var page` JSON: {exc.msg}") from exc
    if not isinstance(value, dict):
        raise FutbinHtmlParseError("`var page` JSON must be an object")
    return value


def extract_canonical_url(html: str) -> str:
    parser = _CanonicalLinkParser()
    parser.feed(html)
    parser.close()
    if len(parser.urls) != 1:
        raise FutbinHtmlParseError(f"Expected exactly one canonical URL, found {len(parser.urls)}")
    return parser.urls[0]


def require_mapping(value: object, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise FutbinHtmlParseError(f"{field} must be an object")
    return value


def require_list(value: object, field: str) -> list[Any]:
    if not isinstance(value, list):
        raise FutbinHtmlParseError(f"{field} must be a list")
    return value


def require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise FutbinHtmlParseError(f"{field} must be a non-empty string")
    return value


def require_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FutbinHtmlParseError(f"{field} must be numeric")
    numeric = float(value)
    if not (numeric == numeric and abs(numeric) != float("inf")):
        raise FutbinHtmlParseError(f"{field} must be finite")
    return numeric


def require_positive_number(value: object, field: str) -> float:
    numeric = require_number(value, field)
    if numeric <= 0:
        raise FutbinHtmlParseError(f"{field} must be greater than zero")
    return numeric


def require_bool(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise FutbinHtmlParseError(f"{field} must be boolean")
    return value


def require_platform_mapping(value: object, field: str) -> dict[str, Any]:
    mapping = require_mapping(value, field)
    if set(mapping) != {"pc", "ps"}:
        raise FutbinHtmlParseError(f"{field} must contain exactly pc and ps platforms")
    return mapping


def parse_required_coin(value: object, field: str) -> int:
    text = require_text(value, f"{field} text")
    try:
        parsed = parse_coin_value(text)
    except FutbinHtmlParseError as exc:
        raise FutbinHtmlParseError(f"{field}: {exc}") from exc
    if parsed is None or parsed <= 0:
        raise FutbinHtmlParseError(f"{field} must be greater than zero")
    return parsed


def parse_source_timestamp(value: object, field: str, *, captured_at) -> Any:
    try:
        return parse_graph_timestamp(value, reference_time=captured_at)
    except (ValueError, FutbinHtmlParseError) as exc:
        raise FutbinHtmlParseError(f"Invalid {field}: {exc}") from exc
