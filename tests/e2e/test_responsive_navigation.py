from __future__ import annotations

import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def test_navigation_and_theme_toggle_stay_inside_header_at_responsive_widths() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            for width in (320, 360, 390, 520, 760, 761, 820, 900, 1024, 1180, 1280, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                page.goto(f"http://127.0.0.1:{server.server_port}/dashboard.html")
                page.wait_for_load_state("domcontentloaded")

                header = page.locator(".topbar")
                nav = page.locator("#primaryNavigation")
                toggle = page.locator("#themeToggle")
                assert header.count() == nav.count() == toggle.count() == 1

                if width <= 760:
                    page.locator(".nav-menu-toggle").click()
                    assert page.locator(".topbar").evaluate(
                        "(el) => el.classList.contains('menu-open')"
                    )

                header_box = header.bounding_box()
                nav_box = nav.bounding_box()
                toggle_box = toggle.bounding_box()
                assert header_box and nav_box and toggle_box

                if width <= 760:
                    # The expanded mobile menu is an anchored overlay below the
                    # compact header; its controls belong inside the menu panel.
                    assert toggle_box["x"] >= nav_box["x"] - 1
                    assert toggle_box["x"] + toggle_box["width"] <= nav_box["x"] + nav_box["width"] + 1
                    assert toggle_box["y"] >= nav_box["y"] - 1
                    assert toggle_box["y"] + toggle_box["height"] <= nav_box["y"] + nav_box["height"] + 1
                else:
                    assert toggle_box["x"] >= header_box["x"] - 1
                    assert toggle_box["x"] + toggle_box["width"] <= header_box["x"] + header_box["width"] + 1
                    assert toggle_box["y"] >= header_box["y"] - 1
                    assert toggle_box["y"] + toggle_box["height"] <= header_box["y"] + header_box["height"] + 1
                    brand_box = page.locator(".brand").bounding_box()
                    assert brand_box
                    # Wide desktop layouts may keep the navigation beside the
                    # brand; tablet layouts intentionally place it on a second
                    # row. In either case their boxes must not intersect.
                    nav_right = nav_box["x"] + nav_box["width"]
                    nav_bottom = nav_box["y"] + nav_box["height"]
                    brand_right = brand_box["x"] + brand_box["width"]
                    brand_bottom = brand_box["y"] + brand_box["height"]
                    separated = (
                        nav_right <= brand_box["x"] + 1
                        or brand_right <= nav_box["x"] + 1
                        or nav_bottom <= brand_box["y"] + 1
                        or brand_bottom <= nav_box["y"] + 1
                    )
                    assert separated, (
                        f"navigation overlaps brand at {width}px: "
                        f"nav={nav_box}, brand={brand_box}"
                    )

                active = page.locator('.repo-link[aria-current="page"]')
                assert active.count() == 1
                glow_state = active.evaluate("""el => {
                    const style = getComputedStyle(el, "::after");
                    const rect = el.getBoundingClientRect();
                    return {
                        opacity: Number(style.opacity),
                        content: style.content,
                        width: parseFloat(style.width),
                        height: parseFloat(style.height),
                        box: {width: rect.width, height: rect.height}
                    };
                }""")
                assert glow_state["opacity"] > 0, glow_state
                assert glow_state["content"] != "none", glow_state
                assert glow_state["width"] > 0 and glow_state["height"] > 0, glow_state

            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_all_primary_pages_have_no_viewport_horizontal_overflow() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            for document in ("dashboard.html", "index.html", "ocr.html", "settings.html"):
                for width in (320, 360, 390, 520, 760, 900, 1024, 1280, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.goto(f"http://127.0.0.1:{server.server_port}/{document}")
                    page.wait_for_load_state("domcontentloaded")
                    page.wait_for_timeout(100)
                    dimensions = page.evaluate("""() => ({
                        viewport: document.documentElement.clientWidth,
                        document: document.documentElement.scrollWidth,
                        body: document.body.scrollWidth
                    })""")
                    assert dimensions["document"] <= dimensions["viewport"] + 1, (
                        f"{document} overflows horizontally at {width}px: {dimensions}"
                    )
                    assert dimensions["body"] <= dimensions["viewport"] + 1, (
                        f"{document} body overflows horizontally at {width}px: {dimensions}"
                    )
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

def test_ocr_mobile_workflow_labels_and_footer_remain_readable() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            for width in (320, 360, 390, 520):
                page.set_viewport_size({"width": width, "height": 900})
                page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html")
                page.wait_for_load_state("domcontentloaded")
                workflow = page.locator(".studio-workflow")
                workflow.evaluate("(el) => el.classList.remove('hidden')")
                for link in workflow.locator("a").all():
                    assert link.evaluate("(el) => getComputedStyle(el).flexDirection") == "column"
                for label in workflow.locator("strong").all():
                    box = label.bounding_box()
                    assert box and box["width"] > 0
                    assert float(label.evaluate("(el) => parseFloat(getComputedStyle(el).fontSize)")) >= 12
                    assert label.evaluate(
                        "(el) => el.getBoundingClientRect().height <= parseFloat(getComputedStyle(el).lineHeight) + 1"
                    ), f"OCR workflow label wrapped at {width}px: {label.inner_text()}"
                dimensions = page.evaluate("""() => ({
                    viewport: document.documentElement.clientWidth,
                    document: document.documentElement.scrollWidth
                })""")
                assert dimensions["document"] <= dimensions["viewport"] + 1, (
                    f"OCR Studio overflows at {width}px: {dimensions}"
                )
                if width <= 520:
                    footer = page.locator("footer")
                    assert footer.evaluate("(el) => getComputedStyle(el).flexDirection") == "column"
                    assert float(footer.evaluate("(el) => parseFloat(getComputedStyle(el).fontSize)")) >= 11
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_settings_metadata_uses_shared_product_typography() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            for width in (320, 390, 760, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                page.goto(f"http://127.0.0.1:{server.server_port}/settings.html")
                page.wait_for_load_state("domcontentloaded")
                typography = page.locator(".settings-meta-grid > div").first.evaluate("""(el) => {
                    const bodyFont = getComputedStyle(document.body).fontFamily;
                    const labels = [...document.querySelectorAll('.settings-meta-grid span, .settings-meta-grid strong, .workspace-links a strong')].map((node) => ({
                        text: node.textContent.trim(),
                        font: getComputedStyle(node).fontFamily,
                        size: parseFloat(getComputedStyle(node).fontSize)
                    }));
                    return {bodyFont, labels};
                }""")
                assert typography["labels"], f"Settings metadata missing at {width}px"
                for label in typography["labels"]:
                    assert label["font"] == typography["bodyFont"], (
                        f"Settings metadata uses inconsistent typography at {width}px: {label}"
                    )
                    assert label["size"] >= 12, (
                        f"Settings metadata is too small at {width}px: {label}"
                    )
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
