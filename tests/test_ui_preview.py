from __future__ import annotations

import re

import pytest
from pathlib import Path

import scripts.build_ui_preview as preview_builder
from scripts.build_ui_preview import build_preview, rewrite_routes
from planline.documentation import _add_heading_ids_and_render_toc, discover_documents


def _assert_local_assets(output: Path, page: Path) -> None:
    html = page.read_text(encoding="utf-8")
    for link in re.findall(r'(?:href|src)="([^"]+)"', html):
        if link.startswith(("http://", "https://", "data:", "#", "mailto:")):
            continue
        local = link.split("?", 1)[0].split("#", 1)[0]
        if Path(local).suffix in {".css", ".js", ".svg", ".png", ".webp", ".woff", ".woff2"}:
            assert (page.parent / local).resolve().is_file(), f"{page.relative_to(output)} references missing {local}"




def test_preview_route_rewriting_preserves_deep_link_fragments() -> None:
    source = (
        '<a href="/drawing#sourceDrawing">Import</a>'
        '<a href="/drawing#candidateReview">Review</a>'
        '<a href="/drawing#geometryDetails">Geometry</a>'
        '<a href="/dashboard#recentProjectsTitle">Projects</a>'
    )
    rewritten = rewrite_routes(source)
    assert 'href="drawing.html#sourceDrawing"' in rewritten
    assert 'href="drawing.html#candidateReview"' in rewritten
    assert 'href="drawing.html#geometryDetails"' in rewritten
    assert 'href="index.html#recentProjectsTitle"' in rewritten


