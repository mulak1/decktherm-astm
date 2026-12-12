"""Deterministic builder for DeckTherm's downloadable ASTM C1153 Sample Deliverable .ZIP Pack."""

from __future__ import annotations

from pathlib import Path
import zipfile

from docx import Document
from docx.shared import Inches, Pt, RGBColor
import ezdxf
from ezdxf import units

from decktherm.docx_export import _add_heading, _style_table

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = REPO_ROOT / "web" / "samples"
ZIP_PATH = OUT_DIR / "decktherm-astm-c1153-sample-pack.zip"
DXF_NAME = "sample-roof-anomalies-astm-c1153.dxf"
TXT_NAME = "sample-appendix-b-compliance-summary.txt"
DOCX_NAME = "sample-appendix-b-compliance-summary.docx"

ROOF_PERIMETER_FT = [
    (0.0, 0.0),
    (270.0, 0.0),
    (270.0, 60.0),
    (300.0, 60.0),
    (300.0, 220.0),
    (0.0, 220.0),
]

WET_ZONES = [
    {
        "id": "W-01",
        "name": "West Loading Apron",
        "sqft": 6420,
        "delta_t_f": "+8.4 F",
        "poly": [(22.0, 128.0), (129.0, 128.0), (129.0, 188.0), (22.0, 188.0)],
        "core": "C-01 / C-02 (Tramex 94 / 89; 48% gravimetric moisture in 2-layer polyiso)",
    },
    {
        "id": "W-02",
        "name": "Center Drain Valley",
        "sqft": 2740,
        "delta_t_f": "+6.9 F",
        "poly": [(148.0, 112.0), (206.0, 112.0), (206.0, 159.0), (148.0, 159.0)],
        "core": "C-03 (Tramex 86; saturated polyiso board around primary drain sump)",
    },
    {
        "id": "W-03",
        "name": "North Scupper Seam Pocket",
        "sqft": 480,
        "delta_t_f": "+5.2 F",
        "poly": [(112.0, 198.0), (136.0, 198.0), (136.0, 218.0), (112.0, 218.0)],
        "core": "C-04B (Tramex 82; localized lap-seam moisture intrusion at scupper throat)",
    },
]

FALSE_POSITIVE_AND_DRY_PINS = [
    ("C-01", 54.0, 158.0, "VERIFIED WET (W-01, Tramex 94)"),
    ("C-02", 104.0, 156.0, "VERIFIED WET (W-01, Tramex 89)"),
    ("C-03", 177.0, 136.0, "VERIFIED WET (W-02, Tramex 86)"),
    ("C-04B", 124.0, 208.0, "VERIFIED WET (W-03, Tramex 82)"),
    ("C-04A", 132.0, 186.0, "FP: PONDING RING (DRY CORE, Tramex 14)"),
    ("C-05", 240.0, 160.0, "FP: RTU-3 HVAC PLUME (DRY CORE, Tramex 11)"),
    ("C-06", 193.0, 37.0, "FP: STEEL BEAM THERMAL BRIDGE (DRY CORE, Tramex 12)"),
    ("C-07", 278.0, 96.0, "FP: PAVER BALLAST HEAT RETENTION (DRY CORE, Tramex 15)"),
    ("DC-01", 58.0, 37.0, "DRY CONTROL BASELINE 1 (2.0% MC, Tramex 8)"),
    ("DC-02", 262.0, 197.0, "DRY CONTROL BASELINE 2 (2.1% MC, Tramex 9)"),
]

ASOS_HOURLY_ROWS = [
    ("2026-10-17 21:00 CDT", "KORD", "61.0 F", "42.1 F", "9.2 mph", "0.00 in", "CLR", "24h Dry Lead-In PASS"),
    ("2026-10-18 03:00 CDT", "KORD", "50.0 F", "40.0 F", "6.9 mph", "0.00 in", "CLR", "24h Dry Lead-In PASS"),
    ("2026-10-18 09:00 CDT", "KORD", "58.0 F", "41.0 F", "10.4 mph", "0.00 in", "FEW045", "Solar Gain Active PASS"),
    ("2026-10-18 15:00 CDT", "KORD", "67.0 F", "41.5 F", "11.5 mph", "0.00 in", "FEW045", "Peak Solar Charge PASS"),
    ("2026-10-18 18:04 CDT", "KORD", "59.5 F", "41.2 F", "9.0 mph", "0.00 in", "CLR", "Local Sunset Marker"),
    ("2026-10-18 20:00 CDT", "KORD", "54.5 F", "41.0 F", "8.1 mph", "0.00 in", "CLR", "Scan Start (<15 mph) PASS"),
    ("2026-10-18 20:30 CDT", "KORD", "54.0 F", "41.0 F", "7.8 mph", "0.00 in", "CLR", "Mid-Flight (+13.0 F Spread) PASS"),
    ("2026-10-18 21:00 CDT", "KORD", "53.1 F", "40.8 F", "6.9 mph", "0.00 in", "CLR", "Scan Complete (<15 mph) PASS"),
]


