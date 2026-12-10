from __future__ import annotations

import pytest
from pydantic import ValidationError
from fastapi.testclient import TestClient

from planline.api import app
from planline import reconstruction
from planline.reconstruction import WallReconstructionRequest, reconstruct_wall_edges


def detection(item_id: str, kind: str, box: tuple[float, float, float, float]) -> dict:
    x1, y1, x2, y2 = box
    return {
        "id": item_id,
        "class_name": kind,
        "confidence": 0.95,
        "bbox": {
            "x1": x1, "y1": y1, "x2": x2, "y2": y2,
            "width": x2 - x1, "height": y2 - y1,
        },
    }


def sample_request(**overrides) -> WallReconstructionRequest:
    values = {
        "source_width": 220,
        "source_height": 220,
        "source_page_index": 1,
        "detections": [
            detection("value-x", "dimension_value", (75, 31, 125, 49)),
            detection("line-x", "dimension_line", (20, 54, 180, 58)),
            detection("wall-left", "wall", (10, 60, 20, 180)),
            detection("wall-right", "wall", (180, 60, 190, 180)),
            detection("value-y", "dimension_value", (31, 75, 49, 125)),
            detection("line-y", "dimension_line", (54, 20, 58, 180)),
            detection("wall-top", "wall", (60, 10, 180, 20)),
            detection("wall-bottom", "wall", (60, 180, 180, 190)),
        ],
        "dimensions": [
            {
                "detection_id": "value-x",
                "raw_text": "4000 mm",
                "text_verified": True,
                "association_confirmed": True,
                "dimension_line_id": "line-x",
                "wall_ids": ["wall-left", "wall-right"],
            },
            {
                "detection_id": "value-y",
                "raw_text": "4000 mm",
                "text_verified": True,
                "association_confirmed": True,
                "dimension_line_id": "line-y",
                "wall_ids": ["wall-top", "wall-bottom"],
            },
        ],
    }
    values.update(overrides)
    return WallReconstructionRequest(**values)


def test_reconstruction_rejects_non_finite_confidence_and_scale_tolerance() -> None:
    values = sample_request().model_dump()
    values["detections"][0]["confidence"] = float("nan")
    with pytest.raises(ValidationError):
        WallReconstructionRequest(**values)

    with pytest.raises(ValidationError):
        sample_request(scale_consistency_percent=float("nan"))


def test_opening_candidate_wall_limit_preserves_valid_pairs_at_boundary() -> None:
    valid_pair = [
        reconstruction.ReconstructionDetection(
            id="opening-left",
            class_name="wall",
            confidence=0.9,
            bbox={"x1": 0.0, "y1": 0.0, "x2": 100.0, "y2": 10.0},
        ),
        reconstruction.ReconstructionDetection(
            id="opening-right",
            class_name="wall",
            confidence=0.9,
            bbox={"x1": 700.0, "y1": 0.0, "x2": 800.0, "y2": 10.0},
        ),
    ]

    def filler_walls(count: int) -> list[reconstruction.ReconstructionDetection]:
        return [
            reconstruction.ReconstructionDetection(
                id=f"filler-{index}",
                class_name="wall",
                confidence=0.9,
                bbox={
                    "x1": 5000.0, "y1": 5000.0 + index * 200.0,
                    "x2": 5010.0, "y2": 5100.0 + index * 200.0,
                },
            )
            for index in range(count)
        ]

    at_limit = valid_pair + filler_walls(reconstruction._MAX_OPENING_CANDIDATE_WALLS - 2)
    over_limit = valid_pair + filler_walls(reconstruction._MAX_OPENING_CANDIDATE_WALLS - 1)

    candidates = reconstruction._opening_candidates(at_limit, 1.0, 1.0)
    assert len(candidates) == 1
    assert candidates[0]["wall_ids"] == ["opening-left", "opening-right"]
    assert reconstruction._opening_candidates(over_limit, 1.0, 1.0) == []


def test_reconstructs_editable_wall_faces_from_both_confirmed_axes() -> None:
    result = reconstruct_wall_edges(sample_request())
    assert result["status"] == "draft"
    assert result["scale"]["pixels_per_mm_x"] == pytest.approx(0.04)
    assert result["scale"]["pixels_per_mm_y"] == pytest.approx(0.04)
    assert result["wall_regions_used"] == 4
    assert len(result["segments"]) == 8
    assert all(item["created_by_reconstruction"] for item in result["segments"])
    assert {item["source_page_index"] for item in result["segments"]} == {1}
    assert {item["source_detection_id"] for item in result["segments"]} == {
        "wall-left", "wall-right", "wall-top", "wall-bottom"
    }
    assert "doors" in " ".join(result["warnings"]).lower()


