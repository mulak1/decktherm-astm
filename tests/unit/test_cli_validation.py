"""Regression tests for centralized CLI validation, clean error boundaries, and Stage-1/2 guards."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from decktherm.cli_validation import (
    parse_xy_pair,
    validate_finite_positive,
    validate_lat_lon,
    validate_out_dir,
    validate_range,
    validate_survey_date,
    validate_survey_hour,
)
from decktherm.models import Point2D
from decktherm.noaa_asos import fetch_weather_summary
from decktherm.stage1_engine import run_stage1
from decktherm.stage2_engine import parse_ground_truth

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "decktherm", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _prepare_stage1_manifest(tmp_path: Path, name: str = "s1") -> Path:
    out_dir = tmp_path / name
    run_stage1(
        mode="geotiff",
        input_tif=FIXTURES / "sample_roof_kelvin100.tif",
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
        img_p1=Point2D(x=0.0, y=300.0),
        img_p2=Point2D(x=400.0, y=0.0),
        out_dir=out_dir,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    return out_dir / "stage1_manifest.json"


# --- Direct validator unit tests ---

@pytest.mark.parametrize("lat,lon", [
    (95.0, -87.6),
    (-90.1, -87.6),
    (41.8, -200.0),
    (41.8, 180.1),
    (float("nan"), -87.6),
    (41.8, float("inf")),
])
def test_validate_lat_lon_rejects_invalid_and_non_finite(lat: float, lon: float) -> None:
    with pytest.raises(ValueError):
        validate_lat_lon(lat, lon)


@pytest.mark.parametrize("bad_date", ["not-a-date", "2026-02-30", "20251015", "2025/10/15", ""])
def test_validate_survey_date_rejects_invalid_and_compact(bad_date: str) -> None:
    with pytest.raises(ValueError):
        validate_survey_date(bad_date)


@pytest.mark.parametrize("bad_hour", [-1, 24, 100])
def test_validate_survey_hour_rejects_out_of_range(bad_hour: int) -> None:
    with pytest.raises(ValueError):
        validate_survey_hour(bad_hour)


@pytest.mark.parametrize("bad_xy", ["nan,0", "0,inf", "-inf,5", "10", "10,abc", ","])
def test_parse_xy_pair_rejects_non_finite_and_malformed(bad_xy: str) -> None:
    with pytest.raises(ValueError):
        parse_xy_pair(bad_xy)


def test_numeric_bounds_validators() -> None:
    assert validate_finite_positive(10.0, "grid_spacing_ft") == 10.0
    for bad in (0.0, -5.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            validate_finite_positive(bad, "grid_spacing_ft")
    with pytest.raises(ValueError):
        validate_range(0.0, "ibc_threshold", 0.0, 100.0, min_inclusive=False, max_inclusive=True)
    with pytest.raises(ValueError):
        validate_range(101.0, "tramex_wet_pct", 0.0, 100.0, min_inclusive=True, max_inclusive=True)
    assert validate_range(0.0, "tramex_wet_pct", 0.0, 100.0, min_inclusive=True, max_inclusive=True) == 0.0


# --- Weather upfront validation vs transient network fallback ---

@pytest.mark.parametrize("lat,lon,sdate", [
    (95.0, -200.0, "2025-10-15"),
    (41.87, -87.62, "not-a-date"),
    (41.87, -87.62, "2026-02-30"),
    (float("nan"), -87.62, "2025-10-15"),
])
def test_fetch_weather_summary_rejects_invalid_inputs_even_with_allow_fallback(
    lat: float, lon: float, sdate: str
) -> None:
    with pytest.raises(ValueError):
        fetch_weather_summary(lat=lat, lon=lon, survey_date=sdate, allow_fallback=True)


def test_fetch_weather_summary_preserves_offline_fallback_for_valid_inputs() -> None:
    with patch("decktherm.noaa_asos._get_with_retry", side_effect=requests.ConnectionError("transient")):
        summary = fetch_weather_summary(41.8781, -87.6298, "2025-10-15", allow_fallback=True)
        assert summary.fetch_status == "FALLBACK_OFFLINE"
        assert summary.station_id == "UNAVAILABLE"


# --- Clean CLI error boundary tests (non-zero exit & zero Traceback) ---

@pytest.mark.parametrize("lat,lon,sdate", [
    ("95.0", "-200.0", "not-a-date"),
    ("41.87", "-87.62", "2026-02-30"),
    ("nan", "-87.62", "2025-10-15"),
    ("41.87", "inf", "2025-10-15"),
    ("41.87", "-87.62", "20251015"),
])
def test_cli_stage1_invalid_coords_or_date_exits_cleanly(
    tmp_path: Path, lat: str, lon: str, sdate: str
) -> None:
    res = _run_cli([
        "stage1", "--mode", "geotiff", "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
        "--lat", lat, "--lon", lon, "--survey-date", sdate,
        "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
        "--out-dir", str(tmp_path / "out_bad_loc"),
    ])
    assert res.returncode != 0
    assert "Traceback" not in res.stderr
    assert "Error:" in res.stderr


def test_cli_stage1_missing_and_corrupt_geotiff_clean_error(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.tif"
    corrupt.write_text("NOT A GEOTIFF", encoding="utf-8")
    for tif_path in (tmp_path / "missing.tif", corrupt):
        res = _run_cli([
            "stage1", "--mode", "geotiff", "--input", str(tif_path),
            "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
            "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "64,0",
            "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
            "--out-dir", str(tmp_path / f"out_{tif_path.stem}"),
        ])
        assert res.returncode != 0
        assert "Traceback" not in res.stderr
        assert "Error:" in res.stderr


def test_cli_stage1_blite_empty_pins_dict_list_and_missing_photo(tmp_path: Path) -> None:
    empty_dict = tmp_path / "empty_dict.json"
    empty_dict.write_text("{}", encoding="utf-8")
    empty_list = tmp_path / "empty_list.json"
    empty_list.write_text("[]", encoding="utf-8")
    missing_photo = tmp_path / "missing_photo.json"
    missing_photo.write_text(
        json.dumps({"suspect_pins": [{"u": 50, "v": 50, "ir_image_path": "does_not_exist.png"}]}),
        encoding="utf-8",
    )
    for idx, pins_file in enumerate((empty_dict, empty_list, missing_photo)):
        res = _run_cli([
            "stage1", "--mode", "b-lite",
            "--base-plan", str(FIXTURES / "sample_base_plan.png"),
            "--pins-json", str(pins_file),
            "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
            "--cad-p1", "0,0", "--cad-p2", "100,0", "--img-p1", "0,0", "--img-p2", "100,0",
            "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
            "--out-dir", str(tmp_path / f"out_blite_{idx}"),
        ])
        assert res.returncode != 0
        assert "Traceback" not in res.stderr
        assert "Error:" in res.stderr


def test_cli_stage1_unwritable_outdir_identical_pts_nan_pairs_and_bad_grid(tmp_path: Path) -> None:
    existing_file = tmp_path / "not_a_dir"
    existing_file.write_text("occupied", encoding="utf-8")
    with pytest.raises(NotADirectoryError):
        validate_out_dir(existing_file / "child")

    cases = [
        ["--out-dir", "/dev/null/forbidden_decktherm_out", "--cad-p1", "0,0", "--cad-p2", "100,0"],
        ["--out-dir", str(tmp_path / "file_out"), "--cad-p1", "0,0", "--cad-p2", "100,0"],
        ["--out-dir", str(tmp_path / "same_pts"), "--cad-p1", "0,0", "--cad-p2", "0,0"],
        ["--out-dir", str(tmp_path / "nan_pt"), "--cad-p1", "nan,0", "--cad-p2", "100,0"],
        ["--out-dir", str(tmp_path / "bad_grid"), "--cad-p1", "0,0", "--cad-p2", "100,0", "--grid-spacing-ft", "0"],
        ["--out-dir", str(tmp_path / "bad_roof"), "--cad-p1", "0,0", "--cad-p2", "100,0", "--roof-sqft", "-10"],
        ["--out-dir", str(tmp_path / "bad_hr"), "--cad-p1", "0,0", "--cad-p2", "100,0", "--survey-hour", "25"],
        [
            "--out-dir", str(tmp_path / "bad_on_roof"), "--cad-p1", "0,0", "--cad-p2", "100,0",
            "--on-roof-json", str(tmp_path / "missing_on_roof.json"),
        ],
    ]
    # Ensure tmp_path/file_out is an existing regular file
    (tmp_path / "file_out").write_text("x", encoding="utf-8")

    for extra in cases:
        res = _run_cli([
            "stage1", "--mode", "geotiff", "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
            "--lat", "41.87", "--lon", "-87.62", "--survey-date", "2025-10-15",
            "--img-p1", "0,0", "--img-p2", "64,0",
            "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
            *extra,
        ])
        assert res.returncode != 0
        assert "Traceback" not in res.stderr


def test_cli_stage2_malformed_empty_csv_and_bad_classifications(tmp_path: Path) -> None:
    s1_manifest = _prepare_stage1_manifest(tmp_path)

    malformed_csv = tmp_path / "malformed.csv"
    malformed_csv.write_text("wrong_col,reading\nPIN-01,not_a_number\n", encoding="utf-8")

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("pin_id,impedance,classification\n", encoding="utf-8")

    bad_cls_json = tmp_path / "bad_cls.json"
    bad_cls_json.write_text(json.dumps({"resolutions": {"CC-01": "Maybe Wet"}}), encoding="utf-8")

    none_cls_json = tmp_path / "none_cls.json"
    none_cls_json.write_text(json.dumps({"resolutions": {"CC-01": {"classification": None}}}), encoding="utf-8")

    non_str_cls_json = tmp_path / "int_cls.json"
    non_str_cls_json.write_text(json.dumps({"resolutions": {"CC-01": {"status": 123}}}), encoding="utf-8")

    with pytest.raises(ValueError, match="zero data rows"):
        parse_ground_truth(empty_csv)
    with pytest.raises(ValueError, match="string classification"):
        parse_ground_truth(none_cls_json)
    with pytest.raises(ValueError, match="string classification"):
        parse_ground_truth(non_str_cls_json)

    for idx, gt in enumerate((malformed_csv, empty_csv, bad_cls_json, none_cls_json, non_str_cls_json)):
        res = _run_cli([
            "stage2",
            "--stage1-manifest", str(s1_manifest),
            "--ground-truth", str(gt),
            "--out-dir", str(tmp_path / f"s2_err_{idx}"),
        ])
        assert res.returncode != 0
        assert "Traceback" not in res.stderr
        assert "Error:" in res.stderr