def test_preview_contains_all_pages_and_the_canonical_ui_system(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "site")
    for page in ("index.html", "drawing.html", "ocr.html", "settings.html",
                 "architecture.html", "documentation/index.html"):
        assert (output / page).is_file(), f"Missing preview page: {page}"
    for asset in ("app.js", "dashboard.js", "ocr-studio.js", "settings.js", "theme.js",
                  "planline-ui.css", "preview.js", ".nojekyll"):
        assert (output / asset).is_file(), f"Missing preview asset: {asset}"

    for page_name in ("index.html", "drawing.html", "ocr.html", "settings.html"):
        page = output / page_name
        _assert_local_assets(output, page)
        html = page.read_text(encoding="utf-8")
        assert 'href="planline-ui.css"' in html
        assert "product-shell.css" not in html
        assert "planline-studio.css" not in html
        assert "fonts.googleapis.com" not in html
        assert re.search(r'<script src="preview\.js(?:\?[^"]*)?" defer></script>', html), (
            f"{page_name} must load the static-preview safety shim"
        )

    legacy_architecture = (output / "architecture.html").read_text(encoding="utf-8")
    assert 'url=documentation/ARCHITECTURE.md.html' in legacy_architecture
    assert 'window.location.replace("documentation/ARCHITECTURE.md.html")' in legacy_architecture
    legacy_directory_route = (output / "architecture.md" / "index.html").read_text(encoding="utf-8")
    assert 'url=../documentation/ARCHITECTURE.md.html' in legacy_directory_route
    assert 'window.location.replace("../documentation/ARCHITECTURE.md.html")' in legacy_directory_route

    documents = discover_documents(Path(__file__).resolve().parents[1] / "docs")
    assert len(documents) > 5
    assert {item["path"] for item in documents}.issuperset({"ARCHITECTURE.md", "ENGINEERING_ROADMAP.md"})
    assert (output / "documentation" / "ARCHITECTURE.md.html").is_file()
    assert (output / "documentation" / "OCR_DATASET_QUALITY.md.html").is_file()
    assert (output / "documentation" / "ENGINEERING_ROADMAP.md.html").is_file()
    legacy_article = (output / "documentation" / "PLANLINE_ARCHITECTURE.md.html").read_text(encoding="utf-8")
    assert "url=ARCHITECTURE.md.html" in legacy_article
    assert 'window.location.replace("ARCHITECTURE.md.html")' in legacy_article
    assert (output / "documentation" / "archive" / "planline-webui-prototype" / "backend" / "app.py.html").is_file()
    assert (output / "docs" / "rysunek.png").is_file()
    assert not (output / "demo-floorplan.svg").exists()
    assert not (output / "docs" / "PLANLINE_ARCHITECTURE.md").exists()

    hub = (output / "documentation" / "index.html").read_text(encoding="utf-8")
    assert "Start here" in hub
    assert "More guides" in hub
    assert "Examples and supporting files" in hub
    assert "Archived material" in hub
    assert 'href="ARCHITECTURE.md.html"' in hub
    assert 'href="rysunek.png.html"' in hub
    assert 'class="docs-featured-card" href="ARCHITECTURE.md.html"' not in hub
    assert 'class="documentation-file" href="ARCHITECTURE.md.html"' in hub
    assert "Planline architecture" not in hub.split("id=\"documentationStartTitle\"")[1].split("</section>")[0]
    assert 'aria-controls="documentationFeatured documentationGuides documentationSecondary"' in hub
    assert "dimension checks" in hub
    assert "toLocaleLowerCase" not in hub
    assert "toLowerCase()" in hub
    assert "Start here" in hub
    assert "More guides" in hub
    assert "Examples and supporting files" in hub
    assert "Architecture overview" not in hub
    assert 'src="../preview.js?v=20261201-docs-navbar-v2" defer' in hub
    assert 'href="../planline-ui.css?v=20261202-docs-shell-v1"' in hub
    assert 'href="../styles.css"' not in hub

    for page in (output / "documentation").rglob("*.html"):
        _assert_local_assets(output, page)
        page_html = page.read_text(encoding="utf-8")
        documentation_link = re.search(
            r'<a class="repo-link(?: active)?" href="([^"]+)"(?: aria-current="page")?>Documentation</a>',
            page_html,
        )
        assert documentation_link, f"{page.relative_to(output)} has no Documentation navigation link"
        assert '<div class="top-meta"><span class="local-dot"' in page_html, (
            f"{page.relative_to(output)} is missing the shared workspace context label"
        )
        assert 'rel="icon" type="image/svg+xml"' in page_html, (
            f"{page.relative_to(output)} is missing the shared Planline app icon"
        )
        primary_navigation = re.search(r'<nav class="top-links"[^>]*>(.*?)</nav>', page_html, re.DOTALL)
        assert primary_navigation, f"{page.relative_to(output)} has no primary navigation"
        assert not re.search(r'>\s*Architecture\s*</a>', primary_navigation.group(1), re.IGNORECASE), (
            f"{page.relative_to(output)} still exposes Architecture as a workspace navigation item"
        )
        assert (page.parent / documentation_link.group(1)).resolve().is_file(), (
            f"{page.relative_to(output)} has a broken Documentation link"
        )
        stylesheet_link = re.search(
            r'<link rel="stylesheet" href="([^"]*planline-ui[.]css(?:\?[^"]*)?)">',
            page_html,
        )
        assert stylesheet_link, f"{page.relative_to(output)} does not load the canonical UI stylesheet"
        stylesheet_path = stylesheet_link.group(1).split("?", 1)[0]
        assert (page.parent / stylesheet_path).resolve().is_file(), (
            f"{page.relative_to(output)} has a broken stylesheet path"
        )
        if "documentation-reading-grid" in page_html:
            assert 'class="documentation-article"' in page_html
            assert 'class="documentation-sidebar"' not in page_html
            assert 'id="documentationSidebarSearch"' not in page_html
            if 'class="documentation-outline"' in page_html:
                assert 'aria-label="On this page"' in page_html
        assert not re.search(r'<a class="repo-link[^"]*" href="[^"]+">Architecture</a>', page_html)