def build_dxf(dxf_path: Path) -> None:
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = units.FT
    doc.layers.add(name="ROOF_PERIMETER", color=7, linetype="CONTINUOUS")
    doc.layers.add(name="THERMAL_ANOMALY_WET", color=1, linetype="CONTINUOUS")
    doc.layers.add(name="CORE_VERIFICATION_PTS", color=4, linetype="CONTINUOUS")
    doc.layers.add(name="DRY_CONTROL", color=3, linetype="CONTINUOUS")

    msp = doc.modelspace()
    msp.add_lwpolyline(ROOF_PERIMETER_FT, close=True, dxfattribs={"layer": "ROOF_PERIMETER"})
    msp.add_text(
        "MIDWEST DIST BLDG B - 64,200 SQ FT TPO ROOF (2-PT ALIGNED, RMS 0.18 FT)",
        height=3.2,
        dxfattribs={"layer": "ROOF_PERIMETER", "insert": (8.0, 225.0)},
    )
    for pt_id, x, y in [("P1_NW_CONTROL", 0.0, 220.0), ("P2_SE_NOTCH_CONTROL", 270.0, 0.0)]:
        msp.add_line((x - 4.0, y), (x + 4.0, y), dxfattribs={"layer": "ROOF_PERIMETER"})
        msp.add_line((x, y - 4.0), (x, y + 4.0), dxfattribs={"layer": "ROOF_PERIMETER"})
        msp.add_text(pt_id, height=2.4, dxfattribs={"layer": "ROOF_PERIMETER", "insert": (x + 3.0, y + 2.0)})

    for z in WET_ZONES:
        msp.add_lwpolyline(z["poly"], close=True, dxfattribs={"layer": "THERMAL_ANOMALY_WET"})
        cx = sum(p[0] for p in z["poly"]) / len(z["poly"]) - 16.0
        cy = sum(p[1] for p in z["poly"]) / len(z["poly"])
        msp.add_text(
            f"{z['id']} VERIFIED WET {z['sqft']} SF (dT {z['delta_t_f']})",
            height=2.5,
            dxfattribs={"layer": "THERMAL_ANOMALY_WET", "insert": (cx, cy)},
        )

    for dc_id, x0, y0, x1, y1 in [("DC-01", 28.0, 22.0, 88.0, 52.0), ("DC-02", 232.0, 182.0, 292.0, 212.0)]:
        msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "DRY_CONTROL"})
        msp.add_text(f"{dc_id} DRY BASELINE (1,800 SF)", height=2.2, dxfattribs={"layer": "DRY_CONTROL", "insert": (x0 + 3.0, y0 + 12.0)})

    for pin_id, x, y, note in FALSE_POSITIVE_AND_DRY_PINS:
        msp.add_line((x - 2.2, y), (x + 2.2, y), dxfattribs={"layer": "CORE_VERIFICATION_PTS"})
        msp.add_line((x, y - 2.2), (x, y + 2.2), dxfattribs={"layer": "CORE_VERIFICATION_PTS"})
        msp.add_circle((x, y), radius=2.0, dxfattribs={"layer": "CORE_VERIFICATION_PTS"})
        msp.add_text(
            f"{pin_id}: {note}",
            height=1.9,
            dxfattribs={"layer": "CORE_VERIFICATION_PTS", "insert": (x + 2.8, y + 0.8)},
        )

    doc.saveas(dxf_path)


def build_txt() -> str:
    lines = [
        "DECKTHERM ASTM - SAMPLE ASTM C1153-19 SECTION 7 & APPENDIX B COMPLIANCE SUMMARY",
        "================================================================================",
        "Project ID:          MIDWEST-DIST-BLDG-B (Anonymized Non-NDA Commercial Sample)",
        "Roof Assembly:       60-mil White TPO over 2-Layer Polyisocyanurate, Steel Deck",
        "Gross Roof Area:     64,200 sq ft (L-Notched Footprint, CAD Units: Feet)",
        "2-Point Alignment:   P1 (0.0, 220.0 ft) -> P2 (270.0, 0.0 ft) | Residual RMS: 0.18 ft",
        "Thermal Acquisition: DJI M3T 640x512 16-bit Radiometric GeoTIFF @ 185 ft AGL",
        "Survey Night Window: 2026-10-18 20:10 - 20:54 CDT (2h 06m post-sunset; Sunset 18:04 CDT)",
        "Compliance Standard: ASTM C1153-19 Section 7 & Appendix B (Standard Practice for Location of Wet Insulation)",
        "",
        "1. ASTM C1153-19 SECTION 7 / APPENDIX B VERIFIED WET THERMAL ANOMALY SCHEDULE",
        "--------------------------------------------------------------------------------",
        "Zone  | Location                  | Area (sq ft) | % Roof | Peak dT | Ground-Truth Verification",
    ]
    for z in WET_ZONES:
        pct = (z["sqft"] / 64200.0) * 100.0
        lines.append(f"{z['id']:<5} | {z['name']:<25} | {z['sqft']:>12,} | {pct:>5.2f}% | {z['delta_t_f']:<7} | {z['core']}")
    lines += [
        "--------------------------------------------------------------------------------",
        "TOTAL VERIFIED WET INSULATION:      9,640 sq ft  (15.02% of 64,200 sq ft gross roof)",
        "IBC SECTION 1512.2.1.1 VERDICT:     15.02% <= 25.00% Threshold -> RECOVER / TARGETED TEAR-OUT ELIGIBLE",
        "EXCLUDED THERMAL FALSE POSITIVES:   4 zones (Ponding C-04A, RTU-3 HVAC Plume C-05, Steel Beam C-06, Ballast C-07)",
        "",
        "2. NOAA / IEM ASOS 24-HOUR ZERO-PRECIP & <15 MPH NIGHT-WINDOW WEATHER LOG",
        "--------------------------------------------------------------------------------",
        "Nearest ASOS Station: KORD - Chicago O'Hare International Airport (Distance: 9.2 mi / 14,820 m)",
        "Preceding 24h Precip: 0.00 in (Zero rain/snow/trace across full 24h pre-scan window) -> PASS",
        "Night Scan Wind:      6.9 - 8.1 mph sustained (Max threshold < 15.0 mph per ASTM C1153) -> PASS",
        "Dew-Point Spread:     54.0 F ambient / 41.0 F dew point (+13.0 F spread, zero condensation) -> PASS",
        "Daytime Solar Gain:   8.4 hrs direct solar charge (CLR / FEW045) -> PASS",
        "",
        "Timestamp (Local)     | Station | Ambient | Dew Pt | Wind     | 24h Precip | Sky    | ASTM C1153 Check",
    ]
    for ts, stn, amb, dew, wnd, prc, sky, chk in ASOS_HOURLY_ROWS:
        lines.append(f"{ts:<21} | {stn:<7} | {amb:<7} | {dew:<6} | {wnd:<8} | {prc:<10} | {sky:<6} | {chk}")
    return "\n".join(lines) + "\n"


