from __future__ import annotations

import re
import socket
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from scripts.build_ui_preview import build_preview


def _serve_preview(site: Path):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    process = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(site)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}/"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Static preview server exited before becoming ready.")
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return process, url
        except (OSError, urllib.error.URLError):
            time.sleep(0.1)
    process.terminate()
    raise RuntimeError("Static preview server did not become ready.")


def _capture_ui_review(page, filename: str, *, full_page: bool = False) -> None:
    """Persist rendered Chromium screenshots for visual review in CI."""
    output = Path("artifacts/ui-review")
    output.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(output / filename), animations="disabled", full_page=full_page)


def _assert_settings_preference_spacing(page) -> None:
    spacing = page.evaluate("""() => {
        const heading = document.querySelector("#preferencesTitle");
        const preference = document.querySelector(".settings-preference:not([hidden])");
        if (!heading || !preference) return null;
        return preference.getBoundingClientRect().top - heading.getBoundingClientRect().bottom;
    }""")
    assert spacing is not None and spacing >= 10, (
        f"Settings preference control overlaps its heading (gap={spacing!r}px)."
    )


def test_dashboard_has_clear_primary_action_and_dark_first_theme() -> None:
    with TemporaryDirectory(prefix="planline-ui-refresh-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 1000}, color_scheme="dark")
                page.goto(url, wait_until="networkidle")
                page.evaluate("sessionStorage.clear()")
                page.evaluate("""sessionStorage.setItem("planline-recent-projects-v1", JSON.stringify([
                    {fileName: "kitchen.planline", sourceName: "Kitchen renovation plan.pdf", openedAt: "2026-11-29T10:30:00.000Z"}
                ]))""")
                page.reload(wait_until="networkidle")

                expect(page.locator('link[rel="stylesheet"][href$="planline-ui.css"]')).to_have_count(1)
                expect(page.locator(".projects-heading")).to_be_visible()
                expect(page.locator("#dashboardOpenProject")).to_be_visible()
                expect(page.locator(".dashboard-recents")).to_be_visible()
                expect(page.locator(".project-start")).to_have_count(0)
                expect(page.get_by_role("heading", name="Recently opened")).to_be_visible()
                expect(page.locator('link[rel="stylesheet"][href$="product-shell.css"]')).to_have_count(0)
                expect(page.locator('link[rel="stylesheet"][href$="planline-studio.css"]')).to_have_count(0)
                expect(page.locator('link[href^="https://fonts.googleapis.com"]')).to_have_count(0)
                expect(page.locator(".projects-status-row")).to_be_hidden()
                expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", "#10171e")
                expect(page.get_by_role("link", name="New drawing")).to_have_attribute("href", "drawing.html")
                expect(page.get_by_role("heading", name="Recently opened")).to_be_visible()
                expect(page.get_by_text("Kitchen renovation plan.pdf")).to_be_visible()
                expect(page.locator(".recent-project-cover")).to_be_visible()
                assert page.locator("#recentProjectsList").evaluate("(node) => getComputedStyle(node).display") == "grid"
                status_height = page.locator(".projects-status-row").evaluate("(node) => node.getBoundingClientRect().height")
                assert status_height <= 90, f"Application status should remain compact, got {status_height}px"
                assert page.locator(".projects-heading").bounding_box()["y"] < page.locator(".dashboard-recents").bounding_box()["y"]
                recent_open = page.get_by_role("button", name="Find kitchen.planline to reopen")
                expect(recent_open).to_be_visible()
                expect(recent_open).to_be_enabled()
                with page.expect_file_chooser() as chooser_info:
                    recent_open.click()
                chooser_info.value.set_files([])
                clear_history = page.get_by_role("button", name="Clear list")
                expect(clear_history).to_be_visible()
                expect(clear_history).to_be_enabled()
                clear_history.click()
                empty_recent = page.locator(".recent-projects-empty")
                expect(empty_recent).to_contain_text("No drawings yet")
                assert empty_recent.evaluate("(node) => node.getBoundingClientRect().height") <= 150, (
                    "An empty recent-drawings state should not dominate the Projects landing page."
                )
                handoff = page.evaluate("""async () => {
                    const source = new File(["sample project payload"], "handoff.planline", {type: "application/json"});
                    const handoffId = await window.PlanlineRecentProjects.queueFile(source);
                    return {
                        handoffId,
                        pending: sessionStorage.getItem("planline-preview-project-handoff-v1") !== null,
                        indexedDbNames: (await indexedDB.databases()).map(database => database.name)
                    };
                }""")
                assert handoff["handoffId"]
                assert handoff["pending"] is True
                assert "planline-project-handoff" not in handoff["indexedDbNames"]
                other_tab = page.context.new_page()
                other_tab.goto(url, wait_until="networkidle")
                assert other_tab.evaluate(
                    "sessionStorage.getItem('planline-preview-project-handoff-v1')"
                ) is None
                other_tab.close()
                restored = page.evaluate("""async handoffId => {
                    const file = await window.PlanlineRecentProjects.takeQueuedFile(handoffId);
                    return {name: file?.name, text: await file?.text()};
                }""", handoff["handoffId"])
                assert restored["name"] == "handoff.planline"
                assert restored["text"] == "sample project payload"
                assert page.evaluate(
                    "sessionStorage.getItem('planline-preview-project-handoff-v1')"
                ) is None
                expect(page.get_by_role("navigation", name="Primary navigation").get_by_role("link", name="Projects")).to_have_attribute("aria-current", "page")

                background = page.locator("body").evaluate("(node) => getComputedStyle(node).backgroundColor")
                assert background == "rgb(16, 23, 30)", f"Unexpected dark theme background: {background}"
                _capture_ui_review(page, "projects-desktop-dark.png")

                page.get_by_role("button", name="Switch to light theme").click()
                expect(page.locator("html")).to_have_attribute("data-theme", "light")
                expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", "#f2f3f1")
                page.wait_for_function("getComputedStyle(document.body).backgroundColor === 'rgb(242, 243, 241)'")
                light_background = page.locator("body").evaluate("(node) => getComputedStyle(node).backgroundColor")
                assert light_background == "rgb(242, 243, 241)", f"Unexpected light theme background: {light_background}"
                _capture_ui_review(page, "projects-desktop-light.png")
                expect(page.get_by_role("button", name="Switch to dark theme")).to_be_visible()
                icon_alignment = page.locator("#themeToggle").evaluate("""button => {
                    const buttonBox = button.getBoundingClientRect();
                    const iconBox = button.querySelector("svg").getBoundingClientRect();
                    return {
                        width: buttonBox.width,
                        height: buttonBox.height,
                        horizontalOffset: Math.abs(buttonBox.left + buttonBox.width / 2 - iconBox.left - iconBox.width / 2),
                        verticalOffset: Math.abs(buttonBox.top + buttonBox.height / 2 - iconBox.top - iconBox.height / 2)
                    };
                }""")
                assert abs(icon_alignment["width"] - icon_alignment["height"]) < 1
                assert icon_alignment["horizontalOffset"] <= 1
                assert icon_alignment["verticalOffset"] <= 1
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


def test_mobile_navigation_and_workspaces_fit_viewport() -> None:
    with TemporaryDirectory(prefix="planline-ui-mobile-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=1)
                page.goto(url, wait_until="networkidle")
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Dashboard has horizontal overflow."
                _capture_ui_review(page, "projects-mobile.png")

                menu = page.get_by_role("button", name="Open navigation")
                expect(menu).to_be_visible()
                menu.click()
                expect(page.get_by_role("button", name="Close navigation")).to_have_attribute("aria-expanded", "true")
                expect(page.get_by_role("navigation", name="Primary navigation").get_by_role("link", name="Drawing")).to_be_visible()

                page.goto(url.rstrip("/") + "/drawing.html", wait_until="networkidle")
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Drawing workspace has horizontal overflow."
                expect(page.locator("#dropzone")).to_be_visible()
                expect(page.locator("#dropzone")).not_to_have_attribute("aria-disabled", "true")
                expect(page.locator("#fileInput")).to_be_enabled()
                expect(page.locator("#analyzeButton")).to_be_disabled()
                expect(page.locator("#previewImage")).to_be_hidden()
                expect(page.locator("#emptyState")).to_be_visible()
                expect(page.locator("#resultStatus")).to_have_text("NOT ANALYSED")
                _capture_ui_review(page, "drawing-mobile.png")
                advanced = page.locator("#advancedGeometryTools")
                expect(advanced).not_to_have_attribute("open", "")
                # The preview has no backend analysis; simulate the analysed
                # layout state before inspecting downstream tools.
                page.locator("body").evaluate("(node) => node.dataset.planlineStage = 'analysed'")
                page.get_by_text("Scale & geometry tools").click()
                expect(advanced).to_have_attribute("open", "")
                expect(page.locator("#calibrationHeading")).to_be_visible()
                geometry_details = page.locator("#geometryDetails")
                expect(geometry_details).to_be_visible()
                expect(geometry_details).to_have_js_property("tagName", "SECTION")
                expect(page.locator("#drawWallTool")).to_be_visible()
                expect(page.locator("#drawRoomTool")).to_be_visible()
                expect(page.locator("#exportDxf")).to_be_visible()
                expect(page.locator("#manualCalibrationHeading")).to_be_visible()
                expect(page.locator("#startCalibration")).to_be_visible()
                expect(page.locator("#calibrationDistance")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
                _capture_ui_review(page, "drawing-mobile-geometry-expanded.png", full_page=True)

                page.goto(url.rstrip("/") + "/ocr.html", wait_until="networkidle")
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "OCR Studio has horizontal overflow."
                expect(page.locator("#ocrStudio")).to_be_visible()
                ocr_top_gap = page.evaluate("""() => {
                    const header = document.querySelector(".topbar").getBoundingClientRect();
                    const hero = document.querySelector(".studio-hero").getBoundingClientRect();
                    return hero.top - header.bottom;
                }""")
                assert 16 <= ocr_top_gap <= 36, f"OCR Studio has excessive mobile top spacing: {ocr_top_gap}px"
                _capture_ui_review(page, "ocr-mobile.png")
                _capture_ui_review(page, "ocr-mobile-full.png", full_page=True)

                page.set_viewport_size({"width": 1440, "height": 1000})
                page.goto(url.rstrip("/") + "/ocr.html", wait_until="networkidle")
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth"), "OCR Studio has horizontal overflow on desktop."
                _capture_ui_review(page, "ocr-desktop-full.png", full_page=True)

                page.set_viewport_size({"width": 390, "height": 844})
                page.goto(url.rstrip("/") + "/settings.html", wait_until="networkidle")
                assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Settings has horizontal overflow."
                expect(page.get_by_role("heading", name="Settings")).to_be_visible()
                expect(page.locator('link[rel="stylesheet"][href$="planline-ui.css"]')).to_have_count(1)
                expect(page.locator("#appearancePreference")).to_be_visible()
                _assert_settings_preference_spacing(page)
                # Static Pages must not imply that local services are running.
                expect(page.locator(".settings-runtime-preference")).to_be_hidden()
                _capture_ui_review(page, "settings-mobile.png")
                _capture_ui_review(page, "settings-mobile-full.png", full_page=True)

                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)



def test_settings_preferences_are_wired_to_shared_theme_and_runtime_status() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(web_dir)))
    thread = __import__("threading").Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route("**/api/health", lambda route: route.fulfill(json={
                "status": "ok", "version": "0.2.0", "detector_weights_present": True,
                "ocr_available": True,
            }))
            page.route("**/api/updates/check", lambda route: route.fulfill(json={
                "status": "no_release", "current_version": "0.2.0",
                "message": "No stable release is published yet.",
            }))
            page.goto(f"http://127.0.0.1:{server.server_port}/settings.html", wait_until="networkidle")
            preference = page.locator("#appearancePreference")
            expect(preference).to_be_visible()
            expect(preference).to_have_value("dark")
            expect(page.locator("#settingsRuntimeStatus")).to_contain_text("Online")
            preference.select_option("light")
            expect(page.locator("html")).to_have_attribute("data-theme", "light")
            expect(page.locator("#themeToggle")).to_have_attribute("aria-label", "Switch to dark theme")
            page.locator("#themeToggle").click()
            expect(preference).to_have_value("dark")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)




