"""Path (b-lite) roof PDF/image base-plan + pinned IR/RGB photo pair ingestion."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image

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
    project_meta: dict


def _render_base_plan(base_plan_path: Path, page_index: int, out_dir: Path) -> tuple[Path, int, int]:
    """Load PNG/JPG or render PDF page via pypdfium2 v5 into RGB PNG."""
    if not base_plan_path.exists():
        raise FileNotFoundError(f"Base plan file not found: {base_plan_path}")

    out_dir.mkdir(parents=True, exist_ok=True)
    rendered_path = out_dir / "base_plan_rendered.png"
    suffix = base_plan_path.suffix.lower()

    if suffix == ".pdf":
        pdf = pdfium.PdfDocument(str(base_plan_path))
        try:
            if page_index < 0 or page_index >= len(pdf):
                raise ValueError(
                    f"Requested base_plan_page={page_index}, but PDF has {len(pdf)} page(s)."
                )
            page = pdf[page_index]
            try:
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
            rgb = img.convert("RGB")
            rgb.save(rendered_path)
            return rendered_path, rgb.width, rgb.height

    raise ValueError(
        f"Unsupported base-plan format {suffix!r}; expected .pdf, .png, or .jpg."
    )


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


def _resolve_photo_path(raw_path: str | None, pins_dir: Path) -> str | None:
    if not raw_path:
        return None
    p = Path(raw_path)
    if not p.is_absolute():
        p = pins_dir / p
    if not p.exists():
        raise FileNotFoundError(f"Referenced IR/RGB photo does not exist: {p}")
    return str(p.resolve())


def ingest_handheld(
    base_plan_path: Path,
    pins_json_path: Path,
    tf: RubberSheetTransform,
    out_dir: Path,
    roof_sqft_override: float | None = None,
) -> HandheldIngestionResult:
    """Ingest a roof plan PDF/image + pinned IR/RGB photo JSON (no night-TPO SfM)."""
    if not pins_json_path.exists():
        raise FileNotFoundError(f"Pins JSON not found: {pins_json_path}")

    pins_data = json.loads(pins_json_path.read_text(encoding="utf-8"))
    page_index = int(pins_data.get("base_plan_page", 0))
    rendered_path, width_px, height_px = _render_base_plan(
        base_plan_path, page_index=page_index, out_dir=out_dir
    )

    project_meta = dict(pins_data.get("project_meta", {}))
    for k, v in project_meta.items():
        if isinstance(v, str) and contains_wet_claim(v):
            raise ComplianceError(f"Stage-1 project_meta[{k!r}] cannot assert wet insulation.")

    raw_outline = pins_data.get("roof_outline_img")
    if raw_outline and len(raw_outline) >= 3:
        roof_outline_img = [Point2D(x=float(pt[0]), y=float(pt[1])) for pt in raw_outline]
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
        total_roof_sqft = float(pins_data["total_roof_sqft"])
    else:
        total_roof_sqft = round(cad_outline_sqft, 2)

    raw_suspects = pins_data.get("suspect_pins", [])
    if not raw_suspects:
        raise ValueError("pins.json must include at least one entry in 'suspect_pins'.")

    pins_dir = pins_json_path.parent
    suspect_zones: list[SuspectZone] = []
    for idx, item in enumerate(raw_suspects, start=1):
        zone_id = str(item.get("zone_id") or f"S-{idx:02d}")
        u = float(item["u"])
        v = float(item["v"])
        notes = str(item.get("notes") or "")
        if contains_wet_claim(notes):
            raise ComplianceError(
                f"Stage-1 suspect pin {zone_id} notes cannot claim wet insulation: {notes!r}"
            )

        raw_poly = item.get("polygon_img")
        if raw_poly and len(raw_poly) >= 3:
            poly_img = [Point2D(x=float(p[0]), y=float(p[1])) for p in raw_poly]
            poly_cad = transform_points(tf, poly_img)
            area_sqft = float(
                item.get("approx_sqft")
                or round(polygon_area_shoelace(poly_cad) * (cad_ft_factor**2), 2)
            )
        else:
            approx_sqft = float(item.get("approx_sqft") or 120.0)
            poly_img = _synthesize_octagon(u, v, approx_sqft, tf)
            poly_cad = transform_points(tf, poly_img)
            area_sqft = approx_sqft

        cent_img = Point2D(x=u, y=v)
        cent_cad = transform_point(tf, cent_img)
        geo = (
            GeoPoint(lat=float(item["lat"]), lon=float(item["lon"]))
            if item.get("lat") is not None and item.get("lon") is not None
            else None
        )
        photo_refs: list[str] = []
        for key in ("ir_image_path", "rgb_image_path"):
            resolved = _resolve_photo_path(item.get(key), pins_dir)
            if resolved:
                photo_refs.append(resolved)

        max_temp = float(item["max_temp_c"]) if item.get("max_temp_c") is not None else None
        ref_temp = (
            float(item["ambient_or_ref_temp_c"])
            if item.get("ambient_or_ref_temp_c") is not None
            else None
        )
        delta_t = (
            float(item["delta_t_c"])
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

    raw_dry = pins_data.get("dry_control_pins", [])
    dry_controls: list[DryControlZone] = []
    for idx, item in enumerate(raw_dry, start=1):
        zone_id = str(item.get("zone_id") or f"DC-{idx:02d}")
        u = float(item["u"])
        v = float(item["v"])
        approx_sqft = float(item.get("approx_sqft") or 100.0)
        poly_img = _synthesize_octagon(u, v, approx_sqft, tf)
        poly_cad = transform_points(tf, poly_img)
        cent_img = Point2D(x=u, y=v)
        cent_cad = transform_point(tf, cent_img)
        geo = (
            GeoPoint(lat=float(item["lat"]), lon=float(item["lon"]))
            if item.get("lat") is not None and item.get("lon") is not None
            else None
        )
        dry_controls.append(
            DryControlZone(
                zone_id=zone_id,
                polygon_img=poly_img,
                polygon_cad=poly_cad,
                centroid_img=cent_img,
                centroid_cad=cent_cad,
                centroid_geo=geo,
                area_sqft=round(approx_sqft, 2),
                mean_temp_c=(
                    float(item["mean_temp_c"]) if item.get("mean_temp_c") is not None else None
                ),
            )
        )

    # Ensure at least 2 dry control reference zones if pins.json provided <2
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
            # Pick point not directly on top of a suspect zone
            if any(math.hypot(pt.x - s.centroid_img.x, pt.y - s.centroid_img.y) < 30.0 for s in suspect_zones):
                continue
            idx = len(dry_controls) + 1
            poly_img = _synthesize_octagon(pt.x, pt.y, 100.0, tf)
            dry_controls.append(
                DryControlZone(
                    zone_id=f"DC-{idx:02d}",
                    polygon_img=poly_img,
                    polygon_cad=transform_points(tf, poly_img),
                    centroid_img=pt,
                    centroid_cad=transform_point(tf, pt),
                    area_sqft=100.0,
                )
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
