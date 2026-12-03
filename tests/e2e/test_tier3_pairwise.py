"""Tier 3 Cross-Feature Pairwise E2E Tests: T3-01..T3-12 (12 tests)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

from .conftest import get_cli_cmd, require_live_or_skip, run_cli
from .fixtures_factory import (
    write_batch_close_json,
    write_geotiff,
    write_minimal_pdf,
    write_pins_json,
    write_pwa_taps_json,
    write_tramex_csv,
)
from .validators import (
    CANONICAL_STAGE2_LAYERS,
    check_stage1_semantic_compliance,
    http_get,
    inspect_pdf,
    parse_dxf_layers_and_entities,
    read_docx_text_and_tables,
    validate_outreach,
    validate_prospects,
    validate_stage1_manifest,
    validate_stage2_manifest,
)


def _require_cli() -> None:
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")


def test_T3_01_geotiff_to_stage1_to_tramex_stage2_all_deliverables(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "roof.tif")
    tramex = write_tramex_csv(tmp_path / "tramex.csv", mode="valid_gt25")
    _require_cli()
    s1_dir, s2_dir = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    _, _, s1_docx = read_docx_text_and_tables(s1_dir / "stage1_appendix_b.docx")
    assert check_stage1_semantic_compliance([(s1_dir / "stage1_manifest.json").read_text(), s1_docx]) == []
    assert run_cli([
        "stage2", "--stage1-manifest", str(s1_dir / "stage1_manifest.json"),
        "--ground-truth", str(tramex), "--out-dir", str(s2_dir),
    ]).returncode == 0
    m2 = json.loads((s2_dir / "stage2_manifest.json").read_text())
    assert validate_stage2_manifest(m2) == []
    assert CANONICAL_STAGE2_LAYERS.issubset(parse_dxf_layers_and_entities(s2_dir / "deliverable_aligned.dxf")["layers"])
    _, _, s2_docx = read_docx_text_and_tables(s2_dir / "deliverable_appendix_b.docx")
    assert f"{m2['verified_wet_pct']:.2f}%" in s2_docx and "ASTM C1153" in s2_docx and "Nearest Station Reference" in s2_docx
    assert inspect_pdf(s2_dir / "deliverable_client_report.pdf")["size_bytes"] > 5000


def test_T3_02_blite_pdf_to_stage1_to_batch_close_false_positives(tmp_path: Path) -> None:
    pdf = write_minimal_pdf(tmp_path / "plan.pdf")
    pins = write_pins_json(tmp_path / "pins.json", tmp_path / "imgs", mode="valid_6")
    batch = write_batch_close_json(tmp_path / "batch.json", mode="valid_fp")
    _require_cli()
    s1_dir, s2_dir = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "b-lite", "--base-plan", str(pdf), "--pins-json", str(pins),
        "--lat", "32.7767", "--lon", "-96.7970", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "0,0", "--img-p2", "612,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    assert run_cli([
        "stage2", "--stage1-manifest", str(s1_dir / "stage1_manifest.json"),
        "--ground-truth", str(batch), "--out-dir", str(s2_dir),
    ]).returncode == 0
    _, _, docx_txt = read_docx_text_and_tables(s2_dir / "deliverable_appendix_b.docx")
    assert "Ponding" in docx_txt and "HVAC" in docx_txt


def test_T3_03_two_point_transform_continuity_stage1_to_stage2_dxf(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "cont.tif")
    tramex = write_tramex_csv(tmp_path / "tramex.csv", mode="valid_gt25")
    _require_cli()
    s1_dir, s2_dir = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "120,40", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    assert run_cli([
        "stage2", "--stage1-manifest", str(s1_dir / "stage1_manifest.json"),
        "--ground-truth", str(tramex), "--out-dir", str(s2_dir),
    ]).returncode == 0
    d1 = parse_dxf_layers_and_entities(s1_dir / "stage1_field_plan.dxf")
    d2 = parse_dxf_layers_and_entities(s2_dir / "deliverable_aligned.dxf")
    assert d1["entities_by_layer"].get("IR_SUSPECT", 0) >= 1
    assert d2["entities_by_layer"].get("IR_SUSPECT", 0) >= 1
    assert d2["entities_by_layer"].get("IR_VERIFIED_WET", 0) >= 1


def test_T3_04_ibc_threshold_flip_consistent_across_manifest_docx_pdf(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "ibc.tif")
    _require_cli()
    s1_dir = tmp_path / "s1"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    s1_p = s1_dir / "stage1_manifest.json"
    s1_d = json.loads(s1_p.read_text())
    z0_area = float(s1_d["suspect_zones"][0]["area_sqft"])
    s1_d["total_roof_sqft"] = round(z0_area / 0.185, 4)
    s1_p.write_text(json.dumps(s1_d))
    pin0 = s1_d["core_cut_pins"][0]["pin_id"]
    gt = tmp_path / "gt_18_5.csv"
    gt.write_text(f"pin_id,impedance,classification,notes\n{pin0},91,Wet,18.5%\n", encoding="utf-8")
    out_15, out_25 = tmp_path / "s2_15", tmp_path / "s2_25"
    assert run_cli(["stage2", "--stage1-manifest", str(s1_p), "--ground-truth", str(gt), "--ibc-threshold", "15.0", "--out-dir", str(out_15)]).returncode == 0
    assert run_cli(["stage2", "--stage1-manifest", str(s1_p), "--ground-truth", str(gt), "--ibc-threshold", "25.0", "--out-dir", str(out_25)]).returncode == 0
    assert json.loads((out_15 / "stage2_manifest.json").read_text())["exceeds_ibc_threshold"] is True
    assert json.loads((out_25 / "stage2_manifest.json").read_text())["exceeds_ibc_threshold"] is False
    _, _, d15 = read_docx_text_and_tables(out_15 / "deliverable_appendix_b.docx")
    _, _, d25 = read_docx_text_and_tables(out_25 / "deliverable_appendix_b.docx")
    assert d15 != d25 and inspect_pdf(out_15 / "deliverable_client_report.pdf")["pages"] >= 1


def test_T3_05_weather_nearest_station_reference_propagates_to_docx_pdf(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "wx.tif")
    tramex = write_tramex_csv(tmp_path / "tramex.csv")
    _require_cli()
    s1_dir, s2_dir = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    station_id = json.loads((s1_dir / "stage1_manifest.json").read_text())["weather"]["station_id"]
    assert run_cli(["stage2", "--stage1-manifest", str(s1_dir / "stage1_manifest.json"), "--ground-truth", str(tramex), "--out-dir", str(s2_dir)]).returncode == 0
    _, _, d1 = read_docx_text_and_tables(s1_dir / "stage1_appendix_b.docx")
    _, _, d2 = read_docx_text_and_tables(s2_dir / "deliverable_appendix_b.docx")
    pdf_txt = inspect_pdf(s2_dir / "deliverable_client_report.pdf")["text"]
    assert station_id in d1 and station_id in d2 and "Nearest Station Reference" in d2
    assert station_id in pdf_txt or "Nearest Station Reference" in pdf_txt


def test_T3_06_web_multi_page_journey_home_privacy_nda(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    for route in ("/", "/privacy", "/nda"):
        matches = [r for r in pw_audit["matrix"] if r["routePath"] == route]
        assert len(matches) == 3 and all(m["status"] == 200 and m["consoleErrors"] == [] for m in matches)
    assert pw_audit["nda"]["sha256"]
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T3_07_web_preview_contract_parity_with_cli_spec(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    p = pw_audit["preview"]
    assert "Unverified Suspect Thermal Anomalies" in p["stage1Text"]
    assert "Nearest Station Reference" in p["stage1Text"]
    for lyr in CANONICAL_STAGE2_LAYERS:
        assert p["layerResults"].get(lyr) is True
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T3_08_prospects_reconcile_100pct_with_outreach_send_log(repo_root: Path) -> None:
    pp, lp = repo_root / "gtm" / "prospects_150.json", repo_root / "gtm" / "outreach_send_log.json"
    cp = repo_root / "gtm" / "outreach_copy.md"
    require_live_or_skip(pp.is_file() and lp.is_file() and cp.is_file(), "M3/M5 GTM artifacts not yet generated")
    prospects = json.loads(pp.read_text(encoding="utf-8"))
    assert validate_prospects(prospects) == []
    log_data = json.loads(lp.read_text(encoding="utf-8"))
    copy_txt = cp.read_text(encoding="utf-8")
    assert validate_outreach(log_data, copy_txt, expected_emails={r["email"].strip().lower() for r in prospects}) == []


def test_T3_09_outreach_urls_resolve_200_on_live_io_site(repo_root: Path, base_url: str | None) -> None:
    cp = repo_root / "gtm" / "outreach_copy.md"
    require_live_or_skip(cp.is_file() and bool(base_url), "M4/M5 live site & outreach_copy.md not yet available")
    copy_txt = cp.read_text(encoding="utf-8")
    urls = [u.rstrip(".,;:") for u in re.findall(r"https://[^\s)>\"]+", copy_txt)]
    assert urls
    for url in urls:
        assert http_get(url).status_code == 200


def test_T3_10_cross_path_geotiff_and_blite_manifest_schema_parity(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "a.tif")
    pdf = write_minimal_pdf(tmp_path / "b.pdf")
    pins = write_pins_json(tmp_path / "pins.json", tmp_path / "imgs", mode="valid_6")
    _require_cli()
    oa, ob = tmp_path / "oa", tmp_path / "ob"
    assert run_cli(["stage1", "--mode", "geotiff", "--input", str(tif), "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15", "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0", "--out-dir", str(oa)]).returncode == 0
    assert run_cli(["stage1", "--mode", "b-lite", "--base-plan", str(pdf), "--pins-json", str(pins), "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15", "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "612,0", "--out-dir", str(ob)]).returncode == 0
    ma = json.loads((oa / "stage1_manifest.json").read_text())
    mb = json.loads((ob / "stage1_manifest.json").read_text())
    assert validate_stage1_manifest(ma) == [] and validate_stage1_manifest(mb) == []


def test_T3_11_offline_pwa_json_drives_full_deliverables(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "pwa.tif")
    pwa = write_pwa_taps_json(tmp_path / "pwa_taps.json")
    _require_cli()
    s1, s2 = tmp_path / "s1", tmp_path / "s2"
    assert run_cli(["stage1", "--mode", "geotiff", "--input", str(tif), "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15", "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0", "--out-dir", str(s1)]).returncode == 0
    assert run_cli(["stage2", "--stage1-manifest", str(s1 / "stage1_manifest.json"), "--ground-truth", str(pwa), "--out-dir", str(s2)]).returncode == 0
    assert (s2 / "deliverable_aligned.dxf").is_file()
    assert (s2 / "deliverable_appendix_b.docx").is_file()
    assert inspect_pdf(s2 / "deliverable_client_report.pdf")["pages"] >= 1


def test_T3_12_repo_git_hygiene_across_pipeline_web_gtm(repo_root: Path) -> None:
    require_live_or_skip((repo_root / ".git").exists(), "M4 git repository not yet initialized")
    res = subprocess.run(["git", "ls-files"], cwd=str(repo_root), capture_output=True, text=True)
    tracked = res.stdout.splitlines()
    for bad in ("prospects_150", "outreach_send_log", ".env"):
        assert not any(bad in f for f in tracked), f"Tracked sensitive file matching {bad}"
    assert not any(f.endswith(".tif") and "tests/" not in f for f in tracked)
