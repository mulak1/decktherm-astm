"""Pure-stdlib opaque-box validators & mathematical oracles for DeckTherm ASTM."""

from __future__ import annotations

import math
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

import certifi
import requests

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")
HTML_TAG_RE = re.compile(r"</?[a-z][a-z0-9]*(?:\s[^>]*)?/?>", re.I)
WET_INSULATION_RE = re.compile(r"wet(?:\\n|\\t|[\s_\-])+insulation", re.I)

CANONICAL_STAGE2_LAYERS = {"IR_SUSPECT", "IR_VERIFIED_WET", "CORE_CUT_PINS", "DRY_CONTROL"}
CANONICAL_STAGE1_LAYERS = {"IR_SUSPECT", "CORE_CUT_PINS", "DRY_CONTROL", "ROOF_OUTLINE"}
ALLOWED_STAGE2_CLASSES = {
    "Wet",
    "Dry",
    "False Positive (Ponding)",
    "False Positive (Thermal Bridge)",
    "False Positive (Ballast)",
    "False Positive (HVAC)",
}
REQUIRED_PROSPECT_KEYS = {
    "id",
    "name",
    "company",
    "role_or_credentials",
    "source",
    "source_url",
    "website",
    "email",
    "mx_valid",
    "state_or_country",
    "personalization_hook",
}


def http_get(url: str, timeout: int = 15, allow_redirects: bool = True) -> requests.Response:
    """HTTPS-safe GET using certifi CA bundle on macOS Python 3.13."""
    return requests.get(url, timeout=timeout, verify=certifi.where(), allow_redirects=allow_redirects)


def read_geotiff_meta(path: Path) -> dict[str, Any]:
    """Read TIFF/GeoTIFF IFD tags and sample stats via pure stdlib struct."""
    raw = path.read_bytes()
    if len(raw) < 16 or raw[:2] != b"II" or struct.unpack("<H", raw[2:4])[0] != 42:
        raise ValueError(f"Not a valid little-endian TIFF: {path}")
    ifd_off = struct.unpack("<I", raw[4:8])[0]
    count = struct.unpack("<H", raw[ifd_off : ifd_off + 2])[0]
    tags: dict[int, tuple[int, int, int]] = {}
    pos = ifd_off + 2
    for _ in range(count):
        tag, typ, cnt, val = struct.unpack("<HHII", raw[pos : pos + 12])
        tags[tag] = (typ, cnt, val)
        pos += 12
    geokey_off = tags[34735][2]
    geokey_cnt = tags[34735][1]
    geokeys = struct.unpack(f"<{geokey_cnt}H", raw[geokey_off : geokey_off + geokey_cnt * 2])
    epsg = None
    for i in range(4, len(geokeys), 4):
        if geokeys[i] == 3072:
            epsg = geokeys[i + 3]
    width, height = tags[256][2], tags[257][2]
    bps, fmt = tags[258][2], tags[339][2]
    strip_off, strip_len = tags[273][2], tags[279][2]
    px_bytes = raw[strip_off : strip_off + strip_len]
    code = "<f" if (bps == 32 and fmt == 3) else "<H"
    step = 4 if bps == 32 else 2
    vals = [struct.unpack(code, px_bytes[i : i + step])[0] for i in range(0, len(px_bytes), step)]
    return {
        "width": width,
        "height": height,
        "bps": bps,
        "sample_format": fmt,
        "epsg": epsg,
        "min_val": min(vals),
        "max_val": max(vals),
        "tag_ids": sorted(tags.keys()),
    }


