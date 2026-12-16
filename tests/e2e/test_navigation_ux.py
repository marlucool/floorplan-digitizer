"""Regression tests for navigational prerequisites and Settings feedback."""
from __future__ import annotations

import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.build_ui_preview import build_preview

from playwright.sync_api import expect, sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def _start_server(web_dir: Path) -> tuple[ThreadingHTTPServer, str]:
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def test_drawing_mobile_tab_order_follows_the_visible_canvas_workflow() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(f"{base_url}/index.html?mobile-tab-order=1", wait_until="domcontentloaded")
            page.locator("#openProject").focus()
            focused_ids = []
            for _ in range(4):
                page.keyboard.press("Tab")
                focused_ids.append(page.evaluate("document.activeElement.id"))
            assert focused_ids == ["zoomOut", "zoomIn", "fitView", "overlayToggle"], focused_ids

            advanced_summary = page.locator(".sidebar-tools > .advanced-options > summary")
            expect(advanced_summary).to_be_visible()
            follows_canvas_controls = page.evaluate("""() => {
                const canvasControl = document.querySelector("#overlayToggle");
                const secondaryControl = document.querySelector(".sidebar-tools > .advanced-options > summary");
                return Boolean(
                    canvasControl.compareDocumentPosition(secondaryControl) &
                    Node.DOCUMENT_POSITION_FOLLOWING
                );
            }""")
            assert follows_canvas_controls, "Advanced image options must follow canvas controls in keyboard order."
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_drawing_deep_links_route_to_the_next_available_step() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route(
                "**/api/**",
                lambda route: route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps({"detail": "API unavailable in this navigation test"}),
                ),
            )
            for fragment in ("dimensionTextReview", "geometryDetails"):
                # A distinct query string forces a fresh document, rather than
                # a same-document fragment navigation that can preserve open panels.
                page.goto(f"{base_url}/index.html?navtest={fragment}#{fragment}", wait_until="domcontentloaded")
                expect(page.locator("#notice")).to_be_visible()
                expect(page.locator("#notice b")).to_have_text("Import a drawing first")
                expect(page.locator("#resultStatus")).to_be_visible()
                expect(page.locator("#resultStatus")).to_have_text("NOT ANALYSED")
                expect(page.locator("#dropzone")).to_be_visible()
                expect(page.locator("#dimensionTextReview")).to_be_hidden()
                # Geometry remains inspectable, but actions stay disabled until analysis.
                expect(page.locator("#analyzeButton")).to_be_disabled()
                expect(page.locator("#drawWallTool")).to_be_disabled()
                expect(page.locator("#exportDxf")).to_be_disabled()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_settings_still_loads_version_when_automatic_release_checks_are_off() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    update_requests: list[str] = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.add_init_script("localStorage.setItem('planline-auto-check-updates', 'false');")
            page.route(
                "**/api/health",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "status": "ok",
                        "version": "1.2.3",
                        "detector_weights_present": True,
                        "ocr_available": True,
                    }),
                ),
            )
            page.route(
                "**/api/updates/check",
                lambda route: (
                    update_requests.append(route.request.url),
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"status": "no_release", "current_version": "1.2.3", "message": "No release"}),
                    ),
                ),
            )
            page.goto(f"{base_url}/settings.html", wait_until="networkidle")
            expect(page.locator("#currentVersion")).to_have_text("v1.2.3")
            expect(page.locator("#settingsRuntimeStatus")).to_contain_text("Online")
            expect(page.locator("#updateTitle")).to_have_text("Automatic check is off")
            expect(page.locator("label.auto-check-row")).to_contain_text("when Settings opens")
            assert not update_requests, "The disabled automatic check must not contact the Releases API."
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

def test_mobile_navigation_menu_is_keyboard_dismissible() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(f"{base_url}/dashboard.html", wait_until="domcontentloaded")
            toggle = page.locator(".nav-menu-toggle")
            expect(toggle).to_be_visible()
            expect(toggle).to_have_attribute("aria-expanded", "false")
            toggle.click()
            expect(toggle).to_have_attribute("aria-expanded", "true")
            expect(page.locator('#primaryNavigation a[href="/settings"]')).to_be_visible()
            page.keyboard.press("Escape")
            expect(toggle).to_have_attribute("aria-expanded", "false")
            expect(toggle).to_be_focused()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()



