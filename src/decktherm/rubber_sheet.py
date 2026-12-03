"""2-point 4-DOF rubber-sheet similarity transform between image/CRS space and CAD space."""

from __future__ import annotations

import math
from typing import Iterable, Literal, Sequence

from decktherm.models import Point2D, RubberSheetTransform


def _to_right_handed(
    pt: Point2D, coord_space: Literal["image_pixel", "crs_xy"]
) -> tuple[float, float]:
    """Convert left-handed image pixels (u, v-down) into right-handed (u, -v)."""
    if coord_space == "image_pixel":
        return (pt.x, -pt.y)
    return (pt.x, pt.y)


def _from_right_handed(
    rx: float, ry: float, coord_space: Literal["image_pixel", "crs_xy"]
) -> Point2D:
    if coord_space == "image_pixel":
        return Point2D(x=rx, y=-ry)
    return Point2D(x=rx, y=ry)


def _normalize_angle(rad: float) -> float:
    return math.atan2(math.sin(rad), math.cos(rad))


def fit_similarity_transform(
    img_p1: Point2D,
    img_p2: Point2D,
    cad_p1: Point2D,
    cad_p2: Point2D,
    coord_space: Literal["image_pixel", "crs_xy"] = "image_pixel",
    cad_units: Literal["ft", "m"] = "ft",
) -> RubberSheetTransform:
    """Compute a 4-DOF proper similarity transform (uniform scale, rotation, translation).

    For `coord_space='image_pixel'`, top-down pixels `(u, v)` are flipped to `(u, -v)`
    before fitting so upright roofs are never mirrored when written to right-handed CAD.
    """
    for name, pt in (("img_p1", img_p1), ("img_p2", img_p2), ("cad_p1", cad_p1), ("cad_p2", cad_p2)):
        if not (math.isfinite(pt.x) and math.isfinite(pt.y)):
            raise ValueError(f"Control point {name} has non-finite coordinates: ({pt.x}, {pt.y})")

    p1x, p1y = _to_right_handed(img_p1, coord_space)
    p2x, p2y = _to_right_handed(img_p2, coord_space)

    dpx = p2x - p1x
    dpy = p2y - p1y
    dqx = cad_p2.x - cad_p1.x
    dqy = cad_p2.y - cad_p1.y

    len_p = math.hypot(dpx, dpy)
    len_q = math.hypot(dqx, dqy)
    if len_p < 1e-6:
        raise ValueError("Degenerate image control baseline: img_p1 and img_p2 are coincident.")
    if len_q < 1e-6:
        raise ValueError("Degenerate CAD control baseline: cad_p1 and cad_p2 are coincident.")

    scale = len_q / len_p
    theta = _normalize_angle(math.atan2(dqy, dqx) - math.atan2(dpy, dpx))

    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    tx = cad_p1.x - scale * (cos_t * p1x - sin_t * p1y)
    ty = cad_p1.y - scale * (sin_t * p1x + cos_t * p1y)

    tf = RubberSheetTransform(
        img_p1=img_p1,
        img_p2=img_p2,
        cad_p1=cad_p1,
        cad_p2=cad_p2,
        coord_space=coord_space,
        scale=scale,
        rotation_rad=theta,
        rotation_deg=math.degrees(theta),
        translation_x=tx,
        translation_y=ty,
        cad_units=cad_units,
        baseline_img_length=len_p,
        baseline_cad_length=len_q,
        rms_residual_cad=0.0,
    )
    rms = compute_rms_residual(tf, [(img_p1, cad_p1), (img_p2, cad_p2)])
    return tf.model_copy(update={"rms_residual_cad": rms})


def transform_point(tf: RubberSheetTransform, pt: Point2D) -> Point2D:
    """Map a single point from image/CRS space into CAD space."""
    px, py = _to_right_handed(pt, tf.coord_space)
    cos_t = math.cos(tf.rotation_rad)
    sin_t = math.sin(tf.rotation_rad)
    qx = tf.scale * (cos_t * px - sin_t * py) + tf.translation_x
    qy = tf.scale * (sin_t * px + cos_t * py) + tf.translation_y
    return Point2D(x=qx, y=qy)


def transform_points(tf: RubberSheetTransform, pts: Iterable[Point2D]) -> list[Point2D]:
    """Map a sequence of points into CAD space."""
    return [transform_point(tf, p) for p in pts]


def inverse_transform_point(tf: RubberSheetTransform, cad_pt: Point2D) -> Point2D:
    """Invert a CAD coordinate back into image/CRS space."""
    dx = (cad_pt.x - tf.translation_x) / tf.scale
    dy = (cad_pt.y - tf.translation_y) / tf.scale
    cos_t = math.cos(tf.rotation_rad)
    sin_t = math.sin(tf.rotation_rad)
    rx = cos_t * dx + sin_t * dy
    ry = -sin_t * dx + cos_t * dy
    return _from_right_handed(rx, ry, tf.coord_space)


def compute_rms_residual(
    tf: RubberSheetTransform, pairs: Sequence[tuple[Point2D, Point2D]]
) -> float:
    """Compute root-mean-square error in CAD units over control/check pairs."""
    if not pairs:
        return 0.0
    sq_sum = 0.0
    for img_pt, cad_pt in pairs:
        pred = transform_point(tf, img_pt)
        err = math.hypot(pred.x - cad_pt.x, pred.y - cad_pt.y)
        sq_sum += err * err
    return math.sqrt(sq_sum / len(pairs))


def polygon_area_shoelace(pts: Sequence[Point2D]) -> float:
    """Compute unsigned polygon area in coordinate-squared units via shoelace formula."""
    n = len(pts)
    if n < 3:
        return 0.0
    acc = 0.0
    for i in range(n):
        j = (i + 1) % n
        acc += pts[i].x * pts[j].y - pts[j].x * pts[i].y
    return abs(acc) * 0.5


def polygon_centroid(pts: Sequence[Point2D]) -> Point2D:
    """Compute planar polygon centroid (falling back to vertex mean if degenerate)."""
    n = len(pts)
    if n == 0:
        raise ValueError("Cannot compute centroid of empty polygon.")
    if n < 3:
        return Point2D(
            x=sum(p.x for p in pts) / n,
            y=sum(p.y for p in pts) / n,
        )
    signed_area_2 = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(n):
        j = (i + 1) % n
        cross = pts[i].x * pts[j].y - pts[j].x * pts[i].y
        signed_area_2 += cross
        cx += (pts[i].x + pts[j].x) * cross
        cy += (pts[i].y + pts[j].y) * cross
    if abs(signed_area_2) < 1e-9:
        return Point2D(
            x=sum(p.x for p in pts) / n,
            y=sum(p.y for p in pts) / n,
        )
    factor = 1.0 / (3.0 * signed_area_2)
    return Point2D(x=cx * factor, y=cy * factor)


def point_in_polygon(pt: Point2D, poly: Sequence[Point2D]) -> bool:
    """Ray-casting point-in-polygon check (inclusive of boundary tolerance)."""
    n = len(poly)
    if n < 3:
        return False
    inside = False
    x, y = pt.x, pt.y
    j = n - 1
    for i in range(n):
        xi, yi = poly[i].x, poly[i].y
        xj, yj = poly[j].x, poly[j].y
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def cad_units_to_feet(cad_units: Literal["ft", "m"]) -> float:
    """Return conversion factor from CAD coordinate units to feet."""
    return 1.0 if cad_units == "ft" else 3.280839895013123
