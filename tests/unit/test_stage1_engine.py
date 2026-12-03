"""Unit tests for Stage-1 Pre-Ground-Truth Engine & zero-wet-claim compliance."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import ezdxf
import pytest

from decktherm.models import STAGE1_ANOMALY_LABEL, ComplianceError, Point2D, contains_wet_claim
from decktherm.stage1_engine import assert_no_stage1_wet_claim, run_stage1

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_stage1_geotiff_outputs_and_zero_wet_claim(tmp_path: Path) -> None:
    m = run_stage1(
        mode="geotiff",
        input_tif=FIXTURES / "sample_roof_kelvin100.tif",
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
        img_p1=Point2D(x=0.0, y=300.0),
        img_p2=Point2D(x=400.0, y=0.0),
        out_dir=tmp_path,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    assert m.stage == "STAGE_1_PRE_VERIFICATION"
    assert m.anomaly_label == STAGE1_ANOMALY_LABEL
    assert m.weather.source_label == "Nearest Station Reference"
    assert len(m.core_cut_pins) >= 4
    assert 1 <= len(m.tramex_grid_points) <= 400

    # Verify all generated Stage-1 files exist and contain zero "Wet Insulation"
    for fname in (
        "stage1_manifest.json",
        "stage1_field_plan.json",
        "stage1_field_plan.csv",
        "stage1_field_plan.dxf",
        "stage1_appendix_b.docx",
    ):
        assert (tmp_path / fname).exists()

    assert not contains_wet_claim((tmp_path / "stage1_manifest.json").read_text(encoding="utf-8"))
    with (tmp_path / "stage1_field_plan.csv").open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert any(r["pin_type"] == "CORE_CUT" and r["field_classification"] == "" for r in rows)

    dxf = ezdxf.readfile(str(tmp_path / "stage1_field_plan.dxf"))
    assert "IR_VERIFIED_WET" not in dxf.layers
    assert {"ROOF_OUTLINE", "IR_SUSPECT", "CORE_CUT_PINS", "DRY_CONTROL"}.issubset(
        {layer.dxf.name for layer in dxf.layers}
    )


def test_assert_no_stage1_wet_claim_catches_tampering(tmp_path: Path) -> None:
    run_stage1(
        mode="b-lite",
        base_plan=FIXTURES / "sample_base_plan.pdf",
        pins_json=FIXTURES / "sample_pins_blite.json",
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=280.0, y=200.0),
        img_p1=Point2D(x=50.0, y=550.0),
        img_p2=Point2D(x=750.0, y=50.0),
        out_dir=tmp_path,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    # Tamper CSV to inject forbidden phrase -> guard must raise ComplianceError
    csv_path = tmp_path / "stage1_field_plan.csv"
    csv_path.write_text(csv_path.read_text(encoding="utf-8") + "\nX,CORE_CUT,S-01,Wet Insulation\n", encoding="utf-8")
    with pytest.raises(ComplianceError):
        assert_no_stage1_wet_claim(
            manifest_path=tmp_path / "stage1_manifest.json",
            plan_json_path=tmp_path / "stage1_field_plan.json",
            plan_csv_path=csv_path,
            dxf_path=tmp_path / "stage1_field_plan.dxf",
            docx_path=tmp_path / "stage1_appendix_b.docx",
        )


def test_large_concave_c_shape_receives_five_interior_pins() -> None:
    from decktherm.models import SuspectZone
    from decktherm.rubber_sheet import fit_similarity_transform, point_in_polygon
    from decktherm.stage1_engine import _generate_core_cut_pins

    # 200x200 ft C-shape with 50 ft arms and 100x100 hollow interior (30,000 sq ft)
    c_poly = [
        Point2D(x=0.0, y=0.0),
        Point2D(x=200.0, y=0.0),
        Point2D(x=200.0, y=50.0),
        Point2D(x=50.0, y=50.0),
        Point2D(x=50.0, y=150.0),
        Point2D(x=200.0, y=150.0),
        Point2D(x=200.0, y=200.0),
        Point2D(x=0.0, y=200.0),
    ]
    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=200.0),
        img_p2=Point2D(x=200.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=200.0),
    )
    zone = SuspectZone(
        zone_id="S-01",
        polygon_img=c_poly,
        polygon_cad=c_poly,
        centroid_img=Point2D(x=25.0, y=100.0),
        centroid_cad=Point2D(x=25.0, y=100.0),
        peak_img=Point2D(x=25.0, y=100.0),
        peak_cad=Point2D(x=25.0, y=100.0),
        area_sqft=30000.0,
        source_mode="geotiff",
    )
    pins = _generate_core_cut_pins([zone], [], tf)
    suspect_pins = [p for p in pins if p.zone_type == "suspect"]
    assert len(suspect_pins) == 5
    for p in suspect_pins:
        assert point_in_polygon(p.cad_xy, c_poly) is True
