"""Stage-2 ASTM C1153 Ground-Truth Verification Engine."""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path
from typing import Any

from decktherm.diagram_render import render_stage2_diagram
from decktherm.docx_export import export_stage2_docx
from decktherm.dxf_export import export_stage2_dxf
from decktherm.models import (
    CANONICAL_CLASSIFICATIONS,
    PinResolution,
    Point2D,
    Stage1Manifest,
    Stage2Classification,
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


def normalize_classification(raw: str) -> Stage2Classification:
    """Normalize user/field labels onto the 6 canonical ASTM C1153 Stage-2 classes."""
    val = " ".join(raw.strip().lower().replace("_", " ").replace("-", " ").split())
    if val in ("wet", "verified wet", "confirmed wet", "moisture", "wet insulation"):
        return "Wet"
    if val in ("dry", "confirmed dry", "baseline dry", "dry control"):
        return "Dry"
    if "ponding" in val or val in ("fp ponding", "standing water"):
        return "False Positive (Ponding)"
    if "thermal bridge" in val or "bridging" in val or val == "fp thermal bridge":
        return "False Positive (Thermal Bridge)"
    if "ballast" in val or val == "fp ballast":
        return "False Positive (Ballast)"
    if "hvac" in val or "exhaust" in val or val == "fp hvac":
        return "False Positive (HVAC)"
    raise ValueError(
        f"Unrecognized ground-truth classification {raw!r}. "
        f"Allowed: {', '.join(CANONICAL_CLASSIFICATIONS)}"
    )


def _lookup_alias(row: dict[str, str], aliases: tuple[str, ...]) -> str | None:
    lowered = {k.strip().lower(): v for k, v in row.items() if k is not None}
    for alias in aliases:
        if alias in lowered and lowered[alias] is not None and str(lowered[alias]).strip() != "":
            return str(lowered[alias]).strip()
    return None


def _parse_optional_float(val: str | None) -> float | None:
    if val is None:
        return None
    try:
        return float(val.strip().rstrip("%"))
    except ValueError:
        return None


def parse_ground_truth(
    path: Path,
    fmt: str = "auto",
    tramex_wet_pct: float = 70.0,
) -> list[PinResolution]:
    """Auto-detect and parse PWA JSON taps, Tramex Meters CSV, or 2-min batch-close JSON/CSV."""
    if not path.exists():
        raise FileNotFoundError(f"Ground-truth file not found: {path}")

    suffix = path.suffix.lower()
    if suffix == ".csv" or fmt == "tramex":
        text = path.read_text(encoding="utf-8")
        reader = csv.DictReader(text.splitlines())
        resolutions: list[PinResolution] = []
        headers_low = {h.strip().lower() for h in (reader.fieldnames or [])}
        is_tramex = bool(
            headers_low & {"reading_pct", "moisture_pct", "tramex_pct", "impedance", "reading", "value"}
        ) or fmt == "tramex"
        src_name: Any = "tramex_csv" if is_tramex else "batch_close_json"

        for row in reader:
            pin_id = _lookup_alias(row, ("pin_id", "point_id", "id", "tag", "point"))
            if not pin_id:
                raise ValueError(f"CSV ground-truth row missing pin_id/point_id: {row}")
            zone_id = _lookup_alias(row, ("zone_id", "zone"))
            reading = _parse_optional_float(
                _lookup_alias(row, ("reading_pct", "moisture_pct", "tramex_pct", "impedance", "reading", "value"))
            )
            raw_cls = _lookup_alias(row, ("classification", "status", "result", "verdict"))
            notes = _lookup_alias(row, ("notes", "comment")) or ""
            cx = _parse_optional_float(_lookup_alias(row, ("cad_x",)))
            cy = _parse_optional_float(_lookup_alias(row, ("cad_y",)))
            cad_xy = Point2D(x=cx, y=cy) if (cx is not None and cy is not None) else None

            if raw_cls:
                status = normalize_classification(raw_cls)
            elif reading is not None:
                status = "Wet" if reading >= tramex_wet_pct else "Dry"
            else:
                raise ValueError(f"Row for {pin_id} has neither classification nor numeric reading.")

            resolutions.append(
                PinResolution(
                    pin_id=pin_id,
                    zone_id=zone_id,
                    status=status,
                    source=src_name,
                    moisture_reading=reading,
                    cad_xy=cad_xy,
                    notes=notes,
                )
            )
        return resolutions

    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        # Case A: batch-close mapping {"resolutions": {"CC-01": "Wet", ...}}
        if isinstance(data, dict) and isinstance(data.get("resolutions"), dict):
            out: list[PinResolution] = []
            for pid, val in data["resolutions"].items():
                if isinstance(val, str):
                    out.append(
                        PinResolution(
                            pin_id=str(pid),
                            status=normalize_classification(val),
                            source="batch_close_json",
                        )
                    )
                elif isinstance(val, dict):
                    raw_status = val.get("classification") or val.get("status") or val.get("verdict")
                    reading = (
                        val.get("tramex_pct")
                        if val.get("tramex_pct") is not None
                        else val.get("moisture_reading")
                    )
                    out.append(
                        PinResolution(
                            pin_id=str(pid),
                            zone_id=val.get("zone_id"),
                            status=normalize_classification(str(raw_status)),
                            source="batch_close_json",
                            moisture_reading=float(reading) if reading is not None else None,
                            core_photo_ref=val.get("core_photo_ref"),
                            notes=str(val.get("notes") or ""),
                        )
                    )
            return out

        # Case B: PWA taps or list-based batch close
        if isinstance(data, list):
            items = data
            detected_source: Any = "pwa_json" if fmt in ("auto", "pwa") else "batch_close_json"
        elif isinstance(data, dict) and ("taps" in data or "pins" in data):
            items = data.get("taps") if "taps" in data else data.get("pins", [])
            is_pwa = (
                fmt == "pwa"
                or "taps" in data
                or str(data.get("source", "")).lower().startswith("pwa")
                or any(isinstance(i, dict) and "timestamp" in i for i in items)
            )
            detected_source = "pwa_json" if is_pwa else "batch_close_json"
        else:
            raise ValueError(f"Unsupported JSON ground-truth structure in {path}")

        res_list: list[PinResolution] = []
        for item in items:
            pid = str(item.get("pin_id") or item.get("point_id") or item.get("id") or "").strip()
            if not pid:
                raise ValueError(f"JSON ground-truth entry missing pin_id: {item}")
            raw_cls = item.get("classification") or item.get("status") or item.get("verdict")
            reading = item.get("tramex_pct") if item.get("tramex_pct") is not None else item.get("moisture_reading")
            if raw_cls:
                status = normalize_classification(str(raw_cls))
            elif reading is not None:
                status = "Wet" if float(reading) >= tramex_wet_pct else "Dry"
            else:
                raise ValueError(f"Ground-truth entry {pid} missing classification.")
            cad_xy = None
            if item.get("cad_x") is not None and item.get("cad_y") is not None:
                cad_xy = Point2D(x=float(item["cad_x"]), y=float(item["cad_y"]))
            res_list.append(
                PinResolution(
                    pin_id=pid,
                    zone_id=item.get("zone_id"),
                    status=status,
                    source=detected_source,
                    moisture_reading=float(reading) if reading is not None else None,
                    core_photo_ref=item.get("core_photo_ref"),
                    cad_xy=cad_xy,
                    notes=str(item.get("notes") or ""),
                )
            )
        return res_list

    raise ValueError(f"Unsupported ground-truth file extension {suffix!r}; expected .csv or .json.")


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
    s1 = Stage1Manifest.model_validate_json(stage1_manifest_path.read_text(encoding="utf-8"))
    out_dir.mkdir(parents=True, exist_ok=True)

    weather = s1.weather.model_copy(deep=True)
    if on_roof_json is not None and on_roof_json.exists():
        on_roof = json.loads(on_roof_json.read_text(encoding="utf-8"))
        weather.on_roof_editable_fields.update(on_roof)

    pin_resolutions = parse_ground_truth(
        ground_truth_path, fmt=ground_truth_format, tramex_wet_pct=tramex_wet_pct
    )

    pin_to_zone: dict[str, str] = {p.pin_id: p.zone_id for p in s1.core_cut_pins}
    for tp in s1.tramex_grid_points:
        if tp.zone_id:
            pin_to_zone[tp.point_id] = tp.zone_id
    dry_pin_ids = {p.pin_id for p in s1.core_cut_pins if p.zone_type == "dry_control"}
    suspect_zone_ids = {z.zone_id for z in s1.suspect_zones}

    # Resolve zone_id onto each PinResolution and bucket by suspect zone
    zone_pins: dict[str, list[PinResolution]] = {z.zone_id: [] for z in s1.suspect_zones}
    enriched_resolutions: list[PinResolution] = []
    for res in pin_resolutions:
        resolved_zid = (
            res.zone_id
            if res.zone_id in suspect_zone_ids
            else (
                res.pin_id
                if res.pin_id in suspect_zone_ids
                else pin_to_zone.get(res.pin_id)
            )
        )
        if resolved_zid is None and res.cad_xy is not None:
            for sz in s1.suspect_zones:
                if point_in_polygon(res.cad_xy, sz.polygon_cad):
                    resolved_zid = sz.zone_id
                    break
        updated = res.model_copy(update={"zone_id": resolved_zid or res.zone_id})
        enriched_resolutions.append(updated)
        if res.pin_id in dry_pin_ids:
            continue
        if resolved_zid in zone_pins:
            zone_pins[resolved_zid].append(updated)

    verified_wet_zones: list[ZoneResolution] = []
    cleared_zones: list[ZoneResolution] = []
    unresolved_zones: list[ZoneResolution] = []

    verified_wet_sqft = 0.0
    dry_sqft = 0.0
    unresolved_suspect_sqft = 0.0
    unresolved_zone_ids: list[str] = []
    fp_breakdown: dict[str, float] = {cat: 0.0 for cat in FALSE_POSITIVE_CATEGORIES}

    for sz in s1.suspect_zones:
        pins = zone_pins.get(sz.zone_id, [])
        if not pins:
            unresolved_suspect_sqft += sz.area_sqft
            unresolved_zone_ids.append(sz.zone_id)
            unresolved_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id,
                    status="UNRESOLVED_PENDING_VERIFICATION",
                    area_sqft=sz.area_sqft,
                    verified_wet_sqft=0.0,
                    resolved_pin_count=0,
                    wet_pin_count=0,
                    non_wet_pin_count=0,
                    mixed_pins=False,
                    polygon_cad=sz.polygon_cad,
                    polygon_img=sz.polygon_img,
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
                    zone_id=sz.zone_id,
                    status="Wet",
                    area_sqft=sz.area_sqft,
                    verified_wet_sqft=sz.area_sqft,
                    resolved_pin_count=len(pins),
                    wet_pin_count=wet_count,
                    non_wet_pin_count=0,
                    mixed_pins=False,
                    polygon_cad=sz.polygon_cad,
                    polygon_img=sz.polygon_img,
                    notes="Confirmed wet via ground-truth verification.",
                )
            )
        elif wet_count == 0:
            dom_status = Counter(p.status for p in non_wet_pins).most_common(1)[0][0]
            if dom_status == "Dry":
                dry_sqft += sz.area_sqft
            elif dom_status in fp_breakdown:
                fp_breakdown[dom_status] += sz.area_sqft
            cleared_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id,
                    status=dom_status,
                    area_sqft=sz.area_sqft,
                    verified_wet_sqft=0.0,
                    resolved_pin_count=len(pins),
                    wet_pin_count=0,
                    non_wet_pin_count=non_wet_count,
                    mixed_pins=False,
                    polygon_cad=sz.polygon_cad,
                    polygon_img=sz.polygon_img,
                    notes=f"Cleared as {dom_status}; excluded from verified wet area.",
                )
            )
        else:
            frac_wet = wet_count / len(pins)
            zone_wet = round(sz.area_sqft * frac_wet, 2)
            rem_non_wet = round(sz.area_sqft - zone_wet, 2)
            verified_wet_sqft += zone_wet
            non_wet_counts = Counter(p.status for p in non_wet_pins).most_common()
            cat_allocs = [
                (cat, round(sz.area_sqft * cnt / len(pins), 2))
                for cat, cnt in non_wet_counts
            ]
            residual = round(rem_non_wet - sum(a for _, a in cat_allocs), 2)
            if cat_allocs and abs(residual) > 0:
                cat0, alloc0 = cat_allocs[0]
                cat_allocs[0] = (cat0, round(alloc0 + residual, 2))
            for cat, alloc in cat_allocs:
                if cat == "Dry":
                    dry_sqft += alloc
                elif cat in fp_breakdown:
                    fp_breakdown[cat] += alloc
            non_wet_desc = ", ".join(f"{cnt} {cat}" for cat, cnt in non_wet_counts)
            verified_wet_zones.append(
                ZoneResolution(
                    zone_id=sz.zone_id,
                    status="Partial Wet (Mixed Pins)",
                    area_sqft=sz.area_sqft,
                    verified_wet_sqft=zone_wet,
                    resolved_pin_count=len(pins),
                    wet_pin_count=wet_count,
                    non_wet_pin_count=non_wet_count,
                    mixed_pins=True,
                    polygon_cad=sz.polygon_cad,
                    polygon_img=sz.polygon_img,
                    notes=f"Mixed pins ({wet_count} Wet, {non_wet_desc}); proportional area applied.",
                )
            )

    verified_wet_sqft = round(verified_wet_sqft, 2)
    dry_sqft = round(dry_sqft, 2)
    unresolved_suspect_sqft = round(unresolved_suspect_sqft, 2)
    fp_breakdown = {k: round(v, 2) for k, v in fp_breakdown.items()}
    fp_total = round(sum(fp_breakdown.values()), 2)
    suspect_total_sqft = round(sum(z.area_sqft for z in s1.suspect_zones), 2)
    verified_wet_pct = round(
        (100.0 * verified_wet_sqft / s1.total_roof_sqft) if s1.total_roof_sqft > 0 else 0.0,
        2,
    )
    exceeds = verified_wet_pct > ibc_threshold_pct

    if exceeds:
        recommendation = "FULL_REPLACEMENT_RECOMMENDED"
    elif verified_wet_sqft > 0:
        recommendation = "LOCALIZED_TEAR_OFF_RECOVER_ELIGIBLE"
    else:
        recommendation = "NO_VERIFIED_WET_DETECTED"

    manifest_path = out_dir / "stage2_manifest.json"
    dxf_path = out_dir / "deliverable_aligned.dxf"
    diagram_path = out_dir / "stage2_diagram.png"
    docx_path = out_dir / "deliverable_appendix_b.docx"
    pdf_path = out_dir / "deliverable_client_report.pdf"

    s2 = Stage2Manifest(
        stage1_manifest_path=str(stage1_manifest_path.resolve()),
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

    bg_path = Path(s1.rendered_base_plan_path) if s1.rendered_base_plan_path else None
    export_stage2_dxf(s1, s2, dxf_path)
    render_stage2_diagram(s2, bg_path, diagram_path)
    export_stage2_docx(s2, diagram_path, docx_path)
    export_stage2_pdf(s2, diagram_path, pdf_path)
    manifest_path.write_text(s2.model_dump_json(indent=2), encoding="utf-8")
    return s2
