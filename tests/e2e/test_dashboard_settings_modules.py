from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def _serve_web():
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_settings_appearance_and_auto_update_preference_stay_synchronised() -> None:
    server, thread = _serve_web()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.add_init_script("""if (sessionStorage.getItem("planline-settings-test-init") !== "1") {
                localStorage.clear();
                sessionStorage.setItem("planline-settings-test-init", "1");
            }""")
            page.route(
                "**/api/health",
                lambda route: route.fulfill(json={
                    "status": "ok",
                    "version": "1.1.2",
                    "detector_weights_present": True,
                    "ocr_available": True,
                }),
            )
            page.route(
                "**/api/updates/check",
                lambda route: route.fulfill(json={
                    "status": "no_release",
                    "current_version": "1.1.2",
                    "message": "No release published yet.",
                }),
            )
            page.goto(f"http://127.0.0.1:{server.server_port}/settings.html")
            appearance = page.locator("#appearancePreference")
            toggle = page.locator("#themeToggle")
            auto_check = page.locator("#autoCheckUpdates")

            appearance.select_option("light")
            page.wait_for_function("document.documentElement.dataset.theme === 'light'")
            assert appearance.input_value() == "light"

            # Theme changes from the shared navbar must flow back into Settings.
            toggle.click()
            page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
            assert appearance.input_value() == "dark"

            auto_check.uncheck()
            page.reload()
            assert page.locator("#autoCheckUpdates").is_checked() is False
            assert page.locator("#updateTitle").inner_text() == "Automatic check is off"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dashboard_health_refresh_handles_success_and_api_failure() -> None:
    server, thread = _serve_web()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            health_calls = 0

            def health_response(route):
                nonlocal health_calls
                health_calls += 1
                if health_calls == 1:
                    route.fulfill(json={
                        "status": "ok",
                        "version": "1.1.2",
                        "detector_weights_present": True,
                        "ocr_available": True,
                        "dimension_association_available": True,
                        "manual_geometry_available": True,
                    })
                else:
                    route.fulfill(status=503, json={"detail": "Local API unavailable in test."})

            page.route("**/api/health", health_response)
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard.html")
            page.locator("#healthTitle").wait_for()
            page.wait_for_function(
                "document.querySelector('#healthTitle')?.textContent === 'Local API is online'"
            )
            assert "detector ready" in page.locator("#healthDetails").inner_text()

            page.locator("#refreshHealth").click()
            page.wait_for_function(
                "document.querySelector('#healthTitle')?.textContent === 'Local API unavailable'"
            )
            assert "Local API unavailable in test." in page.locator("#healthDetails").inner_text()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
