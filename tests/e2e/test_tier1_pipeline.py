"""Tier 1 Pipeline E2E Tests: F3 (5), F4 (7), F5 (6) — 18 tests total."""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from .conftest import get_cli_cmd, require_live_or_skip, run_cli
from .fixtures_factory import (
    write_batch_close_json,
    write_minimal_pdf,
    write_pins_json,
    write_pwa_taps_json,
    write_rgb_png,
    write_sample_docx,
    write_sample_dxf,
    write_geotiff,
    write_tramex_csv,
)
from .validators import (
    CANONICAL_STAGE1_LAYERS,
    CANONICAL_STAGE2_LAYERS,
    check_stage1_semantic_compliance,
    evaluate_ibc_threshold,
    inspect_pdf,
    max_control_residual,
    parse_dxf_layers_and_entities,
    read_docx_text_and_tables,
    read_geotiff_meta,
    solve_2pt_similarity,
    validate_stage1_manifest,
    validate_stage2_manifest,
)


def _run_stage1_geotiff(tmp_path: Path) -> tuple[Path, Path]:
    tif = write_geotiff(tmp_path / "roof_k100.tif", unit="kelvin_x100")
    meta = read_geotiff_meta(tif)
    assert meta["bps"] == 16 and meta["epsg"] == 32616 and meta["max_val"] > meta["min_val"]
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    out_dir = tmp_path / "out_s1"
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(out_dir),
    ])
    assert res.returncode == 0, f"stage1 geotiff failed: {res.stderr}\n{res.stdout}"
    return tif, out_dir


def test_T1_F3_01_geotiff_ingestion_extracts_suspect_zones(tmp_path: Path) -> None:
    _, out_dir = _run_stage1_geotiff(tmp_path)
    manifest = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    assert len(manifest.get("suspect_zones", [])) >= 2


def test_T1_F3_02_geotiff_preserves_crs_and_roof_sqft(tmp_path: Path) -> None:
    _, out_dir = _run_stage1_geotiff(tmp_path)
    manifest = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("total_roof_sqft", 0) > 0
    assert any(k in json.dumps(manifest) for k in ("32616", "crs", "geotransform", "bounds"))


def test_T1_F3_03_blite_png_and_pins_ingestion(tmp_path: Path) -> None:
    png = write_rgb_png(tmp_path / "roof_crop.png", width=640, height=480)
    pins = write_pins_json(tmp_path / "pins_6.json", tmp_path / "imgs", mode="valid_6")
    pins_obj = json.loads(pins.read_text())
    assert png.stat().st_size > 100 and len(pins_obj["suspect_pins"]) + len(pins_obj["dry_control_pins"]) == 6
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    out_dir = tmp_path / "out_blite_png"
    res = run_cli([
        "stage1", "--mode", "b-lite", "--base-plan", str(png), "--pins-json", str(pins),
        "--lat", "32.7767", "--lon", "-96.7970", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "0,0", "--img-p2", "640,0",
        "--out-dir", str(out_dir),
    ])
    assert res.returncode == 0, res.stderr
    manifest = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    assert len(manifest.get("core_cut_pins", [])) >= 5


def test_T1_F3_04_blite_pdf_base_plan_ingestion(tmp_path: Path) -> None:
    pdf = write_minimal_pdf(tmp_path / "roof_plan.pdf")
    pins = write_pins_json(tmp_path / "pins_6.json", tmp_path / "imgs", mode="valid_6")
    assert inspect_pdf(pdf)["pages"] >= 1
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    out_dir = tmp_path / "out_blite_pdf"
    res = run_cli([
        "stage1", "--mode", "b-lite", "--base-plan", str(pdf), "--pins-json", str(pins),
        "--lat", "32.7767", "--lon", "-96.7970", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "0,0", "--img-p2", "612,0",
        "--out-dir", str(out_dir),
    ])
    assert res.returncode == 0, res.stderr
    assert (out_dir / "stage1_manifest.json").is_file() and (out_dir / "stage1_field_plan.dxf").is_file()


