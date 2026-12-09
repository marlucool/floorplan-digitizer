from __future__ import annotations

import io
import math

import ezdxf
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from planline.api import app
from planline.dxf_export import (
    ManualGeometryDXFRequest,
    export_manual_geometry_dxf,
)


def entity_fields(pairs: list[tuple[str, str]], entity_index: int) -> dict[str, list[str]]:
    fields: dict[str, list[str]] = {}
    for code, value in pairs[entity_index + 1:]:
        if code == "0":
            break
        fields.setdefault(code, []).append(value)
    return fields


def entity_indices(pairs: list[tuple[str, str]], entity_type: str) -> list[int]:
    return [index for index, pair in enumerate(pairs) if pair == ("0", entity_type)]


def sample_request(**overrides) -> ManualGeometryDXFRequest:
    values = {
        "source_width": 200,
        "source_height": 100,
        "pixels_per_mm": 2,
        "segments": [
            {
                "id": "manual-wall-001",
                "start_px": {"x": 20, "y": 10},
                "end_px": {"x": 60, "y": 10},
            }
        ],
        "rooms": [
            {
                "id": "manual-room-001",
                "vertices_px": [
                    {"x": 20, "y": 20},
                    {"x": 80, "y": 20},
                    {"x": 80, "y": 70},
                    {"x": 20, "y": 70},
                ],
            }
        ],
    }
    values.update(overrides)
    return ManualGeometryDXFRequest(**values)


def test_dxf_contains_wall_lines_and_closed_room_polylines_in_mm() -> None:
    text = export_manual_geometry_dxf(sample_request()).decode("ascii")
    assert "$INSUNITS" in text
    assert "AC1015" in text
    assert "WALLS" in text
    assert "ROOMS" in text
    assert "LWPOLYLINE" in text
    assert "LINE" in text
    # Image y=10 in a 100px-high image maps to CAD y=45mm at 2px/mm.
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))
    line_index = pairs.index(("0", "LINE"))
    line = entity_fields(pairs, line_index)
    assert line["8"] == ["WALLS"]
    assert line["10"] == ["10"]
    assert line["20"] == ["45"]
    assert line["30"] == ["0"]
    assert line["11"] == ["30"]


def test_dxf_accepts_room_polygon_with_repeated_first_vertex() -> None:
    request = sample_request(
        segments=[],
        rooms=[{
            "id": "closed-room",
            "vertices_px": [
                {"x": 20, "y": 20},
                {"x": 80, "y": 20},
                {"x": 80, "y": 70},
                {"x": 20, "y": 70},
                {"x": 20, "y": 20},
            ],
        }],
    )

    exported = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(exported.splitlines()[0::2], exported.splitlines()[1::2]))
    polyline = entity_fields(pairs, pairs.index(("0", "LWPOLYLINE")))

    assert polyline["90"] == ["4"]
    assert polyline["70"] == ["1"]


def test_dxf_deduplicates_consecutive_and_explicit_closing_room_vertices() -> None:
    request = sample_request(
        segments=[],
        rooms=[{
            "id": "duplicate-room",
            "vertices_px": [
                {"x": 20, "y": 20},
                {"x": 80, "y": 20},
                {"x": 80, "y": 20},
                {"x": 80, "y": 70},
                {"x": 20, "y": 70},
                {"x": 20, "y": 20},
            ],
        }],
    )

    exported = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(exported.splitlines()[0::2], exported.splitlines()[1::2]))
    polyline = entity_fields(pairs, pairs.index(("0", "LWPOLYLINE")))

    assert polyline["90"] == ["4"]
    assert polyline["70"] == ["1"]


def test_dxf_rejects_dimension_annotation_without_review_attestation() -> None:
    values = {
        "source_width": 200,
        "source_height": 100,
        "pixels_per_mm": 2,
        "segments": [],
        "rooms": [],
        "dimensions": [{
            "id": "dimension-det-004",
            "reviewed": False,
            "label": "4200 mm",
            "value_mm": 4200,
            "axis": "x",
            "start_px": {"x": 20, "y": 15},
            "end_px": {"x": 180, "y": 15},
            "label_px": {"x": 100, "y": 30},
            "source_detection_id": "det-004",
        }],
    }
    with pytest.raises(ValidationError, match="must be explicitly reviewed"):
        ManualGeometryDXFRequest(**values)


