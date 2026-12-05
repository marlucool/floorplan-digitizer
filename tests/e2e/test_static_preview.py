from __future__ import annotations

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


def _capture_argos(page, name: str) -> None:
    """Save deterministic UI snapshots for the Argos CLI upload."""
    screenshot_dir = Path(__file__).resolve().parents[2] / "screenshots" / "argos"
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    page.evaluate("() => document.fonts.ready.then(() => true)")
    page.screenshot(
        path=str(screenshot_dir / f"{name}.png"),
        full_page=True,
        animations="disabled",
        caret="hide",
    )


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
                    expect(page.locator("h1").first).to_contain_text("Turn a scanned plan")
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    theme_toggle = page.locator("#themeToggle")
                    expect(theme_toggle).to_be_visible()
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "light")
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("#healthTitle")).to_have_text("Static preview")
                    expect(page.locator("#healthDetails")).to_contain_text("Backend services are disabled")
                    expect(page.locator("#healthDot")).to_be_visible()
                    expect(page.locator("#healthLabel")).to_have_text("Static UI preview")
                    expect(page.locator(".health-mark")).to_have_css("color", "rgb(139, 139, 125)")
                    expect(page.locator("#refreshHealth")).to_be_hidden()
                    expect(page.locator('.workspace-card.drawing-card[href="drawing.html"]')).to_be_visible()
                    expect(page.locator('.utility-link[href="ocr.html"]')).to_be_visible()
                    expect(page.locator('.utility-link[href="settings.html"]')).to_be_visible()
                    expect(page.locator('.utility-link[href="documentation/index.html"]')).to_be_visible()
                    expect(page.locator('.top-links a[href="drawing.html"]')).to_be_visible()

                    _capture_argos(page, "dashboard-dark-desktop")
                    page.set_viewport_size({"width": 390, "height": 844})
                    _capture_argos(page, "dashboard-dark-mobile")
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "light")
                    _capture_argos(page, "dashboard-light-desktop")
                    page.set_viewport_size({"width": 390, "height": 844})
                    _capture_argos(page, "dashboard-light-mobile")
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")

                    page.goto(url + "drawing.html", wait_until="domcontentloaded")
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("#resultStatus")).to_have_text("DETECTION COMPLETE", timeout=15000)
                    expect(page.locator("#apiStatus")).to_contain_text("Static UI preview")
                    expect(page.locator("#detectionList .detection-row")).to_have_count(11)
                    expect(page.locator("#ocrAssistStatus")).to_contain_text("OCR is disabled")
                    expect(page.locator("#fileInput")).to_be_disabled()
                    expect(page.locator("#saveProject")).to_be_disabled()
                    expect(page.locator("#exportReview")).to_be_disabled()
                    expect(page.locator("#checkChain")).to_be_disabled()
                    expect(page.locator("#reconstructWalls")).to_be_disabled()
                    expect(page.locator("#reconstructionStatus")).to_contain_text("verify horizontal and vertical dimensions")
                    page.wait_for_function(
                        "() => { const image = document.querySelector('#previewImage'); return image && image.complete && image.naturalWidth === 1200; }",
                        timeout=10000,
                    )

                    _capture_argos(page, "drawing-dark-desktop")
                    page.set_viewport_size({"width": 390, "height": 844})
                    _capture_argos(page, "drawing-dark-mobile")
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    drawing_theme_toggle = page.locator("#themeToggle")
                    expect(drawing_theme_toggle).to_be_visible()
                    drawing_theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "light")
                    _capture_argos(page, "drawing-light-desktop")
                    page.set_viewport_size({"width": 390, "height": 844})
                    _capture_argos(page, "drawing-light-mobile")
                    page.set_viewport_size({"width": 1440, "height": 1000})
                    drawing_theme_toggle.click()
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")

                    page.goto(url + "ocr.html", wait_until="domcontentloaded")
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("h1").first).to_be_visible()
                    expect(page.locator("#apiStatus")).to_contain_text("Static OCR preview")
                    expect(page.locator("#annotationMessage")).to_contain_text("disabled in this static preview")

                    page.goto(url + "settings.html", wait_until="domcontentloaded")
                    expect(page.locator("html")).to_have_attribute("data-theme", "dark")
                    expect(page.locator("h1").first).to_be_visible()
                    expect(page.locator("#updateTitle")).to_have_text("Updates disabled in static preview")
                    expect(page.locator("#currentVersion")).to_have_text("Unavailable in preview")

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
                    expect(page.locator("h1").first).to_have_text("Documentation.")
                    assert page.locator(".documentation-file").count() > 10
                    expect(page.locator('.documentation-file[href="PLANLINE_ARCHITECTURE.md.html"]')).to_be_visible()
                    expect(page.locator('.documentation-file[href="rysunek.png.html"]')).to_be_visible()
                    search = page.locator("#documentationSearch")
                    expect(search).to_be_enabled()
                    search.fill("architecture")
                    assert page.locator(".documentation-file:visible").count() > 0
                    search.fill("")

                    page.goto(url + "documentation/ARCHITECTURE.md.html", wait_until="domcontentloaded")
                    expect(page.locator(".documentation-article-heading h1")).to_contain_text("Planline architecture")
                    expect(page.locator(".documentation-toc")).to_be_visible()
                    architecture_link = page.locator('.documentation-prose a[href="PLANLINE_ARCHITECTURE.md.html"]')
                    expect(architecture_link).to_be_visible()
                    architecture_link.click()
                    expect(page).to_have_url(url + "documentation/PLANLINE_ARCHITECTURE.md.html")

                    # Documentation must use the same responsive navigation as the other pages.
                    page.set_viewport_size({"width": 390, "height": 844})
                    expect(page.locator(".nav-menu-toggle")).to_be_visible()
                    expect(page.locator("#primaryNavigation")).to_be_hidden()
                    page.locator(".nav-menu-toggle").click()
                    expect(page.locator("#primaryNavigation")).to_be_visible()
                    expect(page.locator('#primaryNavigation a[aria-current="page"]')).to_have_text("Documentation")
                    # The documentation viewer intentionally has no separate
                    # Architecture workspace entry; architecture references live
                    # in the generated documentation catalogue instead.
                    expect(page.locator('#primaryNavigation a[href="../architecture.html"]')).to_have_count(0)
                    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "Documentation overflows at 390px"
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


                    # The Architecture workspace remains directly addressable,
                    # but it is deliberately not duplicated in the Documentation navbar.
                    page.goto(url + "architecture.html", wait_until="domcontentloaded")
                    expect(page).to_have_url(url + "architecture.html")
                    expect(page.locator(".architecture-prose")).to_be_visible()

                    # The Architecture workspace must link back into the project documentation.
                    page.set_viewport_size({"width": 390, "height": 844})
                    expect(page.locator(".nav-menu-toggle")).to_be_visible()
                    expect(page.locator("#primaryNavigation")).to_be_hidden()
                    page.locator(".nav-menu-toggle").click()
                    expect(page.locator("#primaryNavigation")).to_be_visible()
                    expect(page.locator('#primaryNavigation a[aria-current="page"]')).to_have_text("Architecture")
                    expect(page.locator('#primaryNavigation a[href="documentation/index.html"]')).to_be_visible()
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