def test_unverified_or_unassociated_dimensions_do_not_constrain_geometry() -> None:
    request = sample_request(dimensions=[
        {
            "detection_id": "value-x",
            "raw_text": "4000 mm",
            "text_verified": True,
            "association_confirmed": False,
            "dimension_line_id": "line-x",
            "wall_ids": ["wall-left", "wall-right"],
        },
        {
            "detection_id": "value-y",
            "raw_text": "4000 mm",
            "text_verified": False,
            "association_confirmed": True,
            "dimension_line_id": "line-y",
            "wall_ids": ["wall-top", "wall-bottom"],
        },
    ])
    with pytest.raises(ValueError, match="Verify at least one dimension"):
        reconstruct_wall_edges(request)


def test_metric_reconstruction_requires_confirmed_dimensions_on_both_axes() -> None:
    request = sample_request(dimensions=[
        {
            "detection_id": "value-x",
            "raw_text": "4000 mm",
            "text_verified": True,
            "association_confirmed": True,
            "dimension_line_id": "line-x",
            "wall_ids": ["wall-left", "wall-right"],
        }
    ])
    with pytest.raises(ValueError, match="Y scale"):
        reconstruct_wall_edges(request)


def test_rejects_ambiguous_or_unreadable_verified_dimension_text() -> None:
    dimensions = sample_request().dimensions
    dimensions[0].raw_text = "4000"
    request = sample_request(dimensions=[item.model_dump() for item in dimensions])
    with pytest.raises(ValueError, match="unit is not written"):
        reconstruct_wall_edges(request)


def test_rejects_dimension_association_that_does_not_match_candidate_geometry() -> None:
    request = sample_request(dimensions=[
        {
            "detection_id": "value-x",
            "raw_text": "4000 mm",
            "text_verified": True,
            "association_confirmed": True,
            "dimension_line_id": "line-x",
            "wall_ids": ["wall-left", "wall-top"],
        },
        {
            "detection_id": "value-y",
            "raw_text": "4000 mm",
            "text_verified": True,
            "association_confirmed": True,
            "dimension_line_id": "line-y",
            "wall_ids": ["wall-top", "wall-bottom"],
        },
    ])
    with pytest.raises(ValueError, match="no longer matches"):
        reconstruct_wall_edges(request)


def test_conflicting_confirmed_dimensions_on_same_axis_block_reconstruction(monkeypatch) -> None:
    request = sample_request(
        detections=[
            *[item.model_dump() for item in sample_request().detections],
            detection("value-x2", "dimension_value", (70, 31, 120, 49)),
            detection("line-x2", "dimension_line", (20, 54, 180, 58)),
            detection("wall-inner-left", "wall", (60, 60, 70, 180)),
            detection("wall-inner-right", "wall", (130, 60, 140, 180)),
        ],
        dimensions=[
            {
                "detection_id": "value-x",
                "raw_text": "4000 mm",
                "text_verified": True,
                "association_confirmed": True,
                "dimension_line_id": "line-x",
                "wall_ids": ["wall-left", "wall-right"],
            },
            {
                "detection_id": "value-x2",
                "raw_text": "5000 mm",
                "text_verified": True,
                "association_confirmed": True,
                "dimension_line_id": "line-x2",
                "wall_ids": ["wall-inner-left", "wall-inner-right"],
            },
            {
                "detection_id": "value-y",
                "raw_text": "4000 mm",
                "text_verified": True,
                "association_confirmed": True,
                "dimension_line_id": "line-y",
                "wall_ids": ["wall-top", "wall-bottom"],
            },
        ],
    )

    # Isolate the scale-consistency gate with two valid candidate spans whose
    # independently confirmed labels imply incompatible X-axis scales.
    monkeypatch.setattr(reconstruction, "associate_dimensions", lambda _detections: [
        {
            "dimension_value_id": "value-x",
            "candidate_lines": [{
                "dimension_line_id": "line-x",
                "orientation": "horizontal",
                "wall_spans": [{"wall_ids": ["wall-left", "wall-right"], "span_px": 160, "assignment_score": 0.9}],
            }],
        },
        {
            "dimension_value_id": "value-x2",
            "candidate_lines": [{
                "dimension_line_id": "line-x2",
                "orientation": "horizontal",
                "wall_spans": [{"wall_ids": ["wall-inner-left", "wall-inner-right"], "span_px": 70, "assignment_score": 0.8}],
            }],
        },
        {
            "dimension_value_id": "value-y",
            "candidate_lines": [{
                "dimension_line_id": "line-y",
                "orientation": "vertical",
                "wall_spans": [{"wall_ids": ["wall-top", "wall-bottom"], "span_px": 160, "assignment_score": 0.9}],
            }],
        },
    ])

    with pytest.raises(ValueError, match="dimensions disagree"):
        reconstruct_wall_edges(request)