def test_dxf_without_calibration_is_explicitly_unitless_and_flips_y() -> None:
    request = sample_request(pixels_per_mm=None, rooms=[])
    text = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))
    insunits = pairs.index(("9", "$INSUNITS"))
    assert pairs[insunits + 1] == ("70", "0")
    line = entity_fields(pairs, pairs.index(("0", "LINE")))
    assert line["20"] == ["90"]


def test_dxf_rejects_geometry_outside_source_bounds() -> None:
    with pytest.raises(ValidationError, match="inside the source image"):
        sample_request(segments=[{
            "id": "wall",
            "start_px": {"x": 20, "y": 10},
            "end_px": {"x": 201, "y": 10},
        }], rooms=[])


def test_dxf_rejects_excessive_total_polygon_vertices() -> None:
    points = [
        {
            "x": 100 + 80 * math.cos(index * 2 * math.pi / 1_000),
            "y": 50 + 40 * math.sin(index * 2 * math.pi / 1_000),
        }
        for index in range(1_000)
    ]
    rooms = [{"id": f"room-{index}", "vertices_px": points} for index in range(26)]
    with pytest.raises(ValidationError, match="25,000 geometry points"):
        sample_request(segments=[], rooms=rooms)


def test_dxf_rejects_non_finite_coordinates() -> None:
    with pytest.raises(ValidationError):
        sample_request(
            segments=[{
                "id": "wall-nan",
                "start_px": {"x": float("nan"), "y": 10},
                "end_px": {"x": 60, "y": 10},
            }],
            rooms=[],
        )


def test_dxf_normalises_duplicate_closing_room_vertex() -> None:
    request = sample_request(
        segments=[],
        rooms=[{
            "id": "room-duplicate-close",
            "vertices_px": [
                {"x": 20, "y": 20},
                {"x": 80, "y": 20},
                {"x": 80, "y": 70},
                {"x": 20, "y": 70},
                {"x": 20, "y": 20},
            ],
        }],
    )

    assert len(request.rooms[0].vertices_px) == 4


def test_dxf_rejects_overlapping_adjacent_room_edges() -> None:
    with pytest.raises(ValidationError, match="overlapping adjacent edges"):
        sample_request(
            segments=[],
            rooms=[{
                "id": "room-backtrack",
                "vertices_px": [
                    {"x": 20, "y": 20},
                    {"x": 80, "y": 20},
                    {"x": 40, "y": 20},
                    {"x": 40, "y": 70},
                    {"x": 20, "y": 70},
                ],
            }],
        )


def test_dxf_bounds_room_polygon_validation_cost() -> None:
    vertices = [
        {"x": 100 + 80 * math.cos(index * 2 * math.pi / 1001),
         "y": 50 + 40 * math.sin(index * 2 * math.pi / 1001)}
        for index in range(1001)
    ]
    with pytest.raises(ValidationError):
        sample_request(segments=[], rooms=[{"id": "oversized", "vertices_px": vertices}])


def test_dxf_rejects_zero_length_wall_and_self_intersecting_room() -> None:
    with pytest.raises(ValidationError, match="zero length"):
        sample_request(segments=[{
            "id": "wall",
            "start_px": {"x": 20, "y": 10},
            "end_px": {"x": 20, "y": 10},
        }], rooms=[])
    with pytest.raises(ValidationError, match="self-intersects"):
        sample_request(segments=[], rooms=[{
            "id": "bow-tie",
            "vertices_px": [
                {"x": 20, "y": 20},
                {"x": 80, "y": 70},
                {"x": 20, "y": 70},
                {"x": 80, "y": 20},
            ],
        }])


