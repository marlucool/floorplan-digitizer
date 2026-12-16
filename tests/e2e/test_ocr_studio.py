from __future__ import annotations

import struct
import threading
import zlib
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright


def make_png(width: int = 400, height: int = 180) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    pixels = b"".join(b"\x00" + b"\xff\xff\xff\xff" * width for _ in range(height))
    header = struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass


def test_ocr_studio_manual_crop_and_typed_label() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    samples: list[dict[str, object]] = []
    png = make_png()

    def dataset_payload() -> dict[str, object]:
        return {
            "dataset_id": "handwriting", "dataset_dir": "local",
            "summary": {"samples": len(samples), "sources": 1 if samples else 0, "writers": 0,
                        "by_text_style": {"handwritten": len(samples)}, "splits_present": False,
                        "independent_groups": len(samples), "verified_samples": len(samples),
                        "valid": True, "split_counts": {}, "split_group_counts": {}},
            "samples": samples,
        }

    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})

            def api_mock(route) -> None:
                request = route.request
                path = request.url.split("?", 1)[0]
                if path.endswith("/api/ocr/status"):
                    route.fulfill(json={"status": "ok", "paddleocr_installed": True, "paddle_installed": True})
                elif path.endswith("/api/ocr/datasets") and request.method == "GET":
                    route.fulfill(json={"datasets": [{"dataset_id": "handwriting", "summary": dataset_payload()["summary"]}]})
                elif path.endswith("/api/ocr/datasets/handwriting") and request.method == "GET":
                    route.fulfill(json=dataset_payload())
                elif path.endswith("/api/ocr/datasets/handwriting/quality") and request.method == "GET":
                    route.fulfill(json={
                        "schema": "planline-ocr-quality-report/v1", "dataset": "handwriting",
                        "valid": True, "sample_count": len(samples), "verified_count": len(samples),
                        "source_count": 1 if samples else 0, "writer_count": 0,
                        "duplicate_crop_count": 0, "conflicting_duplicate_image_count": 0,
                        "character_frequencies": {"4": 1, ",": 1, "2": 1, "0": 2, " ": 1, "m": 2},
                        "warnings": [{"code": "small_dataset", "message": "A few samples are not enough to claim reliable model accuracy."}],
                        "notes": [], "ready_for_training": False, "splits": {"present": False, "counts": {}, "groups": {}}
                    })
                elif path.endswith("/api/ocr/datasets/handwriting/samples") and request.method == "POST":
                    body = request.post_data_buffer or b""
                    assert b"4,200 mm" in body
                    assert b'name="source_id"' in body
                    assert b'name="verified"' in body and b"true" in body
                    samples.append({"crop_id": "crop-001", "text": "4,200 mm", "text_style": "handwritten",
                                    "source_id": "plan-01", "writer_id": "", "verified": True,
                                    "split": None, "image_url": "/placeholder.png"})
                    route.fulfill(status=201, json={"added": 1, "dataset": dataset_payload()})
                elif path.endswith("/samples/crop-001") and request.method == "PATCH":
                    assert b"4,200 mm (checked)" in (request.post_data_buffer or b"")
                    samples[0]["text"] = "4,200 mm (checked)"
                    route.fulfill(json={"dataset": dataset_payload()})
                elif path.endswith("/samples/crop-001") and request.method == "DELETE":
                    samples.clear()
                    route.fulfill(json={"dataset": dataset_payload()})
                else:
                    route.fulfill(status=404, json={"detail": f"Unexpected test route: {path}"})

            page.route("**/api/ocr/**", api_mock)
            page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html")
            page.wait_for_function("document.querySelector('#datasetSelect option[value=handwriting]') !== null")
            assert page.locator(".studio-hero .eyebrow").inner_text() == "OPTIONAL TOOL"
            assert page.get_by_role("navigation", name="Primary navigation").get_by_role("link", name="Drawing", exact=True).is_visible()
            training = page.locator("#modelTraining")
            assert not training.evaluate("(node) => node.open")
            page.locator('.studio-workflow a[href="#modelTraining"]').click()
            assert training.evaluate("(node) => node.open")
            for control in (
                "#ocrDependencyNote", "#prepareTrainingAssetsButton", "#modelVariant",
                "#trainingEpochs", "#trainingBatch", "#trainButton",
                "#benchmarkBaseButton", "#benchmarkTrainedButton",
            ):
                assert page.locator(control).is_visible(), f"Expanded training panel hid {control}."
            training_height = training.evaluate("node => node.getBoundingClientRect().height")
            content_height = training.locator(".training-content").evaluate("node => node.scrollHeight")
            assert training_height >= content_height, (
                f"Expanded OCR training content is clipped (panel={training_height}, content={content_height})."
            )
            page.locator("#auditDatasetButton").click()
            page.wait_for_function("!document.querySelector('#qualityPanel').classList.contains('hidden')")
            assert "small dataset" in page.locator("#qualityWarnings").inner_text().lower()
            page.set_input_files("#cropFiles", [
                {"name": "old-plan.png", "mimeType": "image/png", "buffer": png},
                {"name": "old-plan-page-2.png", "mimeType": "image/png", "buffer": png},
            ])
            page.wait_for_function("document.querySelector('#cropCanvas').width > 0")
            canvas = page.locator("#cropCanvas")
            canvas.scroll_into_view_if_needed()
            canvas_box = canvas.bounding_box()
            assert canvas_box is not None
            page.mouse.move(canvas_box["x"] + 30, canvas_box["y"] + 35)
            page.mouse.down()
            page.mouse.move(canvas_box["x"] + 250, canvas_box["y"] + 100, steps=4)
            page.mouse.up()
            page.wait_for_function("document.querySelector('#cropSelectionInfo').textContent.includes('px crop')")
            assert not page.locator("#labelVerified").is_checked(), "New crop labels must require explicit verification."
            page.locator("#sampleText").fill("4,200 mm")
            assert page.locator("#saveCropButton").is_disabled(), "Typing a label alone must not imply verification."
            page.locator("#labelVerified").check()
            page.wait_for_function("!document.querySelector('#saveCropButton').disabled")
            page.locator("#saveCropButton").click()
            page.wait_for_selector(".sample-row")
            assert page.locator(".sample-row-info strong").inner_text() == "4,200 mm"

            # Verification must reset for every image, not just the first crop in a queue.
            page.wait_for_function("document.querySelector('#queueStatus').textContent.includes('2 / 2')")
            assert not page.locator("#labelVerified").is_checked()
            assert page.locator("#sampleText").input_value() == ""
            assert page.locator("#saveCropButton").is_disabled()
            page.locator("#skipCropButton").click()
            assert "QUEUE COMPLETE" in page.locator("#queueStatus").inner_text()

            # Existing labels must be editable, and the corrected value must refresh in the sample list.
            page.locator(".sample-row").click()
            assert page.locator("#editActions").is_visible()
            assert page.locator("#savedImagePreview").get_attribute("src") == "/placeholder.png"
            page.locator("#sampleText").fill("discard this edit")
            page.keyboard.press("Escape")
            assert page.locator("#editActions").is_hidden()
            assert page.locator(".sample-row-info strong").inner_text() == "4,200 mm"

            # Ctrl+Enter must save a correction using the same action as the visible button.
            page.locator(".sample-row").click()
            page.locator("#sampleText").fill("4,200 mm (checked)")
            page.keyboard.press("Control+Enter")
            page.wait_for_function("document.querySelector('.sample-row-info strong')?.textContent === '4,200 mm (checked)'")
            assert page.locator("#editActions").is_hidden()

            # Deletion requires explicit confirmation and refreshes the empty dataset state.
            page.locator(".sample-row").click()
            page.once("dialog", lambda dialog: dialog.dismiss())
            page.locator("#deleteSampleButton").click()
            assert page.locator(".sample-row").count() == 1
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#deleteSampleButton").click()
            page.wait_for_function("document.querySelectorAll('.sample-row').length === 0")
            assert "No saved crops yet" in page.locator("#sampleList").inner_text()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_ocr_benchmark_shows_style_scores_and_limited_test_scope() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    benchmark_report = {
        "engine": "PaddleOCR",
        "model": "PP-OCRv5_mobile_rec",
        "split": "test",
        "metrics": {
            "sample_count": 5,
            "predicted_count": 5,
            "exact_matches": 4,
            "exact_match_rate": 0.8,
            "prediction_coverage_rate": 1.0,
            "character_error_rate": 0.04,
        },
        "evaluation_scope": {
            "sample_count": 5,
            "independent_group_count": 1,
            "source_count": 1,
            "writer_count": 1,
        },
        "by_text_style": {
            "handwritten": {
                "sample_count": 3,
                "predicted_count": 3,
                "exact_matches": 2,
                "exact_match_rate": 2 / 3,
                "prediction_coverage_rate": 1.0,
                "character_error_rate": 0.1,
            },
            "printed": {
                "sample_count": 2,
                "predicted_count": 2,
                "exact_matches": 2,
                "exact_match_rate": 1.0,
                "prediction_coverage_rate": 1.0,
                "character_error_rate": 0.0,
            },
        },
        "notes": [
            "Only manually verified dataset labels are scored.",
            "The test split contains only one independent group.",
        ],
    }

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})

            api_requests: list[str] = []
            page_errors: list[str] = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))

            def api_mock(route) -> None:
                request = route.request
                path = urlparse(request.url).path
                api_requests.append(request.method + " " + path)
                if path == "/api/ocr/status":
                    route.fulfill(json={
                        "python_compatible_for_paddle": True,
                        "training_runtime_ready": True,
                        "inference_runtime_ready": True,
                        "paddle_installed": True,
                        "paddleocr_installed": True,
                        "paddle_cuda_available": False,
                        "training_note": "CPU OCR runtime ready.",
                    })
                elif path == "/api/ocr/training-assets":
                    route.fulfill(json={
                        "ready": True,
                        "source_version": "3.3.1",
                        "model_variant": "mobile",
                        "paddleocr_dir": "local/paddleocr",
                        "pretrained_model": "local/mobile.pdparams",
                    })
                elif path == "/api/ocr/datasets" and request.method == "GET":
                    route.fulfill(json={"datasets": [{
                        "dataset_id": "handwriting",
                        "summary": {
                            "samples": 50,
                            "sources": 12,
                            "writers": 3,
                            "by_text_style": {"handwritten": 35, "printed": 15},
                            "splits_present": True,
                            "independent_groups": 12,
                            "verified_samples": 50,
                            "valid": True,
                            "split_counts": {"train": 40, "validation": 5, "test": 5},
                            "split_group_counts": {"train": 8, "validation": 2, "test": 2},
                        },
                    }]})
                elif path == "/api/ocr/datasets/handwriting":
                    route.fulfill(json={
                        "dataset_id": "handwriting",
                        "dataset_dir": "local",
                        "summary": {
                            "samples": 50,
                            "sources": 12,
                            "writers": 3,
                            "by_text_style": {"handwritten": 35, "printed": 15},
                            "splits_present": True,
                            "independent_groups": 12,
                            "verified_samples": 50,
                            "valid": True,
                            "split_counts": {"train": 40, "validation": 5, "test": 5},
                            "split_group_counts": {"train": 8, "validation": 2, "test": 2},
                        },
                        "samples": [],
                        "available_models": [],
                    })
                elif path == "/api/ocr/jobs" and request.method == "GET":
                    # Deliberately return reverse chronological order: restore
                    # the latest completed benchmark, not an older interruption.
                    route.fulfill(json={"jobs": [
                        {
                            "job_id": "older-interrupted", "kind": "training",
                            "status": "interrupted", "logs": "Older interrupted training job.",
                            "created_at": "2026-12-10T10:00:00+00:00",
                            "finished_at": "2026-12-10T10:30:00+00:00",
                        },
                        {
                            "job_id": "newer-completed", "kind": "benchmark",
                            "status": "completed", "logs": "Latest benchmark completed.",
                            "created_at": "2026-12-15T10:00:00+00:00",
                            "finished_at": "2026-12-15T10:30:00+00:00",
                        },
                    ]})
                elif path == "/api/ocr/datasets/handwriting/benchmark" and request.method == "POST":
                    route.fulfill(json={
                        "job_id": "benchmark-001",
                        "kind": "benchmark",
                        "status": "queued",
                        "logs": "Starting held-out benchmark.",
                    })
                elif path == "/api/ocr/jobs/benchmark-001" and request.method == "GET":
                    route.fulfill(json={
                        "job_id": "benchmark-001",
                        "kind": "benchmark",
                        "status": "completed",
                        "model": "PP-OCRv5_mobile_rec",
                        "logs": "Held-out evaluation complete.",
                        "metrics": benchmark_report,
                    })
                else:
                    route.fulfill(status=404, json={"detail": f"Unexpected route: {path}"})

            page.route("**/api/ocr/**", api_mock)
            page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html")
            page.wait_for_function(
                "() => document.querySelector('#datasetSelect')?.value === 'handwriting' " +
                "&& Boolean(document.querySelector('#datasetHint')?.textContent.trim()) " +
                "&& document.querySelector('#benchmarkBaseButton')?.disabled === false",
                timeout=10000,
            )
            readiness = page.evaluate("""() => ({
                apiStatus: document.querySelector('#apiStatus')?.textContent,
                trainingReadiness: document.querySelector('#trainingReadiness')?.textContent,
                benchmarkDisabled: document.querySelector('#benchmarkBaseButton')?.disabled,
                datasetId: document.querySelector('#datasetSelect')?.value,
                splitHint: document.querySelector('#datasetHint')?.textContent
            })""")
            assert readiness["datasetId"] == "handwriting", (
                f"Dataset did not load: {readiness}; API requests: {api_requests}; "
                f"page errors: {page_errors}"
            )
            assert not readiness["benchmarkDisabled"], (
                f"Benchmark is disabled: {readiness}; API requests: {api_requests}; "
                f"page errors: {page_errors}"
            )
            page.locator("#modelTraining > summary").click()
            assert page.locator("#modelTraining").evaluate("(node) => node.open")
            page.locator("#benchmarkBaseButton").click()
            page.wait_for_function(
                "!document.querySelector('#benchmarkMetrics').classList.contains('hidden')"
            )
            page.wait_for_function(
                "document.querySelectorAll('.benchmark-style-row').length === 2"
            )

            style_rows = page.locator(".benchmark-style-row")
            assert "Handwritten" in style_rows.nth(0).inner_text()
            assert "66.7% exact" in style_rows.nth(0).inner_text()
            assert "Printed" in style_rows.nth(1).inner_text()
            assert "100.0% exact" in style_rows.nth(1).inner_text()
            scope_note = page.locator(".metrics-note").inner_text()
            assert "5 held-out samples" in scope_note
            assert "1 independent group" in scope_note
            assert "1 drawing" in scope_note
            assert "1 writer" in scope_note
            warnings = page.locator(".metrics-warning")
            assert warnings.count() == 2
            assert "not evidence of generalisation" in warnings.first.inner_text()
            assert "unseen handwriting authors" in warnings.nth(1).inner_text()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.parametrize("job_status", ["running", "interrupted"])
