"""Conservative skew estimation and correction for scanned floor plans.

The estimator finds the dominant line direction of long wall-like segments and
reports it as a small rotation angle. The correction rotates the image by the
opposite angle with a bounded magnitude, so a badly skewed or photographed scan
is rejected rather than mangled. Nothing here is a measured-geometry operation:
the output is still a raster for human review, and corrections stay unverified.
"""
from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

import cv2
import numpy as np

# Beyond this magnitude a scan is not "slightly skewed" — it is the wrong
# input entirely, and rotating it would misrepresent the drawing.
MAX_CORRECTION_DEGREES = 15.0

# Edge detector and line-finder constants. These mirror the conservative
# thresholds used elsewhere in Planline: find long, obvious lines only.
_CANNY_LOW = 50
_CANNY_HIGH = 150
_HOUGH_THRESHOLD = 120
_HOUGH_MAX_LINE_GAP = 25
# A line must span at least this fraction of the smaller image dimension to
# count as wall evidence rather than hatching, text strokes or noise.
_MIN_LINE_FRACTION = 0.12
# Angles within this many degrees of the dominant bucket are merged.
_CLUSTER_DEGREES = 3.0


def _to_grayscale(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3:
        return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return image


def _fold_angle(angle: float) -> float:
    """Fold any line angle into [-45, 45); wall lines are near-axis aligned."""
    while angle < -45.0:
        angle += 90.0
    while angle >= 45.0:
        angle -= 90.0
    return angle


def estimate_skew_degrees(image: np.ndarray) -> float:
    """Return the dominant near-axis line angle of the drawing, in degrees.

    The value uses image coordinates (y down), so a drawing whose walls appear
    rotated clockwise by the skew angle reports a matching signed angle. An
    empty or unreadable input reports 0.0 rather than raising.
    """
    if image.size == 0:
        return 0.0
    gray = _to_grayscale(image)
    height, width = gray.shape[:2]
    if width < 32 or height < 32:
        return 0.0

    edges = cv2.Canny(gray, _CANNY_LOW, _CANNY_HIGH)
    minimum_length = max(16, int(min(width, height) * _MIN_LINE_FRACTION))
    lines = cv2.HoughLinesP(
        edges,
        1,
        np.pi / 180,
        threshold=_HOUGH_THRESHOLD,
        minLineLength=minimum_length,
        maxLineGap=_HOUGH_MAX_LINE_GAP,
    )
    if lines is None:
        return 0.0

    weighted: list[tuple[float, float]] = []
    for x1, y1, x2, y2 in np.asarray(lines).reshape(-1, 4):
        dx = float(x2 - x1)
        dy = float(y2 - y1)
        if dx == 0.0 and dy == 0.0:
            continue
        folded = _fold_angle(math.degrees(math.atan2(dy, dx)))
        length = math.hypot(dx, dy)
        if length >= minimum_length:
            weighted.append((folded, length))
    if not weighted:
        return 0.0

    buckets: defaultdict[int, float] = defaultdict(float)
    for angle, length in weighted:
        buckets[round(angle)] += length
    if not buckets:
        return 0.0
    centre = max(buckets, key=buckets.get)

    nearby = [(angle, length) for angle, length in weighted if abs(angle - centre) <= _CLUSTER_DEGREES]
    if not nearby:
        return 0.0
    total = sum(length for _, length in nearby)
    nearby.sort(key=lambda item: item[0])
    accumulated = 0.0
    for angle, length in nearby:
        accumulated += length
        if accumulated >= total / 2.0:
            return round(angle, 2)
    return round(nearby[-1][0], 2)


def correct_skew(image: np.ndarray, estimated_skew: float) -> np.ndarray:
    """Rotate the drawing to undo an estimated skew.

    ``estimated_skew`` is the angle reported by estimate_skew_degrees /
    assess_skew (the apparent rotation of the drawing's lines). Rotating by
    the opposite angle restores near-axis alignment.

    Raises ValueError for non-finite angles or magnitudes above
    MAX_CORRECTION_DEGREES: a large skew means the scan itself is unreliable
    and silently rotating it would misrepresent the drawing.
    """
    if image.size == 0:
        raise ValueError("The image is empty.")
    if not math.isfinite(estimated_skew):
        raise ValueError("The skew angle must be finite.")
    if abs(estimated_skew) > MAX_CORRECTION_DEGREES:
        raise ValueError(
            f"The estimated skew ({estimated_skew:.2f}°) exceeds the "
            f"{MAX_CORRECTION_DEGREES:g}° correction limit. Re-scan or crop the drawing."
        )
    if estimated_skew == 0.0:
        return image

    height, width = image.shape[:2]
    centre = (width / 2.0, height / 2.0)
    # estimate_skew_degrees reports the apparent rotation; undo it by rotating
    # the opposite way.
    matrix = cv2.getRotationMatrix2D(centre, estimated_skew, 1.0)
    rotated = cv2.warpAffine(
        image,
        matrix,
        (width, height),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255) if image.ndim == 3 else 255,
    )
    return rotated


def assess_skew(image: np.ndarray) -> dict[str, Any]:
    """Report the estimated skew, the correction bound and the decision.

    The result is a proposal for a human reviewer, never an applied change.
    """
    angle = estimate_skew_degrees(image)
    within_limit = math.isfinite(angle) and abs(angle) <= MAX_CORRECTION_DEGREES
    return {
        "skew_degrees": angle,
        "correction_available": within_limit and angle != 0.0,
        "correction_limit_degrees": MAX_CORRECTION_DEGREES,
        "note": (
            "Skew is estimated from dominant line direction and is unverified; "
            "any correction must be reviewed before detection or export."
        ),
    }