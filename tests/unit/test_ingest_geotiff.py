"""Unit tests for Path (a) radiometric GeoTIFF ingestion."""

from __future__ import annotations

from pathlib import Path

from decktherm.ingest_geotiff import ingest_geotiff
from decktherm.models import STAGE1_ANOMALY_LABEL, Point2D
from decktherm.rubber_sheet import fit_similarity_transform, point_in_polygon

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_ingest_kelvin100_projected_geotiff(tmp_path: Path) -> None:
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=300.0),
        img_p2=Point2D(x=400.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
    )
    res = ingest_geotiff(FIXTURES / "sample_roof_kelvin100.tif", tf, out_dir=tmp_path)
    assert res.radiometric_info.unit_detected == "kelvin_x100"
    assert res.radiometric_info.calibrated is True
    assert res.radiometric_info.area_source == "projected_crs"
    assert len(res.suspect_zones) == 2

    s1, s2 = res.suspect_zones[0], res.suspect_zones[1]
    assert s1.label == STAGE1_ANOMALY_LABEL
    assert s2.label == STAGE1_ANOMALY_LABEL
    pct_s1 = 100.0 * s1.area_sqft / res.total_roof_sqft
    pct_s2 = 100.0 * s2.area_sqft / res.total_roof_sqft
    assert 16.5 <= pct_s1 <= 19.5
    assert 10.5 <= pct_s2 <= 13.5
    assert s1.centroid_geo is not None
    assert 41.5 <= s1.centroid_geo.lat <= 42.2

    # Dry control zones must not overlap suspect zones
    assert len(res.dry_control_zones) == 2
    for dc in res.dry_control_zones:
        for sz in res.suspect_zones:
            assert not point_in_polygon(dc.centroid_cad, sz.polygon_cad)
    assert res.preview_png_path is not None and res.preview_png_path.exists()


def test_ingest_celsius100_geotiff() -> None:
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=200.0),
        img_p2=Point2D(x=240.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=120.0, y=100.0),
    )
    res = ingest_geotiff(FIXTURES / "sample_roof_celsius100.tif", tf)
    assert res.radiometric_info.unit_detected == "celsius_x100"
    assert res.radiometric_info.calibrated is True
    assert len(res.suspect_zones) == 1
    assert res.suspect_zones[0].delta_t_c is not None and res.suspect_zones[0].delta_t_c > 4.0


def test_ingest_float32_unprojected_relative_fallback() -> None:
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=180.0),
        img_p2=Point2D(x=240.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=240.0, y=180.0),
    )
    res = ingest_geotiff(FIXTURES / "sample_roof_float32.tif", tf)
    assert res.radiometric_info.unit_detected == "relative_dn"
    assert res.radiometric_info.calibrated is False
    assert res.radiometric_info.area_source == "rubber_sheet_fallback"
    assert len(res.suspect_zones) == 1
    assert res.suspect_zones[0].delta_t_c is None
    assert res.suspect_zones[0].z_score is not None and res.suspect_zones[0].z_score >= 3.0


def test_ingest_uint16_zero_celsius_with_nodata_65535_preserves_0c_pixels(tmp_path: Path) -> None:
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    tif_path = tmp_path / "u16_0c_nodata65535.tif"
    arr = np.zeros((120, 120), dtype=np.uint16)
    arr[:10, :] = 65535  # nodata border
    arr[50:70, 50:70] = 600  # 6.0 °C hotspot (400 px) on 0.0 °C roof (12,800 px)
    with rasterio.open(
        tif_path,
        "w",
        driver="GTiff",
        height=120,
        width=120,
        count=1,
        dtype="uint16",
        crs="EPSG:32616",
        transform=from_origin(447000.0, 4637000.0, 0.2, 0.2),
        nodata=65535,
    ) as dst:
        dst.write(arr, 1)

    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=120.0),
        img_p2=Point2D(x=120.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=78.74, y=78.74),
    )
    res = ingest_geotiff(tif_path, tf)
    assert res.radiometric_info.unit_detected == "celsius_x100"
    assert res.radiometric_info.calibrated is True
    assert res.radiometric_info.baseline_temp_c == 0.0
    assert len(res.suspect_zones) == 1
    # 13,200 valid pixels * 0.04 m^2 * 10.76391 sqft/m^2 = ~5,683.34 sq ft
    assert res.total_roof_sqft > 5000.0


def test_ingest_uint16_nodata_none_preserves_0c_but_masks_kelvin_zero(tmp_path: Path) -> None:
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=100.0),
        img_p2=Point2D(x=100.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=100.0, y=100.0),
    )

    # Case 1: uint16 celsius_x100 with nodata=None and 0 °C background
    c_path = tmp_path / "u16_0c_none.tif"
    arr_c = np.zeros((100, 100), dtype=np.uint16)
    arr_c[40:60, 40:60] = 550
    with rasterio.open(
        c_path, "w", driver="GTiff", height=100, width=100, count=1, dtype="uint16",
        crs="EPSG:32616", transform=from_origin(447000.0, 4637000.0, 0.2, 0.2), nodata=None,
    ) as dst:
        dst.write(arr_c, 1)
    res_c = ingest_geotiff(c_path, tf)
    assert res_c.radiometric_info.unit_detected == "celsius_x100"
    assert res_c.radiometric_info.baseline_temp_c == 0.0
    assert len(res_c.suspect_zones) == 1

    # Case 2: uint16 kelvin_x100 with nodata=None and 0 border (0 K non-physical -> masked)
    k_path = tmp_path / "u16_k100_none.tif"
    arr_k = np.full((100, 100), 29315, dtype=np.uint16)
    arr_k[:10, :] = 0
    arr_k[40:60, 40:60] = 29915
    with rasterio.open(
        k_path, "w", driver="GTiff", height=100, width=100, count=1, dtype="uint16",
        crs="EPSG:32616", transform=from_origin(447000.0, 4637000.0, 0.2, 0.2), nodata=None,
    ) as dst:
        dst.write(arr_k, 1)
    res_k = ingest_geotiff(k_path, tf)
    assert res_k.radiometric_info.unit_detected == "kelvin_x100"
    assert res_k.radiometric_info.baseline_temp_c == 20.0
    assert len(res_k.suspect_zones) == 1


def test_ingest_float32_0_to_255_dn_p50_50_falls_back_to_relative_dn(tmp_path: Path) -> None:
    import numpy as np
    import rasterio

    tif_path = tmp_path / "f32_dn_0_255.tif"
    arr = np.full((100, 100), 50.0, dtype=np.float32)
    arr[20:50, 20:50] = 230.0  # 9% of image -> p50=50.0, p95=230.0
    with rasterio.open(
        tif_path, "w", driver="GTiff", height=100, width=100, count=1, dtype="float32"
    ) as dst:
        dst.write(arr, 1)

    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=100.0),
        img_p2=Point2D(x=100.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=100.0, y=100.0),
    )
    res = ingest_geotiff(tif_path, tf)
    assert res.radiometric_info.unit_detected == "relative_dn"
    assert res.radiometric_info.calibrated is False
    assert res.radiometric_info.baseline_temp_c is None
    assert len(res.suspect_zones) == 1