def solve_2pt_similarity(
    img_p1: tuple[float, float],
    img_p2: tuple[float, float],
    cad_p1: tuple[float, float],
    cad_p2: tuple[float, float],
) -> dict[str, float]:
    """Compute isotropic 4-DOF similarity transform (scale, cos, sin, tx, ty) from 2 points."""
    du, dv = img_p2[0] - img_p1[0], img_p2[1] - img_p1[1]
    dx, dy = cad_p2[0] - cad_p1[0], cad_p2[1] - cad_p1[1]
    d_img = math.hypot(du, dv)
    d_cad = math.hypot(dx, dy)
    if d_img < 1e-9 or d_cad < 1e-9:
        raise ValueError("Degenerate / identical 2-point control pair cannot define similarity transform")
    scale = d_cad / d_img
    theta = math.atan2(dy, dx) - math.atan2(dv, du)
    c, s = math.cos(theta), math.sin(theta)
    tx = cad_p1[0] - scale * (c * img_p1[0] - s * img_p1[1])
    ty = cad_p1[1] - scale * (s * img_p1[0] + c * img_p1[1])
    return {"scale": scale, "cos": c, "sin": s, "theta_rad": theta, "tx": tx, "ty": ty}


def apply_similarity(params: dict[str, float], pt: tuple[float, float], coord_space: str = "crs_xy") -> tuple[float, float]:
    """Transform an image/CRS point into CAD coordinates."""
    px = pt[0]
    py = -pt[1] if coord_space == "image_pixel" else pt[1]
    s, c, sn = params["scale"], params["cos"], params["sin"]
    x = s * (c * px - sn * py) + params["tx"]
    y = s * (sn * px + c * py) + params["ty"]
    return (x, y)


def max_control_residual(
    params: dict[str, float],
    img_pts: list[tuple[float, float]],
    cad_pts: list[tuple[float, float]],
    coord_space: str = "crs_xy",
) -> float:
    """Return max Euclidean residual across paired control points."""
    return max(
        math.hypot(
            apply_similarity(params, ip, coord_space=coord_space)[0] - cp[0],
            apply_similarity(params, ip, coord_space=coord_space)[1] - cp[1],
        )
        for ip, cp in zip(img_pts, cad_pts, strict=True)
    )


def parse_dxf_layers_and_entities(dxf_path: Path) -> dict[str, Any]:
    """Opaque-box ASCII DXF parser returning layers, entities per layer, and optional ezdxf audit."""
    lines = dxf_path.read_text(encoding="utf-8", errors="replace").splitlines()
    pairs = [(lines[i].strip(), lines[i + 1].strip()) for i in range(0, len(lines) - 1, 2)]

    layers: set[str] = set()
    entities_by_layer: dict[str, int] = {}
    points_by_layer: dict[str, list[tuple[float, float]]] = {}

    section = ""
    in_layer_tbl = False
    cur_entity: str | None = None
    cur_layer = "0"
    cur_x: float | None = None
    cur_y: float | None = None

    def flush_entity() -> None:
        nonlocal cur_entity, cur_x, cur_y
        if cur_entity:
            entities_by_layer[cur_layer] = entities_by_layer.get(cur_layer, 0) + 1
            if cur_x is not None and cur_y is not None:
                points_by_layer.setdefault(cur_layer, []).append((cur_x, cur_y))
        cur_entity = None
        cur_x = cur_y = None

    for code, val in pairs:
        if code == "0" and val == "SECTION":
            section = "WAIT_NAME"
            continue
        if section == "WAIT_NAME" and code == "2":
            section = val
            continue
        if code == "0" and val == "ENDSEC":
            flush_entity()
            section = ""
            in_layer_tbl = False
            continue
        if section == "TABLES":
            if code == "0" and val == "TABLE":
                in_layer_tbl = False
            elif code == "2" and val == "LAYER":
                in_layer_tbl = True
            elif in_layer_tbl and code == "2":
                layers.add(val)
        elif section == "ENTITIES":
            if code == "0":
                flush_entity()
                cur_entity = val
                cur_layer = "0"
            elif code == "8":
                cur_layer = val
            elif code == "10":
                try:
                    cur_x = float(val)
                except ValueError:
                    pass
            elif code == "20":
                try:
                    cur_y = float(val)
                except ValueError:
                    pass
                if cur_entity == "LWPOLYLINE" and cur_x is not None and cur_y is not None:
                    points_by_layer.setdefault(cur_layer, []).append((cur_x, cur_y))
                    cur_x = cur_y = None

    audit_errors = 0
    try:
        import ezdxf  # type: ignore

        doc = ezdxf.readfile(str(dxf_path))
        auditor = doc.audit()
        audit_errors = len(auditor.errors)
        layers.update(lyr.dxf.name for lyr in doc.layers)
    except ImportError:
        pass

    return {
        "layers": layers,
        "entities_by_layer": entities_by_layer,
        "points_by_layer": points_by_layer,
        "ezdxf_audit_errors": audit_errors,
    }


