from __future__ import annotations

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


def test_static_preview_starts_at_dashboard_and_keeps_workspaces_available() -> None:
    api_requests: list[str] = []
    with TemporaryDirectory(prefix="planline-preview-") as temporary:
        site = build_preview(Path(temporary) / "site")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])

        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "http.server",
                str(port),
                "--bind",
                "127.0.0.1",
                "--directory",
                str(site),
            ],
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
                    page.on(
                        "response",
                        lambda response: asset_errors.append(f"{response.status} {response.url}")
                        if response.status >= 400 and response.url.startswith(url)
                        else None,
                    )
                    page.on(
                        "request",
                        lambda request: api_requests.append(request.url)
                        if "/api/" in request.url
                        else None,
                    )
                    page.add_init_script("localStorage.setItem('planline-theme', 'light');")
                    page.goto(url, wait_until="domcontentloaded")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("h1").first).to_contain_text("Your drawings.")
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    theme_toggle = page.locator("#themeToggle")
                    expect(theme_toggle).to_be_visible()
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "light")
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    _assert_preview_banner_is_the_only_backend_notice(page)
                    expect(page.locator(".projects-status-row")).to_be_hidden()
                    assert "preview build" not in page.locator("body").inner_text().lower()
                    expect(page.locator("#healthDetails")).to_be_hidden()
                    expect(page.locator("#headerHealthDot")).to_be_hidden()
                    expect(page.locator("#healthLabel")).to_be_hidden()
                    expect(page.locator("#healthDot")).to_be_hidden()
                    expect(page.locator(".projects-local-note")).to_be_hidden()
                    expect(page.locator(".projects-heading > div > p:last-child")).to_have_text(
                        "Sample floor plan."
                    )
                    expect(page.locator(".project-start")).to_be_visible()
                    expect(page.get_by_role("heading", name="From floor plan to editable geometry")).to_be_visible()
                    expect(page.locator(".project-workflow a")).to_have_count(4)
                    expect(page.locator(".dashboard-tools")).to_have_count(0)
                    expect(page.locator(".dashboard-recents-note")).to_have_count(0)
                    expect(page.locator('.dashboard-tool-link[href="ocr.html"] small')).to_have_text(
                        "Optional: explore dataset annotation and dimension-recognition training."
                    )
                    expect(page.locator(".dashboard-recents-note")).to_have_count(0)
                    expect(page.locator(".recent-projects-empty")).to_have_text(
                        "No recent files yet."
                    )
                    expect(page.locator('.dashboard-tool-link[href="ocr.html"] small')).to_have_text(
                        "Optional: explore dataset annotation and dimension-recognition training."
                    )
                    expect(page.locator('.dashboard-tool-link[href="settings.html"] small')).to_have_text(
                        "Appearance and update preferences."
                    )
                    expect(page.locator(".health-mark")).to_have_css("background-color", "rgb(168, 181, 186)")
                    expect(page.locator("#refreshHealth")).to_be_hidden()
                    expect(page.locator('.projects-actions a.primary-button[href="drawing.html"]')).to_be_visible()
                    expect(page.locator('.dashboard-tool-link[href="ocr.html"]')).to_be_visible()
                    expect(page.locator('.dashboard-tool-link[href="settings.html"]')).to_be_visible()
                    expect(page.locator('.dashboard-tool-link[href="documentation/index.html"]')).to_be_visible()
                    expect(page.locator('.top-links a[href="drawing.html"]')).to_be_visible()

                    page.goto(url + "drawing.html", wait_until="domcontentloaded")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("#resultStatus")).to_have_text("DETECTION COMPLETE", timeout=15000)
                    expect(page.locator("#dimensionTextReview")).to_be_visible()
                    expect(page.locator(".limitations")).to_have_attribute("open", null)
                    expect(page.locator("#dimensionTextReview")).to_have_attribute("open", "")
                    expect(page.locator(".dimension-text-empty strong")).to_have_text(
                        "No reviewable dimension-text crops were returned."
                    )
                    expect(page.locator(".dimension-text-empty p")).to_have_text(
                        "These sample detections include dimension-value boxes but no OCR-ready text crops. In the installed app, available crops appear here for transcription and line/wall matching."
                    )
                    _assert_preview_banner_is_the_only_backend_notice(page)
                    expect(page.locator("#apiStatus")).to_be_hidden()
                    expect(page.locator("#apiDot")).to_be_hidden()
                    expect(page.locator(".privacy-note")).to_be_hidden()
                    expect(page.locator("#detectionList .detection-row")).to_have_count(11)
                    expect(page.locator("#ocrAssistStatus")).to_have_text("Manual transcription only.")
                    expect(page.locator("#fileInput")).to_be_disabled()
                    expect(page.locator("#saveProject")).to_be_disabled()
                    expect(page.locator("#exportReview")).to_be_disabled()
                    expect(page.locator("#checkChain")).to_be_disabled()
                    expect(page.locator("#reconstructWalls")).to_be_disabled()
                    expect(page.locator("#reconstructionStatus")).to_contain_text("verify horizontal and vertical dimensions")
                    expect(page.locator('.workflow-step[data-step="draw"]')).to_have_attribute("href", "#geometryDetails")
                    expect(page.locator(".workflow-guide-hint")).to_have_count(0)
                    page.wait_for_function(
                        "() => { const image = document.querySelector('#previewImage'); return image && image.complete && image.naturalWidth === 1200; }",
                        timeout=10000,
                    )

                    page.goto(url + "ocr.html", wait_until="domcontentloaded")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("h1").first).to_be_visible()
                    _assert_preview_banner_is_the_only_backend_notice(page)
                    expect(page.locator("#apiStatus")).to_be_hidden()
                    expect(page.locator("#annotationMessage")).to_be_hidden()
                    expect(page.locator("#ocrDependencyNote")).to_be_hidden()
                    expect(page.locator("#gpuAvailabilityNote")).to_be_hidden()
                    expect(page.locator("#trainingAssetsStatus")).to_be_hidden()
                    expect(page.locator("#datasetHint")).to_have_text(
                        "Verified crops grouped by drawing."
                    )
                    expect(page.locator("#datasetHint")).to_be_visible()
                    expect(page.locator(".dataset-select-row")).to_be_hidden()
                    expect(page.locator(".dataset-transfer-details")).to_be_hidden()
                    expect(page.locator("#datasetStats")).to_be_hidden()
                    expect(page.locator("#datasetState")).to_have_text("SAMPLE")
                    expect(page.locator('.studio-workflow a[href="#datasetSetup"] strong')).to_have_text("Explore a dataset")
                    expect(page.locator("footer span:first-child")).to_have_text("PLANLINE · OCR STUDIO")
                    expect(page.locator("footer")).not_to_contain_text("data stays in datasets/ocr")
                    expect(page.locator(".studio-upload small")).to_be_hidden()
                    expect(page.locator(".studio-upload")).to_have_attribute("aria-disabled", "true")
                    expect(page.locator(".studio-upload")).to_have_class(re.compile(r"is-preview-disabled"))
                    expect(page.locator("#trainingReadiness")).to_be_hidden()
                    expect(page.locator("#labelVerified")).not_to_be_checked()
                    expect(page.locator("#labelVerified")).to_be_disabled()
                    expect(page.locator(".verified-label")).to_have_class(re.compile(r"is-preview-disabled"))
                    assert page.locator(".verified-label").evaluate(
                        "(el) => getComputedStyle(el).color"
                    ) != "rgb(74, 101, 75)", "Unloaded OCR sample must not appear verified."

                    page.goto(url + "settings.html", wait_until="domcontentloaded")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("h1").first).to_be_visible()
                    _assert_preview_banner_is_the_only_backend_notice(page)
                    expect(page.locator("#updateStatus")).to_be_hidden()
                    expect(page.locator("#updateIndicator")).to_be_hidden()
                    expect(page.locator("#currentVersion")).to_be_hidden()
                    expect(page.locator(".settings-runtime-preference")).to_be_hidden()
                    expect(page.locator(".top-meta")).to_be_hidden()
                    expect(page.locator("#applicationSettings .settings-copy")).to_have_text(
                        "Planline is a desktop-first workspace for reviewing floor plans and preparing 2D geometry."
                    )

                    # Settings content, including release badges and update controls,
                    # must remain inside the viewport on narrow phones and tablets.
                    for width in (320, 360, 390, 520, 760, 900, 1024, 1280):
                        page.set_viewport_size({"width": width, "height": 900})
                        page.wait_for_timeout(60)
                        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"Settings overflows at {width}px"
                    page.set_viewport_size({"width": 1440, "height": 1000})

                    # Open the documentation through the shared Settings navigation,
                    # not by typing its URL directly.
                    page.locator('.top-links a[href="documentation/index.html"]').click()
                    expect(page).to_have_url(url + "documentation/index.html")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("body > .planline-preview-banner:first-child")).to_have_count(1)
                    expect(page.locator("h1").first).to_have_text("Documentation.")
                    assert page.locator(".documentation-file").count() > 10
                    expect(page.locator("#documentationSearch")).to_be_enabled()
                    expect(page.locator('.documentation-file[href="PLANLINE_ARCHITECTURE.md.html"]')).to_be_visible()
                    expect(page.locator('.documentation-file[href="rysunek.png.html"]')).to_be_visible()

                    page.goto(url + "documentation/ARCHITECTURE.md.html", wait_until="domcontentloaded")
                    _assert_canonical_stylesheet(page)
                    expect(page.locator("body > .planline-preview-banner:first-child")).to_have_count(1)
                    expect(page.locator(".documentation-article-heading h1")).to_contain_text("Planline architecture")
                    expect(page.locator(".documentation-toc")).to_be_visible()
                    architecture_link = page.locator('.documentation-prose a[href="PLANLINE_ARCHITECTURE.md.html"]')
                    expect(architecture_link).to_be_visible()
                    architecture_link.click()
                    expect(page).to_have_url(url + "documentation/PLANLINE_ARCHITECTURE.md.html")
                    expect(page.locator("body > .planline-preview-banner:first-child")).to_have_count(1)

                    # Documentation must use the same responsive navigation as the other pages.
                    page.set_viewport_size({"width": 390, "height": 844})
                    expect(page.locator(".nav-menu-toggle")).to_be_visible()
                    expect(page.locator("#primaryNavigation")).to_be_hidden()
                    page.locator(".nav-menu-toggle").click()
                    expect(page.locator("#primaryNavigation")).to_be_visible()
                    expect(page.locator('#primaryNavigation a[aria-current="page"]')).to_have_text("Documentation")
                    expect(page.locator('#primaryNavigation a[href="../architecture.html"]')).to_have_count(0)
                    overflow = page.evaluate("""() => {
                        const width = window.innerWidth;
                        return [...document.querySelectorAll("body *")].map((element) => {
                            const rect = element.getBoundingClientRect();
                            return {tag: element.tagName, id: element.id, className: typeof element.className === "string" ? element.className : "", left: Math.round(rect.left), right: Math.round(rect.right), width: Math.round(rect.width)};
                        }).filter((item) => item.right > width + 1 || item.left < -1).slice(0, 12);
                    }""")
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), f"Documentation overflows at 390px: {overflow}"
                    page.locator(".nav-menu-toggle").click()
                    expect(page.locator("#primaryNavigation")).to_be_hidden()

                    # Disable smooth motion in the smoke test so the anchor
                    # position is measured after the browser completes the jump.
                    page.emulate_media(reduced_motion="reduce")
                    # Clicking a section link must leave its heading below the
                    # measured sticky header, including after the header wraps on mobile.
                    section_link = page.locator(".documentation-toc a").first
                    target_id = section_link.get_attribute("href").removeprefix("#")
                    section_link.click()
                    page.wait_for_function(
                        """(targetId) => {
                          const target = document.getElementById(targetId);
                          const header = document.querySelector(".topbar");
                          if (!target || !header) return false;
                          const headerBottom = header.getBoundingClientRect().bottom;
                          const targetTop = target.getBoundingClientRect().top;
                          return targetTop >= headerBottom + 6;
                        }""",
                        arg=target_id,
                        timeout=5000,
                    )

                    page.set_viewport_size({"width": 390, "height": 844})
                    page.evaluate("window.scrollTo(0, 0)")
                    page.wait_for_timeout(150)
                    section_link = page.locator(".documentation-toc a").first
                    target_id = section_link.get_attribute("href").removeprefix("#")
                    section_link.click()
                    page.wait_for_function(
                        """(targetId) => {
                          const target = document.getElementById(targetId);
                          const header = document.querySelector(".topbar");
                          if (!target || !header) return false;
                          return target.getBoundingClientRect().top >= header.getBoundingClientRect().bottom + 6;
                        }""",
                        arg=target_id,
                        timeout=5000,
                    )


                    # Reach the engineering reference through Documentation, not the workspace navigation.
                    page.locator(".documentation-back").click()
                    expect(page).to_have_url(url + "documentation/index.html")
                    architecture_entry = page.locator('.documentation-footer a[href="../architecture.html"]')
                    expect(architecture_entry).to_be_visible()
                    architecture_entry.click()
                    expect(page).to_have_url(url + "architecture.html")
                    expect(page.locator("body > .planline-preview-banner:first-child")).to_have_count(1)
                    expect(page.locator(".architecture-prose")).to_be_visible()

                    # The engineering reference links back to Documentation, not a separate nav tab.
                    page.set_viewport_size({"width": 390, "height": 844})
                    expect(page.locator(".nav-menu-toggle")).to_be_visible()
                    expect(page.locator("#primaryNavigation")).to_be_hidden()
                    page.locator(".nav-menu-toggle").click()
                    expect(page.locator("#primaryNavigation")).to_be_visible()
                    expect(page.locator('#primaryNavigation a[aria-current="page"]')).to_have_text("Documentation")
                    expect(page.locator('#primaryNavigation a[href="documentation/index.html"]')).to_be_visible()
                    expect(page.locator('#primaryNavigation a[href="architecture.html"]')).to_have_count(0)
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Architecture overflows at 390px"
                    page.locator('#primaryNavigation a[href="documentation/index.html"]').click()
                    expect(page).to_have_url(url + "documentation/index.html")
                    expect(page.locator("h1").first).to_have_text("Documentation.")

                    assert not api_requests, f"The static preview attempted backend requests: {api_requests}"
                    assert not page_errors, f"The static preview raised uncaught browser errors: {page_errors}"
                    assert not asset_errors, f"The static preview loaded missing or failing assets: {asset_errors}"
                finally:
                    browser.close()
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