def build_docx(docx_path: Path) -> None:
    doc = Document()
    title = doc.add_paragraph()
    run = title.add_run("ASTM C1153-19 Appendix B — Verified Thermal Roof Moisture Schedule & NOAA ASOS Log")
    run.bold = True
    run.font.size = Pt(14)
    run.font.name = "Calibri"
    run.font.color.rgb = RGBColor(15, 23, 42)

    sub = doc.add_paragraph(
        "Sample Deliverable Pack (MIDWEST-DIST-BLDG-B) | 64,200 sq ft 60-mil TPO over 2-Layer Polyiso | "
        "2-Point Base-Plan CAD Alignment RMS: 0.18 ft | Total Verified Wet Area: 9,640 sq ft (15.02% <= 25.00% IBC Threshold)"
    )
    for r in sub.runs:
        r.font.size = Pt(9.5)
        r.font.name = "Calibri"

    _add_heading(doc, "1. ASTM C1153-19 Section 7 / Appendix B Verified Wet Anomaly Schedule")
    wet_rows = [
        [z["id"], z["name"], f"{z['sqft']:,} sq ft", f"{(z['sqft'] / 64200.0) * 100.0:.2f}%", z["delta_t_f"], z["core"]]
        for z in WET_ZONES
    ]
    wet_rows.append(["TOTAL", "Verified Wet Insulation (3 Zones)", "9,640 sq ft", "15.02%", "Max +8.4 F", "IBC 25% Recover Eligible"])
    _style_table(
        doc,
        ["Zone", "Roof Area Description", "Wet Area", "% Deck", "Peak dT", "Core & Tramex Ground-Truth"],
        wet_rows,
        [0.6, 1.5, 0.9, 0.7, 0.8, 2.0],
    )

    _add_heading(doc, "2. NOAA / IEM ASOS 24h Zero-Precip & <15 mph Night-Window Log (Station KORD, 9.2 mi)")
    _style_table(
        doc,
        ["Local Timestamp", "ASOS", "Ambient", "Dew Pt", "Wind", "24h Precip", "Sky", "ASTM C1153 Status"],
        [list(r) for r in ASOS_HOURLY_ROWS],
        [1.3, 0.55, 0.65, 0.65, 0.75, 0.75, 0.6, 1.25],
    )
    for section in doc.sections:
        section.left_margin = Inches(0.65)
        section.right_margin = Inches(0.65)
    doc.save(docx_path)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tmp_dxf = OUT_DIR / f".tmp-{DXF_NAME}"
    tmp_docx = OUT_DIR / f".tmp-{DOCX_NAME}"
    try:
        build_dxf(tmp_dxf)
        build_docx(tmp_docx)
        txt_bytes = build_txt().encode("utf-8")
        dxf_bytes = tmp_dxf.read_bytes()
        docx_bytes = tmp_docx.read_bytes()

        with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, payload in [
                (DXF_NAME, dxf_bytes),
                (TXT_NAME, txt_bytes),
                (DOCX_NAME, docx_bytes),
            ]:
                info = zipfile.ZipInfo(arcname, date_time=(2026, 10, 19, 8, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, payload)
    finally:
        tmp_dxf.unlink(missing_ok=True)
        tmp_docx.unlink(missing_ok=True)
    print(f"Wrote {ZIP_PATH} ({ZIP_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
