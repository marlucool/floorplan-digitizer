"""Minimal, validated DXF export for Planline's editable 2D geometry.

Manual wall segments, room outlines and reviewer-classified opening markers are exported on typed layers, separately from explicitly
generated, review-required detected wall-face draft edges. Raw detector boxes,
OCR suggestions and unverified dimensions are never converted to CAD.
"""
from __future__ import annotations

import math
from typing import Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator


class PointPx(BaseModel):
    x: float = Field(ge=0, le=25_000_000, allow_inf_nan=False)
    y: float = Field(ge=0, le=25_000_000, allow_inf_nan=False)


class WallSegmentInput(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    start_px: PointPx
    end_px: PointPx
    source_detection_id: str | None = Field(default=None, max_length=100)


class RoomPolygonInput(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    vertices_px: list[PointPx] = Field(min_length=3, max_length=1_000)

    @field_validator("vertices_px", mode="before")
    @classmethod
    def normalise_polygon_vertices(cls, vertices: Any) -> Any:
        """Remove redundant adjacent and explicit closing vertices from a ring."""
        if not isinstance(vertices, list):
            return vertices

        def coordinates(point: Any) -> tuple[Any, Any] | None:
            if isinstance(point, dict):
                if "x" not in point or "y" not in point:
                    return None
                return point["x"], point["y"]
            if isinstance(point, PointPx):
                return point.x, point.y
            return None

        deduplicated: list[Any] = []
        for point in vertices:
            current = coordinates(point)
            previous = coordinates(deduplicated[-1]) if deduplicated else None
            if current is not None and current == previous:
                continue
            deduplicated.append(point)

        if len(deduplicated) > 1:
            first = coordinates(deduplicated[0])
            last = coordinates(deduplicated[-1])
            if first is not None and first == last:
                deduplicated.pop()
        return deduplicated


class OpeningMarkerInput(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    opening_type: Literal["door", "window", "unknown"]
    start_px: PointPx
    end_px: PointPx
    source_detection_ids: list[str] = Field(min_length=2, max_length=2)


class DimensionAnnotationInput(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    # Explicit reviewer attestation that both the complete transcription and
    # the matching dimension-line/wall-span association were checked.
    reviewed: bool
    label: str = Field(min_length=1, max_length=80)
    value_mm: float = Field(gt=0, le=1_000_000)
    axis: Literal["x", "y"]
    start_px: PointPx
    end_px: PointPx
    label_px: PointPx
    source_detection_id: str | None = Field(default=None, max_length=100)
    unit_assumed: bool = False
    assumed_unit: Literal["mm", "cm", "m", "in", "ft"] | None = None


class ManualGeometryDXFRequest(BaseModel):
    """Source-space geometry plus optional user-supplied pixels/mm calibration."""

    source_width: int = Field(ge=1, le=25_000_000)
    source_height: int = Field(ge=1, le=25_000_000)
    pixels_per_mm: float | None = Field(default=None, ge=1e-12, le=1_000_000)
    pixels_per_mm_x: float | None = Field(default=None, ge=1e-12, le=1_000_000)
    pixels_per_mm_y: float | None = Field(default=None, ge=1e-12, le=1_000_000)
    segments: list[WallSegmentInput] = Field(default_factory=list, max_length=10_000)
    rooms: list[RoomPolygonInput] = Field(default_factory=list, max_length=2_000)
    openings: list[OpeningMarkerInput] = Field(default_factory=list, max_length=2_000)
    dimensions: list[DimensionAnnotationInput] = Field(default_factory=list, max_length=2_000)

    @model_validator(mode="after")
    def validate_geometry(self) -> "ManualGeometryDXFRequest":
        if self.source_width * self.source_height > 25_000_000:
            raise ValueError("Source image exceeds the 25-megapixel geometry limit.")
        if not self.segments and not self.rooms and not self.openings and not self.dimensions:
            raise ValueError("Add editable geometry or a reviewed dimension annotation before exporting DXF.")
        axis_scales_provided = self.pixels_per_mm_x is not None or self.pixels_per_mm_y is not None
        if axis_scales_provided and (self.pixels_per_mm_x is None or self.pixels_per_mm_y is None):
            raise ValueError("Both X and Y scales are required for axis-specific DXF export.")
        if axis_scales_provided and self.pixels_per_mm is not None:
            raise ValueError("Use either one uniform scale or separate X/Y scales, not both.")
        if self.dimensions and self.pixels_per_mm is None and not axis_scales_provided:
            raise ValueError("Reviewed dimension annotations require a metric scale.")
        for name, value in (
            ("pixels_per_mm", self.pixels_per_mm),
            ("pixels_per_mm_x", self.pixels_per_mm_x),
            ("pixels_per_mm_y", self.pixels_per_mm_y),
        ):
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError(f"{name} must be finite and greater than zero.")

        point_count = (2 * len(self.segments) + sum(len(room.vertices_px) for room in self.rooms) +
                       2 * len(self.openings) + 3 * len(self.dimensions))
        if point_count > 100_000:
            raise ValueError("DXF export is limited to 100,000 geometry points.")

        identifiers: set[str] = set()
        for item in [*self.segments, *self.rooms, *self.openings, *self.dimensions]:
            if item.id in identifiers:
                raise ValueError("Geometry IDs must be unique within the export.")
            identifiers.add(item.id)

        def check_point(point: PointPx) -> None:
            if point.x > self.source_width or point.y > self.source_height:
                raise ValueError("Geometry coordinates must remain inside the source image.")

        for segment in self.segments:
            check_point(segment.start_px)
            check_point(segment.end_px)
            if math.hypot(
                segment.end_px.x - segment.start_px.x,
                segment.end_px.y - segment.start_px.y,
            ) <= 1e-9:
                raise ValueError(f"Wall {segment.id} has zero length.")

        for room in self.rooms:
            for index, point in enumerate(room.vertices_px):
                check_point(point)
                next_point = room.vertices_px[(index + 1) % len(room.vertices_px)]
                if math.hypot(next_point.x - point.x, next_point.y - point.y) <= 1e-9:
                    raise ValueError(
                        f"Room {room.id} contains a zero-length edge; remove duplicate consecutive or closing vertices."
                    )
                previous_point = room.vertices_px[index - 1]
                incoming_x = point.x - previous_point.x
                incoming_y = point.y - previous_point.y
                outgoing_x = next_point.x - point.x
                outgoing_y = next_point.y - point.y
                cross = incoming_x * outgoing_y - incoming_y * outgoing_x
                dot = incoming_x * outgoing_x + incoming_y * outgoing_y
                if abs(cross) <= 1e-9 and dot < -1e-9:
                    raise ValueError(
                        f"Room {room.id} contains overlapping adjacent edges."
                    )
            if _polygon_self_intersects(room.vertices_px):
                raise ValueError(f"Room {room.id} self-intersects.")
            if _polygon_area(room.vertices_px) <= 1e-9:
                raise ValueError(f"Room {room.id} has zero area.")

        for opening in self.openings:
            check_point(opening.start_px)
            check_point(opening.end_px)
            if math.hypot(
                opening.end_px.x - opening.start_px.x,
                opening.end_px.y - opening.start_px.y,
            ) <= 1e-9:
                raise ValueError(f"Opening {opening.id} has zero length.")

        for dimension in self.dimensions:
            if not dimension.reviewed:
                raise ValueError(
                    f"Dimension annotation {dimension.id} must be explicitly reviewed before DXF export."
                )
            if dimension.unit_assumed and dimension.assumed_unit is None:
                raise ValueError(
                    f"Dimension annotation {dimension.id} records an assumed unit but does not identify it."
                )
            if not dimension.unit_assumed and dimension.assumed_unit is not None:
                raise ValueError(
                    f"Dimension annotation {dimension.id} has an assumed unit without assumption provenance."
                )
            for point in (dimension.start_px, dimension.end_px, dimension.label_px):
                check_point(point)
            if not math.isfinite(dimension.value_mm) or dimension.value_mm <= 0:
                raise ValueError(f"Dimension annotation {dimension.id} has an invalid value.")
            if math.hypot(
                dimension.end_px.x - dimension.start_px.x,
                dimension.end_px.y - dimension.start_px.y,
            ) <= 1e-9:
                raise ValueError(f"Dimension annotation {dimension.id} has zero length.")
        return self


def _polygon_area(points: list[PointPx]) -> float:
    return abs(sum(
        points[index].x * points[(index + 1) % len(points)].y
        - points[(index + 1) % len(points)].x * points[index].y
        for index in range(len(points))
    )) / 2


def _orientation(a: PointPx, b: PointPx, c: PointPx) -> float:
    return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)


def _on_segment(a: PointPx, b: PointPx, p: PointPx) -> bool:
    return (
        min(a.x, b.x) - 1e-9 <= p.x <= max(a.x, b.x) + 1e-9
        and min(a.y, b.y) - 1e-9 <= p.y <= max(a.y, b.y) + 1e-9
    )


def _segments_intersect(a: PointPx, b: PointPx, c: PointPx, d: PointPx) -> bool:
    o1, o2 = _orientation(a, b, c), _orientation(a, b, d)
    o3, o4 = _orientation(c, d, a), _orientation(c, d, b)
    if ((o1 > 1e-9 and o2 < -1e-9) or (o1 < -1e-9 and o2 > 1e-9)) and (
        (o3 > 1e-9 and o4 < -1e-9) or (o3 < -1e-9 and o4 > 1e-9)
    ):
        return True
    return (
        (abs(o1) <= 1e-9 and _on_segment(a, b, c))
        or (abs(o2) <= 1e-9 and _on_segment(a, b, d))
        or (abs(o3) <= 1e-9 and _on_segment(c, d, a))
        or (abs(o4) <= 1e-9 and _on_segment(c, d, b))
    )


def _polygon_self_intersects(points: list[PointPx]) -> bool:
    count = len(points)
    for first in range(count):
        a, b = points[first], points[(first + 1) % count]
        for second in range(first + 1, count):
            # Adjacent edges share a legitimate endpoint, including first/last.
            if second == first or second == (first + 1) % count or first == (second + 1) % count:
                continue
            c, d = points[second], points[(second + 1) % count]
            if _segments_intersect(a, b, c, d):
                return True
    return False


def _number(value: float) -> str:
    if abs(value) < 0.0000005:
        value = 0.0
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _pair(code: int, value: object) -> str:
    return f"{code}\n{value}\n"


def _dxf_text(value: str) -> str:
    """Escape non-ASCII characters using DXF Unicode escape sequences."""
    escaped: list[str] = []
    for character in value:
        codepoint = ord(character)
        if codepoint < 32:
            escaped.append(" ")
        elif codepoint <= 126:
            escaped.append(character)
        elif codepoint <= 0xFFFF:
            escaped.append(f"\\U+{codepoint:04X}")
        else:
            codepoint -= 0x10000
            high = 0xD800 + (codepoint >> 10)
            low = 0xDC00 + (codepoint & 0x3FF)
            escaped.append(f"\\U+{high:04X}\\U+{low:04X}")
    return "".join(escaped)


def export_manual_geometry_dxf(request: ManualGeometryDXFRequest) -> bytes:
    """Build an ASCII R2000 DXF; calibrated coordinates are millimetres."""
    calibrated = (
        request.pixels_per_mm is not None
        or (request.pixels_per_mm_x is not None and request.pixels_per_mm_y is not None)
    )
    scale_x = request.pixels_per_mm_x or request.pixels_per_mm or 1.0
    scale_y = request.pixels_per_mm_y or request.pixels_per_mm or 1.0

    def cad_point(point: PointPx) -> tuple[str, str]:
        # Source images use top-left origin and downward-positive Y. CAD uses
        # bottom-left origin and upward-positive Y. Reconstructed drafts may use
        # independent X/Y scales derived from confirmed dimensions.
        x = point.x / scale_x
        y = (request.source_height - point.y) / scale_y
        return _number(x), _number(y)

    chunks = [
        _pair(999, "Planline editable 2D linework; detected wall edges remain draft geometry."),
        _pair(0, "SECTION"), _pair(2, "HEADER"),
        _pair(9, "$ACADVER"), _pair(1, "AC1015"),
        _pair(9, "$INSUNITS"), _pair(70, 4 if calibrated else 0),
        _pair(9, "$MEASUREMENT"), _pair(70, 1 if calibrated else 0),
        _pair(9, "$LUNITS"), _pair(70, 2),
        _pair(9, "$LUPREC"), _pair(70, 3),
        _pair(999, "Metric coordinates are millimetres. Suffixes added to dimensions record explicitly assumed drawing units; review all geometry."),
        _pair(0, "ENDSEC"),
        _pair(0, "SECTION"), _pair(2, "TABLES"),
        _pair(0, "TABLE"), _pair(2, "LAYER"), _pair(70, 7),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "WALLS"), _pair(70, 0), _pair(62, 7), _pair(6, "CONTINUOUS"),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "DETECTED_WALL_DRAFT"), _pair(70, 0), _pair(62, 4), _pair(6, "CONTINUOUS"),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "ROOMS"), _pair(70, 0), _pair(62, 3), _pair(6, "CONTINUOUS"),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "DOORS"), _pair(70, 0), _pair(62, 2), _pair(6, "CONTINUOUS"),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "WINDOWS"), _pair(70, 0), _pair(62, 5), _pair(6, "CONTINUOUS"),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "OPENINGS"), _pair(70, 0), _pair(62, 6), _pair(6, "CONTINUOUS"),
        _pair(0, "LAYER"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLayerTableRecord"), _pair(2, "DIMENSIONS"), _pair(70, 0), _pair(62, 1), _pair(6, "CONTINUOUS"),
        _pair(0, "ENDTAB"),
        _pair(0, "TABLE"), _pair(2, "LTYPE"), _pair(70, 1),
        _pair(0, "LTYPE"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbLinetypeTableRecord"),
        _pair(2, "CONTINUOUS"), _pair(70, 0), _pair(3, "Solid line"),
        _pair(72, 65), _pair(73, 0), _pair(40, "0"),
        _pair(0, "ENDTAB"),
        _pair(0, "TABLE"), _pair(2, "STYLE"), _pair(70, 1),
        _pair(0, "STYLE"), _pair(100, "AcDbSymbolTableRecord"), _pair(100, "AcDbTextStyleTableRecord"),
        _pair(2, "STANDARD"), _pair(70, 0), _pair(40, "0"), _pair(41, "1"),
        _pair(50, "0"), _pair(71, 0), _pair(42, "2.5"), _pair(3, "txt"), _pair(4, ""),
        _pair(0, "ENDTAB"), _pair(0, "ENDSEC"),
        _pair(0, "SECTION"), _pair(2, "ENTITIES"),
    ]

    for segment in request.segments:
        x1, y1 = cad_point(segment.start_px)
        x2, y2 = cad_point(segment.end_px)
        chunks.extend([
            _pair(0, "LINE"), _pair(100, "AcDbEntity"), _pair(8, "DETECTED_WALL_DRAFT" if segment.source_detection_id else "WALLS"), _pair(100, "AcDbLine"),
            _pair(10, x1), _pair(20, y1), _pair(30, "0"),
            _pair(11, x2), _pair(21, y2), _pair(31, "0"),
        ])

    for room in request.rooms:
        chunks.extend([
            _pair(0, "LWPOLYLINE"), _pair(100, "AcDbEntity"), _pair(8, "ROOMS"), _pair(100, "AcDbPolyline"),
            _pair(90, len(room.vertices_px)), _pair(70, 1),
        ])
        for point in room.vertices_px:
            x, y = cad_point(point)
            chunks.extend([_pair(10, x), _pair(20, y)])

    for opening in request.openings:
        x1, y1 = cad_point(opening.start_px)
        x2, y2 = cad_point(opening.end_px)
        layer = {"door": "DOORS", "window": "WINDOWS", "unknown": "OPENINGS"}[opening.opening_type]
        chunks.extend([
            _pair(0, "LINE"), _pair(100, "AcDbEntity"), _pair(8, layer), _pair(100, "AcDbLine"),
            _pair(10, x1), _pair(20, y1), _pair(30, "0"),
            _pair(11, x2), _pair(21, y2), _pair(31, "0"),
        ])

    for dimension in request.dimensions:
        x1, y1 = cad_point(dimension.start_px)
        x2, y2 = cad_point(dimension.end_px)
        label_x, label_y = cad_point(dimension.label_px)
        chunks.extend([
            _pair(0, "LINE"), _pair(100, "AcDbEntity"), _pair(8, "DIMENSIONS"), _pair(100, "AcDbLine"),
            _pair(10, x1), _pair(20, y1), _pair(30, "0"),
            _pair(11, x2), _pair(21, y2), _pair(31, "0"),
        ])
        chunks.extend([
            _pair(0, "TEXT"), _pair(100, "AcDbEntity"), _pair(8, "DIMENSIONS"), _pair(100, "AcDbText"),
            _pair(10, label_x), _pair(20, label_y), _pair(30, "0"),
            _pair(40, "2.5"),
            _pair(1, _dxf_text(
                f"{dimension.label} {dimension.assumed_unit}"
                if dimension.unit_assumed and dimension.assumed_unit
                else dimension.label
            )),
            _pair(50, "0"), _pair(7, "STANDARD"),
        ])

    chunks.extend([_pair(0, "ENDSEC"), _pair(0, "EOF")])
    return "".join(chunks).encode("ascii")
