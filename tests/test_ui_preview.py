from __future__ import annotations

import re

import pytest
from pathlib import Path

import scripts.build_ui_preview as preview_builder
from scripts.build_ui_preview import PAGE_SOURCES, build_preview
from planline.documentation import discover_documents


def test_preview_contains_every_workspace_and_uses_one_stylesheet(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "site")

    for page in ("index.html", "drawing.html", "ocr.html", "settings.html"):
        assert (output / page).is_file(), f"Missing preview page: {page}"
    for asset in ("app.js", "dashboard.js", "ocr-studio.js", "settings.js", "theme.js",
                  "styles.css", "preview.js", "demo-floorplan.svg", "architecture.html",
                  "architecture-source.md", "documentation/index.html", ".nojekyll"):
        assert (output / asset).is_file(), f"Missing preview asset: {asset}"

    assert not (output / "dashboard.css").exists()
    assert not (output / "settings.css").exists()
    assert not (output / "ocr-studio.css").exists()

    for page in output.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        links = re.findall(r'(?:href|src)="([^"]+)"', html)
        for link in links:
            if link.startswith(("http://", "https://", "data:", "#")):
                continue
            local = link.split("?", 1)[0].split("#", 1)[0]
            if local.endswith((".css", ".js", ".svg", ".png", ".webp", ".woff", ".woff2")):
                assert (output / local).is_file(), f"{page.name} references missing asset {local}"

    assert (output / "architecture.md").is_dir()
    assert (output / "architecture.md" / "index.html").is_file()
    architecture = (output / "architecture.html").read_text(encoding="utf-8")
    legacy_architecture = (output / "architecture.md" / "index.html").read_text(encoding="utf-8")
    assert '<article class="architecture-prose">' in architecture
    assert '<nav class="architecture-toc"' in architecture
    assert 'aria-current="page">Architecture</a>' in architecture
    assert 'href="documentation/index.html">Documentation</a>' in architecture
    assert 'href="styles.css"' in architecture
    assert 'src="theme.js" defer' in architecture
    assert 'href="../styles.css"' in legacy_architecture
    assert 'src="../theme.js" defer' in legacy_architecture
    assert 'src="../preview.js" defer></script>' in legacy_architecture
    assert 'src="preview.js" defer></script>' in architecture
    assert "Planline architecture and implementation roadmap" in architecture

    documents = discover_documents(Path(__file__).resolve().parents[1] / "docs")
    assert len(documents) > 5
    assert (output / "documentation" / "ARCHITECTURE.md.html").is_file()
    assert (output / "documentation" / "OCR_DATASET_QUALITY.md.html").is_file()
    assert (output / "documentation" / "PLANLINE_ARCHITECTURE.md.html").is_file()
    assert (output / "documentation" / "archive" / "planline-webui-prototype" / "backend" / "app.py.html").is_file()
    assert (output / "docs" / "rysunek.png").is_file()

    hub = (output / "documentation" / "index.html").read_text(encoding="utf-8")
    assert "Guides and technical references" in hub
    assert "Images and examples" in hub
    assert "Archived references" in hub
    assert 'href="ARCHITECTURE.md.html"' in hub
    assert 'href="rysunek.png.html"' in hub
    assert 'href="PLANLINE_ARCHITECTURE.md.html"' in hub
    assert 'href="../architecture.html">Architecture</a>' not in hub

    architecture_notes = (output / "documentation" / "ARCHITECTURE.md.html").read_text(encoding="utf-8")
    assert 'href="PLANLINE_ARCHITECTURE.md.html"' in architecture_notes
    assert 'class="nav-menu-toggle"' in architecture_notes
    assert 'id="primaryNavigation"' in architecture_notes
    assert 'class="skip-link" href="#mainContent"' in architecture_notes
    assert 'class="brand-mark"' in architecture_notes
    assert 'class="documentation-file is-active"' in architecture_notes
    stylesheet = (output / "styles.css").read_text(encoding="utf-8")
    assert "minmax(320px,350px)" in stylesheet
    assert ".documentation-toc{font-size:13px" in stylesheet
    assert ".documentation-file-name strong{font-size:13px" in stylesheet
    assert "--app-accent:#557b58" in stylesheet
    assert ".dashboard-workspaces{display:grid" in stylesheet
    assert ".documentation-layout{grid-template-columns:minmax(340px,380px)" in stylesheet
    assert ".documentation-prose{font-size:16px" in stylesheet
    assert "grid-template-columns:minmax(260px,340px) minmax(0,1fr)" in stylesheet
    assert ".documentation-page .topbar.menu-open .top-links" in stylesheet
    assert "body{overflow-x:clip}" in stylesheet

    for page in (output / "documentation").rglob("*.html"):
        page_html = page.read_text(encoding="utf-8")
        preview_script = re.search(r'<script src="([^"]*preview\.js)" defer></script>', page_html)
        assert preview_script, f"{page.relative_to(output)} is missing the static-preview banner script"
        assert (page.parent / preview_script.group(1)).resolve().is_file(), f"{page.relative_to(output)} has a broken preview-script path"
        assert not re.search(r'<a class="repo-link" href="[^"]+">Architecture</a>', page_html), (
            f"{page.relative_to(output)} duplicates the Architecture entry in the Documentation navbar"
        )
        for link in re.findall(r'(?:href|src)="([^"]+)"', page_html):
            if link.startswith(("http://", "https://", "data:", "#", "mailto:")):
                continue
            local = link.split("?", 1)[0].split("#", 1)[0]
            if Path(local).suffix:
                assert (page.parent / local).resolve().is_file(), f"{page.relative_to(output)} references missing {local}"


