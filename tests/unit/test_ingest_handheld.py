"""Unit tests for Path (b-lite) roof PDF/PNG + pinned IR/RGB photo ingestion."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from decktherm.ingest_handheld import ingest_handheld
from decktherm.models import STAGE1_ANOMALY_LABEL, ComplianceError, Point2D
from decktherm.rubber_sheet import fit_similarity_transform

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _blite_tf() -> object:
    return fit_similarity_transform(
        img_p1=Point2D(x=50.0, y=550.0),
        img_p2=Point2D(x=750.0, y=50.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=280.0, y=200.0),
    )


def test_ingest_blite_pdf_and_pinned_photos(tmp_path: Path) -> None:
    res = ingest_handheld(
        base_plan_path=FIXTURES / "sample_base_plan.pdf",
        pins_json_path=FIXTURES / "sample_pins_blite.json",
        tf=_blite_tf(),
        out_dir=tmp_path,
    )
    assert res.rendered_base_plan_path.exists()
    assert res.width_px > 0 and res.height_px > 0
    assert res.total_roof_sqft == 56000.0
    assert len(res.suspect_zones) == 2
    assert res.suspect_zones[0].label == STAGE1_ANOMALY_LABEL
    assert len(res.suspect_zones[0].photo_refs) == 2
    # S-02 omitted polygon_img -> synthesized octagon with 8 vertices
    assert len(res.suspect_zones[1].polygon_img) == 8
    assert len(res.dry_control_zones) == 2


def test_ingest_blite_png_base_plan(tmp_path: Path) -> None:
    res = ingest_handheld(
        base_plan_path=FIXTURES / "sample_base_plan.png",
        pins_json_path=FIXTURES / "sample_pins_blite.json",
        tf=_blite_tf(),
        out_dir=tmp_path,
    )
    assert res.width_px == 800 and res.height_px == 600
    assert len(res.suspect_zones) == 2


def test_ingest_blite_missing_photo_and_wet_claim_rejected(tmp_path: Path) -> None:
    bad_pins = tmp_path / "bad_pins.json"
    bad_pins.write_text(
        json.dumps(
            {
                "suspect_pins": [
                    {
                        "zone_id": "S-01",
                        "u": 200,
                        "v": 200,
                        "notes": "Confirmed wet insulation prior to core cut",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ComplianceError):
        ingest_handheld(FIXTURES / "sample_base_plan.png", bad_pins, _blite_tf(), tmp_path)

    missing_photo_pins = tmp_path / "missing_photo.json"
    missing_photo_pins.write_text(
        json.dumps(
            {
                "suspect_pins": [
                    {
                        "zone_id": "S-01",
                        "u": 200,
                        "v": 200,
                        "ir_image_path": "nonexistent_flir.png",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError):
        ingest_handheld(FIXTURES / "sample_base_plan.png", missing_photo_pins, _blite_tf(), tmp_path)


def test_ingest_blite_small_pdf_500x400_keeps_1_to_1_pt_scale(tmp_path: Path) -> None:
    from reportlab.pdfgen import canvas

    small_pdf = tmp_path / "small_500x400.pdf"
    c = canvas.Canvas(str(small_pdf), pagesize=(500, 400))
    c.rect(0, 0, 500, 400)
    c.save()

    pins_file = tmp_path / "pins_small.json"
    pins_file.write_text(
        json.dumps(
            {
                "suspect_pins": [
                    {
                        "zone_id": "S-01",
                        "u": 250.0,
                        "v": 200.0,
                        "approx_sqft": 400.0,
                        "notes": "Center anomaly",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    tf = fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=400.0),
        img_p2=Point2D(x=500.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=100.0, y=80.0),
    )
    res = ingest_handheld(
        base_plan_path=small_pdf,
        pins_json_path=pins_file,
        tf=tf,
        out_dir=tmp_path / "out",
    )
    assert res.width_px == 500
    assert res.height_px == 400
    assert res.total_roof_sqft == 8000.0
    assert abs(res.suspect_zones[0].centroid_cad.x - 50.0) < 1e-6
    assert abs(res.suspect_zones[0].centroid_cad.y - 40.0) < 1e-6