def test_reconstruction_endpoint_returns_a_reviewable_wall_draft() -> None:
    response = TestClient(app).post(
        "/api/reconstruct-wall-draft",
        json=sample_request().model_dump(mode="json"),
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "draft"
    assert payload["scale"]["pixels_per_mm_x"] == pytest.approx(0.04)
    assert payload["junction_tolerance_px"] == 2.0
    assert isinstance(payload["junction_candidates"], list)
    assert len(payload["segments"]) == 8


def test_reconstruction_endpoint_rejects_missing_axis_measurement() -> None:
    request = sample_request(dimensions=[
        {
            "detection_id": "value-x",
            "raw_text": "4000 mm",
            "text_verified": True,
            "association_confirmed": True,
            "dimension_line_id": "line-x",
            "wall_ids": ["wall-left", "wall-right"],
        }
    ])
    response = TestClient(app).post(
        "/api/reconstruct-wall-draft",
        json=request.model_dump(mode="json"),
    )
    assert response.status_code == 422
    assert "Y scale" in response.json()["detail"]

def test_reconstruction_rejects_reusing_one_dimension_value_for_multiple_spans() -> None:
    dimensions = [item.model_dump() for item in sample_request().dimensions]
    dimensions[1]["detection_id"] = "value-x"
    with pytest.raises(ValueError, match="can only be used once"):
        sample_request(dimensions=dimensions)


def test_reconstruction_rejects_dimension_entry_that_is_not_a_value_detection() -> None:
    dimensions = [item.model_dump() for item in sample_request().dimensions]
    dimensions[0]["detection_id"] = "wall-left"
    with pytest.raises(ValueError, match="dimension-value detection"):
        sample_request(dimensions=dimensions)

def test_junction_candidates_report_nearby_endpoints_without_snapping_geometry() -> None:
    segments = [
        {
            "id": "edge-a",
            "source_detection_id": "wall-a",
            "start_px": {"x": 0, "y": 0},
            "end_px": {"x": 10, "y": 0},
        },
        {
            "id": "edge-b",
            "source_detection_id": "wall-b",
            "start_px": {"x": 11, "y": 1},
            "end_px": {"x": 10, "y": 10},
        },
    ]
    before = [
        (dict(item["start_px"]), dict(item["end_px"]))
        for item in segments
    ]
    junctions = reconstruction._junction_candidates(segments, tolerance_px=2.0)
    assert len(junctions) == 1
    assert junctions[0]["source_detection_ids"] == ["wall-a", "wall-b"]
    assert set(junctions[0]["segment_ids"]) == {"edge-a", "edge-b"}
    assert junctions[0]["status"] == "candidate_requires_review"
    assert junctions[0]["review_status"] == "pending"
    assert junctions[0]["endpoints"] == [
        {
            "segment_id": "edge-a",
            "endpoint": "end_px",
            "original_point_px": {"x": 10.0, "y": 0.0},
        },
        {
            "segment_id": "edge-b",
            "endpoint": "start_px",
            "original_point_px": {"x": 11.0, "y": 1.0},
        },
    ]
    assert [
        (item["start_px"], item["end_px"])
        for item in segments
    ] == before

    same_wall = [
        {**segments[0], "id": "same-a"},
        {**segments[0], "id": "same-b"},
    ]
    assert reconstruction._junction_candidates(same_wall, tolerance_px=2.0) == []



def test_junction_candidates_do_not_merge_transitive_endpoint_chains() -> None:
    segments = [
        {
            "id": "edge-a",
            "source_detection_id": "wall-a",
            "start_px": {"x": 0, "y": 0},
            "end_px": {"x": 0, "y": 100},
        },
        {
            "id": "edge-b",
            "source_detection_id": "wall-b",
            "start_px": {"x": 1, "y": 0},
            "end_px": {"x": 100, "y": 100},
        },
        {
            "id": "edge-c",
            "source_detection_id": "wall-c",
            "start_px": {"x": 2, "y": 0},
            "end_px": {"x": 200, "y": 100},
        },
    ]

    candidates = reconstruction._junction_candidates(segments, tolerance_px=1.1)

    assert len(candidates) == 2
    assert [item["source_detection_ids"] for item in candidates] == [
        ["wall-a", "wall-b"],
        ["wall-b", "wall-c"],
    ]
    assert all(item["endpoint_count"] == 2 for item in candidates)


def test_opening_candidates_report_aligned_wall_gaps_without_classifying_them() -> None:
    walls = [
        reconstruction.ReconstructionDetection(
            id="det-001", class_name="wall", confidence=0.95,
            bbox={"x1": 10, "y1": 50, "x2": 100, "y2": 60},
        ),
        reconstruction.ReconstructionDetection(
            id="det-002", class_name="wall", confidence=0.93,
            bbox={"x1": 160, "y1": 50, "x2": 250, "y2": 60},
        ),
    ]

    candidates = reconstruction._opening_candidates(
        walls, pixels_per_mm_x=0.05, pixels_per_mm_y=0.05
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["wall_ids"] == ["det-001", "det-002"]
    assert candidate["axis"] == "x"
    assert candidate["start_px"] == {"x": 100.0, "y": 55.0}
    assert candidate["end_px"] == {"x": 160.0, "y": 55.0}
    assert candidate["width_mm"] == 1200.0
    assert candidate["status"] == "candidate_requires_review"
    assert candidate["review_status"] == "pending"


def test_opening_candidates_ignore_gaps_blocked_by_an_intervening_wall() -> None:
    walls = [
        reconstruction.ReconstructionDetection(
            id="det-001", class_name="wall", confidence=0.95,
            bbox={"x1": 10, "y1": 50, "x2": 100, "y2": 60},
        ),
        reconstruction.ReconstructionDetection(
            id="det-002", class_name="wall", confidence=0.90,
            bbox={"x1": 120, "y1": 50, "x2": 140, "y2": 60},
        ),
        reconstruction.ReconstructionDetection(
            id="det-003", class_name="wall", confidence=0.93,
            bbox={"x1": 160, "y1": 50, "x2": 250, "y2": 60},
        ),
    ]

    candidates = reconstruction._opening_candidates(
        walls, pixels_per_mm_x=0.05, pixels_per_mm_y=0.05
    )

    assert candidates == []


@pytest.mark.parametrize(
    "boxes",
    [
        [
            (10, 50, 100, 60),
            (160, 50, 250, 60),
            (125, 40, 135, 70),
        ],
        [
            (50, 10, 60, 100),
            (50, 160, 60, 250),
            (40, 125, 70, 135),
        ],
    ],
)
def test_opening_candidates_ignore_gaps_crossed_by_perpendicular_walls(boxes) -> None:
    walls = [
        reconstruction.ReconstructionDetection(
            id=f"det-{index:03d}",
            class_name="wall",
            confidence=0.95,
            bbox={"x1": x1, "y1": y1, "x2": x2, "y2": y2},
        )
        for index, (x1, y1, x2, y2) in enumerate(boxes, start=1)
    ]

    candidates = reconstruction._opening_candidates(
        walls, pixels_per_mm_x=0.05, pixels_per_mm_y=0.05
    )

    assert candidates == []


def test_opening_candidates_support_vertical_wall_gaps() -> None:
    walls = [
        reconstruction.ReconstructionDetection(
            id="det-001", class_name="wall", confidence=0.95,
            bbox={"x1": 50, "y1": 10, "x2": 60, "y2": 100},
        ),
        reconstruction.ReconstructionDetection(
            id="det-002", class_name="wall", confidence=0.93,
            bbox={"x1": 50, "y1": 160, "x2": 60, "y2": 250},
        ),
    ]

    candidates = reconstruction._opening_candidates(
        walls, pixels_per_mm_x=0.05, pixels_per_mm_y=0.05
    )

    assert len(candidates) == 1
    assert candidates[0]["axis"] == "y"
    assert candidates[0]["start_px"] == {"x": 55.0, "y": 100.0}
    assert candidates[0]["end_px"] == {"x": 55.0, "y": 160.0}
    assert candidates[0]["width_mm"] == 1200.0

def test_reconstruction_uses_explicit_drawing_unit_for_unitless_verified_dimensions() -> None:
    dimensions = [item.model_dump() for item in sample_request().dimensions]
    for item in dimensions:
        item["raw_text"] = "4000"
    request = sample_request(dimensions=dimensions, default_unit="mm")

    result = reconstruct_wall_edges(request)

    assert result["scale"]["pixels_per_mm_x"] == pytest.approx(0.04)
    assert result["scale"]["pixels_per_mm_y"] == pytest.approx(0.04)
    assert all(item["unit"] == "mm" for item in result["measurements"])
    assert all(item["unit_assumed"] is True for item in result["measurements"])
    assert any("explicitly selected drawing-wide default unit" in warning for warning in result["warnings"])


def test_reconstruction_does_not_use_drawing_unit_to_resolve_ambiguous_number() -> None:
    dimensions = [item.model_dump() for item in sample_request().dimensions]
    dimensions[0]["raw_text"] = "4.000"
    request = sample_request(dimensions=dimensions, default_unit="mm")

    with pytest.raises(ValueError, match="decimal or a thousands separator"):
        reconstruct_wall_edges(request)