def test_preview_navigation_opens_dashboard_and_keeps_pages_separate(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "site")
    dashboard = (output / "index.html").read_text(encoding="utf-8")
    drawing = (output / "drawing.html").read_text(encoding="utf-8")
    ocr = (output / "ocr.html").read_text(encoding="utf-8")
    settings = (output / "settings.html").read_text(encoding="utf-8")

    assert 'href="index.html" aria-label="Planline dashboard"' in dashboard
    assert 'href="index.html" aria-current="page">Dashboard</a>' in dashboard
    assert 'href="drawing.html"' in dashboard
    assert 'href="ocr.html"' in dashboard
    assert 'href="settings.html"' in dashboard

    for page, app_script in ((drawing, "app.js"), (ocr, "ocr-studio.js"), (settings, "settings.js")):
        assert 'href="index.html"' in page
        assert 'href="drawing.html"' in page
        assert 'href="styles.css"' in page
        assert 'src="theme.js" defer></script>' in page
        assert 'src="preview.js" defer></script>' in page
        assert f'src="{app_script}" defer></script>' in page

    assert 'src="theme.js" defer></script>' in dashboard
    assert 'src="preview.js" defer></script>' in dashboard
    assert 'src="dashboard.js" defer></script>' in dashboard
    assert 'dashboard.css' not in dashboard
    assert 'settings.css' not in settings
    assert 'ocr-studio.css' not in ocr


def test_nested_pr_preview_contains_dashboard_and_drawing_entry_points(tmp_path: Path) -> None:
    output = build_preview(tmp_path / "_site" / "pr-preview" / "34")

    for page in ("index.html", "drawing.html", "ocr.html", "settings.html"):
        assert (output / page).is_file()
    dashboard = (output / "index.html").read_text(encoding="utf-8")
    drawing = (output / "drawing.html").read_text(encoding="utf-8")
    assert 'href="drawing.html"' in dashboard
    assert 'href="index.html" aria-label="Planline dashboard"' in drawing
    assert (output / "theme.js").is_file()
    assert (output / "documentation" / "index.html").is_file()
    assert (output / "documentation" / "PLANLINE_ARCHITECTURE.md.html").is_file()
    assert (output / "docs" / "rysunek.png").is_file()


def test_pr_previews_are_artifacts_not_production_pages_content() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "desktop-ui-preview.yml").read_text(encoding="utf-8")
    readme = (root / "README.md").read_text(encoding="utf-8")

    assert "pull_request:" in workflow
    assert "pull_request_target" not in workflow
    assert "types: [opened, reopened, synchronize, labeled, unlabeled, closed]" in workflow
    assert "build-main-site:" in workflow
    assert "deploy-main-site:" in workflow
    assert "build-pr-preview-artifact:" in workflow
    assert "actions/upload-artifact@v6" in workflow
    assert "Planline-PR-${{ github.event.pull_request.number }}-preview" in workflow
    assert 'path: _site' in workflow
    assert "path: pr-preview/" in workflow
    assert "actions/upload-pages-artifact@v5" in workflow
    assert "actions/deploy-pages@v5" in workflow
    assert "PR-controlled HTML and JavaScript are not published to the production GitHub Pages origin." in workflow
    assert "update-pr-preview-comment:" not in workflow
    assert "github.event.pull_request.head.repo.full_name == github.repository" in workflow
    assert "marlucool.github.io/floorplan-digitizer/pr-preview/" not in workflow
    assert "download it from the **Artifacts** section" in readme
    assert "cannot block the main website deployment" in readme


def test_pr_preview_build_checks_every_page_and_script_without_deploying_it() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "desktop-ui-preview.yml").read_text(encoding="utf-8")
    preview_job = workflow.split("  build-pr-preview-artifact:", 1)[1]

    assert 'python scripts/audit_preview_stylesheets.py "$GITHUB_WORKSPACE/pr-preview"' in preview_job
    assert 'git archive --format=tar FETCH_HEAD web docs' in preview_job
    assert 'for script in pr-preview/*.js; do' in preview_job
    assert "node --check" in preview_job
    assert "actions/upload-artifact@v6" in preview_job
    assert "upload-pages-artifact" not in preview_job
    assert "deploy-pages" not in preview_job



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
