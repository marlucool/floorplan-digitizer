"""Build a backend-free, dashboard-first static copy of the Planline UI."""
from __future__ import annotations

import argparse
import posixpath
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from planline.documentation import discover_documents, render_documentation_index, render_document_page

WEB = ROOT / "web"

# The public site and every PR preview enter through index.html (the dashboard).
# The full drawing editor remains available as a separate workspace page.
PAGE_SOURCES = {
    "index.html": "dashboard.html",
    "drawing.html": "index.html",
    "ocr.html": "ocr.html",
    "settings.html": "settings.html",
}
ROUTES = {
    "/dashboard": "index.html",
    "/drawing": "drawing.html",
    "/ocr": "ocr.html",
    "/settings": "settings.html",
    "/architecture": "documentation/ARCHITECTURE.md.html",
    "/documentation": "documentation/index.html",
}
SHARED_ASSETS = ("preview.js",)


def _normalise_brand(html: str) -> str:
    """Make the wordmark and Dashboard nav item return to the site homepage."""
    html = re.sub(
        r'(<a\s+class="brand"[^>]*\bhref=")[^"]*(")',
        r'\1/dashboard\2',
        html,
        count=1,
    )
    return re.sub(
        r'(<a\s+class="repo-link(?: active)?"[^>]*\bhref=")[^"]*(">Dashboard</a>)',
        r'\1/dashboard\2',
        html,
        count=1,
    )


def rewrite_routes(html: str) -> str:
    """Rewrite application routes and root-relative assets for a static site."""
    html = _normalise_brand(html)
    # A bare root link means Drawing in page content; the wordmark was already
    # normalised to /dashboard above.
    html = html.replace('href="/"', 'href="/drawing"')
    for route, target in sorted(ROUTES.items(), key=lambda item: len(item[0]), reverse=True):
        # Preserve in-page anchors when mapping live-app routes to static filenames.
        html = re.sub(
            rf'href="{re.escape(route)}(?P<fragment>#[^"]*)?"',
            lambda match: f'href="{target}{match.group("fragment") or ""}"',
            html,
        )
    html = re.sub(
        r'(href|src)="/([^"]+)"',
        lambda match: f'{match.group(1)}="{match.group(2)}"',
        html,
    )
    return html


def prepare_page(source: Path, destination: Path) -> set[str]:
    """Rewrite one page and return its local stylesheet/script dependencies."""
    html = rewrite_routes(source.read_text(encoding="utf-8"))
    script = re.search(r'<script\s+src="([^"]+\.js)"\s+defer></script>', html)
    if not script:
        raise RuntimeError(f"Could not find the deferred application script in {source.name}.")

    preview_tag = '<script src="preview.js?v=20261201-docs-navbar-v2" defer></script>\n  '
    if 'src="preview.js"' not in html:
        html = html[:script.start()] + preview_tag + html[script.start():]
    destination.write_text(html, encoding="utf-8")

    dependencies: set[str] = set()
    for raw_path in re.findall(r'(?:href|src)="([^"]+)"', html):
        if raw_path.startswith(("http://", "https://", "data:", "#")):
            continue
        path = raw_path.split("?", 1)[0].split("#", 1)[0]
        if path.endswith((".css", ".js", ".svg", ".png", ".webp", ".woff", ".woff2")):
            dependencies.add(path.lstrip("/"))
    dependencies.update(SHARED_ASSETS)
    return dependencies


