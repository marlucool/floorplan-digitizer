"""Regression tests for navigational prerequisites and Settings feedback."""
from __future__ import annotations

import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def _start_server(web_dir: Path) -> tuple[ThreadingHTTPServer, str]:
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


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
                expect(page.locator("#notice b")).to_have_text("Import a drawing first")
                expect(page.locator("#dropzone")).to_be_visible()
                expect(page.locator("#dimensionTextReview")).to_be_hidden()
                expect(page.locator("#geometryDetails")).to_be_hidden()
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