def test_preview_navigation_uses_projects_as_the_home_and_keeps_tools_separate(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "site")
    dashboard = (output / "index.html").read_text(encoding="utf-8")
    drawing = (output / "drawing.html").read_text(encoding="utf-8")
    ocr = (output / "ocr.html").read_text(encoding="utf-8")
    settings = (output / "settings.html").read_text(encoding="utf-8")

    assert 'href="index.html" aria-label="Planline dashboard"' in dashboard
    assert 'href="index.html" aria-current="page">Projects</a>' in dashboard
    assert 'href="drawing.html">Drawing</a>' in dashboard
    assert 'href="ocr.html">OCR Studio</a>' in dashboard
    assert 'href="settings.html">Settings</a>' in dashboard
    assert 'id="dashboardOpenProject"' in dashboard
    assert "Recently opened" in dashboard
    assert "Your drawings, ready to pick up." in dashboard
    assert 'href="documentation/index.html">Documentation</a>' in dashboard
    assert 'href="architecture.html">Architecture</a>' not in dashboard

    for page, app_script in ((drawing, "app.js"), (ocr, "ocr-studio.js"), (settings, "settings.js")):
        assert 'href="index.html"' in page
        assert 'href="drawing.html"' in page
        assert 'href="planline-ui.css"' in page
        assert 'href="styles.css"' not in page
        assert 'src="theme.js" defer></script>' in page
        assert "preview.js" in page
        assert f'src="{app_script}" defer></script>' in page
        assert "Architecture</a>" not in page

    assert 'src="dashboard.js" defer></script>' in dashboard
    assert "dashboard.css" not in dashboard
    assert "settings.css" not in settings
    assert "ocr-studio.css" not in ocr


def test_nested_pr_preview_contains_dashboard_drawing_and_documentation(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "_site" / "pr-preview" / "34")
    for page in ("index.html", "drawing.html", "ocr.html", "settings.html"):
        assert (output / page).is_file()
    assert (output / "documentation" / "index.html").is_file()
    assert (output / "documentation" / "ENGINEERING_ROADMAP.md.html").is_file()
    dashboard = (output / "index.html").read_text(encoding="utf-8")
    drawing = (output / "drawing.html").read_text(encoding="utf-8")
    assert 'href="drawing.html"' in dashboard
    assert 'href="index.html" aria-label="Planline dashboard"' in drawing
    assert (output / "theme.js").is_file()
    assert (output / "preview.js").is_file()
    assert (output / "planline-ui.css").is_file()
    assert (output / "docs" / "rysunek.png").is_file()


def test_static_preview_discloses_disabled_operations_and_live_app_omits_preview_shim(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "site")
    preview_script = (output / "preview.js").read_text(encoding="utf-8")
    stylesheet = (output / "planline-ui.css").read_text(encoding="utf-8")

    assert "STATIC DESKTOP PREVIEW" in preview_script
    assert 'a.documentation-file[href*="PLANLINE_ARCHITECTURE.md.html"]' in preview_script
    assert "GitHub Pages" in preview_script
    assert "No backend is connected" in preview_script
    assert "no local backend is connected here" not in preview_script
    assert 'control.id === "documentationSearchClear"' in preview_script
    assert 'control.id === "documentationSidebarSearch"' in preview_script
    assert 'dataset.planlinePreview = "true"' in preview_script
    assert "html[data-planline-preview=\"true\"]" in stylesheet
    assert ".planline-preview-banner" in stylesheet
    for page_name in ("index.html", "drawing.html", "ocr.html", "settings.html"):
        page = (output / page_name).read_text(encoding="utf-8")
        assert "preview.js" in page
    for page_name in ("documentation/index.html", "documentation/ARCHITECTURE.md.html",
                      "documentation/ENGINEERING_ROADMAP.md.html"):
        page = (output / page_name).read_text(encoding="utf-8")
        assert "preview.js" in page

    # The native app never loads the static preview shim or external font services.
    repository = Path(__file__).resolve().parents[1]
    for source in ("dashboard.html", "index.html", "ocr.html", "settings.html"):
        html = (repository / "web" / source).read_text(encoding="utf-8")
        assert 'src="/preview.js"' not in html
        assert "STATIC DESKTOP PREVIEW" not in html
        assert "fonts.googleapis.com" not in html
        assert 'href="/planline-ui.css"' in html
        assert 'href="/styles.css"' not in html
        assert 'href="/product-shell.css"' not in html
        assert 'href="/planline-studio.css"' not in html


