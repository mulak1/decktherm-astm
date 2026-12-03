"""Tier 5 white-box regression tests for GAP-01..GAP-10."""

from __future__ import annotations

import importlib.util
import json
import time
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, patch

import pytest
from docx import Document
from pydantic import ValidationError

from decktherm.docx_export import export_stage1_docx
from decktherm.ground_truth_parser import parse_ground_truth
from decktherm.ingest_handheld import ingest_handheld
from decktherm.models import ComplianceError, Point2D, Stage1Manifest
from decktherm.rubber_sheet import fit_similarity_transform
from decktherm.stage1_engine import _generate_tramex_grid, run_stage1
from decktherm.stage2_engine import run_stage2

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "launch_outreach.py"


def _load_launch_outreach() -> ModuleType:
    spec = importlib.util.spec_from_file_location("launch_outreach_t5", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _prepare_stage1(tmp_path: Path, name: str = "s1") -> Path:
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


def test_stage2_ibc_preround_25_004_exceeds_true(tmp_path: Path) -> None:
    s1_path = _prepare_stage1(tmp_path)
    s1_data = json.loads(s1_path.read_text(encoding="utf-8"))
    s1_data["suspect_zones"][0]["area_sqft"] = 2500.4
    s1_data["total_roof_sqft"] = 10000.0
    s1_path.write_text(json.dumps(s1_data), encoding="utf-8")

    gt_path = tmp_path / "gt.json"
    gt_path.write_text(
        json.dumps({"resolutions": {"CC-01": {"zone_id": "S-01", "status": "Wet"}}}),
        encoding="utf-8",
    )
    s2 = run_stage2(s1_path, gt_path, tmp_path / "s2", ibc_threshold_pct=25.0)
    assert s2.verified_wet_sqft == 2500.4
    assert s2.verified_wet_pct == 25.0
    assert s2.exceeds_ibc_threshold is True
    assert s2.recommendation == "FULL_REPLACEMENT_RECOMMENDED"


def test_stage2_multi_pin_non_wet_proportional_apportionment(tmp_path: Path) -> None:
    s1_path = _prepare_stage1(tmp_path)
    s1_data = json.loads(s1_path.read_text(encoding="utf-8"))
    s1_data["suspect_zones"][0]["area_sqft"] = 1000.0
    s1_path.write_text(json.dumps(s1_data), encoding="utf-8")

    gt_path = tmp_path / "gt_nonwet.json"
    gt_path.write_text(
        json.dumps(
            {
                "resolutions": {
                    "P-01": {"zone_id": "S-01", "status": "Dry"},
                    "P-02": {"zone_id": "S-01", "status": "Dry"},
                    "P-03": {"zone_id": "S-01", "status": "False Positive (Ponding)"},
                    "P-04": {"zone_id": "S-01", "status": "False Positive (HVAC)"},
                }
            }
        ),
        encoding="utf-8",
    )
    s2 = run_stage2(s1_path, gt_path, tmp_path / "s2_nonwet")
    assert s2.verified_wet_sqft == 0.0
    assert s2.dry_sqft == 500.0
    assert s2.false_positive_breakdown_sqft["False Positive (Ponding)"] == 250.0
    assert s2.false_positive_breakdown_sqft["False Positive (HVAC)"] == 250.0
    assert s2.false_positive_sqft_total == 500.0
    s1_res = next(z for z in s2.cleared_zones if z.zone_id == "S-01")
    assert s1_res.mixed_pins is True
    assert "Cleared Mixed" in s1_res.status


def test_stage2_duplicate_pin_id_deterministic(tmp_path: Path) -> None:
    dup_csv = tmp_path / "dup.csv"
    dup_csv.write_text(
        "pin_id,impedance,classification\nCC-01,90,Wet\nCC-01,10,Dry\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate"):
        parse_ground_truth(dup_csv)

    dup_json = tmp_path / "dup.json"
    dup_json.write_text(
        json.dumps([
            {"pin_id": "CC-01", "status": "Wet"},
            {"pin_id": "CC-01", "status": "Dry"},
        ]),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate"):
        parse_ground_truth(dup_json)


def test_stage1_atomic_staging_on_compliance_error(tmp_path: Path) -> None:
    on_roof = tmp_path / "on_roof_bad.json"
    on_roof.write_text(json.dumps({"notes": "Roof shows wet insulation near drain"}), encoding="utf-8")
    out_geo = tmp_path / "out_geo_fail"
    with pytest.raises(ComplianceError):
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
            out_dir=out_geo,
            offline_weather=FIXTURES / "weather_chicago_clear.json",
            on_roof_json=on_roof,
        )
    assert list(out_geo.iterdir()) == []

    bad_pins = tmp_path / "bad_pins.json"
    bad_pins.write_text(
        json.dumps({"suspect_pins": [{"zone_id": "S-01", "u": 50, "v": 50, "notes": "Confirmed wet insulation"}]}),
        encoding="utf-8",
    )
    out_blite = tmp_path / "out_blite_fail"
    with pytest.raises(ComplianceError):
        run_stage1(
            mode="b-lite",
            base_plan=FIXTURES / "sample_base_plan.png",
            pins_json=bad_pins,
            lat=41.8781,
            lon=-87.6298,
            survey_date="2025-10-15",
            cad_p1=Point2D(x=0.0, y=0.0),
            cad_p2=Point2D(x=200.0, y=150.0),
            img_p1=Point2D(x=0.0, y=300.0),
            img_p2=Point2D(x=400.0, y=0.0),
            out_dir=out_blite,
            offline_weather=FIXTURES / "weather_chicago_clear.json",
        )
    assert list(out_blite.iterdir()) == []


def test_tramex_grid_tiny_spacing_o1_skip() -> None:
    outline = [Point2D(x=0, y=0), Point2D(x=200, y=0), Point2D(x=200, y=150), Point2D(x=0, y=150)]
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0, y=150),
        img_p2=Point2D(x=200, y=0),
        cad_p1=Point2D(x=0, y=0),
        cad_p2=Point2D(x=200, y=150),
    )
    t0 = time.perf_counter()
    pts, chosen_sp = _generate_tramex_grid(outline, [], tf, requested_spacing_ft=0.01, max_points=400)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5
    assert 0 < len(pts) <= 400
    assert chosen_sp >= 10.0