def test_ocr_mobile_layout_keeps_heading_left_and_empty_canvas_compact() -> None:
    with TemporaryDirectory(prefix="planline-ocr-mobile-ux-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.goto(f"{base_url}/ocr.html", wait_until="networkidle")
                hero = page.locator(".studio-hero")
                heading = page.locator(".studio-hero h1")
                expect(heading).to_be_visible()
                workflow = page.locator(".studio-workflow")
                expect(workflow.get_by_role("link", name="Training")).to_be_visible()
                workflow_metrics = workflow.evaluate("""node => {
                    const bounds = node.getBoundingClientRect();
                    const links = [...node.querySelectorAll('a')].map(link => {
                        const rect = link.getBoundingClientRect();
                        return {left: rect.left, right: rect.right};
                    });
                    return {
                        clientWidth: node.clientWidth,
                        scrollWidth: node.scrollWidth,
                        bounds: {left: bounds.left, right: bounds.right},
                        links
                    };
                }""")
                assert workflow_metrics["scrollWidth"] <= workflow_metrics["clientWidth"], workflow_metrics
                assert all(
                    item["left"] >= workflow_metrics["bounds"]["left"] - 1
                    and item["right"] <= workflow_metrics["bounds"]["right"] + 1
                    for item in workflow_metrics["links"]
                ), workflow_metrics
                alignment = page.evaluate("""() => {
                    const hero = document.querySelector('.studio-hero').getBoundingClientRect();
                    const heading = document.querySelector('.studio-hero h1').getBoundingClientRect();
                    return { offset: heading.left - hero.left };
                }""")
                assert abs(alignment["offset"]) <= 2, alignment

                empty_canvas = page.locator("#cropCanvasEmpty")
                expect(empty_canvas).to_be_visible()
                canvas_height = page.locator("#cropCanvasWrap").evaluate("(node) => node.getBoundingClientRect().height")
                assert 120 <= canvas_height <= 190, canvas_height
                colors = page.evaluate("""() => ({
                    background: getComputedStyle(document.querySelector('#cropCanvasWrap')).backgroundColor,
                    heading: getComputedStyle(document.querySelector('#cropCanvasEmpty strong')).color,
                    text: getComputedStyle(document.querySelector('#cropCanvasEmpty span')).color
                })""")
                assert colors["background"] != "rgb(229, 226, 217)", colors
                assert colors["heading"] == page.evaluate(
                    "getComputedStyle(document.documentElement).getPropertyValue('--app-text').trim()"
                ) or colors["heading"] != "rgb(52, 69, 74)", colors
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


def test_drawing_source_heading_separates_state_from_label_on_mobile() -> None:
    with TemporaryDirectory(prefix="planline-source-heading-mobile-ux-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.goto(f"{base_url}/drawing.html", wait_until="networkidle")
                heading = page.locator("#sourceDrawing > .panel-heading")
                expect(heading).to_be_visible()
                geometry = heading.evaluate("""node => {
                    const label = node.children[0].getBoundingClientRect();
                    const state = node.children[1].getBoundingClientRect();
                    return {
                        display: getComputedStyle(node).display,
                        gap: state.left - label.right,
                        label: label.toJSON(),
                        state: state.toJSON()
                    };
                }""")
                assert geometry["display"] == "flex", geometry
                assert geometry["gap"] >= 8, geometry
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


def test_settings_update_checkbox_aligns_with_wrapped_label_text() -> None:
    with TemporaryDirectory(prefix="planline-settings-checkbox-ux-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 390, "height": 844})
                page.goto(f"{base_url}/settings.html", wait_until="networkidle")
                geometry = page.locator(".auto-check-row").evaluate("""label => {
                    const input = label.querySelector('input').getBoundingClientRect();
                    const text = label.querySelector('span').getBoundingClientRect();
                    return {
                        alignItems: getComputedStyle(label).alignItems,
                        inputCenter: input.top + input.height / 2,
                        textCenter: text.top + text.height / 2,
                        textHeight: text.height
                    };
                }""")
                assert geometry["alignItems"] == "center", geometry
                assert abs(geometry["inputCenter"] - geometry["textCenter"]) <= 4, geometry
                assert geometry["textHeight"] > 20, "The mobile label should wrap so vertical centring is exercised."
                browser.close()
        finally:
            server.shutdown()
            server.server_close()



def test_desktop_app_shell_uses_compact_gallery_navigation_on_every_page() -> None:
    with TemporaryDirectory(prefix="planline-gallery-shell-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                for path in (
                    "/index.html",
                    "/drawing.html",
                    "/ocr.html",
                    "/settings.html",
                    "/documentation/index.html",
                    "/architecture.html",
                ):
                    page.goto(f"{base_url}{path}", wait_until="networkidle")
                    header = page.locator(".topbar")
                    nav = page.get_by_role("navigation", name="Primary navigation")
                    main = page.locator("main")
                    expect(header).to_be_visible()
                    expect(nav).to_be_visible()
                    expect(nav.get_by_role("link", name="Projects")).to_be_visible()
                    metrics = page.evaluate("""() => {
                        const header = document.querySelector('.topbar');
                        const headerRect = header.getBoundingClientRect();
                        const nav = document.querySelector('#primaryNavigation');
                        const main = document.querySelector('main').getBoundingClientRect();
                        return {
                            headerHeight: headerRect.height,
                            headerWidth: headerRect.width,
                            headerPosition: getComputedStyle(header).position,
                            navDirection: getComputedStyle(nav).flexDirection,
                            mainTop: main.top,
                            headerBottom: headerRect.bottom,
                            pageWidth: document.documentElement.scrollWidth,
                            viewportWidth: window.innerWidth,
                            navRadius: parseFloat(getComputedStyle(nav).borderTopLeftRadius),
                            navBorderWidth: parseFloat(getComputedStyle(nav).borderTopWidth),
                            navBackdrop: getComputedStyle(nav).backdropFilter || getComputedStyle(nav).webkitBackdropFilter,
                            headerBackdrop: getComputedStyle(header).backdropFilter || getComputedStyle(header).webkitBackdropFilter,
                            navBackground: getComputedStyle(nav).backgroundColor,
                            headerBackground: getComputedStyle(header).backgroundColor,
                            supportsBackdrop: CSS.supports("backdrop-filter", "blur(1px)"),
                            reducedTransparency: matchMedia("(prefers-reduced-transparency: reduce)").matches
                        };
                    }""")
                    assert 64 <= metrics["headerHeight"] <= 72, (path, metrics)
                    assert metrics["headerWidth"] >= metrics["viewportWidth"] - 1, (path, metrics)
                    assert metrics["headerPosition"] == "sticky", (path, metrics)
                    assert metrics["navDirection"] == "row", (path, metrics)
                    assert metrics["navRadius"] >= 100, (path, metrics)
                    assert metrics["navBorderWidth"] >= 1, (path, metrics)
                    assert metrics["navBackground"] not in {"transparent", "rgba(0, 0, 0, 0)"}, (path, metrics)
                    assert metrics["headerBackground"] not in {"transparent", "rgba(0, 0, 0, 0)"}, (path, metrics)
                    if metrics["supportsBackdrop"] and not metrics["reducedTransparency"]:
                        assert "blur(" in metrics["navBackdrop"], (path, metrics)
                        assert "blur(" in metrics["headerBackdrop"], (path, metrics)
                    assert metrics["mainTop"] >= metrics["headerBottom"] - 1, (path, metrics)
                    assert metrics["pageWidth"] <= metrics["viewportWidth"], (path, metrics)
                    output = Path("artifacts/ui-review")
                    output.mkdir(parents=True, exist_ok=True)
                    slug = path.strip("/").replace("/", "-").replace(".html", "") or "home"
                    page.screenshot(path=str(output / f"gallery-{slug}-dark.png"), full_page=True, animations="disabled")
                    page.locator("#themeToggle").click()
                    page.screenshot(path=str(output / f"gallery-{slug}-light.png"), full_page=True, animations="disabled")
                    page.locator("#themeToggle").click()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


def test_projects_header_and_actions_never_overlap_or_overflow() -> None:
    with TemporaryDirectory(prefix="planline-projects-layout-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                for width in (1440, 1024, 768, 390, 320):
                    page.set_viewport_size({"width": width, "height": 844})
                    page.goto(f"{base_url}/index.html?layout={width}", wait_until="networkidle")
                    metrics = page.evaluate("""() => {
                        const header = document.querySelector('header.topbar');
                        const main = document.querySelector('main#mainContent');
                        const actions = document.querySelector('.projects-actions');
                        const headerRect = header.getBoundingClientRect();
                        const mainRect = main.getBoundingClientRect();
                        const actionRect = actions.getBoundingClientRect();
                        const buttons = [...actions.querySelectorAll('a, button')]
                            .filter(button => getComputedStyle(button).display !== 'none')
                            .map(button => {
                                const rect = button.getBoundingClientRect();
                                return {left: rect.left, right: rect.right, width: rect.width};
                            });
                        return {
                            viewport: window.innerWidth,
                            documentWidth: document.documentElement.scrollWidth,
                            headerPosition: getComputedStyle(header).position,
                            header: {left: headerRect.left, right: headerRect.right, bottom: headerRect.bottom},
                            main: {left: mainRect.left, right: mainRect.right, top: mainRect.top},
                            actions: {left: actionRect.left, right: actionRect.right, width: actionRect.width},
                            buttons
                        };
                    }""")
                    assert metrics["documentWidth"] <= metrics["viewport"], metrics
                    assert metrics["headerPosition"] == "sticky", metrics
                    assert metrics["header"]["left"] >= -1, metrics
                    assert metrics["header"]["right"] <= metrics["viewport"] + 1, metrics
                    assert metrics["main"]["top"] >= metrics["header"]["bottom"] - 1, metrics
                    assert metrics["actions"]["left"] >= metrics["main"]["left"] - 1, metrics
                    assert metrics["actions"]["right"] <= metrics["main"]["right"] + 1, metrics
                    assert all(
                        button["left"] >= metrics["actions"]["left"] - 1
                        and button["right"] <= metrics["actions"]["right"] + 1
                        for button in metrics["buttons"]
                    ), metrics
                browser.close()
        finally:
            server.shutdown()
            server.server_close()

def test_static_preview_header_and_documentation_layout_match_the_stylesheet() -> None:
    with TemporaryDirectory(prefix="planline-preview-shell-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 960})

                for width in (1440, 390):
                    page.set_viewport_size({"width": width, "height": 844})
                    page.goto(f"{base_url}/index.html?preview-shell={width}", wait_until="networkidle")
                    expect(page.locator(".planline-preview-banner")).to_be_visible()
                    metrics = page.evaluate("""() => {
                        const banner = document.querySelector('.planline-preview-banner').getBoundingClientRect();
                        const header = document.querySelector('.topbar').getBoundingClientRect();
                        const main = document.querySelector('main#mainContent').getBoundingClientRect();
                        return {
                            viewport: innerWidth,
                            documentWidth: document.documentElement.scrollWidth,
                            headerHeight: header.height,
                            headerPosition: getComputedStyle(document.querySelector('.topbar')).position,
                            bannerBottom: banner.bottom,
                            headerTop: header.top,
                            headerBottom: header.bottom,
                            mainTop: main.top
                        };
                    }""")
                    assert metrics["documentWidth"] <= metrics["viewport"], metrics
                    assert metrics["headerHeight"] <= 70, metrics
                    assert metrics["headerPosition"] == "sticky", metrics
                    assert metrics["headerTop"] >= metrics["bannerBottom"] - 1, metrics
                    assert metrics["mainTop"] >= metrics["headerBottom"] - 1, metrics

                    page.goto(
                        f"{base_url}/documentation/index.html?catalogue={width}",
                        wait_until="networkidle",
                    )
                    expect(page.locator("main.documentation-hub")).to_be_visible()
                    docs_header_metrics = page.evaluate("""() => {
                        const banner = document.querySelector('.planline-preview-banner').getBoundingClientRect();
                        const header = document.querySelector('.topbar').getBoundingClientRect();
                        const main = document.querySelector('main.documentation-hub').getBoundingClientRect();
                        return {
                            bannerBottom: banner.bottom,
                            headerTop: header.top,
                            headerBottom: header.bottom,
                            headerHeight: header.height,
                            headerPosition: getComputedStyle(document.querySelector('.topbar')).position,
                            mainTop: main.top,
                            documentWidth: document.documentElement.scrollWidth,
                            viewport: innerWidth
                        };
                    }""")
                    assert docs_header_metrics["headerPosition"] == "sticky", docs_header_metrics
                    assert docs_header_metrics["headerHeight"] <= 70, docs_header_metrics
                    assert docs_header_metrics["headerTop"] >= docs_header_metrics["bannerBottom"] - 1, docs_header_metrics
                    assert docs_header_metrics["mainTop"] >= docs_header_metrics["headerBottom"] - 1, docs_header_metrics
                    hub_metrics = page.locator("main.documentation-hub").evaluate("""node => {
                        const rect = node.getBoundingClientRect();
                        return {
                            left: rect.left,
                            right: rect.right,
                            width: rect.width,
                            viewport: innerWidth,
                            documentWidth: document.documentElement.scrollWidth
                        };
                    }""")
                    assert hub_metrics["documentWidth"] <= hub_metrics["viewport"], hub_metrics
                    assert abs(hub_metrics["left"] - (hub_metrics["viewport"] - hub_metrics["width"]) / 2) <= 2, hub_metrics

                    page.goto(
                        f"{base_url}/documentation/ARCHITECTURE.md.html?reader={width}",
                        wait_until="networkidle",
                    )
                    expect(page.locator("body.documentation-page")).to_be_visible()
                    expect(page.locator("main.documentation-reading-shell")).to_be_visible()
                    expect(page.locator(".documentation-outline")).to_be_visible()
                    expect(page.locator(".documentation-article")).to_be_visible()
                    expect(page.locator(".documentation-sidebar")).to_have_count(0)
                    expect(page.locator(".top-links .repo-link")).to_have_count(5)
                    expect(page.locator(".top-links")).not_to_contain_text("Architecture")
                    docs_metrics = page.evaluate("""() => {
                        const main = document.querySelector('main.documentation-reading-shell');
                        const grid = document.querySelector('.documentation-reading-grid');
                        const article = document.querySelector('.documentation-article');
                        const outline = document.querySelector('.documentation-outline');
                        const rect = node => {
                            const r = node.getBoundingClientRect();
                            return {left: r.left, right: r.right, width: r.width, top: r.top, bottom: r.bottom};
                        };
                        return {
                            viewport: innerWidth,
                            documentWidth: document.documentElement.scrollWidth,
                            main: rect(main),
                            grid: rect(grid),
                            article: rect(article),
                            outline: rect(outline),
                            columns: getComputedStyle(grid).gridTemplateColumns,
                            outlinePosition: getComputedStyle(outline).position,
                            shellPosition: getComputedStyle(document.querySelector('.topbar')).position,
                            shellHeight: document.querySelector('.topbar').getBoundingClientRect().height,
                            shellDirection: getComputedStyle(document.querySelector('.topbar')).flexDirection,
                            shellWidth: document.querySelector('.topbar').getBoundingClientRect().width,
                            navPosition: getComputedStyle(document.querySelector('.top-links')).position,
                            navDisplay: getComputedStyle(document.querySelector('.top-links')).display,
                            navToggleDisplay: getComputedStyle(document.querySelector('.nav-menu-toggle')).display,
                            stylesheetCount: [...document.styleSheets].filter(sheet =>
                                sheet.href && sheet.href.includes('planline-ui.css')
                            ).length
                        };
                    }""")
                    assert docs_metrics["documentWidth"] <= docs_metrics["viewport"], docs_metrics
                    assert docs_metrics["stylesheetCount"] == 1, docs_metrics
                    assert docs_metrics["shellPosition"] == "sticky", docs_metrics
                    assert docs_metrics["shellHeight"] <= 70, docs_metrics
                    assert docs_metrics["shellDirection"] == "row", docs_metrics
                    assert docs_metrics["shellWidth"] >= docs_metrics["viewport"] - 1, docs_metrics
                    assert docs_metrics["main"]["left"] >= -1, docs_metrics
                    assert docs_metrics["main"]["right"] <= docs_metrics["viewport"] + 1, docs_metrics
                    assert docs_metrics["article"]["left"] >= docs_metrics["main"]["left"] - 1, docs_metrics
                    assert docs_metrics["article"]["right"] <= docs_metrics["main"]["right"] + 1, docs_metrics
                    if width > 1000:
                        assert docs_metrics["outlinePosition"] == "sticky", docs_metrics
                        assert docs_metrics["article"]["right"] < docs_metrics["outline"]["left"], docs_metrics
                        assert docs_metrics["navPosition"] == "static", docs_metrics
                        assert docs_metrics["navDisplay"] == "flex", docs_metrics
                        assert docs_metrics["navToggleDisplay"] == "none", docs_metrics
                    else:
                        assert docs_metrics["outlinePosition"] == "static", docs_metrics
                        assert docs_metrics["outline"]["top"] >= docs_metrics["article"]["bottom"] - 1, docs_metrics
                        assert docs_metrics["navDisplay"] == "none", docs_metrics
                        assert docs_metrics["navToggleDisplay"] == "grid", docs_metrics
                    assert docs_metrics["main"]["right"] <= docs_metrics["viewport"] + 1, docs_metrics
                    # The current reader has an on-page outline, not a second sidebar.
                    assert docs_metrics["outline"]["width"] > 0, docs_metrics

                browser.close()
        finally:
            server.shutdown()
            server.server_close()





def test_drawing_pipeline_marks_source_import_only_after_a_file_is_selected() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route(
                "**/api/**",
                lambda route: route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps({"detail": "API unavailable in this UI-state test"}),
                ),
            )
            page.goto(f"{base_url}/index.html", wait_until="domcontentloaded")
            page.locator(".pipeline-details > summary").click()
            source_step = page.locator("#sourceStep")
            expect(source_step).to_be_visible()
            expect(source_step).not_to_have_class("complete")
            expect(source_step.locator("i")).to_have_text("○")

            # Use a supported upload type in the real Drawing page. SVG is only
            # accepted by the static preview shim, not by the installed app UI.
            minimal_pdf = (
                b"%PDF-1.4\n"
                b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
                b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
                b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 10 10]>>endobj\n"
                b"trailer<</Root 1 0 R>>\n%%EOF"
            )
            page.locator("#fileInput").set_input_files({
                "name": "sample-plan.pdf",
                "mimeType": "application/pdf",
                "buffer": minimal_pdf,
            })
            expect(source_step).to_have_class("complete")
            expect(source_step.locator("i")).to_have_text("●")
            expect(page.locator("#sourceState")).to_have_text("Selected")
            expect(page.locator(".pipeline")).to_be_visible()

            page.locator("#removeFile").click()
            expect(source_step).not_to_have_class("complete")
            expect(source_step.locator("i")).to_have_text("○")
            expect(page.locator("#sourceState")).to_have_text("Waiting")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()

def test_dashboard_empty_state_keeps_copy_readable_and_action_compact() -> None:
    with TemporaryDirectory(prefix="planline-dashboard-empty-state-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(f"{base_url}/index.html?empty-state=desktop", wait_until="networkidle")
                empty = page.locator("#recentProjectsList .recent-projects-empty")
                action = empty.locator(".primary-button")
                copy = empty.locator(".recent-empty-copy")
                expect(empty).to_be_visible()
                expect(copy.locator("strong")).to_have_text("No drawings yet")
                expect(copy.locator("span")).to_contain_text("Start a drawing")
                metrics = empty.evaluate("""node => {
                    const copy = node.querySelector('.recent-empty-copy').getBoundingClientRect();
                    const action = node.querySelector('.primary-button').getBoundingClientRect();
                    const actionStyle = getComputedStyle(node.querySelector('.primary-button'));
                    const empty = node.getBoundingClientRect();
                    return {
                        emptyLeft: empty.left,
                        emptyRight: empty.right,
                        copyWidth: copy.width,
                        actionWidth: action.width,
                        actionLeft: action.left,
                        actionRight: action.right,
                        copyRight: copy.right,
                        actionCssWidth: actionStyle.width,
                        actionMarginTop: actionStyle.marginTop,
                        documentWidth: document.documentElement.scrollWidth,
                        viewportWidth: innerWidth
                    };
                }""")
                assert metrics["documentWidth"] <= metrics["viewportWidth"], metrics
                assert metrics["copyWidth"] >= 300, metrics
                assert 90 <= metrics["actionWidth"] <= 180, metrics
                assert metrics["actionCssWidth"] != "100%", metrics
                assert metrics["actionMarginTop"] == "0px", metrics
                assert metrics["actionLeft"] >= metrics["copyRight"], metrics
                assert metrics["actionRight"] <= metrics["emptyRight"] + 1, metrics
                assert metrics["emptyLeft"] >= 0, metrics

                page.set_viewport_size({"width": 390, "height": 844})
                page.reload(wait_until="networkidle")
                empty = page.locator("#recentProjectsList .recent-projects-empty")
                action = empty.locator(".primary-button")
                mobile = action.evaluate("""node => ({
                    width: node.getBoundingClientRect().width,
                    left: node.getBoundingClientRect().left,
                    right: node.getBoundingClientRect().right,
                    parentLeft: node.parentElement.getBoundingClientRect().left,
                    parentRight: node.parentElement.getBoundingClientRect().right,
                    cssWidth: getComputedStyle(node).width
                })""")
                assert mobile["left"] >= mobile["parentLeft"] - 1, mobile
                assert mobile["right"] <= mobile["parentRight"] + 1, mobile
                assert mobile["width"] < 220, mobile
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


def test_settings_is_a_simple_single_column_page_without_section_navigation() -> None:
    with TemporaryDirectory(prefix="planline-settings-single-column-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                for width in (1440, 1024, 390):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.goto(f"{base_url}/settings.html?layout={width}", wait_until="networkidle")
                    expect(page.locator(".settings-nav")).to_have_count(0)
                    expect(page.locator(".settings-layout")).to_have_count(0)
                    sections = [
                        page.locator("#applicationSettings"),
                        page.locator("#appearanceSettings"),
                        page.locator("#updateSettings"),
                        page.locator("#workspaceSettings"),
                    ]
                    for section in sections:
                        expect(section).to_be_visible()
                    geometry = page.evaluate("""() => {
                        const mainNode = document.querySelector('main.settings-main');
                        const contentNode = document.querySelector('.settings-content');
                        const main = mainNode.getBoundingClientRect();
                        const style = getComputedStyle(mainNode);
                        const content = contentNode.getBoundingClientRect();
                        const innerLeft = main.left + parseFloat(style.paddingLeft);
                        const innerRight = main.right - parseFloat(style.paddingRight);
                        const sections = [...document.querySelectorAll('.settings-content > .settings-card')].map(node => {
                            const rect = node.getBoundingClientRect();
                            return {left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom};
                        });
                        return {
                            viewport: innerWidth,
                            documentWidth: document.documentElement.scrollWidth,
                            innerLeft, innerRight,
                            content: {left: content.left, right: content.right, width: content.width},
                            sections,
                            stickyElements: [...document.querySelectorAll('*')].filter(node =>
                                getComputedStyle(node).position === 'sticky' && node.closest('main.settings-main')
                            ).length
                        };
                    }""")
                    assert geometry["documentWidth"] <= geometry["viewport"], geometry
                    assert abs(geometry["innerLeft"] - geometry["content"]["left"]) <= 1, geometry
                    assert abs(geometry["innerRight"] - geometry["content"]["right"]) <= 1, geometry
                    assert len(geometry["sections"]) == 4, geometry
                    assert [item["top"] for item in geometry["sections"]] == sorted(item["top"] for item in geometry["sections"]), geometry
                    assert geometry["stickyElements"] == 0, geometry
                browser.close()
        finally:
            server.shutdown()
            server.server_close()

def test_settings_renders_narrative_release_notes_from_update_api() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    release_notes = (
        "The Projects workspace now provides a clearer starting point for local drawings. "
        "Recent project metadata stays in the browser and the source file remains on the user's device."
        "\n\n"
        "Drawing review can use local OCR suggestions, but readings and geometric associations still require "
        "human confirmation before they can inform a dimension-driven wall draft."
    )
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route(
                "**/api/health",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "status": "ok",
                        "version": "0.1.2",
                        "detector_weights_present": True,
                        "ocr_available": True,
                    }),
                ),
            )
            page.route(
                "**/api/updates/check",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "status": "update_available",
                        "current_version": "0.1.2",
                        "latest_version": "0.1.3",
                        "update_available": True,
                        "install_available": True,
                        "release_url": "https://github.com/marlucool/floorplan-digitizer/releases/tag/planline-v0.1.3",
                        "release_notes": release_notes,
                        "installer_size": 12_000_000,
                        "message": "A verified installer is available.",
                    }),
                ),
            )
            page.goto(f"{base_url}/settings.html", wait_until="networkidle")
            expect(page.locator("#updateTitle")).to_contain_text("Update available")
            notes = page.locator("#releaseNotes")
            expect(notes).to_be_visible()
            expect(notes).to_contain_text("Projects workspace")
            expect(notes).to_contain_text("human confirmation")
            assert notes.evaluate("(node) => getComputedStyle(node).whiteSpace") == "pre-wrap"
            assert "\n\n" in notes.text_content()
            expect(page.locator("#viewRelease")).to_have_attribute(
                "href", "https://github.com/marlucool/floorplan-digitizer/releases/tag/planline-v0.1.3"
            )
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_drawing_workspace_progressively_reveals_controls_and_adapts_layout() -> None:
    with TemporaryDirectory(prefix="planline-progressive-workspace-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 960})
                page.goto(f"{base_url}/drawing.html", wait_until="networkidle")
                expect(page.locator("body")).to_have_attribute("data-planline-stage", "upload")
                review_toolbar = page.locator(".review-toolbar")
                expect(review_toolbar).to_be_hidden()
                for selector in ("#candidateReview", "#advancedGeometryTools", "#chainChecker", "#dimensionNetworkDetails"):
                    expect(page.locator(selector)).to_be_hidden()

                page.locator("body").evaluate("(node) => node.dataset.planlineStage = 'selected'")
                expect(review_toolbar).to_be_hidden()
                expect(page.locator("#advancedGeometryTools")).to_be_hidden()
                selected_sidebar_width = page.locator(".sidebar").evaluate(
                    "(node) => node.getBoundingClientRect().width"
                )

                page.locator("body").evaluate("(node) => node.dataset.planlineStage = 'analysed'")
                expect(review_toolbar).to_be_visible()
                for selector in ("#candidateReview", "#advancedGeometryTools", "#chainChecker", "#dimensionNetworkDetails"):
                    expect(page.locator(selector)).to_be_visible()
                analysed_sidebar_width = page.locator(".sidebar").evaluate(
                    "(node) => node.getBoundingClientRect().width"
                )
                assert analysed_sidebar_width < selected_sidebar_width, {
                    "selected": selected_sidebar_width,
                    "analysed": analysed_sidebar_width,
                }

                for width in (768, 390, 320):
                    page.set_viewport_size({"width": width, "height": 844})
                    metrics = page.evaluate("""() => ({
                        viewport: window.innerWidth,
                        document: document.documentElement.scrollWidth,
                        sidebar: document.querySelector('.sidebar').getBoundingClientRect().width,
                        toolbar: getComputedStyle(document.querySelector('.review-toolbar')).display
                    })""")
                    assert metrics["document"] <= metrics["viewport"], metrics
                    assert metrics["toolbar"] != "none", metrics
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


def test_selected_detection_can_be_hidden_and_emphasised_individually() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.route(
                "**/api/analyze",
                lambda route: route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps({
                        "image": {"width": 100, "height": 100},
                        "preview_data_url": "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='100' height='100'%3E%3Crect width='100' height='100' fill='white'/%3E%3C/svg%3E",
                        "detections": [{
                            "id": "candidate-1",
                            "class_name": "wall",
                            "confidence": 0.93,
                            "bbox": {"x1": 10, "y1": 10, "x2": 50, "y2": 40, "width": 40, "height": 30},
                            "centre": {"x": 30, "y": 25},
                        }],
                        "counts": {"wall": 1, "dimension_line": 0, "dimension_value": 0},
                        "dimension_regions": [],
                        "notes": [],
                        "preprocessing": {"brightness": 0, "contrast": 1},
                    }),
                ),
            )
            page.goto(f"{base_url}/index.html", wait_until="domcontentloaded")
            page.locator("#fileInput").set_input_files({
                "name": "sample-plan.png",
                "mimeType": "image/png",
                "buffer": b"fake-image-upload",
            })
            expect(page.locator("#analyzeButton")).to_be_enabled()
            expect(page.locator("#candidateReview")).to_be_hidden()
            page.locator("#analyzeButton").click()
            expect(page.locator(".detection-row")).to_have_count(1)
            expect(page.locator("#candidateReview")).to_be_visible()
            page.locator(".detection-row").click()
            expect(page.locator("#selectedDetection")).to_be_visible()
            expect(page.locator("#selectedBoxVisible")).to_be_checked()

            page.locator("#selectedBoxVisible").uncheck()
            alpha_hidden = page.locator("#overlay").evaluate(
                "(canvas) => canvas.getContext('2d').getImageData(10, 10, 1, 1).data[3]"
            )
            assert alpha_hidden == 0, f"Hidden candidate still paints on the overlay: alpha={alpha_hidden}"

            page.locator("#selectedBoxVisible").check()
            page.locator("#selectedBoxWeight").evaluate("""element => {
                element.value = "2.5";
                element.dispatchEvent(new Event("input", { bubbles: true }));
            }""")
            expect(page.locator("#selectedBoxWeightValue")).to_have_text("2.5×")

            page.set_viewport_size({"width": 390, "height": 844})
            metrics = page.evaluate("""() => ({
                viewport: innerWidth,
                document: document.documentElement.scrollWidth,
                controls: document.querySelector('.detection-display-controls').getBoundingClientRect().width,
                inspector: document.querySelector('#selectedDetection').getBoundingClientRect().width
            })""")
            assert metrics["document"] <= metrics["viewport"], metrics
            assert metrics["controls"] > 0 and metrics["inspector"] > 0, metrics
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_individual_detection_box_controls_change_only_the_visual_overlay() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(f"{base_url}/index.html", wait_until="domcontentloaded")
            page.wait_for_function("typeof renderDetectionRows === 'function'")
            page.evaluate("""() => {
                document.body.dataset.planlineStage = "analysed";
                const detection = {
                    id: "wall-test-1",
                    class_name: "wall",
                    confidence: 0.91,
                    bbox: { x1: 20, y1: 30, width: 140, height: 90 }
                };
                state.detections = [detection];
                state.selectedId = detection.id;
                const row = document.createElement("button");
                row.type = "button";
                row.className = "detection-row";
                row.dataset.detectionId = detection.id;
                row.dataset.className = detection.class_name;
                document.querySelector("#detectionList").append(row);
                renderDetectionRows(state.detections);
            }""")
            expect(page.locator("#selectedDetection")).to_be_visible()
            expect(page.locator("#selectedBoxScale")).to_have_value("1")
            expect(page.locator("#selectedBoxWeight")).to_have_value("1")
            page.locator("#selectedBoxVisible").uncheck()
            page.locator("#selectedBoxScale").evaluate(
                "(node) => { node.value = '1.5'; node.dispatchEvent(new Event('input', { bubbles: true })); }"
            )
            page.locator("#selectedBoxWeight").evaluate(
                "(node) => { node.value = '2'; node.dispatchEvent(new Event('input', { bubbles: true })); }"
            )
            overrides = page.evaluate("state.detectionOverrides['wall-test-1']")
            assert overrides == {"visible": False, "boxScale": 1.5, "lineScale": 2}, overrides
            expect(page.locator("#selectedBoxScaleValue")).to_have_text("1.5×")
            expect(page.locator("#selectedBoxWeightValue")).to_have_text("2×")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_theme_toggle_exposes_current_theme_as_a_pressed_state() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    server, base_url = _start_server(web_dir)
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(f"{base_url}/dashboard.html", wait_until="networkidle")
            toggle = page.locator("#themeToggle")
            expect(toggle).to_have_attribute("aria-label", "Dark theme")
            expect(toggle).to_have_attribute("aria-pressed", "true")
            expect(toggle).to_have_attribute("title", "Switch to light theme")
            toggle.click()
            expect(page.locator("html")).to_have_attribute("data-theme", "light")
            expect(toggle).to_have_attribute("aria-label", "Dark theme")
            expect(toggle).to_have_attribute("aria-pressed", "false")
            expect(toggle).to_have_attribute("title", "Switch to dark theme")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


