"""Editable corporate Word (.DOCX) Appendix B generator for Stage 1 and Stage 2."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Sequence

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

from decktherm.models import (
    ComplianceError,
    Stage1Manifest,
    Stage2Manifest,
    WeatherSummary,
    contains_wet_claim,
)

SLATE_DARK = RGBColor(15, 23, 42)
SLATE_MUTED = RGBColor(71, 85, 105)
AMBER_DARK = RGBColor(146, 64, 14)


def _set_cell_bg(cell: Any, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _set_cell_margins(cell: Any, top: int = 80, bottom: int = 80, left: int = 120, right: int = 120) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    tc_mar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tc_mar.append(node)
    tc_pr.append(tc_mar)


def _style_table(doc: Document, headers: Sequence[str], rows: Sequence[Sequence[str]], col_widths: Sequence[float] | None = None) -> None:
    table = doc.add_table(rows=len(rows) + 1, cols=len(headers))
    table.style = "Table Grid"
    for c_idx, hdr in enumerate(headers):
        cell = table.rows[0].cells[c_idx]
        cell.text = hdr
        _set_cell_bg(cell, "0F172A")
        _set_cell_margins(cell)
        for p in cell.paragraphs:
            for r in p.runs:
                r.bold = True
                r.font.size = Pt(9)
                r.font.name = "Calibri"
                r.font.color.rgb = RGBColor(248, 250, 252)
        if col_widths and c_idx < len(col_widths):
            cell.width = Inches(col_widths[c_idx])

    for r_idx, row_vals in enumerate(rows, start=1):
        bg = "F8FAFC" if r_idx % 2 == 0 else "FFFFFF"
        for c_idx, val in enumerate(row_vals):
            cell = table.rows[r_idx].cells[c_idx]
            cell.text = str(val)
            _set_cell_bg(cell, bg)
            _set_cell_margins(cell)
            for p in cell.paragraphs:
                for r in p.runs:
                    r.font.size = Pt(9)
                    r.font.name = "Calibri"
                    r.font.color.rgb = SLATE_DARK
            if col_widths and c_idx < len(col_widths):
                cell.width = Inches(col_widths[c_idx])


def _add_heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(12)
    run.font.name = "Calibri"
    run.font.color.rgb = SLATE_DARK


def _add_weather_tables(doc: Document, weather: WeatherSummary) -> None:
    _add_heading(doc, f"Environmental Conditions — {weather.source_label}")
    checks = weather.astm_checks or {}
    solar = checks.get("solar_load", {})
    win = checks.get("post_sunset_window", {})
    precip = checks.get("precip_24h", {})
    wind = checks.get("wind_15mph", {})
    dew = checks.get("dew_point_spread", {})
    dist_str = (
        f"{weather.distance_m / 1609.344:.1f} mi ({weather.distance_m:.0f} m)"
        if weather.distance_m is not None
        else "N/A"
    )

    station_rows = [
        ["Station Identifier & Name", f"{weather.station_id} — {weather.station_name}", weather.fetch_status],
        ["Distance From Roof Site", dist_str, "Reference Only"],
        ["Survey Date / Sunset (Local)", f"{weather.survey_date} / {weather.sunset_local or 'N/A'}", win.get("status", "N/A")],
        ["Daytime Solar Load (CLR/FEW/SCT)", f"{solar.get('clear_or_sct_pct', 'N/A')}%", solar.get("status", "N/A")],
        ["24h Prior Precipitation", f"{precip.get('total_in', 'N/A')} in (Trace={precip.get('trace_observed', False)})", precip.get("status", "N/A")],
        ["Survey-Window Wind / Gust", f"{wind.get('max_wind_mph', 'N/A')} / {wind.get('max_gust_mph', 'N/A')} mph", wind.get("status", "N/A")],
        ["Min Temp / Dew-Point Spread", f"{dew.get('min_spread_f', 'N/A')} °F", dew.get("status", "N/A")],
    ]
    _style_table(doc, ["Nearest Station Reference Metric", "Observed Value", "ASTM C1153 Status"], station_rows, [2.6, 2.7, 1.2])

    _add_heading(doc, "On-Roof Field Measurements (Editable Corporate Appendix B Fields)")
    on_roof = weather.on_roof_editable_fields or {}
    editable_rows = [
        ["On-Roof Ambient Temperature (°F)", str(on_roof.get("ambient_temp_f") if on_roof.get("ambient_temp_f") is not None else "[Enter On-Roof Temp °F]")],
        ["On-Roof Dew Point (°F)", str(on_roof.get("dew_point_f") if on_roof.get("dew_point_f") is not None else "[Enter Dew Point °F]")],
        ["On-Roof Anemometer Wind (mph)", str(on_roof.get("wind_speed_mph") if on_roof.get("wind_speed_mph") is not None else "[Enter Wind Speed mph]")],
        ["Membrane Surface Dryness", str(on_roof.get("surface_dryness") or "[Confirm Dry / Free of Standing Water]")],
        ["Field Technician Weather Notes", str(on_roof.get("notes") or "[Enter Field Observations]")],
    ]
    _style_table(doc, ["Editable On-Roof Parameter", "Field Entry"], editable_rows, [2.8, 3.7])


def _add_astm_scope_narrative(doc: Document, is_stage1: bool = False) -> None:
    _add_heading(doc, "ASTM C1153 Scope, Methodology & Limitations")
    if is_stage1:
        text = (
            "This Stage-1 field verification plan follows ASTM C1153 infrared roof imaging procedures. "
            "Thermography identifies surface temperature anomalies attributable to differential heat "
            "capacity and thermal conductivity; physical verification via core cuts or capacitance "
            "impedance meters (e.g., Tramex) is mandatory before confirming subsurface moisture or "
            "ruling out ponding water, thermal bridging, ballast variation, or HVAC exhaust plumes. "
            "Infrared thermography maps thermal anomaly boundaries and does not pinpoint membrane leak entry points."
        )
    else:
        text = (
            "This survey follows ASTM C1153 Standard Practice for Location of Wet Insulation in Roofing Systems "
            "Using Infrared Imaging. Thermography identifies surface thermal anomalies attributable to differential "
            "heat capacity and thermal conductivity; physical verification via core cuts, nuclear/capacitance impedance "
            "meters (e.g., Tramex), or moisture probes is mandatory to distinguish entrapped moisture from ponding water, "
            "thermal bridging, ballast variation, or HVAC exhaust plumes. Infrared thermography maps moisture anomaly "
            "boundaries and does not pinpoint membrane leak entry points."
        )
    p = doc.add_paragraph(text)
    for r in p.runs:
        r.font.size = Pt(9.5)
        r.font.name = "Calibri"
        r.font.color.rgb = SLATE_MUTED


def _verify_docx_no_wet_claim(doc_path: Path) -> None:
    doc = Document(str(doc_path))
    texts: list[str] = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        for row in t.rows:
            for cell in row.cells:
                texts.append(cell.text)
    for sec in doc.sections:
        for p in sec.header.paragraphs:
            texts.append(p.text)
        for p in sec.footer.paragraphs:
            texts.append(p.text)
    for txt in texts:
        if contains_wet_claim(txt):
            raise ComplianceError(f"Stage-1 DOCX violated zero-wet-claim rule: {txt!r}")


def export_stage1_docx(
    manifest: Stage1Manifest, diagram_path: Path | None, out_path: Path
) -> Path:
    """Export Stage-1 editable Word Appendix B (zero 'Wet Insulation' claims)."""
    doc = Document()
    title_p = doc.add_paragraph()
    tr = title_p.add_run("APPENDIX B — STAGE 1: UNVERIFIED SUSPECT THERMAL ANOMALIES")
    tr.bold = True
    tr.font.size = Pt(15)
    tr.font.name = "Calibri"
    tr.font.color.rgb = SLATE_DARK

    warn_p = doc.add_paragraph()
    wr = warn_p.add_run(
        "PRE-GROUND-TRUTH FIELD VERIFICATION REQUIRED: Thermal anomalies below are strictly "
        "Unverified Suspect Thermal Anomalies. Moisture presence is NOT confirmed until physical "
        "core cuts or Tramex impedance readings are recorded in Stage 2."
    )
    wr.bold = True
    wr.font.size = Pt(10)
    wr.font.color.rgb = AMBER_DARK

    suspect_sqft = round(sum(z.area_sqft for z in manifest.suspect_zones), 2)
    summary_rows = [
        ["Ingestion Mode", manifest.mode],
        ["Total Roof Area (sq ft)", f"{manifest.total_roof_sqft:,.1f}"],
        ["Unverified Suspect Anomaly Area (sq ft)", f"{suspect_sqft:,.1f} ({len(manifest.suspect_zones)} zones)"],
        ["Core-Cut / Dry-Control Pins", f"{len(manifest.core_cut_pins)} pins ({len(manifest.dry_control_zones)} dry control zones)"],
        ["Tramex Impedance Grid", f"{len(manifest.tramex_grid_points)} points @ {manifest.grid_spacing_ft:.0f} ft spacing"],
        ["2-Pt Rubber-Sheet Scale / Rotation", f"scale={manifest.rubber_sheet_transform.scale:.4f}, rot={manifest.rubber_sheet_transform.rotation_deg:.2f}°"],
    ]
    _style_table(doc, ["Stage-1 Project Parameter", "Value"], summary_rows, [2.8, 3.7])

    _add_weather_tables(doc, manifest.weather)

    _add_heading(doc, "GPS & CAD Field Verification Plan (Unverified Suspect Zones)")
    pin_rows = [
        [
            p.pin_id,
            p.zone_id,
            "Unverified Suspect" if p.zone_type == "suspect" else "Dry Control",
            f"({p.cad_xy.x:.1f}, {p.cad_xy.y:.1f})",
            f"{p.geo.lat:.5f}, {p.geo.lon:.5f}" if p.geo else "CAD Local",
            "",
            "",
        ]
        for p in manifest.core_cut_pins
    ]
    _style_table(
        doc,
        ["Pin ID", "Zone", "Stage-1 Label", "CAD (X, Y)", "GPS (Lat, Lon)", "Field Verdict", "Tramex %"],
        pin_rows,
        [0.7, 0.7, 1.3, 1.1, 1.2, 0.8, 0.7],
    )

    if diagram_path and diagram_path.exists():
        _add_heading(doc, "Scaled CAD-Aligned Stage-1 Field Plan Diagram")
        doc.add_picture(str(diagram_path), width=Inches(6.5))

    _add_astm_scope_narrative(doc, is_stage1=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    _verify_docx_no_wet_claim(out_path)
    return out_path


def export_stage2_docx(
    manifest: Stage2Manifest, diagram_path: Path | None, out_path: Path
) -> Path:
    """Export Stage-2 corporate editable Appendix B with verified moisture metrics."""
    doc = Document()
    title_p = doc.add_paragraph()
    tr = title_p.add_run("APPENDIX B — ASTM C1153 VERIFIED MOISTURE SURVEY REPORT")
    tr.bold = True
    tr.font.size = Pt(15)
    tr.font.name = "Calibri"
    tr.font.color.rgb = SLATE_DARK

    t_val = manifest.ibc_threshold_pct
    if abs(t_val - round(t_val, 1)) < 1e-9:
        thresh_label = f"{t_val:.1f}%"
    elif abs(t_val - round(t_val, 2)) < 1e-9:
        thresh_label = f"{t_val:.2f}%"
    else:
        thresh_label = f"{t_val:.4f}".rstrip("0").rstrip(".") + "%"

    ibc_rows = [
        ["Total Roof Area (sq ft)", f"{manifest.total_roof_sqft:,.1f}"],
        ["Verified Wet Area (sq ft)", f"{manifest.verified_wet_sqft:,.1f}"],
        ["Verified Wet Percentage of Roof", f"{manifest.verified_wet_pct:.2f}%"],
        ["Configured IBC Recover Threshold", thresh_label],
        ["Exceeds IBC Recover Threshold?", "YES — EXCEEDS" if manifest.exceeds_ibc_threshold else "NO — WITHIN THRESHOLD"],
        ["Dry / False-Positive Cleared Area (sq ft)", f"{manifest.dry_sqft + manifest.false_positive_sqft_total:,.1f}"],
        ["Unresolved Suspect Area (sq ft)", f"{manifest.unresolved_suspect_sqft:,.1f}"],
        ["Engineering Recommendation", manifest.recommendation],
    ]
    _style_table(doc, ["Verified Moisture & IBC Metric", "Result"], ibc_rows, [3.0, 3.5])

    _add_weather_tables(doc, manifest.weather)

    _add_heading(doc, "Ground-Truth Core-Cut & Impedance Resolution Log")
    res_rows = [
        [
            r.pin_id,
            r.zone_id or "-",
            r.status,
            r.source,
            f"{r.moisture_reading:.1f}%" if r.moisture_reading is not None else "-",
            r.notes or "-",
        ]
        for r in manifest.pin_resolutions
    ]
    if not res_rows:
        res_rows = [["-", "-", "No pins resolved", "-", "-", "-"]]
    _style_table(
        doc,
        ["Pin ID", "Zone", "Verified Classification", "Source", "Reading", "Field Notes"],
        res_rows,
        [0.7, 0.7, 1.8, 1.0, 0.7, 1.6],
    )

    _add_heading(doc, "False Positive & Dry Breakdown Summary")
    fp_rows = [[k, f"{v:,.1f} sq ft"] for k, v in manifest.false_positive_breakdown_sqft.items()]
    fp_rows.append(["Confirmed Dry", f"{manifest.dry_sqft:,.1f} sq ft"])
    fp_rows.append(["Unresolved (Excluded from Wet)", f"{manifest.unresolved_suspect_sqft:,.1f} sq ft"])
    _style_table(doc, ["Category", "Area (sq ft)"], fp_rows, [3.5, 3.0])

    if diagram_path and diagram_path.exists():
        _add_heading(doc, "Scaled CAD-Aligned Verified Moisture Diagram")
        doc.add_picture(str(diagram_path), width=Inches(6.5))

    _add_astm_scope_narrative(doc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path
