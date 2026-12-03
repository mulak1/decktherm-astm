"""Pure-stdlib synthetic fixture generators for DeckTherm ASTM E2E tests."""

from __future__ import annotations

import csv
import json
import math
import struct
import zipfile
import zlib
from pathlib import Path


def _write_tiff_ifd_entry(tag: int, typ: int, count: int, val_or_off: int) -> bytes:
    return struct.pack("<HHII", tag, typ, count, val_or_off)


def write_geotiff(
    path: Path,
    width: int = 64,
    height: int = 64,
    unit: str = "kelvin_x100",
    sample_format: str = "uint16",
    anomalies: list[tuple[int, int, int, int, float]] | None = None,
    base_celsius: float = 15.0,
    pixel_size_m: float = 0.5,
) -> Path:
    """Write a valid single-band GeoTIFF (EPSG:32616) using pure stdlib struct."""
    path.parent.mkdir(parents=True, exist_ok=True)
    default_anomalies = [(10, 10, 26, 26, 6.5), (36, 36, 52, 50, 4.8)]
    boxes = default_anomalies if anomalies is None else anomalies

    is_f32 = sample_format == "float32"
    bps = 32 if is_f32 else 16
    fmt_code = 3 if is_f32 else 1
    pack_char = "<f" if is_f32 else "<H"

    pixel_bytes = bytearray()
    for r in range(height):
        for c in range(width):
            temp_c = base_celsius
            for r0, c0, r1, c1, delta in boxes:
                if r0 <= r < r1 and c0 <= c < c1:
                    temp_c = base_celsius + delta
                    break
            if is_f32:
                val = float(temp_c)
            elif unit == "kelvin_x100":
                val = max(0, min(65535, int(round((temp_c + 273.15) * 100.0))))
            elif unit == "celsius_x100":
                val = max(0, min(65535, int(round(temp_c * 100.0))))
            else:
                raise ValueError(f"Unsupported unit: {unit}")
            pixel_bytes.extend(struct.pack(pack_char, val))

    # Layout: 8-byte header | IFD (13 entries = 2 + 13*12 + 4 = 162 bytes) | aux data | pixels
    ifd_offset = 8
    num_tags = 13
    aux_offset = ifd_offset + 2 + num_tags * 12 + 4

    pixel_scale = struct.pack("<3d", float(pixel_size_m), float(pixel_size_m), 0.0)
    tiepoint = struct.pack("<6d", 0.0, 0.0, 0.0, 447500.0, 4636500.0, 0.0)
    geokeys = struct.pack(
        "<16H",
        1, 1, 0, 3,       # GeoTIFF v1.1.0, 3 keys
        1024, 0, 1, 1,    # GTModelTypeGeoKey = ModelTypeProjected
        1025, 0, 1, 1,    # GTRasterTypeGeoKey = RasterPixelIsArea
        3072, 0, 1, 32616 # ProjectedCSTypeGeoKey = EPSG:32616
    )

    scale_off = aux_offset
    tie_off = scale_off + len(pixel_scale)
    geokey_off = tie_off + len(tiepoint)
    strip_off = geokey_off + len(geokeys)
    strip_size = len(pixel_bytes)

    entries = [
        _write_tiff_ifd_entry(256, 4, 1, width),
        _write_tiff_ifd_entry(257, 4, 1, height),
        _write_tiff_ifd_entry(258, 3, 1, bps),
        _write_tiff_ifd_entry(259, 3, 1, 1),          # Uncompressed
        _write_tiff_ifd_entry(262, 3, 1, 1),          # MinIsBlack
        _write_tiff_ifd_entry(273, 4, 1, strip_off),
        _write_tiff_ifd_entry(277, 3, 1, 1),          # SamplesPerPixel
        _write_tiff_ifd_entry(278, 4, 1, height),     # RowsPerStrip
        _write_tiff_ifd_entry(279, 4, 1, strip_size),
        _write_tiff_ifd_entry(339, 3, 1, fmt_code),   # SampleFormat
        _write_tiff_ifd_entry(33550, 12, 3, scale_off),
        _write_tiff_ifd_entry(33922, 12, 6, tie_off),
        _write_tiff_ifd_entry(34735, 3, 16, geokey_off),
    ]
    header = struct.pack("<2sHI", b"II", 42, ifd_offset)
    ifd = struct.pack("<H", num_tags) + b"".join(entries) + struct.pack("<I", 0)
    path.write_bytes(header + ifd + pixel_scale + tiepoint + geokeys + bytes(pixel_bytes))
    return path


