"""Adversarial regression tests covering Stage-2 NaN/empty JSON, b-lite & NWS type crashes, and polar coords."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from decktherm.ground_truth_parser import parse_ground_truth
from decktherm.models import Point2D, WeatherFetchError
from decktherm.noaa_asos import fetch_weather_summary, select_asos_stations
from decktherm.stage1_engine import run_stage1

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


@pytest.mark.parametrize("payload_raw", [
    json.dumps([{"pin_id": "CC-01", "tramex_pct": "nan"}]),
    json.dumps([{"pin_id": "CC-01", "tramex_pct": "inf"}]),
    json.dumps([{"pin_id": "CC-01", "tramex_pct": "-inf"}]),
    json.dumps([{"pin_id": "CC-01", "tramex_pct": True}]),
    json.dumps([{"pin_id": "CC-01", "tramex_pct": {"bad": 1}}]),
    json.dumps([{"pin_id": "CC-01", "tramex_pct": 105.0}]),
    json.dumps([{"pin_id": "CC-01", "moisture_reading": "nan"}]),
    '[{"pin_id": "CC-01", "tramex_pct": NaN}]',
    json.dumps({"resolutions": {"CC-01": {"status": "Wet", "tramex_pct": {"bad": 1}}}}),
    json.dumps({"resolutions": {"CC-01": {"status": "Wet", "tramex_pct": "nan"}}}),
    json.dumps({"resolutions": {"CC-01": {"status": "Dry", "tramex_pct": True}}}),
    json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_x": "nan", "cad_y": 0}]),
    '[{"pin_id": "CC-01", "status": "Wet", "cad_xy": [NaN, 0]}]',
    json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_xy": ["nan", 0]}]),
    json.dumps({"resolutions": {"CC-01": {"status": "Wet", "cad_xy": ["nan", 0]}}}),
    json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_xy": [1]}]),
    json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_xy": [True, 0]}]),
    json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_xy": {"x": "nan", "y": 0}}]),
    json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_xy": [10.0, 20.0], "cad_x": 99.0, "cad_y": 20.0}]),
])
def test_stage2_rejects_nan_bool_dict_and_out_of_range_tramex(
    tmp_path: Path, payload_raw: str
) -> None:
    s1_manifest = _prepare_stage1_manifest(tmp_path)
    gt_file = tmp_path / "bad_tramex.json"
    gt_file.write_text(payload_raw, encoding="utf-8")

    with pytest.raises(ValueError):
        parse_ground_truth(gt_file)

    out_s2 = tmp_path / "out_s2"
    res = _run_cli([
        "stage2", "--stage1-manifest", str(s1_manifest),
        "--ground-truth", str(gt_file), "--out-dir", str(out_s2),
    ])
    assert res.returncode == 1
    assert "Traceback" not in res.stderr
    assert "Error:" in res.stderr
    assert not (out_s2 / "stage2_manifest.json").exists()


@pytest.mark.parametrize("empty_payload", [
    {"resolutions": {}},
    {"resolutions": []},
    {"taps": []},
    {"pins": []},
])
def test_stage2_rejects_empty_json_collections(tmp_path: Path, empty_payload: dict) -> None:
    s1_manifest = _prepare_stage1_manifest(tmp_path)
    gt_file = tmp_path / "empty_gt.json"
    gt_file.write_text(json.dumps(empty_payload), encoding="utf-8")

    with pytest.raises(ValueError):
        parse_ground_truth(gt_file)

    res = _run_cli([
        "stage2", "--stage1-manifest", str(s1_manifest),
        "--ground-truth", str(gt_file), "--out-dir", str(tmp_path / "out_empty"),
    ])
    assert res.returncode == 1
    assert "Traceback" not in res.stderr
    assert "Error:" in res.stderr


@pytest.mark.parametrize("bad_pins", [
    {"project_meta": None, "suspect_pins": [{"u": 50, "v": 50}]},
    {"base_plan_page": [], "suspect_pins": [{"u": 50, "v": 50}]},
    {"roof_outline_img": [1, 2, 3], "suspect_pins": [{"u": 50, "v": 50}]},
    {"suspect_pins": [{"u": None, "v": 50}]},
    {"suspect_pins": [{"u": 50, "v": 50}], "dry_control_pins": [{"u": 10}]},
    {"suspect_pins": [{"u": 50, "v": 50}], "dry_control_pins": "bad"},
    {"suspect_pins": [{"u": 50, "v": 50, "ir_image_path": 123}]},
    {"suspect_pins": [{"u": 50, "v": 50, "photo_refs": "bad"}]},
    {"suspect_pins": [{"u": 50, "v": 50, "notes": ["bad"]}]},
])
def test_blite_rejects_malformed_pins_fields_without_traceback(
    tmp_path: Path, bad_pins: dict
) -> None:
    pins_file = tmp_path / "bad_pins.json"
    pins_file.write_text(json.dumps(bad_pins), encoding="utf-8")
    res = _run_cli([
        "stage1", "--mode", "b-lite",
        "--base-plan", str(FIXTURES / "sample_base_plan.png"),
        "--pins-json", str(pins_file),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "10,10", "--img-p2", "210,10",
        "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
        "--out-dir", str(tmp_path / "out_blite"),
    ])
    assert res.returncode == 1
    assert "Traceback" not in res.stderr
    assert "Error:" in res.stderr


@pytest.mark.parametrize("bad_wx", [
    {"nws_points": {"properties": None}, "nws_stations": {"features": []}},
    {"nws_points": {"properties": {"timeZone": "UTC"}}, "nws_stations": {"features": None}},
])
def test_offline_weather_rejects_null_properties_or_features_without_traceback(
    tmp_path: Path, bad_wx: dict
) -> None:
    wx_file = tmp_path / "bad_wx.json"
    wx_file.write_text(json.dumps(bad_wx), encoding="utf-8")
    with pytest.raises(ValueError):
        fetch_weather_summary(41.8781, -87.6298, "2025-10-15", offline_weather_path=wx_file)

    res = _run_cli([
        "stage1", "--mode", "geotiff",
        "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "10,10", "--img-p2", "210,10",
        "--offline-weather", str(wx_file),
        "--out-dir", str(tmp_path / "out_wx"),
    ])
    assert res.returncode == 1
    assert "Traceback" not in res.stderr
    assert "Error:" in res.stderr


@pytest.mark.parametrize("lat,lon", [(90.0, 180.0), (-90.0, -180.0)])
def test_polar_boundary_coordinates_succeed_with_unknown_solar_status(
    tmp_path: Path, lat: float, lon: float
) -> None:
    out_dir = tmp_path / f"polar_{int(lat)}"
    res = _run_cli([
        "stage1", "--mode", "geotiff",
        "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
        "--lat", str(lat), "--lon", str(lon), "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "10,10", "--img-p2", "210,10",
        "--offline-weather", str(FIXTURES / "weather_chicago_clear.json"),
        "--out-dir", str(out_dir),
    ])
    assert res.returncode == 0, res.stderr
    assert "Traceback" not in res.stderr

    manifest = json.loads((out_dir / "stage1_manifest.json").read_text(encoding="utf-8"))
    w = manifest["weather"]
    assert w["sunrise_local"] is None
    assert w["sunset_local"] is None
    assert w["recommended_window_local"] == {}
    assert w["astm_checks"]["solar_load"]["status"] == "UNKNOWN"
    assert w["astm_checks"]["post_sunset_window"]["status"] == "UNKNOWN"
    assert "UNABLE_TO_COMPUTE_POLAR" in w["astm_checks"]["solar_load"]["detail"]


def test_stage2_accepts_valid_cad_xy_list_and_dict(tmp_path: Path) -> None:
    gt_list = tmp_path / "valid_cad_xy_list.json"
    gt_list.write_text(
        json.dumps([{"pin_id": "CC-01", "status": "Wet", "cad_xy": [10.0, 20.0]}]),
        encoding="utf-8",
    )
    res_list = parse_ground_truth(gt_list)
    assert res_list[0].cad_xy == Point2D(x=10.0, y=20.0)

    gt_dict = tmp_path / "valid_cad_xy_dict.json"
    gt_dict.write_text(
        json.dumps({"resolutions": {"CC-01": {"status": "Wet", "cad_xy": {"x": 12.5, "y": 34.5}}}}),
        encoding="utf-8",
    )
    res_dict = parse_ground_truth(gt_dict)
    assert res_dict[0].cad_xy == Point2D(x=12.5, y=34.5)


def test_iem_csv_non_finite_tmpf_matches_missing_M(tmp_path: Path) -> None:
    base = json.loads((FIXTURES / "weather_chicago_clear.json").read_text(encoding="utf-8"))
    csv_nan = dict(base)
    csv_nan["iem_csv"] = base["iem_csv"].replace("56.00,45.00", "nan,45.00", 1)
    csv_m = dict(base)
    csv_m["iem_csv"] = base["iem_csv"].replace("56.00,45.00", "M,45.00", 1)

    wx_nan = tmp_path / "wx_nan.json"
    wx_m = tmp_path / "wx_m.json"
    wx_nan.write_text(json.dumps(csv_nan), encoding="utf-8")
    wx_m.write_text(json.dumps(csv_m), encoding="utf-8")

    out_nan = tmp_path / "out_nan"
    res = _run_cli([
        "stage1", "--mode", "geotiff",
        "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "10,10", "--img-p2", "210,10",
        "--offline-weather", str(wx_nan),
        "--out-dir", str(out_nan),
    ])
    assert res.returncode == 0, res.stderr
    assert "Traceback" not in res.stderr

    s_nan = fetch_weather_summary(41.8781, -87.6298, "2025-10-15", offline_weather_path=wx_nan)
    s_m = fetch_weather_summary(41.8781, -87.6298, "2025-10-15", offline_weather_path=wx_m)
    assert "nan °F" not in s_nan.astm_checks["dew_point_spread"]["detail"]
    assert s_nan.astm_checks["dew_point_spread"] == s_m.astm_checks["dew_point_spread"]


@pytest.mark.parametrize("bad_station_patch", [
    {"distance": {"unitCode": "wmoUnit:m", "value": "nan"}, "coords": [-87.7522, 41.7868]},
    {"distance": {"unitCode": "wmoUnit:m", "value": 15409.8}, "coords": ["nan", 41.9]},
    {"distance": {"unitCode": "wmoUnit:m", "value": "inf"}, "coords": [-87.7522, 41.7868]},
    {"distance": {"unitCode": "wmoUnit:m", "value": 15409.8}, "coords": [-87.7522, "inf"]},
])
def test_noaa_stations_reject_non_finite_distance_and_coordinates(
    tmp_path: Path, bad_station_patch: dict
) -> None:
    base = json.loads((FIXTURES / "weather_chicago_clear.json").read_text(encoding="utf-8"))
    feat = base["nws_stations"]["features"][0]
    feat["properties"]["distance"] = bad_station_patch["distance"]
    feat["geometry"]["coordinates"] = bad_station_patch["coords"]

    with pytest.raises((ValueError, WeatherFetchError)):
        select_asos_stations(base["nws_stations"], 41.8781, -87.6298)

    wx_file = tmp_path / "bad_station.json"
    wx_file.write_text(json.dumps(base), encoding="utf-8")
    res = _run_cli([
        "stage1", "--mode", "geotiff",
        "--input", str(FIXTURES / "sample_roof_kelvin100.tif"),
        "--lat", "41.8781", "--lon", "-87.6298", "--survey-date", "2025-10-15",
        "--cad-p1", "0,0", "--cad-p2", "200,0", "--img-p1", "10,10", "--img-p2", "210,10",
        "--offline-weather", str(wx_file),
        "--out-dir", str(tmp_path / "out_bad_station"),
    ])
    assert res.returncode == 1
    assert "Traceback" not in res.stderr
    assert "Error:" in res.stderr


def test_noaa_stations_accept_missing_distance_using_haversine() -> None:
    base = json.loads((FIXTURES / "weather_chicago_clear.json").read_text(encoding="utf-8"))
    base["nws_stations"]["features"][0]["properties"]["distance"] = None
    stations = select_asos_stations(base["nws_stations"], 41.8781, -87.6298)
    assert len(stations) == 1
    assert stations[0]["station_id"] == "KMDW"
    assert stations[0]["distance_m"] is not None and stations[0]["distance_m"] > 0.0
