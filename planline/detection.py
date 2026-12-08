"""High-resolution, overlapping detector inference for large plan scans.

Small drawings keep the original single-pass inference path. Large drawings are
analysed as overlapping source-resolution tiles; detections are mapped back to
the untouched source coordinate system and duplicate overlap boxes are merged.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

TILE_EDGE_PX = 1280
TILE_OVERLAP_PX = 256
TILE_TRIGGER_EDGE_PX = 1800
TILE_MAX_COUNT = 64
TILE_INFERENCE_SIZE = 960
FULL_PAGE_INFERENCE_SIZE = 640
DUPLICATE_IOU_THRESHOLD = 0.60
DUPLICATE_CONTAINMENT_THRESHOLD = 0.90


def _axis_starts(length: int, tile_edge: int = TILE_EDGE_PX, overlap: int = TILE_OVERLAP_PX) -> list[int]:
    """Return starts with bounded overlap and a useful partial final tile."""
    if tile_edge <= 0 or overlap < 0 or overlap >= tile_edge:
        raise ValueError("Tile overlap must be non-negative and smaller than the tile edge.")
    if length <= tile_edge:
        return [0]

    stride = tile_edge - overlap
    minimum_tail = max(1, tile_edge // 2)
    starts = [0]
    current = 0
    while current + tile_edge < length:
        next_start = current + stride
        # Keep the last tile large enough to retain context. Moving it back
        # slightly is cheaper than adding a mostly redundant, heavily
        # overlapping full-size tile near the right/bottom boundary.
        if length - next_start < minimum_tail:
            next_start = max(current + 1, length - minimum_tail)
        starts.append(next_start)
        current = next_start
    return starts


def _tile_windows(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """Build (x1, y1, x2, y2) windows in original-image coordinates."""
    return [
        (x1, y1, min(width, x1 + TILE_EDGE_PX), min(height, y1 + TILE_EDGE_PX))
        for y1 in _axis_starts(height)
        for x1 in _axis_starts(width)
    ]


def _offset_detection(detection: dict[str, Any], x_offset: int, y_offset: int) -> dict[str, Any]:
    """Translate one serialised tile detection into full-page coordinates."""
    item = dict(detection)
    source = detection["bbox"]
    x1 = float(source["x1"]) + x_offset
    y1 = float(source["y1"]) + y_offset
    x2 = float(source["x2"]) + x_offset
    y2 = float(source["y2"]) + y_offset
    item["bbox"] = {
        "x1": round(x1, 2),
        "y1": round(y1, 2),
        "x2": round(x2, 2),
        "y2": round(y2, 2),
        "width": round(x2 - x1, 2),
        "height": round(y2 - y1, 2),
    }
    item["centre"] = {"x": round((x1 + x2) / 2, 2), "y": round((y1 + y2) / 2, 2)}
    return item


def _overlap_metrics(first: dict[str, Any], second: dict[str, Any]) -> tuple[float, float]:
    """Return IoU and intersection-over-smaller-area for two boxes."""
    a = first["bbox"]
    b = second["bbox"]
    intersection_width = max(0.0, min(a["x2"], b["x2"]) - max(a["x1"], b["x1"]))
    intersection_height = max(0.0, min(a["y2"], b["y2"]) - max(a["y1"], b["y1"]))
    intersection = intersection_width * intersection_height
    area_a = max(0.0, a["width"]) * max(0.0, a["height"])
    area_b = max(0.0, b["width"]) * max(0.0, b["height"])
    union = area_a + area_b - intersection
    iou = intersection / union if union > 0 else 0.0
    smaller_area = min(area_a, area_b)
    containment = intersection / smaller_area if smaller_area > 0 else 0.0
    return iou, containment


def _tile_windows_overlap(first: Any, second: Any) -> bool:
    if not isinstance(first, (tuple, list)) or not isinstance(second, (tuple, list)):
        return False
    if len(first) != 4 or len(second) != 4 or tuple(first) == tuple(second):
        return False
    overlap_width = min(first[2], second[2]) - max(first[0], second[0])
    overlap_height = min(first[3], second[3]) - max(first[1], second[1])
    return overlap_width > 0 and overlap_height > 0


def _near_tile_edge(coordinate: float, edge: float, window: tuple[float, ...]) -> bool:
    width = abs(float(window[2]) - float(window[0]))
    height = abs(float(window[3]) - float(window[1]))
    return abs(float(coordinate) - float(edge)) <= max(12.0, min(width, height) * 0.02)


def _overlap_fraction(first_start: float, first_end: float, second_start: float, second_end: float) -> float:
    overlap = max(0.0, min(first_end, second_end) - max(first_start, second_start))
    smaller = min(max(0.0, first_end - first_start), max(0.0, second_end - second_start))
    return overlap / smaller if smaller > 0 else 0.0


def _wall_boxes_are_seam_fragments(first: dict[str, Any], second: dict[str, Any]) -> bool:
    """Merge relaxed wall overlaps only when both boxes are clipped at opposing tile edges."""
    first_window = first.get("_tile_window")
    second_window = second.get("_tile_window")
    if not _tile_windows_overlap(first_window, second_window):
        return False

    a = first["bbox"]
    b = second["bbox"]
    ax1, ay1, ax2, ay2 = (float(a[key]) for key in ("x1", "y1", "x2", "y2"))
    bx1, by1, bx2, by2 = (float(b[key]) for key in ("x1", "y1", "x2", "y2"))
    aw = tuple(float(value) for value in first_window)
    bw = tuple(float(value) for value in second_window)

    # Horizontal seam: the box from the left tile must be clipped at its
    # right edge, while the right-tile box must start at that tile's left edge.
    horizontal_overlap = _overlap_fraction(ay1, ay2, by1, by2)
    if horizontal_overlap >= 0.5:
        if aw[0] < bw[0] and (
            _near_tile_edge(ax2, aw[2], aw)
            and _near_tile_edge(bx1, bw[0], bw)
        ):
            return True
        if bw[0] < aw[0] and (
            _near_tile_edge(bx2, bw[2], bw)
            and _near_tile_edge(ax1, aw[0], aw)
        ):
            return True

    # Vertical seam: the box from the upper tile must be clipped at its
    # bottom edge, while the lower-tile box must start at that tile's top.
    vertical_overlap = _overlap_fraction(ax1, ax2, bx1, bx2)
    if vertical_overlap >= 0.5:
        if aw[1] < bw[1] and (
            _near_tile_edge(ay2, aw[3], aw)
            and _near_tile_edge(by1, bw[1], bw)
        ):
            return True
        if bw[1] < aw[1] and (
            _near_tile_edge(by2, bw[3], bw)
            and _near_tile_edge(ay1, aw[1], aw)
        ):
            return True

    return False


def _merge_detection_boxes(existing: dict[str, Any], candidate: dict[str, Any]) -> None:
    """Union partial boxes from separate tiles so seam clipping is repaired."""
    first = existing["bbox"]
    second = candidate["bbox"]
    x1 = min(float(first["x1"]), float(second["x1"]))
    y1 = min(float(first["y1"]), float(second["y1"]))
    x2 = max(float(first["x2"]), float(second["x2"]))
    y2 = max(float(first["y2"]), float(second["y2"]))
    existing["bbox"] = {
        "x1": round(x1, 2),
        "y1": round(y1, 2),
        "x2": round(x2, 2),
        "y2": round(y2, 2),
        "width": round(x2 - x1, 2),
        "height": round(y2 - y1, 2),
    }
    existing["centre"] = {
        "x": round((x1 + x2) / 2, 2),
        "y": round((y1 + y2) / 2, 2),
    }
    existing["confidence"] = max(
        float(existing["confidence"]), float(candidate["confidence"])
    )


def merge_tile_detections(detections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Suppress same-class duplicates created by overlapping inference tiles."""
    ordered = sorted(
        detections,
        key=lambda item: (
            -float(item["confidence"]),
            float(item["bbox"]["y1"]),
            float(item["bbox"]["x1"]),
        ),
    )
    kept: list[dict[str, Any]] = []
    for candidate in ordered:
        duplicate = False
        for existing in kept:
            if candidate["class_name"] != existing["class_name"]:
                continue
            iou, containment = _overlap_metrics(candidate, existing)
            seam_fragment = (
                existing.get("class_name") == "wall"
                and (iou >= 0.45 or containment >= 0.65)
                and _wall_boxes_are_seam_fragments(existing, candidate)
            )
            if (
                iou >= DUPLICATE_IOU_THRESHOLD
                or containment >= DUPLICATE_CONTAINMENT_THRESHOLD
                or seam_fragment
            ):
                if seam_fragment:
                    _merge_detection_boxes(existing, candidate)
                duplicate = True
                break
        if not duplicate:
            kept.append(candidate)

    # Stable page reading order, independent of tile iteration and model order.
    kept.sort(
        key=lambda item: (
            float(item["bbox"]["y1"]),
            float(item["bbox"]["x1"]),
            str(item["class_name"]),
            -float(item["confidence"]),
        )
    )
    for index, item in enumerate(kept, start=1):
        item.pop("_tile_window", None)
        item["id"] = f"det-{index:03d}"
    return kept