def test_export_dxf_endpoint_returns_downloadable_ascii_dxf() -> None:
    response = TestClient(app).post(
        "/api/export-dxf",
        json=sample_request().model_dump(mode="json"),
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/dxf")
    assert "attachment;" in response.headers["content-disposition"]
    assert b"LWPOLYLINE" in response.content
    assert response.content.endswith(b"0\nEOF\n")


def test_export_dxf_endpoint_rejects_empty_geometry() -> None:
    response = TestClient(app).post(
        "/api/export-dxf",
        json={
            "source_width": 200,
            "source_height": 100,
            "segments": [],
            "rooms": [],
        },
    )
    assert response.status_code == 422



def test_dxf_supports_independent_x_and_y_scales() -> None:
    request = sample_request(
        pixels_per_mm=None,
        pixels_per_mm_x=2,
        pixels_per_mm_y=4,
        segments=[{
            "id": "manual-horizontal",
            "start_px": {"x": 20, "y": 10},
            "end_px": {"x": 60, "y": 10},
        }],
        rooms=[],
    )
    text = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))
    line = entity_fields(pairs, pairs.index(("0", "LINE")))
    assert line["10"] == ["10"]  # 20 px / 2 px per mm
    assert line["20"] == ["22.5"]  # (100 - 10) px / 4 px per mm
    assert line["11"] == ["30"]
    assert line["21"] == ["22.5"]
    assert pairs[pairs.index(("9", "$INSUNITS")) + 1] == ("70", "4")


def test_dxf_separates_detected_wall_draft_from_manual_geometry() -> None:
    request = sample_request(
        segments=[
            {
                "id": "manual-wall-001",
                "start_px": {"x": 20, "y": 10},
                "end_px": {"x": 60, "y": 10},
            },
            {
                "id": "reconstructed-wall-0001",
                "start_px": {"x": 20, "y": 20},
                "end_px": {"x": 60, "y": 20},
                "source_detection_id": "wall-detection-001",
            },
        ],
        rooms=[],
    )
    text = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))
    line_layers = [
        entity_fields(pairs, index)["8"][0]
        for index in entity_indices(pairs, "LINE")
    ]
    assert line_layers == ["WALLS", "DETECTED_WALL_DRAFT"]
    assert "DETECTED_WALL_DRAFT" in text


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"pixels_per_mm_x": 2}, "Both X and Y scales"),
        ({"pixels_per_mm_y": 2}, "Both X and Y scales"),
        ({"pixels_per_mm": 2, "pixels_per_mm_x": 2, "pixels_per_mm_y": 2}, "either one uniform scale"),
    ],
)
def test_dxf_rejects_incomplete_or_mixed_axis_scales(overrides, message) -> None:
    values = {
        "source_width": 200,
        "source_height": 100,
        "segments": [{
            "id": "manual-wall-001",
            "start_px": {"x": 20, "y": 10},
            "end_px": {"x": 60, "y": 10},
        }],
        "rooms": [],
    }
    values.update(overrides)
    with pytest.raises(ValidationError, match=message):
        ManualGeometryDXFRequest(**values)


def test_dxf_exports_reviewed_openings_on_typed_layers() -> None:
    request = sample_request(
        segments=[],
        rooms=[],
        openings=[
            {
                "id": "manual-opening-001",
                "opening_type": "door",
                "start_px": {"x": 40, "y": 30},
                "end_px": {"x": 70, "y": 30},
                "source_detection_ids": ["det-001", "det-002"],
            },
            {
                "id": "manual-opening-002",
                "opening_type": "window",
                "start_px": {"x": 80, "y": 50},
                "end_px": {"x": 110, "y": 50},
                "source_detection_ids": ["det-003", "det-004"],
            },
        ],
    )
    text = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))

    assert ("2", "DOORS") in pairs
    assert ("2", "WINDOWS") in pairs
    assert pairs.count(("0", "LINE")) == 2
    door_line = entity_fields(pairs, entity_indices(pairs, "LINE")[0])
    window_line = entity_fields(pairs, entity_indices(pairs, "LINE")[1])
    assert door_line["8"] == ["DOORS"]
    assert window_line["8"] == ["WINDOWS"]


