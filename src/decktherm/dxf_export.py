"""AutoCAD R2010 DXF exporters for Stage-1 Field Plan and Stage-2 Verified Deliverable."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence

import ezdxf
from ezdxf import units

from decktherm.models import (
    ComplianceError,
    CoreCutPin,
    DryControlZone,
    PinResolution,
    Point2D,
    Stage1Manifest,
    Stage2Manifest,
    SuspectZone,
    ZoneResolution,
    contains_wet_claim,
)


def _init_dxf_doc(cad_units: str) -> ezdxf.document.Drawing:
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = units.FT if cad_units == "ft" else units.M
    return doc


def _ensure_layer(doc: ezdxf.document.Drawing, name: str, color: int, linetype: str = "CONTINUOUS") -> None:
    if name not in doc.layers:
        doc.layers.add(name=name, color=color, linetype=linetype)


def _roof_span(pts: Sequence[Point2D]) -> float:
    if not pts:
        return 100.0
    xs = [p.x for p in pts]
    ys = [p.y for p in pts]
    return max(math.hypot(max(xs) - min(xs), max(ys) - min(ys)), 10.0)


def _add_closed_poly(msp: object, pts: Sequence[Point2D], layer: str) -> None:
    if len(pts) < 3:
        return
    coords = [(round(p.x, 4), round(p.y, 4)) for p in pts]
    msp.add_lwpolyline(coords, close=True, dxfattribs={"layer": layer})


def _add_pin_marker(
    msp: object, pin: CoreCutPin, label: str, radius: float, text_height: float
) -> None:
    if contains_wet_claim(label) and "SUSPECT" in label.upper():
        raise ComplianceError(f"Illegal Stage-1 label in DXF: {label!r}")
    x, y = round(pin.cad_xy.x, 4), round(pin.cad_xy.y, 4)
    msp.add_point((x, y), dxfattribs={"layer": "CORE_CUT_PINS"})
    msp.add_circle((x, y), radius=radius, dxfattribs={"layer": "CORE_CUT_PINS"})
    msp.add_text(
        label,
        height=text_height,
        dxfattribs={"layer": "CORE_CUT_PINS", "insert": (x + radius * 1.4, y + radius * 0.5)},
    )


def export_stage1_dxf(manifest: Stage1Manifest, out_path: Path) -> Path:
    """Export Stage-1 CAD Field Plan DXF (strictly omits IR_VERIFIED_WET)."""
    doc = _init_dxf_doc(manifest.rubber_sheet_transform.cad_units)
    _ensure_layer(doc, "ROOF_OUTLINE", color=7, linetype="CONTINUOUS")
    _ensure_layer(doc, "IR_SUSPECT", color=2, linetype="DASHED")
    _ensure_layer(doc, "CORE_CUT_PINS", color=4, linetype="CONTINUOUS")
    _ensure_layer(doc, "DRY_CONTROL", color=3, linetype="CONTINUOUS")

    msp = doc.modelspace()
    diag = _roof_span(manifest.roof_outline_cad)
    radius = max(1.0, min(diag * 0.012, 6.0))
    text_h = max(1.2, min(diag * 0.014, 7.0))

    _add_closed_poly(msp, manifest.roof_outline_cad, "ROOF_OUTLINE")

    for z in manifest.suspect_zones:
        if contains_wet_claim(z.label):
            raise ComplianceError("Stage-1 DXF cannot label suspect zones as wet insulation.")
        _add_closed_poly(msp, z.polygon_cad, "IR_SUSPECT")
        msp.add_text(
            f"{z.zone_id} [UNVERIFIED SUSPECT]",
            height=text_h,
            dxfattribs={"layer": "IR_SUSPECT", "insert": (z.centroid_cad.x, z.centroid_cad.y)},
        )

    for dc in manifest.dry_control_zones:
        _add_closed_poly(msp, dc.polygon_cad, "DRY_CONTROL")
        msp.add_text(
            f"{dc.zone_id} [DRY CTRL]",
            height=text_h * 0.9,
            dxfattribs={"layer": "DRY_CONTROL", "insert": (dc.centroid_cad.x, dc.centroid_cad.y)},
        )

    for pin in manifest.core_cut_pins:
        tag = "SUSPECT" if pin.zone_type == "suspect" else "DRY CTRL"
        _add_pin_marker(msp, pin, f"{pin.pin_id} [{tag}]", radius=radius, text_height=text_h)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(out_path)
    return out_path


def _short_status_tag(status: str) -> str:
    mapping = {
        "Wet": "WET",
        "Dry": "DRY",
        "False Positive (Ponding)": "FP: Ponding",
        "False Positive (Thermal Bridge)": "FP: Thermal Bridge",
        "False Positive (Ballast)": "FP: Ballast",
        "False Positive (HVAC)": "FP: HVAC",
    }
    return mapping.get(status, status)


def export_stage2_dxf(
    stage1_manifest: Stage1Manifest,
    stage2_manifest: Stage2Manifest,
    out_path: Path,
) -> Path:
    """Export Stage-2 rubber-sheet aligned DXF with IR_VERIFIED_WET layer."""
    doc = _init_dxf_doc(stage2_manifest.rubber_sheet_transform.cad_units)
    _ensure_layer(doc, "ROOF_OUTLINE", color=7, linetype="CONTINUOUS")
    _ensure_layer(doc, "IR_SUSPECT", color=2, linetype="DASHED")
    _ensure_layer(doc, "IR_VERIFIED_WET", color=1, linetype="CONTINUOUS")
    _ensure_layer(doc, "CORE_CUT_PINS", color=4, linetype="CONTINUOUS")
    _ensure_layer(doc, "DRY_CONTROL", color=3, linetype="CONTINUOUS")

    msp = doc.modelspace()
    diag = _roof_span(stage2_manifest.roof_outline_cad)
    radius = max(1.0, min(diag * 0.012, 6.0))
    text_h = max(1.2, min(diag * 0.014, 7.0))

    _add_closed_poly(msp, stage2_manifest.roof_outline_cad, "ROOF_OUTLINE")

    # Preserve all Stage-1 suspect outlines on IR_SUSPECT for complete audit trail
    for z in stage1_manifest.suspect_zones:
        _add_closed_poly(msp, z.polygon_cad, "IR_SUSPECT")

    # Emit verified wet polygons onto IR_VERIFIED_WET; route mixed-pin zones to IR_PARTIAL_MIXED_REVIEW
    has_mixed = any(wz.mixed_pins for wz in stage2_manifest.verified_wet_zones)
    if has_mixed:
        _ensure_layer(doc, "IR_PARTIAL_MIXED_REVIEW", color=6, linetype="DASHED")
    for wz in stage2_manifest.verified_wet_zones:
        layer_name = "IR_PARTIAL_MIXED_REVIEW" if wz.mixed_pins else "IR_VERIFIED_WET"
        _add_closed_poly(msp, wz.polygon_cad, layer_name)
        if wz.polygon_cad:
            cx = sum(p.x for p in wz.polygon_cad) / len(wz.polygon_cad)
            cy = sum(p.y for p in wz.polygon_cad) / len(wz.polygon_cad)
            label = (
                f"{wz.zone_id} [PARTIAL WET {wz.verified_wet_sqft:.0f}/{wz.area_sqft:.0f} SF - SUBDIVIDE BEFORE BID]"
                if wz.mixed_pins
                else f"{wz.zone_id} [VERIFIED WET {wz.verified_wet_sqft:.0f} SF]"
            )
            msp.add_text(
                label,
                height=text_h,
                dxfattribs={"layer": layer_name, "insert": (cx, cy)},
            )

    for dc in stage2_manifest.dry_control_zones:
        _add_closed_poly(msp, dc.polygon_cad, "DRY_CONTROL")

    res_by_pin: dict[str, PinResolution] = {r.pin_id: r for r in stage2_manifest.pin_resolutions}
    for pin in stage2_manifest.core_cut_pins:
        res = res_by_pin.get(pin.pin_id)
        if res is not None:
            tag = _short_status_tag(res.status)
        elif pin.zone_type == "dry_control":
            tag = "DRY CTRL"
        else:
            tag = "UNRESOLVED"
        _add_pin_marker(msp, pin, f"{pin.pin_id} [{tag}]", radius=radius, text_height=text_h)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(out_path)
    return out_path
