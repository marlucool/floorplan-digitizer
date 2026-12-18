from __future__ import annotations

import numpy as np
import cv2
import pytest

from planline.dewarp import (
    MAX_CORRECTION_DEGREES,
    assess_skew,
    correct_skew,
    estimate_skew_degrees,
)


def _plan_image() -> np.ndarray:
    """Axis-aligned room outline plus partitions, like a simple floor plan."""
    image = np.full((600, 800, 3), 255, dtype=np.uint8)
    outline = np.array([[100, 100], [700, 100], [700, 500], [100, 500]], dtype=np.int32)
    cv2.polylines(image, [outline], True, 0, 6)
    cv2.line(image, (400, 100), (400, 500), 0, 6)
    cv2.line(image, (100, 300), (700, 300), 0, 6)
    return image


def _rotate(image: np.ndarray, angle: float) -> np.ndarray:
    height, width = image.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    return cv2.warpAffine(image, matrix, (width, height), borderValue=255)


def test_untouched_plan_reports_no_skew() -> None:
    assessment = assess_skew(_plan_image())
    assert abs(assessment["skew_degrees"]) < 0.5
    assert assessment["correction_available"] is False
    assert assessment["correction_limit_degrees"] == MAX_CORRECTION_DEGREES


@pytest.mark.parametrize("applied_angle", [3.0, -5.0, 8.0])
def test_estimate_recovers_applied_rotation_within_tolerance(applied_angle: float) -> None:
    image = _rotate(_plan_image(), applied_angle)
    estimated = estimate_skew_degrees(image)
    # The estimator signs are opposite the applied warp; compare magnitudes.
    assert abs(abs(estimated) - abs(applied_angle)) < 1.5


def test_large_skew_is_rejected_not_corrected() -> None:
    image = _rotate(_plan_image(), 25.0)
    assessment = assess_skew(image)
    assert assessment["correction_available"] is False
    with pytest.raises(ValueError, match="exceeds the"):
        correct_skew(image, 25.0)


def test_non_finite_angle_is_rejected() -> None:
    with pytest.raises(ValueError, match="finite"):
        correct_skew(_plan_image(), float("nan"))
    with pytest.raises(ValueError, match="finite"):
        correct_skew(_plan_image(), float("inf"))


def test_zero_angle_returns_input_unchanged() -> None:
    image = _plan_image()
    corrected = correct_skew(image, 0.0)
    assert corrected is image


def test_correction_restores_axis_alignment() -> None:
    applied = 4.0
    skewed = _rotate(_plan_image(), applied)
    estimated = estimate_skew_degrees(skewed)
    corrected = correct_skew(skewed, estimated)
    # After correction the dominant lines are axis-aligned again.
    assert abs(estimate_skew_degrees(corrected)) < 1.0


def test_empty_and_tiny_images_report_no_skew() -> None:
    assert assess_skew(np.zeros((0, 0, 3), dtype=np.uint8))["skew_degrees"] == 0.0
    assert assess_skew(np.zeros((10, 10, 3), dtype=np.uint8))["skew_degrees"] == 0.0
    assert estimate_skew_degrees(np.zeros((0, 0, 3), dtype=np.uint8)) == 0.0


def test_correction_rejects_empty_image() -> None:
    with pytest.raises(ValueError, match="empty"):
        correct_skew(np.zeros((0, 0, 3), dtype=np.uint8), 2.0)