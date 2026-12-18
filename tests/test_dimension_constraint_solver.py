from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from planline import api
from planline.constraint_solver import (
    DimensionConstraintGraphRequest,
    solve_dimension_constraints,
)


def constraint(
    identifier: str,
    start: str,
    end: str,
    value: str | None,
    *,
    axis: str = "x",
    verified: bool = True,
    direction: str = "forward",
) -> dict:
    return {
        "id": identifier,
        "start_node": start,
        "end_node": end,
        "axis": axis,
        "value_mm": value,
        "verified": verified,
        "direction": direction,
    }


def test_solves_x_chain_without_claiming_the_unmeasured_y_axis_is_consistent():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("ab", "A", "B", "3000"),
            constraint("bc", "B", "C", "4500"),
            constraint("cd", "C", "D", "2500"),
            constraint("ad", "A", "D", "10000"),
        ]
    )

    result = solve_dimension_constraints(request)

    assert result["status"] == "needs_review"
    assert result["underconstrained_axes"] == []
    assert result["not_evaluated_axes"] == ["y"]
    assert result["axes"]["x"]["status"] == "consistent"
    assert result["axes"]["y"]["status"] == "not_evaluated"
    assert result["axes"]["y"]["evaluated"] is False
    assert result["axes"]["x"]["coordinates_mm_relative"] == {
        "A": "0", "B": "3000", "C": "7500", "D": "10000"
    }
    assert result["conflicts"] == []
    assert result["geometry_modified"] is False


def test_reports_conflicting_overall_measurement_with_cycle_residual():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("ab", "A", "B", "3000"),
            constraint("bc", "B", "C", "4500"),
            constraint("ac", "A", "C", "8000"),
        ]
    )

    result = solve_dimension_constraints(request)

    assert result["status"] == "contradiction"
    assert result["axes"]["x"]["conflicts"]
    conflict = result["axes"]["x"]["conflicts"][0]
    assert Decimal(conflict["absolute_residual_mm"]) == Decimal("500")


def test_proposes_one_missing_span_only_when_an_independent_path_connects_its_ends():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("ab", "A", "B", None, verified=False),
            constraint("ac", "A", "C", "7500"),
            constraint("bc", "B", "C", "4500", direction="forward"),
        ]
    )

    result = solve_dimension_constraints(request)

    proposal = next(item for item in result["proposals"] if item["constraint_id"] == "ab")
    assert result["status"] == "needs_review"
    assert proposal["available"] is True
    assert proposal["candidate_value_mm"] == "3000"
    assert proposal["supporting_constraint_ids"] == ["ac", "bc"]
    assert proposal["requires_confirmation"] is True


def test_does_not_use_unverified_numeric_measurement_to_place_nodes():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("ab", "A", "B", "3000", verified=False),
        ]
    )

    result = solve_dimension_constraints(request)

    assert result["status"] == "needs_review"
    assert result["axes"]["x"]["coordinates_mm_relative"] == {}
    assert result["unresolved_constraint_ids"] == ["ab"]
    assert result["unverified_constraint_ids"] == ["ab"]
    assert result["underconstrained_axes"] == ["x"]


def test_small_verified_span_is_not_rejected_by_cycle_tolerance():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("missing-ab", "A", "B", None, verified=False),
            constraint("evidence-ab", "A", "B", "0.3"),
        ],
        tolerance_mm=Decimal("0.5"),
    )

    result = solve_dimension_constraints(request)
    proposal = next(item for item in result["proposals"] if item["constraint_id"] == "missing-ab")

    assert proposal["available"] is True
    assert proposal["candidate_value_mm"] == "0.3"
    assert proposal["supporting_constraint_ids"] == ["evidence-ab"]


def test_every_axis_reports_known_nodes_without_measurement_as_underconstrained():
    # Explicit shared nodes are expected to have both X and Y coordinates.
    # Axis-specific wall-face IDs are deliberately not added to this inventory.
    request = DimensionConstraintGraphRequest(
        nodes=["A", "B"],
        constraints=[constraint("x-only", "A", "B", "3000", axis="x")],
    )

    result = solve_dimension_constraints(request)

    assert result["axes"]["x"]["underconstrained"] is False
    assert result["axes"]["y"]["underconstrained"] is True
    assert result["underconstrained_axes"] == ["y"]
    assert result["axes"]["y"]["coordinates_mm_relative"] == {}


def test_reports_disconnected_components_as_underconstrained():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("ab", "A", "B", "3000"),
            constraint("cd", "C", "D", "4000"),
        ]
    )

    result = solve_dimension_constraints(request)

    assert result["status"] == "needs_review"
    assert result["axes"]["x"]["underconstrained"] is True
    assert result["axes"]["x"]["components"] == [
        {"id": "x-001", "nodes": ["A", "B"]},
        {"id": "x-002", "nodes": ["C", "D"]},
    ]