def test_dxf_rejects_zero_length_opening_marker() -> None:
    with pytest.raises(ValidationError, match="Opening .* zero length"):
        sample_request(
            segments=[],
            rooms=[],
            openings=[{
                "id": "manual-opening-001",
                "opening_type": "door",
                "start_px": {"x": 40, "y": 30},
                "end_px": {"x": 40, "y": 30},
                "source_detection_ids": ["det-001", "det-002"],
            }],
        )


def test_dxf_exports_reviewed_dimension_lines_and_text_on_dimensions_layer() -> None:
    request = sample_request(
        source_width=400,
        segments=[],
        rooms=[],
        dimensions=[{
            "id": "dimension-det-004",
            "reviewed": True,
            "label": "Ø 2685 mm",
            "value_mm": 2685,
            "axis": "x",
            "start_px": {"x": 110, "y": 15},
            "end_px": {"x": 290, "y": 15},
            "label_px": {"x": 200, "y": 30},
            "source_detection_id": "det-004",
        }],
    )
    text = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))

    assert ("2", "DIMENSIONS") in pairs
    assert pairs.count(("0", "LINE")) == 1
    assert pairs.count(("0", "TEXT")) == 1
    line = entity_fields(pairs, pairs.index(("0", "LINE")))
    text_entity = entity_fields(pairs, pairs.index(("0", "TEXT")))
    assert line["8"] == ["DIMENSIONS"]
    assert text_entity["8"] == ["DIMENSIONS"]
    assert ("1", "\\U+00D8 2685 mm") in pairs
    assert ("40", "2.5") in pairs


def test_dxf_rejects_invalid_reviewed_dimension_annotation() -> None:
    with pytest.raises(ValidationError, match="inside the source image"):
        sample_request(
            segments=[],
            rooms=[],
            dimensions=[{
                "id": "dimension-det-004",
            "reviewed": True,
                "label": "2685 mm",
                "value_mm": 2685,
                "axis": "x",
                "start_px": {"x": 110, "y": 15},
                "end_px": {"x": 201, "y": 15},
                "label_px": {"x": 220, "y": 30},
                "source_detection_id": "det-004",
            }],
        )
    with pytest.raises(ValidationError, match="zero length"):
        sample_request(
            segments=[],
            rooms=[],
            dimensions=[{
                "id": "dimension-det-004",
            "reviewed": True,
                "label": "2685 mm",
                "value_mm": 2685,
                "axis": "x",
                "start_px": {"x": 110, "y": 15},
                "end_px": {"x": 110, "y": 15},
                "label_px": {"x": 120, "y": 30},
                "source_detection_id": "det-004",
            }],
        )


def test_dxf_requires_metric_scale_for_reviewed_dimension_annotations() -> None:
    with pytest.raises(ValidationError, match="require a metric scale"):
        sample_request(
            pixels_per_mm=None,
            segments=[],
            rooms=[],
            dimensions=[{
                "id": "dimension-det-004",
            "reviewed": True,
                "label": "2685 mm",
                "value_mm": 2685,
                "axis": "x",
                "start_px": {"x": 110, "y": 15},
                "end_px": {"x": 190, "y": 15},
                "label_px": {"x": 150, "y": 30},
                "source_detection_id": "det-004",
            }],
        )


def test_dwg_capability_reports_missing_optional_converter(monkeypatch) -> None:
    from types import SimpleNamespace
    from planline import api

    monkeypatch.setattr(api, "odafc", SimpleNamespace(is_installed=lambda: False))
    response = TestClient(app).get("/api/dwg-capability")
    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["converter"] == "ODA File Converter"