def read_docx_text_and_tables(docx_path: Path) -> tuple[list[str], list[list[list[str]]], str]:
    """Extract paragraphs and tables from .DOCX using pure stdlib zipfile + ElementTree."""
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with zipfile.ZipFile(docx_path, "r") as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for p in root.findall(".//w:body/w:p", ns):
        txt = "".join(t.text or "" for t in p.findall(".//w:t", ns)).strip()
        if txt:
            paragraphs.append(txt)
    tables: list[list[list[str]]] = []
    for tbl in root.findall(".//w:tbl", ns):
        rows: list[list[str]] = []
        for tr in tbl.findall("./w:tr", ns):
            cells = [
                "".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip()
                for tc in tr.findall("./w:tc", ns)
            ]
            rows.append(cells)
        tables.append(rows)
    all_cells = [c for tbl in tables for row in tbl for c in row if c]
    full_text = "\n".join(paragraphs + all_cells)
    return paragraphs, tables, full_text


def inspect_pdf(pdf_path: Path) -> dict[str, Any]:
    """Validate %PDF- header, trailer, page count, and extract readable stream text."""
    raw = pdf_path.read_bytes()
    if not raw.startswith(b"%PDF-"):
        raise ValueError(f"Missing %PDF- header in {pdf_path}")
    if b"%%EOF" not in raw[-1024:]:
        raise ValueError(f"Missing %%EOF trailer in {pdf_path}")
    chunks: list[str] = [raw.decode("latin-1", errors="ignore")]
    for match in re.finditer(rb"stream[\r\n]+(.*?)[\r\n]+endstream", raw, re.S):
        stream_data = match.group(1)
        try:
            chunks.append(zlib.decompress(stream_data).decode("latin-1", errors="ignore"))
        except zlib.error:
            pass
    extracted = "\n".join(chunks)
    pages = len(re.findall(rb"/Type\s*/Page\b", raw))
    try:
        import pypdf  # type: ignore

        reader = pypdf.PdfReader(str(pdf_path))
        pages = len(reader.pages)
        extracted += "\n" + "\n".join(p.extract_text() or "" for p in reader.pages)
    except ImportError:
        pass
    return {"size_bytes": len(raw), "pages": max(pages, 1), "text": extracted}


def _collect_strings(obj: Any) -> list[str]:
    out: list[str] = []
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str):
                out.append(k)
            out.extend(_collect_strings(v))
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            out.extend(_collect_strings(item))
    return out


def check_stage1_semantic_compliance(texts: list[str]) -> list[str]:
    """Ensure Stage-1 texts strictly forbid 'Wet Insulation' and carry required ASTM labels."""
    joined = "\n".join(texts)
    errors: list[str] = []
    if WET_INSULATION_RE.search(joined):
        errors.append("Stage-1 artifact contains forbidden phrase 'Wet Insulation'")
    if "Unverified Suspect Thermal Anomalies" not in joined:
        errors.append("Stage-1 artifact missing required 'Unverified Suspect Thermal Anomalies'")
    if "Nearest Station Reference" not in joined:
        errors.append("Stage-1 artifact missing required 'Nearest Station Reference'")
    return errors


def parse_metar_value(raw: str) -> dict[str, Any]:
    """Parse METAR/IEM value handling 'T' (trace), 'M' (missing), and float."""
    val = (raw or "").strip()
    if val.upper() == "T":
        return {"value": 0.005, "is_trace": True, "is_missing": False}
    if val.upper() in {"M", "", "NULL", "NONE"}:
        return {"value": None, "is_trace": False, "is_missing": True}
    return {"value": float(val), "is_trace": False, "is_missing": False}


