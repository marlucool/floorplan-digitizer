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


def test_project_handoff_storage_is_correct_for_installed_and_preview_modes() -> None:
    with TemporaryDirectory(prefix="planline-handoff-storage-") as temporary:
        site = build_preview(Path(temporary) / "site")
        # The installed shell loads the shared handoff module without the
        # Pages shim, so it must retain its IndexedDB storage behaviour.
        (site / "installed-handoff.html").write_text(
            '<!doctype html><html lang="en"><body><script src="recent-projects.js"></script></body></html>',
            encoding="utf-8",
        )
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                installed = browser.new_page()
                installed.add_init_script("""Object.defineProperty(window, "sessionStorage", {
                    configurable: true,
                    get() { throw new Error("sessionStorage is blocked"); }
                });""")
                installed.goto(url.rstrip("/") + "/installed-handoff.html", wait_until="networkidle")
                installed_handoffs = installed.evaluate("""async () => {
                    const first = new File(["first project"], "first.planline", {type: "application/json"});
                    const second = new File(["second project"], "second.planline", {type: "application/json"});
                    const firstId = await window.PlanlineRecentProjects.queueFile(first);
                    const secondId = await window.PlanlineRecentProjects.queueFile(second);
                    const database = await new Promise((resolve, reject) => {
                        const request = indexedDB.open("planline-project-handoff", 1);
                        request.onsuccess = () => resolve(request.result);
                        request.onerror = () => reject(request.error);
                    });
                    await new Promise((resolve, reject) => {
                        const transaction = database.transaction("pending", "readwrite");
                        transaction.objectStore("pending").put({
                            file: new File(["expired project"], "expired.planline", {type: "application/json"}),
                            queuedAt: Date.now() - 25 * 60 * 60 * 1000
                        }, "project:expired-handoff-1234");
                        transaction.oncomplete = resolve;
                        transaction.onerror = () => reject(transaction.error);
                    });
                    database.close();
                    await window.PlanlineRecentProjects.prunePendingHandoffs();
                    const expiredHandoff = await window.PlanlineRecentProjects.takeQueuedFile("expired-handoff-1234");
                    const restoredSecond = await window.PlanlineRecentProjects.takeQueuedFile(secondId);
                    const restoredFirst = await window.PlanlineRecentProjects.takeQueuedFile(firstId);
                    const firstStillQueued = await window.PlanlineRecentProjects.takeQueuedFile(firstId);
                    await window.PlanlineRecentProjects.ackQueuedFile(firstId);
                    await window.PlanlineRecentProjects.ackQueuedFile(secondId);
                    const firstAfterAck = await window.PlanlineRecentProjects.takeQueuedFile(firstId);
                    return {
                        firstId,
                        secondId,
                        first: {name: restoredFirst?.name, text: await restoredFirst?.text()},
                        second: {name: restoredSecond?.name, text: await restoredSecond?.text()},
                        expiredHandoff: expiredHandoff?.name ?? null,
                        firstStillQueued: firstStillQueued?.name,
                        firstAfterAck: firstAfterAck?.name ?? null,
                        databases: (await indexedDB.databases()).map(database => database.name)
                    };
                }""")
                assert installed_handoffs["firstId"] != installed_handoffs["secondId"]
                assert installed_handoffs["first"] == {"name": "first.planline", "text": "first project"}
                assert installed_handoffs["second"] == {"name": "second.planline", "text": "second project"}
                assert installed_handoffs["expiredHandoff"] is None
                assert installed_handoffs["firstStillQueued"] == "first.planline"
                assert installed_handoffs["firstAfterAck"] is None
                assert "planline-project-handoff" in installed_handoffs["databases"]

                preview = browser.new_page()
                preview.add_init_script("""Object.defineProperty(window, "sessionStorage", {
                    configurable: true,
                    get() { throw new Error("sessionStorage is blocked"); }
                });""")
                preview.goto(url, wait_until="networkidle")
                preview_error = preview.evaluate("""async () => {
                    try {
                        await window.PlanlineRecentProjects.queueFile(
                            new File(["preview project"], "preview.planline", {type: "application/json"})
                        );
                        return null;
                    } catch (error) {
                        return error.message;
                    }
                }""")
                assert "static preview does not transfer project files" in preview_error.lower()
                preview_databases = preview.evaluate(
                    "async () => (await indexedDB.databases()).map(database => database.name)"
                )
                assert "planline-project-handoff" not in preview_databases
                preview_storage = preview.evaluate("""() => {
                    try {
                        return sessionStorage.getItem("planline-preview-project-handoff-v1");
                    } catch (error) {
                        return { unavailable: true, message: error.message };
                    }
                }""")
                assert preview_storage is None or preview_storage["unavailable"], preview_storage
                browser.close()
        finally:
            server.terminate()
            server.wait(timeout=5)


def test_project_file_read_error_is_distinct_from_invalid_json() -> None:
    with TemporaryDirectory(prefix="planline-project-read-error-") as temporary:
        site = build_preview(Path(temporary) / "site")
        server, url = _serve_preview(site)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page()
                page.add_init_script("""
                    const nativeText = File.prototype.text;
                    File.prototype.text = function() {
                        if (this.name === "read-error.planline") {
                            return Promise.reject(new Error("simulated file read failure"));
                        }
                        return nativeText.call(this);
                    };
                """)
                page.goto(url.rstrip("/") + "/drawing.html", wait_until="networkidle")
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
            server.terminate()
            server.wait(timeout=5)
