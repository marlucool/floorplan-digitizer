from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from playwright.sync_api import sync_playwright

from scripts.build_ui_preview import build_preview


def _serve(site: Path):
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


@pytest.mark.skipif(not os.environ.get("AXE_CORE_JS"), reason="axe-core runs in its dedicated CI job")
def test_primary_workspaces_have_no_critical_accessibility_violations() -> None:
    axe_path = os.environ.get("AXE_CORE_JS")
    assert axe_path and Path(axe_path).is_file(), "AXE_CORE_JS must point to the installed axe-core bundle."
    routes = ["/", "/drawing.html", "/ocr.html", "/settings.html"]
    with TemporaryDirectory(prefix="planline-accessibility-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, base_url = _serve(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                failures = []
                for route in routes:
                    page.goto(base_url.rstrip("/") + route, wait_until="networkidle")
                    page.add_script_tag(path=axe_path)
                    result = page.evaluate("""async () => {
                        const report = await axe.run(document, {
                            runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] }
                        });
                        return report.violations.map((item) => ({
                            id: item.id,
                            impact: item.impact,
                            description: item.help,
                            nodes: item.nodes.map((node) => node.target.join(", ")).slice(0, 5)
                        }));
                    }""")
                    critical = [item for item in result if item["impact"] == "critical"]
                    if critical:
                        failures.append({"route": route, "violations": critical})
                browser.close()
                assert not failures, f"Critical accessibility violations: {failures}"
        finally:
            server.terminate()
            server.wait(timeout=5)