def test_single_declared_shared_node_without_an_axis_measurement_is_underconstrained():
    request = DimensionConstraintGraphRequest(
        nodes=["shared-point"],
        constraints=[constraint("x-span", "shared-point", "x-face", "3000", axis="x")],
    )

    result = solve_dimension_constraints(request)

    assert result["axes"]["x"]["underconstrained"] is False
    assert result["axes"]["y"]["underconstrained"] is True
    assert result["underconstrained_axes"] == ["y"]
    assert result["axes"]["y"]["coordinates_mm_relative"] == {}


def test_solves_x_and_y_coordinates_independently_and_respects_direction():
    request = DimensionConstraintGraphRequest(
        nodes=["A", "B", "C"],
        constraints=[
            constraint("x1", "A", "B", "3000", axis="x"),
            constraint("x2", "B", "C", "2000", axis="x", direction="reverse"),
            constraint("y1", "A", "C", "4000", axis="y"),
        ]
    )

    result = solve_dimension_constraints(request)

    assert result["axes"]["x"]["coordinates_mm_relative"] == {
        "A": "0", "B": "3000", "C": "1000"
    }
    assert result["axes"]["y"]["coordinates_mm_relative"] == {"A": "0", "C": "4000"}
    assert result["status"] == "needs_review"
    assert result["underconstrained_axes"] == ["y"]


def test_api_endpoint_returns_graph_diagnostics_without_touching_drawing_geometry():
    response = TestClient(api.app).post(
        "/api/solve-dimension-constraints",
        json={
            "constraints": [
                constraint("ab", "A", "B", "3000"),
                constraint("bc", "B", "C", "4500"),
                constraint("ac", "A", "C", "7500"),
            ]
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "needs_review"
    assert payload["underconstrained_axes"] == []
    assert payload["not_evaluated_axes"] == ["y"]
    assert payload["axes"]["x"]["status"] == "consistent"
    assert payload["axes"]["y"]["status"] == "not_evaluated"
    assert payload["geometry_modified"] is False
    assert payload["available_proposal_count"] == 0


@pytest.mark.parametrize(
    "constraints",
    [
        [constraint("bad", "A", "A", "1000")],
        [constraint("bad", "A", "B", "0")],
        [constraint("bad", "A", "B", None, verified=True)],
        [constraint("bad", "A", "B", "1000000001")],
        [constraint("bad", "A", "B", "1.1234567891")],
        [
            constraint("same", "A", "B", "1000"),
            constraint("same", "B", "C", "2000"),
        ],
    ],
)
def test_rejects_invalid_constraint_graphs(constraints):
    request = TestClient(api.app).post(
        "/api/solve-dimension-constraints",
        json={"constraints": constraints},
    )
    assert request.status_code == 422


@pytest.mark.parametrize("tolerance", ["-0.1", "1000000.000001", "1.1234567"])
def test_rejects_out_of_range_or_over_precision_graph_tolerance(tolerance):
    response = TestClient(api.app).post(
        "/api/solve-dimension-constraints",
        json={
            "constraints": [constraint("ab", "A", "B", "3000")],
            "tolerance_mm": tolerance,
        },
    )
    assert response.status_code == 422


def test_does_not_propose_missing_span_from_a_contradictory_graph():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("ab", "A", "B", "3000"),
            constraint("bc", "B", "C", "4500"),
            constraint("ac", "A", "C", "8000"),
            constraint("ac-missing", "A", "C", None, verified=False),
        ]
    )

    result = solve_dimension_constraints(request)

    proposal = next(item for item in result["proposals"] if item["constraint_id"] == "ac-missing")
    assert result["status"] == "contradiction"
    assert proposal["available"] is False
    assert proposal["candidate_value_mm"] is None
    assert "contradiction" in proposal["reason"]

def test_imported_wall_face_endpoints_remain_axis_specific_without_shared_node_leakage():
    request = DimensionConstraintGraphRequest(
        constraints=[
            constraint("x-span", "wall-left:x+", "wall-right:x-", "3000", axis="x"),
            constraint("y-span", "wall-top:y+", "wall-bottom:y-", "4200", axis="y"),
        ]
    )

    result = solve_dimension_constraints(request)

    assert result["status"] == "consistent"
    assert result["axes"]["x"]["coordinates_mm_relative"] == {
        "wall-left:x+": "0",
        "wall-right:x-": "3000",
    }
    # Coordinates are relative to the lexicographically first node in
    # each connected component; the lower wall endpoint is the Y-axis origin.
    assert result["axes"]["y"]["coordinates_mm_relative"] == {
        "wall-bottom:y-": "0",
        "wall-top:y+": "-4200",
    }
    assert result["axes"]["x"]["underconstrained"] is False
    assert result["axes"]["y"]["underconstrained"] is False
