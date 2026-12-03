"""Branded ReportLab Stage-2 Client PDF exporter."""

from __future__ import annotations

from pathlib import Path
from typing import Sequence
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from decktherm.models import Stage2Manifest

NAVY = colors.HexColor("#0F172A")
SLATE = colors.HexColor("#334155")
LIGHT_BG = colors.HexColor("#F8FAFC")
BORDER = colors.HexColor("#CBD5E1")
RED_ACCENT = colors.HexColor("#B91C1C")
GREEN_ACCENT = colors.HexColor("#15803D")


def _draw_chrome(canvas: object, doc: object) -> None:
    canvas.saveState()
    w, h = letter
    canvas.setFillColor(NAVY)
    canvas.rect(0, h - 0.55 * inch, w, 0.55 * inch, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 11)
    canvas.drawString(0.55 * inch, h - 0.36 * inch, "DeckTherm ASTM  |  ASTM C1153 Verified Roof Moisture Survey")
    canvas.setFont("Helvetica", 8)
    canvas.drawRightString(w - 0.55 * inch, h - 0.36 * inch, f"Page {doc.page}")

    canvas.setStrokeColor(BORDER)
    canvas.line(0.55 * inch, 0.52 * inch, w - 0.55 * inch, 0.52 * inch)
    canvas.setFillColor(SLATE)
    canvas.setFont("Helvetica", 7.5)
    canvas.drawString(
        0.55 * inch,
        0.35 * inch,
        "Zero-AI-Training & 7-Day Auto-Purge Policy  |  2-Point CAD Rubber-Sheet Aligned",
    )
    canvas.restoreState()


def _styled_table(data: Sequence[Sequence[str]], col_widths: Sequence[float], header_bg: colors.Color = NAVY) -> Table:
    tbl = Table(data, colWidths=list(col_widths), repeatRows=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), header_bg),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return tbl


