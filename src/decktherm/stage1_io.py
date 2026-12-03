"""Atomic Stage-1 I/O, field-plan serialization, and zero-wet-claim validation helpers."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import ezdxf
from docx import Document

from decktherm.models import (
    STAGE1_ANOMALY_LABEL,
    ComplianceError,
    Stage1Manifest,
    contains_wet_claim,
)


def write_field_plan_files(
    manifest: Stage1Manifest, json_path: Path, csv_path: Path
) -> None:
    """Write Stage-1 GPS Field Verification Plan JSON and CSV files."""
    rows: list[dict[str, Any]] = []
    for p in manifest.core_cut_pins:
        rows.append(
            {
                "pin_id": p.pin_id,
                "pin_type": "CORE_CUT" if p.zone_type == "suspect" else "DRY_CONTROL",
                "zone_id": p.zone_id,
                "label": STAGE1_ANOMALY_LABEL if p.zone_type == "suspect" else "Dry Control Baseline",
                "cad_x": round(p.cad_xy.x, 2),
                "cad_y": round(p.cad_xy.y, 2),
                "lat": p.geo.lat if p.geo else "",
                "lon": p.geo.lon if p.geo else "",
                "expected_status": "Pending Field Verification" if p.zone_type == "suspect" else "Baseline Dry Reference",
                "field_classification": "",
                "tramex_reading_pct": "",
                "notes": "",
            }
        )
    for tp in manifest.tramex_grid_points:
        rows.append(
            {
                "pin_id": tp.point_id,
                "pin_type": "TRAMEX_GRID",
                "zone_id": tp.zone_id or "",
                "label": STAGE1_ANOMALY_LABEL if tp.zone_id else "Tramex Grid Point",
                "cad_x": round(tp.cad_xy.x, 2),
                "cad_y": round(tp.cad_xy.y, 2),
                "lat": tp.geo.lat if tp.geo else "",
                "lon": tp.geo.lon if tp.geo else "",
                "expected_status": "Pending Field Verification",
                "field_classification": "",
                "tramex_reading_pct": "",
                "notes": "",
            }
        )

    json_path.write_text(
        json.dumps({"stage": manifest.stage, "points": rows}, indent=2),
        encoding="utf-8",
    )
    fieldnames = [
        "pin_id", "pin_type", "zone_id", "label", "cad_x", "cad_y",
        "lat", "lon", "expected_status", "field_classification", "tramex_reading_pct", "notes",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def assert_no_stage1_wet_claim(
    manifest_path: Path,
    plan_json_path: Path,
    plan_csv_path: Path,
    dxf_path: Path,
    docx_path: Path,
) -> None:
    """Enforce zero 'Wet Insulation' claims and zero IR_VERIFIED_WET layer in Stage-1 outputs."""
    for text_file in (manifest_path, plan_json_path, plan_csv_path):
        txt = text_file.read_text(encoding="utf-8")
        if contains_wet_claim(txt):
            raise ComplianceError(
                f"Stage-1 artifact {text_file.name} contains prohibited wet insulation claim."
            )

    dxf_doc = ezdxf.readfile(str(dxf_path))
    if "IR_VERIFIED_WET" in dxf_doc.layers:
        raise ComplianceError("Stage-1 DXF must NOT contain layer IR_VERIFIED_WET.")
    for layer in dxf_doc.layers:
        if contains_wet_claim(layer.dxf.name):
            raise ComplianceError(f"Stage-1 DXF layer name prohibited: {layer.dxf.name!r}")
    for ent in dxf_doc.modelspace():
        if ent.dxftype() in ("TEXT", "MTEXT"):
            content = ent.dxf.text if ent.dxftype() == "TEXT" else ent.text
            if contains_wet_claim(content):
                raise ComplianceError(f"Stage-1 DXF text entity prohibited: {content!r}")

    word_doc = Document(str(docx_path))
    for p in word_doc.paragraphs:
        if contains_wet_claim(p.text):
            raise ComplianceError(f"Stage-1 DOCX paragraph prohibited: {p.text!r}")
    for tbl in word_doc.tables:
        for row in tbl.rows:
            for cell in row.cells:
                if contains_wet_claim(cell.text):
                    raise ComplianceError(f"Stage-1 DOCX table cell prohibited: {cell.text!r}")


def promote_staged_files(tmp_dir: Path, out_dir: Path) -> None:
    """Atomically promote validated Stage-1 artifacts from tmp_dir into out_dir."""
    for item in sorted(tmp_dir.iterdir()):
        if item.is_file():
            item.replace(out_dir / item.name)
