"""Tier 5 Adversarial Hardening E2E Tests: T5-01..T5-08."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from .conftest import require_live_or_skip, run_cli
from .fixtures_factory import write_geotiff
from .validators import (
    http_get,
    inspect_pdf,
    read_docx_text_and_tables,
    validate_outreach,
    validate_stage2_manifest,
)


def test_T5_01_cli_ibc_preround_boundary_25_004(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "ibc25004.tif")
    s1_dir, s2_dir = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    s1_p = s1_dir / "stage1_manifest.json"
    s1_d = json.loads(s1_p.read_text(encoding="utf-8"))
    z0_area = float(s1_d["suspect_zones"][0]["area_sqft"])
    s1_d["total_roof_sqft"] = round(z0_area / 0.25004, 6)
    s1_p.write_text(json.dumps(s1_d), encoding="utf-8")

    pin0 = s1_d["core_cut_pins"][0]["pin_id"]
    gt = tmp_path / "gt.csv"
    gt.write_text(f"pin_id,impedance,classification,notes\n{pin0},94,Wet,25.004%\n", encoding="utf-8")
    assert run_cli([
        "stage2", "--stage1-manifest", str(s1_p), "--ground-truth", str(gt),
        "--ibc-threshold", "25.0", "--out-dir", str(s2_dir),
    ]).returncode == 0
    m2 = json.loads((s2_dir / "stage2_manifest.json").read_text(encoding="utf-8"))
    assert validate_stage2_manifest(m2) == []
    assert m2["verified_wet_pct"] == 25.0
    assert m2["exceeds_ibc_threshold"] is True
    assert m2["recommendation"] == "FULL_REPLACEMENT_RECOMMENDED"
    _, _, docx_txt = read_docx_text_and_tables(s2_dir / "deliverable_appendix_b.docx")
    assert "YES — EXCEEDS" in docx_txt and "FULL_REPLACEMENT_RECOMMENDED" in docx_txt
    pdf_txt = inspect_pdf(s2_dir / "deliverable_client_report.pdf")["text"]
    assert "EXCEEDS 25.0% IBC THRESHOLD" in pdf_txt


def test_T5_02_cli_stage1_atomic_zero_partial_files_on_wet_claim(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "atomic.tif")
    on_roof = tmp_path / "on_roof_wet.json"
    on_roof.write_text(json.dumps({"notes": "Observed wet insulation near drain"}), encoding="utf-8")
    out_dir = tmp_path / "s1_fail"
    out_dir.mkdir(parents=True, exist_ok=True)
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--on-roof-json", str(on_roof), "--out-dir", str(out_dir),
    ])
    assert res.returncode != 0
    assert "Traceback" not in res.stderr
    assert list(out_dir.iterdir()) == []


def test_T5_03_cli_small_grid_spacing_completes_fast(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "fast_grid.tif")
    out_dir = tmp_path / "s1_grid"
    t0 = time.perf_counter()
    res = run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--grid-spacing-ft", "0.05", "--out-dir", str(out_dir),
    ])
    elapsed = time.perf_counter() - t0
    assert res.returncode == 0, res.stderr
    assert elapsed < 5.0
    m1 = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    assert 0 < len(m1["tramex_grid_points"]) <= 400


def test_T5_04_cli_utf8_bom_csv_and_multi_pin_non_wet_split(tmp_path: Path) -> None:
    tif = write_geotiff(tmp_path / "bom_split.tif")
    s1_dir, s2_dir = tmp_path / "s1", tmp_path / "s2"
    assert run_cli([
        "stage1", "--mode", "geotiff", "--input", str(tif),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(s1_dir),
    ]).returncode == 0
    s1_d = json.loads((s1_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    z0_id = s1_d["suspect_zones"][0]["zone_id"]
    z0_area = float(s1_d["suspect_zones"][0]["area_sqft"])

    bom_csv = tmp_path / "bom_multi.csv"
    csv_body = (
        "pin_id,zone_id,impedance,classification,notes\n"
        f"P-01,{z0_id},12,Dry,Dry core 1\n"
        f"P-02,{z0_id},14,Dry,Dry core 2\n"
        f"P-03,{z0_id},22,False Positive (Ponding),Ponding bay\n"
        f"P-04,{z0_id},11,False Positive (HVAC),RTU exhaust\n"
        ",,,,\n"
    )
    bom_csv.write_bytes(b"\xef\xbb\xbf" + csv_body.encode("utf-8"))
    assert run_cli([
        "stage2", "--stage1-manifest", str(s1_dir / "stage1_manifest.json"),
        "--ground-truth", str(bom_csv), "--out-dir", str(s2_dir),
    ]).returncode == 0
    m2 = json.loads((s2_dir / "stage2_manifest.json").read_text(encoding="utf-8"))
    assert m2["verified_wet_sqft"] == 0.0
    assert abs(m2["dry_sqft"] - round(z0_area * 0.5, 2)) <= 0.05
    assert m2["false_positive_breakdown_sqft"]["False Positive (Ponding)"] > 0.0
    assert m2["false_positive_breakdown_sqft"]["False Positive (HVAC)"] > 0.0
    _, _, docx_txt = read_docx_text_and_tables(s2_dir / "deliverable_appendix_b.docx")
    assert "Ponding" in docx_txt and "HVAC" in docx_txt


def test_T5_05_web_strict_zero_svg_small_targets_and_ibc_unrounded(
    pw_audit: dict[str, Any], real_web_ready: bool
) -> None:
    assert pw_audit.get("violations") == []
    for row in pw_audit["matrix"]:
        assert row["layout"]["svgSmallTargets"] == []
        assert row["layout"]["smallTargets"] == []
        assert row["layout"]["docOverflow"] is False
    assert pw_audit["mobile390"]["layout"]["docOverflow"] is False
    assert pw_audit["mobile390"]["layout"]["svgSmallTargets"] == []
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")
    p = pw_audit["preview"]
    assert ">" in p["ibcUnroundedText"] and "Recover Eligible" not in p["ibcUnroundedText"]
    assert p["multiPinWetText"] == "5,950 sq ft"


def test_T5_06_live_intake_email_mx_and_mailto_parity(
    repo_root: Path, base_url: str | None, run_live: bool
) -> None:
    require_live_or_skip(run_live and bool(base_url), "Live base_url required for intake MX parity check")
    assert base_url is not None
    home_html = http_get(f"{base_url}/").text
    priv_html = http_get(f"{base_url}/privacy").text
    m = re.search(r'id="intake-mailto-link"[^>]*href="mailto:([^"?]+)', home_html)
    assert m is not None, "Missing #intake-mailto-link mailto: href on live /"
    intake_email = m.group(1).strip().lower()
    assert intake_email in priv_html.lower()
    copy_txt = (repo_root / "gtm" / "outreach_copy.md").read_text(encoding="utf-8")
    assert intake_email in copy_txt.lower()
    domain = intake_email.split("@", 1)[1]
    mx_records: list[str] = []
    if shutil.which("dig"):
        dig_res = subprocess.run(["dig", "+short", "MX", domain], capture_output=True, text=True, timeout=15)
        mx_records = [ln.strip() for ln in dig_res.stdout.splitlines() if ln.strip()]
    if not mx_records:
        doh = http_get(f"https://cloudflare-dns.com/dns-query?name={domain}&type=MX")
        mx_records = [ans.get("data", "") for ans in doh.json().get("Answer", []) if ans.get("data")]
    assert mx_records, f"Intake email domain {domain} has zero MX records"


def test_T5_07_live_outreach_poll_reconciliation(repo_root: Path) -> None:
    lp = repo_root / "gtm" / "outreach_send_log.json"
    cp = repo_root / "gtm" / "outreach_copy.md"
    pp = repo_root / "gtm" / "prospects_150.json"
    require_live_or_skip(lp.is_file() and cp.is_file() and pp.is_file(), "M5 outreach log not yet generated")
    log_data = json.loads(lp.read_text(encoding="utf-8"))
    copy_txt = cp.read_text(encoding="utf-8")
    prospects = json.loads(pp.read_text(encoding="utf-8"))
    assert validate_outreach(log_data, copy_txt, {p["email"].strip().lower() for p in prospects}) == []
    assert log_data["total_covered"] >= 150
    assert log_data["phone_calls_made"] == 0
    total_acct = int(log_data["sent_count"]) + int(log_data["queued_count"]) + int(log_data["bounced_count"])
    assert total_acct == log_data["total_covered"] >= 150
    assert int(log_data.get("total_dispatched", total_acct)) == total_acct


def test_T5_08_repo_all_files_under_500_lines(repo_root: Path) -> None:
    exts = {".py", ".js", ".mjs", ".html", ".css"}
    roots = [repo_root / "src", repo_root / "web", repo_root / "scripts", repo_root / "tests"]
    violations: list[tuple[str, int]] = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in exts:
                continue
            if "__pycache__" in path.parts or "node_modules" in path.parts:
                continue
            count = len(path.read_text(encoding="utf-8", errors="ignore").splitlines())
            if count >= 500:
                violations.append((str(path.relative_to(repo_root)), count))
    assert violations == [], f"Files >= 500 lines: {violations}"