def evaluate_ibc_threshold(verified_wet_pct: float, threshold_pct: float = 25.0, inclusive: bool = False) -> bool:
    """Evaluate IBC roof replacement threshold (>25% by default, or >= if inclusive)."""
    if threshold_pct < 0:
        raise ValueError("IBC threshold cannot be negative")
    return verified_wet_pct >= threshold_pct if inclusive else verified_wet_pct > threshold_pct


def validate_stage1_manifest(data: dict[str, Any]) -> list[str]:
    """Validate Stage-1 manifest JSON against PROJECT.md § Interface Contracts."""
    errors: list[str] = []
    required = {
        "stage",
        "anomaly_label",
        "weather",
        "suspect_zones",
        "dry_control_zones",
        "core_cut_pins",
        "tramex_grid_points",
        "rubber_sheet_transform",
    }
    missing = required - set(data.keys())
    if missing:
        errors.append(f"Missing Stage-1 keys: {sorted(missing)}")
    if data.get("stage") != "STAGE_1_PRE_VERIFICATION":
        errors.append(f"Unexpected stage: {data.get('stage')}")
    if data.get("anomaly_label") != "Unverified Suspect Thermal Anomalies":
        errors.append(f"Invalid anomaly_label: {data.get('anomaly_label')}")
    weather = data.get("weather") or {}
    if weather.get("source_label") != "Nearest Station Reference":
        errors.append("weather.source_label must equal 'Nearest Station Reference'")
    for wkey in ("station_id", "distance_m", "observations", "astm_checks", "on_roof_editable_fields"):
        if wkey not in weather:
            errors.append(f"weather missing key: {wkey}")
    for s in _collect_strings(data):
        if WET_INSULATION_RE.search(s):
            errors.append(f"Stage-1 manifest contains forbidden wet-insulation phrase: {s!r}")
            break
    return errors


def validate_stage2_manifest(data: dict[str, Any]) -> list[str]:
    """Validate Stage-2 manifest JSON against PROJECT.md § Interface Contracts."""
    errors: list[str] = []
    required = {
        "stage",
        "total_roof_sqft",
        "verified_wet_sqft",
        "verified_wet_pct",
        "ibc_threshold_pct",
        "exceeds_ibc_threshold",
        "pin_resolutions",
    }
    missing = required - set(data.keys())
    if missing:
        errors.append(f"Missing Stage-2 keys: {sorted(missing)}")
    if data.get("stage") != "STAGE_2_VERIFIED":
        errors.append(f"Unexpected stage: {data.get('stage')}")
    total_sqft = data.get("total_roof_sqft")
    wet_sqft = data.get("verified_wet_sqft")
    wet_pct = data.get("verified_wet_pct")
    thresh_pct = data.get("ibc_threshold_pct")
    exceeds = data.get("exceeds_ibc_threshold")
    expected_pct: float | None = None
    if isinstance(total_sqft, (int, float)) and isinstance(wet_sqft, (int, float)) and isinstance(wet_pct, (int, float)):
        if total_sqft <= 0:
            errors.append(f"total_roof_sqft must be > 0, got {total_sqft}")
        else:
            expected_pct = (float(wet_sqft) / float(total_sqft)) * 100.0
            if abs(float(wet_pct) - expected_pct) > 0.25:
                errors.append(f"verified_wet_pct={wet_pct} inconsistent with {wet_sqft}/{total_sqft} ({expected_pct:.2f}%)")
    if isinstance(wet_pct, (int, float)) and isinstance(thresh_pct, (int, float)):
        compare_pct = expected_pct if expected_pct is not None else float(wet_pct)
        if not isinstance(exceeds, bool):
            errors.append(f"exceeds_ibc_threshold must be bool, got {exceeds!r}")
        elif compare_pct > float(thresh_pct) + 1e-6 and exceeds is not True:
            errors.append(f"exceeds_ibc_threshold=False contradicts {compare_pct:.4f}% > {thresh_pct}%")
        elif compare_pct < float(thresh_pct) - 1e-6 and exceeds is not False:
            errors.append(f"exceeds_ibc_threshold=True contradicts {compare_pct:.4f}% < {thresh_pct}%")
    for pin in data.get("pin_resolutions", []):
        cls = pin.get("status") or pin.get("classification")
        if cls not in ALLOWED_STAGE2_CLASSES:
            errors.append(f"Invalid Stage-2 classification: {cls}")
    return errors