def build_preview(output_dir: Path) -> Path:
    """Build all workspaces into a root-dashboard site, including nested PR previews."""
    output_dir = Path(output_dir)
    if output_dir.exists():
        if output_dir.is_file():
            raise RuntimeError(f"Preview output path exists as a file: {output_dir}")
        # Only replace a previous successful preview, an interrupted build
        # created by this builder, or an empty directory. Never delete an
        # unrelated non-empty directory passed by mistake.
        if (
            not (output_dir / ".nojekyll").is_file()
            and not (output_dir / ".planline-preview-in-progress").is_file()
            and any(output_dir.iterdir())
        ):
            raise RuntimeError(
                f"Refusing to replace non-empty directory without a preview marker: {output_dir}"
            )
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True)
    (output_dir / ".planline-preview-in-progress").write_text("", encoding="utf-8")

    copied_assets: set[str] = set()
    page_count = 0
    for output_name, source_name in PAGE_SOURCES.items():
        source = WEB / source_name
        if not source.is_file():
            if output_name in {"index.html", "drawing.html"}:
                raise RuntimeError(f"Required workspace page is missing: web/{source_name}")
            continue
        copied_assets.update(prepare_page(source, output_dir / output_name))
        page_count += 1

    expected_pages = {"index.html", "drawing.html"}
    missing_pages = [name for name in expected_pages if not (output_dir / name).is_file()]
    if missing_pages:
        raise RuntimeError(f"Preview is missing required page(s): {', '.join(sorted(missing_pages))}")

    for asset in sorted(copied_assets):
        source = WEB / asset
        target = output_dir / asset
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        elif asset in SHARED_ASSETS:
            raise RuntimeError(f"Required static preview asset is missing: web/{asset}")
        else:
            raise RuntimeError(f"Page references a missing UI asset: web/{asset}")

    docs_root = ROOT / "docs"
    if not docs_root.is_dir():
        raise RuntimeError("Required documentation directory is missing: docs/")

    documents = discover_documents(docs_root)
    if not documents:
        raise RuntimeError("No supported files were found under docs/")

    # Keep original files (images, PDFs, source files and Markdown) available as
    # assets and downloads. Rendered pages are generated separately.
    shutil.copytree(docs_root, output_dir / "docs", dirs_exist_ok=True)
    # Do not publish the compatibility source used only by older Pages tooling.
    (output_dir / "docs" / "PLANLINE_ARCHITECTURE.md").unlink(missing_ok=True)

    documentation_index_path = "documentation/index.html"
    documentation_index = output_dir / documentation_index_path
    documentation_index.parent.mkdir(parents=True, exist_ok=True)

    def relative_to_site_root(current_output_path: str, target: str) -> str:
        relative = posixpath.relpath(target, posixpath.dirname(current_output_path) or ".")
        return relative

    def render_doc_page(document: dict, current_output_path: str) -> str:
        source_path = docs_root / document["path"]
        prefix = relative_to_site_root(current_output_path, ".")
        if prefix == ".":
            prefix = ""
        else:
            prefix = prefix.rstrip("/") + "/"
        return render_document_page(
            document,
            source_path.read_bytes() if document["kind"] in {"markdown", "source"} else b"",
            documents,
            static_site=True,
            current_output_path=current_output_path,
            asset_prefix=prefix,
            home_href=relative_to_site_root(current_output_path, "index.html"),
            drawing_href=relative_to_site_root(current_output_path, "drawing.html"),
            ocr_href=relative_to_site_root(current_output_path, "ocr.html"),
            settings_href=relative_to_site_root(current_output_path, "settings.html"),
            documentation_href=relative_to_site_root(current_output_path, documentation_index_path),
            architecture_href=relative_to_site_root(current_output_path, "documentation/ARCHITECTURE.md.html"),
        )

    documentation_index.write_text(
        render_documentation_index(
            documents,
            static_site=True,
            current_output_path=documentation_index_path,
            asset_prefix="../",
            home_href="../index.html",
            drawing_href="../drawing.html",
            ocr_href="../ocr.html",
            settings_href="../settings.html",
            documentation_href="index.html",
            architecture_href="ARCHITECTURE.md.html",
        ),
        encoding="utf-8",
    )

    for document in documents:
        page_path = f"documentation/{document['path']}.html"
        destination = output_dir / page_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(render_doc_page(document, page_path), encoding="utf-8")

    # Keep the historical static URL as a redirect, not a second architecture viewer.
    (output_dir / "architecture.html").write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="refresh" content="0; url=documentation/ARCHITECTURE.md.html">'
        '<link rel="canonical" href="documentation/ARCHITECTURE.md.html">'
        '<title>Architecture moved — Planline</title></head><body>'
        '<p>Architecture is now part of Documentation. '
        '<a href="documentation/ARCHITECTURE.md.html">Open the architecture overview</a>.</p>'
        '<script>window.location.replace("documentation/ARCHITECTURE.md.html");</script>'
        '</body></html>',
        encoding="utf-8",
    )

    # Preserve the former one-file Architecture article URL without adding it
    # back to the Documentation catalogue.
    legacy_architecture_article = output_dir / "documentation" / "PLANLINE_ARCHITECTURE.md.html"
    legacy_architecture_article.write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="refresh" content="0; url=ARCHITECTURE.md.html">'
        '<link rel="stylesheet" href="../planline-ui.css?v=20261202-docs-shell-v1">'
        '<link rel="icon" type="image/svg+xml" href="../icon.svg">'
        '<link rel="canonical" href="ARCHITECTURE.md.html">'
        '<title>Architecture moved — Planline</title></head><body>'
        '<header class="topbar"><a class="brand" href="../index.html">Planline</a>'
        '<div class="top-meta"><span class="local-dot" aria-hidden="true"></span>'
        '<span>Residential floorplan studio</span></div>'
        '<nav class="top-links" id="primaryNavigation" aria-label="Primary navigation"><a class="repo-link" href="index.html">Documentation</a></nav></header>'
        '<p>Architecture is now part of Documentation. '
        '<a href="ARCHITECTURE.md.html">Open the architecture overview</a>.</p>'
        '<script>window.location.replace("ARCHITECTURE.md.html");</script>'
        '</body></html>',
        encoding="utf-8",
    )

    # Preserve the older directory-style bookmark as well as architecture.html.
    legacy_architecture_dir = output_dir / "architecture.md"
    legacy_architecture_dir.mkdir(parents=True, exist_ok=True)
    (legacy_architecture_dir / "index.html").write_text(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta http-equiv="refresh" content="0; url=../documentation/ARCHITECTURE.md.html">'
        '<link rel="canonical" href="../documentation/ARCHITECTURE.md.html">'
        '<title>Architecture moved — Planline</title></head><body>'
        '<p>Architecture is now part of Documentation. '
        '<a href="../documentation/ARCHITECTURE.md.html">Open the architecture overview</a>.</p>'
        '<script>window.location.replace("../documentation/ARCHITECTURE.md.html");</script>'
        '</body></html>',
        encoding="utf-8",
    )

    (output_dir / ".nojekyll").write_text("", encoding="utf-8")
    (output_dir / ".planline-preview-in-progress").unlink(missing_ok=True)
    print(f"Included {page_count} workspace page(s); index.html is the dashboard.")
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "_site")
    args = parser.parse_args()
    result = build_preview(args.output)
    print(f"Built static Planline UI preview in {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