def write_rgb_png(
    path: Path,
    width: int = 64,
    height: int = 64,
    bg: tuple[int, int, int] = (28, 72, 130),
    highlight: tuple[int, int, int] = (235, 110, 45),
) -> Path:
    """Write a valid 24-bit RGB PNG via pure stdlib zlib + struct."""
    path.parent.mkdir(parents=True, exist_ok=True)

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            rgb = highlight if (16 <= x < 40 and 16 <= y < 40) else bg
            raw.extend(rgb)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 6)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    path.write_bytes(png)
    return path


def write_minimal_pdf(path: Path, title: str = "Commercial Roof Plan", width: int = 612, height: int = 792) -> Path:
    """Write a valid %PDF-1.4 document with vector roof outline and text."""
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_title = title.replace("(", "[").replace(")", "]")
    stream = (
        f"BT /F1 12 Tf 72 720 Td ({safe_title}) Tj ET\n"
        f"q 1 w 72 180 468 420 re S Q\n"
    ).encode("ascii", errors="replace")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            f"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ).encode("ascii"),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii")
            + stream
            + b"endstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    path.write_bytes(bytes(out))
    return path


def write_pins_json(
    path: Path,
    img_dir: Path,
    mode: str = "valid_6",
) -> Path:
    """Create Path (b-lite) pins.json with companion RGB/IR PNG pairs or negative variants."""
    path.parent.mkdir(parents=True, exist_ok=True)
    img_dir.mkdir(parents=True, exist_ok=True)
    if mode == "empty":
        path.write_text(json.dumps({"suspect_pins": [], "dry_control_pins": []}), encoding="utf-8")
        return path

    suspect_pins = []
    dry_pins = []
    specs = [
        ("S-01", 120, 140, 6.4, "suspect"),
        ("S-02", 210, 180, 5.9, "suspect"),
        ("S-03", 310, 220, 4.7, "suspect"),
        ("S-04", 390, 260, 5.2, "suspect"),
        ("S-05", 450, 310, 3.8, "suspect"),
        ("DC-01", 510, 380, 0.3, "dry_control"),
    ]
    for idx, (zone_id, x, y, delta_c, zone_type) in enumerate(specs):
        ir_path = img_dir / f"{zone_id.lower()}_ir.png"
        rgb_path = img_dir / f"{zone_id.lower()}_rgb.png"
        rel_dir = img_dir.relative_to(path.parent) if img_dir.is_relative_to(path.parent) else img_dir
        if mode == "missing_photo" and idx == 0:
            ir_ref = str(rel_dir / "missing_flir_photo.png")
            write_rgb_png(rgb_path, 32, 32)
        else:
            write_rgb_png(ir_path, 32, 32, bg=(180, 50, 20) if delta_c > 2 else (30, 60, 120))
            write_rgb_png(rgb_path, 32, 32, bg=(120, 125, 130))
            ir_ref = str(rel_dir / ir_path.name)
        entry = {
            "zone_id": zone_id,
            "u": x,
            "v": y,
            "ir_image_path": ir_ref,
            "rgb_image_path": str(rel_dir / rgb_path.name),
            "delta_t_c": delta_c,
            "approx_sqft": 1800.0 if zone_type == "suspect" else 400.0,
        }
        if zone_type == "suspect":
            suspect_pins.append(entry)
        else:
            dry_pins.append(entry)
    payload = {
        "total_roof_sqft": 42000.0,
        "suspect_pins": suspect_pins,
        "dry_control_pins": dry_pins,
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def write_tramex_csv(path: Path, mode: str = "valid_gt25") -> Path:
    """Create Tramex CSV ground-truth inputs across boundary scenarios."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "malformed":
        path.write_text("wrong_col,reading\nPIN-01,not_a_number\n", encoding="utf-8")
        return path

    rows: list[list[str | float]] = []
    if mode == "high_pin_60":
        for i in range(1, 61):
            cls = "Wet" if i <= 20 else ("Dry" if i <= 45 else "False Positive (Ponding)")
            imp = 88.0 if cls == "Wet" else 18.0
            rows.append([f"PIN-{i:02d}", imp, cls, 120.0, f"Core/Tramex #{i}"])
    elif mode == "zero_wet":
        rows = [
            ["PIN-01", 22.0, "False Positive (Ponding)", 2500.0, "Standing water"],
            ["PIN-02", 14.0, "Dry", 1200.0, "Dry control"],
        ]
    elif mode in {"boundary_24_99", "boundary_25_00", "boundary_25_01"}:
        pct = {"boundary_24_99": 24.99, "boundary_25_00": 25.00, "boundary_25_01": 25.01}[mode]
        total = 10000.0
        wet_sqft = round(total * pct / 100.0, 2)
        rows = [
            ["PIN-01", 92.0, "Wet", wet_sqft, f"Exact {pct}% wet area"],
            ["PIN-02", 15.0, "Dry", round(total - wet_sqft, 2), "Control zone"],
        ]
    elif mode == "valid_lt25":
        rows = [
            ["PIN-01", 89.0, "Wet", 4620.0, "Core confirmed wet"],
            ["PIN-02", 16.0, "Dry", 400.0, "Dry control"],
        ]
    else:  # valid_gt25 (~31% of 85k)
        rows = [
            ["CC-01", 94.0, "Wet", 14200.0, "Core wet north bay"],
            ["CC-02", 87.0, "Wet", 12150.0, "Core wet east bay"],
            ["DC-01", 14.0, "Dry", 600.0, "Dry control west"],
        ]

    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["pin_id", "impedance", "classification", "verified_sqft", "notes"])
        writer.writerows(rows)
    return path


def write_batch_close_json(path: Path, mode: str = "valid_fp") -> Path:
    """Create desktop batch-close JSON ground-truth input."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "invalid_category":
        payload = {
            "source": "batch_close",
            "pins": [{"pin_id": "CC-01", "classification": "Maybe Wet"}],
        }
    else:
        payload = {
            "source": "batch_close",
            "pins": [
                {"pin_id": "CC-01", "classification": "Wet", "notes": "Sharpie core #1"},
                {"pin_id": "CC-02", "classification": "Wet", "notes": "Sharpie core #2"},
                {"pin_id": "S-03", "classification": "False Positive (Ponding)"},
                {"pin_id": "S-04", "classification": "False Positive (Thermal Bridge)"},
                {"pin_id": "S-05", "classification": "False Positive (Ballast)"},
                {"pin_id": "CC-03", "classification": "False Positive (HVAC)"},
                {"pin_id": "DC-01", "classification": "Dry"},
            ],
        }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def write_pwa_taps_json(path: Path) -> Path:
    """Create offline PWA field tap JSON input for split-actor testing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "source": "pwa_offline",
        "device_offline": True,
        "taps": [
            {"pin_id": "CC-01", "classification": "Wet", "timestamp": "2025-10-16T14:05:00Z"},
            {"pin_id": "CC-02", "classification": "False Positive (Thermal Bridge)", "timestamp": "2025-10-16T14:12:00Z"},
            {"pin_id": "S-03", "classification": "False Positive (Ballast)", "timestamp": "2025-10-16T14:18:00Z"},
            {"pin_id": "DC-01", "classification": "Dry", "timestamp": "2025-10-16T14:25:00Z"},
        ],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def write_sample_dxf(
    path: Path,
    layers: tuple[str, ...] = ("IR_SUSPECT", "IR_VERIFIED_WET", "CORE_CUT_PINS", "DRY_CONTROL"),
    p1: tuple[float, float] = (0.0, 0.0),
    p2: tuple[float, float] = (250.0, 180.0),
) -> Path:
    """Write a minimal valid ASCII R12 DXF file for Mode-0 validator self-testing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    layer_defs = "\n".join(
        f"0\nLAYER\n2\n{lyr}\n70\n0\n62\n{(i % 7) + 1}\n6\nCONTINUOUS"
        for i, lyr in enumerate(layers)
    )
    entities = (
        f"0\nPOINT\n8\nCORE_CUT_PINS\n10\n{p1[0]:.6f}\n20\n{p1[1]:.6f}\n30\n0.0\n"
        f"0\nPOINT\n8\nCORE_CUT_PINS\n10\n{p2[0]:.6f}\n20\n{p2[1]:.6f}\n30\n0.0\n"
        "0\nLINE\n8\nIR_SUSPECT\n10\n10.0\n20\n10.0\n30\n0.0\n11\n40.0\n21\n30.0\n31\n0.0\n"
        "0\nLINE\n8\nDRY_CONTROL\n10\n60.0\n20\n60.0\n30\n0.0\n11\n80.0\n21\n80.0\n31\n0.0"
    )
    if "IR_VERIFIED_WET" in layers:
        entities += (
            "\n0\nLINE\n8\nIR_VERIFIED_WET\n10\n12.0\n20\n12.0\n30\n0.0\n11\n38.0\n21\n28.0\n31\n0.0"
        )
    content = (
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n"
        f"0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n{len(layers)}\n{layer_defs}\n0\nENDTAB\n0\nENDSEC\n"
        f"0\nSECTION\n2\nENTITIES\n{entities}\n0\nENDSEC\n0\nEOF\n"
    )
    path.write_text(content, encoding="ascii")
    return path


def write_sample_docx(path: Path, paragraphs: list[str], rows: list[list[str]]) -> Path:
    """Write a minimal valid .DOCX zip archive for Mode-0 validator self-testing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    p_xml = "".join(f"<w:p><w:r><w:t>{esc(p)}</w:t></w:r></w:p>" for p in paragraphs)
    tr_xml = "".join(
        "<w:tr>" + "".join(f"<w:tc><w:p><w:r><w:t>{esc(c)}</w:t></w:r></w:p></w:tc>" for c in r) + "</w:tr>"
        for r in rows
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{p_xml}<w:tbl>{tr_xml}</w:tbl></w:body></w:document>"
    )
    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships>'
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("word/document.xml", doc_xml)
    return path


def make_synthetic_prospects(count: int = 150) -> list[dict]:
    """Generate synthetic valid prospect objects for Mode-0 GTM validator testing."""
    sources = ["IIBEC", "IRINFO", "IACT"]
    creds = ["RRC, ITC Level II", "RRO, Commercial Thermographer", "RBEC, ITC Level I"]
    return [
        {
            "id": f"pros-{i:03d}",
            "name": f"Alex Morgan {i}",
            "company": f"Envelope Thermal Group {i} LLC",
            "role_or_credentials": creds[i % len(creds)],
            "source": sources[i % len(sources)],
            "source_url": f"https://consultant.iibec.org/profile/{i}",
            "website": f"https://envelopethermal{i}.example.com",
            "email": f"alex.morgan{i}@envelopethermal{i}.example.com",
            "mx_valid": True,
            "state_or_country": "IL, US" if i % 5 else "ON, CA",
            "personalization_hook": f"Saw your recent commercial flat-roof IR case study #{i}",
        }
        for i in range(1, count + 1)
    ]


def make_synthetic_outreach(prospects: list[dict], phone_calls: int = 0) -> tuple[dict, str]:
    """Generate synthetic outreach send log + plain-text copy for validator self-testing."""
    log = {
        "campaign_id": "camp_decktherm_s1",
        "total_sent": len(prospects),
        "phone_calls_made": phone_calls,
        "recipients": [
            {
                "email": p["email"],
                "status": "sent",
                "timestamp": "2026-12-03T10:00:00Z",
            }
            for p in prospects
        ],
    }
    copy = (
        "Subject: Quick question on your ASTM C1153 roof deliverables\n\n"
        "Hi {{first_name}},\n\n"
        "Do you spend 4-6 hours turning thermal orthos or handheld FLIR photos + Tramex notes "
        "into ASTM C1153 CAD .DXF and Word reports?\n\n"
        "Send me 1 already-closed, non-NDA, or anonymized/redacted past roof dataset "
        "(no ITAR or defense facilities) and I will return an editable .DOCX, 2-point aligned .DXF, "
        "and NOAA station weather log within 24 hours free.\n\n"
        "Preview & 1-Click Mutual NDA: https://decktherm.io/nda\n"
        "Zero-AI-Training & 7-Day Auto-Purge: https://decktherm.io/privacy\n\n"
        "Reply STOP to opt out.\n"
        "DeckTherm ASTM, 225 W Wacker Dr, Suite 1500, Chicago, IL 60606\n"
    )
    return log, copy
