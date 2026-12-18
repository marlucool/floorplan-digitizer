"""Deterministic export-time quality assessment for reviewed Planline geometry.

This module never modifies geometry. It re-checks the reviewed inputs the same
way the DXF exporter does and reports the results as an explicit QA record so a
reviewer can see exactly why a project is or is not ready for measured CAD use.
"""
from __future__ import annotations

import math
from typing import Any

from .dxf_export import (
    ManualGeometryDXFRequest,
    _polygon_area,
    _polygon_self_intersects,
    export_manual_geometry_dxf,
)


def assess_geometry_quality(request: ManualGeometryDXFRequest) -> dict[str, Any]:
    """Return a QA report for a request that already passed model validation.

    Callers must hand this function a fully constructed request: pydantic
    rejects malformed geometry (zero-length walls, non-finite points, ...)
    before this function is ever called, so the exporter_validation check
    only ever sees model-valid input. The report records, without changing
    anything:
    - whether the request passes the exporter's own validation,
    - the calibration state and the derived millimetre-per-pixel scales,
    - per-collection counts (walls, rooms, openings, dimension annotations),
    - geometry checks: degenerate walls and invalid room polygons,
    - the explicit reasons the project is not certified measured CAD.
    """
    checks: list[dict[str, Any]] = []
    summary: dict[str, int] = {}

    # 1. Exporter validation: the same gate export_manual_geometry_dxf applies.
    # Only model-valid requests reach here (see the docstring above).
    try:
        export_manual_geometry_dxf(request)
        checks.append({
            "check": "exporter_validation",
            "passed": True,
            "detail": "The reviewed geometry passes the DXF exporter's validation.",
        })
    except ValueError as exc:
        checks.append({
            "check": "exporter_validation",
            "passed": False,
            "detail": f"The DXF exporter rejects this geometry: {exc}",
        })

    # 2. Calibration state.
    calibrated = (
        request.pixels_per_mm is not None
        or (request.pixels_per_mm_x is not None and request.pixels_per_mm_y is not None)
    )
    scale_x = request.pixels_per_mm_x or request.pixels_per_mm or 1.0
    scale_y = request.pixels_per_mm_y or request.pixels_per_mm or 1.0
    checks.append({
        "check": "calibration",
        "passed": calibrated,
        "detail": (
            f"Coordinates calibrate at {scale_x:.6f} px/mm (x) and {scale_y:.6f} px/mm (y)."
            if calibrated
            else "No pixel-to-millimetre calibration was supplied; exported lengths are pixels, not measurements."
        ),
    })

    # 3. Collection counts.
    summary["wall_segments"] = len(request.segments)
    summary["room_polygons"] = len(request.rooms)
    summary["opening_markers"] = len(request.openings)
    summary["dimension_annotations"] = len(request.dimensions)

    # 4. Degenerate walls (zero length or non-finite endpoints).
    degenerate_walls = [
        segment.id
        for segment in request.segments
        if not (
            math.isfinite(segment.start_px.x)
            and math.isfinite(segment.start_px.y)
            and math.isfinite(segment.end_px.x)
            and math.isfinite(segment.end_px.y)
        )
        or (segment.end_px.x == segment.start_px.x and segment.end_px.y == segment.start_px.y)
    ]
    checks.append({
        "check": "degenerate_walls",
        "passed": not degenerate_walls,
        "detail": (
            f"{len(degenerate_walls)} wall segment(s) have zero length or non-finite endpoints: "
            + ", ".join(degenerate_walls[:10])
            if degenerate_walls
            else "Every wall segment has finite, non-zero endpoints."
        ),
    })

    # 5. Room polygons: area and self-intersection.
    invalid_rooms = []
    for room in request.rooms:
        points = room.vertices_px
        if _polygon_self_intersects(points):
            invalid_rooms.append(f"{room.id} (self-intersecting)")
            continue
        area = _polygon_area(points)
        if area <= 0.0:
            invalid_rooms.append(f"{room.id} (zero or negative area)")
    checks.append({
        "check": "room_polygons",
        "passed": not invalid_rooms,
        "detail": (
            f"{len(invalid_rooms)} room polygon(s) are invalid: " + ", ".join(invalid_rooms[:10])
            if invalid_rooms
            else f"All {len(request.rooms)} room polygon(s) are simple, non-degenerate polygons."
        ),
    })

    # 6. Standing caveat: this is draft geometry, never certified measured CAD.
    checks.append({
        "check": "measured_certification",
        "passed": False,
        "detail": (
            "Planline exports editable draft geometry for human inspection. It is not certified "
            "measured CAD: detections, OCR readings and associations remain review proposals, and "
            "no surveyed-accuracy guarantee is made."
        ),
    })

    passed = sum(1 for item in checks if item["passed"])
    failed = sum(1 for item in checks if not item["passed"])
    return {
        "schema": "planline-geometry-qa-report/v1",
        "counts": summary,
        "calibrated": calibrated,
        "scale_px_per_mm_x": scale_x,
        "scale_px_per_mm_y": scale_y,
        "checks": checks,
        "passed_checks": passed,
        "failed_checks": failed,
        "export_ready": failed == 1 and calibrated,
        "notes": [
            "This report re-validates reviewed geometry only; it never creates or alters geometry.",
            "export_ready requires exporter validation, calibration and clean geometry checks.",
            "The measured_certification check is always open: even a fully passing report is draft linework.",
        ],
    }