def test_ocr_studio_reopens_training_panel_for_existing_jobs(job_status: str) -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def api_mock(route) -> None:
        path = urlparse(route.request.url).path
        if path == "/api/ocr/status":
            route.fulfill(json={
                "python_compatible_for_paddle": True,
                "training_runtime_ready": True,
                "inference_runtime_ready": True,
                "paddle_installed": True,
                "paddleocr_installed": True,
                "paddle_cuda_available": False,
                "training_note": "CPU OCR runtime ready.",
            })
        elif path == "/api/ocr/training-assets":
            route.fulfill(json={"ready": True, "source_version": "3.3.1",
                                "model_variant": "mobile", "paddleocr_dir": "local/paddleocr",
                                "pretrained_model": "local/mobile.pdparams"})
        elif path == "/api/ocr/datasets" and route.request.method == "GET":
            route.fulfill(json={"datasets": [{
                "dataset_id": "handwriting",
                "summary": {"samples": 12, "sources": 4, "writers": 2,
                            "splits_present": True, "independent_groups": 4,
                            "verified_samples": 12, "valid": True,
                            "split_counts": {"train": 8, "validation": 2, "test": 2}},
            }]})
        elif path == "/api/ocr/datasets/handwriting":
            route.fulfill(json={
                "dataset_id": "handwriting", "dataset_dir": "local",
                "summary": {"samples": 12, "sources": 4, "writers": 2,
                            "splits_present": True, "independent_groups": 4,
                            "verified_samples": 12, "valid": True,
                            "split_counts": {"train": 8, "validation": 2, "test": 2}},
                "samples": [], "available_models": [],
            })
        elif path == "/api/ocr/jobs" and route.request.method == "GET":
            route.fulfill(json={"jobs": [{
                "job_id": "job-restore-001", "kind": "training",
                "status": job_status, "logs": "Restored job log.",
                "error": "The application restarted before completion." if job_status == "interrupted" else None,
            }]})
        elif path == "/api/ocr/jobs/job-restore-001":
            route.fulfill(json={"job_id": "job-restore-001", "kind": "training",
                                "status": "running", "logs": "Training resumed."})
        else:
            route.fulfill(status=404, json={"detail": f"Unexpected route: {path}"})

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/api/ocr/**", api_mock)
            page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html", wait_until="domcontentloaded")
            page.wait_for_function("""() => {
                const panel = document.querySelector("#modelTraining");
                const job = document.querySelector("#jobPanel");
                return panel?.open && job && !job.classList.contains("hidden");
            }""")
            assert page.locator("#jobStatus").inner_text() == job_status.upper()
            expected_log = "Training resumed." if job_status == "running" else "Restored job log."
            assert expected_log in page.locator("#jobLog").inner_text()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_ocr_studio_restores_completed_benchmark_results_after_reload() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    report = {
        "engine": "PaddleOCR",
        "model": "PP-OCRv5_mobile_rec",
        "split": "test",
        "metrics": {
            "sample_count": 5,
            "predicted_count": 5,
            "exact_matches": 4,
            "exact_match_rate": 0.8,
            "prediction_coverage_rate": 1.0,
            "character_error_rate": 0.04,
        },
        "evaluation_scope": {
            "sample_count": 5,
            "independent_group_count": 3,
            "source_count": 3,
            "writer_count": 2,
        },
        "by_text_style": {},
        "notes": ["Restored from the saved OCR job record."],
    }

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})

            def api_mock(route) -> None:
                path = urlparse(route.request.url).path
                if path == "/api/ocr/status":
                    route.fulfill(json={
                        "python_compatible_for_paddle": True,
                        "training_runtime_ready": True,
                        "inference_runtime_ready": True,
                        "paddle_installed": True,
                        "paddleocr_installed": True,
                        "paddle_cuda_available": False,
                    })
                elif path == "/api/ocr/training-assets":
                    route.fulfill(json={"ready": False})
                elif path == "/api/ocr/datasets" and route.request.method == "GET":
                    route.fulfill(json={"datasets": [{
                        "dataset_id": "handwriting",
                        "summary": {"samples": 5, "sources": 3, "writers": 2,
                                    "by_text_style": {}, "splits_present": True,
                                    "independent_groups": 3, "verified_samples": 5,
                                    "valid": True, "split_counts": {},
                                    "split_group_counts": {}},
                    }]})
                elif path == "/api/ocr/datasets/handwriting":
                    route.fulfill(json={
                        "dataset_id": "handwriting", "dataset_dir": "local",
                        "summary": {"samples": 5, "sources": 3, "writers": 2,
                                    "by_text_style": {}, "splits_present": True,
                                    "independent_groups": 3, "verified_samples": 5,
                                    "valid": True, "split_counts": {},
                                    "split_group_counts": {}},
                        "samples": [], "available_models": [],
                    })
                elif path == "/api/ocr/jobs":
                    route.fulfill(json={"jobs": [{
                        "job_id": "benchmark-restore",
                        "kind": "benchmark",
                        "status": "completed",
                        "created_at": "2026-12-10T01:00:00Z",
                        "logs": "Held-out evaluation complete.",
                        "metrics": report,
                    }]})
                else:
                    route.fulfill(status=404, json={"detail": f"Unexpected route: {path}"})

            page.route("**/api/ocr/**", api_mock)
            page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html")
            page.wait_for_function(
                "!document.querySelector('#benchmarkMetrics').classList.contains('hidden')"
            )
            page.locator("#modelTraining > summary").click()
            assert page.locator("#jobStatus").inner_text() == "COMPLETED"
            assert "Held-out evaluation complete." in page.locator("#jobLog").inner_text()
            assert "80.0%" in page.locator("#benchmarkMetrics").inner_text()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_ocr_job_polling_backs_off_and_recovers_after_transient_errors() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    poll_count = 0

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.clock.install()

            def api_mock(route) -> None:
                nonlocal poll_count
                request = route.request
                path = urlparse(request.url).path
                if path == "/api/ocr/status":
                    route.fulfill(json={
                        "python_compatible_for_paddle": True,
                        "training_runtime_ready": True,
                        "inference_runtime_ready": True,
                        "paddle_installed": True,
                        "paddleocr_installed": True,
                        "paddle_cuda_available": False,
                    })
                elif path == "/api/ocr/training-assets":
                    route.fulfill(json={"ready": True, "model_variant": "mobile"})
                elif path == "/api/ocr/datasets" and request.method == "GET":
                    route.fulfill(json={"datasets": [{
                        "dataset_id": "handwriting",
                        "summary": {
                            "samples": 50, "sources": 12, "writers": 3,
                            "by_text_style": {"handwritten": 50},
                            "splits_present": True, "independent_groups": 12,
                            "verified_samples": 50, "valid": True,
                            "split_counts": {"train": 40, "validation": 5, "test": 5},
                            "split_group_counts": {"train": 8, "validation": 2, "test": 2},
                        },
                    }]})
                elif path == "/api/ocr/datasets/handwriting":
                    route.fulfill(json={
                        "dataset_id": "handwriting", "dataset_dir": "local",
                        "summary": {
                            "samples": 50, "sources": 12, "writers": 3,
                            "by_text_style": {"handwritten": 50},
                            "splits_present": True, "independent_groups": 12,
                            "verified_samples": 50, "valid": True,
                            "split_counts": {"train": 40, "validation": 5, "test": 5},
                            "split_group_counts": {"train": 8, "validation": 2, "test": 2},
                        },
                        "samples": [], "available_models": [],
                    })
                elif path == "/api/ocr/jobs" and request.method == "GET":
                    route.fulfill(json={"jobs": []})
                elif path == "/api/ocr/datasets/handwriting/benchmark" and request.method == "POST":
                    route.fulfill(json={
                        "job_id": "polling-job", "kind": "benchmark",
                        "status": "queued", "logs": "Starting benchmark.",
                    })
                elif path == "/api/ocr/jobs/polling-job" and request.method == "GET":
                    poll_count += 1
                    if poll_count <= 5:
                        route.fulfill(status=503, json={"detail": "Temporarily unavailable."})
                    elif poll_count == 6:
                        route.fulfill(status=408, json={"detail": "Request timeout."})
                    elif poll_count == 7:
                        route.fulfill(status=429, json={"detail": "Rate limited."})
                    else:
                        route.fulfill(json={
                            "job_id": "polling-job", "kind": "benchmark",
                            "status": "running", "logs": "Benchmark is still running.",
                        })
                else:
                    route.fulfill(status=404, json={"detail": f"Unexpected route: {path}"})

            page.route("**/api/ocr/**", api_mock)
            page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html")
            page.wait_for_function(
                "document.querySelector('#jobStatus')?.textContent === 'COMPLETED' && " +
                "document.querySelector('#jobTitle')?.textContent === 'OCR benchmark'"
            )
            assert "Latest benchmark completed." in page.locator("#jobLog").inner_text()
            page.locator("#modelTraining > summary").click()
            page.locator("#benchmarkBaseButton").click()
            page.wait_for_function("document.querySelector('#jobStatus').textContent === 'RECONNECTING (1)'")
            assert poll_count == 1

            for expected in range(2, 6):
                page.clock.fast_forward(1800)
                page.wait_for_function(
                    f"document.querySelector('#jobStatus').textContent === 'RECONNECTING ({expected})'"
                )
                assert poll_count == expected

            page.clock.fast_forward(9999)
            assert poll_count == 5
            page.clock.fast_forward(1)
            page.wait_for_function("document.querySelector('#jobStatus').textContent === 'RECONNECTING (6)'")
            assert poll_count == 6

            page.clock.fast_forward(10000)
            page.wait_for_function("document.querySelector('#jobStatus').textContent === 'RECONNECTING (7)'")
            assert poll_count == 7
            page.clock.fast_forward(10000)
            page.wait_for_function("document.querySelector('#jobStatus').textContent === 'RUNNING'")
            assert poll_count == 8

            page.clock.fast_forward(1799)
            assert poll_count == 8
            page.clock.fast_forward(1)
            page.wait_for_function("document.querySelector('#jobStatus').textContent === 'RUNNING'")
            assert poll_count == 9
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)