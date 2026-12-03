"""Tier 4 Real-World Application Scenario E2E Tests: T4-01..T4-05 (5 workloads)."""

from __future__ import annotations

import json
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


def test_T4_01_midwest_85k_tpo_geotiff_gt25_full_tearoff(tmp_path: Path) -> None:
    """85k sq ft Midwest TPO DJI Terra 16-bit Kelvinx100 GeoTIFF (>25% IBC tear-off)."""
    tif = write_geotiff(
        tmp_path / "midwest_tpo_85k.tif",
        width=100,
        height=85,
        unit="kelvin_x100",
        anomalies=[(8, 8, 38, 46, 6.5), (46, 48, 76, 86, 5.2)],
        pixel_size_m=0.96,
    )
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    s1, s2 = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "300,50", "--img-p1", "0,0", "--img-p2", "100,0",
        "--out-dir", str(s1),
    ]).returncode == 0
    m1 = json.loads((s1 / "stage1_manifest.json").read_text())
    assert validate_stage1_manifest(m1) == []
    tramex = tmp_path / "tramex_gt25.csv"
    lines = ["pin_id,impedance,classification,notes"]
    for p in m1["core_cut_pins"]:
        cls = "Wet" if p["zone_type"] == "suspect" else "Dry"
        imp = 92.0 if cls == "Wet" else 14.0
        lines.append(f"{p['pin_id']},{imp},{cls},Field verification")
    tramex.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _, _, s1_docx = read_docx_text_and_tables(s1 / "stage1_appendix_b.docx")
    assert check_stage1_semantic_compliance([(s1 / "stage1_manifest.json").read_text(), s1_docx]) == []
    assert run_cli(["stage2", "--stage1-manifest", str(s1 / "stage1_manifest.json"), "--ground-truth", str(tramex), "--out-dir", str(s2)]).returncode == 0
    m2 = json.loads((s2 / "stage2_manifest.json").read_text())
    assert validate_stage2_manifest(m2) == []
    assert m2["exceeds_ibc_threshold"] is True and m2["verified_wet_pct"] > 25.0
    assert CANONICAL_STAGE2_LAYERS.issubset(parse_dxf_layers_and_entities(s2 / "deliverable_aligned.dxf")["layers"])
    assert inspect_pdf(s2 / "deliverable_client_report.pdf")["size_bytes"] > 5000


def test_T4_02_modbit_42k_handheld_blite_lt25_false_positives(tmp_path: Path) -> None:
    """42k sq ft Mod-Bit handheld Path (b-lite) with Ponding/HVAC false positives (<25% IBC)."""
    pdf = write_minimal_pdf(tmp_path / "modbit_42k.pdf", title="Dallas 42k Mod-Bit Roof Plan")
    pins = write_pins_json(tmp_path / "pins_6.json", tmp_path / "imgs", mode="valid_6")
    batch = write_batch_close_json(tmp_path / "batch_close.json", mode="valid_fp")
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    s1, s2 = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "b-lite", "--base-plan", str(pdf), "--pins-json", str(pins),
        "--lat", "32.7767", "--lon", "-96.7970", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "240,0", "--img-p1", "0,0", "--img-p2", "612,0",
        "--out-dir", str(s1),
    ]).returncode == 0
    s1_p = s1 / "stage1_manifest.json"
    s1_d = json.loads(s1_p.read_text())
    s1_d["total_roof_sqft"] = 42000.0
    s1_p.write_text(json.dumps(s1_d))
    assert run_cli(["stage2", "--stage1-manifest", str(s1_p), "--ground-truth", str(batch), "--out-dir", str(s2)]).returncode == 0
    m2 = json.loads((s2 / "stage2_manifest.json").read_text())
    assert validate_stage2_manifest(m2) == []
    assert m2["exceeds_ibc_threshold"] is False and m2["verified_wet_pct"] < 25.0
    _, _, docx_txt = read_docx_text_and_tables(s2 / "deliverable_appendix_b.docx")
    assert "Ponding" in docx_txt and "HVAC" in docx_txt


def test_T4_03_split_actor_thermographer_to_pwa_to_iibec_principal(tmp_path: Path) -> None:
    """Split-actor resilience: Thermographer Stage 1 -> Field Tech offline PWA -> IIBEC Principal Stage 2."""
    tif = write_geotiff(tmp_path / "split.tif")
    pwa = write_pwa_taps_json(tmp_path / "field_taps.json")
    require_live_or_skip(get_cli_cmd() is not None, "M1 CLI python -m decktherm not yet built")
    s1, s2 = tmp_path / "actor1_s1", tmp_path / "actor3_s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1),
    ]).returncode == 0
    _, _, s1_docx = read_docx_text_and_tables(s1 / "stage1_appendix_b.docx")
    assert check_stage1_semantic_compliance([s1_docx]) == []
    assert run_cli([
        "stage2", "--stage1-manifest", str(s1 / "stage1_manifest.json"),
        "--ground-truth", str(pwa), "--ibc-threshold", "25.0", "--out-dir", str(s2),
    ]).returncode == 0
    _, _, s2_docx = read_docx_text_and_tables(s2 / "deliverable_appendix_b.docx")
    assert "Nearest Station Reference" in s2_docx
    assert "astm c1153" in s2_docx.lower() or "leak" in s2_docx.lower()


def test_T4_04_firm_privacy_nda_onboarding_desktop_and_mobile(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    """Full Playwright onboarding journey across 1440x900 & 375x667: / -> /privacy -> /nda."""
    for route in ("/", "/privacy", "/nda"):
        for w in (375, 768, 1440):
            row = next(r for r in pw_audit["matrix"] if r["routePath"] == route and r["viewport"]["width"] == w)
            assert row["status"] == 200 and row["consoleErrors"] == [] and row["layout"]["docOverflow"] is False
    assert pw_audit["nda"]["sha256"] and pw_audit["nda"]["downloadedText"]
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T4_05_full_gtm_readiness_and_live_io_audit(repo_root: Path, base_url: str | None) -> None:
    """Full GTM + Deploy audit: 150 MX-valid pros, 150 plain-text emails, 0 calls, live HTTPS 200."""
    pp, lp = repo_root / "gtm" / "prospects_150.json", repo_root / "gtm" / "outreach_send_log.json"
    cp = repo_root / "gtm" / "outreach_copy.md"
    require_live_or_skip(
        pp.is_file() and lp.is_file() and cp.is_file() and bool(base_url) and (repo_root / ".git").exists(),
        "M3/M4/M5 live site, git repo, and GTM outreach artifacts not yet complete",
    )
    prospects = json.loads(pp.read_text(encoding="utf-8"))
    assert validate_prospects(prospects) == []
    log_data = json.loads(lp.read_text(encoding="utf-8"))
    copy_txt = cp.read_text(encoding="utf-8")
    assert validate_outreach(log_data, copy_txt, {r["email"].strip().lower() for r in prospects}, base_url) == []
    assert base_url is not None and base_url.startswith("https://")
    for route in ("/", "/privacy", "/nda"):
        assert http_get(f"{base_url}{route}").status_code == 200
    tracked = subprocess.run(["git", "ls-files"], cwd=str(repo_root), capture_output=True, text=True).stdout
    assert "prospects_150" not in tracked and "outreach_send_log" not in tracked