def test_T1_F3_05_excludes_custom_sfm_stitching() -> None:
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    res = run_cli(["stage1", "--help"])
    assert res.returncode == 0
    help_txt = (res.stdout + res.stderr).lower()
    assert "geotiff" in help_txt and "b-lite" in help_txt
    assert "--sfm" not in help_txt and "night-tpo" not in help_txt


def test_T1_F4_01_stage1_strict_astm_semantic_invariant(tmp_path: Path) -> None:
    sample_docx = write_sample_docx(
        tmp_path / "s1_ok.docx",
        ["Unverified Suspect Thermal Anomalies", "Nearest Station Reference: KMDW"],
        [["Station", "Nearest Station Reference"]],
    )
    _, _, txt_ok = read_docx_text_and_tables(sample_docx)
    assert check_stage1_semantic_compliance([txt_ok]) == []
    assert check_stage1_semantic_compliance(["Wet Insulation found", "Nearest Station Reference"])
    _, out_dir = _run_stage1_geotiff(tmp_path)
    manifest = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    assert validate_stage1_manifest(manifest) == []
    _, _, docx_txt = read_docx_text_and_tables(out_dir / "stage1_appendix_b.docx")
    texts = [
        (out_dir / "stage1_manifest.json").read_text(encoding="utf-8"),
        (out_dir / "stage1_field_plan.dxf").read_text(encoding="utf-8", errors="replace"),
        docx_txt,
    ]
    assert check_stage1_semantic_compliance(texts) == []


def test_T1_F4_02_noaa_asos_nearest_station_reference(tmp_path: Path) -> None:
    _, out_dir = _run_stage1_geotiff(tmp_path)
    manifest = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    w = manifest["weather"]
    assert w["source_label"] == "Nearest Station Reference"
    assert w["station_id"] and w["distance_m"] >= 0
    assert len(w["observations"]) >= 1
    assert "astm_checks" in w and "on_roof_editable_fields" in w


def test_T1_F4_03_gps_field_verification_plan_exports(tmp_path: Path) -> None:
    _, out_dir = _run_stage1_geotiff(tmp_path)
    plan_json = json.loads((out_dir / "stage1_field_plan.json").read_text(encoding="utf-8"))
    pts = plan_json.get("points", [])
    core_cnt = len(plan_json.get("core_cut_pins", [])) or sum(1 for p in pts if p.get("pin_type") == "CORE_CUT")
    grid_cnt = len(plan_json.get("tramex_grid_points", [])) or sum(1 for p in pts if p.get("pin_type") == "TRAMEX_GRID")
    assert core_cnt >= 1 and grid_cnt >= 1
    with (out_dir / "stage1_field_plan.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) >= 1


def test_T1_F4_04_stage2_ground_truth_tramex_csv(tmp_path: Path) -> None:
    tramex = write_tramex_csv(tmp_path / "tramex.csv", mode="valid_gt25")
    assert tramex.is_file()
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    out_s2 = tmp_path / "out_s2_tramex"
    res = run_cli([
        "stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"),
        "--ground-truth", str(tramex), "--out-dir", str(out_s2),
    ])
    assert res.returncode == 0, res.stderr
    m2 = json.loads((out_s2 / "stage2_manifest.json").read_text(encoding="utf-8"))
    assert validate_stage2_manifest(m2) == []
    assert m2["verified_wet_sqft"] > 0


def test_T1_F4_05_stage2_ground_truth_batch_close_json(tmp_path: Path) -> None:
    batch = write_batch_close_json(tmp_path / "batch_close.json", mode="valid_fp")
    assert len(json.loads(batch.read_text())["pins"]) == 7
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    out_s2 = tmp_path / "out_s2_batch"
    res = run_cli([
        "stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"),
        "--ground-truth", str(batch), "--out-dir", str(out_s2),
    ])
    assert res.returncode == 0, res.stderr
    m2 = json.loads((out_s2 / "stage2_manifest.json").read_text(encoding="utf-8"))
    assert validate_stage2_manifest(m2) == []
    classes = {p.get("status") or p.get("classification") for p in m2["pin_resolutions"]}
    assert "Wet" in classes and "Dry" in classes and any("False Positive" in c for c in classes)


