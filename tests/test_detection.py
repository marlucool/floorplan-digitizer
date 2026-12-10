from __future__ import annotations

import numpy as np
import pytest

from planline import detection


class Boxes:
    def __init__(self, coordinates, classes, confidences):
        self.xyxy = np.asarray(coordinates, dtype=float)
        self.cls = np.asarray(classes, dtype=float)
        self.conf = np.asarray(confidences, dtype=float)

    def __len__(self):
        return len(self.xyxy)


class Result:
    names = {0: "wall", 1: "dimension_line", 2: "dimension_value"}

    def __init__(self, coordinates, classes, confidences):
        self.boxes = Boxes(coordinates, classes, confidences)


def serialize(result, shape):
    if result is None:
        return []
    height, width = shape[:2]
    rows = []
    for index in range(len(result.boxes)):
        x1, y1, x2, y2 = result.boxes.xyxy[index].tolist()
        x1, x2 = max(0.0, min(float(width), x1)), max(0.0, min(float(width), x2))
        y1, y2 = max(0.0, min(float(height), y1)), max(0.0, min(float(height), y2))
        if x2 <= x1 or y2 <= y1:
            continue
        rows.append({
            "id": f"det-{index + 1:03d}",
            "class_name": result.names[int(result.boxes.cls[index])],
            "confidence": round(float(result.boxes.conf[index]), 4),
            "bbox": {
                "x1": x1, "y1": y1, "x2": x2, "y2": y2,
                "width": x2 - x1, "height": y2 - y1,
            },
            "centre": {"x": (x1 + x2) / 2, "y": (y1 + y2) / 2},
        })
    return rows


class TileDetector:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def predict(self, **kwargs):
        self.calls.append(kwargs)
        assert kwargs["conf"] == pytest.approx(0.3)
        assert kwargs["verbose"] is False
        return [self.results[len(self.calls) - 1]]


def test_small_images_keep_the_original_single_pass_path():
    image = np.zeros((1200, 1600, 3), dtype=np.uint8)
    detector = TileDetector([Result([[10, 20, 100, 80]], [0], [0.8])])

    rows, metadata = detection.detect_regions(detector, image, 0.3, serialize)

    assert metadata == {
        "strategy": "full_page",
        "tile_count": 1,
        "inference_size": 640,
    }
    assert len(detector.calls) == 1
    assert detector.calls[0]["source"] is image
    assert detector.calls[0]["imgsz"] == 640
    assert rows[0]["bbox"]["x1"] == 10


def test_large_images_map_tile_boxes_back_and_merge_overlap_duplicates():
    image = np.zeros((1200, 2200, 3), dtype=np.uint8)
    detector = TileDetector([
        Result([[1100, 100, 1200, 200]], [0], [0.76]),
        # The second tile starts at x=1024. This is the same full-page box.
        Result([[76, 100, 176, 200]], [0], [0.91]),
    ])

    rows, metadata = detection.detect_regions(detector, image, 0.3, serialize)

    assert metadata["strategy"] == "overlapping_tiles"
    assert metadata["tile_count"] == 2
    assert metadata["tile_edge_px"] == 1280
    assert metadata["overlap_px"] == 256
    assert [call["imgsz"] for call in detector.calls] == [960, 960]
    assert len(rows) == 1
    assert rows[0]["id"] == "det-001"
    assert rows[0]["class_name"] == "wall"
    assert rows[0]["confidence"] == pytest.approx(0.91)
    assert rows[0]["bbox"] == {
        "x1": 1100.0, "y1": 100.0, "x2": 1200.0, "y2": 200.0,
        "width": 100.0, "height": 100.0,
    }
    assert rows[0]["centre"] == {"x": 1150.0, "y": 150.0}


