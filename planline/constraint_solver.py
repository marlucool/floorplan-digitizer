"""Graph-based solving for reviewer-verified architectural dimensions.

Only verified measurements contribute to the coordinate graph. The solver
checks cycle consistency, reports disconnected components and proposes a
missing span only when its endpoints are already related by an independent,
verified path. It never edits drawing geometry or marks a proposal verified.
"""
from __future__ import annotations

from collections import deque
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Axis = Literal["x", "y"]
Direction = Literal["forward", "reverse"]


class DimensionConstraint(BaseModel):
    """One reviewed measurement between two named endpoints on one axis."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=80)
    start_node: str = Field(min_length=1, max_length=80)
    end_node: str = Field(min_length=1, max_length=80)
    axis: Axis
    value_mm: Decimal | None = Field(
        default=None,
        gt=0,
        le=Decimal("1000000000"),
        max_digits=24,
        decimal_places=9,
    )
    verified: bool = False
    direction: Direction = "forward"

    @model_validator(mode="after")
    def validate_constraint(self) -> "DimensionConstraint":
        if self.start_node == self.end_node:
            raise ValueError("A dimension constraint must connect two different nodes.")
        if self.value_mm is not None and (
            not self.value_mm.is_finite() or self.value_mm <= 0
        ):
            raise ValueError("value_mm must be a positive finite value.")
        if self.verified and self.value_mm is None:
            raise ValueError("A constraint without value_mm cannot be verified.")
        return self


class DimensionConstraintGraphRequest(BaseModel):
    """A set of explicitly reviewed endpoint-to-endpoint dimensions."""

    model_config = ConfigDict(extra="forbid")

    constraints: list[DimensionConstraint] = Field(min_length=1, max_length=500)
    nodes: list[str] = Field(default_factory=list, max_length=1000)
    tolerance_mm: Decimal = Field(
        default=Decimal("0.5"),
        ge=0,
        le=Decimal("1000000"),
        max_digits=15,
        decimal_places=6,
    )

    @model_validator(mode="after")
    def validate_graph(self) -> "DimensionConstraintGraphRequest":
        if not self.tolerance_mm.is_finite():
            raise ValueError("tolerance_mm must be finite.")
        identifiers = [item.id for item in self.constraints]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Constraint IDs must be unique.")
        self.nodes = [node.strip() for node in self.nodes]
        if any(not node for node in self.nodes):
            raise ValueError("Node IDs cannot be empty.")
        if len(self.nodes) != len(set(self.nodes)):
            raise ValueError("Node IDs must be unique.")
        return self


def _decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def _verified_path(
    adjacency: dict[str, list[tuple[str, Decimal, str]]],
    start: str,
    end: str,
) -> tuple[list[str], Decimal] | None:
    """Return one deterministic verified path and its signed start-to-end sum."""
    parents: dict[str, tuple[str, str, Decimal] | None] = {start: None}
    queue: deque[str] = deque([start])
    while queue and end not in parents:
        current = queue.popleft()
        for neighbour, delta, constraint_id in adjacency[current]:
            if neighbour in parents:
                continue
            parents[neighbour] = (current, constraint_id, delta)
            queue.append(neighbour)
    if end not in parents:
        return None

    path: list[str] = []
    path_value = Decimal(0)
    current = end
    while parents[current] is not None:
        previous, constraint_id, delta = parents[current]
        path.append(constraint_id)
        path_value += delta
        current = previous
    path.reverse()
    return path, path_value


def _solve_axis(
    axis: Axis,
    constraints: list[DimensionConstraint],
    tolerance: Decimal,
    declared_nodes: list[str],
) -> dict[str, Any]:
    axis_constraints = [item for item in constraints if item.axis == axis]
    # An explicit node inventory lets callers request complete X/Y coverage.
    # Without one, only endpoints represented by this axis are evaluated.
    nodes = sorted(
        set(declared_nodes)
        | {
            node
            for item in axis_constraints
            for node in (item.start_node, item.end_node)
        }
    )
    adjacency: dict[str, list[tuple[str, Decimal, str]]] = {node: [] for node in nodes}
    unverified_ids: list[str] = []
    unresolved_ids: list[str] = []

    for item in axis_constraints:
        if not item.verified or item.value_mm is None:
            unresolved_ids.append(item.id)
            if not item.verified:
                unverified_ids.append(item.id)
            continue
        signed_delta = item.value_mm if item.direction == "forward" else -item.value_mm
        adjacency[item.start_node].append((item.end_node, signed_delta, item.id))
        adjacency[item.end_node].append((item.start_node, -signed_delta, item.id))

    for edges in adjacency.values():
        edges.sort(key=lambda edge: (edge[0], edge[2]))

    coordinates: dict[str, Decimal] = {}
    component_by_node: dict[str, int] = {}
    components: list[list[str]] = []
    conflicts_by_key: dict[tuple[str, str, str], dict[str, str]] = {}

    for root in nodes:
        if root in coordinates:
            continue
        component_index = len(components)
        coordinates[root] = Decimal(0)
        component_by_node[root] = component_index
        queue: deque[str] = deque([root])
        component_nodes: list[str] = []

        while queue:
            current = queue.popleft()
            component_nodes.append(current)
            for neighbour, delta, constraint_id in adjacency[current]:
                expected = coordinates[current] + delta
                if neighbour not in coordinates:
                    coordinates[neighbour] = expected
                    component_by_node[neighbour] = component_index
                    queue.append(neighbour)
                    continue

                residual = expected - coordinates[neighbour]
                if abs(residual) > tolerance:
                    key = (constraint_id, min(current, neighbour), max(current, neighbour))
                    conflicts_by_key[key] = {
                        "constraint_id": constraint_id,
                        "from_node": current,
                        "to_node": neighbour,
                        "residual_mm": _decimal_text(residual),
                        "absolute_residual_mm": _decimal_text(abs(residual)),
                    }

        components.append(sorted(component_nodes))

    proposals: list[dict[str, Any]] = []
    for item in axis_constraints:
        if item.verified and item.value_mm is not None:
            continue
        start_component = component_by_node.get(item.start_node)
        end_component = component_by_node.get(item.end_node)
        proposal: dict[str, Any] = {
            "constraint_id": item.id,
            "axis": axis,
            "start_node": item.start_node,
            "end_node": item.end_node,
            "candidate_value_mm": None,
            "supporting_constraint_ids": [],
            "available": False,
            "requires_confirmation": True,
            "reason": None,
        }
        if conflicts_by_key:
            proposal["reason"] = (
                "Verified dimensions contain a contradiction; resolve the conflicting measurements "
                "before calculating missing spans."
            )
        elif start_component is None or end_component is None or start_component != end_component:
            proposal["reason"] = "The endpoints are not connected by an independent verified path."
        else:
            evidence_path = _verified_path(adjacency, item.start_node, item.end_node)
            if evidence_path is None:
                proposal["reason"] = "No verified path could be reconstructed between the endpoints."
            else:
                supporting_ids, path_value = evidence_path
                directed_value = path_value if item.direction == "forward" else -path_value
                if directed_value <= 0:
                    proposal["reason"] = (
                        "The verified path does not establish a positive span in the selected direction."
                    )
                else:
                    # The candidate is calculated from the same ordered path
                    # whose IDs are reported as its supporting evidence.
                    proposal["candidate_value_mm"] = _decimal_text(directed_value)
                    proposal["supporting_constraint_ids"] = supporting_ids
                    proposal["available"] = True
                    proposal["reason"] = (
                        "Calculated from an independent path of verified dimensions; "
                        "confirm it against the source drawing before use."
                    )
        proposals.append(proposal)

    conflicts = sorted(
        conflicts_by_key.values(),
        key=lambda item: (item["constraint_id"], item["from_node"], item["to_node"]),
    )
    # A lone declared/shared point with no measurement on this axis is
    # also under-constrained: its arbitrary origin is not evidence of a
    # measured coordinate.
    evaluated = bool(nodes)
    underconstrained = evaluated and (
        len(components) > 1 or any(len(component) == 1 for component in components)
    )
    if conflicts:
        status = "contradiction"
    elif not evaluated:
        status = "not_evaluated"
    elif underconstrained or unresolved_ids:
        status = "needs_review"
    else:
        status = "consistent"

    # Coordinates are relative to an arbitrary zero at the first node in each
    # connected component. Isolated nodes do not have a useful metric position.
    coordinate_output: dict[str, str] = {}
    for node, value in coordinates.items():
        component = components[component_by_node[node]]
        if len(component) > 1:
            coordinate_output[node] = _decimal_text(value)

    return {
        "status": status,
        "coordinates_mm_relative": coordinate_output,
        "components": [
            {"id": f"{axis}-{index + 1:03d}", "nodes": component}
            for index, component in enumerate(components)
        ],
        "evaluated": evaluated,
        "underconstrained": underconstrained,
        "unresolved_constraint_ids": sorted(unresolved_ids),
        "unverified_constraint_ids": sorted(unverified_ids),
        "conflicts": conflicts,
        "proposals": proposals,
    }


def solve_dimension_constraints(
    request: DimensionConstraintGraphRequest,
) -> dict[str, Any]:
    """Solve independent X/Y measurement graphs without guessing missing data."""
    # Only explicitly shared nodes are projected onto both axes. The
    # endpoint IDs of axis-specific imported wall-face dimensions remain
    # confined to the axis in which they were defined.
    axes = {
        axis: _solve_axis(
            axis, request.constraints, request.tolerance_mm, request.nodes
        )
        for axis in ("x", "y")
    }
    conflicts = [
        conflict
        for result in axes.values()
        for conflict in result["conflicts"]
    ]
    unresolved = sorted({
        identifier
        for result in axes.values()
        for identifier in result["unresolved_constraint_ids"]
    })
    underconstrained_axes = [
        axis for axis, result in axes.items() if result["underconstrained"]
    ]
    not_evaluated_axes = [
        axis for axis, result in axes.items() if not result["evaluated"]
    ]
    proposals = [
        proposal
        for result in axes.values()
        for proposal in result["proposals"]
    ]
    available_proposals = [item for item in proposals if item["available"]]

    if conflicts:
        status = "contradiction"
    elif unresolved or underconstrained_axes or not_evaluated_axes:
        status = "needs_review"
    else:
        status = "consistent"

    return {
        "status": status,
        "axes": axes,
        "conflicts": conflicts,
        "unresolved_constraint_ids": unresolved,
        "unverified_constraint_ids": sorted({
            identifier
            for result in axes.values()
            for identifier in result["unverified_constraint_ids"]
        }),
        "underconstrained_axes": underconstrained_axes,
        "not_evaluated_axes": not_evaluated_axes,
        "proposals": proposals,
        "available_proposal_count": len(available_proposals),
        "tolerance_mm": _decimal_text(request.tolerance_mm),
        "geometry_modified": False,
        "all_proposals_require_confirmation": True,
        "coordinate_reference": (
            "Coordinates are relative to an arbitrary zero in each connected component. "
            "This result does not place geometry on the drawing or certify measurements."
        ),
        "notes": [
            "Only dimensions explicitly marked verified contribute to the constraint graph.",
            "A contradiction is a cycle whose implied endpoint difference exceeds the stated tolerance.",
            "Disconnected components have independent arbitrary origins; their relative placement is unknown.",
            "Calculated missing spans are proposals only and are never written back or marked verified.",
        ],
    }