def test_T1_F4_06_stage2_ground_truth_offline_pwa_json(tmp_path: Path) -> None:
    pwa = write_pwa_taps_json(tmp_path / "pwa_taps.json")
    assert json.loads(pwa.read_text())["device_offline"] is True
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    out_s2 = tmp_path / "out_s2_pwa"
    res = run_cli([
        "stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"),
        "--ground-truth", str(pwa), "--out-dir", str(out_s2),
    ])
    assert res.returncode == 0, res.stderr
    m2 = json.loads((out_s2 / "stage2_manifest.json").read_text(encoding="utf-8"))
    assert validate_stage2_manifest(m2) == []


def test_T1_F4_07_configurable_ibc_threshold_evaluation(tmp_path: Path) -> None:
    assert evaluate_ibc_threshold(20.0, 25.0) is False
    assert evaluate_ibc_threshold(20.0, 15.0) is True
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    s1_path = out_s1 / "stage1_manifest.json"
    s1_data = json.loads(s1_path.read_text(encoding="utf-8"))
    z0_area = float(s1_data["suspect_zones"][0]["area_sqft"])
    s1_data["total_roof_sqft"] = round(z0_area / 0.20, 4)
    s1_path.write_text(json.dumps(s1_data), encoding="utf-8")
    pin0 = s1_data["core_cut_pins"][0]["pin_id"]
    gt = tmp_path / "gt_20pct.csv"
    gt.write_text(f"pin_id,impedance,classification,notes\n{pin0},90,Wet,20% target\n", encoding="utf-8")
    out_25, out_15 = tmp_path / "out_25", tmp_path / "out_15"
    assert run_cli(["stage2", "--stage1-manifest", str(s1_path), "--ground-truth", str(gt), "--ibc-threshold", "25.0", "--out-dir", str(out_25)]).returncode == 0
    assert run_cli(["stage2", "--stage1-manifest", str(s1_path), "--ground-truth", str(gt), "--ibc-threshold", "15.0", "--out-dir", str(out_15)]).returncode == 0
    assert json.loads((out_25 / "stage2_manifest.json").read_text())["exceeds_ibc_threshold"] is False
    assert json.loads((out_15 / "stage2_manifest.json").read_text())["exceeds_ibc_threshold"] is True


def test_T1_F5_01_stage2_dxf_required_layers_and_audit(tmp_path: Path) -> None:
    dxf_fixture = write_sample_dxf(tmp_path / "sample_s2.dxf")
    parsed = parse_dxf_layers_and_entities(dxf_fixture)
    assert CANONICAL_STAGE2_LAYERS.issubset(parsed["layers"])
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    tramex = write_tramex_csv(tmp_path / "tramex.csv")
    out_s2 = tmp_path / "out_s2_dxf"
    assert run_cli(["stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"), "--ground-truth", str(tramex), "--out-dir", str(out_s2)]).returncode == 0
    dxf_info = parse_dxf_layers_and_entities(out_s2 / "deliverable_aligned.dxf")
    assert CANONICAL_STAGE2_LAYERS.issubset(dxf_info["layers"])
    assert dxf_info["ezdxf_audit_errors"] == 0


def test_T1_F5_02_two_point_rubber_sheet_similarity_accuracy(tmp_path: Path) -> None:
    params = solve_2pt_similarity((10.0, 20.0), (50.0, 20.0), (0.0, 0.0), (0.0, 80.0))
    assert max_control_residual(params, [(10.0, 20.0), (50.0, 20.0)], [(0.0, 0.0), (0.0, 80.0)]) < 1e-3
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    m1 = json.loads((out_s1 / "stage1_manifest.json").read_text(encoding="utf-8"))
    tf = m1["rubber_sheet_transform"]
    cli_params = {
        "scale": float(tf["scale"]),
        "cos": math.cos(float(tf["rotation_rad"])),
        "sin": math.sin(float(tf["rotation_rad"])),
        "tx": float(tf["translation_x"]),
        "ty": float(tf["translation_y"]),
    }
    assert abs(cli_params["scale"] - (100.0 / 64.0)) < 1e-4
    assert max_control_residual(
        cli_params,
        [(0.0, 0.0), (64.0, 0.0)],
        [(0.0, 0.0), (100.0, 0.0)],
        coord_space=tf.get("coord_space", "image_pixel"),
    ) < 1e-2
    assert float(tf["rms_residual_cad"]) < 1e-2


