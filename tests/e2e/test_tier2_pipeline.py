"""Tier 2 Boundary & Corner Pipeline E2E Tests: F3 (6), F4 (7), F5 (6) — 19 tests."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from .conftest import get_cli_cmd, require_live_or_skip, run_cli
from .fixtures_factory import (
    write_batch_close_json,
    write_geotiff,
    write_pins_json,
    write_rgb_png,
    write_sample_docx,
    write_sample_dxf,
    write_tramex_csv,
)
from .validators import (
    CANONICAL_STAGE2_LAYERS,
    ALLOWED_STAGE2_CLASSES,
    apply_similarity,
    evaluate_ibc_threshold,
    inspect_pdf,
    max_control_residual,
    parse_dxf_layers_and_entities,
    parse_metar_value,
    read_docx_text_and_tables,
    read_geotiff_meta,
    solve_2pt_similarity,
    validate_stage2_manifest,
)


def _s1_geotiff(tmp_path: Path, tif: Path, name: str = "s1") -> Path:
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    out_dir = tmp_path / name
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(out_dir),
    ])
    assert res.returncode == 0, res.stderr
    return out_dir


# --- F3 Boundaries (6 Tests) ---

def test_T2_F3_01_uint16_celsius_x100_and_float32_geotiffs(tmp_path: Path) -> None:
    tif_c = write_geotiff(tmp_path / "c100.tif", unit="celsius_x100", sample_format="uint16")
    tif_f = write_geotiff(tmp_path / "f32.tif", sample_format="float32")
    mc = read_geotiff_meta(tif_c)
    mf = read_geotiff_meta(tif_f)
    assert mc["bps"] == 16 and mc["sample_format"] == 1 and mc["max_val"] > mc["min_val"]
    assert mf["bps"] == 32 and mf["sample_format"] == 3 and mf["max_val"] > mf["min_val"]
    out_c = _s1_geotiff(tmp_path, tif_c, "out_c100")
    out_f = _s1_geotiff(tmp_path, tif_f, "out_f32")
    assert len(json.loads((out_c / "stage1_manifest.json").read_text())["suspect_zones"]) >= 1
    assert len(json.loads((out_f / "stage1_manifest.json").read_text())["suspect_zones"]) >= 1


def test_T2_F3_02_uniform_flat_geotiff_zero_anomalies(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "flat.tif", anomalies=[])
    meta = read_geotiff_meta(tif)
    assert meta["min_val"] == meta["max_val"]
    out = _s1_geotiff(tmp_path, tif, "out_flat")
    m1 = json.loads((out / "stage1_manifest.json").read_text())
    assert m1["suspect_zones"] == [] and len(m1["dry_control_zones"]) >= 1


def test_T2_F3_03_missing_geotiff_path_exits_nonzero(tmp_path: Path) -> None:
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tmp_path / "nonexistent.tif"),
        "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "10,0", "--img-p1", "0,0", "--img-p2", "10,0",
        "--out-dir", str(tmp_path / "out_missing"),
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr


def test_T2_F3_04_corrupt_geotiff_exits_nonzero(tmp_path: Path) -> None:
    bad = tmp_path / "corrupt.tif"
    bad.write_text("NOT A GEOTIFF FILE", encoding="utf-8")
    with pytest.raises(ValueError):
        read_geotiff_meta(bad)
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(bad),
        "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "10,0", "--img-p1", "0,0", "--img-p2", "10,0",
        "--out-dir", str(tmp_path / "out_corrupt"),
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr


def test_T2_F3_05_blite_empty_pins_array(tmp_path: Path) -> None:
    png = write_rgb_png(tmp_path / "roof.png")
    pins_dict = write_pins_json(tmp_path / "empty_pins.json", tmp_path / "imgs", mode="empty")
    assert json.loads(pins_dict.read_text())["suspect_pins"] == []
    pins_list = tmp_path / "empty_list.json"
    pins_list.write_text("[]", encoding="utf-8")
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    for idx, ppath in enumerate((pins_dict, pins_list)):
        res = run_cli([
            "stage1", "--mode", "b-lite", "--base-plan", str(png), "--pins-json", str(ppath),
            "--lat", "32.77", "--lon", "-96.79", "--survey-date", "2025-10-15",
            "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
            "--out-dir", str(tmp_path / f"out_empty_pins_{idx}"),
        ])
        assert res.returncode != 0 and "Traceback" not in res.stderr


def test_T2_F3_06_blite_missing_photo_ref_exits_nonzero(tmp_path: Path) -> None:
    png = write_rgb_png(tmp_path / "roof.png")
    pins = write_pins_json(tmp_path / "missing_photo.json", tmp_path / "imgs", mode="missing_photo")
    first_ir = Path(json.loads(pins.read_text())["suspect_pins"][0]["ir_image_path"])
    assert not first_ir.exists()
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli([
        "stage1", "--mode", "b-lite", "--base-plan", str(png), "--pins-json", str(pins),
        "--lat", "32.77", "--lon", "-96.79", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(tmp_path / "out_missing_photo"),
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr


# --- F4 Boundaries (7 Tests) ---

def _run_s2_pct(tmp_path: Path, csv_mode: str) -> dict:
    tif = write_geotiff(tmp_path / "base.tif")
    out_s1 = _s1_geotiff(tmp_path, tif, f"s1_{csv_mode}")
    s1_p = out_s1 / "stage1_manifest.json"
    s1_d = json.loads(s1_p.read_text())
    pct_map = {"boundary_24_99": 24.99, "boundary_25_00": 25.00, "boundary_25_01": 25.01}
    if csv_mode in pct_map:
        z0_area = float(s1_d["suspect_zones"][0]["area_sqft"])
        s1_d["total_roof_sqft"] = round(z0_area / (pct_map[csv_mode] / 100.0), 4)
        s1_p.write_text(json.dumps(s1_d))
        pin0 = s1_d["core_cut_pins"][0]["pin_id"]
        gt = tmp_path / f"{csv_mode}.csv"
        gt.write_text(f"pin_id,impedance,classification,notes\n{pin0},92,Wet,{csv_mode}\n", encoding="utf-8")
    else:
        gt = write_tramex_csv(tmp_path / f"{csv_mode}.csv", mode=csv_mode)
    out_s2 = tmp_path / f"s2_{csv_mode}"
    res = run_cli(["stage2", "--stage1-manifest", str(s1_p), "--ground-truth", str(gt), "--out-dir", str(out_s2)])
    assert res.returncode == 0, res.stderr
    return json.loads((out_s2 / "stage2_manifest.json").read_text())


def test_T2_F4_01_ibc_boundary_24_99_vs_25_01(tmp_path: Path) -> None:
    assert evaluate_ibc_threshold(24.99, 25.0) is False
    assert evaluate_ibc_threshold(25.01, 25.0) is True
    m_low = _run_s2_pct(tmp_path, "boundary_24_99")
    m_high = _run_s2_pct(tmp_path, "boundary_25_01")
    assert m_low["exceeds_ibc_threshold"] is False
    assert m_high["exceeds_ibc_threshold"] is True


def test_T2_F4_02_ibc_exact_25_00_deterministic_consistency(tmp_path: Path) -> None:
    assert evaluate_ibc_threshold(25.00, 25.0, inclusive=False) is False
    assert evaluate_ibc_threshold(25.00, 25.0, inclusive=True) is True
    m2 = _run_s2_pct(tmp_path, "boundary_25_00")
    assert isinstance(m2["exceeds_ibc_threshold"], bool)


def test_T2_F4_03_zero_pct_wet_false_positives_only(tmp_path: Path) -> None:
    assert evaluate_ibc_threshold(0.0, 25.0) is False
    m2 = _run_s2_pct(tmp_path, "zero_wet")
    assert m2["verified_wet_sqft"] == 0.0 and m2["verified_wet_pct"] == 0.0
    assert m2["exceeds_ibc_threshold"] is False


def test_T2_F4_04_malformed_tramex_csv_rejected(tmp_path: Path) -> None:
    bad_csv = write_tramex_csv(tmp_path / "bad.csv", mode="malformed")
    tif = write_geotiff(tmp_path / "b.tif")
    out_s1 = _s1_geotiff(tmp_path, tif, "s1_bad_csv")
    res = run_cli([
        "stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"),
        "--ground-truth", str(bad_csv), "--out-dir", str(tmp_path / "s2_bad_csv"),
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr


def test_T2_F4_05_invalid_resolution_category_rejected(tmp_path: Path) -> None:
    bad_json = write_batch_close_json(tmp_path / "bad_cat.json", mode="invalid_category")
    assert "Maybe Wet" not in ALLOWED_STAGE2_CLASSES
    tif = write_geotiff(tmp_path / "b.tif")
    out_s1 = _s1_geotiff(tmp_path, tif, "s1_bad_cat")
    res = run_cli([
        "stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"),
        "--ground-truth", str(bad_json), "--out-dir", str(tmp_path / "s2_bad_cat"),
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr


def test_T2_F4_06_metar_missing_and_trace_weather_handling(tmp_path: Path) -> None:
    t_res = parse_metar_value("T")
    m_res = parse_metar_value("M")
    assert t_res["is_trace"] is True and t_res["value"] < 0.01
    assert m_res["is_missing"] is True and m_res["value"] is None
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    tif = write_geotiff(tmp_path / "w.tif")
    out_s1 = _s1_geotiff(tmp_path, tif, "s1_weather")
    assert "weather" in json.loads((out_s1 / "stage1_manifest.json").read_text())


def test_T2_F4_07_invalid_lat_lon_or_date_exits_nonzero(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "geo.tif")
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "95.0", "--lon", "-200.0", "--survey-date", "not-a-date",
        "--cad-p1", "0,0", "--cad-p2", "10,0", "--img-p1", "0,0", "--img-p2", "10,0",
        "--out-dir", str(tmp_path / "out_bad_coord"),
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr


# --- F5 Boundaries (6 Tests) ---

def test_T2_F5_01_identical_control_points_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Degenerate"):
        solve_2pt_similarity((10.0, 10.0), (10.0, 10.0), (0.0, 0.0), (100.0, 0.0))
    tif = write_geotiff(tmp_path / "col.tif")
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "0,0", "--img-p1", "10,10", "--img-p2", "10,10",
        "--out-dir", str(tmp_path / "out_collinear"),
    ])
    assert res.returncode != 0 and "ZeroDivisionError" not in res.stderr


def test_T2_F5_02_arbitrary_137deg_rotation_similarity_accuracy(tmp_path: Path) -> None:
    ang = math.radians(137.0)
    scale = 2.75
    p1_img, p2_img = (12.0, 18.0), (52.0, 33.0)
    p1_cad = (0.0, 0.0)
    du, dv = p2_img[0] - p1_img[0], p2_img[1] - p1_img[1]
    p2_cad = (scale * (math.cos(ang) * du - math.sin(ang) * dv), scale * (math.sin(ang) * du + math.cos(ang) * dv))
    params = solve_2pt_similarity(p1_img, p2_img, p1_cad, p2_cad)
    assert abs(params["scale"] - scale) < 1e-6
    assert max_control_residual(params, [p1_img, p2_img], [p1_cad, p2_cad]) < 1e-3
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    tif = write_geotiff(tmp_path / "rot137.tif")
    out_dir = tmp_path / "out_rot137"
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
        "--img-coord-space", "crs_xy",
        "--cad-p1", f"{p1_cad[0]},{p1_cad[1]}", f"--cad-p2={p2_cad[0]:.4f},{p2_cad[1]:.4f}",
        "--img-p1", f"{p1_img[0]},{p1_img[1]}", f"--img-p2={p2_img[0]},{p2_img[1]}",
        "--out-dir", str(out_dir),
    ])
    assert res.returncode == 0, res.stderr
    m1 = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    tf = m1["rubber_sheet_transform"]
    assert abs(float(tf["scale"]) - scale) < 1e-3
    assert abs(float(tf["rotation_deg"]) - 137.0) < 1e-2
    assert float(tf["rms_residual_cad"]) < 1e-2
    cli_params = {
        "scale": float(tf["scale"]),
        "cos": math.cos(float(tf["rotation_rad"])),
        "sin": math.sin(float(tf["rotation_rad"])),
        "tx": float(tf["translation_x"]),
        "ty": float(tf["translation_y"]),
    }
    assert max_control_residual(cli_params, [p1_img, p2_img], [p1_cad, p2_cad], coord_space=tf["coord_space"]) < 1e-2
    dxf_info = parse_dxf_layers_and_entities(out_dir / "stage1_field_plan.dxf")
    assert dxf_info["ezdxf_audit_errors"] == 0
    assert dxf_info["entities_by_layer"].get("IR_SUSPECT", 0) >= 1
    assert dxf_info["entities_by_layer"].get("ROOF_OUTLINE", 0) >= 1
    expected_roof_pts = [apply_similarity(cli_params, (pt["x"], pt["y"]), coord_space=tf["coord_space"]) for pt in m1["roof_outline_img"]]
    dxf_roof_pts = dxf_info["points_by_layer"]["ROOF_OUTLINE"]
    assert len(dxf_roof_pts) == len(expected_roof_pts)
    assert max(math.hypot(dx - ex, dy - ey) for (dx, dy), (ex, ey) in zip(dxf_roof_pts, expected_roof_pts, strict=True)) < 1e-2


def test_T2_F5_03_zero_wet_dxf_retains_all_four_layers(tmp_path: Path) -> None:
    dxf_fx = write_sample_dxf(tmp_path / "zero_wet_fx.dxf", layers=("IR_SUSPECT", "IR_VERIFIED_WET", "CORE_CUT_PINS", "DRY_CONTROL"))
    assert CANONICAL_STAGE2_LAYERS.issubset(parse_dxf_layers_and_entities(dxf_fx)["layers"])
    _run_s2_pct(tmp_path, "zero_wet")
    dxf_info = parse_dxf_layers_and_entities(tmp_path / "s2_zero_wet" / "deliverable_aligned.dxf")
    assert CANONICAL_STAGE2_LAYERS.issubset(dxf_info["layers"])
    assert dxf_info["ezdxf_audit_errors"] == 0


def test_T2_F5_04_unicode_special_char_docx_and_pdf(tmp_path: Path) -> None:
    long_name = "O'Connor & Sons Envelope — Müller Roof #12 (East/West Wing > 80k sq ft) " + ("X" * 40)
    docx_fx = write_sample_docx(tmp_path / "uni.docx", [long_name], [["Note", long_name]])
    _, _, txt = read_docx_text_and_tables(docx_fx)
    assert "O'Connor & Sons" in txt
    tif = write_geotiff(tmp_path / "uni.tif")
    out_s1 = _s1_geotiff(tmp_path, tif, "s1_uni")
    gt = tmp_path / "uni_gt.csv"
    gt.write_text(f'pin_id,impedance,classification,verified_sqft,notes\nPIN-01,91,Wet,1500,"{long_name}"\n', encoding="utf-8")
    out_s2 = tmp_path / "s2_uni"
    res = run_cli(["stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"), "--ground-truth", str(gt), "--out-dir", str(out_s2)])
    assert res.returncode == 0, res.stderr
    _, _, docx_txt = read_docx_text_and_tables(out_s2 / "deliverable_appendix_b.docx")
    assert "O'Connor" in docx_txt
    assert inspect_pdf(out_s2 / "deliverable_client_report.pdf")["pages"] >= 1


def test_T2_F5_05_high_pin_count_60_pagination(tmp_path: Path) -> None:
    csv60 = write_tramex_csv(tmp_path / "pins60.csv", mode="high_pin_60")
    assert len(csv60.read_text().splitlines()) == 61
    tif = write_geotiff(tmp_path / "p60.tif")
    out_s1 = _s1_geotiff(tmp_path, tif, "s1_p60")
    out_s2 = tmp_path / "s2_p60"
    res = run_cli(["stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"), "--ground-truth", str(csv60), "--out-dir", str(out_s2)])
    assert res.returncode == 0, res.stderr
    assert inspect_pdf(out_s2 / "deliverable_client_report.pdf")["pages"] >= 1
    assert len(json.loads((out_s2 / "stage2_manifest.json").read_text())["pin_resolutions"]) == 60


def test_T2_F5_06_unwritable_out_dir_exits_nonzero(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "unw.tif")
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "10,0", "--img-p1", "0,0", "--img-p2", "10,0",
        "--out-dir", "/dev/null/forbidden_decktherm_out",
    ])
    assert res.returncode != 0 and "Traceback" not in res.stderr
