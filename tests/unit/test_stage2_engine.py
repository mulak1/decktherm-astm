"""Unit tests for Stage-2 Ground-Truth Engine (3 formats, 6 classes, IBC threshold)."""

from __future__ import annotations

from pathlib import Path

import pytest

from decktherm.models import CANONICAL_CLASSIFICATIONS, Point2D
from decktherm.stage1_engine import run_stage1
from decktherm.stage2_engine import normalize_classification, run_stage2

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _prepare_stage1(tmp_path: Path) -> Path:
    s1_dir = tmp_path / "s1"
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
        out_dir=s1_dir,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    return s1_dir / "stage1_manifest.json"


def test_all_6_canonical_classifications_and_rejection() -> None:
    assert len(CANONICAL_CLASSIFICATIONS) == 6
    assert normalize_classification("wet") == "Wet"
    assert normalize_classification("DRY") == "Dry"
    assert normalize_classification("fp_ponding") == "False Positive (Ponding)"
    assert normalize_classification("thermal bridge") == "False Positive (Thermal Bridge)"
    assert normalize_classification("ballast") == "False Positive (Ballast)"
    assert normalize_classification("HVAC") == "False Positive (HVAC)"
    with pytest.raises(ValueError):
        normalize_classification("unknown_mystery_blob")


def test_stage2_tramex_csv_under_ibc_threshold(tmp_path: Path) -> None:
    s1_manifest = _prepare_stage1(tmp_path)
    s2 = run_stage2(
        stage1_manifest_path=s1_manifest,
        ground_truth_path=FIXTURES / "tramex_export.csv",
        out_dir=tmp_path / "s2_tramex",
        ibc_threshold_pct=25.0,
    )
    # Only S-01 (~18%) is Wet; S-02 (~12%) is False Positive (Ponding) -> excluded!
    assert 16.5 <= s2.verified_wet_pct <= 19.5
    assert s2.exceeds_ibc_threshold is False
    assert s2.recommendation == "LOCALIZED_TEAR_OFF_RECOVER_ELIGIBLE"
    assert s2.false_positive_breakdown_sqft["False Positive (Ponding)"] > 0


def test_stage2_batch_close_exceeds_ibc_threshold(tmp_path: Path) -> None:
    s1_manifest = _prepare_stage1(tmp_path)
    s2 = run_stage2(
        stage1_manifest_path=s1_manifest,
        ground_truth_path=FIXTURES / "batch_close.json",
        out_dir=tmp_path / "s2_batch",
        ibc_threshold_pct=25.0,
    )
    # S-01 (18%) + S-02 (12%) = 30% > 25%
    assert 28.0 <= s2.verified_wet_pct <= 32.0
    assert s2.exceeds_ibc_threshold is True
    assert s2.recommendation == "FULL_REPLACEMENT_RECOMMENDED"


def test_stage2_pwa_taps_and_partial_unresolved_exclusion(tmp_path: Path) -> None:
    s1_manifest = _prepare_stage1(tmp_path)
    s2_pwa = run_stage2(
        stage1_manifest_path=s1_manifest,
        ground_truth_path=FIXTURES / "pwa_taps.json",
        out_dir=tmp_path / "s2_pwa",
    )
    assert s2_pwa.false_positive_breakdown_sqft["False Positive (HVAC)"] > 0
    assert s2_pwa.exceeds_ibc_threshold is False

    s2_partial = run_stage2(
        stage1_manifest_path=s1_manifest,
        ground_truth_path=FIXTURES / "batch_close_partial.json",
        out_dir=tmp_path / "s2_partial",
    )
    assert s2_partial.unresolved_zone_ids == ["S-02"]
    assert s2_partial.unresolved_suspect_sqft > 0
    assert 16.5 <= s2_partial.verified_wet_pct <= 19.5
    assert s2_partial.exceeds_ibc_threshold is False


def test_stage2_zero_tramex_pct_and_mixed_pin_proportional_apportionment(tmp_path: Path) -> None:
    import json

    from decktherm.models import Stage1Manifest

    s1_manifest_path = _prepare_stage1(tmp_path)
    s1_data = json.loads(s1_manifest_path.read_text(encoding="utf-8"))
    # Set S-01 area to exact 400.0 sq ft so 1/3 fractions test exact conservation
    s1_data["suspect_zones"][0]["area_sqft"] = 400.0
    s1_manifest_path.write_text(json.dumps(s1_data), encoding="utf-8")

    # Dict-style batch_close with 0.0 tramex_pct and mixed 3-pin resolution on S-01
    gt_path = tmp_path / "mixed_zero.json"
    gt_path.write_text(
        json.dumps(
            {
                "resolutions": {
                    "P-01": {"zone_id": "S-01", "status": "Wet", "tramex_pct": 85.0},
                    "P-02": {"zone_id": "S-01", "status": "Dry", "tramex_pct": 0.0},
                    "P-03": {"zone_id": "S-01", "status": "False Positive (Ponding)", "tramex_pct": 12.0},
                }
            }
        ),
        encoding="utf-8",
    )

    s2 = run_stage2(
        stage1_manifest_path=s1_manifest_path,
        ground_truth_path=gt_path,
        out_dir=tmp_path / "s2_mixed",
    )
    readings = {r.pin_id: r.moisture_reading for r in s2.pin_resolutions}
    assert readings["P-02"] == 0.0
    assert s2.verified_wet_sqft == 133.33
    assert s2.dry_sqft > 0.0
    assert s2.false_positive_breakdown_sqft["False Positive (Ponding)"] > 0.0
    assert abs((s2.verified_wet_sqft + s2.dry_sqft + s2.false_positive_sqft_total) - 400.0) < 1e-6
