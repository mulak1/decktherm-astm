"""Path (a) 16-bit radiometric GeoTIFF ingestion and thermal anomaly extraction."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import numpy as np
import rasterio
from PIL import Image
from rasterio.warp import transform as rio_transform
from scipy.ndimage import binary_closing, binary_opening, distance_transform_edt
from skimage.filters import threshold_otsu
from skimage.measure import approximate_polygon, find_contours, label
from skimage.morphology import remove_small_holes, remove_small_objects

from decktherm.cli_validation import validate_finite_positive
from decktherm.models import (
    STAGE1_ANOMALY_LABEL,
    DryControlZone,
    GeoPoint,
    Point2D,
    RadiometricInfo,
    RubberSheetTransform,
    SuspectZone,
)
from decktherm.rubber_sheet import (
    cad_units_to_feet,
    polygon_area_shoelace,
    polygon_centroid,
    transform_point,
    transform_points,
)

SQFT_PER_SQM = 10.763910416709722
MAX_GEOTIFF_PIXELS = 50_000_000


@dataclass
class GeoTiffIngestionResult:
    """Outputs of Path (a) GeoTIFF ingestion prior to Stage-1 pin/grid planning."""

    width_px: int
    height_px: int
    total_roof_sqft: float
    roof_outline_img: list[Point2D]
    roof_outline_cad: list[Point2D]
    suspect_zones: list[SuspectZone]
    dry_control_zones: list[DryControlZone]
    radiometric_info: RadiometricInfo
    preview_png_path: Path | None = None
    crs: object | None = None
    affine_transform: object | None = None


def _decode_temperature_celsius(
    arr: np.ndarray,
    valid_mask: np.ndarray,
    dtype_str: str,
    scale: float,
    offset: float,
    tags: dict[str, str],
    thermal_unit: str = "auto",
) -> tuple[np.ndarray, str, bool]:
    """Decode raw raster array into °C (or relative DN if uncalibrated)."""
    raw = arr.astype(np.float64, copy=False)
    if abs(scale - 1.0) > 1e-9 or abs(offset) > 1e-9:
        raw = raw * scale + offset

    vals = raw[valid_mask]
    if vals.size == 0:
        raise ValueError("GeoTIFF contains zero valid (non-nodata) pixels.")

    p5, p50, p95 = np.percentile(vals, [5, 50, 95])
    tag_blob = " ".join(str(v) for v in tags.values()).lower()

    unit = thermal_unit.lower()
    if unit == "kelvin_x100":
        return raw / 100.0 - 273.15, "kelvin_x100", True
    if unit == "kelvin_x10":
        return raw / 10.0 - 273.15, "kelvin_x10", True
    if unit == "celsius_x100":
        return raw / 100.0, "celsius_x100", True
    if unit == "kelvin":
        return raw - 273.15, "kelvin", True
    if unit == "celsius":
        return raw, "celsius", True
    if unit == "fahrenheit":
        return (raw - 32.0) * (5.0 / 9.0), "fahrenheit", True
    if unit == "relative":
        return raw, "relative_dn", False

    # Auto detection
    if "centikelvin" in tag_blob or "k*100" in tag_blob or "k_100" in tag_blob:
        return raw / 100.0 - 273.15, "kelvin_x100", True
    if dtype_str == "uint16":
        if 20000 <= p50 <= 36000:
            return raw / 100.0 - 273.15, "kelvin_x100", True
        if 2300 <= p50 <= 3400 and (p95 - p5) < 150 and "celsius" not in tag_blob:
            return raw / 10.0 - 273.15, "kelvin_x10", True
        if 0 <= p50 <= 8500 and p95 <= 8500:
            return raw / 100.0, "celsius_x100", True
    elif dtype_str == "int16":
        if -4000 <= p50 <= 8500:
            return raw / 100.0, "celsius_x100", True
    elif dtype_str in ("float32", "float64"):
        if 200.0 <= p50 <= 360.0:
            return raw - 273.15, "kelvin", True
        if -40.0 <= p50 <= 85.0 and p95 <= 85.0:
            return raw, "celsius", True
        if 85.0 < p50 <= 185.0 and ("fahrenheit" in tag_blob or "degf" in tag_blob):
            return (raw - 32.0) * (5.0 / 9.0), "fahrenheit", True

    return raw, "relative_dn", False


def _compute_pixel_area_sqft(
    src: rasterio.DatasetReader, tf: RubberSheetTransform
) -> tuple[float, str]:
    """3-tier pixel area calculation: projected CRS -> geographic WGS84 -> rubber-sheet."""
    det_crs = abs(src.transform.a * src.transform.e - src.transform.b * src.transform.d)
    if src.crs is not None and det_crs > 0:
        if src.crs.is_projected:
            _, to_meters = src.crs.linear_units_factor
            return det_crs * (to_meters**2) * SQFT_PER_SQM, "projected_crs"
        if src.crs.is_geographic:
            _, lat0 = src.xy(src.height / 2.0, src.width / 2.0)
            phi = math.radians(lat0)
            m_lat = 111132.92 - 559.82 * math.cos(2 * phi) + 1.175 * math.cos(4 * phi)
            m_lon = 111412.84 * math.cos(phi) - 93.5 * math.cos(3 * phi)
            return det_crs * m_lat * m_lon * SQFT_PER_SQM, "geographic_wgs84"

    sqft = (tf.scale * cad_units_to_feet(tf.cad_units)) ** 2
    return sqft, "rubber_sheet_fallback"


def pixel_to_wgs84(
    src_crs: object | None, affine_tf: object | None, col: float, row: float
) -> GeoPoint | None:
    """Convert raster pixel (col, row) to WGS84 lat/lon if CRS is available."""
    if src_crs is None or affine_tf is None:
        return None
    try:
        xs, ys = rasterio.transform.xy(affine_tf, row, col)
        lon_list, lat_list = rio_transform(src_crs, "EPSG:4326", [xs], [ys])
        lat_v, lon_v = float(lat_list[0]), float(lon_list[0])
        if not (math.isfinite(lat_v) and math.isfinite(lon_v)):
            return None
        return GeoPoint(lat=round(lat_v, 7), lon=round(lon_v, 7))
    except Exception:
        return None


def _extract_primary_polygon(mask: np.ndarray, tolerance: float = 1.5) -> list[Point2D]:
    """Extract largest closed polygon from a binary mask using 1px zero padding."""
    padded = np.pad(mask.astype(np.uint8), 1, mode="constant", constant_values=0)
    contours = find_contours(padded, 0.5)
    if not contours:
        return []
    longest = max(contours, key=lambda c: len(c))
    simplified = approximate_polygon(longest, tolerance=tolerance)
    if len(simplified) > 3 and np.allclose(simplified[0], simplified[-1]):
        simplified = simplified[:-1]
    pts = [Point2D(x=round(float(col - 1.0), 2), y=round(float(row - 1.0), 2)) for row, col in simplified]
    if len(pts) < 3 or polygon_area_shoelace(pts) < 1e-3:
        ys, xs = np.where(mask)
        x0, x1 = float(xs.min()), float(xs.max() + 1)
        y0, y1 = float(ys.min()), float(ys.max() + 1)
        return [Point2D(x=x0, y=y0), Point2D(x=x1, y=y0), Point2D(x=x1, y=y1), Point2D(x=x0, y=y1)]
    return pts


def _render_thermal_preview(
    work_arr: np.ndarray, valid_mask: np.ndarray, out_png: Path
) -> Path:
    """Write an ironbow-inspired RGB thermal PNG for report overlays."""
    vals = work_arr[valid_mask]
    lo, hi = np.percentile(vals, [2, 99])
    span = max(float(hi - lo), 1e-6)
    norm = np.clip((work_arr - lo) / span, 0.0, 1.0)
    # Ironbow gradient stops: dark indigo -> magenta -> orange -> bright yellow/white
    stops = np.array([0.0, 0.25, 0.55, 0.80, 1.0])
    r = np.interp(norm, stops, [18, 95, 205, 248, 255])
    g = np.interp(norm, stops, [20, 26, 70, 175, 248])
    b = np.interp(norm, stops, [58, 128, 65, 32, 185])
    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    rgb[~valid_mask] = np.array([226, 232, 240], dtype=np.uint8)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb, mode="RGB").save(out_png)
    return out_png


def _select_dry_controls(
    valid_mask: np.ndarray,
    suspect_mask: np.ndarray,
    work_arr: np.ndarray,
    baseline: float,
    sigma_mad: float,
    pixel_area_sqft: float,
    tf: RubberSheetTransform,
    src_crs: object | None,
    affine_tf: object | None,
    calibrated: bool,
) -> list[DryControlZone]:
    """Select up to 2 baseline dry control zones farthest from suspect anomalies."""
    safe_mask = valid_mask & (~suspect_mask)
    if not np.any(safe_mask):
        return []
    # Pad with False so distance_transform_edt keeps dry controls away from roof edges too
    dist = distance_transform_edt(np.pad(safe_mask, 1, mode="constant", constant_values=False))[1:-1, 1:-1]
    tol = max(sigma_mad * 0.75, 0.75) if calibrated else max(sigma_mad * 0.75, 0.5)
    cool_mask = safe_mask & (np.abs(work_arr - baseline) <= tol)
    if not np.any(cool_mask):
        cool_mask = safe_mask

    h, w = valid_mask.shape
    patch_r = max(3, int(round(math.sqrt(100.0 / max(pixel_area_sqft, 1e-4)) * 0.5)))
    patch_r = min(patch_r, max(3, min(h, w) // 10))
    zones: list[DryControlZone] = []
    excluded = np.zeros_like(valid_mask, dtype=bool)
    min_sep = max(patch_r * 4, min(h, w) // 4)

    for idx in range(2):
        candidates = cool_mask & (~excluded)
        if not np.any(candidates):
            candidates = safe_mask & (~excluded)
        if not np.any(candidates):
            break
        scores = np.where(candidates, dist, -1.0)
        flat_idx = int(np.argmax(scores))
        if scores.flat[flat_idx] <= 0:
            break
        cy, cx = divmod(flat_idx, w)
        y0, y1 = max(0, cy - patch_r), min(h, cy + patch_r + 1)
        x0, x1 = max(0, cx - patch_r), min(w, cx + patch_r + 1)
        poly_img = [
            Point2D(x=float(x0), y=float(y0)),
            Point2D(x=float(x1), y=float(y0)),
            Point2D(x=float(x1), y=float(y1)),
            Point2D(x=float(x0), y=float(y1)),
        ]
        poly_cad = transform_points(tf, poly_img)
        cent_img = Point2D(x=float(cx), y=float(cy))
        cent_cad = transform_point(tf, cent_img)
        patch_vals = work_arr[y0:y1, x0:x1][valid_mask[y0:y1, x0:x1]]
        mean_val = round(float(np.mean(patch_vals)), 2) if calibrated and patch_vals.size else None
        zones.append(
            DryControlZone(
                zone_id=f"DC-{idx + 1:02d}",
                polygon_img=poly_img,
                polygon_cad=poly_cad,
                centroid_img=cent_img,
                centroid_cad=cent_cad,
                centroid_geo=pixel_to_wgs84(src_crs, affine_tf, cx, cy),
                area_sqft=round(float((y1 - y0) * (x1 - x0) * pixel_area_sqft), 2),
                mean_temp_c=mean_val,
            )
        )
        yy, xx = np.ogrid[:h, :w]
        excluded |= ((yy - cy) ** 2 + (xx - cx) ** 2) <= (min_sep**2)
    return zones


def ingest_geotiff(
    tif_path: Path,
    tf: RubberSheetTransform,
    out_dir: Path | None = None,
    thermal_unit: str = "auto",
    roof_sqft_override: float | None = None,
) -> GeoTiffIngestionResult:
    """Ingest a radiometric GeoTIFF and extract Stage-1 suspect and dry control zones."""
    if not tif_path.is_file():
        raise FileNotFoundError(f"GeoTIFF file not found: {tif_path}")
    if roof_sqft_override is not None:
        roof_sqft_override = validate_finite_positive(roof_sqft_override, "roof_sqft")
    with rasterio.open(tif_path) as src:
        if src.count < 1:
            raise ValueError(f"GeoTIFF has zero raster bands: {tif_path}")
        total_px = src.width * src.height
        if src.width <= 0 or src.height <= 0 or total_px > MAX_GEOTIFF_PIXELS:
            raise ValueError(
                f"GeoTIFF dimensions {src.width}x{src.height} ({total_px} px) exceed safety limit ({MAX_GEOTIFF_PIXELS} px)."
            )
        arr = src.read(1)
        dtype_str = src.dtypes[0]
        nodata = src.nodata
        scale = float(src.scales[0]) if src.scales else 1.0
        offset = float(src.offsets[0]) if src.offsets else 0.0
        tags = {**src.tags(), **src.tags(1)}
        ds_mask = src.read_masks(1) > 0

        valid_mask = ds_mask.copy()
        if np.issubdtype(arr.dtype, np.floating):
            valid_mask &= np.isfinite(arr)
        if nodata is not None and not (isinstance(nodata, float) and math.isnan(nodata)):
            valid_mask &= arr != nodata
        elif dtype_str == "uint16":
            nz = arr[valid_mask & (arr != 0)]
            if nz.size > 0 and float(np.median(nz)) >= 10000.0:
                valid_mask &= arr != 0

        work_arr, unit_detected, calibrated = _decode_temperature_celsius(
            arr, valid_mask, dtype_str, scale, offset, tags, thermal_unit=thermal_unit
        )
        pixel_area_sqft, area_source = _compute_pixel_area_sqft(src, tf)
        src_crs = src.crs
        affine_tf = src.transform
        width_px, height_px = src.width, src.height

    vals = work_arr[valid_mask]
    baseline = float(np.nanpercentile(vals, 45))
    median_val = float(np.nanmedian(vals))
    sigma_mad = float(1.4826 * np.nanmedian(np.abs(vals - median_val)))
    z_arr = (work_arr - median_val) / max(sigma_mad, 1e-6)

    if calibrated:
        thresh = baseline + max(1.5, 1.8 * sigma_mad)
        suspect_raw = valid_mask & (work_arr >= thresh)
        if not np.any(suspect_raw) and (np.max(vals) - np.min(vals)) >= 1.5:
            otsu = float(threshold_otsu(vals))
            if otsu > baseline + 0.8:
                suspect_raw = valid_mask & (work_arr >= otsu)
    else:
        suspect_raw = valid_mask & (z_arr >= 1.8)

    # Clean noise while keeping real thermal zones >= ~10 sq ft (or >= 4 px)
    min_px = max(4, int(round(10.0 / max(pixel_area_sqft, 1e-4))))
    cleaned = binary_opening(suspect_raw, structure=np.ones((3, 3), dtype=bool))
    cleaned = binary_closing(cleaned, structure=np.ones((3, 3), dtype=bool))
    cleaned = remove_small_objects(cleaned, max_size=max(3, min_px - 1))
    cleaned = remove_small_holes(cleaned, max_size=max(3, min_px - 1))
    cleaned &= valid_mask
    cleaned = remove_small_objects(cleaned, max_size=max(3, min_px - 1))

    # Extract roof outline from valid_mask
    roof_outline_img = _extract_primary_polygon(valid_mask, tolerance=2.0)
    roof_outline_cad = transform_points(tf, roof_outline_img)
    total_roof_sqft = (
        float(roof_sqft_override)
        if roof_sqft_override is not None
        else round(float(np.sum(valid_mask) * pixel_area_sqft), 2)
    )

    # Extract connected suspect anomaly zones
    labeled = label(cleaned, connectivity=2)
    suspect_zones: list[SuspectZone] = []
    comp_ids = [cid for cid in range(1, int(labeled.max()) + 1)]
    # Sort top-to-bottom, left-to-right for deterministic S-01, S-02 numbering
    comp_items: list[tuple[float, float, int]] = []
    for cid in comp_ids:
        ys, xs = np.where(labeled == cid)
        if ys.size == 0:
            continue
        comp_items.append((float(np.mean(ys)), float(np.mean(xs)), cid))
    comp_items.sort()

    for idx, (_, _, cid) in enumerate(comp_items, start=1):
        comp_mask = labeled == cid
        poly_img = _extract_primary_polygon(comp_mask, tolerance=1.5)
        poly_cad = transform_points(tf, poly_img)
        cent_img = polygon_centroid(poly_img)
        cent_cad = transform_point(tf, cent_img)

        # Interior peak-temperature point guaranteed inside component mask
        dist = distance_transform_edt(comp_mask)
        interior_mask = comp_mask & (dist >= 0.4 * float(np.max(dist)))
        if not np.any(interior_mask):
            interior_mask = comp_mask
        peak_score = np.where(interior_mask, work_arr + 0.01 * dist, -np.inf)
        py, px = divmod(int(np.argmax(peak_score)), width_px)
        peak_img = Point2D(x=float(px), y=float(py))
        peak_cad = transform_point(tf, peak_img)

        comp_vals = work_arr[comp_mask]
        comp_z = z_arr[comp_mask]
        area_sqft = round(float(np.sum(comp_mask) * pixel_area_sqft), 2)
        mean_z = round(float(np.mean(comp_z)), 2)
        delta_t = round(float(np.mean(comp_vals) - baseline), 2) if calibrated else None
        confidence = "high" if (mean_z >= 3.0 or (delta_t is not None and delta_t >= 3.0)) else "medium"

        suspect_zones.append(
            SuspectZone(
                zone_id=f"S-{idx:02d}",
                label=STAGE1_ANOMALY_LABEL,
                polygon_img=poly_img,
                polygon_cad=poly_cad,
                centroid_img=cent_img,
                centroid_cad=cent_cad,
                centroid_geo=pixel_to_wgs84(src_crs, affine_tf, cent_img.x, cent_img.y),
                peak_img=peak_img,
                peak_cad=peak_cad,
                area_sqft=area_sqft,
                max_temp_c=round(float(np.max(comp_vals)), 2) if calibrated else None,
                mean_temp_c=round(float(np.mean(comp_vals)), 2) if calibrated else None,
                delta_t_c=delta_t,
                z_score=mean_z,
                confidence=confidence,
                source_mode="geotiff",
            )
        )

    dry_controls = _select_dry_controls(
        valid_mask=valid_mask,
        suspect_mask=cleaned,
        work_arr=work_arr,
        baseline=baseline,
        sigma_mad=sigma_mad,
        pixel_area_sqft=pixel_area_sqft,
        tf=tf,
        src_crs=src_crs,
        affine_tf=affine_tf,
        calibrated=calibrated,
    )

    preview_png: Path | None = None
    if out_dir is not None:
        preview_png = _render_thermal_preview(work_arr, valid_mask, out_dir / "thermal_preview.png")

    radiometric_info = RadiometricInfo(
        dtype=dtype_str,
        unit_detected=unit_detected,
        calibrated=calibrated,
        baseline_temp_c=round(baseline, 2) if calibrated else None,
        sigma_mad_c=round(sigma_mad, 3) if calibrated else None,
        pixel_area_sqft=round(pixel_area_sqft, 4),
        crs_epsg_or_wkt=str(src_crs) if src_crs is not None else None,
        area_source=area_source,
    )

    return GeoTiffIngestionResult(
        width_px=width_px,
        height_px=height_px,
        total_roof_sqft=total_roof_sqft,
        roof_outline_img=roof_outline_img,
        roof_outline_cad=roof_outline_cad,
        suspect_zones=suspect_zones,
        dry_control_zones=dry_controls,
        radiometric_info=radiometric_info,
        preview_png_path=preview_png,
        crs=src_crs,
        affine_transform=affine_tf,
    )
