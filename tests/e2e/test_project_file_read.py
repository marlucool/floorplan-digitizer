from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from scripts.build_ui_preview import build_preview


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def test_project_file_read_failure_is_not_reported_as_invalid_json() -> None:
    with TemporaryDirectory(prefix="planline-project-read-error-") as temporary:
        site = build_preview(Path(temporary) / "site")
        handler = partial(QuietHandler, directory=str(site))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                page.add_init_script("""
                    File.prototype.text = function() {
                        if (this.name === "read-error.planline") {
                            return Promise.reject(new Error("simulated file read failure"));
                        }
                        return Promise.reject(new Error("unexpected file read"));
                    };
                """)
                page.goto(
                    f"http://127.0.0.1:{server.server_port}/drawing.html",
                    wait_until="networkidle",
                )
                page.locator("#projectInput").set_input_files({
                    "name": "read-error.planline",
                    "mimeType": "application/vnd.planline.project+json",
                    "buffer": b"not parsed",
                })
                page.wait_for_function(
                    "document.querySelector('#notice b')?.textContent === 'Could not open project'"
                )
                notice = page.locator("#notice").inner_text()
                assert "Could not read project file: simulated file read failure" in notice
                assert "invalid JSON" not in notice
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
