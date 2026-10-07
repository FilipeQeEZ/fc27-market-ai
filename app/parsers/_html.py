"""Small stdlib-only HTML tree helpers shared by the offline parsers."""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Iterable


class HtmlNode:
    def __init__(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tag = tag
        self.attrs = dict(attrs)
        self.children: list[HtmlNode | str] = []

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())

    def text(self) -> str:
        return "".join(child if isinstance(child, str) else child.text() for child in self.children)

    def descendants(self, tag: str | None = None) -> Iterable[HtmlNode]:
        for child in self.children:
            if isinstance(child, HtmlNode):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.descendants(tag)

    def direct_children(self, tag: str | None = None) -> list[HtmlNode]:
        return [child for child in self.children if isinstance(child, HtmlNode) and (tag is None or child.tag == tag)]


class _TreeBuilder(HTMLParser):
    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = HtmlNode("document", [])
        self._stack = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = HtmlNode(tag, attrs)
        self._stack[-1].children.append(node)
        if tag not in self._VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._stack[-1].children.append(HtmlNode(tag, attrs))

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].children.append(data)


def parse_html(html: str) -> HtmlNode:
    if not isinstance(html, str) or not html.strip():
        raise ValueError("HTML input must be a non-empty string")
    parser = _TreeBuilder()
    parser.feed(html)
    parser.close()
    return parser.root


def normalized_text(node: HtmlNode) -> str:
    return " ".join(node.text().split())


def has_classes(node: HtmlNode, *classes: str) -> bool:
    return set(classes).issubset(node.classes)