def test_desktop_uses_horizontal_gallery_header_and_mobile_menu() -> None:
    with TemporaryDirectory(prefix="planline-app-shell-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                desktop = browser.new_page(viewport={"width": 1440, "height": 960})
                desktop.goto(url, wait_until="networkidle")
                header = desktop.locator(".topbar")
                main = desktop.locator("body[data-page] > main")
                expect(header).to_be_visible()
                nav = desktop.get_by_role("navigation", name="Primary navigation")
                expect(nav).to_be_visible()
                desktop_geometry = header.evaluate("""node => {
                    const box = node.getBoundingClientRect();
                    const nav = node.querySelector('#primaryNavigation');
                    return {
                        left: box.left,
                        right: box.right,
                        height: box.height,
                        position: getComputedStyle(node).position,
                        direction: getComputedStyle(nav).flexDirection
                    };
                }""")
                main_geometry = main.evaluate("""node => {
                    const box = node.getBoundingClientRect();
                    const header = document.querySelector('.topbar').getBoundingClientRect();
                    return {top: box.top, headerBottom: header.bottom};
                }""")
                assert desktop_geometry["position"] == "sticky"
                assert desktop_geometry["left"] <= 1
                assert desktop_geometry["right"] >= 1439
                assert 64 <= desktop_geometry["height"] <= 72
                assert desktop_geometry["direction"] == "row"
                assert main_geometry["top"] >= main_geometry["headerBottom"] - 1
                assert desktop.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                expect(nav.get_by_role("link", name="Drawing", exact=True)).to_be_visible()
                expect(nav.get_by_role("link", name="OCR Studio", exact=True)).to_be_visible()

                mobile = browser.new_page(viewport={"width": 390, "height": 844})
                mobile.goto(url, wait_until="networkidle")
                expect(mobile.locator(".topbar")).to_be_visible()
                expect(mobile.locator(".nav-menu-toggle")).to_be_visible()
                expect(mobile.get_by_role("navigation", name="Primary navigation")).to_be_hidden()
                assert mobile.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                mobile.locator(".nav-menu-toggle").click()
                expect(mobile.get_by_role("navigation", name="Primary navigation")).to_be_visible()
                assert mobile.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


def test_projects_dashboard_has_clear_actions_into_the_workspaces() -> None:
    with TemporaryDirectory(prefix="planline-projects-dashboard-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.goto(url, wait_until="networkidle")
                expect(page.get_by_role("heading", name="Projects", level=1)).to_be_visible()
                expect(page.locator(".projects-actions a.primary-button")).to_have_attribute("href", "drawing.html")
                expect(page.locator(".projects-actions a.primary-button")).to_contain_text("New drawing")
                expect(page.locator("#dashboardOpenProject")).to_be_visible()
                expect(page.get_by_role("navigation", name="Primary navigation").get_by_role("link", name="Drawing")).to_be_visible()
                expect(page.get_by_role("navigation", name="Primary navigation").get_by_role("link", name="OCR Studio")).to_be_visible()
                expect(page.locator("#recentProjectsList .recent-projects-empty")).to_be_visible()
                empty_action = page.locator("#recentProjectsList .recent-projects-empty .primary-button")
                expect(empty_action).to_have_attribute("href", "drawing.html")
                expect(page.locator(".project-workflow")).to_have_count(0)
                empty_action.click()
                expect(page).to_have_url(re.compile(r"/drawing\.html$"))
                expect(page.locator("#sourceDrawing")).to_be_visible()
                page.goto(url, wait_until="networkidle")
                page.locator(".projects-actions a.primary-button").click()
                expect(page).to_have_url(re.compile(r"/drawing\.html$"))
                expect(page.locator("#sourceDrawing")).to_be_visible()
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)

def test_detection_review_stays_inside_the_drawing_workbench() -> None:
    with TemporaryDirectory(prefix="planline-drawing-review-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                page.goto(url.rstrip("/") + "/drawing.html", wait_until="networkidle")
                review = page.locator("#candidateReview")
                canvas = page.locator("#canvasWrap")
                expect(review).to_be_hidden()
                expect(canvas).to_be_visible()
                # The static preview has no analysis result, so test the
                # downstream layout directly without pretending the workflow
                # navigation can unlock real analysis-dependent content.
                pipeline = page.locator("#sourceDrawing details.pipeline-details")
                pipeline.locator("summary").click()
                expect(pipeline.locator(".pipeline li")).to_have_count(5)

                page.locator("body").evaluate("(node) => node.dataset.planlineStage = 'analysed'")
                expect(review).to_be_visible()
                assert review.locator("xpath=..").get_attribute("class") == "drawing-panel"
                assert canvas.evaluate("(node) => node.compareDocumentPosition(document.querySelector('#candidateReview')) & Node.DOCUMENT_POSITION_FOLLOWING")
                sidebar = page.locator(".workspace > .sidebar")
                expect(sidebar).to_be_visible()
                sidebar_metrics = sidebar.evaluate("""node => {
                    const style = getComputedStyle(node);
                    return {
                        position: style.position,
                        maxHeight: style.maxHeight,
                        overflowY: style.overflowY,
                        clientHeight: node.clientHeight,
                        scrollHeight: node.scrollHeight
                    };
                }""")
                assert sidebar_metrics["position"] == "static", sidebar_metrics
                assert sidebar_metrics["maxHeight"] == "none", sidebar_metrics
                assert sidebar_metrics["overflowY"] == "visible", sidebar_metrics
                advanced_is_outside_sidebar = page.locator("#advancedGeometryTools").evaluate(
                    "node => !node.closest('.sidebar')"
                )
                assert advanced_is_outside_sidebar

                # Open the disclosure directly: workflow navigation correctly
                # redirects to analysis when no real drawing has been analysed.
                page.locator("#advancedGeometryTools").evaluate("(node) => { node.open = true; }")
                expect(page.locator("#advancedGeometryTools")).to_have_attribute("open", "")
                expect(page.locator("#geometryDetails")).to_be_visible()
                expect(page.locator("#geometryDetails")).to_have_js_property("tagName", "SECTION")
                expect(page.locator("#drawWallTool")).to_be_visible()
                expect(page.locator("#drawRoomTool")).to_be_visible()
                expect(page.locator("#exportDxf")).to_be_visible()
                expect(page.locator("#manualCalibrationHeading")).to_be_visible()
                expect(page.locator("#startCalibration")).to_be_visible()
                expect(page.locator("#calibrationDistance")).to_be_visible()
                expect(page.locator(".workflow-guide-hint")).to_have_count(0)

                image_options = page.locator("#sourceDrawing details.advanced-options")
                image_options.locator("summary").click()
                for control in ("#confidenceThreshold", "#brightnessControl", "#contrastControl"):
                    expect(page.locator(control)).to_be_visible()

                chain = page.locator("#chainChecker")
                chain.locator("summary").click()
                for control in ("#overallValue", "#chainUnit", "#chainTolerance", "#checkChain"):
                    expect(page.locator(control)).to_be_visible()

                network = page.locator("#dimensionNetworkDetails")
                network.locator(":scope > summary").click()
                for control in ("#dimensionGraphNodes", "#dimensionGraphTolerance", "#addDimensionConstraint", "#solveDimensionNetwork"):
                    expect(page.locator(control)).to_be_visible()

                advanced_width = page.locator("#advancedGeometryTools").evaluate("node => node.getBoundingClientRect().width")
                main_width = page.locator("main").evaluate("node => node.getBoundingClientRect().width")
                assert advanced_width >= main_width * 0.85, (advanced_width, main_width)
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                _capture_ui_review(page, "drawing-desktop-geometry-expanded.png", full_page=True)
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)






def test_settings_remains_a_single_column_page_without_secondary_navigation() -> None:
    with TemporaryDirectory(prefix="planline-settings-single-column-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                for width in (1440, 1024, 390):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.goto(url.rstrip("/") + "/settings.html", wait_until="networkidle")
                    _assert_settings_preference_spacing(page)
                    _capture_ui_review(page, f"settings-single-column-{width}.png", full_page=True)
                    expect(page.get_by_role("navigation", name="Settings sections")).to_have_count(0)
                    expect(page.locator(".settings-nav")).to_have_count(0)
                    expect(page.locator(".settings-layout")).to_have_count(0)
                    for selector in ("#applicationSettings", "#appearanceSettings", "#updateSettings", "#workspaceSettings"):
                        expect(page.locator(selector)).to_be_visible()
                    geometry = page.evaluate("""() => {
                        const main = document.querySelector('main.settings-main').getBoundingClientRect();
                        const content = document.querySelector('.settings-content').getBoundingClientRect();
                        const cards = ['applicationSettings', 'appearanceSettings', 'updateSettings', 'workspaceSettings']
                            .map(id => document.getElementById(id)?.getBoundingClientRect().top ?? null);
                        return {
                            width: innerWidth,
                            pageWidth: document.documentElement.scrollWidth,
                            main: {left: main.left, right: main.right},
                            content: {left: content.left, right: content.right},
                            cards,
                            sticky: [...document.querySelectorAll('main.settings-main *')].filter(node => getComputedStyle(node).position === 'sticky').length
                        };
                    }""")
                    assert geometry["pageWidth"] <= geometry["width"], geometry
                    assert geometry["content"]["left"] > geometry["main"]["left"], geometry
                    assert geometry["content"]["right"] < geometry["main"]["right"], geometry
                    assert len(geometry["cards"]) == 4
                    assert geometry["cards"] == sorted(geometry["cards"]), geometry
                    assert geometry["sticky"] == 0, geometry

                    header_geometry = page.evaluate("""() => {
                        const header = document.querySelector(".topbar").getBoundingClientRect();
                        const brand = document.querySelector(".brand").getBoundingClientRect();
                        const navigation = document.querySelector("#primaryNavigation").getBoundingClientRect();
                        const main = document.querySelector("main.settings-main").getBoundingClientRect();
                        return {
                            header: {top: header.top, bottom: header.bottom, height: header.height},
                            brand: {top: brand.top, bottom: brand.bottom},
                            navigation: {top: navigation.top, bottom: navigation.bottom},
                            mainTop: main.top
                        };
                    }""")
                    assert header_geometry["mainTop"] >= header_geometry["header"]["bottom"] - 1, header_geometry
                    if 760 < width <= 1120:
                        assert header_geometry["header"]["height"] > 90, header_geometry
                        assert header_geometry["navigation"]["top"] >= header_geometry["brand"]["bottom"] - 1, header_geometry
                        assert header_geometry["navigation"]["bottom"] <= header_geometry["header"]["bottom"] + 1, header_geometry
                        theme_geometry = page.locator(".theme-toggle").evaluate("""button => {
                            const buttonBox = button.getBoundingClientRect();
                            const navBox = document.querySelector("#primaryNavigation").getBoundingClientRect();
                            return {
                                button: {left: buttonBox.left, right: buttonBox.right, top: buttonBox.top, bottom: buttonBox.bottom, width: buttonBox.width, height: buttonBox.height},
                                nav: {left: navBox.left, right: navBox.right, top: navBox.top, bottom: navBox.bottom}
                            };
                        }""")
                        assert theme_geometry["button"]["left"] >= theme_geometry["nav"]["left"], theme_geometry
                        assert theme_geometry["button"]["right"] <= theme_geometry["nav"]["right"], theme_geometry
                        assert theme_geometry["button"]["top"] >= theme_geometry["nav"]["top"], theme_geometry
                        assert theme_geometry["button"]["bottom"] <= theme_geometry["nav"]["bottom"], theme_geometry
                        assert abs(theme_geometry["button"]["width"] - theme_geometry["button"]["height"]) <= 1, theme_geometry
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)

def test_mobile_drawing_places_canvas_before_advanced_tools() -> None:
    with TemporaryDirectory(prefix="planline-mobile-canvas-flow-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.goto(url.rstrip("/") + "/drawing.html", wait_until="networkidle")
                page.locator("body").evaluate("(node) => node.dataset.planlineStage = 'analysed'")
                positions = page.evaluate("""() => {
                    const top = selector => {
                        const node = document.querySelector(selector);
                        return node ? node.getBoundingClientRect().top + window.scrollY : null;
                    };
                    return {
                        openProject: top("#openProject"),
                        analyse: top("#analyzeButton"),
                        canvas: top("#canvasWrap"),
                        review: top("#candidateReview"),
                        imageOptions: top("details.advanced-options"),
                        geometryOptions: top("details.advanced-workflow-tools")
                    };
                }""")
                assert positions["openProject"] < positions["analyse"]
                assert positions["analyse"] < positions["canvas"]
                assert positions["canvas"] < positions["review"]
                assert positions["review"] < positions["imageOptions"]
                assert positions["imageOptions"] < positions["geometryOptions"]
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")

                page.evaluate("""() => {
                    const toolbar = document.querySelector(".drawing-toolbar");
                    window.scrollTo(0, window.scrollY + toolbar.getBoundingClientRect().top + 160);
                }""")
                page.wait_for_timeout(80)
                toolbar_top = page.locator(".drawing-toolbar").evaluate("node => node.getBoundingClientRect().top")
                assert abs(toolbar_top - 62) <= 2
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)




def test_drawing_toolbar_keeps_save_visible_and_canvas_is_primary() -> None:
    with TemporaryDirectory(prefix="planline-canvas-first-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.goto(url.rstrip("/") + "/drawing.html", wait_until="networkidle")
                toolbar = page.locator(".drawing-toolbar")
                save = toolbar.locator("#saveProject")
                expect(save).to_be_visible()
                expect(save).to_be_disabled()
                canvas = page.locator("#canvasWrap")
                expect(canvas).to_be_visible()
                geometry = canvas.evaluate("""node => {
                    const box = node.getBoundingClientRect();
                    const image = document.querySelector('#previewImage').getBoundingClientRect();
                    const empty = document.querySelector('#emptyState').getBoundingClientRect();
                    return {
                        height: box.height,
                        imageVisible: image.width > 0 && image.height > 0,
                        emptyStateVisible: empty.width > 0 && empty.height > 0
                    };
                }""")
                assert geometry["height"] >= 430
                assert geometry["imageVisible"] is False
                assert geometry["emptyStateVisible"] is True
                assert page.locator("#saveProject").evaluate("node => node.closest('.review-toolbar') === null")
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)





def test_generated_documentation_and_architecture_share_the_app_shell() -> None:
    with TemporaryDirectory(prefix="planline-documentation-shell-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                for route, content_selector, screenshot_name in [
                    ("/documentation/index.html", ".documentation-hub", "documentation-desktop.png"),
                    ("/documentation/ARCHITECTURE.md.html", ".documentation-article", "architecture-desktop.png"),
                ]:
                    page.goto(url.rstrip("/") + route, wait_until="networkidle")
                    _capture_ui_review(page, screenshot_name)
                    header = page.locator(".topbar")
                    expect(header).to_be_visible()
                    geometry = header.evaluate("""node => {
                        const box = node.getBoundingClientRect();
                        const nav = node.querySelector('#primaryNavigation');
                        return {
                            width: box.width,
                            height: box.height,
                            position: getComputedStyle(node).position,
                            direction: getComputedStyle(nav).flexDirection
                        };
                    }""")
                    assert geometry["width"] >= 1439
                    assert geometry["height"] <= 72
                    assert geometry["position"] == "sticky"
                    assert geometry["direction"] == "row"
                    expect(page.locator(content_selector)).to_be_visible()
                    expect(page.get_by_role("status", name="Static preview notice")).to_be_visible()
                    if route == "/documentation/index.html":
                        hub_search = page.locator("#documentationSearch")
                        hub_search.fill("no-such-document")
                        expect(page.locator("#documentationEmptyState")).to_be_visible()
                        page.locator("#documentationSearchClear").click()
                        expect(page.locator("#documentationEmptyState")).to_be_hidden()
                        assert hub_search.input_value() == ""
                    assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")

                article_url = url.rstrip("/") + "/documentation/ENGINEERING_ROADMAP.md.html"
                page.goto(article_url, wait_until="networkidle")
                expect(page.locator(".topbar")).to_be_visible()
                expect(page.locator(".documentation-outline")).to_be_visible()
                expect(page.locator(".documentation-article")).to_be_visible()
                expect(page.locator(".documentation-article-heading h1")).to_have_count(1)
                expect(page.locator(".documentation-prose > h1")).to_have_count(0)
                expect(page.locator(".documentation-sidebar")).to_have_count(0)
                expect(page.locator("#documentationSidebarSearch")).to_have_count(0)
                expect(page.locator(".documentation-prose")).to_contain_text("Explicitly not implemented")
                reader_styles = page.locator(".documentation-article").evaluate("""node => {
                    const style = getComputedStyle(node);
                    const prose = getComputedStyle(document.querySelector(".documentation-prose"));
                    const stylesheet = [...document.styleSheets].some(sheet =>
                        sheet.href && new URL(sheet.href).pathname.endsWith("/planline-ui.css")
                    );
                    return {
                        background: style.backgroundColor,
                        border: style.borderTopWidth,
                        padding: style.padding,
                        fontSize: parseFloat(prose.fontSize),
                        lineHeight: prose.lineHeight,
                        stylesheet
                    };
                }""")
                assert reader_styles["stylesheet"], "The generated document reader did not load the canonical stylesheet"
                assert reader_styles["background"] not in {"transparent", "rgba(0, 0, 0, 0)"}
                assert reader_styles["border"] != "0px"
                assert reader_styles["padding"] != "0px"
                assert reader_styles["fontSize"] >= 15
                first_section_style = page.locator(".documentation-prose > h2").first.evaluate("""node => {
                    const style = getComputedStyle(node);
                    return {marginTop: style.marginTop, paddingTop: style.paddingTop, borderTopWidth: style.borderTopWidth};
                }""")
                assert float(first_section_style["marginTop"].removesuffix("px")) >= 24
                assert float(first_section_style["paddingTop"].removesuffix("px")) >= 16
                assert float(first_section_style["borderTopWidth"].removesuffix("px")) >= 1
                _capture_ui_review(page, "documentation-article-desktop.png")

                outline = page.locator(".documentation-outline")
                expect(outline.locator("summary")).to_have_text("On this page")
                assert outline.locator("a").count() > 0
                assert page.locator(".documentation-file").count() == 0
                first_anchor = outline.locator("a").first
                target = first_anchor.get_attribute("href")
                assert target and target.startswith("#")
                heading_id = target[1:]
                target_heading = page.locator(f'.documentation-prose [id="{heading_id}"]')
                expect(target_heading).to_have_count(1)
                first_anchor.click()
                expect(page).to_have_url(re.compile(r"#.+$"))
                expect(target_heading).to_be_in_viewport()
                assert page.evaluate("""id => {
                    const heading = document.querySelector('.documentation-prose #' + CSS.escape(id));
                    const header = document.querySelector('.topbar');
                    return Boolean(heading && heading.getBoundingClientRect().top >=
                        (header ? Math.min(header.getBoundingClientRect().bottom, innerHeight) : 0));
                }""", heading_id)

                page.set_viewport_size({"width": 390, "height": 844})
                page.goto(article_url, wait_until="networkidle")
                expect(page.locator(".topbar")).to_be_visible()
                expect(page.locator(".documentation-article")).to_be_visible()
                expect(page.locator(".documentation-outline")).to_be_visible()
                expect(page.locator(".documentation-sidebar")).to_have_count(0)
                expect(page.locator(".nav-menu-toggle")).to_be_visible()
                expect(page.locator("#primaryNavigation")).to_be_hidden()
                page.locator(".nav-menu-toggle").click()
                expect(page.locator("#primaryNavigation")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
                _capture_ui_review(page, "documentation-article-mobile.png")
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


def _assert_responsive_geometry(page, groups: dict[str, list[str]], route: str, width: int) -> None:
    """Check real rendered sibling bounds, not just CSS selectors or scroll width."""
    metrics = page.evaluate("""groups => {
      const viewport = document.documentElement.clientWidth;
      const rectFor = (node, selector, index) => {
        const style = getComputedStyle(node);
        const rect = node.getBoundingClientRect();
        if (style.display === "none" || style.visibility === "hidden" || rect.width < 1 || rect.height < 1) return null;
        return {
          selector, index,
          left: rect.left, right: rect.right,
          top: rect.top, bottom: rect.bottom,
          width: rect.width, height: rect.height
        };
      };
      const output = {};
      for (const [name, selectors] of Object.entries(groups)) {
        output[name] = selectors.flatMap(selector =>
          [...document.querySelectorAll(selector)].map((node, index) => rectFor(node, selector, index))
            .filter(Boolean)
        );
      }
      const collisions = [];
      for (const [name, boxes] of Object.entries(output)) {
        for (let i = 0; i < boxes.length; i++) {
          const a = boxes[i];
          if (a.left < -1 || a.right > viewport + 1) {
            collisions.push({group: name, kind: "outside viewport", element: a});
          }
          for (let j = i + 1; j < boxes.length; j++) {
            const b = boxes[j];
            const overlapX = Math.min(a.right, b.right) - Math.max(a.left, b.left);
            const overlapY = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
            if (overlapX > 1 && overlapY > 1) {
              collisions.push({group: name, kind: "overlap", first: a, second: b});
            }
          }
        }
      }
      return {
        viewport,
        documentWidth: document.documentElement.scrollWidth,
        bodyWidth: document.body.scrollWidth,
        groups: output,
        collisions
      };
    }""", groups)
    assert metrics["documentWidth"] <= metrics["viewport"] + 1, (
        f"{route} horizontal overflow at {width}px: {metrics}"
    )
    assert metrics["bodyWidth"] <= metrics["viewport"] + 1, (
        f"{route} body overflow at {width}px: {metrics}"
    )
    assert not metrics["collisions"], (
        f"{route} layout collision at {width}px: {metrics['collisions']}"
    )


def test_workspace_layouts_reflow_without_overlapping_at_breakpoints() -> None:
    """Exercise the real Pages build at narrow, breakpoint-edge, tablet and desktop widths."""
    with TemporaryDirectory(prefix="planline-responsive-geometry-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
                page.add_init_script("""sessionStorage.setItem("planline-recent-projects-v1", JSON.stringify([
                  {
                    fileName: "kitchen-extension-review-2026.planline",
                    sourceName: "Downstairs kitchen, laundry and living-area renovation — revised floor plan.pdf",
                    openedAt: "2026-12-10T00:00:00.000Z"
                  }
                ]));""")
                widths = (320, 360, 390, 520, 640, 760, 761, 768, 820, 900, 1024, 1180, 1280, 1440, 1920)
                screenshot_widths = {320, 390, 768, 1024, 1440}

                for width in widths:
                    page.set_viewport_size({"width": width, "height": 900})

                    # Projects: heading/actions and the recent-file tile must
                    # remain separate, with buttons kept inside their flex row.
                    page.goto(url, wait_until="networkidle")
                    expect(page.locator(".recent-project-row")).to_be_visible()
                    _assert_responsive_geometry(page, {
                        "projects-heading": [".projects-heading-copy", ".projects-actions"],
                        "projects-actions": [".projects-actions > a", ".projects-actions > button"],
                        "recent-file-card": [".recent-project-cover", ".recent-project-copy", ".recent-project-footer"],
                    }, "Projects", width)
                    if width in screenshot_widths:
                        _capture_ui_review(page, f"responsive-projects-{width}.png", full_page=True)
                    if width <= 760:
                        page.locator(".nav-menu-toggle").click()
                        menu_geometry = page.locator("#primaryNavigation").evaluate("""node => {
                          const rect = node.getBoundingClientRect();
                          const theme = document.querySelector("#themeToggle").getBoundingClientRect();
                          return {
                            viewport: document.documentElement.clientWidth,
                            menu: {left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom},
                            theme: {left: theme.left, right: theme.right, top: theme.top, bottom: theme.bottom}
                          };
                        }""")
                        assert menu_geometry["menu"]["left"] >= 0, menu_geometry
                        assert menu_geometry["menu"]["right"] <= menu_geometry["viewport"] + 1, menu_geometry
                        assert menu_geometry["theme"]["left"] >= menu_geometry["menu"]["left"], menu_geometry
                        assert menu_geometry["theme"]["right"] <= menu_geometry["menu"]["right"] + 1, menu_geometry
                        assert menu_geometry["theme"]["top"] >= menu_geometry["menu"]["top"], menu_geometry
                        assert menu_geometry["theme"]["bottom"] <= menu_geometry["menu"]["bottom"] + 1, menu_geometry
                        if width in screenshot_widths:
                            _capture_ui_review(page, f"responsive-projects-menu-{width}.png", full_page=True)
                        page.locator(".nav-menu-toggle").click()

                    # Drawing: the source sidebar, canvas panel and toolbar
                    # controls may stack or wrap, but may never collide.
                    page.goto(url.rstrip("/") + "/drawing.html", wait_until="networkidle")
                    _assert_responsive_geometry(page, {
                        "drawing-columns": [".workspace > .sidebar", ".workspace > .drawing-panel"],
                        "drawing-toolbar": [".drawing-toolbar > div:first-child", ".drawing-toolbar > .toolbar-actions"],
                        "drawing-controls": ["#saveProject", ".zoom-controls", "#overlayToggle", "#viewTag"],
                        "drawing-workflow": [".workflow-steps > li"],
                    }, "Drawing", width)
                    if width in screenshot_widths:
                        _capture_ui_review(page, f"responsive-drawing-{width}.png", full_page=True)

                    # OCR Studio: its explainer, workflow cards and editor
                    # columns are the most content-dense responsive surface.
                    page.goto(url.rstrip("/") + "/ocr.html", wait_until="networkidle")
                    _assert_responsive_geometry(page, {
                        "ocr-hero": [".studio-hero > div", ".studio-hero > p"],
                        "ocr-workflow": [".studio-workflow > a"],
                        "ocr-columns": [".studio-workspace > .studio-sidebar", ".studio-workspace > .studio-main"],
                    }, "OCR Studio", width)
                    if width in screenshot_widths:
                        _capture_ui_review(page, f"responsive-ocr-{width}.png", full_page=True)

                    # Settings: avoid collisions between badges and headings,
                    # the two preference columns and update actions.
                    page.goto(url.rstrip("/") + "/settings.html", wait_until="networkidle")
                    _assert_responsive_geometry(page, {
                        "about-heading": ["#aboutPlanlineTitle", "#currentVersion"],
                        "updates-heading": ["#updatesTitle", "#updateIndicator"],
                        "preference-columns": [".settings-preferences-grid > *"],
                        "update-actions": [".update-actions > *"],
                        "settings-cards": [".settings-content > .settings-card"],
                    }, "Settings", width)
                    if width in screenshot_widths:
                        _capture_ui_review(page, f"responsive-settings-{width}.png", full_page=True)

                # Generated documentation uses a different body class from
                # app pages, so check its layout independently at key widths.
                for width in (390, 761, 1024, 1180, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    for route in (
                        "documentation/index.html",
                        "documentation/ENGINEERING_ROADMAP.md.html",
                    ):
                        page.goto(url.rstrip("/") + "/" + route, wait_until="networkidle")
                        if route == "documentation/index.html":
                            expect(page.locator(".documentation-hub")).to_be_visible()
                            _assert_responsive_geometry(page, {
                                "documentation-library": [
                                    ".documentation-hero",
                                    ".documentation-library-section",
                                    ".documentation-secondary",
                                    ".documentation-footer",
                                ],
                            }, route, width)
                        else:
                            expect(page.locator(".documentation-article")).to_be_visible()
                            expect(page.locator(".documentation-outline")).to_be_visible()
                            _assert_responsive_geometry(page, {
                                "documentation-reader-columns": [
                                    ".documentation-article",
                                    ".documentation-outline",
                                ],
                                "documentation-reader-content": [
                                    ".documentation-article-heading",
                                    ".documentation-prose",
                                ],
                            }, route, width)
                        if width == 1180:
                            header_geometry = page.locator(".topbar").evaluate("""header => {
                                const nav = header.querySelector("#primaryNavigation");
                                const headerRect = header.getBoundingClientRect();
                                const navRect = nav.getBoundingClientRect();
                                return {
                                    headerHeight: headerRect.height,
                                    headerBottom: headerRect.bottom,
                                    navTop: navRect.top,
                                    navBottom: navRect.bottom
                                };
                            }""")
                            assert header_geometry["navTop"] >= -1, header_geometry
                            assert header_geometry["navBottom"] <= header_geometry["headerBottom"] + 1, header_geometry
                            assert header_geometry["headerHeight"] > 68, header_geometry
                        if width in screenshot_widths:
                            name = "docs-library" if route.endswith("index.html") else "docs-article"
                            _capture_ui_review(page, f"responsive-{name}-{width}.png", full_page=True)

                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)