def test_ground_truth_csv_utf8_bom_and_comma_blank_rows(tmp_path: Path) -> None:
    bom_csv = tmp_path / "bom.csv"
    bom_csv.write_bytes(b"\xef\xbb\xbfpin_id,impedance,classification\nCC-01,88,Wet\n,,\n  , , \n")
    res = parse_ground_truth(bom_csv)
    assert len(res) == 1
    assert res[0].pin_id == "CC-01"
    assert res[0].status == "Wet"
    assert res[0].moisture_reading == 88.0


def test_blite_collinear_outline_zero_sqft_rejected(tmp_path: Path) -> None:
    pins = tmp_path / "collinear_pins.json"
    pins.write_text(
        json.dumps({
            "roof_outline_img": [[0, 0], [100, 0], [200, 0]],
            "suspect_pins": [{"zone_id": "S-01", "u": 50, "v": 0}],
        }),
        encoding="utf-8",
    )
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0, y=100),
        img_p2=Point2D(x=200, y=0),
        cad_p1=Point2D(x=0, y=0),
        cad_p2=Point2D(x=200, y=100),
    )
    with pytest.raises(ValueError, match="total_roof_sqft"):
        ingest_handheld(FIXTURES / "sample_base_plan.png", pins, tf, tmp_path / "out_col")

    s1_path = _prepare_stage1(tmp_path)
    s1_raw = json.loads(s1_path.read_text(encoding="utf-8"))
    s1_raw["total_roof_sqft"] = 0.0
    with pytest.raises(ValidationError):
        Stage1Manifest.model_validate(s1_raw)


def test_docx_distance_zero_renders_zero_miles(tmp_path: Path) -> None:
    s1_path = _prepare_stage1(tmp_path)
    s1 = Stage1Manifest.model_validate_json(s1_path.read_text(encoding="utf-8"))
    s1.weather.distance_m = 0.0
    docx_out = tmp_path / "dist_zero.docx"
    export_stage1_docx(s1, None, docx_out)
    doc = Document(str(docx_out))
    cells = [c.text for tbl in doc.tables for row in tbl.rows for c in row.cells]
    assert "0.0 mi (0 m)" in cells