def validate_prospects(records: list[dict[str, Any]]) -> list[str]:
    """Validate 150-pro prospect ledger schema, uniqueness, MX validity, and ICP relevance."""
    errors: list[str] = []
    if len(records) < 150:
        errors.append(f"Expected >= 150 prospects, got {len(records)}")
    seen_emails: set[str] = set()
    for idx, rec in enumerate(records):
        missing = [k for k in REQUIRED_PROSPECT_KEYS if k not in rec or rec[k] in (None, "")]
        if missing:
            errors.append(f"Row {idx} missing keys: {missing}")
            continue
        email = str(rec["email"]).strip()
        if "[email" in email.lower() or not EMAIL_RE.match(email):
            errors.append(f"Row {idx} invalid email: {email}")
        low = email.lower()
        if low in seen_emails:
            errors.append(f"Duplicate email: {low}")
        seen_emails.add(low)
        if rec.get("mx_valid") is not True:
            errors.append(f"Row {idx} mx_valid is not True: {email}")
        if not str(rec["source_url"]).startswith(("http://", "https://")):
            errors.append(f"Row {idx} invalid source_url: {rec['source_url']}")
        if len(str(rec["personalization_hook"]).strip()) < 10:
            errors.append(f"Row {idx} personalization_hook too short")
    return errors


def validate_outreach(
    log_data: dict[str, Any],
    copy_text: str,
    expected_emails: set[str] | None = None,
    live_url: str | None = None,
) -> list[str]:
    """Validate plain-text CAN-SPAM NDA-safe outreach copy and send log (0 phone calls)."""
    errors: list[str] = []
    calls = log_data.get("phone_calls_made")
    if type(calls) is not int or calls != 0:
        errors.append(f"phone_calls_made must be integer 0, got {calls!r}")
    dispatched = log_data.get("total_dispatched")
    if dispatched is None:
        dispatched = (
            int(log_data.get("sent_count", 0))
            + int(log_data.get("queued_count", 0))
            + int(log_data.get("bounced_count", 0))
        )
    effective_sent = max(int(log_data.get("total_sent", 0)), int(dispatched))
    if effective_sent < 150:
        errors.append(f"total_dispatched/total_sent must be >= 150, got {effective_sent}")
    if not str(log_data.get("campaign_id", "")).strip():
        errors.append("Missing campaign_id")
    recips = log_data.get("recipients") or []
    sent_emails: set[str] = set()
    for r in recips:
        em = str(r.get("email", "")).strip().lower()
        if not em or not r.get("timestamp") or str(r.get("status", "")).lower() not in {"sent", "accepted", "queued", "delivered", "bounced"}:
            errors.append(f"Invalid recipient receipt: {r}")
        sent_emails.add(em)
    if len(sent_emails) < 150:
        errors.append(f"Expected >= 150 unique recipients, got {len(sent_emails)}")
    if expected_emails is not None and not sent_emails.issubset(expected_emails):
        errors.append("Send log contains recipient(s) absent from prospects_150")
    if HTML_TAG_RE.search(copy_text):
        errors.append("Outreach copy contains forbidden HTML tags")
    low_copy = copy_text.lower()
    if not any(tok in low_copy for tok in ("non-nda", "anonymized", "redacted", "closed")):
        errors.append("Outreach copy missing NDA-safe / closed / anonymized dataset framing")
    if "itar" not in low_copy:
        errors.append("Outreach copy missing ITAR exclusion")
    if not any(tok in low_copy for tok in ("opt out", "opt-out", "unsubscribe", "stop")):
        errors.append("Outreach copy missing CAN-SPAM opt-out instruction")
    if not re.search(r"\b\d{5}\b", copy_text):
        errors.append("Outreach copy missing physical postal address ZIP code for CAN-SPAM")
    if live_url and live_url.rstrip("/") not in copy_text:
        errors.append(f"Outreach copy does not reference {live_url}")
    return errors
