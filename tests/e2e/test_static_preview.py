from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from scripts.build_ui_preview import build_preview


def _assert_preview_banner_is_the_only_backend_notice(page) -> None:
    banner = page.locator(".planline-preview-banner")
    expect(banner).to_have_count(1)
    expect(banner).to_be_visible()
    # The one backend explanation belongs at the very top of the document.
    expect(page.locator("body > .planline-preview-banner:first-child")).to_have_count(1)
    banner_text = banner.inner_text().lower()
    assert "no backend" in banner_text
    visible_text = page.locator("body").inner_text().lower()
    outside_banner = visible_text.replace(banner_text, "")
    repeated_notices = (
        "backend services are disabled",
        "backend disabled",
        "backend-free",
        "backend free",
        "no backend",
        "no local backend",
        "no local services",
        "disabled in this static preview",
        "disabled in the static preview",
        "static ui preview",
        "static ocr preview",
        "uploads are disabled in this preview",
        "static sample · no upload",
        "local-first processing",
        "processes drawings locally",
        "ocr datasets and training jobs are stored",
        "stored locally under the repository",
        "multipart uploads may use temporary storage",
    )
    for notice in repeated_notices:
        assert notice not in outside_banner, f"Repeated preview notice outside the banner: {notice}"


def _assert_canonical_stylesheet(page) -> None:
    stylesheets = page.locator('link[rel="stylesheet"]').evaluate_all(
        "links => links.map(link => new URL(link.href).pathname.split('/').pop())"
    )
    assert "planline-ui.css" in stylesheets, f"Canonical stylesheet missing: {stylesheets}"
    for legacy in ("styles.css", "product-shell.css", "planline-studio.css"):
        assert legacy not in stylesheets, f"Legacy stylesheet loaded: {legacy}"


def _capture_argos(page, name: str) -> None:
    """Write stable page screenshots when the isolated Argos upload is enabled."""
    if os.environ.get("ARGOS_ENABLED", "").lower() != "true":
        return
    target = Path("artifacts/ui-review")
    target.mkdir(parents=True, exist_ok=True)
    page.screenshot(
        path=str(target / f"{name}.png"),
        full_page=True,
        animations="disabled",
    )