def test_theme_toggle_stays_inside_glass_navigation_at_all_viewports() -> None:
    with TemporaryDirectory(prefix="planline-theme-toggle-layout-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                for path in (
                    "/index.html",
                    "/drawing.html",
                    "/ocr.html",
                    "/settings.html",
                    "/documentation/index.html",
                    "/architecture.html",
                ):
                    for width in (1440, 1024, 768, 390, 320):
                        page.set_viewport_size({"width": width, "height": 844})
                        page.goto(f"{base_url}{path}?theme-layout={width}", wait_until="networkidle")
                        nav = page.locator("#primaryNavigation")
                        menu = page.locator(".nav-menu-toggle")
                        mobile_menu_open = menu.is_visible()
                        if mobile_menu_open:
                            menu.click()
                            expect(nav).to_be_visible()
                        toggle = page.locator("#themeToggle")
                        expect(toggle).to_be_visible()
                        metrics = page.evaluate("""() => {
                            const nav = document.querySelector('#primaryNavigation');
                            const toggle = document.querySelector('#themeToggle');
                            const navRect = nav.getBoundingClientRect();
                            const toggleRect = toggle.getBoundingClientRect();
                            return {
                                width: innerWidth,
                                documentWidth: document.documentElement.scrollWidth,
                                nav: {left: navRect.left, right: navRect.right, top: navRect.top, bottom: navRect.bottom},
                                toggle: {
                                    left: toggleRect.left,
                                    right: toggleRect.right,
                                    top: toggleRect.top,
                                    bottom: toggleRect.bottom,
                                    width: toggleRect.width,
                                    height: toggleRect.height
                                },
                                navClientWidth: nav.clientWidth,
                                navScrollWidth: nav.scrollWidth
                            };
                        }""")
                        assert metrics["documentWidth"] <= metrics["width"], (path, metrics)
                        assert metrics["toggle"]["left"] >= metrics["nav"]["left"] - 1, (path, metrics)
                        assert metrics["toggle"]["right"] <= metrics["nav"]["right"] + 1, (path, metrics)
                        assert metrics["toggle"]["top"] >= metrics["nav"]["top"] - 1, (path, metrics)
                        assert metrics["toggle"]["bottom"] <= metrics["nav"]["bottom"] + 1, (path, metrics)
                        assert 36 <= metrics["toggle"]["width"] <= 42, (path, metrics)
                        assert 36 <= metrics["toggle"]["height"] <= 42, (path, metrics)
                        if mobile_menu_open:
                            assert abs((metrics["toggle"]["left"] + metrics["toggle"]["width"] / 2) - ((metrics["nav"]["left"] + metrics["nav"]["right"]) / 2)) <= 1, (path, metrics)
                        assert metrics["navScrollWidth"] <= metrics["navClientWidth"] + 1, (path, metrics)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()



