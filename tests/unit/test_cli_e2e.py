"""End-to-end CLI tests for both --mode geotiff and --mode b-lite."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_cli_geotiff_stage1_to_stage2(tmp_path: Path) -> None:
    s1_out = tmp_path / "geo_s1"
    s2_out = tmp_path / "geo_s2"
    r1 = subprocess.run(
        [
            sys.executable, "-m", "decktherm", "stage1",
            "--mode", "geotiff",
            "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
            "--lat", "41.8781", "--lon", "-87.6298",
            "--survey-date", "2025-10-15",
            "--cad-p1", "0,0", "--cad-p2", "200,150",
            "--img-p1", "0,300", "--img-p2", "400,0",
            "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
            "--out-dir", str(s1_out),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[stage1] mode=geotiff" in r1.stdout

    r2 = subprocess.run(
        [
            sys.executable, "-m", "decktherm", "stage2",
            "--stage1-manifest", str(s1_out / "stage1_manifest.json"),
            "--ground-truth", str(FIXTURES / "batch_close.json"),
            "--ibc-threshold", "25.0",
            "--out-dir", str(s2_out),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "exceeds_ibc=True" in r2.stdout
    assert (s2_out / "deliverable_aligned.dxf").exists()
    assert (s2_out / "deliverable_appendix_b.docx").exists()
    assert (s2_out / "deliverable_client_report.pdf").exists()


def test_cli_blite_stage1_to_stage2(tmp_path: Path) -> None:
    s1_out = tmp_path / "blite_s1"
    s2_out = tmp_path / "blite_s2"
    subprocess.run(
        [
            sys.executable, "-m", "decktherm", "stage1",
            "--mode", "b-lite",
            "--base-plan", str(FIXTURES / "sample_base_plan.pdf"),
            "--pins-json", str(FIXTURES / "sample_pins_blite.json"),
            "--lat", "41.8781", "--lon", "-87.6298",
            "--survey-date", "2025-10-15",
            "--cad-p1", "0,0", "--cad-p2", "280,200",
            "--img-p1", "50,550", "--img-p2", "750,50",
            "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
            "--out-dir", str(s1_out),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    subprocess.run(
        [
            sys.executable, "-m", "decktherm", "stage2",
            "--stage1-manifest", str(s1_out / "stage1_manifest.json"),
            "--ground-truth", str(FIXTURES / "tramex_export.csv"),
            "--ibc-threshold", "25.0",
            "--out-dir", str(s2_out),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    manifest = json.loads((s2_out / "stage2_manifest.json").read_text(encoding="utf-8"))
    assert manifest["stage"] == "STAGE_2_VERIFIED"
    assert manifest["exceeds_ibc_threshold"] is False
    assert (s2_out / "deliverable_client_report.pdf").exists()