def test_partial_wall_boxes_from_overlapping_tiles_are_merged_across_the_seam():
    # Same wall seen from adjacent 1280px tiles. Partial predictions overlap
    # by 68%, below ordinary NMS containment/IoU thresholds, and would
    # otherwise survive as two fragments.
    image = np.zeros((1200, 2200, 3), dtype=np.uint8)
    detector = TileDetector([
        Result([[900, 300, 1275, 340]], [0], [0.82]),
        # The right tile starts at x=1024; map this local box into page pixels.
        Result([[0, 300, 375, 340]], [0], [0.91]),
    ])

    rows, metadata = detection.detect_regions(detector, image, 0.3, serialize)

    assert metadata["strategy"] == "overlapping_tiles"
    assert len(rows) == 1
    assert rows[0]["bbox"] == {
        "x1": 900.0, "y1": 300.0, "x2": 1399.0, "y2": 340.0,
        "width": 499.0, "height": 40.0,
    }
    assert rows[0]["confidence"] == pytest.approx(0.91)
    assert "_tile_window" not in rows[0]


def test_relaxed_wall_overlap_does_not_merge_boxes_away_from_tile_edges():
    windows = [(0, 0, 1280, 1200), (1024, 0, 2200, 1200)]
    detections = [
        {
            "id": "left-wall",
            "class_name": "wall",
            "confidence": 0.9,
            "bbox": {"x1": 1100, "y1": 300, "x2": 1200, "y2": 340, "width": 100, "height": 40},
            "centre": {"x": 1150, "y": 320},
            "_tile_window": windows[0],
        },
        {
            "id": "right-wall",
            "class_name": "wall",
            "confidence": 0.8,
            "bbox": {"x1": 1137, "y1": 300, "x2": 1237, "y2": 340, "width": 100, "height": 40},
            "centre": {"x": 1187, "y": 320},
            "_tile_window": windows[1],
        },
    ]

    merged = detection.merge_tile_detections(detections)

    # Their 46% IoU is below ordinary duplicate suppression, and neither
    # prediction is clipped at the opposing edges of its own tile.
    assert len(merged) == 2
    assert [item["id"] for item in merged] == ["det-001", "det-002"]


def test_overlap_suppression_does_not_merge_different_classes():
    detections = [
        {
            "id": "a", "class_name": "wall", "confidence": 0.9,
            "bbox": {"x1": 10, "y1": 10, "x2": 110, "y2": 60, "width": 100, "height": 50},
            "centre": {"x": 60, "y": 35},
        },
        {
            "id": "b", "class_name": "dimension_value", "confidence": 0.8,
            "bbox": {"x1": 10, "y1": 10, "x2": 110, "y2": 60, "width": 100, "height": 50},
            "centre": {"x": 60, "y": 35},
        },
    ]

    merged = detection.merge_tile_detections(detections)

    assert len(merged) == 2
    assert {item["class_name"] for item in merged} == {"wall", "dimension_value"}
    assert [item["id"] for item in merged] == ["det-001", "det-002"]


def test_tile_positions_cover_axis_and_overlap_without_out_of_bounds_windows():
    starts = detection._axis_starts(2200)

    assert starts == [0, 1024]
    assert starts[0] == 0
    assert starts[1] < starts[0] + detection.TILE_EDGE_PX
    assert detection._axis_starts(1000) == [0]

    # The terminal tile is allowed to be partial, avoiding a redundant
    # full-size tile with a very large overlap.
    wider = detection._axis_starts(2560)
    assert wider == [0, 1024, 1920]
    assert wider[-1] < 2560
    assert 2560 - wider[-1] == detection.TILE_EDGE_PX // 2


def test_tile_limit_falls_back_to_bounded_full_page_inference(monkeypatch):
    monkeypatch.setattr(detection, "TILE_MAX_COUNT", 1)
    image = np.zeros((1200, 2200, 3), dtype=np.uint8)
    detector = TileDetector([Result([[10, 20, 100, 80]], [0], [0.8])])

    rows, metadata = detection.detect_regions(detector, image, 0.3, serialize)

    assert metadata["strategy"] == "full_page"
    assert metadata["fallback_reason"] == "tile_limit_exceeded"
    assert metadata["estimated_tile_count"] == 2
    assert detector.calls[0]["imgsz"] == 640
    assert len(detector.calls) == 1
    assert rows[0]["bbox"]["x1"] == 10
