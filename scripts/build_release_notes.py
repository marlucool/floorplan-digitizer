"""Build the curated Markdown body for one Planline GitHub Release.

The release tag must be named planline-vX.Y.Z and CHANGELOG.md must contain a
matching level-two heading, for example: ## [1.2.3] - 2026-12-01.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TAG_PATTERN = re.compile(r"^planline-v(?P<version>\d+(?:\.\d+){1,3})$")
HEADING_PATTERN = re.compile(r"^## \[(?P<version>\d+(?:\.\d+){1,3})\](?:\s+-\s+.*)?\s*$")
MIN_PARAGRAPH_CHARS = 45
MIN_PARAGRAPHS = 2
MIN_BODY_CHARS = 140


class ReleaseNotesError(ValueError):
    """The requested release does not have a usable narrative changelog entry."""


def extract_release_notes(changelog: str, tag: str) -> str:
    match = TAG_PATTERN.fullmatch(tag.strip())
    if not match:
        raise ReleaseNotesError(
            f"Invalid release tag {tag!r}; expected planline-vX.Y.Z."
        )
    version = match.group("version")
    lines = changelog.splitlines()
    start: int | None = None
    end = len(lines)

    fence: tuple[str, int] | None = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if fence is not None:
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= fence[1]
                and not marker.group(2).strip()
            ):
                fence = None
            continue
        if marker:
            fence = (marker.group(1)[0], len(marker.group(1)))
            continue
        heading = HEADING_PATTERN.fullmatch(stripped)
        if not heading:
            continue
        if start is None and heading.group("version") == version:
            start = index + 1
        elif start is not None:
            end = index
            break

    if start is None:
        raise ReleaseNotesError(
            f"CHANGELOG.md has no section for version {version}. "
            f"Add a heading such as '## [{version}] - YYYY-MM-DD'."
        )

    section = lines[start:end]
    paragraphs: list[str] = []
    current: list[str] = []
    fence: tuple[str, int] | None = None
    list_indent: int | None = None

    def flush() -> None:
        if current:
            paragraph = " ".join(part.strip() for part in current).strip()
            if paragraph and not paragraph.startswith(("#", "-", ">", "|")):
                paragraphs.append(paragraph)
            current.clear()

    for line in section:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        marker = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if fence is not None:
            flush()
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= fence[1] and not marker.group(2).strip():
                fence = None
            continue
        if marker:
            flush()
            fence = (marker.group(1)[0], len(marker.group(1)))
            continue
        if not stripped:
            flush()
            continue
        if re.match(r"^(?:[-*+]\s|\d+[.)]\s)", stripped):
            flush()
            list_indent = indent
            continue
        if list_indent is not None:
            if indent > list_indent:
                # Wrapped and nested list content is still part of the list,
                # not explanatory release-note prose.
                continue
            list_indent = None
        if stripped.startswith("#"):
            flush()
            continue
        current.append(stripped)
    flush()

    qualifying = [paragraph for paragraph in paragraphs if len(paragraph) >= MIN_PARAGRAPH_CHARS]
    body = "\n\n".join(paragraphs).strip()
    if len(qualifying) < MIN_PARAGRAPHS or len(body) < MIN_BODY_CHARS:
        raise ReleaseNotesError(
            f"Release {version} needs at least {MIN_PARAGRAPHS} explanatory prose "
            f"paragraphs of {MIN_PARAGRAPH_CHARS} characters each (minimum "
            f"{MIN_BODY_CHARS} total characters). PR titles and bullet-only notes are not accepted."
        )
    return body + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag", help="Release tag, e.g. planline-v0.1.3")
    parser.add_argument("--changelog", type=Path, default=Path("CHANGELOG.md"))
    parser.add_argument("--output", type=Path, help="Write notes to this path; stdout if omitted.")
    args = parser.parse_args(argv)
    try:
        content = args.changelog.read_text(encoding="utf-8")
        notes = extract_release_notes(content, args.tag)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(notes, encoding="utf-8")
        else:
            sys.stdout.write(notes)
    except (OSError, UnicodeError, ReleaseNotesError) as exc:
        print(f"release notes error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
