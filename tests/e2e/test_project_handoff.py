from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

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


def test_project_handoff_is_independent_of_session_storage_and_other_tabs() -> None:
    with TemporaryDirectory(prefix="planline-handoff-storage-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                page.add_init_script("""Object.defineProperty(window, "sessionStorage", {
                    configurable: true,
                    get() { throw new Error("sessionStorage is blocked"); }
                });""")
                page.goto(url, wait_until="networkidle")
                handoffs = page.evaluate("""async () => {
                    const first = new File(["first project"], "first.planline", {type: "application/json"});
                    const second = new File(["second project"], "second.planline", {type: "application/json"});
                    const firstId = await window.PlanlineRecentProjects.queueFile(first);
                    const secondId = await window.PlanlineRecentProjects.queueFile(second);
                    const restoredSecond = await window.PlanlineRecentProjects.takeQueuedFile(secondId);
                    const restoredFirst = await window.PlanlineRecentProjects.takeQueuedFile(firstId);
                    return {
                        firstId,
                        secondId,
                        first: {name: restoredFirst?.name, text: await restoredFirst?.text()},
                        second: {name: restoredSecond?.name, text: await restoredSecond?.text()}
                    };
                }""")
                assert handoffs["firstId"] != handoffs["secondId"]
                assert handoffs["first"] == {"name": "first.planline", "text": "first project"}
                assert handoffs["second"] == {"name": "second.planline", "text": "second project"}
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)
