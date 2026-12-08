#!/usr/bin/env python3
"""Audit every local asset/page reference in the generated static preview."""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

SKIP_SCHEMES = {"http", "https", "data", "mailto", "tel", "javascript", "blob", "about"}


class PreviewReferenceAudit(HTMLParser):
    def __init__(self, page: Path, root: Path) -> None:
        super().__init__()
        self.page = page
        self.root = root
        self.references: list[tuple[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "script":
            value = values.get("src")
            kind = "script"
        elif tag in {"img", "source", "video", "audio", "iframe"}:
            value = values.get("src")
            kind = tag
        elif tag == "link":
            value = values.get("href")
            rel = (values.get("rel") or "link").lower()
            kind = "link (" + rel + ")"
        else:
            return
        if value:
            self.references.append((kind, value))

        # Responsive images may use srcset without a fallback src.
        if tag in {"img", "source"} and values.get("srcset"):
            for candidate in values["srcset"].split(","):
                url = candidate.strip().split()[0] if candidate.strip() else ""
                if url:
                    self.references.append((tag + " srcset", url))


def _resolve_local_reference(page: Path, root: Path, value: str) -> Path | None:
    parsed = urlsplit(value.strip())
    if parsed.scheme.lower() in SKIP_SCHEMES or parsed.netloc:
        return None
    if not parsed.path:
        return None
    decoded = unquote(parsed.path)
    if decoded.startswith("/"):
        target = (root / decoded.lstrip("/")).resolve()
    else:
        target = (page.parent / decoded).resolve()
    if not target.is_relative_to(root):
        return target
    return target


def _audit_css_urls(css_path: Path, root: Path) -> list[str]:
    problems: list[str] = []
    css = css_path.read_text(encoding="utf-8", errors="replace")
    for match in re.finditer(r"url\(\s*(['\"]?)(.*?)\1\s*\)", css, re.IGNORECASE):
        value = match.group(2).strip()
        if not value or value.startswith("#"):
            continue
        target = _resolve_local_reference(css_path, root, value)
        if target is not None and (not target.is_relative_to(root) or not target.is_file()):
            problems.append(f"{css_path.relative_to(root)}: missing CSS asset {value}")
    return problems


def audit_preview(root: Path) -> tuple[int, list[str]]:
    root = root.resolve()
    pages = sorted(root.rglob("*.html"))
    if not pages:
        raise ValueError("No generated HTML pages were found.")

    problems: list[str] = []
    css_files: set[Path] = set()
    for page in pages:
        parser = PreviewReferenceAudit(page, root)
        parser.feed(page.read_text(encoding="utf-8"))
        for kind, value in parser.references:
            target = _resolve_local_reference(page, root, value)
            if target is None:
                continue
            if not target.is_relative_to(root) or not target.is_file():
                problems.append(f"{page.relative_to(root)}: missing {kind} {value}")
            elif kind.startswith("link") and target.suffix.lower() == ".css":
                css_files.add(target)

    for css_path in sorted(css_files):
        problems.extend(_audit_css_urls(css_path, root))
    return len(pages), problems


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: audit_preview_stylesheets.py PREVIEW_ROOT", file=sys.stderr)
        return 2
    root = Path(sys.argv[1]).resolve()
    try:
        page_count, problems = audit_preview(root)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"Preview asset audit failed: {exc}", file=sys.stderr)
        return 1
    if problems:
        for problem in problems:
            print(f"Preview asset audit failed: {problem}", file=sys.stderr)
        return 1
    print(f"Verified local assets and links on {page_count} generated pages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