def test_static_preview_starts_at_dashboard_and_keeps_workspaces_available() -> None:
    api_requests: list[str] = []
    with TemporaryDirectory(prefix="planline-preview-") as temporary:
        site = build_preview(Path(temporary) / "site")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        server = subprocess.Popen(
            [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(site)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            url = f"http://127.0.0.1:{port}/"
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError("Static preview server exited before becoming ready.")
                try:
                    with urllib.request.urlopen(url, timeout=1) as response:
                        if response.status == 200:
                            break
                except (OSError, urllib.error.URLError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("Static preview server did not become ready.")

            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 1000})
                    page_errors: list[str] = []
                    asset_errors: list[str] = []
                    page.on("pageerror", lambda error: page_errors.append(str(error)))
                    page.on("response", lambda response: asset_errors.append(f"{response.status} {response.url}")
                        if response.status >= 400 and response.url.startswith(url) else None)
                    page.on("request", lambda request: api_requests.append(request.url) if "/api/" in request.url else None)
                    page.goto(url, wait_until="networkidle")
                    _capture_argos(page, "projects-dashboard")
                    # Both supported object forms must be blocked just like string API URLs.
                    preview_api_results = page.evaluate("""async () => {
                        const inputs = [
                            new URL("/api/health", window.location.href),
                            new Request(new URL("/api/health", window.location.href))
                        ];
                        return await Promise.all(inputs.map(async (input) => {
                            const response = await fetch(input);
                            const body = await response.json();
                            return {
                                status: response.status,
                                marker: response.headers.get("X-Planline-Preview"),
                                detail: body.detail
                            };
                        }));
                    }""")
                    assert preview_api_results == [
                        {
                            "status": 503,
                            "marker": "static-preview",
                            "detail": "This operation is available in the installed Planline app."
                        },
                        {
                            "status": 503,
                            "marker": "static-preview",
                            "detail": "This operation is available in the installed Planline app."
                        }
                    ]
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("h1").first).to_have_text("Projects")
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    theme_toggle = page.locator("#themeToggle")
                    expect(theme_toggle).to_be_visible()
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "light")
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    _assert_preview_banner_is_the_only_backend_notice(page)
                    expect(page.locator(".projects-status-row")).to_be_hidden()
                    expect(page.locator(".projects-local-note")).to_be_hidden()
                    expect(page.locator(".projects-heading > div > p:last-child")).to_have_text("Your drawings, ready to pick up.")
                    expect(page.locator(".projects-actions a.primary-button")).to_have_attribute("href", "drawing.html")
                    expect(page.locator("#dashboardOpenProject")).to_be_enabled()
                    expect(page.locator("#recentProjectInput")).to_be_enabled()
                    expect(page.locator("#recentProjectsList .recent-projects-empty")).to_be_visible()
                    expect(page.locator("#recentProjectsList .recent-projects-empty")).to_contain_text("No drawings yet")
                    expect(page.locator("#recentProjectsList .recent-projects-empty .primary-button")).to_have_attribute("href", "drawing.html")
                    expect(page.locator(".project-workflow")).to_have_count(0)
                    for destination in ("drawing.html", "ocr.html", "settings.html", "documentation/index.html"):
                        expect(page.locator(f'.top-links a[href="{destination}"]')).to_be_visible()

                    page.goto(url + "drawing.html", wait_until="networkidle")
                    _capture_argos(page, "drawing-empty")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("#resultStatus")).to_have_text("NOT ANALYSED")
                    expect(page.locator("#emptyState")).to_be_visible()
                    expect(page.locator("#previewImage")).to_be_hidden()
                    expect(page.locator("#fileInput")).to_be_enabled()
                    expect(page.locator("#openProject")).to_be_enabled()
                    expect(page.locator("#analyzeButton")).to_be_disabled()
                    expect(page.locator("#dropzone")).not_to_have_attribute("aria-disabled", "true")
                    expect(page.locator("#saveProject")).to_be_disabled()
                    expect(page.locator("#exportReview")).to_be_disabled()
                    expect(page.locator("#checkChain")).to_be_disabled()
                    expect(page.locator("#reconstructWalls")).to_be_disabled()
                    expect(page.locator("#exportDxf")).to_be_disabled()
                    expect(page.locator("#exportDwg")).to_be_disabled()
                    expect(page.locator("#dimensionTextReview")).to_be_hidden()
                    expect(page.locator("#dimensionTextReview")).not_to_have_attribute("open", "")
                    _assert_preview_banner_is_the_only_backend_notice(page)

                    # The Pages editor accepts local raster images but does not
                    # claim to analyse them. It exposes only manual CAD tools.
                    source_image = Path(__file__).resolve().parents[2] / "docs" / "rysunek.png"
                    assert source_image.is_file()
                    page.locator("#fileInput").set_input_files(str(source_image))
                    page.wait_for_function(
                        "document.querySelector('#resultStatus')?.textContent === 'MANUAL EDITING'"
                    )
                    expect(page.locator("#previewImage")).to_be_visible()
                    expect(page.locator("#analyzeButton")).to_be_disabled()
                    expect(page.locator("#drawWallTool")).to_be_enabled()
                    expect(page.locator("#drawRoomTool")).to_be_enabled()
                    expect(page.locator("#startCalibration")).to_be_enabled()
                    expect(page.locator("#removeFile")).to_be_enabled()
                    expect(page.locator("#fitView")).to_be_enabled()
                    expect(page.locator("#geometrySnap")).to_be_enabled()
                    expect(page.locator(".review-toolbar")).to_be_visible()
                    expect(page.locator("#exportReview")).to_be_visible()
                    expect(page.locator("#exportReview")).to_be_enabled()
                    expect(page.locator("#notice")).to_contain_text("This image has not been analysed")

                    drawing = page.locator("#previewImage")
                    bounds = drawing.bounding_box()
                    assert bounds and bounds["width"] > 10 and bounds["height"] > 10
                    page.locator("#drawWallTool").click()
                    drawing.click(position={"x": bounds["width"] * 0.2, "y": bounds["height"] * 0.3})
                    drawing.click(position={"x": bounds["width"] * 0.8, "y": bounds["height"] * 0.3})
                    expect(page.locator("#geometryCount")).to_contain_text("1 manual wall")
                    expect(page.locator("#exportGeometry")).to_be_enabled()
                    expect(page.locator("#exportDxf")).to_be_disabled()
                    expect(page.locator("#exportDwg")).to_be_disabled()

                    page.locator("#startCalibration").click()
                    drawing.click(position={"x": bounds["width"] * 0.25, "y": bounds["height"] * 0.65})
                    drawing.click(position={"x": bounds["width"] * 0.75, "y": bounds["height"] * 0.65})
                    page.locator("#calibrationDistance").fill("4200")
                    page.locator("#calibrationUnit").select_option("mm")
                    page.locator("#applyCalibration").click()
                    expect(page.locator("#calibrationState")).to_have_text("Applied")

                    with page.expect_download() as project_download_info:
                        page.locator("#saveProject").click()
                    project_download = project_download_info.value
                    assert project_download.suggested_filename.endswith(".planline")
                    project_file = Path(temporary) / project_download.suggested_filename
                    project_download.save_as(str(project_file))
                    project_payload = __import__("json").loads(
                        project_file.read_text(encoding="utf-8")
                    )
                    assert project_payload["analysis_result"]["analysis_mode"] == "manual_geometry_only"
                    assert project_payload["review"]["analysis"]["model"] == "none"
                    assert project_payload["review"]["analysis"]["confidence_threshold"] is None
                    assert project_payload["review"]["analysis"]["status"] == "manual_geometry_only"
                    assert len(project_payload["geometry"]) == 1
                    assert project_payload["review"]["calibration"]["known_distance_mm"] == 4200

                    page.locator("#projectInput").set_input_files(str(project_file))
                    page.wait_for_function(
                        "document.querySelector('#notice b')?.textContent === 'Project opened'"
                    )
                    expect(page.locator("#geometryCount")).to_contain_text("1 manual wall")
                    expect(page.locator("#calibrationState")).to_have_text("Applied")
                    with page.expect_download() as svg_download_info:
                        page.locator("#exportGeometry").click()
                    assert svg_download_info.value.suggested_filename.endswith(".svg")
                    _assert_preview_banner_is_the_only_backend_notice(page)

                    # Projects route to Drawing without staging project bytes in
                    # shared-origin Web Storage or IndexedDB.
                    page.goto(url, wait_until="networkidle")
                    expect(page.locator("#dashboardOpenProject")).to_be_enabled()
                    expect(page.locator("#dashboardOpenProject")).to_have_text("Open in Drawing…")
                    page.locator("#dashboardOpenProject").click()
                    page.wait_for_url("**/drawing.html?openProject=1")
                    expect(page.locator("#notice")).to_contain_text("Select Open project")
                    page.locator("#projectInput").set_input_files({
                        "name": "not-a-project.txt",
                        "mimeType": "text/plain",
                        "buffer": b"not a Planline project",
                    })
                    expect(page.locator("#notice b")).to_have_text("Could not open project")
                    expect(page.locator("#notice")).to_contain_text("Unsupported Planline project file")
                    page.locator("#projectInput").set_input_files(str(project_file))
                    page.wait_for_function(
                        "document.querySelector('#notice b')?.textContent === 'Project opened'"
                    )
                    expect(page.locator("#geometryCount")).to_contain_text("1 manual wall")
                    expect(page.locator("#calibrationState")).to_have_text("Applied")
                    assert page.evaluate("new URLSearchParams(window.location.search).has('handoff')") is False

                    # Recent history is metadata-only. Reopening routes to Drawing;
                    # the user selects the source file there rather than staging bytes.
                    page.goto(url, wait_until="networkidle")
                    expect(page.locator(".recent-project-row")).to_be_visible()
                    expect(page.locator(".recent-project-copy strong")).to_have_css("font-size", "14px")
                    expect(page.locator(".recent-project-copy span")).to_have_css("font-size", "12px")
                    expect(page.locator(".recent-project-open")).to_have_text("Open in Drawing")
                    expect(page.locator(".recent-project-open")).to_have_css("font-size", "12px")
                    page.locator(".recent-project-open").click()
                    page.wait_for_url("**/drawing.html?openProject=1")
                    expect(page.locator("#notice")).to_contain_text("Select Open project")
                    page.locator("#projectInput").set_input_files(str(project_file))
                    page.wait_for_function(
                        "document.querySelector('#notice b')?.textContent === 'Project opened'"
                    )
                    expect(page.locator("#geometryCount")).to_contain_text("1 manual wall")

                    page.goto(url + "ocr.html", wait_until="networkidle")
                    _capture_argos(page, "ocr-studio")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("#datasetHint")).to_be_visible()
                    expect(page.locator("#datasetHint")).to_contain_text("installed desktop app")
                    expect(page.locator("#datasetState")).to_have_text("PREVIEW")
                    expect(page.locator("#cropFiles")).to_be_disabled()
                    expect(page.locator("#trainButton")).to_be_disabled()
                    _assert_preview_banner_is_the_only_backend_notice(page)

                    page.goto(url + "settings.html", wait_until="networkidle")
                    _capture_argos(page, "settings")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("h1").first).to_have_text("Settings")
                    expect(page.locator(".settings-nav")).to_have_count(0)
                    expect(page.locator(".settings-layout")).to_have_count(0)
                    for selector in ("#applicationSettings", "#appearanceSettings", "#updateSettings", "#workspaceSettings"):
                        expect(page.locator(selector)).to_be_visible()
                    expect(page.locator("#checkUpdates")).to_be_disabled()
                    expect(page.locator("#installUpdate")).to_be_hidden()
                    _assert_preview_banner_is_the_only_backend_notice(page)
                    for width in (320, 360, 390, 520, 760, 900, 1024, 1280):
                        page.set_viewport_size({"width": width, "height": 900})
                        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"Settings overflows at {width}px"

                    page.set_viewport_size({"width": 1440, "height": 1000})
                    page.goto(url + "documentation/index.html", wait_until="networkidle")
                    _capture_argos(page, "documentation-hub")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator(".documentation-hub")).to_be_visible()
                    expect(page.locator("#documentationSearch")).to_be_visible()
                    expect(page.get_by_role("heading", name="Documentation.")).to_be_visible()
                    page.goto(url + "documentation/ARCHITECTURE.md.html", wait_until="networkidle")
                    _capture_argos(page, "documentation-architecture")
                    expect(page.locator(".documentation-article")).to_be_visible()
                    expect(page.locator(".documentation-prose")).to_contain_text("Current implementation")
                    page.goto(url + "architecture.html", wait_until="networkidle")
                    expect(page).to_have_url(re.compile(r"/documentation/ARCHITECTURE[.]md[.]html$"))
                    expect(page.locator(".documentation-article")).to_be_visible()
                    expect(page.locator(".documentation-prose")).to_contain_text("Current implementation")
                    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                    assert not api_requests, f"The static preview attempted backend requests: {api_requests}"
                    assert not page_errors, f"The static preview raised uncaught browser errors: {page_errors}"
                    assert not asset_errors, f"The static preview requested missing assets: {asset_errors}"
                finally:
                    browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)