def test_every_generated_documentation_page_loads_the_canonical_stylesheet(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "site")
    pages = sorted((output / "documentation").rglob("*.html"))
    assert pages, "The preview must contain generated documentation pages."
    for page in pages:
        html = page.read_text(encoding="utf-8")
        stylesheet = re.search(
            r'<link rel="stylesheet" href="([^"]*planline-ui[.]css(?:\\?[^"]*)?)">',
            html,
        )
        assert stylesheet, f"{page.relative_to(output)} does not reference planline-ui.css"
        target = (page.parent / stylesheet.group(1).split("?", 1)[0]).resolve()
        assert target.is_relative_to(output.resolve()), f"{page.relative_to(output)} escapes the preview root"
        assert target.is_file(), f"{page.relative_to(output)} references missing stylesheet {stylesheet.group(1)}"
        assert target.stat().st_size > 100_000, "The canonical UI stylesheet should not be an empty placeholder."



def test_documentation_outline_is_omitted_without_section_headings() -> None:
    rendered, toc = _add_heading_ids_and_render_toc("<h1>Short note</h1><p>One paragraph.</p>")
    assert 'id="short-note"' in rendered
    assert toc == ""


def test_documentation_outline_is_rendered_for_section_headings() -> None:
    rendered, toc = _add_heading_ids_and_render_toc("<h2>Dimensions</h2><p>Details.</p>")
    assert 'id="dimensions"' in rendered
    assert 'href="#dimensions"' in toc


def test_labelled_pr_previews_are_deployed_with_the_main_pages_site() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "desktop-ui-preview.yml").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")

    assert "pull_request:" in workflow
    assert "pull_request_target" not in workflow
    assert "types: [opened, reopened, synchronize, labeled, unlabeled, closed]" in workflow
    assert "request-main-branch-deployment:" in workflow
    assert "actions: write" in workflow
    assert "gh workflow run desktop-ui-preview.yml --repo \"$GITHUB_REPOSITORY\" --ref main" in workflow
    assert "build-and-deploy-pages:" in workflow
    assert "if: github.event_name != 'pull_request'" in workflow
    assert "Build every labelled same-repository PR into its permanent Pages path" in workflow
    assert 'destination="$GITHUB_WORKSPACE/_site/pr-preview/$number"' in workflow
    assert 'git archive --format=tar FETCH_HEAD web docs' in workflow
    assert "actions/upload-pages-artifact@v5" in workflow
    assert "actions/deploy-pages@v5" in workflow
    assert "group: ${{ github.event_name == 'pull_request' && format('planline-pr-pages-request-{0}', github.event.pull_request.number) || 'planline-github-pages' }}" in workflow
    assert "github.event.pull_request.head.repo.full_name == github.repository" in workflow
    assert "PR-controlled HTML and JavaScript are not published" not in workflow
    assert "permanent static preview" in readme
    assert "/pr-preview/<number>/" in readme


def test_pr_preview_build_checks_every_page_and_script_before_pages_deploy() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "desktop-ui-preview.yml").read_text(encoding="utf-8")
    preview_job = workflow.split("  build-and-deploy-pages:", 1)[1]

    assert "Build every labelled same-repository PR into its permanent Pages path" in preview_job
    assert 'destination="$GITHUB_WORKSPACE/_site/pr-preview/$number"' in preview_job
    assert 'git archive --format=tar FETCH_HEAD web docs' in preview_job
    assert 'python scripts/audit_preview_stylesheets.py "$destination"' in preview_job
    assert 'node --check "$script"' in preview_job
    assert "actions/upload-pages-artifact@v5" in preview_job
    assert "actions/deploy-pages@v5" in preview_job
    assert "actions/upload-artifact@v6" not in preview_job



def test_preview_build_can_retry_after_a_partial_failure(tmp_path: Path, monkeypatch) -> None:
    output = tmp_path / "site"
    original_sources = preview_builder.PAGE_SOURCES
    broken_sources = dict(original_sources)
    broken_sources["drawing.html"] = "missing-drawing.html"
    monkeypatch.setattr(preview_builder, "PAGE_SOURCES", broken_sources)

    with pytest.raises(RuntimeError, match="Required workspace page is missing"):
        build_preview(output)

    assert (output / ".planline-preview-in-progress").is_file()
    assert (output / "index.html").is_file()

    monkeypatch.setattr(preview_builder, "PAGE_SOURCES", original_sources)
    recovered = build_preview(output)

    assert recovered == output
    assert (output / ".nojekyll").is_file()
    assert not (output / ".planline-preview-in-progress").exists()