def detect_regions(
    detector: Any,
    image: np.ndarray,
    confidence_threshold: float,
    serialise: Callable[[Any, tuple[int, ...]], list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run the existing detector full-page or on overlapping high-resolution tiles."""
    height, width = image.shape[:2]
    if max(width, height) <= TILE_TRIGGER_EDGE_PX:
        predictions = detector.predict(
            source=image,
            conf=confidence_threshold,
            imgsz=FULL_PAGE_INFERENCE_SIZE,
            verbose=False,
        )
        result = predictions[0] if predictions else None
        detections = serialise(result, image.shape) if result is not None else []
        return detections, {
            "strategy": "full_page",
            "tile_count": 1,
            "inference_size": FULL_PAGE_INFERENCE_SIZE,
        }

    windows = _tile_windows(width, height)
    if len(windows) > TILE_MAX_COUNT:
        predictions = detector.predict(
            source=image,
            conf=confidence_threshold,
            imgsz=FULL_PAGE_INFERENCE_SIZE,
            verbose=False,
        )
        result = predictions[0] if predictions else None
        detections = serialise(result, image.shape) if result is not None else []
        return detections, {
            "strategy": "full_page",
            "tile_count": 1,
            "inference_size": FULL_PAGE_INFERENCE_SIZE,
            "fallback_reason": "tile_limit_exceeded",
            "estimated_tile_count": len(windows),
        }

    candidates: list[dict[str, Any]] = []
    for x1, y1, x2, y2 in windows:
        tile = image[y1:y2, x1:x2]
        predictions = detector.predict(
            source=tile,
            conf=confidence_threshold,
            imgsz=TILE_INFERENCE_SIZE,
            verbose=False,
        )
        result = predictions[0] if predictions else None
        if result is None:
            continue
        tile_detections = serialise(result, tile.shape)
        for detection in tile_detections:
            mapped = _offset_detection(detection, x1, y1)
            mapped["_tile_window"] = (x1, y1, x2, y2)
            candidates.append(mapped)

    return merge_tile_detections(candidates), {
        "strategy": "overlapping_tiles",
        "tile_count": len(windows),
        "tile_edge_px": TILE_EDGE_PX,
        "overlap_px": TILE_OVERLAP_PX,
        "inference_size": TILE_INFERENCE_SIZE,
    }
