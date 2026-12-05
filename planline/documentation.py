"""Browse and render the files maintained under the repository docs/ directory."""

from __future__ import annotations

import html
import mimetypes
import posixpath
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import markdown
from markdown.extensions.toc import slugify, unique

SUPPORTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
SUPPORTED_CODE_SUFFIXES = {
    ".py", ".js", ".mjs", ".cjs", ".css", ".html", ".htm", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".cfg", ".txt", ".csv", ".tsv", ".sh",
    ".bash", ".bat", ".cmd", ".ps1", ".xml", ".cs", ".sql", ".gitignore",
    ".md", ".markdown",
}


def _kind(path: str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in {".md", ".markdown"}:
        return "markdown"
    if suffix == ".pdf":
        return "pdf"
    if suffix in SUPPORTED_IMAGE_SUFFIXES:
        return "image"
    if suffix in SUPPORTED_CODE_SUFFIXES:
        return "source"
    return "download"


def _human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _title_for(path: Path, kind: str) -> str:
    if kind == "markdown":
        try:
            for line in path.read_text(encoding="utf-8").splitlines()[:30]:
                match = re.match(r"^#\s+(.+?)\s*#*\s*$", line)
                if match:
                    return match.group(1).strip()
        except (OSError, UnicodeError):
            pass
    return path.stem.replace("_", " ").replace("-", " ").strip().title()


def discover_documents(docs_root: Path) -> list[dict[str, Any]]:
    """Return a stable catalogue of every non-hidden file under docs_root."""
    root = Path(docs_root).resolve()
    if not root.is_dir():
        return []
    documents: list[dict[str, Any]] = []
    for source in sorted(root.rglob("*"), key=lambda item: item.as_posix().casefold()):
        # Do not follow symlinks: a docs entry must never expose files outside
        # the documentation tree through titles, sizes, previews or downloads.
        if source.is_symlink() or not source.is_file():
            continue
        resolved_source = source.resolve()
        if not resolved_source.is_relative_to(root):
            continue
        relative = source.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        path = relative.as_posix()
        # Retained only as a source compatibility file for the trusted legacy
        # Pages builder; it must not appear in the actual Documentation library.
        if path == "PLANLINE_ARCHITECTURE.md":
            continue
        kind = _kind(path)
        if path.startswith("archive/"):
            group = "Archived references"
        elif kind == "image":
            group = "Images and examples"
        elif kind == "download":
            group = "Files and attachments"
        else:
            group = "Guides and technical references"
        try:
            size = source.stat().st_size
        except OSError:
            size = 0
        documents.append({
            "path": path,
            "title": _title_for(source, kind),
            "kind": kind,
            "group": group,
            "size": size,
            "size_label": _human_size(size),
            "suffix": source.suffix.lower().lstrip(".") or "file",
        })
    return documents


def _page_path(path: str) -> str:
    return f"documentation/{quote(path, safe='/')}.html"


def _rewrite_markdown_links(
    rendered: str,
    *,
    current_path: str,
    known_paths: set[str],
    static_site: bool,
    current_output_path: str,
) -> str:
    """Rewrite links to other docs so Markdown references open the right viewer."""
    current_parent = posixpath.dirname(current_path)

    def replace(match: re.Match[str]) -> str:
        attribute, raw_url = match.group(1), html.unescape(match.group(2))
        parts = urlsplit(raw_url)
        if (
            not parts.path
            or parts.scheme
            or parts.netloc
            or parts.path.startswith(("/", "data:"))
        ):
            return match.group(0)
        decoded_path = unquote(parts.path)
        target = posixpath.normpath(posixpath.join(current_parent, decoded_path))
        if target.startswith("../") or target == "..":
            return match.group(0)
        if target not in known_paths:
            return match.group(0)

        if _kind(target) == "markdown":
            destination = _page_path(target)
        else:
            destination = f"docs/{quote(target, safe='/')}"

        if static_site:
            link = posixpath.relpath(destination, posixpath.dirname(current_output_path) or ".")
        else:
            link = (
                f"/documentation/{quote(target, safe='/')}"
                if _kind(target) == "markdown"
                else f"/docs/{quote(target, safe='/')}"
            )
        rewritten = urlunsplit(("", "", link, parts.query, parts.fragment))
        return f'{attribute}="{html.escape(rewritten, quote=True)}"'

    return re.sub(r'\b(href|src)="([^"]*)"', replace, rendered)


def _document_catalog_html(
    documents: list[dict[str, Any]],
    *,
    static_site: bool,
    current_output_path: str,
) -> str:
    """Render compact document rows for secondary library sections."""
    rows: list[str] = []
    for item in documents:
        if static_site:
            destination = posixpath.relpath(
                _page_path(item["path"]),
                posixpath.dirname(current_output_path) or ".",
            )
        else:
            destination = f"/documentation/{quote(item['path'], safe='/')}"
        search_text = " ".join(
            (str(item["title"]), str(item["path"]), str(item["kind"]))
        ).casefold()
        rows.append(
            f'<a class="documentation-file" href="{html.escape(destination, quote=True)}" '
            f'data-search="{html.escape(search_text, quote=True)}">'
            f'<span class="documentation-file-icon" aria-hidden="true">{_file_symbol(item["kind"])}</span>'
            f'<span class="documentation-file-name"><strong>{html.escape(item["title"])}</strong>'
            f'<small>{html.escape(item["path"])}</small></span>'
            f'<span class="documentation-file-meta"><span class="documentation-type">{html.escape(item["suffix"].upper())}</span>'
            f'<small>{html.escape(item["size_label"])}</small></span>'
            f'<span class="documentation-file-arrow" aria-hidden="true">↗</span></a>'
        )
    return '<div class="documentation-file-list">' + "".join(rows) + "</div>"


def _file_symbol(kind: str) -> str:
    return {
        "markdown": "¶",
        "source": "{ }",
        "pdf": "PDF",
        "image": "▧",
        "download": "↓",
    }.get(kind, "•")

def _navigation(
    *,
    asset_prefix: str,
    home_href: str,
    drawing_href: str,
    ocr_href: str,
    settings_href: str,
    documentation_href: str,
) -> str:
    """Render the shared workspace navigation without a separate Architecture tab."""
    return f"""
  <a class="skip-link" href="#mainContent">Skip to content</a>
  <header class="topbar">
    <a class="brand" href="{home_href}" aria-label="Planline dashboard"><img class="brand-mark" src="{asset_prefix}icon.svg" alt=""><span>planline<span class="brand-dot">.</span></span></a>
    <button class="nav-menu-toggle" type="button" aria-label="Open navigation" aria-expanded="false" aria-controls="primaryNavigation"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M4 12h16M4 17h16"/></svg></button>
    <nav class="top-links" id="primaryNavigation" aria-label="Primary navigation">
      <a class="repo-link" href="{home_href}">Projects</a>
      <a class="repo-link" href="{drawing_href}">Drawing</a>
      <a class="repo-link" href="{ocr_href}">OCR Studio</a>
      <a class="repo-link" href="{settings_href}">Settings</a>
      <a class="repo-link active" href="{documentation_href}" aria-current="page">Documentation</a>
      <button id="themeToggle" class="toolbar-button theme-toggle" type="button" aria-label="Switch to light theme" title="Switch to light theme" aria-pressed="false">
        <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M20.2 15.1A8.5 8.5 0 0 1 8.9 3.8 8.7 8.7 0 1 0 20.2 15.1Z"/></svg>
      </button>
    </nav>
    <div class="top-meta"><span class="local-dot" aria-hidden="true"></span><span>Local desktop app</span><span class="divider" aria-hidden="true">/</span> Documentation</div>
  </header>
"""

def _page_shell(
    *,
    title: str,
    asset_prefix: str,
    home_href: str,
    drawing_href: str,
    ocr_href: str,
    settings_href: str,
    documentation_href: str,
    architecture_href: str,
    body: str,
    description: str = "Planline documentation, technical references and supporting files.",
) -> str:
    preview_script = f'<script src="{asset_prefix}preview.js?v=20261201-docs-navbar-v2" defer></script>' if asset_prefix != "/" else ""
    stylesheet_href = f"{asset_prefix}planline-ui.css?v=20261202-docs-shell-v1" if asset_prefix != "/" else f"{asset_prefix}planline-ui.css"
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="dark light">
  <meta name="theme-color" content="#10171e">
  <meta name="description" content="{html.escape(description, quote=True)}">
  <title>{html.escape(title)} — Planline</title>
  <link rel="icon" type="image/svg+xml" href="{asset_prefix}icon.svg">
  <link rel="stylesheet" href="{stylesheet_href}">
  <script>
    (() => {{
      try {{
        const saved = localStorage.getItem("planline-theme-v2");
        document.documentElement.dataset.theme = saved === "light" ? "light" : "dark";
      }} catch (_) {{
        document.documentElement.dataset.theme = "dark";
      }}
    }})();
  </script>
  <script src="{asset_prefix}theme.js" defer></script>
  {preview_script}
  <script>
    (() => {{
      const root = document.documentElement;
      const syncOffset = () => {{
        const compactHeader = window.matchMedia("(max-width: 760px)").matches;
        const header = document.querySelector(".topbar");
        const headerHeight = compactHeader && header ? header.getBoundingClientRect().height : 0;
        root.style.setProperty("--docs-anchor-offset", Math.ceil(headerHeight + 28) + "px");
      }};
      document.addEventListener("DOMContentLoaded", () => {{
        syncOffset();
        const header = document.querySelector(".topbar");
        if (header && "ResizeObserver" in window) new ResizeObserver(syncOffset).observe(header);
      }}, {{ once: true }});
      window.addEventListener("resize", syncOffset, {{ passive: true }});
    }})();
  </script>
</head>
<body class="documentation-page" data-page="documentation">
{_navigation(asset_prefix=asset_prefix, home_href=home_href, drawing_href=drawing_href, ocr_href=ocr_href, settings_href=settings_href, documentation_href=documentation_href)}
{body}
</body>
</html>
"""


def render_documentation_index(
    documents: list[dict[str, Any]],
    *,
    static_site: bool = False,
    current_output_path: str = "documentation/index.html",
    asset_prefix: str = "/",
    home_href: str = "/",
    drawing_href: str = "/drawing",
    ocr_href: str = "/ocr",
    settings_href: str = "/settings",
    documentation_href: str = "/documentation",
    architecture_href: str = "/documentation/ARCHITECTURE.md",
) -> str:
    """Render a guide-first documentation library with supporting files collapsed."""
    featured_descriptions = {
        "DRAWING_WORKSPACE_GUIDE.md": "Import a plan, review candidates and work through dimension checks.",
        "DESKTOP_APP_AND_STATIC_PREVIEW.md": "What runs in the installed app and what the Pages preview cannot do.",
        "OCR_DATASET_QUALITY.md": "Crop labels, dataset splits and quality checks for OCR work.",
    }
    by_path = {str(item["path"]): item for item in documents}
    featured_paths = [path for path in featured_descriptions if path in by_path]

    def destination(item: dict[str, Any]) -> str:
        if static_site:
            return posixpath.relpath(
                _page_path(str(item["path"])),
                posixpath.dirname(current_output_path) or ".",
            )
        return f"/documentation/{quote(str(item['path']), safe='/')}"

    featured_cards: list[str] = []
    for path in featured_paths:
        item = by_path[path]
        search_text = " ".join((str(item["title"]), path, "guide", featured_descriptions[path])).casefold()
        featured_cards.append(
            f'<a class="docs-featured-card" href="{html.escape(destination(item), quote=True)}" '
            f'data-search="{html.escape(search_text, quote=True)}">'
            f'<span class="docs-featured-kicker">GUIDE</span>'
            f'<strong>{html.escape(str(item["title"]))}</strong>'
            f'<span>{html.escape(featured_descriptions[path])}</span>'
            f'<span class="docs-featured-arrow" aria-hidden="true">↗</span></a>'
        )

    featured_set = set(featured_paths)
    guide_documents = [
        item for item in documents
        if item["kind"] == "markdown"
        and not str(item["path"]).startswith("archive/")
        and str(item["path"]) not in featured_set
    ]
    supporting_documents = [
        item for item in documents
        if not str(item["path"]).startswith("archive/")
        and str(item["path"]) not in featured_set
        and item not in guide_documents
    ]
    archived_documents = [
        item for item in documents if str(item["path"]).startswith("archive/")
    ]

    guides_html = _document_catalog_html(
        guide_documents, static_site=static_site, current_output_path=current_output_path
    )
    supporting_html = _document_catalog_html(
        supporting_documents, static_site=static_site, current_output_path=current_output_path
    )
    archive_html = _document_catalog_html(
        archived_documents, static_site=static_site, current_output_path=current_output_path
    )

    details_sections: list[str] = []
    if supporting_documents:
        details_sections.append(
            f'<details class="documentation-details">'
            f'<summary><span>Examples and supporting files</span><small>{len(supporting_documents)} items</small></summary>'
            f'{supporting_html}</details>'
        )
    if archived_documents:
        details_sections.append(
            f'<details class="documentation-details">'
            f'<summary><span>Archived material</span><small>{len(archived_documents)} items</small></summary>'
            f'{archive_html}</details>'
        )

    body = f"""
  <main class="documentation-hub" id="mainContent">
    <section class="documentation-hero">
      <p class="eyebrow">PLANLINE / GUIDES</p>
      <h1>Documentation<span>.</span></h1>
      <p>Practical guides and technical references for the Planline desktop app.</p>
      <div class="documentation-search" role="search">
        <label for="documentationSearch">Search documentation</label>
        <div class="documentation-search-control">
          <input id="documentationSearch" type="search" placeholder="Search guides, topics and filenames" autocomplete="off" aria-controls="documentationFeatured documentationGuides documentationSecondary">
          <kbd aria-hidden="true">/</kbd>
          <button id="documentationSearchClear" type="button" hidden>Clear</button>
        </div>
        <span id="documentationResultCount" role="status" aria-live="polite">{len(documents)} items</span>
      </div>
    </section>

    <section class="documentation-library-section" aria-labelledby="documentationStartTitle">
      <div class="documentation-section-heading">
        <div><p class="eyebrow">GET ORIENTED</p><h2 id="documentationStartTitle">Start here</h2></div>
        <span>{len(featured_cards)} essential guides</span>
      </div>
      <div class="docs-featured-grid" id="documentationFeatured">{"".join(featured_cards)}</div>
    </section>

    <section class="documentation-library-section" aria-labelledby="documentationGuidesTitle">
      <div class="documentation-section-heading">
        <div><p class="eyebrow">REFERENCE</p><h2 id="documentationGuidesTitle">More guides</h2></div>
        <span>{len(guide_documents)} guides</span>
      </div>
      <div class="documentation-guide-list" id="documentationGuides">{guides_html}</div>
    </section>

    <section class="documentation-secondary" id="documentationSecondary" aria-label="Supporting documentation">
      {"".join(details_sections)}
    </section>

    <p class="documentation-empty-state" id="documentationEmptyState" role="status" hidden>No matching documentation. Try another search or clear the filter.</p>
    <footer class="documentation-footer"><span>PLANLINE · DOCUMENTATION</span><span><a href="https://github.com/marlucool/floorplan-digitizer/tree/main/docs" target="_blank" rel="noreferrer">Source files on GitHub ↗</a></span></footer>
  </main>
  <script>
    (() => {{
      const input = document.querySelector("#documentationSearch");
      const clearButton = document.querySelector("#documentationSearchClear");
      const searchable = [...document.querySelectorAll(".documentation-hub [data-search]")];
      const details = [...document.querySelectorAll(".documentation-details")];
      const counter = document.querySelector("#documentationResultCount");
      const empty = document.querySelector("#documentationEmptyState");
      const featuredSection = document.querySelector("#documentationFeatured")?.closest("section");
      const guidesSection = document.querySelector("#documentationGuides")?.closest("section");
      const initialCount = searchable.length;
      const applyFilter = () => {{
        const query = input.value.trim().toLowerCase();
        let visible = 0;
        for (const item of searchable) {{
          const shown = !query || item.dataset.search.includes(query);
          item.hidden = !shown;
          if (shown) visible += 1;
        }}
        for (const section of details) {{
          const hasMatch = Boolean(section.querySelector(".documentation-file:not([hidden])"));
          section.hidden = !hasMatch;
          if (query && hasMatch) section.open = true;
          else if (!query) section.open = false;
        }}
        for (const section of [featuredSection, guidesSection]) {{
          if (!section) continue;
          section.hidden = !section.querySelector("[data-search]:not([hidden])");
        }}
        if (counter) counter.textContent = query ? visible + " results" : initialCount + " items";
        if (empty) empty.hidden = visible > 0;
        if (clearButton) clearButton.hidden = !query;
      }};
      input?.addEventListener("input", applyFilter);
      clearButton?.addEventListener("click", () => {{
        input.value = "";
        applyFilter();
        input.focus();
      }});
      document.addEventListener("keydown", event => {{
        const target = event.target;
        const typing = target instanceof HTMLElement &&
          (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
        if (event.key === "/" && !typing && !event.metaKey && !event.ctrlKey && !event.altKey) {{
          event.preventDefault();
          input.focus();
        }} else if (event.key === "Escape" && document.activeElement === input) {{
          input.value = "";
          applyFilter();
          input.blur();
        }}
      }});
    }})();
  </script>
"""
    return _page_shell(
        title="Documentation",
        asset_prefix=asset_prefix,
        home_href=home_href,
        drawing_href=drawing_href,
        ocr_href=ocr_href,
        settings_href=settings_href,
        documentation_href=documentation_href,
        architecture_href=architecture_href,
        body=body,
        description="Practical Planline guides, engineering references and supporting files.",
    )

def _add_heading_ids_and_render_toc(rendered_html: str) -> tuple[str, str]:
    """Ensure stable heading anchors, then build the sidebar TOC from those IDs."""
    heading_pattern = re.compile(
        r'<h([1-6])([^>]*)>(.*?)</h[1-6]>',
        re.IGNORECASE | re.DOTALL,
    )
    used_ids: set[str] = set()
    entries: list[str] = []

    def add_heading(match: re.Match[str]) -> str:
        level_text, attributes, inner_html = match.groups()
        level = int(level_text)
        label = re.sub(r"<[^>]+>", " ", inner_html)
        label = re.sub(r"\s+", " ", html.unescape(label)).strip()

        existing = re.search(r'\bid="([^"]+)"', attributes, re.IGNORECASE)
        if existing:
            anchor_id = unique(existing.group(1), used_ids)
            if anchor_id != existing.group(1):
                attributes = re.sub(
                    r'\bid="[^"]+"',
                    f'id="{html.escape(anchor_id, quote=True)}"',
                    attributes,
                    count=1,
                    flags=re.IGNORECASE,
                )
        else:
            base_id = slugify(label, "-") or f"section-{level}"
            anchor_id = unique(base_id, used_ids)
            attributes = attributes.rstrip() + f' id="{html.escape(anchor_id, quote=True)}"'

        if 2 <= level <= 4 and label:
            entries.append(
                f'<li class="documentation-toc-level-{level}">'
                f'<a href="#{html.escape(anchor_id, quote=True)}">{html.escape(label)}</a></li>'
            )
        return f"<h{level_text}{attributes}>{inner_html}</h{level_text}>"

    rendered = heading_pattern.sub(add_heading, rendered_html)
    toc = (
        '<ul class="documentation-toc-list">' + "".join(entries) + "</ul>"
        if entries
        else ""
    )
    return rendered, toc


def render_document_page(
    document: dict[str, Any],
    content: bytes,
    documents: list[dict[str, Any]],
    *,
    static_site: bool = False,
    current_output_path: str,
    asset_prefix: str,
    home_href: str,
    drawing_href: str,
    ocr_href: str,
    settings_href: str,
    documentation_href: str,
    architecture_href: str = "/architecture",
) -> str:
    """Render a focused article reader without repeating the document catalogue."""
    path = str(document["path"])
    kind = str(document["kind"])
    known_paths = {str(item["path"]) for item in documents}
    title = str(document["title"])
    body_content = ""
    toc_html = ""

    if kind == "markdown":
        parser = markdown.Markdown(
            extensions=["fenced_code", "tables", "toc", "sane_lists"],
            extension_configs={"toc": {"toc_depth": "2-4"}},
        )
        markdown_source = content.decode("utf-8-sig")
        rendered = parser.convert(markdown_source)
        first_h1 = re.search(r"<h1\b[^>]*>(.*?)</h1>", rendered, flags=re.IGNORECASE | re.DOTALL)
        if first_h1:
            heading_text = re.sub(r"<[^>]+>", " ", first_h1.group(1))
            heading_text = re.sub(r"\s+", " ", html.unescape(heading_text)).strip()
            if heading_text.casefold() == title.strip().casefold():
                rendered = rendered[:first_h1.start()] + rendered[first_h1.end():]
        rendered, toc_html = _add_heading_ids_and_render_toc(rendered)
        rendered = _rewrite_markdown_links(
            rendered,
            current_path=path,
            known_paths=known_paths,
            static_site=static_site,
            current_output_path=current_output_path,
        )
        body_content = rendered
    elif kind == "image":
        mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
        raw_href = f"docs/{quote(path, safe='/')}" if static_site else f"/docs/{quote(path, safe='/')}"
        if static_site:
            raw_href = posixpath.relpath(raw_href, posixpath.dirname(current_output_path) or ".")
        body_content = (
            f'<figure class="documentation-image"><img src="{html.escape(raw_href, quote=True)}" '
            f'alt="{html.escape(title, quote=True)}" loading="lazy"><figcaption>{html.escape(path)} · {html.escape(mime)}</figcaption></figure>'
        )
    elif kind == "pdf":
        raw_href = f"docs/{quote(path, safe='/')}" if static_site else f"/docs/{quote(path, safe='/')}"
        if static_site:
            raw_href = posixpath.relpath(raw_href, posixpath.dirname(current_output_path) or ".")
        body_content = (
            f'<div class="documentation-pdf"><iframe src="{html.escape(raw_href, quote=True)}" title="{html.escape(title, quote=True)}"></iframe></div>'
            f'<p><a href="{html.escape(raw_href, quote=True)}" target="_blank" rel="noreferrer">Open PDF in a new tab ↗</a></p>'
        )
    elif kind == "source":
        try:
            source = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            source = ""
        if source:
            body_content = f'<pre class="documentation-code"><code>{html.escape(source)}</code></pre>'
        else:
            body_content = '<p>This file cannot be displayed as UTF-8 text. Use the download link below.</p>'
    else:
        raw_href = f"docs/{quote(path, safe='/')}" if static_site else f"/docs/{quote(path, safe='/')}"
        if static_site:
            raw_href = posixpath.relpath(raw_href, posixpath.dirname(current_output_path) or ".")
        body_content = (
            f'<p>This file type is provided as a downloadable attachment.</p>'
            f'<p><a class="documentation-download" href="{html.escape(raw_href, quote=True)}" download>Download {html.escape(Path(path).name)} ↓</a></p>'
        )

    source_href = f"docs/{quote(path, safe='/')}" if static_site else f"/docs/{quote(path, safe='/')}"
    if static_site:
        source_href = posixpath.relpath(source_href, posixpath.dirname(current_output_path) or ".")
    source_link_attributes = (
        "download"
        if kind in {"source", "download"}
        else 'target="_blank" rel="noreferrer"'
    )
    source_link_label = (
        "Download original source ↓"
        if kind in {"source", "download"}
        else "Open original file ↗"
    )

    outline = (
        '<aside class="documentation-outline" aria-label="On this page">'
        '<details open><summary>On this page</summary>'
        f'<nav aria-label="Section links">{toc_html}</nav></details></aside>'
        if toc_html else ""
    )
    grid_class = "documentation-reading-grid has-outline" if toc_html else "documentation-reading-grid"

    body = f"""
  <main class="documentation-reading-shell" id="mainContent">
    <nav class="documentation-breadcrumbs" aria-label="Breadcrumb">
      <a href="{documentation_href}">Documentation</a>
      <span aria-hidden="true">/</span>
      <span aria-current="page">{html.escape(title)}</span>
    </nav>
    <div class="{grid_class}">
      <article class="documentation-article">
        <header class="documentation-article-heading">
          <p class="eyebrow">{html.escape(str(document["group"]).upper())} / {html.escape(str(document["suffix"]).upper())}</p>
          <h1>{html.escape(title)}</h1>
          <p class="documentation-path">{html.escape(path)} <span aria-hidden="true">·</span> {html.escape(str(document["size_label"]))}</p>
          <a class="documentation-source-link" href="{html.escape(source_href, quote=True)}" {source_link_attributes}>{source_link_label}</a>
        </header>
        <div class="documentation-prose">{body_content}</div>
        <footer class="documentation-article-footer"><a href="{documentation_href}">← All documentation</a></footer>
      </article>
      {outline}
    </div>
  </main>
  <script>
    (() => {{
      const outline = document.querySelector(".documentation-outline details");
      if (outline && window.matchMedia("(max-width: 1220px)").matches) outline.removeAttribute("open");
    }})();
  </script>
"""
    return _page_shell(
        title=title,
        asset_prefix=asset_prefix,
        home_href=home_href,
        drawing_href=drawing_href,
        ocr_href=ocr_href,
        settings_href=settings_href,
        documentation_href=documentation_href,
        architecture_href=architecture_href,
        body=body,
        description=f"Planline documentation: {path}",
    )

def safe_document_path(docs_root: Path, requested_path: str) -> Path:
    """Resolve a requested file without allowing traversal outside docs_root."""
    try:
        root = Path(docs_root).resolve()
        decoded = unquote(requested_path).replace("\\", "/")
        candidate = (root / decoded).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise FileNotFoundError(requested_path)
        return candidate
    except (OSError, ValueError, RuntimeError):
        # Malformed paths (NUL bytes, invalid filesystem names, symlink loops)
        # are ordinary not-found responses, not unhandled server errors.
        raise FileNotFoundError(requested_path) from None
