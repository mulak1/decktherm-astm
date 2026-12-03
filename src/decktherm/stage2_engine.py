"""Stage-2 ASTM C1153 Ground-Truth Verification Engine."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from decktherm.cli_validation import load_on_roof_json, validate_out_dir, validate_range
from decktherm.diagram_render import render_stage2_diagram
from decktherm.docx_export import export_stage2_docx
from decktherm.dxf_export import export_stage2_dxf
from decktherm.ground_truth_parser import normalize_classification, parse_ground_truth
from decktherm.models import (
    PinResolution,
    Stage1Manifest,
    Stage2Manifest,
    ZoneResolution,
)
from decktherm.pdf_export import export_stage2_pdf
from decktherm.rubber_sheet import point_in_polygon

FALSE_POSITIVE_CATEGORIES = (
    "False Positive (Ponding)",
    "False Positive (Thermal Bridge)",
    "False Positive (Ballast)",
    "False Positive (HVAC)",
)

__all__ = ["FALSE_POSITIVE_CATEGORIES", "normalize_classification", "parse_ground_truth", "run_stage2"]


def _apportion_non_wet_area(
    non_wet_pins: list[PinResolution],
    total_pins: int,
    zone_sqft: float,
    target_non_wet_sqft: float,
    fp_breakdown: dict[str, float],
) -> tuple[float, list[tuple[str, int]]]:
    """Proportionally allocate non-wet area across Dry and False Positive categories."""
    non_wet_counts = Counter(p.status for p in non_wet_pins).most_common()
    cat_allocs = [
        (cat, round(zone_sqft * cnt / total_pins, 2))
        for cat, cnt in non_wet_counts
    ]
    residual = round(target_non_wet_sqft - sum(a for _, a in cat_allocs), 2)
    if cat_allocs and abs(residual) > 0:
        cat0, alloc0 = cat_allocs[0]
        cat_allocs[0] = (cat0, round(alloc0 + residual, 2))
    dry_added = 0.0
    for cat, alloc in cat_allocs:
        if cat == "Dry":
            dry_added += alloc
        elif cat in fp_breakdown:
            fp_breakdown[cat] += alloc
    return dry_added, non_wet_counts


def _bucket_pins_by_zone(
    s1: Stage1Manifest, pin_resolutions: list[PinResolution]
) -> tuple[dict[str, list[PinResolution]], list[PinResolution]]:
    pin_to_zone: dict[str, str] = {p.pin_id: p.zone_id for p in s1.core_cut_pins}
    for tp in s1.tramex_grid_points:
        if tp.zone_id:
            pin_to_zone[tp.point_id] = tp.zone_id
    dry_pin_ids = {p.pin_id for p in s1.core_cut_pins if p.zone_type == "dry_control"}
    suspect_zone_ids = {z.zone_id for z in s1.suspect_zones}

    zone_pins: dict[str, list[PinResolution]] = {z.zone_id: [] for z in s1.suspect_zones}
    enriched: list[PinResolution] = []
    for res in pin_resolutions:
        resolved_zid = (
            res.zone_id
            if res.zone_id in suspect_zone_ids
            else (res.pin_id if res.pin_id in suspect_zone_ids else pin_to_zone.get(res.pin_id))
        )
        if resolved_zid is None and res.cad_xy is not None:
            for sz in s1.suspect_zones:
                if point_in_polygon(res.cad_xy, sz.polygon_cad):
                    resolved_zid = sz.zone_id
                    break
        updated = res.model_copy(update={"zone_id": resolved_zid or res.zone_id})
        enriched.append(updated)
        if res.pin_id not in dry_pin_ids and resolved_zid in zone_pins:
            zone_pins[resolved_zid].append(updated)
    return zone_pins, enriched


def _resolve_suspect_zones(
    s1: Stage1Manifest, zone_pins: dict[str, list[PinResolution]]
) -> tuple[list[ZoneResolution], list[ZoneResolution], list[ZoneResolution], float, float, float, list[str], dict[str, float]]:
    verified_wet_zones: list[ZoneResolution] = []
    cleared_zones: list[ZoneResolution] = []
    unresolved_zones: list[ZoneResolution] = []
    verified_wet_sqft = dry_sqft = unresolved_suspect_sqft = 0.0
    unresolved_zone_ids: list[str] = []
    fp_breakdown: dict[str, float] = {cat: 0.0 for cat in FALSE_POSITIVE_CATEGORIES}

    for sz in s1.suspect_zones:
        pins = zone_pins.get(sz.zone_id, [])
        if not pins:
            unresolved_suspect_sqft += sz.area_sqft
            unresolved_zone_ids.append(sz.zone_id)
            unresolved_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id, status="UNRESOLVED_PENDING_VERIFICATION", area_sqft=sz.area_sqft,
                    verified_wet_sqft=0.0, resolved_pin_count=0, wet_pin_count=0, non_wet_pin_count=0,
                    mixed_pins=False, polygon_cad=sz.polygon_cad, polygon_img=sz.polygon_img,
                    notes="No ground-truth core/Tramex pins resolved; excluded from verified wet area.",
                )
            )
            continue

        wet_count = sum(1 for p in pins if p.status == "Wet")
        non_wet_pins = [p for p in pins if p.status != "Wet"]
        non_wet_count = len(non_wet_pins)

        if wet_count == len(pins):
            verified_wet_sqft += sz.area_sqft
            verified_wet_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id, status="Wet", area_sqft=sz.area_sqft, verified_wet_sqft=sz.area_sqft,
                    resolved_pin_count=len(pins), wet_pin_count=wet_count, non_wet_pin_count=0,
                    mixed_pins=False, polygon_cad=sz.polygon_cad, polygon_img=sz.polygon_img,
                    notes="Confirmed wet via ground-truth verification.",
                )
            )
        elif wet_count == 0:
            dry_added, non_wet_counts = _apportion_non_wet_area(non_wet_pins, len(pins), sz.area_sqft, sz.area_sqft, fp_breakdown)
            dry_sqft += dry_added
            dom_status = non_wet_counts[0][0]
            mixed_pins = len(non_wet_counts) > 1
            non_wet_desc = ", ".join(f"{cnt} {cat}" for cat, cnt in non_wet_counts)
            cleared_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id,
                    status=dom_status if not mixed_pins else f"Cleared Mixed ({dom_status} majority)",
                    area_sqft=sz.area_sqft, verified_wet_sqft=0.0, resolved_pin_count=len(pins),
                    wet_pin_count=0, non_wet_pin_count=non_wet_count, mixed_pins=mixed_pins,
                    polygon_cad=sz.polygon_cad, polygon_img=sz.polygon_img,
                    notes=(
                        f"Cleared as {dom_status}; excluded from verified wet area."
                        if not mixed_pins
                        else f"Cleared mixed pins ({non_wet_desc}); proportional area applied."
                    ),
                )
            )
        else:
            zone_wet = round(sz.area_sqft * (wet_count / len(pins)), 2)
            rem_non_wet = round(sz.area_sqft - zone_wet, 2)
            verified_wet_sqft += zone_wet
            dry_added, non_wet_counts = _apportion_non_wet_area(non_wet_pins, len(pins), sz.area_sqft, rem_non_wet, fp_breakdown)
            dry_sqft += dry_added
            non_wet_desc = ", ".join(f"{cnt} {cat}" for cat, cnt in non_wet_counts)
            verified_wet_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id, status="Partial Wet (Mixed Pins)", area_sqft=sz.area_sqft,
                    verified_wet_sqft=zone_wet, resolved_pin_count=len(pins), wet_pin_count=wet_count,
                    non_wet_pin_count=non_wet_count, mixed_pins=True, polygon_cad=sz.polygon_cad,
                    polygon_img=sz.polygon_img,
                    notes=f"Mixed pins ({wet_count} Wet, {non_wet_desc}); proportional area applied.",
                )
            )

    return (
        verified_wet_zones, cleared_zones, unresolved_zones,
        round(verified_wet_sqft, 2), round(dry_sqft, 2), round(unresolved_suspect_sqft, 2),
        unresolved_zone_ids, {k: round(v, 2) for k, v in fp_breakdown.items()},
    )


def _resolve_stage1_bg_path(s1: Stage1Manifest, stage1_manifest_path: Path) -> Path | None:
    if not s1.rendered_base_plan_path:
        return None
    root = stage1_manifest_path.resolve().parent
    raw = Path(s1.rendered_base_plan_path)
    cand = raw.resolve() if raw.is_absolute() else (root / raw).resolve()
    if not cand.is_relative_to(root):
        raise ValueError(f"Stage-1 rendered_base_plan_path escapes Stage-1 directory: {s1.rendered_base_plan_path!r}")
    return cand


def run_stage2(
    stage1_manifest_path: Path,
    ground_truth_path: Path,
    out_dir: Path,
    ibc_threshold_pct: float = 25.0,
    ground_truth_format: str = "auto",
    on_roof_json: Path | None = None,
    tramex_wet_pct: float = 70.0,
) -> Stage2Manifest:
    """Resolve Stage-1 unverified anomalies against field ground truth and export deliverables."""
    ibc_threshold_pct = validate_range(ibc_threshold_pct, "ibc_threshold", 0.0, 100.0, min_inclusive=False, max_inclusive=True)
    tramex_wet_pct = validate_range(tramex_wet_pct, "tramex_wet_pct", 0.0, 100.0, min_inclusive=True, max_inclusive=True)
    if not stage1_manifest_path.is_file():
        raise FileNotFoundError(f"Stage-1 manifest not found: {stage1_manifest_path}")
    if not ground_truth_path.is_file():
        raise FileNotFoundError(f"Ground-truth file not found: {ground_truth_path}")
    on_roof_data = load_on_roof_json(on_roof_json) if on_roof_json is not None else None

    s1 = Stage1Manifest.model_validate_json(stage1_manifest_path.read_text(encoding="utf-8"))
    pin_resolutions = parse_ground_truth(ground_truth_path, fmt=ground_truth_format, tramex_wet_pct=tramex_wet_pct)
    bg_path = _resolve_stage1_bg_path(s1, stage1_manifest_path)
    validate_out_dir(out_dir)

    weather = s1.weather.model_copy(deep=True)
    if on_roof_data is not None:
        weather.on_roof_editable_fields.update(on_roof_data)

    zone_pins, enriched_resolutions = _bucket_pins_by_zone(s1, pin_resolutions)
    (
        verified_wet_zones, cleared_zones, unresolved_zones,
        verified_wet_sqft, dry_sqft, unresolved_suspect_sqft,
        unresolved_zone_ids, fp_breakdown,
    ) = _resolve_suspect_zones(s1, zone_pins)

    fp_total = round(sum(fp_breakdown.values()), 2)
    suspect_total_sqft = round(sum(z.area_sqft for z in s1.suspect_zones), 2)
    raw_wet_pct = (100.0 * verified_wet_sqft / s1.total_roof_sqft) if s1.total_roof_sqft > 0 else 0.0
    verified_wet_pct = round(raw_wet_pct, 2)
    exceeds = raw_wet_pct > ibc_threshold_pct
    recommendation = (
        "FULL_REPLACEMENT_RECOMMENDED" if exceeds
        else ("LOCALIZED_TEAR_OFF_RECOVER_ELIGIBLE" if verified_wet_sqft > 0 else "NO_VERIFIED_WET_DETECTED")
    )

    manifest_path = out_dir / "stage2_manifest.json"
    dxf_path = out_dir / "deliverable_aligned.dxf"
    diagram_path = out_dir / "stage2_diagram.png"
    docx_path = out_dir / "deliverable_appendix_b.docx"
    pdf_path = out_dir / "deliverable_client_report.pdf"

    s2 = Stage2Manifest(
        stage1_manifest_path=stage1_manifest_path.name,
        mode=s1.mode,
        project_meta=s1.project_meta,
        source_image_path=s1.source_image_path,
        rendered_base_plan_path=s1.rendered_base_plan_path,
        source_width_px=s1.source_width_px,
        source_height_px=s1.source_height_px,
        roof_outline_img=s1.roof_outline_img,
        roof_outline_cad=s1.roof_outline_cad,
        total_roof_sqft=s1.total_roof_sqft,
        suspect_total_sqft=suspect_total_sqft,
        verified_wet_sqft=verified_wet_sqft,
        verified_wet_pct=verified_wet_pct,
        ibc_threshold_pct=ibc_threshold_pct,
        exceeds_ibc_threshold=exceeds,
        recommendation=recommendation,
        dry_sqft=dry_sqft,
        unresolved_suspect_sqft=unresolved_suspect_sqft,
        unresolved_zone_ids=unresolved_zone_ids,
        false_positive_sqft_total=fp_total,
        false_positive_breakdown_sqft=fp_breakdown,
        verified_wet_zones=verified_wet_zones,
        cleared_zones=cleared_zones,
        unresolved_zones=unresolved_zones,
        pin_resolutions=enriched_resolutions,
        dry_control_zones=s1.dry_control_zones,
        core_cut_pins=s1.core_cut_pins,
        weather=weather,
        rubber_sheet_transform=s1.rubber_sheet_transform,
        artifacts={
            "stage2_manifest": str(manifest_path),
            "deliverable_aligned_dxf": str(dxf_path),
            "stage2_diagram_png": str(diagram_path),
            "deliverable_appendix_b_docx": str(docx_path),
            "deliverable_client_report_pdf": str(pdf_path),
        },
    )

    export_stage2_dxf(s1, s2, dxf_path)
    render_stage2_diagram(s2, bg_path, diagram_path)
    export_stage2_docx(s2, diagram_path, docx_path)
    export_stage2_pdf(s2, diagram_path, pdf_path)
    manifest_path.write_text(s2.model_dump_json(indent=2), encoding="utf-8")
    return s2
