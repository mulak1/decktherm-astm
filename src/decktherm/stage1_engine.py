"""Stage-1 ASTM C1153 Pre-Ground-Truth Engine and Zero-Wet-Claim Enforcement."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

import ezdxf
from docx import Document

from decktherm.diagram_render import render_stage1_diagram
from decktherm.docx_export import export_stage1_docx
from decktherm.dxf_export import export_stage1_dxf
from decktherm.ingest_geotiff import ingest_geotiff, pixel_to_wgs84
from decktherm.ingest_handheld import ingest_handheld
from decktherm.models import (
    STAGE1_ANOMALY_LABEL,
    ComplianceError,
    CoreCutPin,
    Point2D,
    RubberSheetTransform,
    Stage1Manifest,
    SuspectZone,
    TramexPoint,
    contains_wet_claim,
)
from decktherm.noaa_asos import fetch_weather_summary
from decktherm.rubber_sheet import (
    cad_units_to_feet,
    fit_similarity_transform,
    inverse_transform_point,
    point_in_polygon,
)


def _generate_core_cut_pins(
    suspect_zones: list[SuspectZone],
    dry_controls: list,
    tf: RubberSheetTransform,
    src_crs: object | None = None,
    affine_tf: object | None = None,
) -> list[CoreCutPin]:
    """Generate interior core-cut pins for suspect zones plus dry control baseline pins."""
    pins: list[CoreCutPin] = []
    cc_idx = 1

    for zone in suspect_zones:
        anchor_img = zone.peak_img or zone.centroid_img
        anchor_cad = zone.peak_cad or zone.centroid_cad
        geo = zone.centroid_geo
        if src_crs is not None and affine_tf is not None:
            geo = pixel_to_wgs84(src_crs, affine_tf, anchor_img.x, anchor_img.y) or geo

        pins.append(
            CoreCutPin(
                pin_id=f"CC-{cc_idx:02d}",
                zone_id=zone.zone_id,
                zone_type="suspect",
                img_xy=anchor_img,
                cad_xy=anchor_cad,
                geo=geo,
                recommended_action="Physical core cut & Tramex impedance check to verify Unverified Suspect anomaly",
            )
        )
        cc_idx += 1

        # Extra pins for large suspect anomalies (> 2,500 sq ft), capped at 5 total per zone
        extra_needed = min(4, int(zone.area_sqft // 2500.0))
        if extra_needed > 0 and len(zone.polygon_cad) >= 3:
            xs = [p.x for p in zone.polygon_cad]
            ys = [p.y for p in zone.polygon_cad]
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            steps = [round(0.05 + 0.09 * i, 4) for i in range(11)]
            candidates: list[Point2D] = []
            for gx in steps:
                for gy in steps:
                    pt = Point2D(
                        x=round(min_x + gx * (max_x - min_x), 2),
                        y=round(min_y + gy * (max_y - min_y), 2),
                    )
                    if point_in_polygon(pt, zone.polygon_cad):
                        candidates.append(pt)
            min_sep_cad = 25.0 / cad_units_to_feet(tf.cad_units)
            selected: list[Point2D] = [anchor_cad]
            for _ in range(extra_needed):
                best_pt: Point2D | None = None
                best_dist = -1.0
                for cand in candidates:
                    d_min = min(math.hypot(cand.x - s.x, cand.y - s.y) for s in selected)
                    if d_min >= min_sep_cad and d_min > best_dist:
                        best_dist = d_min
                        best_pt = cand
                if best_pt is None:
                    break
                selected.append(best_pt)
                cand_img = inverse_transform_point(tf, best_pt)
                cand_geo = (
                    pixel_to_wgs84(src_crs, affine_tf, cand_img.x, cand_img.y)
                    if (src_crs is not None and affine_tf is not None)
                    else None
                )
                pins.append(
                    CoreCutPin(
                        pin_id=f"CC-{cc_idx:02d}",
                        zone_id=zone.zone_id,
                        zone_type="suspect",
                        img_xy=cand_img,
                        cad_xy=best_pt,
                        geo=cand_geo,
                        recommended_action="Supplementary core cut / impedance verification inside large suspect zone",
                    )
                )
                cc_idx += 1

    for idx, dc in enumerate(dry_controls, start=1):
        pins.append(
            CoreCutPin(
                pin_id=f"DC-{idx:02d}",
                zone_id=dc.zone_id,
                zone_type="dry_control",
                img_xy=dc.centroid_img,
                cad_xy=dc.centroid_cad,
                geo=dc.centroid_geo,
                recommended_action="Dry control baseline calibration check",
            )
        )
    return pins


def _generate_tramex_grid(
    roof_outline_cad: list[Point2D],
    suspect_zones: list[SuspectZone],
    tf: RubberSheetTransform,
    requested_spacing_ft: float = 10.0,
    max_points: int = 400,
    src_crs: object | None = None,
    affine_tf: object | None = None,
) -> tuple[list[TramexPoint], float]:
    """Generate bounded Tramex impedance grid inside roof outline (<= max_points)."""
    if len(roof_outline_cad) < 3:
        return [], requested_spacing_ft

    xs = [p.x for p in roof_outline_cad]
    ys = [p.y for p in roof_outline_cad]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)

    ft_per_cad = cad_units_to_feet(tf.cad_units)
    spacings = sorted({requested_spacing_ft, 10.0, 15.0, 20.0, 25.0, 30.0, 50.0, 75.0, 100.0})
    spacings = [s for s in spacings if s >= requested_spacing_ft]

    chosen_spacing = spacings[-1]
    grid_pts: list[tuple[int, int, Point2D]] = []
    for sp_ft in spacings:
        step = sp_ft / ft_per_cad
        pts: list[tuple[int, int, Point2D]] = []
        r = 0
        y = min_y + step * 0.5
        while y < max_y:
            c = 0
            x = min_x + step * 0.5
            while x < max_x:
                pt = Point2D(x=round(x, 2), y=round(y, 2))
                if point_in_polygon(pt, roof_outline_cad):
                    pts.append((r, c, pt))
                x += step
                c += 1
            y += step
            r += 1
        chosen_spacing = sp_ft
        grid_pts = pts
        if len(pts) <= max_points:
            break

    if len(grid_pts) > max_points:
        stride = math.ceil(len(grid_pts) / max_points)
        grid_pts = grid_pts[::stride]

    out: list[TramexPoint] = []
    for idx, (r, c, cad_pt) in enumerate(grid_pts, start=1):
        img_pt = inverse_transform_point(tf, cad_pt)
        in_zone: str | None = None
        near_zone: str | None = None
        for sz in suspect_zones:
            if point_in_polygon(cad_pt, sz.polygon_cad):
                in_zone = sz.zone_id
                near_zone = sz.zone_id
                break
            if math.hypot(cad_pt.x - sz.centroid_cad.x, cad_pt.y - sz.centroid_cad.y) * ft_per_cad <= 15.0:
                near_zone = sz.zone_id

        geo = (
            pixel_to_wgs84(src_crs, affine_tf, img_pt.x, img_pt.y)
            if (src_crs is not None and affine_tf is not None)
            else None
        )
        out.append(
            TramexPoint(
                point_id=f"TG-{idx:03d}",
                zone_id=in_zone,
                near_suspect_zone_id=near_zone,
                img_xy=img_pt,
                cad_xy=cad_pt,
                geo=geo,
                grid_row=r,
                grid_col=c,
            )
        )
    return out, chosen_spacing


def _write_field_plan_files(
    manifest: Stage1Manifest, json_path: Path, csv_path: Path
) -> None:
    rows: list[dict[str, Any]] = []
    for p in manifest.core_cut_pins:
        rows.append(
            {
                "pin_id": p.pin_id,
                "pin_type": "CORE_CUT" if p.zone_type == "suspect" else "DRY_CONTROL",
                "zone_id": p.zone_id,
                "label": STAGE1_ANOMALY_LABEL if p.zone_type == "suspect" else "Dry Control Baseline",
                "cad_x": round(p.cad_xy.x, 2),
                "cad_y": round(p.cad_xy.y, 2),
                "lat": p.geo.lat if p.geo else "",
                "lon": p.geo.lon if p.geo else "",
                "expected_status": "Pending Field Verification" if p.zone_type == "suspect" else "Baseline Dry Reference",
                "field_classification": "",
                "tramex_reading_pct": "",
                "notes": "",
            }
        )
    for tp in manifest.tramex_grid_points:
        rows.append(
            {
                "pin_id": tp.point_id,
                "pin_type": "TRAMEX_GRID",
                "zone_id": tp.zone_id or "",
                "label": STAGE1_ANOMALY_LABEL if tp.zone_id else "Tramex Grid Point",
                "cad_x": round(tp.cad_xy.x, 2),
                "cad_y": round(tp.cad_xy.y, 2),
                "lat": tp.geo.lat if tp.geo else "",
                "lon": tp.geo.lon if tp.geo else "",
                "expected_status": "Pending Field Verification",
                "field_classification": "",
                "tramex_reading_pct": "",
                "notes": "",
            }
        )

    json_path.write_text(json.dumps({"stage": manifest.stage, "points": rows}, indent=2), encoding="utf-8")
    fieldnames = [
        "pin_id", "pin_type", "zone_id", "label", "cad_x", "cad_y",
        "lat", "lon", "expected_status", "field_classification", "tramex_reading_pct", "notes",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def assert_no_stage1_wet_claim(
    manifest_path: Path,
    plan_json_path: Path,
    plan_csv_path: Path,
    dxf_path: Path,
    docx_path: Path,
) -> None:
    """Enforce zero 'Wet Insulation' claims and zero IR_VERIFIED_WET layer in Stage-1 outputs."""
    for text_file in (manifest_path, plan_json_path, plan_csv_path):
        txt = text_file.read_text(encoding="utf-8")
        if contains_wet_claim(txt):
            raise ComplianceError(f"Stage-1 artifact {text_file.name} contains prohibited wet insulation claim.")

    dxf_doc = ezdxf.readfile(str(dxf_path))
    if "IR_VERIFIED_WET" in dxf_doc.layers:
        raise ComplianceError("Stage-1 DXF must NOT contain layer IR_VERIFIED_WET.")
    for layer in dxf_doc.layers:
        if contains_wet_claim(layer.dxf.name):
            raise ComplianceError(f"Stage-1 DXF layer name prohibited: {layer.dxf.name!r}")
    for ent in dxf_doc.modelspace():
        if ent.dxftype() in ("TEXT", "MTEXT"):
            content = ent.dxf.text if ent.dxftype() == "TEXT" else ent.text
            if contains_wet_claim(content):
                raise ComplianceError(f"Stage-1 DXF text entity prohibited: {content!r}")

    word_doc = Document(str(docx_path))
    for p in word_doc.paragraphs:
        if contains_wet_claim(p.text):
            raise ComplianceError(f"Stage-1 DOCX paragraph prohibited: {p.text!r}")
    for tbl in word_doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if contains_wet_claim(cell.text):
                    raise ComplianceError(f"Stage-1 DOCX table cell prohibited: {cell.text!r}")


def run_stage1(
    mode: str,
    lat: float,
    lon: float,
    survey_date: str,
    cad_p1: Point2D,
    cad_p2: Point2D,
    img_p1: Point2D,
    img_p2: Point2D,
    out_dir: Path,
    input_tif: Path | None = None,
    base_plan: Path | None = None,
    pins_json: Path | None = None,
    img_coord_space: str = "image_pixel",
    cad_units: str = "ft",
    offline_weather: Path | None = None,
    on_roof_json: Path | None = None,
    survey_hour: int | None = None,
    grid_spacing_ft: float = 10.0,
    roof_sqft_override: float | None = None,
    thermal_unit: str = "auto",
    strict_weather: bool = False,
) -> Stage1Manifest:
    """Execute complete ASTM C1153 Stage-1 Pre-Ground-Truth workflow."""
    out_dir.mkdir(parents=True, exist_ok=True)
    tf = fit_similarity_transform(
        img_p1=img_p1,
        img_p2=img_p2,
        cad_p1=cad_p1,
        cad_p2=cad_p2,
        coord_space=img_coord_space,  # type: ignore[arg-type]
        cad_units=cad_units,  # type: ignore[arg-type]
    )

    weather = fetch_weather_summary(
        lat=lat,
        lon=lon,
        survey_date=survey_date,
        offline_weather_path=offline_weather,
        survey_hour_local=survey_hour,
        allow_fallback=not strict_weather,
    )
    if on_roof_json is not None and on_roof_json.exists():
        on_roof = json.loads(on_roof_json.read_text(encoding="utf-8"))
        weather.on_roof_editable_fields.update(on_roof)

    src_crs = None
    affine_tf = None
    bg_path: Path | None = None
    project_meta: dict[str, Any] = {}
    radiometric_info = None

    if mode == "geotiff":
        if input_tif is None:
            raise ValueError("--input is required when --mode geotiff")
        geo_res = ingest_geotiff(
            tif_path=input_tif,
            tf=tf,
            out_dir=out_dir,
            thermal_unit=thermal_unit,
            roof_sqft_override=roof_sqft_override,
        )
        source_image_path = str(input_tif.resolve())
        rendered_base_plan_path = str(geo_res.preview_png_path) if geo_res.preview_png_path else None
        bg_path = geo_res.preview_png_path
        width_px, height_px = geo_res.width_px, geo_res.height_px
        total_roof_sqft = geo_res.total_roof_sqft
        roof_outline_img = geo_res.roof_outline_img
        roof_outline_cad = geo_res.roof_outline_cad
        suspect_zones = geo_res.suspect_zones
        dry_control_zones = geo_res.dry_control_zones
        radiometric_info = geo_res.radiometric_info
        src_crs = geo_res.crs
        affine_tf = geo_res.affine_transform
    elif mode == "b-lite":
        if base_plan is None or pins_json is None:
            raise ValueError("--base-plan and --pins-json are required when --mode b-lite")
        bl_res = ingest_handheld(
            base_plan_path=base_plan,
            pins_json_path=pins_json,
            tf=tf,
            out_dir=out_dir,
            roof_sqft_override=roof_sqft_override,
        )
        source_image_path = str(base_plan.resolve())
        rendered_base_plan_path = str(bl_res.rendered_base_plan_path)
        bg_path = bl_res.rendered_base_plan_path
        width_px, height_px = bl_res.width_px, bl_res.height_px
        total_roof_sqft = bl_res.total_roof_sqft
        roof_outline_img = bl_res.roof_outline_img
        roof_outline_cad = bl_res.roof_outline_cad
        suspect_zones = bl_res.suspect_zones
        dry_control_zones = bl_res.dry_control_zones
        project_meta = bl_res.project_meta
    else:
        raise ValueError(f"Unsupported mode {mode!r}; expected 'geotiff' or 'b-lite'.")

    core_cut_pins = _generate_core_cut_pins(
        suspect_zones=suspect_zones,
        dry_controls=dry_control_zones,
        tf=tf,
        src_crs=src_crs,
        affine_tf=affine_tf,
    )
    tramex_pts, effective_spacing = _generate_tramex_grid(
        roof_outline_cad=roof_outline_cad,
        suspect_zones=suspect_zones,
        tf=tf,
        requested_spacing_ft=grid_spacing_ft,
        src_crs=src_crs,
        affine_tf=affine_tf,
    )

    manifest_path = out_dir / "stage1_manifest.json"
    plan_json_path = out_dir / "stage1_field_plan.json"
    plan_csv_path = out_dir / "stage1_field_plan.csv"
    dxf_path = out_dir / "stage1_field_plan.dxf"
    diagram_path = out_dir / "stage1_diagram.png"
    docx_path = out_dir / "stage1_appendix_b.docx"

    manifest = Stage1Manifest(
        mode=mode,  # type: ignore[arg-type]
        project_meta=project_meta,
        source_image_path=source_image_path,
        rendered_base_plan_path=rendered_base_plan_path,
        source_width_px=width_px,
        source_height_px=height_px,
        total_roof_sqft=total_roof_sqft,
        roof_outline_img=roof_outline_img,
        roof_outline_cad=roof_outline_cad,
        weather=weather,
        suspect_zones=suspect_zones,
        dry_control_zones=dry_control_zones,
        core_cut_pins=core_cut_pins,
        tramex_grid_points=tramex_pts,
        grid_spacing_ft=effective_spacing,
        rubber_sheet_transform=tf,
        radiometric_info=radiometric_info,
        artifacts={
            "stage1_manifest": str(manifest_path),
            "stage1_field_plan_json": str(plan_json_path),
            "stage1_field_plan_csv": str(plan_csv_path),
            "stage1_field_plan_dxf": str(dxf_path),
            "stage1_diagram_png": str(diagram_path),
            "stage1_appendix_b_docx": str(docx_path),
        },
    )

    _write_field_plan_files(manifest, plan_json_path, plan_csv_path)
    export_stage1_dxf(manifest, dxf_path)
    render_stage1_diagram(manifest, bg_path, diagram_path)
    export_stage1_docx(manifest, diagram_path, docx_path)
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    assert_no_stage1_wet_claim(
        manifest_path=manifest_path,
        plan_json_path=plan_json_path,
        plan_csv_path=plan_csv_path,
        dxf_path=dxf_path,
        docx_path=docx_path,
    )
    return manifest
