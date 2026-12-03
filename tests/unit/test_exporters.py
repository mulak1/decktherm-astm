"""Unit tests verifying DXF, DOCX, and ReportLab PDF deliverables."""

from __future__ import annotations

from pathlib import Path

import ezdxf
from docx import Document
from pypdf import PdfReader

from decktherm.models import Point2D
from decktherm.stage1_engine import run_stage1
from decktherm.stage2_engine import run_stage2

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_dxf_docx_pdf_deliverables_structure(tmp_path: Path) -> None:
    s1_dir = tmp_path / "s1"
    s2_dir = tmp_path / "s2"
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
    run_stage2(
        stage1_manifest_path=s1_dir / "stage1_manifest.json",
        ground_truth_path=FIXTURES / "tramex_export.csv",
        out_dir=s2_dir,
        ibc_threshold_pct=25.0,
    )

    # Verify Stage-2 DXF layers and entities
    dxf_path = s2_dir / "deliverable_aligned.dxf"
    doc = ezdxf.readfile(str(dxf_path))
    assert doc.header["$INSUNITS"] == ezdxf.units.FT
    layer_names = {layer.dxf.name for layer in doc.layers}
    assert {"ROOF_OUTLINE", "IR_SUSPECT", "IR_VERIFIED_WET", "CORE_CUT_PINS", "DRY_CONTROL"}.issubset(
        layer_names
    )
    wet_entities = [e for e in doc.modelspace() if e.dxf.layer == "IR_VERIFIED_WET"]
    assert len(wet_entities) >= 1

    # Verify Stage-2 DOCX tables, Nearest Station Reference, and embedded diagram
    docx_path = s2_dir / "deliverable_appendix_b.docx"
    wdoc = Document(str(docx_path))
    full_text = "\n".join(p.text for p in wdoc.paragraphs)
    for tbl in wdoc.tables:
        for row in tbl.rows:
            full_text += "\n" + " ".join(c.text for c in row.cells)
    assert "Nearest Station Reference" in full_text
    assert "False Positive (Ponding)" in full_text
    assert len(wdoc.inline_shapes) >= 1

    # Verify Stage-2 PDF bytes, pages, and key text
    pdf_path = s2_dir / "deliverable_client_report.pdf"
    assert pdf_path.read_bytes().startswith(b"%PDF-")
    reader = PdfReader(str(pdf_path))
    assert len(reader.pages) >= 1
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "ASTM C1153" in pdf_text
    assert "Nearest Station Reference" in pdf_text


def test_stage2_pdf_xml_escaping_and_zero_degree_on_roof_fields(tmp_path: Path) -> None:
    import json

    s1_dir = tmp_path / "s1"
    s2_dir = tmp_path / "s2"
    on_roof_path = tmp_path / "on_roof.json"
    on_roof_path.write_text(
        json.dumps(
            {
                "ambient_temp_f": 0.0,
                "dew_point_f": 0.0,
                "wind_speed_mph": 0.0,
                "surface_dryness": "Dry <0% ponding & clean>",
                "notes": "Checked <north & west> edge",
            }
        ),
        encoding="utf-8",
    )
    s1 = run_stage1(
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
        on_roof_json=on_roof_path,
    )
    # Inject unclosed XML angle bracket and ampersand in project_name
    s1_manifest_path = s1_dir / "stage1_manifest.json"
    s1_data = json.loads(s1_manifest_path.read_text(encoding="utf-8"))
    s1_data["project_meta"]["project_name"] = "Warehouse <North & West"
    s1_manifest_path.write_text(json.dumps(s1_data), encoding="utf-8")

    s2 = run_stage2(
        stage1_manifest_path=s1_manifest_path,
        ground_truth_path=FIXTURES / "tramex_export.csv",
        out_dir=s2_dir,
    )
    assert s2.weather.on_roof_editable_fields["ambient_temp_f"] == 0.0

    pdf_path = s2_dir / "deliverable_client_report.pdf"
    reader = PdfReader(str(pdf_path))
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Warehouse <North & West" in pdf_text
    assert "Ambient: 0.0" in pdf_text
    assert "DP: 0.0" in pdf_text


def test_stage1_diagram_legend_omits_verified_wet() -> None:
    from decktherm.diagram_render import _build_legend_items

    s1_legend = [lbl for _, lbl in _build_legend_items(is_stage1=True, verified_wet_zones=())]
    assert all("IR_VERIFIED_WET" not in lbl for lbl in s1_legend)
    assert any("IR_SUSPECT" in lbl for lbl in s1_legend)

    s2_empty_legend = [lbl for _, lbl in _build_legend_items(is_stage1=False, verified_wet_zones=())]
    assert all("IR_VERIFIED_WET" not in lbl for lbl in s2_empty_legend)