def export_stage2_pdf(
    manifest: Stage2Manifest, diagram_path: Path | None, out_path: Path
) -> Path:
    """Export branded ReportLab client PDF report for Stage-2 verified survey."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(
        str(out_path),
        pagesize=letter,
        leftMargin=0.55 * inch,
        rightMargin=0.55 * inch,
        topMargin=0.72 * inch,
        bottomMargin=0.68 * inch,
    )
    styles = getSampleStyleSheet()
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, textColor=NAVY, spaceBefore=10, spaceAfter=4)
    body = ParagraphStyle("Body", parent=styles["Normal"], fontName="Helvetica", fontSize=9, leading=12.5, textColor=SLATE)
    box_style = ParagraphStyle("Box", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=12, textColor=NAVY)

    story: list[object] = []
    project_name = manifest.project_meta.get("project_name") or "Commercial Flat-Roof Survey"
    story.append(Paragraph(f"<b>Client Deliverable Summary:</b> {escape(str(project_name))}", h2))

    t_val = manifest.ibc_threshold_pct
    if abs(t_val - round(t_val, 1)) < 1e-9:
        thresh_label = f"{t_val:.1f}%"
    elif abs(t_val - round(t_val, 2)) < 1e-9:
        thresh_label = f"{t_val:.2f}%"
    else:
        thresh_label = f"{t_val:.4f}".rstrip("0").rstrip(".") + "%"
    status_txt = (
        f"EXCEEDS {thresh_label} IBC THRESHOLD"
        if manifest.exceeds_ibc_threshold
        else f"WITHIN {thresh_label} IBC THRESHOLD"
    )
    kpi_rows = [
        ["Total Roof Area", "Verified Wet Area", "Verified Wet %", "IBC Recover Status"],
        [
            f"{manifest.total_roof_sqft:,.1f} sq ft",
            f"{manifest.verified_wet_sqft:,.1f} sq ft",
            f"{manifest.verified_wet_pct:.2f}%",
            status_txt,
        ],
    ]
    kpi_tbl = _styled_table(kpi_rows, [1.65 * inch, 1.65 * inch, 1.45 * inch, 2.65 * inch])
    status_color = RED_ACCENT if manifest.exceeds_ibc_threshold else GREEN_ACCENT
    kpi_tbl.setStyle(TableStyle([("TEXTCOLOR", (3, 1), (3, 1), status_color), ("FONTNAME", (3, 1), (3, 1), "Helvetica-Bold")]))
    story.append(kpi_tbl)
    story.append(Spacer(1, 8))

    scope_tbl = Table(
        [[Paragraph(
            "<b>ASTM C1153 Scope &amp; Limitations:</b> Infrared thermography identifies surface thermal anomalies; "
            "all verified wet boundaries reported here reflect physical core-cut or Tramex impedance confirmation. "
            "Survey maps entrapped roof insulation moisture and does not locate membrane leak entry points.",
            box_style,
        )]],
        colWidths=[7.4 * inch],
    )
    scope_tbl.setStyle(
        TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
            ("BOX", (0, 0), (-1, -1), 0.75, NAVY),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ])
    )
    story.append(scope_tbl)

    if diagram_path and diagram_path.exists():
        story.append(Paragraph("Scaled 2-Point CAD Aligned Moisture Map", h2))
        story.append(RLImage(str(diagram_path), width=7.3 * inch, height=4.95 * inch, kind="proportional"))

    story.append(Paragraph(f"Environmental Verification — {escape(str(manifest.weather.source_label))}", h2))
    w = manifest.weather
    checks = w.astm_checks or {}
    on_roof = w.on_roof_editable_fields or {}
    amb_val = on_roof.get("ambient_temp_f")
    dp_val = on_roof.get("dew_point_f")
    amb_str = str(amb_val) if (amb_val is not None and amb_val != "") else "-"
    dp_str = str(dp_val) if (dp_val is not None and dp_val != "") else "-"
    w_rows = [
        ["Parameter", w.source_label, "On-Roof Field Measurement"],
        ["Station / Location", f"{w.station_id} ({w.fetch_status})", "On-Site Roof Deck"],
        ["Solar Load / Sky Cover", f"{checks.get('solar_load', {}).get('status', 'N/A')}", "Verified on site"],
        ["24h Prior Precipitation", f"{checks.get('precip_24h', {}).get('total_in', 'N/A')} in ({checks.get('precip_24h', {}).get('status', 'N/A')})", str(on_roof.get("surface_dryness") or "Pending entry")],
        ["Wind Speed (<= 15 mph)", f"{checks.get('wind_15mph', {}).get('max_wind_mph', 'N/A')} mph ({checks.get('wind_15mph', {}).get('status', 'N/A')})", str(on_roof.get("wind_speed_mph") if on_roof.get("wind_speed_mph") is not None else "Pending entry")],
        ["Ambient / Dew Spread", f"{checks.get('dew_point_spread', {}).get('min_spread_f', 'N/A')} °F ({checks.get('dew_point_spread', {}).get('status', 'N/A')})", f"Ambient: {amb_str} °F / DP: {dp_str} °F"],
    ]
    story.append(_styled_table(w_rows, [2.0 * inch, 3.0 * inch, 2.4 * inch]))

    story.append(Paragraph("Ground-Truth Pin Resolutions &amp; False Positive Breakdown", h2))
    p_rows = [["Pin ID", "Zone", "Verified Classification", "Source", "Reading", "Notes"]]
    for r in manifest.pin_resolutions:
        p_rows.append([
            r.pin_id,
            r.zone_id or "-",
            r.status,
            r.source,
            f"{r.moisture_reading:.1f}%" if r.moisture_reading is not None else "-",
            (r.notes or "-")[:45],
        ])
    if len(p_rows) == 1:
        p_rows.append(["-", "-", "No pins resolved", "-", "-", "-"])
    story.append(_styled_table(p_rows, [0.7 * inch, 0.7 * inch, 1.9 * inch, 1.05 * inch, 0.7 * inch, 2.35 * inch]))

    story.append(Spacer(1, 8))
    fp_summary = ", ".join(f"{escape(str(k))}: {v:,.1f} sq ft" for k, v in manifest.false_positive_breakdown_sqft.items())
    story.append(Paragraph(
        f"<b>Non-Wet Exclusions:</b> Dry: {manifest.dry_sqft:,.1f} sq ft | Unresolved: {manifest.unresolved_suspect_sqft:,.1f} sq ft | {fp_summary}",
        body,
    ))

    doc.build(story, onFirstPage=_draw_chrome, onLaterPages=_draw_chrome)
    return out_path
