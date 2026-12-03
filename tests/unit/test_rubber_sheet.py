"""Unit tests for 2-point 4-DOF rubber-sheet similarity transform."""

from __future__ import annotations

import math

import pytest

from decktherm.models import Point2D
from decktherm.rubber_sheet import (
    fit_similarity_transform,
    inverse_transform_point,
    point_in_polygon,
    polygon_area_shoelace,
    transform_point,
)


def test_upright_non_mirrored_image_to_cad_mapping() -> None:
    """Top-down image pixels (u, v-down) must map to upright CAD (x, y-up) without mirroring."""
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=300.0),   # bottom-left in image -> (0, 0) in CAD
        img_p2=Point2D(x=400.0, y=0.0),   # top-right in image -> (200, 150) in CAD
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
        coord_space="image_pixel",
    )
    assert math.isclose(tf.scale, 0.5, rel_tol=1e-6)
    assert math.isclose(tf.rotation_deg, 0.0, abs_tol=1e-6)
    assert tf.rms_residual_cad < 1e-9

    # Top-left image corner (0, 0) MUST map to top-left CAD (0, 150), NOT (0, -150)
    top_left_cad = transform_point(tf, Point2D(x=0.0, y=0.0))
    assert math.isclose(top_left_cad.x, 0.0, abs_tol=1e-6)
    assert math.isclose(top_left_cad.y, 150.0, abs_tol=1e-6)

    # Bottom-right image corner (400, 300) MUST map to bottom-right CAD (200, 0)
    bot_right_cad = transform_point(tf, Point2D(x=400.0, y=300.0))
    assert math.isclose(bot_right_cad.x, 200.0, abs_tol=1e-6)
    assert math.isclose(bot_right_cad.y, 0.0, abs_tol=1e-6)


def test_rotation_translation_and_inverse_round_trip() -> None:
    tf = fit_similarity_transform(
        img_p1=Point2D(x=100.0, y=200.0),
        img_p2=Point2D(x=300.0, y=200.0),
        cad_p1=Point2D(x=10.0, y=20.0),
        cad_p2=Point2D(x=10.0, y=120.0),  # 90 deg CCW rotation, scale=0.5
        coord_space="image_pixel",
    )
    assert math.isclose(tf.scale, 0.5, rel_tol=1e-6)
    assert math.isclose(tf.rotation_deg, 90.0, abs_tol=1e-6)

    sample = Point2D(x=220.0, y=140.0)
    cad_pt = transform_point(tf, sample)
    round_trip = inverse_transform_point(tf, cad_pt)
    assert math.isclose(round_trip.x, sample.x, abs_tol=1e-6)
    assert math.isclose(round_trip.y, sample.y, abs_tol=1e-6)


def test_degenerate_baselines_raise_value_error() -> None:
    with pytest.raises(ValueError, match="Degenerate image"):
        fit_similarity_transform(
            img_p1=Point2D(x=10.0, y=10.0),
            img_p2=Point2D(x=10.0, y=10.0),
            cad_p1=Point2D(x=0.0, y=0.0),
            cad_p2=Point2D(x=100.0, y=0.0),
        )
    with pytest.raises(ValueError, match="Degenerate CAD"):
        fit_similarity_transform(
            img_p1=Point2D(x=0.0, y=0.0),
            img_p2=Point2D(x=100.0, y=0.0),
            cad_p1=Point2D(x=5.0, y=5.0),
            cad_p2=Point2D(x=5.0, y=5.0),
        )


def test_shoelace_area_and_point_in_polygon() -> None:
    rect = [Point2D(x=0, y=0), Point2D(x=20, y=0), Point2D(x=20, y=10), Point2D(x=0, y=10)]
    assert math.isclose(polygon_area_shoelace(rect), 200.0, abs_tol=1e-6)
    assert point_in_polygon(Point2D(x=10, y=5), rect) is True
    assert point_in_polygon(Point2D(x=25, y=5), rect) is False


@pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_coordinates_raise_value_error(bad_val: float) -> None:
    with pytest.raises(ValueError, match="non-finite"):
        fit_similarity_transform(
            img_p1=Point2D(x=bad_val, y=0.0),
            img_p2=Point2D(x=100.0, y=0.0),
            cad_p1=Point2D(x=0.0, y=0.0),
            cad_p2=Point2D(x=100.0, y=0.0),
        )
    with pytest.raises(ValueError, match="non-finite"):
        fit_similarity_transform(
            img_p1=Point2D(x=0.0, y=0.0),
            img_p2=Point2D(x=100.0, y=0.0),
            cad_p1=Point2D(x=0.0, y=0.0),
            cad_p2=Point2D(x=100.0, y=bad_val),
        )