def test_dwg_export_uses_oda_converter_and_returns_download(monkeypatch) -> None:
    from types import SimpleNamespace
    from planline import api

    conversion: dict[str, object] = {}

    def fake_convert(source, target, *, version, audit, replace):
        conversion["source"] = source.read_bytes()
        conversion["version"] = version
        conversion["audit"] = audit
        conversion["replace"] = replace
        target.write_bytes(b"AC1032\\nFAKE-DWG-CONTENT")

    monkeypatch.setattr(api, "odafc", SimpleNamespace(
        is_installed=lambda: True,
        convert=fake_convert,
        ODAFCNotInstalledError=RuntimeError,
    ))
    response = TestClient(app).post(
        "/api/export-dwg",
        json=sample_request().model_dump(mode="json"),
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/acad")
    assert "planline-reviewed-drawing.dwg" in response.headers["content-disposition"]
    assert response.content == b"AC1032\\nFAKE-DWG-CONTENT"
    assert b"WALLS" in conversion["source"]
    assert conversion["version"] == "R2018"
    assert conversion["audit"] is True
    assert conversion["replace"] is True


def test_dwg_export_returns_clear_message_when_converter_is_missing(monkeypatch) -> None:
    from types import SimpleNamespace
    from planline import api

    monkeypatch.setattr(api, "odafc", SimpleNamespace(is_installed=lambda: False))
    response = TestClient(app).post(
        "/api/export-dwg",
        json=sample_request().model_dump(mode="json"),
    )
    assert response.status_code == 503
    assert "ODA File Converter is not installed" in response.json()["detail"]


def test_generated_dxf_is_readable_by_ezdxf_and_preserves_typed_layers() -> None:
    request = sample_request(
        dimensions=[{
            "id": "dimension-det-004",
            "reviewed": True,
            "label": "2685 mm",
            "value_mm": 2685,
            "axis": "x",
            "start_px": {"x": 110, "y": 15},
            "end_px": {"x": 190, "y": 15},
            "label_px": {"x": 150, "y": 30},
            "source_detection_id": "det-004",
        }],
    )
    exported = export_manual_geometry_dxf(request).decode("ascii")
    document = ezdxf.read(io.StringIO(exported))
    modelspace = document.modelspace()
    auditor = document.audit()

    assert not auditor.errors, [str(error) for error in auditor.errors]
    assert document.dxfversion == "AC1015"
    assert document.layers.has_entry("WALLS")
    assert document.layers.has_entry("DIMENSIONS")
    dimension_lines = list(modelspace.query('LINE[layer=="DIMENSIONS"]'))
    dimension_text = list(modelspace.query('TEXT[layer=="DIMENSIONS"]'))
    assert len(dimension_lines) == 1
    assert len(dimension_text) == 1
    assert dimension_text[0].dxf.text == "2685 mm"

def test_dxf_adds_explicitly_assumed_drawing_unit_to_dimension_label() -> None:
    request = sample_request(
        segments=[],
        rooms=[],
        dimensions=[{
            "id": "dimension-det-004",
            "reviewed": True,
            "label": "4200",
            "value_mm": 4200,
            "axis": "x",
            "start_px": {"x": 20, "y": 15},
            "end_px": {"x": 180, "y": 15},
            "label_px": {"x": 100, "y": 30},
            "source_detection_id": "det-004",
            "unit_assumed": True,
            "assumed_unit": "mm",
        }],
    )
    text = export_manual_geometry_dxf(request).decode("ascii")
    pairs = list(zip(text.splitlines()[0::2], text.splitlines()[1::2]))
    text_index = pairs.index(("0", "TEXT"))
    text_entity = entity_fields(pairs, text_index)

    # The annotation now carries the explicit drawing-unit declaration while
    # the calibrated DXF header still declares millimetre coordinates.
    assert text_entity["1"] == ["4200 mm"]
    insunits = pairs.index(("9", "$INSUNITS"))
    assert pairs[insunits + 1] == ("70", "4")
    assert "Metric coordinates are millimetres" in text


@pytest.mark.parametrize(
    ("unit_assumed", "assumed_unit", "message"),
    [
        (True, None, "does not identify it"),
        (False, "mm", "without assumption provenance"),
    ],
)
def test_dxf_requires_consistent_assumed_unit_provenance(
    unit_assumed: bool,
    assumed_unit: str | None,
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        sample_request(
            segments=[],
            rooms=[],
            dimensions=[{
                "id": "dimension-det-004",
            "reviewed": True,
                "label": "4200",
                "value_mm": 4200,
                "axis": "x",
                "start_px": {"x": 20, "y": 15},
                "end_px": {"x": 180, "y": 15},
                "label_px": {"x": 100, "y": 30},
                "source_detection_id": "det-004",
                "unit_assumed": unit_assumed,
                "assumed_unit": assumed_unit,
            }],
        )
