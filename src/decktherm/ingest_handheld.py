"""Path (b-lite) roof PDF/image base-plan + pinned IR/RGB photo pair ingestion."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from PIL import Image

from decktherm.cli_validation import (
    parse_finite_float,
    parse_optional_finite_float,
    parse_point2d_seq,
    parse_strict_int,
    require_str,
    validate_finite_positive,
    validate_lat_lon,
)
from decktherm.models import (
    STAGE1_ANOMALY_LABEL,
    ComplianceError,
    DryControlZone,
    GeoPoint,
    Point2D,
    RubberSheetTransform,
    SuspectZone,
    contains_wet_claim,
)
from decktherm.rubber_sheet import (
    cad_units_to_feet,
    polygon_area_shoelace,
    polygon_centroid,
    transform_point,
    transform_points,
)

MAX_BASE_PLAN_PIXELS = 50_000_000
ALLOWED_PHOTO_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}


@dataclass
class HandheldIngestionResult:
    """Outputs of Path (b-lite) roof plan + pinned IR/RGB ingestion."""

    width_px: int
    height_px: int
    total_roof_sqft: float
    roof_outline_img: list[Point2D]
    roof_outline_cad: list[Point2D]
    suspect_zones: list[SuspectZone]
    dry_control_zones: list[DryControlZone]
    rendered_base_plan_path: Path
    project_meta: dict[str, Any]


def _render_base_plan(base_plan_path: Path, page_index: int, out_dir: Path) -> tuple[Path, int, int]:
    """Load PNG/JPG or render PDF page via pypdfium2 v5 into RGB PNG with pixel bounds."""
    if not base_plan_path.is_file():
        raise FileNotFoundError(f"Base plan file not found: {base_plan_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    rendered_path = out_dir / "base_plan_rendered.png"
    suffix = base_plan_path.suffix.lower()

    if suffix == ".pdf":
        pdf = pdfium.PdfDocument(str(base_plan_path))
        try:
            if page_index < 0 or page_index >= len(pdf):
                raise ValueError(f"Requested base_plan_page={page_index}, but PDF has {len(pdf)} page(s).")
            page = pdf[page_index]
            try:
                w_pt, h_pt = page.get_size()
                if w_pt <= 0 or h_pt <= 0 or (w_pt * h_pt) > MAX_BASE_PLAN_PIXELS:
                    raise ValueError(
                        f"PDF page dimensions {w_pt:.0f}x{h_pt:.0f} exceed safety limit ({MAX_BASE_PLAN_PIXELS} px)."
                    )
                bitmap = page.render(scale=1.0)
                try:
                    pil_img = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
        finally:
            pdf.close()
        pil_img.save(rendered_path)
        return rendered_path, pil_img.width, pil_img.height

    if suffix in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        with Image.open(base_plan_path) as img:
            if img.width <= 0 or img.height <= 0 or (img.width * img.height) > MAX_BASE_PLAN_PIXELS:
                raise ValueError(
                    f"Base plan dimensions {img.width}x{img.height} exceed safety limit ({MAX_BASE_PLAN_PIXELS} px)."
                )
            rgb = img.convert("RGB")
            rgb.save(rendered_path)
            return rendered_path, rgb.width, rgb.height

    raise ValueError(f"Unsupported base-plan format {suffix!r}; expected .pdf, .png, or .jpg.")


def _synthesize_octagon(
    cx: float, cy: float, approx_sqft: float, tf: RubberSheetTransform
) -> list[Point2D]:
    """Build an 8-sided pixel polygon centered at (cx, cy) matching approx_sqft."""
    sqft_per_px2 = (tf.scale * cad_units_to_feet(tf.cad_units)) ** 2
    r_px = math.sqrt(max(approx_sqft, 25.0) / (math.pi * max(sqft_per_px2, 1e-6)))
    r_px = max(12.0, min(r_px, 250.0))
    return [
        Point2D(
            x=round(cx + r_px * math.cos(2.0 * math.pi * k / 8.0), 2),
            y=round(cy + r_px * math.sin(2.0 * math.pi * k / 8.0), 2),
        )
        for k in range(8)
    ]


def _resolve_photo_path(raw_path: object, pins_dir: Path, field_name: str = "photo_path") -> str | None:
    if raw_path is None:
        return None
    if not isinstance(raw_path, str):
        raise ValueError(f"Referenced {field_name} must be a string, got {type(raw_path).__name__}.")
    raw_clean = raw_path.strip()
    if not raw_clean:
        return None
    root = pins_dir.resolve()
    p = Path(raw_clean)
    if p.is_absolute():
        raise ValueError(f"Referenced {field_name} must be a relative path inside the bundle directory: {raw_clean!r}")
    candidate = (root / p).resolve()
    if not candidate.is_relative_to(root):
        raise ValueError(f"Referenced {field_name} escapes bundle directory: {raw_clean!r}")
    if candidate.suffix.lower() not in ALLOWED_PHOTO_EXTS:
        raise ValueError(
            f"Referenced {field_name} has disallowed extension {candidate.suffix!r}; allowed: {sorted(ALLOWED_PHOTO_EXTS)}"
        )
    if not candidate.is_file():
        raise FileNotFoundError(f"Referenced IR/RGB photo does not exist: {candidate}")
    return str(candidate.relative_to(root))


def _parse_geo(item: dict[str, Any], label: str) -> GeoPoint | None:
    lat_raw, lon_raw = item.get("lat"), item.get("lon")
    if (lat_raw is None) != (lon_raw is None):
        raise ValueError(f"{label} must specify both 'lat' and 'lon'.")
    if lat_raw is None:
        return None
    p_lat, p_lon = validate_lat_lon(
        parse_finite_float(lat_raw, f"{label}.lat"),
        parse_finite_float(lon_raw, f"{label}.lon"),
    )
    return GeoPoint(lat=p_lat, lon=p_lon)


def _parse_suspect_pins(
    raw_suspects: list[Any],
    pins_dir: Path,
    pins_json_path: Path,
    tf: RubberSheetTransform,
    cad_ft_factor: float,
    seen_zone_ids: set[str],
) -> list[SuspectZone]:
    suspect_zones: list[SuspectZone] = []
    for idx, item in enumerate(raw_suspects, start=1):
        if not isinstance(item, dict) or "u" not in item or "v" not in item:
            raise ValueError(f"Suspect pin #{idx} must be a JSON object with 'u' and 'v'.")
        raw_zid = require_str(item.get("zone_id"), f"suspect_pins[{idx}].zone_id")
        zone_id = (raw_zid.strip() if raw_zid is not None else "") or f"S-{idx:02d}"
        if zone_id[0] in ("=", "+", "-", "@", "\t", "\r"):
            raise ValueError(f"Suspect pin zone_id cannot start with formula character: {zone_id!r}")
        if zone_id in seen_zone_ids:
            raise ValueError(f"Duplicate zone_id {zone_id!r} in {pins_json_path}")
        seen_zone_ids.add(zone_id)

        u = parse_finite_float(item["u"], f"suspect_pins[{idx}].u")
        v = parse_finite_float(item["v"], f"suspect_pins[{idx}].v")
        notes = require_str(item.get("notes"), f"suspect_pins[{idx}].notes", default="") or ""
        if contains_wet_claim(notes):
            raise ComplianceError(f"Stage-1 suspect pin {zone_id} notes cannot claim wet insulation: {notes!r}")

        raw_poly = item.get("polygon_img")
        raw_sqft = item.get("approx_sqft")
        explicit_sqft = (
            validate_finite_positive(parse_finite_float(raw_sqft, f"{zone_id}.approx_sqft"), f"{zone_id}.approx_sqft")
            if raw_sqft is not None
            else None
        )
        if raw_poly is not None:
            if not isinstance(raw_poly, list) or len(raw_poly) < 3:
                raise ValueError(f"Suspect pin {zone_id} 'polygon_img' must be a list of at least 3 [x, y] points.")
            poly_img = [parse_point2d_seq(p, f"{zone_id}.polygon_img[{i}]") for i, p in enumerate(raw_poly)]
            poly_cad = transform_points(tf, poly_img)
            if explicit_sqft is not None:
                area_sqft = explicit_sqft
            else:
                area_sqft = round(polygon_area_shoelace(poly_cad) * (cad_ft_factor**2), 2)
                if area_sqft <= 0.0:
                    raise ValueError(
                        f"Suspect pin {zone_id} 'polygon_img' has non-positive area ({area_sqft} sq ft); "
                        "provide non-collinear vertices or explicit approx_sqft."
                    )
        else:
            approx_sqft = explicit_sqft if explicit_sqft is not None else 120.0
            poly_img = _synthesize_octagon(u, v, approx_sqft, tf)
            poly_cad = transform_points(tf, poly_img)
            area_sqft = approx_sqft

        cent_img = Point2D(x=u, y=v)
        cent_cad = transform_point(tf, cent_img)
        geo = _parse_geo(item, zone_id)
        photo_refs: list[str] = []
        for key in ("ir_image_path", "rgb_image_path"):
            resolved = _resolve_photo_path(item.get(key), pins_dir, key)
            if resolved:
                photo_refs.append(resolved)
        if "photo_refs" in item and item["photo_refs"] is not None:
            if not isinstance(item["photo_refs"], list):
                raise ValueError(f"Suspect pin {zone_id} 'photo_refs' must be a list.")
            for r_idx, ref in enumerate(item["photo_refs"]):
                resolved = _resolve_photo_path(ref, pins_dir, f"photo_refs[{r_idx}]")
                if resolved and resolved not in photo_refs:
                    photo_refs.append(resolved)

        max_temp = parse_optional_finite_float(item.get("max_temp_c"), f"{zone_id}.max_temp_c")
        ref_temp = parse_optional_finite_float(
            item.get("ambient_or_ref_temp_c"), f"{zone_id}.ambient_or_ref_temp_c"
        )
        delta_t = (
            parse_optional_finite_float(item.get("delta_t_c"), f"{zone_id}.delta_t_c")
            if item.get("delta_t_c") is not None
            else (round(max_temp - ref_temp, 2) if (max_temp is not None and ref_temp is not None) else None)
        )
        suspect_zones.append(
            SuspectZone(
                zone_id=zone_id,
                label=STAGE1_ANOMALY_LABEL,
                polygon_img=poly_img,
                polygon_cad=poly_cad,
                centroid_img=cent_img,
                centroid_cad=cent_cad,
                centroid_geo=geo,
                peak_img=cent_img,
                peak_cad=cent_cad,
                area_sqft=round(area_sqft, 2),
                max_temp_c=max_temp,
                mean_temp_c=max_temp,
                delta_t_c=delta_t,
                confidence="medium",
                source_mode="b-lite",
                photo_refs=photo_refs,
                notes=notes,
            )
        )
    return suspect_zones


def _parse_dry_control_pins(
    raw_dry: list[Any],
    pins_json_path: Path,
    tf: RubberSheetTransform,
    roof_outline_img: list[Point2D],
    suspect_zones: list[SuspectZone],
    seen_zone_ids: set[str],
) -> list[DryControlZone]:
    dry_controls: list[DryControlZone] = []
    for idx, item in enumerate(raw_dry, start=1):
        if not isinstance(item, dict) or "u" not in item or "v" not in item:
            raise ValueError(f"Dry control pin #{idx} must be a JSON object with 'u' and 'v'.")
        raw_zid = require_str(item.get("zone_id"), f"dry_control_pins[{idx}].zone_id")
        zone_id = (raw_zid.strip() if raw_zid is not None else "") or f"DC-{idx:02d}"
        if zone_id[0] in ("=", "+", "-", "@", "\t", "\r"):
            raise ValueError(f"Dry control pin zone_id cannot start with formula character: {zone_id!r}")
        if zone_id in seen_zone_ids:
            raise ValueError(f"Duplicate zone_id {zone_id!r} in {pins_json_path}")
        seen_zone_ids.add(zone_id)
        u = parse_finite_float(item["u"], f"{zone_id}.u")
        v = parse_finite_float(item["v"], f"{zone_id}.v")
        raw_dc_sqft = item.get("approx_sqft")
        approx_sqft = (
            validate_finite_positive(parse_finite_float(raw_dc_sqft, f"{zone_id}.approx_sqft"), f"{zone_id}.approx_sqft")
            if raw_dc_sqft is not None
            else 100.0
        )
        poly_img = _synthesize_octagon(u, v, approx_sqft, tf)
        cent_img = Point2D(x=u, y=v)
        dry_controls.append(
            DryControlZone(
                zone_id=zone_id,
                polygon_img=poly_img,
                polygon_cad=transform_points(tf, poly_img),
                centroid_img=cent_img,
                centroid_cad=transform_point(tf, cent_img),
                centroid_geo=_parse_geo(item, zone_id),
                area_sqft=round(approx_sqft, 2),
                mean_temp_c=parse_optional_finite_float(item.get("mean_temp_c"), f"{zone_id}.mean_temp_c"),
            )
        )

    if len(dry_controls) < 2:
        outline_cent = polygon_centroid(roof_outline_img)
        xs = [p.x for p in roof_outline_img]
        ys = [p.y for p in roof_outline_img]
        candidates = [
            Point2D(x=min(xs) + 0.18 * (max(xs) - min(xs)), y=min(ys) + 0.18 * (max(ys) - min(ys))),
            Point2D(x=max(xs) - 0.18 * (max(xs) - min(xs)), y=max(ys) - 0.18 * (max(ys) - min(ys))),
            outline_cent,
        ]
        for pt in candidates:
            if len(dry_controls) >= 2:
                break
            if any(math.hypot(pt.x - s.centroid_img.x, pt.y - s.centroid_img.y) < 30.0 for s in suspect_zones):
                continue
            idx = len(dry_controls) + 1
            dc_id = f"DC-{idx:02d}"
            while dc_id in seen_zone_ids:
                idx += 1
                dc_id = f"DC-{idx:02d}"
            seen_zone_ids.add(dc_id)
            poly_img = _synthesize_octagon(pt.x, pt.y, 100.0, tf)
            dry_controls.append(
                DryControlZone(
                    zone_id=dc_id,
                    polygon_img=poly_img,
                    polygon_cad=transform_points(tf, poly_img),
                    centroid_img=pt,
                    centroid_cad=transform_point(tf, pt),
                    area_sqft=100.0,
                )
            )
    return dry_controls


def ingest_handheld(
    base_plan_path: Path,
    pins_json_path: Path,
    tf: RubberSheetTransform,
    out_dir: Path,
    roof_sqft_override: float | None = None,
) -> HandheldIngestionResult:
    """Ingest a roof plan PDF/image + pinned IR/RGB photo JSON (no night-TPO SfM)."""
    if not pins_json_path.is_file():
        raise FileNotFoundError(f"Pins JSON not found: {pins_json_path}")
    if roof_sqft_override is not None:
        roof_sqft_override = validate_finite_positive(roof_sqft_override, "roof_sqft")

    pins_data = json.loads(pins_json_path.read_text(encoding="utf-8"))
    if not isinstance(pins_data, dict):
        raise ValueError("pins.json must be a JSON object with 'suspect_pins'.")
    raw_page = pins_data.get("base_plan_page", 0)
    page_index = 0 if raw_page is None else parse_strict_int(raw_page, "base_plan_page", min_val=0)
    rendered_path, width_px, height_px = _render_base_plan(base_plan_path, page_index=page_index, out_dir=out_dir)

    raw_meta = pins_data.get("project_meta", {})
    if not isinstance(raw_meta, dict):
        raise ValueError("pins.json 'project_meta' must be a JSON object.")
    project_meta = dict(raw_meta)
    for k, v in project_meta.items():
        if isinstance(v, str) and contains_wet_claim(v):
            raise ComplianceError(f"Stage-1 project_meta[{k!r}] cannot assert wet insulation.")

    raw_outline = pins_data.get("roof_outline_img")
    if raw_outline is not None:
        if not isinstance(raw_outline, list) or len(raw_outline) < 3:
            raise ValueError("pins.json 'roof_outline_img' must be a list of at least 3 [x, y] points.")
        roof_outline_img = [parse_point2d_seq(pt, f"roof_outline_img[{i}]") for i, pt in enumerate(raw_outline)]
    else:
        roof_outline_img = [
            Point2D(x=0.0, y=0.0),
            Point2D(x=float(width_px), y=0.0),
            Point2D(x=float(width_px), y=float(height_px)),
            Point2D(x=0.0, y=float(height_px)),
        ]
    roof_outline_cad = transform_points(tf, roof_outline_img)
    cad_ft_factor = cad_units_to_feet(tf.cad_units)
    cad_outline_sqft = polygon_area_shoelace(roof_outline_cad) * (cad_ft_factor**2)

    if roof_sqft_override is not None:
        total_roof_sqft = float(roof_sqft_override)
    elif pins_data.get("total_roof_sqft") is not None:
        total_roof_sqft = validate_finite_positive(
            parse_finite_float(pins_data["total_roof_sqft"], "total_roof_sqft"), "total_roof_sqft"
        )
    else:
        total_roof_sqft = round(cad_outline_sqft, 2)
    if total_roof_sqft <= 0.0:
        raise ValueError(
            f"Computed total_roof_sqft ({total_roof_sqft}) must be > 0; check roof_outline_img or provide --roof-sqft."
        )

    raw_suspects = pins_data.get("suspect_pins", [])
    if not isinstance(raw_suspects, list) or not raw_suspects:
        raise ValueError("pins.json must include at least one entry in 'suspect_pins'.")
    raw_dry = pins_data.get("dry_control_pins", [])
    if not isinstance(raw_dry, list):
        raise ValueError("pins.json 'dry_control_pins' must be a JSON array.")

    seen_zone_ids: set[str] = set()
    suspect_zones = _parse_suspect_pins(
        raw_suspects, pins_json_path.parent, pins_json_path, tf, cad_ft_factor, seen_zone_ids
    )
    dry_controls = _parse_dry_control_pins(
        raw_dry, pins_json_path, tf, roof_outline_img, suspect_zones, seen_zone_ids
    )

    return HandheldIngestionResult(
        width_px=width_px,
        height_px=height_px,
        total_roof_sqft=round(total_roof_sqft, 2),
        roof_outline_img=roof_outline_img,
        roof_outline_cad=roof_outline_cad,
        suspect_zones=suspect_zones,
        dry_control_zones=dry_controls,
        rendered_base_plan_path=rendered_path,
        project_meta=project_meta,
    )