def test_launch_outreach_quotes_newest_timestamp_and_bounced_accounting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lo = _load_launch_outreach()
    phrase = lo.gmail_search_phrase('Review "Phase 1" ASTM Roof Report')
    assert '"' not in phrase

    newest_first_rows = [
        {"to": "a@example.com", "subject": "Subj", "date": "Wed, 03 Dec 2026 12:00:00 +0000", "message_id": "newer"},
        {"to": "a@example.com", "subject": "Subj", "date": "Wed, 03 Dec 2026 08:00:00 +0000", "message_id": "older"},
    ]
    proc = MagicMock(returncode=0, stdout=json.dumps(newest_first_rows), stderr="")
    with patch.object(lo.subprocess, "run", return_value=proc):
        receipts = lo.fetch_gmail_sent_receipts("Subj")
    assert receipts["a@example.com"]["message_id"] == "newer"
    assert receipts["a@example.com"]["timestamp"] == "2026-12-03T12:00:00Z"

    rows_200 = [
        {"to": f"p{i}@example.com", "subject": "Subj", "date": "Wed, 03 Dec 2026 12:00:00 +0000", "message_id": f"m{i}"}
        for i in range(200)
    ]
    proc200 = MagicMock(returncode=0, stdout=json.dumps(rows_200), stderr="")
    with patch.object(lo.subprocess, "run", return_value=proc200):
        with pytest.raises(RuntimeError, match="truncated"):
            lo.fetch_gmail_sent_receipts("Subj")

    prospects = [
        {"id": "P-1", "email": "sent@example.com", "source": "IIBEC", "state_or_country": "IL, US"},
        {"id": "P-2", "email": "queued@example.com", "source": "IIBEC", "state_or_country": "IL, US"},
        {"id": "P-3", "email": "bounce@example.com", "source": "IACT", "state_or_country": "TX, US"},
    ]
    leads = [
        {"id": "L1", "email": "sent@example.com", "status": 3, "timestamp_last_contact": "2026-12-03T10:00:00Z"},
        {"id": "L2", "email": "queued@example.com", "status": 1, "timestamp_created": "2026-12-03T09:00:00Z"},
        {"id": "L3", "email": "bounce@example.com", "status": -1, "timestamp_updated": "2026-12-03T11:00:00Z"},
    ]
    campaign = {"id": "camp-1", "name": "Test", "status": 1, "link_tracking": False}
    send_log_tmp = tmp_path / "send_log.json"
    summary_tmp = tmp_path / "summary.md"
    with patch.object(lo, "SEND_LOG_PATH", send_log_tmp), patch.object(lo, "SUMMARY_PATH", summary_tmp):
        out = lo.build_and_write_outputs(
            prospects=prospects,
            campaign=campaign,
            instantly_leads=leads,
            instantly_emails=[],
            gmail_receipts={},
            capacity_snapshot={"total_lead_limit": 1000, "current_lead_count": 3, "remaining_in_plan": 997},
        )
    assert out["total_covered"] == 3
    assert out["total_sent"] == 1
    assert out["sent_count"] == 1
    assert out["queued_count"] == 1
    assert out["bounced_count"] == 1
    assert out["total_active"] == 2
    assert out["total_dispatched"] == 3
    assert out["phone_calls_made"] == 0


def test_tramex_grid_large_roof_isotropic_and_accurate_spacing() -> None:
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0, y=1000),
        img_p2=Point2D(x=1000, y=0),
        cad_p1=Point2D(x=0, y=0),
        cad_p2=Point2D(x=1000, y=1000),
    )
    with pytest.raises(ValueError, match="requested_spacing_ft"):
        _generate_tramex_grid(
            [Point2D(x=0, y=0), Point2D(x=100, y=0), Point2D(x=100, y=100), Point2D(x=0, y=100)],
            [],
            tf,
            requested_spacing_ft=0.0,
        )

    for size, expected_sp in ((4000.0, 200.0), (5000.0, 300.0)):
        outline = [
            Point2D(x=0, y=0),
            Point2D(x=size, y=0),
            Point2D(x=size, y=size),
            Point2D(x=0, y=size),
        ]
        pts, chosen_sp = _generate_tramex_grid(outline, [], tf, requested_spacing_ft=10.0, max_points=400)
        assert 0 < len(pts) <= 400
        assert chosen_sp == expected_sp
        ux = sorted({p.cad_xy.x for p in pts})
        uy = sorted({p.cad_xy.y for p in pts})
        assert len(ux) == len(uy)
        assert round(ux[1] - ux[0], 2) == chosen_sp
        assert round(uy[1] - uy[0], 2) == chosen_sp


def test_ground_truth_resolutions_dict_duplicate_pin_id_rejected(tmp_path: Path) -> None:
    dup_res = tmp_path / "dup_res.json"
    dup_res.write_text(
        json.dumps({"resolutions": {"CC-01": "Wet", " CC-01 ": "Dry"}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate"):
        parse_ground_truth(dup_res)


def test_ingest_handheld_duplicate_zone_id_and_collinear_polygon_rejected(tmp_path: Path) -> None:
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0, y=100),
        img_p2=Point2D(x=200, y=0),
        cad_p1=Point2D(x=0, y=0),
        cad_p2=Point2D(x=200, y=100),
    )

    dup_suspect = tmp_path / "dup_suspect.json"
    dup_suspect.write_text(
        json.dumps({
            "suspect_pins": [
                {"zone_id": "S-01", "u": 40, "v": 40, "approx_sqft": 500},
                {"zone_id": " S-01 ", "u": 80, "v": 60, "approx_sqft": 800},
            ]
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate zone_id"):
        ingest_handheld(FIXTURES / "sample_base_plan.png", dup_suspect, tf, tmp_path / "out_ds")

    dup_cross = tmp_path / "dup_cross.json"
    dup_cross.write_text(
        json.dumps({
            "suspect_pins": [{"zone_id": "Z-01", "u": 40, "v": 40}],
            "dry_control_pins": [{"zone_id": "Z-01", "u": 120, "v": 60}],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate zone_id"):
        ingest_handheld(FIXTURES / "sample_base_plan.png", dup_cross, tf, tmp_path / "out_dc")

    collinear_poly = tmp_path / "collinear_poly.json"
    collinear_poly.write_text(
        json.dumps({
            "suspect_pins": [
                {"zone_id": "S-01", "u": 50, "v": 10, "polygon_img": [[10, 10], [50, 10], [90, 10]]}
            ]
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="non-positive area"):
        ingest_handheld(FIXTURES / "sample_base_plan.png", collinear_poly, tf, tmp_path / "out_cp")