def test_T1_F5_03_editable_docx_appendix_b_tables(tmp_path: Path) -> None:
    docx_fx = write_sample_docx(
        tmp_path / "sample_b.docx",
        ["Appendix B — ASTM C1153", "Nearest Station Reference"],
        [["Field", "Nearest Station Reference", "On-Roof Field"], ["Wind", "6 mph", ""]],
    )
    _, tbls, txt = read_docx_text_and_tables(docx_fx)
    assert len(tbls) >= 1 and "Nearest Station Reference" in txt
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    tramex = write_tramex_csv(tmp_path / "tramex.csv")
    out_s2 = tmp_path / "out_s2_docx"
    assert run_cli(["stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"), "--ground-truth", str(tramex), "--out-dir", str(out_s2)]).returncode == 0
    _, tables, full_text = read_docx_text_and_tables(out_s2 / "deliverable_appendix_b.docx")
    assert len(tables) >= 1 and "Nearest Station Reference" in full_text


def test_T1_F5_04_docx_astm_scope_limitation_and_stage1_draft(tmp_path: Path) -> None:
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    _, _, s1_txt = read_docx_text_and_tables(out_s1 / "stage1_appendix_b.docx")
    assert check_stage1_semantic_compliance([s1_txt]) == []
    tramex = write_tramex_csv(tmp_path / "tramex.csv")
    out_s2 = tmp_path / "out_s2_scope"
    assert run_cli(["stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"), "--ground-truth", str(tramex), "--out-dir", str(out_s2)]).returncode == 0
    _, _, s2_txt = read_docx_text_and_tables(out_s2 / "deliverable_appendix_b.docx")
    assert "leak" in s2_txt.lower() or "astm c1153" in s2_txt.lower()


def test_T1_F5_05_branded_client_pdf_validity(tmp_path: Path) -> None:
    pdf_fx = write_minimal_pdf(tmp_path / "sample.pdf", title="DeckTherm ASTM Report")
    info_fx = inspect_pdf(pdf_fx)
    assert info_fx["pages"] >= 1 and "DeckTherm" in info_fx["text"]
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    tramex = write_tramex_csv(tmp_path / "tramex.csv")
    out_s2 = tmp_path / "out_s2_pdf"
    assert run_cli(["stage2", "--stage1-manifest", str(out_s1 / "stage1_manifest.json"), "--ground-truth", str(tramex), "--out-dir", str(out_s2)]).returncode == 0
    pdf_info = inspect_pdf(out_s2 / "deliverable_client_report.pdf")
    assert pdf_info["size_bytes"] > 5000 and pdf_info["pages"] >= 1


def test_T1_F5_06_stage1_dxf_field_plan_layers(tmp_path: Path) -> None:
    s1_dxf_fx = write_sample_dxf(tmp_path / "s1_plan.dxf", layers=("IR_SUSPECT", "CORE_CUT_PINS", "DRY_CONTROL", "ROOF_OUTLINE"))
    parsed_fx = parse_dxf_layers_and_entities(s1_dxf_fx)
    assert CANONICAL_STAGE1_LAYERS.issubset(parsed_fx["layers"])
    assert parsed_fx["entities_by_layer"].get("IR_VERIFIED_WET", 0) == 0
    _, out_s1 = _run_stage1_geotiff(tmp_path)
    dxf_info = parse_dxf_layers_and_entities(out_s1 / "stage1_field_plan.dxf")
    assert CANONICAL_STAGE1_LAYERS.issubset(dxf_info["layers"])
    assert dxf_info["entities_by_layer"].get("IR_VERIFIED_WET", 0) == 0
