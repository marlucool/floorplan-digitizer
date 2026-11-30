#!/usr/bin/env python3
"""Fail a static preview build when a generated page references missing local CSS."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import sys


class StylesheetAudit(HTMLParser):
    def __init__(self, page: Path, root: Path) -> None:
        super().__init__()
        self.page = page
        self.root = root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "link":
            return
        values = dict(attrs)
        if values.get("rel") != "stylesheet":
            return
        href = values.get("href") or ""
        if not href or "://" in href or href.startswith(("data:", "#")):
            return
        target = (self.page.parent / href.split("?", 1)[0].split("#", 1)[0]).resolve()
        if not target.is_relative_to(self.root) or not target.is_file():
            raise SystemExit(f"{self.page.relative_to(self.root)}: missing stylesheet {href}")


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: audit_preview_stylesheets.py PREVIEW_ROOT")
    root = Path(sys.argv[1]).resolve()
    pages = sorted(root.rglob("*.html"))
    if not pages:
        raise SystemExit("No generated HTML pages were found.")
    for page in pages:
        StylesheetAudit(page, root).feed(page.read_text(encoding="utf-8"))
    print(f"Verified stylesheet links on {len(pages)} generated pages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