def test_open_project_action_aligns_with_analyse_without_nested_panel() -> None:
    with TemporaryDirectory(prefix="planline-open-project-layout-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page()
                for width in (1440, 390):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.goto(f"{base_url}/drawing.html?project-action={width}", wait_until="networkidle")
                    geometry = page.evaluate("""() => {
                        const wrapper = document.querySelector('.project-controls');
                        const open = document.querySelector('#openProject');
                        const analyse = document.querySelector('#analyzeButton');
                        const wrapperRect = wrapper.getBoundingClientRect();
                        const openRect = open.getBoundingClientRect();
                        const analyseRect = analyse.getBoundingClientRect();
                        const style = getComputedStyle(wrapper);
                        return {
                            wrapper: {left: wrapperRect.left, right: wrapperRect.right},
                            open: {left: openRect.left, right: openRect.right},
                            analyse: {left: analyseRect.left, right: analyseRect.right},
                            padding: style.padding,
                            borderWidth: style.borderWidth,
                            background: style.backgroundColor
                        };
                    }""")
                    assert geometry["padding"] == "0px", geometry
                    assert geometry["borderWidth"] == "0px", geometry
                    assert geometry["background"] in ("rgba(0, 0, 0, 0)", "transparent"), geometry
                    assert abs(geometry["open"]["left"] - geometry["wrapper"]["left"]) <= 1, geometry
                    assert abs(geometry["open"]["right"] - geometry["wrapper"]["right"]) <= 1, geometry
                    assert abs(geometry["open"]["left"] - geometry["analyse"]["left"]) <= 2, geometry
                    assert abs(geometry["open"]["right"] - geometry["analyse"]["right"]) <= 2, geometry
                browser.close()
        finally:
            server.shutdown()
            server.server_close()



def test_pipeline_status_uses_one_disclosure_icon_that_tracks_open_state() -> None:
    with TemporaryDirectory(prefix="planline-pipeline-disclosure-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page.goto(f"{base_url}/drawing.html?pipeline-disclosure=1", wait_until="networkidle")
                details = page.locator(".pipeline-details")
                summary = details.locator(":scope > summary")
                expect(details).to_be_visible()
                assert summary.locator(".disclosure-mark").count() == 0
                collapsed_icon = summary.evaluate("(el) => getComputedStyle(el, '::after').content")
                assert collapsed_icon == '"+"', collapsed_icon
                summary.click()
                expect(details).to_have_attribute("open", "")
                expanded_icon = summary.evaluate("(el) => getComputedStyle(el, '::after').content")
                assert expanded_icon == '"−"', expanded_icon
                browser.close()
        finally:
            server.shutdown()
            server.server_close()



def test_empty_canvas_prompts_have_accessible_theme_contrast() -> None:
    with TemporaryDirectory(prefix="planline-canvas-empty-contrast-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                checks = (
                    ("/drawing.html", ".empty-state strong", ".canvas-wrap"),
                    ("/drawing.html", ".empty-state p", ".canvas-wrap"),
                    ("/ocr.html", ".crop-canvas-empty strong", ".crop-canvas-wrap"),
                    ("/ocr.html", ".crop-canvas-empty span", ".crop-canvas-wrap"),
                )
                for theme in ("dark", "light"):
                    for path, text_selector, surface_selector in checks:
                        page = browser.new_page(viewport={"width": 1440, "height": 900})
                        page.add_init_script(
                            f"localStorage.setItem('planline-theme-v2', '{theme}')"
                        )
                        page.goto(
                            f"{base_url}{path}?empty-contrast={theme}",
                            wait_until="networkidle",
                        )
                        geometry = page.evaluate("""({textSelector, surfaceSelector}) => {
                            const text = document.querySelector(textSelector);
                            const surface = document.querySelector(surfaceSelector);
                            if (!text || !surface) return {missing: true};
                            const foreground = getComputedStyle(text).color;
                            const background = getComputedStyle(surface).backgroundColor;
                            const channels = value => value.slice(value.indexOf('(') + 1, value.lastIndexOf(')')).split(',').map(part => Number(part.trim())).slice(0, 3);
                            const luminance = value => {
                                const [r, g, b] = channels(value).map(channel => {
                                    const s = channel / 255;
                                    return s <= .04045 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4;
                                });
                                return .2126 * r + .7152 * g + .0722 * b;
                            };
                            const l1 = luminance(foreground);
                            const l2 = luminance(background);
                            return {
                                foreground,
                                background,
                                contrast: (Math.max(l1, l2) + .05) / (Math.min(l1, l2) + .05)
                            };
                        }""", {
                            "textSelector": text_selector,
                            "surfaceSelector": surface_selector,
                        })
                        assert not geometry.get("missing"), (theme, path, text_selector)
                        assert geometry["contrast"] >= 4.5, (
                            theme, path, text_selector, geometry
                        )
                        assert geometry["foreground"] != geometry["background"], (
                            theme, path, text_selector, geometry
                        )
                        page.close()
                browser.close()
        finally:
            server.shutdown()
            server.server_close()


def test_theme_toggle_icon_is_centered_in_desktop_rail_and_mobile_menu() -> None:
    with TemporaryDirectory(prefix="planline-theme-toggle-alignment-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _start_server(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page_routes = (
                    "index.html",
                    "drawing.html",
                    "ocr.html",
                    "settings.html",
                    "documentation/index.html",
                    "documentation/ARCHITECTURE.md.html",
                )
                for route in page_routes:
                    for width in (1440, 1024, 768, 390, 320):
                        page.set_viewport_size({"width": width, "height": 844})
                        page.goto(f"{base_url}/{route}?theme-align={width}", wait_until="networkidle")
                        header_geometry = page.locator(".topbar").evaluate("""header => {
                            const visible = [...header.children].map((node, index) => {
                                const style = getComputedStyle(node);
                                const rect = node.getBoundingClientRect();
                                if (style.display === "none" || style.visibility === "hidden" || rect.width < 1 || rect.height < 1) return null;
                                return {
                                    index, tag: node.tagName, className: node.className,
                                    left: rect.left, right: rect.right, top: rect.top, bottom: rect.bottom
                                };
                            }).filter(Boolean);
                            const collisions = [];
                            for (let i = 0; i < visible.length; i++) {
                                for (let j = i + 1; j < visible.length; j++) {
                                    const a = visible[i], b = visible[j];
                                    if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
                                        && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) {
                                        collisions.push([a, b]);
                                    }
                                }
                            }
                            return {
                                viewport: document.documentElement.clientWidth,
                                documentWidth: document.documentElement.scrollWidth,
                                children: visible,
                                collisions
                            };
                        }""")
                        assert header_geometry["documentWidth"] <= header_geometry["viewport"] + 1, header_geometry
                        assert not header_geometry["collisions"], header_geometry
                        if width <= 760:
                            page.locator(".nav-menu-toggle").click()
                        geometry = page.locator("#themeToggle").evaluate("""button => {
                            const nav = button.closest("nav");
                            const navRect = nav.getBoundingClientRect();
                            const buttonRect = button.getBoundingClientRect();
                            const iconRect = button.querySelector("svg").getBoundingClientRect();
                            return {
                                viewport: document.documentElement.clientWidth,
                                nav: {left: navRect.left, right: navRect.right, width: navRect.width},
                                button: {
                                    left: buttonRect.left, right: buttonRect.right,
                                    width: buttonRect.width, height: buttonRect.height,
                                    center: buttonRect.left + buttonRect.width / 2,
                                    centerY: buttonRect.top + buttonRect.height / 2
                                },
                                icon: {
                                    left: iconRect.left, right: iconRect.right,
                                    center: iconRect.left + iconRect.width / 2,
                                    centerY: iconRect.top + iconRect.height / 2
                                },
                                navCenter: navRect.left + navRect.width / 2
                            };
                        }""")
                        expected_size = 40 if width <= 760 else 38
                        assert geometry["button"]["width"] == expected_size, geometry
                        assert geometry["button"]["height"] == expected_size, geometry
                        assert geometry["button"]["width"] == geometry["button"]["height"], geometry
                        assert page.locator("#themeToggle").evaluate("button => getComputedStyle(button).borderRadius") == "50%"
                        if width <= 1180:
                            assert abs(geometry["button"]["center"] - geometry["navCenter"]) <= 1, geometry
                        assert abs(geometry["icon"]["center"] - geometry["button"]["center"]) <= 1, geometry
                        assert abs(geometry["icon"]["centerY"] - geometry["button"]["centerY"]) <= 1, geometry
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
