from __future__ import annotations

import base64
import json
import re
import struct
import threading
import time
import zlib
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass




class OCRRaceHandler(QuietHandler):
    def _json(self, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/ocr/"):
            return super().do_GET()
        if parsed.path == "/api/ocr/status":
            return self._json({
                "python_compatible_for_paddle": True,
                "training_runtime_ready": True,
                "inference_runtime_ready": True,
                "paddle_installed": True,
                "paddleocr_installed": True,
                "paddle_cuda_available": False,
                "training_note": "Test OCR runtime ready.",
            })
        if parsed.path == "/api/ocr/training-assets":
            variant = parse_qs(parsed.query).get("model_variant", ["mobile"])[0]
            if variant == "mobile":
                time.sleep(0.9)
            return self._json({
                "ready": True,
                "paddleocr_dir": f"/assets/{variant}",
                "pretrained_model": f"/models/{variant}",
                "source_version": "test",
            })
        if parsed.path == "/api/ocr/datasets":
            return self._json({"datasets": [
                {"dataset_id": "dataset-one", "summary": {"samples": 1}},
                {"dataset_id": "dataset-two", "summary": {"samples": 2}},
            ]})
        if parsed.path.startswith("/api/ocr/datasets/"):
            dataset_id = parsed.path.rsplit("/", 1)[-1]
            if dataset_id == "dataset-one":
                time.sleep(0.9)
            samples = 1 if dataset_id == "dataset-one" else 2
            return self._json({
                "dataset_id": dataset_id,
                "summary": {
                    "samples": samples,
                    "sources": 1,
                    "writers": 1,
                    "independent_groups": 3,
                    "splits_present": False,
                    "valid": True,
                },
                "samples": [],
                "available_models": [],
            })
        if parsed.path == "/api/ocr/jobs/active":
            return self._json({"job": None})
        if parsed.path == "/api/ocr/jobs":
            return self._json({"jobs": []})
        self.send_error(404)



class OCRDatasetListRaceHandler(OCRRaceHandler):
    dataset_list_calls = 0
    dataset_list_lock = threading.Lock()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/ocr/training-assets":
            return self._json({
                "ready": True, "paddleocr_dir": "/assets/mobile",
                "pretrained_model": "/models/mobile", "source_version": "test",
            })
        if parsed.path == "/api/ocr/datasets":
            with self.dataset_list_lock:
                type(self).dataset_list_calls += 1
                call_number = type(self).dataset_list_calls
            if call_number == 1:
                time.sleep(1.0)
                return self._json({"datasets": [
                    {"dataset_id": "dataset-one", "summary": {"samples": 1}},
                ]})
            return self._json({"datasets": [
                {"dataset_id": "dataset-one", "summary": {"samples": 1}},
                {"dataset_id": "dataset-two", "summary": {"samples": 2}},
            ]})
        if parsed.path.startswith("/api/ocr/datasets/"):
            dataset_id = parsed.path.rsplit("/", 1)[-1]
            samples = 1 if dataset_id == "dataset-one" else 2
            return self._json({
                "dataset_id": dataset_id,
                "summary": {
                    "samples": samples, "sources": 1, "writers": 1,
                    "independent_groups": 3, "splits_present": False, "valid": True,
                },
                "samples": [], "available_models": [],
            })
        return super().do_GET()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        if urlparse(self.path).path == "/api/ocr/datasets":
            return self._json({"dataset_id": "dataset-two", "summary": {"samples": 2}})
        self.send_error(404)


class OCRPollingHandler(OCRRaceHandler):
    active_polls = 0
    max_active_polls = 0
    poll_count = 0
    poll_lock = threading.Lock()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/ocr/training-assets":
            return self._json({
                "ready": True,
                "paddleocr_dir": "/assets/mobile",
                "pretrained_model": "/models/mobile",
                "source_version": "test",
            })
        if parsed.path == "/api/ocr/datasets/dataset-one":
            return self._json({
                "dataset_id": "dataset-one",
                "summary": {
                    "samples": 1, "sources": 1, "writers": 1,
                    "independent_groups": 3, "splits_present": True, "valid": True,
                },
                "samples": [], "available_models": [],
            })
        if parsed.path == "/api/ocr/jobs":
            return self._json({"jobs": [{
                "job_id": "slow-job", "status": "running", "kind": "training", "logs": "Training started",
            }]})
        if parsed.path == "/api/ocr/jobs/slow-job":
            with self.poll_lock:
                type(self).active_polls += 1
                type(self).poll_count += 1
                type(self).max_active_polls = max(type(self).max_active_polls, type(self).active_polls)
            try:
                time.sleep(2.4)
                return self._json({
                    "job_id": "slow-job", "status": "running", "logs": "Training in progress",
                    "epoch": 1, "epochs": 10,
                })
            finally:
                with self.poll_lock:
                    type(self).active_polls -= 1
        return super().do_GET()

def make_png(width: int = 2, height: int = 2) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    pixels = b"".join(b"\x00" + b"\xff\xff\xff\xff" * width for _ in range(height))
    header = struct.pack(">2I5B", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


def test_drawing_zoom_and_manual_chain_checker() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.route(
                "**/api/health",
                lambda route: route.fulfill(
                    json={
                        "status": "ok",
                        "detector_weights_present": True,
                        "detector_loaded": False,
                        "ocr_available": False,
                        "dimension_chain_validation_available": True,
                        "dimension_association_available": True,
                        "manual_geometry_available": True,
                        "automatic_geometry_available": False,
                        "geometry_available": False,
                    }
                ),
            )
            page.route(
                "**/api/ocr/status",
                lambda route: route.fulfill(json={"paddle_installed": True, "paddleocr_installed": True}),
            )
            page.route(
                "**/api/ocr/models",
                lambda route: route.fulfill(json={"models": [
                    {"model_id": "base:PP-OCRv5_mobile_rec", "label": "PP-OCRv5 mobile", "kind": "base"}
                ]}),
            )
            page.route(
                "**/api/ocr/datasets",
                lambda route: route.fulfill(json={"datasets": [
                    {"dataset_id": "handwritten-dimensions", "summary": {"samples": 2}}
                ]}),
            )
            def interpret_dimension(route) -> None:
                text = json.loads(route.request.post_data or "{}").get("text", "")
                if text in {"2685 mm", "4,200 mm"}:
                    value = "2685" if text == "2685 mm" else "4200"
                    route.fulfill(json={
                        "raw_text": text,
                        "status": "parsed",
                        "dimension_type": "linear",
                        "value": value,
                        "unit": "mm",
                        "value_mm": value,
                        "reason": None,
                        "requires_review": True,
                    })
                else:
                    route.fulfill(json={
                        "raw_text": text,
                        "status": "unit_missing",
                        "dimension_type": "linear",
                        "value": "4200",
                        "unit": None,
                        "value_mm": None,
                        "reason": "A unit is not written; no conversion to millimetres was made.",
                        "requires_review": True,
                    })

            page.route("**/api/interpret-dimension", interpret_dimension)
            crop_saved: dict[str, str] = {}

            def save_crop(route) -> None:
                crop_saved["body"] = route.request.post_data or ""
                route.fulfill(json={"crop_id": "crop-003", "dataset": {"dataset_id": "handwritten-dimensions"}})
            sample_png = make_png(400, 300)
            preview_data_url = "data:image/png;base64," + base64.b64encode(sample_png).decode("ascii")

            def analyse(route) -> None:
                request_body = route.request.post_data or ""
                assert "confidence_threshold" in request_body
                assert "0.4" in request_body
                assert "brightness" in request_body and "20" in request_body
                assert "contrast" in request_body and "1.25" in request_body
                route.fulfill(
                    json={
                        "confidence_threshold": 0.4,
                        "preprocessing": {"brightness": 20, "contrast": 1.25, "method": "linear_intensity_only"},
                        "image": {"width": 400, "height": 300},
                        "counts": {"wall": 2, "dimension_line": 1, "dimension_value": 1},
                        "detections": [
                            {"id": "det-001", "class_name": "wall", "bbox": {"x1": 100, "y1": 60, "x2": 110, "y2": 250, "width": 10, "height": 190}, "confidence": 0.95},
                            {"id": "det-002", "class_name": "dimension_line", "bbox": {"x1": 110, "y1": 50, "x2": 290, "y2": 54, "width": 180, "height": 4}, "confidence": 0.88},
                            {"id": "det-003", "class_name": "wall", "bbox": {"x1": 290, "y1": 60, "x2": 300, "y2": 250, "width": 10, "height": 190}, "confidence": 0.92},
                            {"id": "det-004", "class_name": "dimension_value", "bbox": {"x1": 170, "y1": 25, "x2": 230, "y2": 45, "width": 60, "height": 20}, "confidence": 0.77}
                        ],
                        "dimension_regions": [
                            {
                                "id": "det-004",
                                "class_name": "dimension_value",
                                "bbox": {"x1": 170, "y1": 25, "x2": 230, "y2": 45, "width": 60, "height": 20},
                                "confidence": 0.77,
                                "association": {
                                    "dimension_value_id": "det-004",
                                    "status": "candidate",
                                    "confirmed": False,
                                    "candidate_lines": [
                                        {
                                            "dimension_line_id": "det-002",
                                            "orientation": "horizontal",
                                            "score": 0.84,
                                            "assignment_score": 0.88,
                                            "wall_span_status": "candidate",
                                            "wall_spans": [
                                                {
                                                    "wall_ids": ["det-001", "det-003"],
                                                    "orientation": "horizontal",
                                                    "method": "between_vertical_walls",
                                                    "span_px": 180,
                                                    "score": 0.91,
                                                    "assignment_score": 0.90,
                                                    "globally_assigned": True,
                                                    "globally_assigned_to": "det-004",
                                                    "gap_center_px": 200,
                                                    "text_center_offset_px": 0,
                                                    "line_center_offset_px": 0,
                                                    "endpoint_residual_px": 0,
                                                    "perpendicular_offset_px": 0,
                                                    "intervening_wall_count": 0
                                                }
                                            ]
                                        }
                                    ]
                                },
                                "crop_bbox": {"x1": 161, "y1": 17, "x2": 239, "y2": 53, "width": 78, "height": 36},
                                "crop_data_url": preview_data_url
                            }
                        ],
                        "preview_data_url": preview_data_url,
                        "notes": [],
                    }
                )

            page.route("**/api/analyze", analyse)
            def recognise_review(route) -> None:
                body = route.request.post_data or ""
                assert "base:PP-OCRv5_mobile_rec" in body
                assert '"page_index":0' in body
                assert '"ocr_model_id":"base:PP-OCRv5_mobile_rec"' in body
                route.fulfill(json={
                    "engine": "PaddleOCR",
                    "model": "PP-OCRv5_mobile_rec",
                    "device": "cpu",
                    "predictions": [{"detection_id": "det-004", "text": "4,200 mm", "confidence": 0.93}],
                    "skipped_crops": 0,
                    "notes": ["Predictions are unverified suggestions."],
                })

            page.route("**/api/ocr/recognize-review", recognise_review)
            submitted: dict[str, object] = {}
            dxf_submitted: dict[str, object] = {}
            dwg_submitted: dict[str, object] = {}

            def dwg_capability(route) -> None:
                route.fulfill(json={
                    "available": True,
                    "converter": "ODA File Converter",
                    "target_version": "R2018",
                    "message": "DWG export ready.",
                })

            def export_dwg(route) -> None:
                dwg_submitted.update(json.loads(route.request.post_data or "{}"))
                route.fulfill(
                    body=b"AC1032\\nFAKE-DWG-CONTENT",
                    headers={
                        "Content-Type": "application/acad",
                        "Content-Disposition": 'attachment; filename="planline-reviewed-drawing.dwg"',
                    },
                )

            page.route("**/api/dwg-capability", dwg_capability)
            page.route("**/api/export-dwg", export_dwg)

            def validate_chain(route) -> None:
                submitted.update(json.loads(route.request.post_data))
                route.fulfill(
                    json={
                        "status": "matches",
                        "segment_total": "7500",
                        "overall_value": "7500",
                        "difference": "0",
                        "tolerance": "0",
                        "unit": "mm",
                        "unresolved_indices": [],
                        "overall_unresolved": False,
                        "unverified_indices": [],
                        "overall_verified": True,
                    }
                )

            page.route("**/api/validate-dimension-chain", validate_chain)

            dimension_graph_request: dict[str, object] = {}

            def solve_dimension_graph(route) -> None:
                request = json.loads(route.request.post_data or "{}")
                dimension_graph_request.update(request)
                constraints = request.get("constraints", [])
                axes = {item.get("axis") for item in constraints}
                mapped_wall_face_pair = (
                    len(constraints) == 2 and
                    axes == {"x", "y"} and
                    all(item.get("verified") is True for item in constraints) and
                    all(re.fullmatch(r"det-\d{3}:[xy][+-]", node)
                        for item in constraints
                        for node in (item.get("start_node", ""), item.get("end_node", "")))
                )
                if mapped_wall_face_pair:
                    route.fulfill(json={
                        "status": "consistent",
                        "axes": {
                            "x": {
                                "status": "consistent",
                                "coordinates_mm_relative": {
                                    "det-001:x+": "0",
                                    "det-002:x-": "4000"
                                },
                                "components": [{
                                    "id": "x-001",
                                    "nodes": ["det-001:x+", "det-002:x-"]
                                }],
                                "underconstrained": False,
                                "conflicts": [],
                                "proposals": [],
                                "unresolved_constraint_ids": [],
                                "unverified_constraint_ids": []
                            },
                            "y": {
                                "status": "consistent",
                                "coordinates_mm_relative": {
                                    "det-005:y+": "0",
                                    "det-006:y-": "3000"
                                },
                                "components": [{
                                    "id": "y-001",
                                    "nodes": ["det-005:y+", "det-006:y-"]
                                }],
                                "underconstrained": False,
                                "conflicts": [],
                                "proposals": [],
                                "unresolved_constraint_ids": [],
                                "unverified_constraint_ids": []
                            }
                        },
                        "conflicts": [],
                        "unresolved_constraint_ids": [],
                        "unverified_constraint_ids": [],
                        "underconstrained_axes": [],
                        "proposals": [],
                        "available_proposal_count": 0,
                        "tolerance_mm": "0.5",
                        "geometry_modified": False,
                        "all_proposals_require_confirmation": True,
                        "coordinate_reference": "relative",
                        "notes": []
                    })
                    return
                has_missing_span = len(constraints) > 1
                route.fulfill(json={
                    "status": "needs_review" if has_missing_span else "consistent",
                    "axes": {
                        "x": {
                            "status": "consistent",
                            "coordinates_mm_relative": {
                                "det-001:x+": "0",
                                "det-003:x-": "2685",
                            },
                            "components": [{"id": "x-001", "nodes": ["det-001:x+", "det-003:x-"]}],
                            "underconstrained": False,
                            "conflicts": [],
                            "proposals": [],
                            "unresolved_constraint_ids": [],
                            "unverified_constraint_ids": [],
                        },
                        "y": {
                            "status": "consistent",
                            "coordinates_mm_relative": {},
                            "components": [],
                            "underconstrained": False,
                            "conflicts": [],
                            "proposals": [],
                            "unresolved_constraint_ids": [],
                            "unverified_constraint_ids": [],
                        },
                    },
                    "conflicts": [],
                    "unresolved_constraint_ids": [],
                    "unverified_constraint_ids": [],
                    "underconstrained_axes": [],
                    "proposals": [{
                        "constraint_id": "missing-span",
                        "axis": "x",
                        "start_node": "det-001:x+",
                        "end_node": "det-003:x-",
                        "candidate_value_mm": "2685",
                        "supporting_constraint_ids": ["drawing-det-004"],
                        "available": has_missing_span,
                        "requires_confirmation": True,
                        "reason": "Independent verified path.",
                    }] if has_missing_span else [],
                    "available_proposal_count": 1 if has_missing_span else 0,
                    "tolerance_mm": "0.5",
                    "geometry_modified": False,
                    "all_proposals_require_confirmation": True,
                    "coordinate_reference": "relative",
                    "notes": [],
                })

            page.route("**/api/solve-dimension-constraints", solve_dimension_graph)

            def export_dxf(route) -> None:
                dxf_submitted.update(json.loads(route.request.post_data or "{}"))
                route.fulfill(
                    body="0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n",
                    headers={
                        "Content-Type": "application/dxf",
                        "Content-Disposition": 'attachment; filename="planline-manual-geometry.dxf"',
                    },
                )

            page.route("**/api/export-dxf", export_dxf)

            wall_check_request: dict[str, object] = {}

            def validate_wall_dimension(route) -> None:
                wall_check_request.update(json.loads(route.request.post_data or "{}"))
                route.fulfill(json={
                    "status": "within_tolerance",
                    "measured_length_mm": "2685.2",
                    "dimension_value_mm": "2685",
                    "delta_mm": "0.2",
                    "difference_percent": "0.01",
                    "tolerance_percent": "1",
                    "calibration_source": "user_supplied_two_point_reference",
                    "requires_review": True,
                    "geometry_modified": False,
                    "note": "Review only; no geometry changed.",
                })

            page.route("**/api/validate-wall-dimension", validate_wall_dimension)
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.set_input_files(
                "#fileInput",
                {
                    "name": "plan.png",
                    "mimeType": "image/png",
                    "buffer": sample_png,
                },
            )
            page.wait_for_function(
                "document.querySelector('#previewImage').naturalWidth === 400"
            )
            page.locator("#zoomIn").click()
            assert page.locator("#zoomLevel").inner_text() == "125%"
            page.locator("details.advanced-options > summary").click()
            assert page.locator("#confidenceValue").inner_text() == "0.25"
            page.locator("#brightnessControl").evaluate("(element) => { element.value = String(20); element.dispatchEvent(new Event('input', { bubbles: true })); }")
            page.locator("#contrastControl").evaluate("(element) => { element.value = String(1.25); element.dispatchEvent(new Event('input', { bubbles: true })); }")
            page.locator("#confidenceThreshold").evaluate(
                "(element) => { element.value = '0.4'; element.dispatchEvent(new Event('input', { bubbles: true })); }"
            )
            assert page.locator("#confidenceValue").inner_text() == "0.40"
            page.locator("#analyzeButton").click()
            page.wait_for_function(
                "document.querySelector('#resultStatus').textContent === 'DETECTION COMPLETE'"
            )
            page.wait_for_function(
                "!document.querySelector('#overlay').classList.contains('hidden')"
            )
            page.wait_for_selector(".ocr-suggestion")
            assert "4,200 mm" in page.locator(".ocr-suggestion").inner_text()
            assert "93%" in page.locator(".ocr-suggestion").inner_text()
            assert "check against drawing" in page.locator(".ocr-suggestion").inner_text()
            assert page.locator(".dimension-text-value").input_value() == "4,200 mm"
            page.wait_for_function("document.querySelector('.dimension-text-item').dataset.parsedValueMm === \"4200\"")
            assert page.locator(".dimension-text-item").get_attribute("data-parsed-value-mm") == "4200"
            assert not page.locator(".dimension-text-verified-input").is_checked()
            page.locator("#fitView").click()
            page.locator("#advancedGeometryTools").evaluate("(element) => { element.open = true; }")
            page.locator("#startCalibration").click()
            page.locator("#previewImage").click(position={"x": 50, "y": 100})
            page.locator("#previewImage").click(position={"x": 350, "y": 100})
            page.locator("#calibrationDistance").fill("3.5")
            page.locator("#calibrationUnit").select_option("m")
            page.locator("#applyCalibration").click()
            assert "0.08571" in page.locator("#calibrationResult").inner_text()
            assert page.locator("#calibrationState").inner_text() == "Applied"
            page.locator("#drawWallTool").click()
            page.locator("#previewImage").click(position={"x": 60, "y": 200})
            page.locator("#previewImage").click(position={"x": 300, "y": 200})
            assert page.locator("#geometryCount").inner_text() == "1 manual wall"
            page.locator("#selectWallTool").click()
            page.locator("#previewImage").click(position={"x": 180, "y": 200})
            assert page.locator("#deleteWall").is_enabled()
            page.locator("#deleteWall").click()
            assert page.locator("#geometryCount").inner_text() == "No wall edges yet"
            page.locator("#drawWallTool").click()
            page.locator("#previewImage").click(position={"x": 60, "y": 220})
            page.locator("#previewImage").click(position={"x": 300, "y": 220})
            assert page.locator("#geometryCount").inner_text() == "1 manual wall"
            page.locator("#selectWallTool").click()
            page.locator("#previewImage").click(position={"x": 180, "y": 220})
            assert "2.800 m" in page.locator("#wallLength").inner_text()
            image_box = page.locator("#previewImage").bounding_box()
            page.mouse.move(image_box["x"] + 60, image_box["y"] + 220)
            page.mouse.down()
            page.mouse.move(image_box["x"] + 70, image_box["y"] + 230, steps=4)
            page.mouse.up()
            assert "2.680 m" in page.locator("#wallLength").inner_text()
            page.locator("#drawWallTool").click()
            page.locator("#previewImage").click(position={"x": 305, "y": 222})
            assert "Snapped to manual-wall-002" in page.locator("#geometryStatus").inner_text()
            page.locator("#previewImage").click(position={"x": 350, "y": 220})
            assert page.locator("#geometryCount").inner_text() == "2 manual walls"
            page.locator("#selectWallTool").click()
            page.locator("#deleteWall").click()
            assert page.locator("#geometryCount").inner_text() == "1 manual wall"
            with page.expect_download() as svg_download_info:
                page.locator("#exportGeometry").click()
            svg_download = svg_download_info.value
            assert svg_download.suggested_filename == "plan-manual-geometry.svg"
            svg_text = Path(svg_download.path()).read_text()
            assert "<svg" in svg_text and 'id="manual-wall-002"' in svg_text
            assert 'x1="70" y1="230"' in svg_text
            page.locator("#drawRoomTool").click()
            page.locator("#previewImage").click(position={"x": 50, "y": 40})
            page.locator("#previewImage").click(position={"x": 150, "y": 40})
            page.locator("#previewImage").click(position={"x": 150, "y": 140})
            page.locator("#previewImage").click(position={"x": 50, "y": 140})
            assert page.locator("#finishRoom").is_enabled()
            page.locator("#finishRoom").click()
            assert page.locator("#roomCount").inner_text() == "1 room"
            assert "m²" in page.locator("#roomArea").inner_text()
            assert "not verified" in page.locator("#roomArea").inner_text()
            page.locator("#selectWallTool").click()
            # Explicitly select the room before editing one of its corners.
            page.locator("#previewImage").click(position={"x": 100, "y": 100})
            room_box = page.locator("#previewImage").bounding_box()
            # The first room corner is within the snap radius of the wall
            # endpoint at (50, 50), so drag from its actual snapped position.
            page.mouse.move(room_box["x"] + 50, room_box["y"] + 50)
            page.mouse.down()
            page.mouse.move(room_box["x"] + 60, room_box["y"] + 45, steps=10)
            page.mouse.up()
            page.wait_for_timeout(100)
            assert "m²" in page.locator("#roomArea").inner_text()
            with page.expect_download() as room_svg_download_info:
                page.locator("#exportGeometry").click()
            room_svg_download = room_svg_download_info.value
            room_svg_text = Path(room_svg_download.path()).read_text()
            assert 'id="manual-room-001"' in room_svg_text
            room_polygon = next(line for line in room_svg_text.splitlines() if '<polygon id="manual-room-001"' in line)
            room_points = room_polygon.split('points="', 1)[1].split('"', 1)[0].split()
            moved_x, moved_y = (float(value) for value in room_points[0].split(","))
            assert abs(moved_x - 60) < 1
            assert abs(moved_y - 45) < 1

            with page.expect_download() as dxf_download_info:
                page.locator("#exportDxf").click()
            dxf_download = dxf_download_info.value
            assert dxf_download.suggested_filename == "plan-manual-geometry.dxf"
            assert dxf_download.path()
            assert dxf_submitted["source_width"] == 400
            assert dxf_submitted["source_height"] == 300
            assert dxf_submitted["pixels_per_mm"] > 0
            assert len(dxf_submitted["segments"]) == 1
            assert len(dxf_submitted["rooms"]) == 1
            assert dxf_submitted["segments"][0]["id"] == "manual-wall-002"
            assert dxf_submitted["rooms"][0]["id"] == "manual-room-001"

            page.locator("#detectionSearch").fill("dimension_value")
            assert page.locator(".detection-row:visible").count() == 1
            page.locator("#detectionSearch").fill("does-not-exist")
            assert page.locator("#noDetectionMatches").is_visible()
            page.locator("#detectionSearch").fill("")
            page.locator("#detectionSort").select_option("confidence")
            page.locator('.detection-row[data-detection-id="det-004"]').click()
            assert page.locator("#selectedDetection").is_visible()
            assert "det-004" in page.locator("#selectedDetection").inner_text().lower()
            assert page.locator("html").get_attribute("data-theme") == "dark"
            page.locator("#themeToggle").click()
            assert page.locator("html").get_attribute("data-theme") == "light"
            page.locator("#themeToggle").click()
            assert page.locator("html").get_attribute("data-theme") == "dark"
            alignment = page.evaluate(
                "() => { const image = document.querySelector('#previewImage').getBoundingClientRect(); const canvas = document.querySelector('#overlay').getBoundingClientRect(); return { left: Math.abs(image.left - canvas.left), top: Math.abs(image.top - canvas.top), width: Math.abs(image.width - canvas.width), height: Math.abs(image.height - canvas.height) }; }"
            )
            assert max(alignment.values()) < 2

            assert page.locator("#dimensionTextReview").evaluate("(node) => node.open")
            page.locator(".dimension-text-value").fill("4200")
            page.locator(".dimension-text-style").select_option("handwritten")
            page.locator(".interpret-dimension-button").click()
            page.wait_for_function("document.querySelector('.dimension-interpretation').dataset.status === 'unit_missing'")
            assert "No unit is written" in page.locator(".dimension-interpretation").inner_text()
            assert "millimetres" in page.locator(".dimension-interpretation").inner_text()
            assert page.locator(".dimension-text-value").input_value() == "4200"
            assert page.locator(".dimension-text-item").get_attribute("data-detection-id") == "det-004"
            page.locator(".dimension-text-value").fill("2685 mm")
            page.locator(".interpret-dimension-button").click()
            page.wait_for_function("document.querySelector('.dimension-text-item').dataset.parsedValueMm === '2685'")
            assert "2685 mm" in page.locator(".dimension-interpretation").inner_text()
            page.locator(".dimension-text-verified-input").check()
            page.wait_for_function("Array.from(document.querySelector('#wallDimensionSelect').options).some(option => option.value === 'det-004')")

            page.locator("#selectWallTool").click()
            page.locator("#previewImage").click(position={"x": 185, "y": 225})
            page.locator("#wallDimensionSelect").select_option("det-004")
            assert page.locator("#wallDimensionSelect").input_value() == "det-004"
            assert page.locator("#checkWallDimension").is_enabled()
            page.locator("#checkWallDimension").click()
            page.wait_for_function("document.querySelector('#wallDimensionResult').dataset.status === 'within_tolerance'")
            assert "Within the selected tolerance" in page.locator("#wallDimensionResult").inner_text()
            assert wall_check_request["dimension_mm"] == "2685"
            assert wall_check_request["pixels_per_mm"] > 0
            assert abs(wall_check_request["wall_length_px"] - 2680.10) < 0.5
            assert wall_check_request["pixels_per_mm"] == 1
            assert wall_check_request["tolerance_percent"] == 1
            page.locator(".dataset-capture-details > summary").click()
            page.locator("#drawingDatasetSelect").select_option("handwritten-dimensions")
            page.locator("#drawingSourceId").fill("plan-01")
            page.locator("#drawingWriterId").fill("writer-a")
            page.route("**/api/ocr/datasets/handwritten-dimensions/samples", save_crop)
            assert page.locator(".save-dimension-crop").is_enabled()
            page.locator(".save-dimension-crop").click()
            page.wait_for_function("document.querySelector('.save-dimension-crop').textContent.includes('Saved to')")
            assert "2685 mm" in crop_saved["body"]
            assert "handwritten" in crop_saved["body"]
            assert "plan-01" in crop_saved["body"]
            assert "writer-a" in crop_saved["body"]
            assert page.locator(".dimension-line-select").input_value() == "det-002"
            assert page.locator(".dimension-wall-span-select").input_value() == "0"
            page.locator(".dimension-association-details > summary").click()
            page.locator(".dimension-line-select").select_option("det-002")
            page.locator(".dimension-wall-span-select").select_option("0")
            page.locator(".dimension-association-verified-input").check()

            page.locator("#dimensionNetworkDetails > summary").click()
            page.locator("#importReviewedDimensions").click()
            assert page.locator(".dimension-constraint-row").count() == 1
            assert page.locator(".constraint-id").first.input_value() == "drawing-det-004"
            assert page.locator(".constraint-start").first.input_value() == "det-001:x+"
            assert page.locator(".constraint-end").first.input_value() == "det-003:x-"
            assert page.locator(".constraint-axis").input_value() == "x"
            assert page.locator(".constraint-value").input_value() == "2685"
            assert page.locator(".constraint-verified").is_checked()
            page.locator("#solveDimensionNetwork").click()
            page.wait_for_selector('#dimensionNetworkResult[data-status="consistent"]')
            assert "det-001:x+ = 0 mm" in page.locator("#dimensionNetworkResult").inner_text()
            assert "det-003:x- = 2685 mm" in page.locator("#dimensionNetworkResult").inner_text()
            assert "Y axis" in page.locator("#dimensionNetworkResult").inner_text()
            assert "No verified relative coordinates are available." in page.locator("#dimensionNetworkResult").inner_text()
            # Imported wall-face endpoints belong to the constraint's axis.
            # They must not be treated as shared points with an unknown Y coordinate.
            assert dimension_graph_request["nodes"] == []
            assert dimension_graph_request["constraints"][0]["value_mm"] == 2685
            assert dimension_graph_request["constraints"][0]["verified"] is True
            page.locator("#addDimensionConstraint").click()
            second_constraint = page.locator(".dimension-constraint-row").nth(1)
            second_constraint.locator(".constraint-id").fill("missing-span")
            second_constraint.locator(".constraint-start").fill("det-001:x+")
            second_constraint.locator(".constraint-end").fill("det-003:x-")
            second_constraint.locator(".constraint-axis").select_option("x")
            page.locator("#solveDimensionNetwork").click()
            page.wait_for_selector(".use-dimension-proposal")
            page.locator(".use-dimension-proposal").click()
            assert second_constraint.locator(".constraint-value").input_value() == "2685"
            assert not second_constraint.locator(".constraint-verified").is_checked()

            page.locator("#advancedGeometryTools").evaluate("(element) => { element.open = true; }")
            page.locator("#chainChecker > summary").click()
            page.locator(".segment-value").nth(0).fill("3000")
            page.locator(".segment-verified").nth(0).check()
            page.locator("#addSegment").click()
            page.locator(".segment-value").nth(1).fill("4500")
            page.locator(".segment-verified").nth(1).check()
            page.locator("#overallValue").fill("7500")
            page.locator("#overallVerified").check()
            page.locator("#checkChain").click()
            page.wait_for_selector('#chainResult[data-status="matches"]')
            assert page.locator(".dimension-text-value").input_value() == "2685 mm"
            assert page.locator(".dimension-text-verified-input").is_checked()

            assert submitted["segment_values"] == ["3000", "4500"]
            assert submitted["segment_verified"] == [True, True]
            assert submitted["overall_value"] == "7500"
            assert "Chain matches" in page.locator("#chainResult").inner_text()

            page.locator(".use-dimension-scale").click()
            assert "Scale derived from confirmed match: 2685 mm" in page.locator("#calibrationResult").inner_text()
            assert "0.067039" in page.locator("#calibrationResult").inner_text()
            assert page.locator("#calibrationState").inner_text() == "Applied"

            with page.expect_download() as reviewed_dxf_info:
                page.locator("#exportDxf").click()
            reviewed_dxf = reviewed_dxf_info.value
            assert reviewed_dxf.suggested_filename.endswith(".dxf")
            assert len(dxf_submitted["dimensions"]) == 1
            annotation = dxf_submitted["dimensions"][0]
            assert annotation["label"] == "2685 mm"
            assert annotation["value_mm"] == 2685
            assert annotation["axis"] == "x"
            assert annotation["start_px"] == {"x": 110, "y": 52}
            assert annotation["end_px"] == {"x": 290, "y": 52}
            assert annotation["label_px"] == {"x": 200, "y": 35}
            page.wait_for_function("document.querySelector('#dwgStatus').textContent === 'DWG export ready.'")
            assert page.locator("#exportDwg").is_enabled()
            with page.expect_download() as dwg_download_info:
                page.locator("#exportDwg").click()
            assert dwg_download_info.value.suggested_filename.endswith(".dwg")
            assert dwg_submitted["dimensions"] == dxf_submitted["dimensions"]
            assert dwg_submitted["segments"] == dxf_submitted["segments"]

            with page.expect_download() as download_info:
                page.locator("#exportReview").click()
            download = download_info.value
            assert download.suggested_filename == "plan-planline-review.json"
            exported = json.loads(Path(download.path()).read_text())
            assert exported["schema_version"] == "planline-detection-review/v1"
            schema = json.loads(
                (Path(__file__).resolve().parents[2] / "schemas" / "planline-detection-review-v1.schema.json").read_text()
            )
            from jsonschema import Draft202012Validator, FormatChecker
            Draft202012Validator(schema, format_checker=FormatChecker()).validate(exported)
            assert exported["source"]["filename"] == "plan.png"
            assert exported["analysis"]["confidence_threshold"] == 0.4
            assert exported["analysis"]["preprocessing"]["brightness"] == 20
            assert exported["analysis"]["preprocessing"]["contrast"] == 1.25
            assert exported["calibration"]["method"] == "verified_dimension_association"
            assert exported["calibration"]["input_unit"] == "mm"
            assert exported["calibration"]["known_distance_mm"] == 2685
            assert exported["calibration"]["reference_dimension_text"] == "2685 mm"
            assert exported["calibration"]["reference_dimension_id"] == "det-004"
            assert exported["calibration"]["pixels_per_mm"] > 0
            assert exported["calibration"]["status"] == "user_verified_association_reference_not_geometry_validation"
            assert exported["detections"][0]["bbox"]["x1"] == 100
            assert exported["manual_dimension_text_review"][0]["detection_id"] == "det-004"
            assert exported["manual_dimension_text_review"][0]["raw_text"] == "2685 mm"
            assert exported["manual_dimension_text_review"][0]["text_style"] == "handwritten"
            assert exported["manual_dimension_text_review"][0]["verified"] is True
            assert exported["manual_dimension_text_review"][0]["association"]["dimension_line_id"] == "det-002"
            assert exported["manual_dimension_text_review"][0]["association"]["wall_ids"] == ["det-001", "det-003"]
            assert exported["manual_dimension_text_review"][0]["association"]["candidate_lines"][0]["wall_spans"][0]["globally_assigned"] is True
            assert exported["manual_dimension_text_review"][0]["association"]["confirmed"] is True
            assert "preview_data_url" not in exported

            # Hold source encoding open, switch to another drawing, then
            # finish the save. Source bytes and project geometry must remain a
            # single immutable snapshot from the original drawing.
            page.evaluate("""() => {
                const original = window.encodeFileBase64;
                window.__encodingSourceName = null;
                window.__releaseSaveEncoding = null;
                window.encodeFileBase64 = async (file) => {
                    window.__encodingSourceName = file.name;
                    await new Promise(resolve => { window.__releaseSaveEncoding = resolve; });
                    return original(file);
                };
            }""")
            with page.expect_download() as project_download_info:
                page.locator("#saveProject").click()
                page.wait_for_function("window.__encodingSourceName === 'plan.png'")
                page.set_input_files("#fileInput", {
                    "name": "different-plan.png",
                    "mimeType": "image/png",
                    "buffer": make_png(120, 90),
                })
                page.wait_for_function("document.querySelector('#fileName').textContent === 'different-plan.png'")
                page.evaluate("window.__releaseSaveEncoding()")
            project_download = project_download_info.value
            assert project_download.suggested_filename == "plan.planline"
            project_payload = json.loads(Path(project_download.path()).read_text())
            assert project_payload["format"] == "planline-project"
            assert project_payload["format_version"] == 1
            assert project_payload["source"]["filename"] == "plan.png"
            assert project_payload["source"]["size_bytes"] == len(sample_png)
            assert project_payload["analysis_result"]["image"] == {"width": 400, "height": 300}
            assert project_payload["geometry"][0]["id"] == "manual-wall-002"
            assert project_payload["geometry"][0]["start_px"] == {"x": 70, "y": 230}
            assert project_payload["dimension_constraint_graph"]["nodes"] == []
            assert project_payload["dimension_constraint_graph"]["constraints"] == [
                {
                    "id": "drawing-det-004",
                    "start_node": "det-001:x+",
                    "end_node": "det-003:x-",
                    "axis": "x",
                    "direction": "forward",
                    "value_mm": 2685,
                    "verified": True,
                },
                {
                    "id": "missing-span",
                    "start_node": "det-001:x+",
                    "end_node": "det-003:x-",
                    "axis": "x",
                    "direction": "forward",
                    "value_mm": 2685,
                    "verified": False,
                },
            ]
            assert len(project_payload["geometry"]) == 1
            assert len(project_payload["rooms"]) == 1
            assert project_payload["rooms"][0]["id"] == "manual-room-001"
            assert abs(project_payload["rooms"][0]["vertices_px"][0]["x"] - 60) < 1
            assert abs(project_payload["rooms"][0]["vertices_px"][0]["y"] - 45) < 1
            assert project_payload["geometry"][0]["id"] == "manual-wall-002"
            assert project_payload["geometry"][0]["start_px"] == {"x": 70, "y": 230}
            project_schema = json.loads(
                (Path(__file__).resolve().parents[2] / "schemas" / "planline-project-v1.schema.json").read_text()
            )
            from jsonschema import Draft202012Validator
            Draft202012Validator(project_schema).validate(project_payload)

            page.locator("#projectInput").set_input_files({
                "name": "restored.planline",
                "mimeType": "application/vnd.planline.project+json",
                "buffer": json.dumps(project_payload).encode("utf-8"),
            })
            page.wait_for_function(
                "document.querySelector('#resultStatus').textContent === 'DETECTION COMPLETE'"
            )
            assert page.locator(".dimension-text-value").input_value() == "2685 mm"
            assert page.locator(".dimension-text-style").input_value() == "handwritten"
            assert page.locator(".dimension-text-verified-input").is_checked()
            assert page.locator(".dimension-association-verified-input").is_checked()
            assert page.locator(".use-dimension-scale").is_enabled()
            assert page.locator("#calibrationState").inner_text() == "Applied"
            assert page.locator("#fileName").inner_text() == "plan.png"
            assert page.locator("#brightnessControl").input_value() == "20"
            assert page.locator("#contrastControl").input_value() == "1.25"
            assert page.locator("#geometryCount").inner_text() == "1 manual wall"
            assert page.locator("#roomCount").inner_text() == "1 room"
            assert page.locator(".constraint-id").first.input_value() == "drawing-det-004"
            assert page.locator(".constraint-start").first.input_value() == "det-001:x+"
            assert page.locator(".constraint-end").first.input_value() == "det-003:x-"
            assert page.locator(".constraint-verified").first.is_checked()
            assert page.locator(".constraint-id").nth(1).input_value() == "missing-span"
            assert page.locator(".constraint-value").nth(1).input_value() == "2685"
            assert not page.locator(".constraint-verified").nth(1).is_checked()

            page.locator("#fitView").click()
            assert page.locator("#zoomLevel").inner_text() == "100%"
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.locator("#zoomIn").is_visible()
            assert page.locator("#checkChain").is_visible()
            assert page.locator(".dimension-text-value").input_value() == "2685 mm"
            page.locator("#zoomIn").click()
            page.wait_for_function(
                "document.querySelector('#canvasWrap').scrollWidth > " +
                "document.querySelector('#canvasWrap').clientWidth"
            )
            assert page.locator("#canvasWrap").evaluate(
                "element => ['auto', 'scroll'].includes(getComputedStyle(element).overflowX)"
            )
            page.locator("#fitView").click()
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )

            # Duplicate saved review records must not overwrite the first
            # record mapped to a drawing row.
            duplicate_project = json.loads(json.dumps(project_payload))
            duplicate_entry = dict(duplicate_project["review"]["manual_dimension_text_review"][0])
            duplicate_entry["raw_text"] = "4,200 mm"
            duplicate_entry["parsed_value_mm"] = "4200"
            duplicate_project["review"]["manual_dimension_text_review"].append(duplicate_entry)
            page.locator("#projectInput").set_input_files({
                "name": "duplicate-review.planline",
                "mimeType": "application/vnd.planline.project+json",
                "buffer": json.dumps(duplicate_project).encode("utf-8"),
            })
            page.wait_for_function(
                "document.querySelector('#notice b')?.textContent === 'Project opened with review warnings'"
            )
            assert page.locator(".dimension-text-value").input_value() == "2685 mm"
            assert page.locator(".dimension-text-verified-input").is_checked()

            # A cached value from an older parser must not survive when the
            # current interpreter rejects its saved text as ambiguous.
            stale_project = json.loads(json.dumps(project_payload))
            stale_entry = stale_project["review"]["manual_dimension_text_review"][0]
            stale_entry["raw_text"] = "5 6 mm"
            stale_entry["parsed_value_mm"] = "56"
            stale_entry["dimension_type"] = "linear"
            stale_entry["verified"] = True
            stale_project["dimension_constraint_graph"]["constraints"][0]["value_mm"] = 56
            page.locator("#projectInput").set_input_files({
                "name": "stale-dimension.planline",
                "mimeType": "application/vnd.planline.project+json",
                "buffer": json.dumps(stale_project).encode("utf-8"),
            })
            page.wait_for_function(
                "document.querySelector('#notice b')?.textContent === 'Project opened with review warnings'"
            )
            assert page.locator(".dimension-text-value").input_value() == "5 6 mm"
            assert not page.locator(".dimension-text-verified-input").is_checked()
            assert not page.locator(".dimension-association-verified-input").is_checked()
            assert not page.locator(".use-dimension-scale").is_enabled()
            assert page.locator("#calibrationState").inner_text() == "Not set"
            assert page.locator(".constraint-id").count() == 1
            assert page.locator(".constraint-id").first.input_value() == "missing-span"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_pdf_page_selector_submits_selected_page() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.route(
                "**/api/health",
                lambda route: route.fulfill(
                    json={"status": "ok", "detector_weights_present": True}
                ),
            )
            submitted: dict[str, str] = {}

            def analyse(route) -> None:
                submitted["body"] = route.request.post_data or ""
                preview = "data:image/png;base64," + base64.b64encode(make_png()).decode("ascii")
                route.fulfill(
                    json={
                        "source": {"source_type": "pdf", "page_index": 1, "page_count": 3},
                        "image": {"width": 2, "height": 2},
                        "counts": {},
                        "detections": [],
                        "dimension_regions": [],
                        "association_candidates": [],
                        "notes": [],
                        "preview_data_url": preview,
                        "confidence_threshold": 0.25,
                    }
                )

            page.route("**/api/analyze", analyse)
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.locator("#fileInput").set_input_files(
                {
                    "name": "multi-page-plan.pdf",
                    "mimeType": "application/pdf",
                    "buffer": b"%PDF-1.4 test placeholder",
                }
            )
            assert not page.locator("#pdfPageControl").evaluate(
                "(element) => element.classList.contains('hidden')"
            )
            page.locator("#pdfPageNumber").fill("2")
            page.locator("#analyzeButton").click()
            page.wait_for_function(
                "document.querySelector('#resultStatus').textContent === 'DETECTION COMPLETE'"
            )
            assert 'name="page_index"' in submitted["body"]
            assert "1" in submitted["body"]
            assert page.locator("#pdfPageCount").inner_text() == "Page 2 of 3"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dimension_chain_offers_single_missing_value_as_unverified_candidate() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.route(
                "**/api/health",
                lambda route: route.fulfill(json={
                    "status": "ok",
                    "detector_weights_present": True,
                    "ocr_available": False,
                    "dimension_chain_validation_available": True,
                }),
            )
            page.route(
                "**/api/validate-dimension-chain",
                lambda route: route.fulfill(json={
                    "status": "unresolved",
                    "segment_total": None,
                    "overall_value": "10000",
                    "difference": None,
                    "tolerance": "0",
                    "unit": "mm",
                    "unresolved_indices": [2],
                    "overall_unresolved": False,
                    "unverified_indices": [],
                    "overall_verified": True,
                    "candidate_index": 2,
                    "candidate_value": "4500",
                    "candidate_available": True,
                    "candidate_reason": None,
                    "candidate_requires_confirmation": True,
                }),
            )
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            # This test isolates chain validation; expose downstream controls in
            # the same stage the successful analysis workflow sets.
            page.evaluate("document.body.dataset.planlineStage = 'analysed'")
            page.locator("#advancedGeometryTools").evaluate("(element) => { element.open = true; }")
            page.locator("#chainChecker > summary").click()
            page.locator(".segment-value").nth(0).fill("3000")
            page.locator(".segment-verified").nth(0).check()
            page.locator("#addSegment").click()
            page.locator(".segment-value").nth(1).fill("2500")
            page.locator(".segment-verified").nth(1).check()
            page.locator("#addSegment").click()
            page.locator("#overallValue").fill("10000")
            page.locator("#overallVerified").check()
            page.locator("#checkChain").click()
            page.wait_for_selector(".chain-candidate")
            assert "Segment 3: 4500 mm" in page.locator(".chain-candidate").inner_text()
            page.locator(".chain-candidate button").click()
            assert page.locator(".segment-value").nth(2).input_value() == "4500"
            assert not page.locator(".segment-verified").nth(2).is_checked()
            assert "verify this value manually" in page.locator(".chain-candidate button").inner_text().lower()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dashboard_health_indicator_handles_online_and_unavailable_states() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    response_state = {
        "status": 200,
        "payload": {
            "status": "ok",
            "version": "0.12.0",
            "detector_weights_present": True,
            "ocr_available": True,
            "dimension_association_available": True,
            "manual_geometry_available": True,
        },
    }

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()

            def health_response(route) -> None:
                route.fulfill(status=response_state["status"], json=response_state["payload"])

            page.route("**/api/health", health_response)
            page.goto(f"http://127.0.0.1:{server.server_port}/dashboard.html", wait_until="domcontentloaded")
            page.wait_for_function("document.querySelector('#healthTitle')?.textContent === 'Local API is online'")
            assert page.locator("#healthDot").is_visible()
            assert page.locator("#healthLabel").inner_text() == "Local services online"
            assert "detector ready" in page.locator("#healthDetails").inner_text()
            assert page.locator(".health-mark").evaluate("el => getComputedStyle(el).color") == "rgb(109, 154, 110)"

            response_state["payload"]["detector_weights_present"] = False
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("document.querySelector('#healthTitle')?.textContent === 'Local API is online'")
            assert page.locator("#healthLabel").inner_text() == "Detector model missing"
            assert page.locator(".health-mark").evaluate("el => getComputedStyle(el).color") == "rgb(192, 138, 56)"

            response_state["status"] = 503
            response_state["payload"] = {"detail": "Test API unavailable"}
            page.reload(wait_until="domcontentloaded")
            page.wait_for_function("document.querySelector('#healthTitle')?.textContent === 'Local API unavailable'")
            assert page.locator("#healthLabel").inner_text() == "API unavailable"
            assert page.locator("#healthDetails").inner_text().startswith("Local API returned HTTP 503")
            actual_error_color = page.locator(".health-mark").evaluate("el => getComputedStyle(el).color")
            expected_error_color = page.evaluate("""() => {
              const probe = document.createElement("span");
              probe.style.color = getComputedStyle(document.documentElement).getPropertyValue("--red").trim();
              document.body.appendChild(probe);
              const value = getComputedStyle(probe).color;
              probe.remove();
              return value;
            }""")
            assert actual_error_color == expected_error_color
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ocr_studio_ignores_stale_training_asset_and_dataset_responses() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(OCRRaceHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            with page.expect_request(lambda request: "/api/ocr/training-assets?model_variant=mobile" in request.url):
                page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html", wait_until="domcontentloaded")
            page.locator("#modelTraining > summary").click()
            page.locator("#modelVariant").select_option("server")
            page.wait_for_function("document.querySelector('#pretrainedPath')?.value === '/models/server'")

            # The delayed mobile response must not overwrite the newer server selection.
            with page.expect_request(lambda request: request.url.endswith("/api/ocr/datasets/dataset-one")):
                page.wait_for_timeout(1100)
            assert page.locator("#pretrainedPath").input_value() == "/models/server"

            # Select another dataset while the first dataset's detail request is still pending.
            page.locator("#datasetSelect").select_option("dataset-two")
            page.wait_for_function("document.querySelector('#datasetStats strong')?.textContent === '2'")
            page.wait_for_timeout(1100)
            assert page.locator("#datasetSelect").input_value() == "dataset-two"
            assert page.locator("#datasetStats strong").first.inner_text() == "2"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ocr_job_status_polling_never_overlaps_requests() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    OCRPollingHandler.active_polls = 0
    OCRPollingHandler.max_active_polls = 0
    OCRPollingHandler.poll_count = 0
    handler = partial(OCRPollingHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            with page.expect_request(lambda request: request.url.endswith("/api/ocr/jobs/slow-job"), timeout=15000):
                page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html", wait_until="domcontentloaded")
            page.wait_for_timeout(2600)
            assert OCRPollingHandler.poll_count == 1
            assert OCRPollingHandler.max_active_polls == 1
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ocr_dataset_creation_wins_over_older_dataset_list_response() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    OCRDatasetListRaceHandler.dataset_list_calls = 0
    handler = partial(OCRDatasetListRaceHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            with page.expect_request(lambda request: request.url.endswith("/api/ocr/datasets") and request.method == "GET"):
                page.goto(f"http://127.0.0.1:{server.server_port}/ocr.html", wait_until="domcontentloaded")
            # Wait until the first request has entered the server handler before
            # creating a dataset; request dispatch in Chromium precedes handler
            # scheduling, so clicking immediately can reverse server arrival order.
            deadline = time.monotonic() + 3
            while OCRDatasetListRaceHandler.dataset_list_calls < 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert OCRDatasetListRaceHandler.dataset_list_calls == 1
            page.locator("#newDatasetButton").click()
            page.locator("#newDatasetName").fill("New handwritten set")
            page.locator("#createDatasetButton").click()
            page.wait_for_function("document.querySelector('#datasetSelect')?.value === 'dataset-two'")
            page.wait_for_timeout(1100)
            assert page.locator("#datasetSelect").input_value() == "dataset-two"
            assert page.locator("#datasetStats strong").first.inner_text() == "2"
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dimension_driven_wall_draft_exports_and_roundtrips_as_project() -> None:
    from jsonschema import Draft202012Validator, FormatChecker

    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    image_data = make_png(400, 300)
    preview_url = "data:image/png;base64," + base64.b64encode(image_data).decode("ascii")

    detections = [
        {"id":"det-001","class_name":"wall","confidence":0.95,"bbox":{"x1":50,"y1":50,"x2":60,"y2":250,"width":10,"height":200},"centre":{"x":55,"y":150}},
        {"id":"det-002","class_name":"wall","confidence":0.94,"bbox":{"x1":220,"y1":50,"x2":230,"y2":250,"width":10,"height":200},"centre":{"x":225,"y":150}},
        {"id":"det-003","class_name":"dimension_line","confidence":0.92,"bbox":{"x1":40,"y1":60,"x2":240,"y2":64,"width":200,"height":4},"centre":{"x":140,"y":62}},
        {"id":"det-004","class_name":"dimension_value","confidence":0.91,"bbox":{"x1":110,"y1":25,"x2":170,"y2":45,"width":60,"height":20},"centre":{"x":140,"y":35}},
        {"id":"det-005","class_name":"wall","confidence":0.93,"bbox":{"x1":60,"y1":40,"x2":220,"y2":50,"width":160,"height":10},"centre":{"x":140,"y":45}},
        {"id":"det-006","class_name":"wall","confidence":0.92,"bbox":{"x1":60,"y1":230,"x2":220,"y2":240,"width":160,"height":10},"centre":{"x":140,"y":235}},
        {"id":"det-007","class_name":"dimension_line","confidence":0.90,"bbox":{"x1":55,"y1":45,"x2":59,"y2":235,"width":4,"height":190},"centre":{"x":57,"y":140}},
        {"id":"det-008","class_name":"dimension_value","confidence":0.89,"bbox":{"x1":15,"y1":110,"x2":40,"y2":170,"width":25,"height":60},"centre":{"x":27.5,"y":140}},
    ]
    horizontal_association = {
        "dimension_value_id":"det-004","status":"candidate","confirmed":False,
        "candidate_lines":[{
            "dimension_line_id":"det-003","orientation":"horizontal","score":0.93,
            "assignment_score":0.93,"wall_span_status":"candidate",
            "wall_spans":[{
                "wall_ids":["det-001","det-002"],"orientation":"horizontal",
                "method":"between_vertical_walls","span_px":160,"score":0.93,
                "assignment_score":0.93,"globally_assigned":True,
                "globally_assigned_to":"det-004","gap_center_px":140,
                "text_center_offset_px":0,"line_center_offset_px":0,
                "endpoint_residual_px":0,"perpendicular_offset_px":0,
                "intervening_wall_count":0
            }]
        }]
    }
    vertical_association = {
        "dimension_value_id":"det-008","status":"candidate","confirmed":False,
        "candidate_lines":[{
            "dimension_line_id":"det-007","orientation":"vertical","score":0.92,
            "assignment_score":0.92,"wall_span_status":"candidate",
            "wall_spans":[{
                "wall_ids":["det-005","det-006"],"orientation":"vertical",
                "method":"between_horizontal_walls","span_px":180,"score":0.92,
                "assignment_score":0.92,"globally_assigned":True,
                "globally_assigned_to":"det-008","gap_center_px":140,
                "text_center_offset_px":0,"line_center_offset_px":0,
                "endpoint_residual_px":0,"perpendicular_offset_px":0,
                "intervening_wall_count":0
            }]
        }]
    }
    dimension_regions = [
        {"id":"det-004","class_name":"dimension_value","bbox":detections[3]["bbox"],
         "confidence":0.91,"association":horizontal_association,
         "crop_bbox":{"x1":105,"y1":20,"x2":175,"y2":50,"width":70,"height":30},
         "crop_data_url":preview_url},
        {"id":"det-008","class_name":"dimension_value","bbox":detections[7]["bbox"],
         "confidence":0.89,"association":vertical_association,
         "crop_bbox":{"x1":10,"y1":105,"x2":45,"y2":175,"width":35,"height":70},
         "crop_data_url":preview_url}
    ]

    segments = []
    wall_boxes = {
        "det-001": (50,50,60,250,"vertical"),
        "det-002": (220,50,230,250,"vertical"),
        "det-005": (60,40,220,50,"horizontal"),
        "det-006": (60,250,220,260,"horizontal"),
    }
    for wall_id, (x1,y1,x2,y2,orientation) in wall_boxes.items():
        if orientation == "horizontal":
            edges = [({"x":x1,"y":y1},{"x":x2,"y":y1}),({"x":x1,"y":y2},{"x":x2,"y":y2})]
        else:
            edges = [({"x":x1,"y":y1},{"x":x1,"y":y2}),({"x":x2,"y":y1},{"x":x2,"y":y2})]
        for face_index,(start_point,end_point) in enumerate(edges,1):
            segments.append({
                "id":f"reconstructed-wall-{len(segments)+1:04d}",
                "type":"wall_segment","start_px":start_point,"end_px":end_point,
                "source_page_index":0,"created_by_reconstruction":True,
                "source_detection_id":wall_id,"detector_confidence":0.94,
                "wall_orientation":orientation,"wall_face_index":face_index
            })
    # Build four reviewable corner joins that close a rectangular room outline.
    segments[5]["start_px"] = {"x": 61.5, "y": 50}
    junction_candidates = [
        {
            "point_px": {"x": 60.75, "y": 50},
            "source_detection_ids": ["det-001", "det-005"],
            "segment_ids": ["reconstructed-wall-0002", "reconstructed-wall-0006"],
            "endpoints": [
                {"segment_id": "reconstructed-wall-0002", "endpoint": "start_px",
                 "original_point_px": {"x": 60, "y": 50}},
                {"segment_id": "reconstructed-wall-0006", "endpoint": "start_px",
                 "original_point_px": {"x": 61.5, "y": 50}}
            ],
            "endpoint_count": 2, "status": "candidate_requires_review", "review_status": "pending"
        },
        {
            "point_px": {"x": 220, "y": 50},
            "source_detection_ids": ["det-002", "det-005"],
            "segment_ids": ["reconstructed-wall-0003", "reconstructed-wall-0006"],
            "endpoints": [
                {"segment_id": "reconstructed-wall-0003", "endpoint": "start_px",
                 "original_point_px": {"x": 220, "y": 50}},
                {"segment_id": "reconstructed-wall-0006", "endpoint": "end_px",
                 "original_point_px": {"x": 220, "y": 50}}
            ],
            "endpoint_count": 2, "status": "candidate_requires_review", "review_status": "pending"
        },
        {
            "point_px": {"x": 220, "y": 250},
            "source_detection_ids": ["det-002", "det-006"],
            "segment_ids": ["reconstructed-wall-0003", "reconstructed-wall-0007"],
            "endpoints": [
                {"segment_id": "reconstructed-wall-0003", "endpoint": "end_px",
                 "original_point_px": {"x": 220, "y": 250}},
                {"segment_id": "reconstructed-wall-0007", "endpoint": "end_px",
                 "original_point_px": {"x": 220, "y": 250}}
            ],
            "endpoint_count": 2, "status": "candidate_requires_review", "review_status": "pending"
        },
        {
            "point_px": {"x": 60, "y": 250},
            "source_detection_ids": ["det-001", "det-006"],
            "segment_ids": ["reconstructed-wall-0002", "reconstructed-wall-0007"],
            "endpoints": [
                {"segment_id": "reconstructed-wall-0002", "endpoint": "end_px",
                 "original_point_px": {"x": 60, "y": 250}},
                {"segment_id": "reconstructed-wall-0007", "endpoint": "start_px",
                 "original_point_px": {"x": 60, "y": 250}}
            ],
            "endpoint_count": 2, "status": "candidate_requires_review", "review_status": "pending"
        }
    ]
    reconstruction_payload = {
        "status":"draft","geometry_kind":"detected_wall_face_edges",
        "segments":segments,
        "junction_candidates":junction_candidates,
        "junction_tolerance_px":2.0,
        "opening_candidates":[{
            "id":"opening-candidate-001",
            "wall_ids":["det-001","det-002"],
            "axis":"x",
            "start_px":{"x":120,"y":45},
            "end_px":{"x":150,"y":45},
            "gap_bbox":{"x1":120,"y1":40,"x2":150,"y2":50},
            "width_mm":600,
            "status":"candidate_requires_review",
            "review_status":"pending"
        }],
        "scale":{
            "pixels_per_mm_x":0.04,"pixels_per_mm_y":0.06,
            "source":"confirmed_dimension_to_wall_associations"
        },
        "measurements":[
            {"detection_id":"det-004","raw_text":"4000","value_mm":4000,
             "unit":"mm","unit_assumed":True,"dimension_line_id":"det-003","wall_ids":["det-001","det-002"],
             "orientation":"horizontal","axis":"x","span_px":160,
             "pixels_per_mm":0.04,"association_score":0.93},
            {"detection_id":"det-008","raw_text":"3000","value_mm":3000,
             "unit":"mm","unit_assumed":True,"dimension_line_id":"det-007","wall_ids":["det-005","det-006"],
             "orientation":"vertical","axis":"y","span_px":180,
             "pixels_per_mm":0.06,"association_score":0.92}
        ],
        "skipped_dimensions":[],"skipped_walls":[],"wall_regions_used":4,
        "warnings":[
            "This is editable draft wall-face linework, not a verified construction drawing.",
            "Only individually reviewed wall junction pairs and room loops are suggested; doors, windows and diagonal walls are not reconstructed.",
            "Inspect every generated edge against the source scan.",
            "At least one dimension used the explicitly selected drawing-wide default unit because no suffix was written. Confirm the unit declaration in the source drawing."
        ]
    }
    requests: dict[str, object] = {}
    downloads_seen: list[str] = []

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page_errors: list[str] = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))

            def api_handler(route) -> None:
                request=route.request
                path=urlparse(request.url).path
                method=request.method
                if path=="/api/health":
                    route.fulfill(json={
                        "status":"ok","detector_weights_present":True,
                        "ocr_available":False,"dimension_association_available":True,
                        "dimension_chain_validation_available":True,
                        "manual_geometry_available":True,"automatic_geometry_available":False
                    })
                elif path=="/api/ocr/status":
                    route.fulfill(json={
                        "paddle_installed":False,"paddleocr_installed":False,
                        "inference_runtime_ready":False,"training_runtime_ready":False,
                        "paddle_cuda_available":False,"training_note":"OCR runtime not installed."
                    })
                elif path=="/api/ocr/models":
                    route.fulfill(json={"models":[]})
                elif path=="/api/ocr/datasets":
                    route.fulfill(json={"datasets":[]})
                elif path=="/api/analyze":
                    route.fulfill(json={
                        "confidence_threshold":0.25,
                        "preprocessing":{"brightness":0,"contrast":1,"method":"linear_intensity_only"},
                        "image":{"width":400,"height":300},
                        "source":{"source_type":"image","page_count":1,"page_index":0},
                        "counts":{"wall":4,"dimension_line":2,"dimension_value":2},
                        "detections":detections,
                        "dimension_regions":dimension_regions,
                        "preview_data_url":preview_url,"notes":[]
                    })
                elif path=="/api/interpret-dimension":
                    interpretation_request=json.loads(request.post_data or "{}")
                    text_value=interpretation_request.get("text","")
                    unit=interpretation_request.get("default_unit")
                    numeric=float(text_value)
                    unit_factors={"mm":1,"cm":10,"m":1000,"in":25.4,"ft":304.8}
                    value=str(int(numeric*unit_factors[unit]))
                    route.fulfill(json={
                        "raw_text":text_value,"status":"parsed","dimension_type":"linear",
                        "value":text_value,"unit":unit,"unit_assumed":bool(unit),
                        "value_mm":value,"reason":None,"requires_review":True
                    })
                elif path=="/api/reconstruct-wall-draft":
                    requests["reconstruction"]=json.loads(request.post_data or "{}")
                    route.fulfill(json=reconstruction_payload)
                elif path=="/api/solve-dimension-constraints":
                    graph_request=json.loads(request.post_data or "{}")
                    requests["dimension_graph"]=graph_request
                    constraints=graph_request.get("constraints", [])
                    axes={item.get("axis") for item in constraints}
                    is_verified_wall_face_pair=(
                        len(constraints)==2 and axes=={"x","y"} and
                        all(item.get("verified") is True for item in constraints) and
                        all(re.fullmatch(r"det-\d{3}:[xy][+-]", node)
                            for item in constraints
                            for node in (item.get("start_node", ""), item.get("end_node", "")))
                    )
                    if is_verified_wall_face_pair:
                        route.fulfill(json={
                            "status":"consistent",
                            "axes":{
                                "x":{
                                    "status":"consistent",
                                    "coordinates_mm_relative":{
                                        "det-001:x+":"0",
                                        "det-002:x-":"4000"
                                    },
                                    "components":[{
                                        "id":"x-001",
                                        "nodes":["det-001:x+","det-002:x-"]
                                    }],
                                    "underconstrained":False,
                                    "unresolved_constraint_ids":[],
                                    "unverified_constraint_ids":[],
                                    "conflicts":[],
                                    "proposals":[]
                                },
                                "y":{
                                    "status":"consistent",
                                    "coordinates_mm_relative":{
                                        "det-005:y+":"0",
                                        "det-006:y-":"3000"
                                    },
                                    "components":[{
                                        "id":"y-001",
                                        "nodes":["det-005:y+","det-006:y-"]
                                    }],
                                    "underconstrained":False,
                                    "unresolved_constraint_ids":[],
                                    "unverified_constraint_ids":[],
                                    "conflicts":[],
                                    "proposals":[]
                                }
                            },
                            "conflicts":[],
                            "unresolved_constraint_ids":[],
                            "unverified_constraint_ids":[],
                            "underconstrained_axes":[],
                            "proposals":[],
                            "available_proposal_count":0,
                            "tolerance_mm":"0.5",
                            "geometry_modified":False,
                            "all_proposals_require_confirmation":True,
                            "coordinate_reference":"relative",
                            "notes":[]
                        })
                    else:
                        route.fulfill(json={
                            "status":"needs_review",
                            "axes":{
                                "x":{
                                    "status":"needs_review",
                                    "coordinates_mm_relative":{"A":"0","B":"4000","C":"7000"},
                                    "components":[{"id":"x-001","nodes":["A","B","C"]}],
                                    "underconstrained":False,
                                    "unresolved_constraint_ids":["dim-2"],
                                    "unverified_constraint_ids":["dim-2"],
                                    "conflicts":[],
                                    "proposals":[{
                                        "constraint_id":"dim-2","axis":"x","start_node":"B","end_node":"C",
                                        "candidate_value_mm":"3000","available":True,
                                        "requires_confirmation":True,
                                        "reason":"Calculated from verified dimensions."
                                    }]
                                },
                                "y":{
                                    "status":"needs_review",
                                    "coordinates_mm_relative":{},
                                    "components":[
                                        {"id":"y-001","nodes":["A"]},
                                        {"id":"y-002","nodes":["B"]},
                                        {"id":"y-003","nodes":["C"]}
                                    ],
                                    "underconstrained":True,
                                    "unresolved_constraint_ids":[],
                                    "unverified_constraint_ids":[],
                                    "conflicts":[],
                                    "proposals":[]
                                }
                            },
                            "conflicts":[],
                            "unresolved_constraint_ids":["dim-2"],
                            "unverified_constraint_ids":["dim-2"],
                            "underconstrained_axes":["y"],
                            "proposals":[{
                                "constraint_id":"dim-2","axis":"x","start_node":"B","end_node":"C",
                                "candidate_value_mm":"3000","available":True,
                                "requires_confirmation":True,
                                "reason":"Calculated from verified dimensions."
                            }],
                            "available_proposal_count":1,
                            "tolerance_mm":"0.5",
                            "geometry_modified":False,
                            "all_proposals_require_confirmation":True
                        })
                elif path=="/api/dwg-capability":
                    route.fulfill(json={
                        "available":True,
                        "converter":"ODA File Converter",
                        "target_version":"R2018",
                        "message":"DWG export ready."
                    })
                elif path=="/api/export-dwg":
                    requests["dwg"]=json.loads(request.post_data or "{}")
                    route.fulfill(
                        body=b"AC1032\\nFAKE-DWG-CONTENT",
                        headers={"Content-Type":"application/acad",
                                 "Content-Disposition":'attachment; filename="survey.dwg"'}
                    )
                elif path=="/api/export-dxf":
                    requests["dxf"]=json.loads(request.post_data or "{}")
                    route.fulfill(
                        body="0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n",
                        headers={"Content-Type":"application/dxf",
                                 "Content-Disposition":'attachment; filename="survey-measured-wall-draft.dxf"'}
                    )
                else:
                    requests.setdefault("unexpected",[]).append({"method":method,"path":path})
                    route.fulfill(status=404,json={"detail":"Unexpected test API path"})
            page.route("**/api/**",api_handler)
            page.goto(f"http://127.0.0.1:{server.server_port}/",wait_until="domcontentloaded")
            page.set_input_files("#fileInput",{
                "name":"survey.png","mimeType":"image/png","buffer":image_data
            })
            page.locator("#analyzeButton").click()
            page.wait_for_function("document.querySelector('#resultStatus')?.textContent === 'DETECTION COMPLETE'")
            assert page.locator(".dimension-text-item").count()==2

            rows=page.locator(".dimension-text-item")
            page.locator("#drawingDimensionUnit").select_option("mm")
            for index,value in enumerate(("4000","3000")):
                row=rows.nth(index)
                row.locator(".dimension-text-value").fill(value)
                row.locator(".interpret-dimension-button").click()
                page.wait_for_function(
                    "(index) => document.querySelectorAll('.dimension-text-item')[index]?.dataset.parsedValueMm !== undefined",
                    arg=index
                )
                assert row.get_attribute("data-dimension-unit-assumed") == "true"
                row.locator(".dimension-text-verified-input").check()

            # Changing the document-wide default recalculates bare readings,
            # and deliberately invalidates their prior transcription verification.
            page.locator("#drawingDimensionUnit").select_option("cm")
            page.wait_for_function("""() => {
                const rows = [...document.querySelectorAll('.dimension-text-item')];
                return rows.length === 2 &&
                    rows[0].dataset.parsedValueMm === '40000' &&
                    rows[1].dataset.parsedValueMm === '30000';
            }""")
            assert not rows.nth(0).locator(".dimension-text-verified-input").is_checked()
            assert not rows.nth(1).locator(".dimension-text-verified-input").is_checked()
            assert "assumed from drawing setting: cm" in rows.nth(0).locator(".dimension-interpretation").inner_text()

            # Switching back recalculates again but never silently restores verification.
            page.locator("#drawingDimensionUnit").select_option("mm")
            page.wait_for_function("""() => {
                const rows = [...document.querySelectorAll('.dimension-text-item')];
                return rows.length === 2 &&
                    rows[0].dataset.parsedValueMm === '4000' &&
                    rows[1].dataset.parsedValueMm === '3000';
            }""")
            for index in range(2):
                row = rows.nth(index)
                assert not row.locator(".dimension-text-verified-input").is_checked()
                row.locator(".dimension-text-verified-input").check()
                row.locator(".dimension-association-details").locator("summary").click()
                assert row.locator(".dimension-line-select").input_value()
                assert row.locator(".dimension-wall-span-select").input_value()=="0"
                row.locator(".dimension-association-verified-input").check()

            assert page.locator("#reconstructWalls").is_enabled()
            page.locator("#advancedGeometryTools").evaluate("(element) => { element.open = true; }")
            page.locator("#reconstructWalls").click()
            page.wait_for_function(
                "document.querySelector('#reconstructionStatus')?.dataset.state === 'success'"
            )
            assert "8 editable wall-face edges" in page.locator("#reconstructionStatus").inner_text()
            assert requests["reconstruction"]["dimensions"][0]["text_verified"] is True
            assert requests["reconstruction"]["dimensions"][0]["association_confirmed"] is True
            assert requests["reconstruction"]["dimensions"][0]["wall_ids"]==["det-001","det-002"]
            assert requests["reconstruction"]["dimensions"][1]["wall_ids"]==["det-005","det-006"]
            assert requests["reconstruction"]["default_unit"] == "mm"
            assert requests["reconstruction"]["dimensions"][0]["raw_text"] == "4000"
            assert requests["reconstruction"]["dimensions"][1]["raw_text"] == "3000"
            assert page.locator("#geometryCount").inner_text().endswith("8 detected draft")
            assert page.locator("#undoWall").is_disabled()

            # Save the unadjusted draft as a baseline, then solve a fully
            # verified X/Y wall-face network and apply it to the detected edges.
            with page.expect_download() as baseline_download_info:
                page.locator("#saveProject").click()
            baseline_download = baseline_download_info.value
            baseline_project = json.loads(Path(baseline_download.path()).read_text())
            page.locator("#dimensionNetworkDetails > summary").click()
            graph_rows = page.locator(".dimension-constraint-row")
            graph_rows.nth(0).locator(".constraint-id").fill("x-span")
            graph_rows.nth(0).locator(".constraint-start").fill("det-001:x+")
            graph_rows.nth(0).locator(".constraint-end").fill("det-002:x-")
            graph_rows.nth(0).locator(".constraint-axis").select_option("x")
            graph_rows.nth(0).locator(".constraint-value").fill("4000")
            graph_rows.nth(0).locator(".constraint-verified").check()
            page.locator("#addDimensionConstraint").click()
            graph_rows = page.locator(".dimension-constraint-row")
            graph_rows.nth(1).locator(".constraint-id").fill("y-span")
            graph_rows.nth(1).locator(".constraint-start").fill("det-005:y+")
            graph_rows.nth(1).locator(".constraint-end").fill("det-006:y-")
            graph_rows.nth(1).locator(".constraint-axis").select_option("y")
            graph_rows.nth(1).locator(".constraint-value").fill("3000")
            graph_rows.nth(1).locator(".constraint-verified").check()
            page.locator("#solveDimensionNetwork").click()
            page.wait_for_selector('#dimensionNetworkResult[data-status="consistent"]')
            apply_dimension_network = page.locator("#applyDimensionNetwork")
            assert apply_dimension_network.is_enabled()
            assert "Ready to translate 4 referenced wall region(s)" in page.locator("#dimensionNetworkGeometryStatus").inner_text()
            # A changed graph must invalidate the previously solved placement until solved again.
            page.locator("#dimensionGraphTolerance").fill("0.6")
            assert apply_dimension_network.is_disabled()
            assert "changed since it was solved" in page.locator("#dimensionNetworkGeometryStatus").inner_text()
            page.locator("#dimensionGraphTolerance").fill("0.5")
            assert apply_dimension_network.is_enabled()

            # A graph can be internally consistent and still contradict a
            # confirmed drawing dimension used to establish the pixel scale.
            graph_rows.nth(0).locator(".constraint-value").fill("4500")
            page.locator("#solveDimensionNetwork").click()
            page.wait_for_selector('#dimensionNetworkResult[data-status="consistent"]')
            assert apply_dimension_network.is_disabled()
            assert "conflicts with confirmed drawing dimension det-004" in page.locator("#dimensionNetworkGeometryStatus").inner_text()
            graph_rows.nth(0).locator(".constraint-value").fill("4000")
            page.locator("#solveDimensionNetwork").click()
            page.wait_for_function("document.querySelector('#applyDimensionNetwork')?.disabled === false")

            apply_dimension_network.click()
            assert page.locator("#undoDimensionNetwork").is_visible()
            assert "Dimension network applied" in page.locator("#notice").inner_text()
            assert page.locator("#junctionCandidateList article").count() == 0
            assert page.locator("#openingCandidateList article").count() == 0

            with page.expect_download() as adjusted_download_info:
                page.locator("#saveProject").click()
            adjusted_project = json.loads(Path(adjusted_download_info.value.path()).read_text())
            project_schema = json.loads(
                (Path(__file__).resolve().parents[2] / "schemas" / "planline-project-v1.schema.json").read_text()
            )
            Draft202012Validator(project_schema, format_checker=FormatChecker()).validate(adjusted_project)
            adjustment_snapshot = adjusted_project["dimension_network_adjustment"]
            assert adjustment_snapshot is not None
            assert len(adjustment_snapshot["geometry_before"]) == 8
            assert len(adjustment_snapshot["previous_junction_candidates"]) == 4
            assert len(adjustment_snapshot["previous_opening_candidates"]) == 1
            assert adjustment_snapshot["applied_signature"]

            def wall_face_coordinates(project, detection_id, axis):
                return sorted({
                    round(float(segment[key][axis]), 3)
                    for segment in project["geometry"]
                    if segment.get("source_detection_id") == detection_id
                    for key in ("start_px", "end_px")
                })

            assert wall_face_coordinates(baseline_project, "det-002", "x") == [220.0, 230.0]
            assert wall_face_coordinates(adjusted_project, "det-002", "x") == [220.0, 230.0]
            assert wall_face_coordinates(baseline_project, "det-006", "y") == [250.0, 260.0]
            assert wall_face_coordinates(adjusted_project, "det-006", "y") == [230.0, 240.0]
            assert adjusted_project["reconstruction"]["junction_candidates"] == []
            assert adjusted_project["reconstruction"]["opening_candidates"] == []
            assert any("reviewer applied a fully verified" in warning
                       for warning in adjusted_project["reconstruction"]["warnings"])

            # Reject a modified undo signature rather than allowing a stale
            # snapshot to overwrite the current wall geometry.
            tampered_project = json.loads(json.dumps(adjusted_project))
            tampered_project["dimension_network_adjustment"]["applied_signature"] = "tampered"
            page.locator("#projectInput").set_input_files({
                "name": "tampered.planline",
                "mimeType": "application/vnd.planline.project+json",
                "buffer": json.dumps(tampered_project).encode("utf-8")
            })
            page.wait_for_function("document.querySelector('#notice b')?.textContent === 'Could not open project'")
            assert "invalid dimension-network adjustment snapshot" in page.locator("#notice span").inner_text()

            # Reopen the valid adjusted project and verify that its saved undo
            # snapshot restores the prior wall faces and review candidates.
            page.locator("#projectInput").set_input_files({
                "name": "adjusted.planline",
                "mimeType": "application/vnd.planline.project+json",
                "buffer": json.dumps(adjusted_project).encode("utf-8")
            })
            page.wait_for_function("document.querySelector('#notice b')?.textContent === 'Project opened'")
            assert page.locator("#undoDimensionNetwork").is_visible()
            assert page.locator("#undoDimensionNetwork").is_enabled()
            assert wall_face_coordinates(adjusted_project, "det-006", "y") == [230.0, 240.0]
            page.locator("#undoDimensionNetwork").click()
            with page.expect_download() as undone_download_info:
                page.locator("#saveProject").click()
            undone_project = json.loads(Path(undone_download_info.value.path()).read_text())
            assert undone_project["geometry"] == baseline_project["geometry"]
            assert undone_project["dimension_network_adjustment"] is None
            assert len(undone_project["reconstruction"]["junction_candidates"]) == 4
            assert len(undone_project["reconstruction"]["opening_candidates"]) == 1
            assert page.locator("#junctionCandidateList article").count() == 4
            junction_buttons = page.locator("#junctionCandidateList button")
            assert junction_buttons.count() == 4
            junction_button = junction_buttons.nth(0)
            assert junction_button.inner_text() == "Join endpoints"
            junction_button.click()
            assert junction_button.inner_text() == "Undo join"
            junction_button.click()
            assert junction_button.inner_text() == "Join endpoints"
            junction_button.click()
            assert junction_button.inner_text() == "Undo join"
            for index in range(1, 4):
                junction_buttons.nth(index).click()
                assert junction_buttons.nth(index).inner_text() == "Undo join"
            room_candidate_button = page.locator("#roomLoopCandidateList button").first
            assert room_candidate_button.inner_text() == "Add room outline"
            room_candidate_button.click()
            assert page.locator("#roomCount").inner_text() == "1 room"
            opening_select = page.locator("#openingCandidateList .opening-type-select").first
            opening_select.select_option("door")
            page.locator("#openingCandidateList button").first.click()
            assert page.locator("#openingReviewSummary").inner_text() == "1 added · 0 to review"

            # Exercise the shared dimension graph using reviewer-named points.
            if not page.locator("#dimensionNetworkDetails").evaluate("(element) => element.open"):
                page.locator("#dimensionNetworkDetails > summary").click()
            page.locator("#dimensionGraphNodes").fill("A, B, C")
            graph_rows = page.locator(".dimension-constraint-row")
            graph_rows.nth(0).locator(".constraint-id").fill("dim-1")
            graph_rows.nth(0).locator(".constraint-start").fill("A")
            graph_rows.nth(0).locator(".constraint-end").fill("B")
            graph_rows.nth(0).locator(".constraint-value").fill("4000")
            graph_rows.nth(0).locator(".constraint-verified").check()
            page.locator("#addDimensionConstraint").click()
            graph_rows = page.locator(".dimension-constraint-row")
            graph_rows.nth(1).locator(".constraint-id").fill("dim-2")
            graph_rows.nth(1).locator(".constraint-start").fill("B")
            graph_rows.nth(1).locator(".constraint-end").fill("C")
            graph_rows.nth(1).locator(".constraint-axis").select_option("x")
            graph_rows.nth(1).locator(".constraint-value").fill("")
            graph_rows.nth(1).locator(".constraint-verified").uncheck()
            page.locator("#addDimensionConstraint").click()
            graph_rows = page.locator(".dimension-constraint-row")
            graph_rows.nth(2).locator(".constraint-id").fill("dim-3")
            graph_rows.nth(2).locator(".constraint-start").fill("A")
            graph_rows.nth(2).locator(".constraint-end").fill("C")
            graph_rows.nth(2).locator(".constraint-value").fill("7000")
            graph_rows.nth(2).locator(".constraint-verified").check()
            page.locator("#solveDimensionNetwork").click()
            page.wait_for_selector("#dimensionNetworkResult[data-status='needs_review']")
            assert "B → C = 3000 mm" in page.locator("#dimensionNetworkResult").inner_text()
            assert requests["dimension_graph"]["nodes"] == ["A", "B", "C"]
            assert requests["dimension_graph"]["tolerance_mm"] == 0.5
            assert requests["dimension_graph"]["constraints"][1]["value_mm"] is None
            assert requests["dimension_graph"]["constraints"][1]["verified"] is False
            assert requests["dimension_graph"]["constraints"][0]["value_mm"] == 4000

            with page.expect_download() as dxf_download_info:
                page.locator("#exportDxf").click()
            dxf_download=dxf_download_info.value
            assert dxf_download.suggested_filename=="survey-measured-wall-draft.dxf"
            assert requests["dxf"]["pixels_per_mm_x"]==0.04
            assert requests["dxf"]["pixels_per_mm_y"]==0.06
            assert requests["dxf"]["pixels_per_mm"] is None
            assert [item["label"] for item in requests["dxf"]["dimensions"]] == ["4000", "3000"]
            assert [item["unit_assumed"] for item in requests["dxf"]["dimensions"]] == [True, True]
            assert [item["assumed_unit"] for item in requests["dxf"]["dimensions"]] == ["mm", "mm"]
            assert len(requests["dxf"]["segments"])==8
            assert all(item["source_detection_id"] for item in requests["dxf"]["segments"])
            joined_edges = {item["id"]: item for item in requests["dxf"]["segments"]}
            assert joined_edges["reconstructed-wall-0002"]["start_px"] == {"x": 60.75, "y": 50}
            assert joined_edges["reconstructed-wall-0006"]["start_px"] == {"x": 60.75, "y": 50}
            assert len(requests["dxf"]["openings"]) == 1
            assert requests["dxf"]["openings"][0]["opening_type"] == "door"
            assert requests["dxf"]["openings"][0]["source_detection_ids"] == ["det-001", "det-002"]
            with page.expect_download() as dwg_download_info:
                page.locator("#exportDwg").click()
            assert dwg_download_info.value.suggested_filename == "survey.dwg"
            assert requests["dwg"]["segments"] == requests["dxf"]["segments"]
            assert requests["dwg"]["dimensions"] == requests["dxf"]["dimensions"]

            with page.expect_download() as review_download_info:
                page.locator("#exportReview").click()
            review_download=review_download_info.value
            review_payload=json.loads(Path(review_download.path()).read_text())
            from jsonschema import Draft202012Validator,FormatChecker
            review_schema=json.loads((Path(__file__).resolve().parents[2]/"schemas"/"planline-detection-review-v1.schema.json").read_text())
            Draft202012Validator(review_schema,format_checker=FormatChecker()).validate(review_payload)
            assert review_payload["analysis"]["status"]=="dimension_constrained_wall_edge_draft"
            assert review_payload["analysis"]["default_dimension_unit"] == "mm"
            assert [item["unit_assumed"] for item in review_payload["manual_dimension_text_review"]] == [True, True]
            assert len(review_payload["dimension_driven_wall_draft"])==8
            assert review_payload["reconstruction"]["scale"]["pixels_per_mm_y"]==0.06
            assert review_payload["manual_openings"][0]["opening_type"] == "door"

            with page.expect_download() as project_download_info:
                page.locator("#saveProject").click()
            project_download=project_download_info.value
            assert project_download.suggested_filename=="survey.planline"
            project_payload=json.loads(Path(project_download.path()).read_text())
            project_schema=json.loads((Path(__file__).resolve().parents[2]/"schemas"/"planline-project-v1.schema.json").read_text())
            project_validator = Draft202012Validator(project_schema,format_checker=FormatChecker())
            project_errors = list(project_validator.iter_errors(project_payload))
            def error_tree(error):
                return {
                    "path": list(error.absolute_path),
                    "message": error.message,
                    "context": [error_tree(child) for child in error.context],
                }
            assert not project_errors, json.dumps([error_tree(error) for error in project_errors], indent=2)
            assert len(project_payload["geometry"])==8
            assert project_payload["reconstruction"]["scale"]["pixels_per_mm_x"]==0.04
            assert project_payload["review"]["analysis"]["default_dimension_unit"] == "mm"
            assert all(item["unit_assumed"] for item in project_payload["review"]["manual_dimension_text_review"])
            assert all(item["review_status"] == "joined" for item in project_payload["reconstruction"]["junction_candidates"])
            assert project_payload["reconstruction"]["opening_candidates"][0]["review_status"] == "added"
            assert len(project_payload["rooms"]) == 1
            assert len(project_payload["rooms"][0]["vertices_px"]) == 4
            assert project_payload["openings"][0]["opening_type"] == "door"
            assert project_payload["dimension_constraint_graph"]["nodes"] == ["A", "B", "C"]
            assert len(project_payload["dimension_constraint_graph"]["constraints"]) == 3
            assert project_payload["dimension_constraint_graph"]["constraints"][1]["value_mm"] is None

            # Deleting one generated face must remove its now-invalid junction
                        # suggestions, restore the surviving half of any joined junction,
                        # and keep the saved reconstruction metadata in sync.
                        page.locator("#projectInput").set_input_files({
                            "name": "delete-generated-edge.planline",
                            "mimeType": "application/vnd.planline.project+json",
                            "buffer": json.dumps(project_payload).encode("utf-8")
                        })
                        page.wait_for_function("document.querySelector('#notice b')?.textContent === 'Project opened'")
                        page.locator("#selectWallTool").click()
                        page.locator("#previewImage").click(position={"x":60,"y":150})
                        assert page.locator("#deleteWall").is_enabled()
                        page.locator("#deleteWall").click()
                        assert page.locator("#geometryCount").inner_text() == "7 detected draft · 1 opening marker"
                        assert page.locator("#junctionCandidateList article").count() == 2
                        assert page.locator("#junctionReviewSummary").inner_text() == "2 joined · 0 to review"
                        with page.expect_download() as pruned_download_info:
                            page.locator("#saveProject").click()
                        pruned_project = json.loads(Path(pruned_download_info.value.path()).read_text())
                        live_ids = {item["id"] for item in pruned_project["geometry"]}
                        reconstruction_ids = {item["id"] for item in pruned_project["reconstruction"]["segments"]}
                        assert "reconstructed-wall-0002" not in live_ids
                        assert reconstruction_ids == live_ids
                        assert len(pruned_project["reconstruction"]["junction_candidates"]) == 2
                        assert all(
                            reference["segment_id"] in live_ids
                            for candidate in pruned_project["reconstruction"]["junction_candidates"]
                            for reference in candidate["endpoints"]
                        )
                        restored_partner = next(
                            item for item in pruned_project["geometry"]
                            if item["id"] == "reconstructed-wall-0006"
                        )
                        assert restored_partner["start_px"] == {"x": 61.5, "y": 50}

            page.locator("#projectInput").set_input_files({
                "name":"survey.planline",
                "mimeType":"application/vnd.planline.project+json",
                "buffer":json.dumps(project_payload).encode("utf-8")
            })
            page.wait_for_function("document.querySelector('#resultStatus')?.textContent === 'DETECTION COMPLETE'")
            page.wait_for_function(
                "() => document.querySelector('#reconstructionStatus')?.textContent.startsWith('Restored 8 generated wall-face edges') || !document.querySelector('#notice')?.classList.contains('hidden')"
            )
            assert page.locator("#reconstructionStatus").inner_text().startswith("Restored 8 generated wall-face edges"), page.locator("#notice span").inner_text()
            assert page.locator("#geometryCount").inner_text() == "8 detected draft · 1 opening marker"
            assert page.locator("#drawingDimensionUnit").input_value() == "mm"
            assert all(rows.nth(index).get_attribute("data-dimension-unit-assumed") == "true" for index in range(2))
            assert "Restored 8 generated wall-face edges" in page.locator("#reconstructionStatus").inner_text()
            assert page.locator("#calibrationState").inner_text()=="X/Y scales"
            restored_junction_button = page.locator("#junctionCandidateList button").first
            assert restored_junction_button.inner_text() == "Undo join"
            assert page.locator("#roomCount").inner_text() == "1 room"
            assert page.locator("#openingReviewSummary").inner_text() == "1 added · 0 to review"
            assert page.locator("#openingCandidateList button").first.inner_text() == "Remove marker"
            assert page.locator("#dimensionGraphNodes").input_value() == "A, B, C"
            assert page.locator(".dimension-constraint-row").count() == 3
            assert page.locator(".dimension-constraint-row").nth(1).locator(".constraint-start").input_value() == "B"
            assert page.locator(".dimension-constraint-row").nth(1).locator(".constraint-value").input_value() == ""
            assert not page.locator(".dimension-constraint-row").nth(1).locator(".constraint-verified").is_checked()
            page.locator("#openingCandidateList button").first.click()
            assert page.locator("#openingCandidateList button").first.inner_text() == "Add marker"
            page.locator("#openingCandidateList .opening-type-select").first.select_option("window")
            page.locator("#openingCandidateList button").first.click()
            assert page.locator("#openingReviewSummary").inner_text() == "1 added · 0 to review"
            restored_junction_button.click()
            assert restored_junction_button.inner_text() == "Join endpoints"

            # Verified dimensions remain exportable even after all editable
            # wall, room and opening geometry has been cleared.
            page.locator("#openingCandidateList button").first.click()
            page.locator("#clearWalls").click()
            page.locator("#clearRooms").click()
            assert page.locator("#exportGeometry").is_disabled()
            assert page.locator("#exportDxf").is_enabled()
            page.locator("#dimensionTextReview").evaluate("(element) => { element.open = true; }")
            page.locator(".dimension-association-details").first.evaluate("(element) => { element.open = true; }")
            page.locator(".dimension-association-verified-input").first.uncheck()
            assert page.locator("#exportDxf").is_disabled()
            page.locator(".dimension-association-verified-input").first.check()
            page.locator(".dimension-text-verified-input").first.uncheck()
            assert page.locator("#exportDxf").is_disabled()
            page.locator(".dimension-text-verified-input").first.check()
            assert page.locator("#exportDxf").is_enabled()
            with page.expect_download() as dimensions_only_info:
                page.locator("#exportDxf").click()
            assert dimensions_only_info.value.suggested_filename.endswith(".dxf")
            assert requests["dxf"]["segments"] == []
            assert requests["dxf"]["rooms"] == []
            assert requests["dxf"]["openings"] == []
            assert len(requests["dxf"]["dimensions"]) == 2

            # A diagonal manual wall must use both independent axis scales:
            # sqrt((30 / 0.04)^2 + (40 / 0.06)^2) = 1003.47 mm.
            page.locator("#drawWallTool").click()
            # Keep the diagonal test wall outside the newly added room polygon
            # so selection unambiguously targets the wall rather than the room.
            page.locator("#previewImage").click(position={"x":300,"y":100})
            page.locator("#previewImage").click(position={"x":330,"y":140})
            page.locator("#selectWallTool").click()
            page.locator("#previewImage").click(position={"x":315,"y":120})
            assert 1.0 <= float(page.locator("#wallLength").inner_text().split(" m", 1)[0]) <= 1.01
            assert "axis-corrected" in page.locator("#wallLength").inner_text()

            assert page_errors==[]
            assert not requests.get("unexpected")

            # Moving an endpoint after joining it must demote the candidate,
                        # update its undo baseline, and keep the project reopenable.
                        no_room_project = json.loads(json.dumps(project_payload))
                        no_room_project["rooms"] = []
                        no_room_project["room_next_id"] = 1
                        page.locator("#projectInput").set_input_files({
                            "name": "edited-joined-endpoint.planline",
                            "mimeType": "application/vnd.planline.project+json",
                            "buffer": json.dumps(no_room_project).encode("utf-8")
                        })
                        page.wait_for_function("document.querySelector('#notice b')?.textContent === 'Project opened'")
                        page.locator("#selectWallTool").click()
                        page.locator("#previewImage").click(position={"x":60,"y":150})
                        image_box = page.locator("#previewImage").bounding_box()
                        assert image_box is not None
                        page.mouse.move(image_box["x"] + 60.75, image_box["y"] + 50)
                        page.mouse.down()
                        page.mouse.move(image_box["x"] + 70, image_box["y"] + 60, steps=4)
                        page.mouse.up()
                        assert page.locator("#junctionCandidateList button").first.inner_text() == "Join endpoints"
                        with page.expect_download() as edited_join_download_info:
                            page.locator("#saveProject").click()
                        edited_join_project = json.loads(Path(edited_join_download_info.value.path()).read_text())
                        edited_wall = next(
                            item for item in edited_join_project["geometry"]
                            if item["id"] == "reconstructed-wall-0002"
                        )
                        assert edited_wall["start_px"] == {"x": 70, "y": 60}
                        edited_candidate = edited_join_project["reconstruction"]["junction_candidates"][0]
                        assert edited_candidate["review_status"] == "pending"
                        assert edited_candidate["endpoints"][0]["original_point_px"] == {"x": 70, "y": 60}
            
                        # Reopen the pristine joined project and delete one generated edge.
                        # Candidates that refer to the deleted edge are removed, while an
                        # untouched partner endpoint is restored to its pre-join location.
                        page.locator("#projectInput").set_input_files({
                            "name": "delete-generated-edge.planline",
                            "mimeType": "application/vnd.planline.project+json",
                            "buffer": json.dumps(no_room_project).encode("utf-8")
                        })
                        page.wait_for_function("document.querySelector('#notice b')?.textContent === 'Project opened'")
                        page.locator("#selectWallTool").click()
                        page.locator("#previewImage").click(position={"x":60,"y":150})
                        assert page.locator("#deleteWall").is_enabled()
                        page.locator("#deleteWall").click()
                        assert page.locator("#geometryCount").inner_text() == "7 detected draft · 1 opening marker"
                        assert page.locator("#junctionCandidateList article").count() == 2
                        assert page.locator("#junctionReviewSummary").inner_text() == "2 joined · 0 to review"
                        with page.expect_download() as pruned_download_info:
                            page.locator("#saveProject").click()
                        pruned_project = json.loads(Path(pruned_download_info.value.path()).read_text())
                        live_ids = {item["id"] for item in pruned_project["geometry"]}
                        reconstruction_ids = {item["id"] for item in pruned_project["reconstruction"]["segments"]}
                        assert "reconstructed-wall-0002" not in live_ids
                        assert reconstruction_ids == live_ids
                        assert len(pruned_project["reconstruction"]["junction_candidates"]) == 2
                        assert all(
                            reference["segment_id"] in live_ids
                            for candidate in pruned_project["reconstruction"]["junction_candidates"]
                            for reference in candidate["endpoints"]
                        )
                        restored_partner = next(
                            item for item in pruned_project["geometry"]
                            if item["id"] == "reconstructed-wall-0006"
                        )
                        assert restored_partner["start_px"] == {"x": 61.5, "y": 50}
            assert page_errors == []
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_dimension_interpretation_discards_stale_response() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.add_init_script("""
                window.__pendingInterpretations = [];
                const nativeFetch = window.fetch.bind(window);
                window.fetch = (resource, options = {}) => {
                    const rawUrl = typeof resource === "string" ? resource : resource.url;
                    const pathname = new URL(rawUrl, window.location.href).pathname;
                    if (pathname === "/api/interpret-dimension") {
                        const request = JSON.parse(options.body || "{}");
                        return new Promise((resolve) => {
                            window.__pendingInterpretations.push({
                                text: request.text,
                                resolve: (payload) => resolve(new Response(JSON.stringify(payload), {
                                    status: 200,
                                    headers: { "Content-Type": "application/json" }
                                }))
                            });
                        });
                    }
                    return nativeFetch(resource, options);
                };
            """)
            page.route("**/api/health", lambda route: route.fulfill(json={
                "status": "ok",
                "detector_weights_present": True,
                "ocr_available": False,
                "dimension_association_available": True,
            }))
            page.route("**/api/ocr/status", lambda route: route.fulfill(json={
                "paddle_installed": False,
                "paddleocr_installed": False,
                "inference_runtime_ready": False,
                "training_runtime_ready": False,
                "paddle_cuda_available": False,
            }))
            page.route("**/api/ocr/models", lambda route: route.fulfill(json={"models": []}))
            page.route("**/api/ocr/datasets", lambda route: route.fulfill(json={"datasets": []}))
            page.route("**/api/dwg-capability", lambda route: route.fulfill(json={
                "available": False,
                "message": "DXF export remains available.",
            }))

            sample_png = make_png(400, 300)
            preview_data_url = "data:image/png;base64," + base64.b64encode(sample_png).decode("ascii")
            bbox = {
                "x1": 120, "y1": 80, "x2": 200, "y2": 112,
                "width": 80, "height": 32,
            }
            page.route("**/api/analyze", lambda route: route.fulfill(json={
                "filename": "plan.png",
                "source": {"source_type": "image", "page_count": 1, "page_index": 0},
                "image": {"width": 400, "height": 300},
                "preprocessing": {"brightness": 0, "contrast": 1, "method": "linear_intensity_only"},
                "counts": {"dimension_value": 1},
                "confidence_threshold": 0.25,
                "detections": [{
                    "id": "det-001", "class_name": "dimension_value",
                    "confidence": 0.94, "bbox": bbox,
                    "centre": {"x": 160, "y": 96},
                }],
                "dimension_regions": [{
                    "id": "det-001", "class_name": "dimension_value",
                    "confidence": 0.94, "bbox": bbox,
                    "association": {
                        "dimension_value_id": "det-001",
                        "status": "unmatched",
                        "candidate_lines": [],
                        "confirmed": False,
                    },
                    "crop_bbox": {
                        "x1": 115, "y1": 75, "x2": 205, "y2": 117,
                        "width": 90, "height": 42,
                    },
                    "crop_data_url": preview_data_url,
                }],
                "preview_data_url": preview_data_url,
                "notes": [],
            }))
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
            page.set_input_files("#fileInput", {
                "name": "plan.png",
                "mimeType": "image/png",
                "buffer": sample_png,
            })
            page.locator("#analyzeButton").click()
            page.wait_for_function(
                "document.querySelector('#resultStatus')?.textContent === 'DETECTION COMPLETE'"
            )

            row = page.locator(".dimension-text-item").first
            transcription = row.locator(".dimension-text-value")
            interpret = row.locator(".interpret-dimension-button")
            output = row.locator(".dimension-interpretation")

            transcription.fill("4,200 mm")
            interpret.click()
            page.wait_for_function("window.__pendingInterpretations.length === 1")
            assert page.evaluate("window.__pendingInterpretations[0].text") == "4,200 mm"

            # Editing the text invalidates the unresolved interpretation request.
            transcription.fill("5,000 mm")
            assert interpret.is_enabled()
            assert interpret.inner_text() == "Interpret dimension"
            page.evaluate("""() => window.__pendingInterpretations.shift().resolve({
                "raw_text": "4,200 mm",
                "status": "parsed",
                "dimension_type": "linear",
                "value": "4200",
                "unit": "mm",
                "value_mm": "4200",
                "reason": null,
                "requires_review": true
            })""")
            page.wait_for_timeout(50)
            assert row.get_attribute("data-parsed-value-mm") is None
            assert row.get_attribute("data-dimension-type") is None
            assert "Interpretation:" not in output.inner_text()

            # The latest transcription can still be interpreted normally.
            interpret.click()
            page.wait_for_function("window.__pendingInterpretations.length === 1")
            assert page.evaluate("window.__pendingInterpretations[0].text") == "5,000 mm"
            page.evaluate("""() => window.__pendingInterpretations.shift().resolve({
                "raw_text": "5,000 mm",
                "status": "parsed",
                "dimension_type": "linear",
                "value": "5000",
                "unit": "mm",
                "value_mm": "5000",
                "reason": null,
                "requires_review": true
            })""")
            page.wait_for_function(
                "document.querySelector('.dimension-text-item')?.dataset.parsedValueMm === '5000'"
            )
            assert "Interpretation: 5000 mm" in output.inner_text()
            assert not row.locator(".dimension-text-verified-input").is_checked()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ocr_result_is_discarded_after_loading_another_drawing() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.add_init_script("""
                window.__pendingOcr = [];
                const nativeFetch = window.fetch.bind(window);
                window.fetch = (resource, options = {}) => {
                    const rawUrl = typeof resource === "string" ? resource : resource.url;
                    const pathname = new URL(rawUrl, window.location.href).pathname;
                    if (pathname === "/api/ocr/recognize-review") {
                        return new Promise((resolve) => {
                            window.__pendingOcr.push({
                                resolve: (payload) => resolve(new Response(JSON.stringify(payload), {
                                    status: 200,
                                    headers: { "Content-Type": "application/json" }
                                }))
                            });
                        });
                    }
                    return nativeFetch(resource, options);
                };
            """)
            page.route("**/api/health", lambda route: route.fulfill(json={
                "status": "ok",
                "detector_weights_present": True,
                "ocr_available": True,
                "dimension_association_available": True,
            }))
            page.route("**/api/ocr/status", lambda route: route.fulfill(json={
                "paddle_installed": True,
                "paddleocr_installed": True,
                "inference_runtime_ready": True,
                "training_runtime_ready": True,
                "paddle_cuda_available": False,
            }))
            page.route("**/api/ocr/models", lambda route: route.fulfill(json={"models": [{
                "model_id": "base:PP-OCRv5_mobile_rec",
                "label": "PP-OCRv5 mobile",
                "kind": "base",
            }]}))
            page.route("**/api/ocr/datasets", lambda route: route.fulfill(json={"datasets": []}))
            page.route("**/api/dwg-capability", lambda route: route.fulfill(json={
                "available": False,
                "message": "DXF export remains available.",
            }))
            page.route("**/api/interpret-dimension", lambda route: route.fulfill(json={
                "raw_text": "2222 mm",
                "status": "parsed",
                "dimension_type": "linear",
                "value": "2222",
                "unit": "mm",
                "value_mm": "2222",
                "reason": None,
                "requires_review": True,
            }))

            sample_png = make_png(400, 300)
            preview_data_url = "data:image/png;base64," + base64.b64encode(sample_png).decode("ascii")
            bbox = {
                "x1": 120, "y1": 80, "x2": 200, "y2": 112,
                "width": 80, "height": 32,
            }
            analysis_payload = {
                "filename": "plan.png",
                "source": {"source_type": "image", "page_count": 1, "page_index": 0},
                "image": {"width": 400, "height": 300},
                "preprocessing": {"brightness": 0, "contrast": 1, "method": "linear_intensity_only"},
                "counts": {"dimension_value": 1},
                "confidence_threshold": 0.25,
                "detections": [{
                    "id": "det-001", "class_name": "dimension_value",
                    "confidence": 0.94, "bbox": bbox,
                    "centre": {"x": 160, "y": 96},
                }],
                "dimension_regions": [{
                    "id": "det-001", "class_name": "dimension_value",
                    "confidence": 0.94, "bbox": bbox,
                    "association": {
                        "dimension_value_id": "det-001",
                        "status": "unmatched",
                        "candidate_lines": [],
                        "confirmed": False,
                    },
                    "crop_bbox": {
                        "x1": 115, "y1": 75, "x2": 205, "y2": 117,
                        "width": 90, "height": 42,
                    },
                    "crop_data_url": preview_data_url,
                }],
                "preview_data_url": preview_data_url,
                "notes": [],
            }
            page.route("**/api/analyze", lambda route: route.fulfill(json=analysis_payload))
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")

            page.set_input_files("#fileInput", {
                "name": "first-plan.png",
                "mimeType": "image/png",
                "buffer": sample_png,
            })
            page.locator("#analyzeButton").click()
            page.wait_for_function("window.__pendingOcr.length === 1")

            # The first OCR response is held while a different drawing is analysed.
            page.set_input_files("#fileInput", {
                "name": "second-plan.png",
                "mimeType": "image/png",
                "buffer": sample_png,
            })
            page.locator("#analyzeButton").click()
            page.wait_for_function("window.__pendingOcr.length === 2")
            row = page.locator(".dimension-text-item").first
            transcription = row.locator(".dimension-text-value")

            page.evaluate("""() => window.__pendingOcr.shift().resolve({
                "predictions": [{
                    "detection_id": "det-001",
                    "text": "1111 mm",
                    "confidence": 0.99
                }],
                "skipped_crops": 0,
                "notes": ["Predictions are unverified suggestions."]
            })""")
            page.wait_for_timeout(50)
            assert transcription.input_value() == ""
            assert row.locator(".ocr-suggestion").count() == 0

            # Only the OCR response for the current drawing may populate its review row.
            page.evaluate("""() => window.__pendingOcr.shift().resolve({
                "predictions": [{
                    "detection_id": "det-001",
                    "text": "2222 mm",
                    "confidence": 0.95
                }],
                "skipped_crops": 0,
                "notes": ["Predictions are unverified suggestions."]
            })""")
            page.wait_for_function(
                "document.querySelector('.dimension-text-value')?.value === '2222 mm'"
            )
            page.wait_for_function(
                "document.querySelector('.dimension-text-item')?.dataset.parsedValueMm === '2222'"
            )
            assert "OCR draft: 2222 mm" in row.locator(".ocr-suggestion").inner_text()
            assert not row.locator(".dimension-text-verified-input").is_checked()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_verified_ocr_crop_can_be_corrected_in_existing_dataset_sample() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/api/health", lambda route: route.fulfill(json={
                "status": "ok",
                "detector_weights_present": True,
                "ocr_available": False,
                "dimension_association_available": True,
            }))
            page.route("**/api/ocr/status", lambda route: route.fulfill(json={
                "paddle_installed": False,
                "paddleocr_installed": False,
                "inference_runtime_ready": False,
                "training_runtime_ready": False,
                "paddle_cuda_available": False,
            }))
            page.route("**/api/ocr/models", lambda route: route.fulfill(json={"models": []}))
            page.route("**/api/ocr/datasets", lambda route: route.fulfill(json={"datasets": [{
                "dataset_id": "training-dataset",
                "summary": {"samples": 0, "splits_present": False},
            }]}))
            page.route("**/api/dwg-capability", lambda route: route.fulfill(json={
                "available": False,
                "message": "DXF export remains available.",
            }))

            def interpret(route) -> None:
                raw_text = json.loads(route.request.post_data or "{}").get("text", "")
                value = "4200" if raw_text == "4,200 mm" else "4250"
                route.fulfill(json={
                    "raw_text": raw_text,
                    "status": "parsed",
                    "dimension_type": "linear",
                    "value": value,
                    "unit": "mm",
                    "value_mm": value,
                    "reason": None,
                    "requires_review": True,
                })

            page.route("**/api/interpret-dimension", interpret)
            sample_png = make_png(400, 300)
            preview_data_url = "data:image/png;base64," + base64.b64encode(sample_png).decode("ascii")
            bbox = {
                "x1": 120, "y1": 80, "x2": 200, "y2": 112,
                "width": 80, "height": 32,
            }
            page.route("**/api/analyze", lambda route: route.fulfill(json={
                "filename": "plan.png",
                "source": {"source_type": "image", "page_count": 1, "page_index": 0},
                "image": {"width": 400, "height": 300},
                "preprocessing": {"brightness": 0, "contrast": 1, "method": "linear_intensity_only"},
                "counts": {"dimension_value": 1},
                "confidence_threshold": 0.25,
                "detections": [{
                    "id": "det-001", "class_name": "dimension_value",
                    "confidence": 0.94, "bbox": bbox,
                    "centre": {"x": 160, "y": 96},
                }],
                "dimension_regions": [{
                    "id": "det-001", "class_name": "dimension_value",
                    "confidence": 0.94, "bbox": bbox,
                    "association": {
                        "dimension_value_id": "det-001",
                        "status": "unmatched",
                        "candidate_lines": [],
                        "confirmed": False,
                    },
                    "crop_bbox": {
                        "x1": 115, "y1": 75, "x2": 205, "y2": 117,
                        "width": 90, "height": 42,
                    },
                    "crop_data_url": preview_data_url,
                }],
                "preview_data_url": preview_data_url,
                "notes": [],
            }))

            post_requests: list[dict[str, object]] = []
            patch_requests: list[dict[str, object]] = []

            def add_sample(route) -> None:
                post_requests.append({"method": route.request.method})
                route.fulfill(json={
                    "crop_id": "crop-001",
                    "dataset": {
                        "dataset_id": "training-dataset",
                        "summary": {
                            "samples": 1,
                            "sources": 1,
                            "writers": 1,
                            "by_text_style": {"unknown": 1},
                            "splits_present": False,
                            "split_counts": {},
                            "split_group_counts": {},
                            "verified_samples": 1,
                            "valid": True,
                        },
                        "samples": [],
                        "available_models": [],
                    },
                })

            def update_sample(route) -> None:
                patch_requests.append(json.loads(route.request.post_data or "{}"))
                route.fulfill(json={
                    "crop_id": "crop-001",
                    "updated": True,
                    "samples": 1,
                    "dataset": {
                        "dataset_id": "training-dataset",
                        "summary": {
                            "samples": 1,
                            "sources": 1,
                            "writers": 1,
                            "by_text_style": {"unknown": 1},
                            "splits_present": False,
                            "split_counts": {},
                            "split_group_counts": {},
                            "verified_samples": 1,
                            "valid": True,
                        },
                        "samples": [],
                        "available_models": [],
                    },
                })

            page.route("**/api/ocr/datasets/training-dataset/samples", add_sample)
            page.route("**/api/ocr/datasets/training-dataset/samples/crop-001", update_sample)
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
            page.set_input_files("#fileInput", {
                "name": "plan.png",
                "mimeType": "image/png",
                "buffer": sample_png,
            })
            page.locator("#analyzeButton").click()
            page.wait_for_function(
                "document.querySelector('#resultStatus')?.textContent === 'DETECTION COMPLETE'"
            )

            row = page.locator(".dimension-text-item").first
            transcription = row.locator(".dimension-text-value")
            interpret = row.locator(".interpret-dimension-button")
            verified = row.locator(".dimension-text-verified-input")
            save = row.locator(".save-dimension-crop")
            transcription.fill("4,200 mm")
            interpret.click()
            page.wait_for_function(
                "document.querySelector('.dimension-text-item')?.dataset.parsedValueMm === '4200'"
            )
            verified.check()

            page.locator(".dataset-capture-details > summary").click()
            page.locator("#drawingDatasetSelect").select_option("training-dataset")
            page.locator("#drawingWriterId").fill("writer-a")
            save.click()
            page.wait_for_function(
                "document.querySelector('.dimension-text-item')?.dataset.savedCropId === 'crop-001'"
            )
            assert len(post_requests) == 1
            assert len(patch_requests) == 0
            assert save.is_disabled()
            assert "Saved to training-dataset" in save.inner_text()

            # A corrected transcription is not silently appended as a duplicate.
            # It must be reinterpreted and reverified before updating the same sample.
            transcription.fill("4,250 mm")
            assert not verified.is_checked()
            assert save.is_disabled()
            assert "Update saved dataset crop" in save.inner_text()
            interpret.click()
            page.wait_for_function(
                "document.querySelector('.dimension-text-item')?.dataset.parsedValueMm === '4250'"
            )
            verified.check()
            assert save.is_enabled()
            save.click()
            page.wait_for_function("document.querySelector('.save-dimension-crop')?.textContent.includes('Saved to training-dataset')")
            assert len(post_requests) == 1
            assert len(patch_requests) == 1
            assert patch_requests[0] == {
                "text": "4,250 mm",
                "source_id": "plan",
                "writer_id": "writer-a",
                "text_style": "unknown",
                "verified": True,
            }
            assert "Rebuild splits in OCR Studio" in page.locator("#datasetCaptureStatus").inner_text()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_drawing_keyboard_shortcuts_and_typing_guard() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    handler = partial(QuietHandler, directory=str(web_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/api/health", lambda route: route.fulfill(json={
                "status": "ok", "detector_weights_present": True,
                "ocr_available": False, "dimension_association_available": True,
                "manual_geometry_available": True,
            }))
            page.route(
                "**/api/analyze",
                lambda route: route.fulfill(status=503, json={"detail": "Keyboard shortcut test"}),
            )
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            dropzone = page.locator("#dropzone")
            dropzone.focus()
            assert page.evaluate("document.activeElement.id === 'dropzone'")
            assert page.locator("#dropzone").get_attribute("role") == "button"
            assert page.locator("#dropzone").get_attribute("tabindex") == "0"
            assert page.locator("#dropzone").get_attribute("aria-keyshortcuts") == "Enter Space Control+O Meta+O"
            assert page.locator("#openProject").get_attribute("aria-keyshortcuts") == "Control+Shift+O Meta+Shift+O"
            assert page.locator("#analyzeButton").get_attribute("aria-keyshortcuts") == "Control+Enter Meta+Enter"
            assert page.locator("#saveProject").get_attribute("aria-keyshortcuts") == "Control+S Meta+S"
            page.evaluate("""() => {
                window.planlineShortcutCalls = [];
                for (const id of ["fileInput", "openProject", "saveProject"]) {
                    const control = document.getElementById(id);
                    control.click = () => window.planlineShortcutCalls.push(id);
                }
                document.addEventListener("keydown", event => {
                    window.planlineLastShortcutPrevented = event.defaultPrevented;
                });
            }""")

            page.keyboard.press("Control+o")
            assert page.evaluate("window.planlineShortcutCalls") == ["fileInput"]
            assert page.evaluate("window.planlineLastShortcutPrevented") is True

            page.keyboard.press("Control+Shift+o")
            assert page.evaluate("window.planlineShortcutCalls") == ["fileInput", "openProject"]
            assert page.evaluate("window.planlineLastShortcutPrevented") is True

            page.locator("#saveProject").evaluate("(node) => { node.disabled = false; }")
            page.keyboard.press("Control+s")
            assert page.evaluate("window.planlineShortcutCalls") == ["fileInput", "openProject", "saveProject"]
            assert page.evaluate("window.planlineLastShortcutPrevented") is True

            page.locator(".advanced-options > summary").click()
            page.locator("#brightnessControl").focus()
            page.keyboard.press("Control+s")
            assert page.evaluate("window.planlineShortcutCalls") == ["fileInput", "openProject", "saveProject"]
            assert page.evaluate("window.planlineLastShortcutPrevented") is False

            page.locator("body").click(position={"x": 700, "y": 40})
            # Test the upload label while it is still present. Selecting a
            # file hides the dropzone, so it cannot receive keyboard focus later.
            dropzone.focus()
            page.keyboard.press("Enter")
            assert page.evaluate("window.planlineShortcutCalls.slice(-1)") == ["fileInput"]
            assert page.evaluate("window.planlineLastShortcutPrevented") is True
            page.keyboard.press("Space")
            assert page.evaluate("window.planlineShortcutCalls.slice(-2)") == ["fileInput", "fileInput"]
            assert page.evaluate("window.planlineLastShortcutPrevented") is True

            page.locator("#fileInput").set_input_files({
                "name": "shortcut-plan.png",
                "mimeType": "image/png",
                "buffer": bytes.fromhex(
                    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                    "0000000b49444154789c636000020000050001a5f645400000000049454e44ae426082"
                ),
            })
            with page.expect_request("**/api/analyze") as analyze_request:
                page.keyboard.press("Control+Enter")
            assert analyze_request.value.method == "POST"
            assert page.evaluate("window.planlineLastShortcutPrevented") is True

            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)