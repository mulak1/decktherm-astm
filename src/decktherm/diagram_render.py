"""High-DPI Pillow diagram renderer shared by DOCX Appendix B and Client PDF."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence

from PIL import Image, ImageDraw, ImageFont

from decktherm.models import (
    CoreCutPin,
    DryControlZone,
    PinResolution,
    Point2D,
    RubberSheetTransform,
    Stage1Manifest,
    Stage2Manifest,
    SuspectZone,
    ZoneResolution,
)
from decktherm.rubber_sheet import cad_units_to_feet


def _load_font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNS.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _draw_dashed_polygon(
    draw: ImageDraw.ImageDraw,
    pts: Sequence[tuple[float, float]],
    color: tuple[int, int, int, int],
    width: int = 3,
    dash_len: float = 10.0,
) -> None:
    if len(pts) < 2:
        return
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        dist = math.hypot(x1 - x0, y1 - y0)
        if dist < 1e-3:
            continue
        steps = max(1, int(dist / dash_len))
        for s in range(0, steps, 2):
            t0 = s / steps
            t1 = min(1.0, (s + 1) / steps)
            draw.line(
                [(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0),
                 (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)],
                fill=color,
                width=width,
            )


def _choose_scale_bar_ft(span_ft: float) -> int:
    target = max(10.0, span_ft * 0.2)
    for val in (10, 20, 25, 50, 100, 200, 250, 500):
        if val >= target:
            return val
    return 500


def _build_legend_items(
    is_stage1: bool, verified_wet_zones: Sequence[ZoneResolution]
) -> list[tuple[tuple[int, int, int, int], str]]:
    items: list[tuple[tuple[int, int, int, int], str]] = [
        ((15, 23, 42, 255), "ROOF_OUTLINE"),
        ((217, 119, 6, 255), "IR_SUSPECT (Unverified)" if is_stage1 else "IR_SUSPECT (Unverified / Cleared)"),
    ]
    if not is_stage1 and any(not wz.mixed_pins for wz in verified_wet_zones):
        items.append(((185, 28, 28, 255), "IR_VERIFIED_WET (Stage 2)"))
    if not is_stage1 and any(wz.mixed_pins for wz in verified_wet_zones):
        items.append(((147, 51, 234, 255), "IR_PARTIAL_MIXED_REVIEW"))
    items.extend([
        ((22, 163, 74, 255), "DRY_CONTROL"),
        ((6, 182, 212, 255), "CORE_CUT_PINS"),
    ])
    return items


def render_survey_diagram(
    out_path: Path,
    title: str,
    width_px: int,
    height_px: int,
    roof_outline_img: Sequence[Point2D],
    tf: RubberSheetTransform,
    dry_control_zones: Sequence[DryControlZone],
    core_cut_pins: Sequence[CoreCutPin],
    background_image_path: Path | None = None,
    suspect_zones: Sequence[SuspectZone] = (),
    verified_wet_zones: Sequence[ZoneResolution] = (),
    cleared_zones: Sequence[ZoneResolution] = (),
    unresolved_zones: Sequence[ZoneResolution] = (),
    pin_resolutions: Sequence[PinResolution] = (),
    is_stage1: bool = False,
) -> Path:
    """Render an annotated scaled roof survey diagram PNG."""
    canvas_w, canvas_h = 1500, 1020
    margin_l, margin_r, margin_t, margin_b = 50, 50, 80, 115
    plot_w = canvas_w - margin_l - margin_r
    plot_h = canvas_h - margin_t - margin_b

    img_w = max(width_px, 1)
    img_h = max(height_px, 1)
    fit_scale = min(plot_w / img_w, plot_h / img_h)
    draw_w = int(round(img_w * fit_scale))
    draw_h = int(round(img_h * fit_scale))
    off_x = margin_l + (plot_w - draw_w) // 2
    off_y = margin_t + (plot_h - draw_h) // 2

    canvas = Image.new("RGBA", (canvas_w, canvas_h), (255, 255, 255, 255))
    if background_image_path and background_image_path.exists():
        with Image.open(background_image_path) as bg:
            bg_resized = bg.convert("RGBA").resize((draw_w, draw_h), Image.Resampling.BILINEAR)
            canvas.paste(bg_resized, (off_x, off_y))
    else:
        draw_bg = ImageDraw.Draw(canvas)
        draw_bg.rectangle([off_x, off_y, off_x + draw_w, off_y + draw_h], fill=(241, 245, 249, 255))

    overlay = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font_title = _load_font(24)
    font_lbl = _load_font(15)
    font_sm = _load_font(13)

    def to_px(pt: Point2D) -> tuple[float, float]:
        return (off_x + pt.x * fit_scale, off_y + pt.y * fit_scale)

    # Title bar
    draw.rectangle([0, 0, canvas_w, 60], fill=(15, 23, 42, 255))
    draw.text((28, 16), title, fill=(248, 250, 252, 255), font=font_title)

    # Roof outline
    if len(roof_outline_img) >= 3:
        outline_pts = [to_px(p) for p in roof_outline_img]
        draw.polygon(outline_pts, outline=(15, 23, 42, 240), width=3)

    # Dry control zones
    for dc in dry_control_zones:
        pts = [to_px(p) for p in dc.polygon_img]
        if len(pts) >= 3:
            draw.polygon(pts, fill=(34, 197, 94, 65), outline=(22, 163, 74, 245), width=3)

    # Stage-1 suspect or unresolved/cleared polygons (amber dashed)
    amber_polys: list[tuple[str, Sequence[Point2D]]] = [
        (z.zone_id, z.polygon_img) for z in suspect_zones
    ]
    for z in unresolved_zones:
        amber_polys.append((z.zone_id, z.polygon_img))
    for z in cleared_zones:
        amber_polys.append((f"{z.zone_id} ({z.status})", z.polygon_img))

    for lbl, poly in amber_polys:
        pts = [to_px(p) for p in poly]
        if len(pts) >= 3:
            draw.polygon(pts, fill=(245, 158, 11, 55))
            _draw_dashed_polygon(draw, pts, color=(217, 119, 6, 250), width=3)
            min_x = min(p[0] for p in pts)
            min_y = min(p[1] for p in pts)
            draw.text((min_x + 8, min_y + 6), lbl, fill=(146, 64, 14, 255), font=font_sm)

    # Stage-2 verified wet (solid crimson) vs partial mixed-pin zones (dashed purple)
    for wz in verified_wet_zones:
        pts = [to_px(p) for p in wz.polygon_img]
        if len(pts) >= 3:
            min_x = min(p[0] for p in pts)
            min_y = min(p[1] for p in pts)
            if wz.mixed_pins:
                draw.polygon(pts, fill=(168, 85, 247, 75))
                _draw_dashed_polygon(draw, pts, color=(147, 51, 234, 255), width=4)
                draw.text(
                    (min_x + 8, min_y + 6),
                    f"{wz.zone_id}: PARTIAL WET ({wz.verified_wet_sqft:.0f}/{wz.area_sqft:.0f} SF - SUBDIVIDE)",
                    fill=(88, 28, 135, 255),
                    font=font_lbl,
                )
            else:
                draw.polygon(pts, fill=(220, 38, 38, 95), outline=(185, 28, 28, 255), width=4)
                draw.text(
                    (min_x + 8, min_y + 6),
                    f"{wz.zone_id}: VERIFIED WET",
                    fill=(127, 29, 29, 255),
                    font=font_lbl,
                )

    # Core-cut & reference pins
    res_map = {r.pin_id: r for r in pin_resolutions}
    for pin in core_cut_pins:
        px, py = to_px(pin.img_xy)
        res = res_map.get(pin.pin_id)
        if res is not None:
            pin_fill = (220, 38, 38, 255) if res.status == "Wet" else (37, 99, 235, 255)
            tag = f"{pin.pin_id} ({res.status})"
        elif pin.zone_type == "dry_control":
            pin_fill = (22, 163, 74, 255)
            tag = pin.pin_id
        else:
            pin_fill = (6, 182, 212, 255)
            tag = pin.pin_id
        r = 7
        draw.ellipse([px - r, py - r, px + r, py + r], fill=pin_fill, outline=(255, 255, 255, 255), width=2)
        tx, ty = px + 10, py - 8
        bbox = draw.textbbox((tx, ty), tag, font=font_sm)
        draw.rectangle([bbox[0] - 3, bbox[1] - 2, bbox[2] + 3, bbox[3] + 2], fill=(255, 255, 255, 225))
        draw.text((tx, ty), tag, fill=(15, 23, 42, 255), font=font_sm)

    # Footer Legend & Scale Bar
    footer_y = canvas_h - 92
    draw.rectangle([0, footer_y, canvas_w, canvas_h], fill=(248, 250, 252, 255))
    draw.line([(0, footer_y), (canvas_w, footer_y)], fill=(203, 213, 225, 255), width=2)

    legend_items = _build_legend_items(is_stage1=is_stage1, verified_wet_zones=verified_wet_zones)
    lx = 32
    ly = footer_y + 20
    step_x = 232 if len(legend_items) >= 6 else 245
    for color, text in legend_items:
        draw.rectangle([lx, ly, lx + 16, ly + 16], fill=color)
        draw.text((lx + 24, ly), text, fill=(30, 41, 59, 255), font=font_sm)
        lx += step_x

    # Accurate CAD Scale bar
    ft_per_img_px = max(tf.scale * cad_units_to_feet(tf.cad_units), 1e-6)
    span_ft = img_w * ft_per_img_px
    bar_ft = _choose_scale_bar_ft(span_ft)
    bar_px = (bar_ft / ft_per_img_px) * fit_scale
    bx0 = 32
    by0 = footer_y + 56
    draw.line([(bx0, by0), (bx0 + bar_px, by0)], fill=(15, 23, 42, 255), width=4)
    draw.line([(bx0, by0 - 6), (bx0, by0 + 6)], fill=(15, 23, 42, 255), width=3)
    draw.line([(bx0 + bar_px, by0 - 6), (bx0 + bar_px, by0 + 6)], fill=(15, 23, 42, 255), width=3)
    draw.text((bx0 + bar_px + 12, by0 - 8), f"Scale: {bar_ft} ft (CAD 2-pt aligned)", fill=(15, 23, 42, 255), font=font_sm)

    combined = Image.alpha_composite(canvas, overlay).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    combined.save(out_path, dpi=(150, 150))
    return out_path


def render_stage1_diagram(
    manifest: Stage1Manifest, bg_path: Path | None, out_path: Path
) -> Path:
    """Render Stage-1 unverified suspect thermal anomaly diagram."""
    return render_survey_diagram(
        out_path=out_path,
        title="STAGE 1 FIELD PLAN — UNVERIFIED SUSPECT THERMAL ANOMALIES",
        width_px=manifest.source_width_px,
        height_px=manifest.source_height_px,
        roof_outline_img=manifest.roof_outline_img,
        tf=manifest.rubber_sheet_transform,
        dry_control_zones=manifest.dry_control_zones,
        core_cut_pins=manifest.core_cut_pins,
        background_image_path=bg_path,
        suspect_zones=manifest.suspect_zones,
        is_stage1=True,
    )


def render_stage2_diagram(
    manifest: Stage2Manifest, bg_path: Path | None, out_path: Path
) -> Path:
    """Render Stage-2 verified moisture diagram."""
    return render_survey_diagram(
        out_path=out_path,
        title="STAGE 2 VERIFIED — ASTM C1153 ROOF MOISTURE SURVEY",
        width_px=manifest.source_width_px,
        height_px=manifest.source_height_px,
        roof_outline_img=manifest.roof_outline_img,
        tf=manifest.rubber_sheet_transform,
        dry_control_zones=manifest.dry_control_zones,
        core_cut_pins=manifest.core_cut_pins,
        background_image_path=bg_path,
        verified_wet_zones=manifest.verified_wet_zones,
        cleared_zones=manifest.cleared_zones,
        unresolved_zones=manifest.unresolved_zones,
        pin_resolutions=manifest.pin_resolutions,
    )
