from __future__ import annotations

import re
from pathlib import Path

from scripts.build_ui_preview import PAGE_SOURCES, build_preview
from planline.documentation import discover_documents


def test_review_export_binds_dimension_fields_to_detection_ids() -> None:
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("function buildReviewObject()")
    end = app_js.index("function exportReviewJson()", start)
    review_builder = app_js[start:end]

    assert 'document.querySelectorAll(".dimension-text-item")' in review_builder
    assert 'item.dataset.detectionId === region.id' in review_builder
    assert '[index]' not in review_builder
    assert 'querySelector(".dimension-text-verified-input")' in review_builder
    assert 'querySelector(".dimension-association-verified-input")' in review_builder


def test_project_restore_rejects_missing_duplicate_and_unknown_dimension_review_ids() -> None:
    app_js = (Path(__file__).resolve().parents[1] / "web" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("async function openProjectFile(file)")
    end = app_js.index('$("#saveProject").addEventListener', start)
    project_loader = app_js[start:end]

    assert "project.analysis_result.dimension_regions.map((region) => region?.id)" in project_loader
    assert "project.review.manual_dimension_text_review.map((entry) => entry?.detection_id)" in project_loader
    assert "new Set(ids).size === ids.length" in project_loader
    assert "expectedIds.some((id) => !detectorIds.has(id))" in project_loader
    assert "expectedIds.length !== savedIds.length" in project_loader
    assert "expectedIds.some((id) => !savedIdSet.has(id))" in project_loader
    assert project_loader.index("validationFailures.length") < project_loader.index("setFile(sourceFile)")
    restore_start = app_js.index("function restoreProjectReview(review)")
    restore_end = app_js.index("function isValidReconstructionState", restore_start)
    restore = app_js[restore_start:restore_end]
    assert "has no matching rendered dimension row" in restore
    assert "if (!row) return" not in restore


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


def test_osv_scan_includes_archived_files_without_exclusion() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "osv-scanner.yml").read_text(encoding="utf-8")
    archive_manifest = root / "docs" / "archive" / "planline-webui-prototype" / "backend" / "requirements.txt"
    archive_readme = (root / "docs" / "archive" / "planline-webui-prototype" / "backend" / "README.md").read_text(encoding="utf-8")

    assert "--x-exclude=g:**/docs/archive/**" not in workflow
    assert not archive_manifest.exists()
    assert "Retired reference only" in archive_readme
    assert "must not be installed or exposed" in archive_readme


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


def test_scorecard_workflow_has_no_dead_pull_request_condition_and_uses_v4_upload() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "scorecard.yml").read_text(encoding="utf-8")

    assert "github.event_name == 'pull_request'" not in workflow
    assert "if: github.event.repository.default_branch == github.ref_name" in workflow
    assert "publish_results: true" in workflow
    assert "permissions: read-all" in workflow
    assert "security-events: write" in workflow
    assert "id-token: write" in workflow
    assert "github/codeql-action/upload-sarif@915412ff23e8b7659517e607487dbeae018f2934 # v4" in workflow
    assert "github/codeql-action/upload-sarif@v3" not in workflow


def test_preview_asset_audit_checks_scripts_images_links_and_css_urls(tmp_path: Path) -> None:
    import importlib.util

    root = Path(__file__).resolve().parents[1]
    script_path = root / "scripts" / "audit_preview_stylesheets.py"
    spec = importlib.util.spec_from_file_location("preview_asset_audit", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    site = tmp_path / "site"
    site.mkdir()
    (site / "styles.css").write_text("@font-face{src:url('fonts/app.woff2')}", encoding="utf-8")
    (site / "index.html").write_text(
        '<link rel="stylesheet" href="styles.css">'
        '<link rel="icon" href="icons/app.svg">'
        '<script src="app.js"></script>'
        '<img src="images/plan.png" srcset="images/plan@2x.png 2x">'
        '<iframe src="docs/help.html"></iframe>',
        encoding="utf-8",
    )
    (site / "app.js").write_text("void 0;", encoding="utf-8")
    (site / "icons").mkdir()
    (site / "icons" / "app.svg").write_text("<svg/>", encoding="utf-8")
    (site / "images").mkdir()
    (site / "images" / "plan.png").write_bytes(b"png")
    (site / "docs").mkdir()
    (site / "docs" / "help.html").write_text("help", encoding="utf-8")

    count, problems = module.audit_preview(site)

    assert count == 2
    assert any("plan@2x.png" in problem for problem in problems)
    assert any("app.woff2" in problem for problem in problems)

    (site / "images" / "plan@2x.png").write_bytes(b"png")
    (site / "fonts").mkdir()
    (site / "fonts" / "app.woff2").write_bytes(b"font")
    count, problems = module.audit_preview(site)
    assert count == 2
    assert problems == []


def test_preview_asset_audit_reports_missing_reference_without_traceback(tmp_path: Path) -> None:
    import subprocess
    import sys

    root = Path(__file__).resolve().parents[1]
    script = root / "scripts" / "audit_preview_stylesheets.py"
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text('<script src="missing.js"></script>', encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, str(script), str(site)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 1
    assert "Preview asset audit failed: index.html: missing script missing.js" in completed.stderr
    assert "Traceback" not in completed.stderr


def test_ci_runs_recursive_python_and_browser_suites_with_concurrency_controls() -> None:
    root = Path(__file__).resolve().parents[1]
    matrix = (root / ".github" / "workflows" / "planline-tests.yml").read_text(encoding="utf-8")
    installer = (root / ".github" / "workflows" / "windows-installer.yml").read_text(encoding="utf-8")

    assert "python -m pytest -q tests --ignore=tests/e2e" in matrix
    assert "python -m pytest -q tests/e2e" in matrix
    assert "tests/test_*.py" not in matrix
    assert "test_accessibility.py" not in matrix
    assert "quality-gates workflow" not in matrix
    assert "group: planline-tests-${{ github.ref }}" in matrix
    assert "cancel-in-progress: true" in matrix
    assert "group: planline-installer-${{ github.ref }}" in installer
    assert "cancel-in-progress: false" in installer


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


def test_trusted_pages_workflow_adapts_legacy_renderer_stylesheet_for_new_ui() -> None:
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github" / "workflows" / "desktop-ui-preview.yml").read_text(encoding="utf-8")
    audit = (root / "scripts" / "audit_preview_stylesheets.py").read_text(encoding="utf-8")
    assert 'if [[ -s "$tmp/web/planline-ui.css" ]]; then' in workflow
    assert "sed -i 's/styles[.]css/planline-ui.css/g'" in workflow
    assert 'python scripts/audit_preview_stylesheets.py "$destination"' in workflow
    assert "Verified local assets and links on" in audit
    assert 'root.rglob("*.html")' in audit
    assert "name: Preview not requested" in workflow
    assert "github.event_name == 'pull_request_target'" in workflow
    assert "!contains(github.event.pull_request.labels.*.name, 'preview')" in workflow
