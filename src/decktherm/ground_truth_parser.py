"""Ground-truth parser for Tramex CSV, offline PWA JSON, and batch-close JSON."""

from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path
from typing import Any

from decktherm.cli_validation import (
    parse_finite_float,
    parse_optional_finite_float,
    parse_point2d_seq,
    require_str,
)
from decktherm.models import (
    CANONICAL_CLASSIFICATIONS,
    PinResolution,
    Point2D,
    Stage2Classification,
)


def normalize_classification(raw: str) -> Stage2Classification:
    """Normalize user/field labels onto the 6 canonical ASTM C1153 Stage-2 classes."""
    val = " ".join(raw.strip().lower().replace("_", " ").replace("-", " ").split())
    if val in ("wet", "verified wet", "confirmed wet", "moisture", "wet insulation"):
        return "Wet"
    if val in ("dry", "confirmed dry", "baseline dry", "dry control"):
        return "Dry"
    if "ponding" in val or val in ("fp ponding", "standing water"):
        return "False Positive (Ponding)"
    if "thermal bridge" in val or "bridging" in val or val == "fp thermal bridge":
        return "False Positive (Thermal Bridge)"
    if "ballast" in val or val == "fp ballast":
        return "False Positive (Ballast)"
    if "hvac" in val or "exhaust" in val or val == "fp hvac":
        return "False Positive (HVAC)"
    raise ValueError(
        f"Unrecognized ground-truth classification {raw!r}. "
        f"Allowed: {', '.join(CANONICAL_CLASSIFICATIONS)}"
    )


def _lookup_alias(row: dict[str, str], aliases: tuple[str, ...]) -> str | None:
    lowered = {k.strip().lower(): v for k, v in row.items() if k is not None}
    for alias in aliases:
        if alias in lowered and lowered[alias] is not None and str(lowered[alias]).strip() != "":
            return str(lowered[alias]).strip()
    return None


def _extract_json_reading(obj: dict[str, Any], label: str) -> float | None:
    t_val = parse_optional_finite_float(
        obj.get("tramex_pct"), f"{label}.tramex_pct", min_val=0.0, max_val=100.0, allow_percent=True
    )
    m_val = parse_optional_finite_float(
        obj.get("moisture_reading"), f"{label}.moisture_reading", min_val=0.0, max_val=100.0, allow_percent=True
    )
    return t_val if t_val is not None else m_val


def _extract_json_cad_xy(obj: dict[str, Any], label: str) -> Point2D | None:
    cx, cy = obj.get("cad_x"), obj.get("cad_y")
    if (cx is None) != (cy is None):
        raise ValueError(f"Ground-truth entry {label} must specify both cad_x and cad_y.")
    pt_split = (
        Point2D(x=parse_finite_float(cx, f"{label}.cad_x"), y=parse_finite_float(cy, f"{label}.cad_y"))
        if cx is not None
        else None
    )
    raw_xy = obj.get("cad_xy")
    pt_xy: Point2D | None = None
    if raw_xy is not None:
        if isinstance(raw_xy, dict):
            if "x" not in raw_xy or "y" not in raw_xy:
                raise ValueError(f"Invalid {label}.cad_xy: dict must include 'x' and 'y' keys.")
            pt_xy = Point2D(
                x=parse_finite_float(raw_xy["x"], f"{label}.cad_xy.x"),
                y=parse_finite_float(raw_xy["y"], f"{label}.cad_xy.y"),
            )
        else:
            pt_xy = parse_point2d_seq(raw_xy, f"{label}.cad_xy")

    if pt_xy is not None and pt_split is not None:
        if not (math.isclose(pt_xy.x, pt_split.x, abs_tol=1e-9) and math.isclose(pt_xy.y, pt_split.y, abs_tol=1e-9)):
            raise ValueError(f"Ground-truth entry {label} specifies conflicting cad_xy and cad_x/cad_y.")
    return pt_xy if pt_xy is not None else pt_split


def _resolve_status_or_reading(
    obj: dict[str, Any], label: str, tramex_wet_pct: float
) -> tuple[Stage2Classification, float | None]:
    raw_cls: Any = None
    for key in ("classification", "status", "verdict"):
        if key in obj and obj[key] is not None:
            if not isinstance(obj[key], str):
                raise ValueError(
                    f"Ground-truth entry {label} must specify a string classification/status/verdict (got non-string {key}: {obj[key]!r})"
                )
            raw_cls = obj[key]
            break
    reading = _extract_json_reading(obj, label)
    if raw_cls is not None:
        return normalize_classification(raw_cls), reading
    if reading is not None:
        return ("Wet" if reading >= tramex_wet_pct else "Dry"), reading
    raise ValueError(
        f"Ground-truth entry {label} must specify a string classification/status/verdict or numeric reading."
    )


def _row_has_value(row: dict[str, Any]) -> bool:
    for v in row.values():
        if isinstance(v, list):
            if any(str(item or "").strip() for item in v):
                return True
        elif str(v or "").strip():
            return True
    return False


def _parse_csv_ground_truth(path: Path, fmt: str, tramex_wet_pct: float) -> list[PinResolution]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    resolutions: list[PinResolution] = []
    seen_pins: set[str] = set()
    headers_low = {h.strip().lower() for h in (reader.fieldnames or [])}
    is_tramex = bool(
        headers_low & {"reading_pct", "moisture_pct", "tramex_pct", "impedance", "reading", "value"}
    ) or fmt == "tramex"
    src_name: Any = "tramex_csv" if is_tramex else "batch_close_json"

    for row in reader:
        if not _row_has_value(row):
            continue
        pin_id = _lookup_alias(row, ("pin_id", "point_id", "id", "tag", "point"))
        if not pin_id:
            raise ValueError(f"CSV ground-truth row missing pin_id/point_id: {row}")
        if pin_id in seen_pins:
            raise ValueError(f"Duplicate ground-truth pin_id {pin_id!r} in {path}")
        seen_pins.add(pin_id)
        zone_id = _lookup_alias(row, ("zone_id", "zone"))
        reading = parse_optional_finite_float(
            _lookup_alias(row, ("reading_pct", "moisture_pct", "tramex_pct", "impedance", "reading", "value")),
            f"{pin_id}.reading", min_val=0.0, max_val=100.0, allow_percent=True,
        )
        raw_cls = _lookup_alias(row, ("classification", "status", "result", "verdict"))
        notes = _lookup_alias(row, ("notes", "comment")) or ""
        raw_cx, raw_cy = _lookup_alias(row, ("cad_x",)), _lookup_alias(row, ("cad_y",))
        if (raw_cx is None) != (raw_cy is None):
            raise ValueError(f"CSV row for {pin_id} must provide both cad_x and cad_y.")
        cad_xy = (
            Point2D(x=parse_finite_float(raw_cx, f"{pin_id}.cad_x"), y=parse_finite_float(raw_cy, f"{pin_id}.cad_y"))
            if raw_cx is not None
            else None
        )
        if raw_cls:
            status = normalize_classification(raw_cls)
        elif reading is not None:
            status = "Wet" if reading >= tramex_wet_pct else "Dry"
        else:
            raise ValueError(f"Row for {pin_id} has neither classification nor numeric reading.")
        resolutions.append(
            PinResolution(
                pin_id=pin_id, zone_id=zone_id, status=status, source=src_name,
                moisture_reading=reading, cad_xy=cad_xy, notes=notes,
            )
        )
    if not resolutions:
        raise ValueError(f"Ground-truth CSV contains zero data rows: {path}")
    return resolutions


def _parse_resolutions_map(raw_res: Any, path: Path, tramex_wet_pct: float) -> list[PinResolution]:
    if not isinstance(raw_res, dict):
        raise ValueError(f"Ground-truth 'resolutions' must be a JSON object in {path}")
    if not raw_res:
        raise ValueError(f"Ground-truth JSON 'resolutions' contains zero entries: {path}")
    out: list[PinResolution] = []
    seen_pins: set[str] = set()
    for pid, val in raw_res.items():
        pid_str = str(pid).strip()
        if not pid_str:
            raise ValueError("Ground-truth resolution key cannot be empty.")
        if pid_str in seen_pins:
            raise ValueError(f"Duplicate ground-truth pin_id {pid_str!r} in {path}")
        seen_pins.add(pid_str)
        if isinstance(val, str):
            out.append(PinResolution(pin_id=pid_str, status=normalize_classification(val), source="batch_close_json"))
        elif isinstance(val, dict):
            label = f"resolutions[{pid_str!r}]"
            status, reading = _resolve_status_or_reading(val, label, tramex_wet_pct)
            out.append(
                PinResolution(
                    pin_id=pid_str,
                    zone_id=require_str(val.get("zone_id"), f"{label}.zone_id"),
                    status=status,
                    source="batch_close_json",
                    moisture_reading=reading,
                    core_photo_ref=require_str(val.get("core_photo_ref"), f"{label}.core_photo_ref"),
                    cad_xy=_extract_json_cad_xy(val, label),
                    notes=require_str(val.get("notes"), f"{label}.notes", default="") or "",
                )
            )
        else:
            raise ValueError(f"Ground-truth resolution for {pid_str!r} must be a string or object, got {type(val).__name__}.")
    return out


def _parse_json_pin_list(data: Any, path: Path, fmt: str, tramex_wet_pct: float) -> list[PinResolution]:
    if isinstance(data, list):
        items = data
        detected_source: Any = "pwa_json" if fmt in ("auto", "pwa") else "batch_close_json"
    elif isinstance(data, dict) and ("taps" in data or "pins" in data):
        items = data.get("taps") if "taps" in data else data.get("pins")
        if not isinstance(items, list):
            raise ValueError(f"Ground-truth taps/pins must be a JSON array in {path}")
        is_pwa = (
            fmt == "pwa"
            or "taps" in data
            or str(data.get("source", "")).lower().startswith("pwa")
            or any(isinstance(i, dict) and "timestamp" in i for i in items)
        )
        detected_source = "pwa_json" if is_pwa else "batch_close_json"
    else:
        raise ValueError(f"Unsupported JSON ground-truth structure in {path}")

    if not items:
        raise ValueError(f"Ground-truth JSON contains zero entries: {path}")

    res_list: list[PinResolution] = []
    seen_pins: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"JSON ground-truth entry must be an object, got {type(item).__name__}")
        raw_pid = next((item[k] for k in ("pin_id", "point_id", "id") if item.get(k) is not None), None)
        if isinstance(raw_pid, bool) or not isinstance(raw_pid, (str, int)):
            raise ValueError(f"JSON ground-truth entry missing pin_id: {item}")
        pid = str(raw_pid).strip()
        if not pid:
            raise ValueError(f"JSON ground-truth entry missing pin_id: {item}")
        if pid in seen_pins:
            raise ValueError(f"Duplicate ground-truth pin_id {pid!r} in {path}")
        seen_pins.add(pid)
        status, reading = _resolve_status_or_reading(item, pid, tramex_wet_pct)
        res_list.append(
            PinResolution(
                pin_id=pid,
                zone_id=require_str(item.get("zone_id"), f"{pid}.zone_id"),
                status=status,
                source=detected_source,
                moisture_reading=reading,
                core_photo_ref=require_str(item.get("core_photo_ref"), f"{pid}.core_photo_ref"),
                cad_xy=_extract_json_cad_xy(item, pid),
                notes=require_str(item.get("notes"), f"{pid}.notes", default="") or "",
            )
        )
    return res_list


def parse_ground_truth(
    path: Path,
    fmt: str = "auto",
    tramex_wet_pct: float = 70.0,
) -> list[PinResolution]:
    """Auto-detect and parse PWA JSON taps, Tramex Meters CSV, or 2-min batch-close JSON/CSV."""
    if not path.is_file():
        raise FileNotFoundError(f"Ground-truth file not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".csv" or fmt == "tramex":
        return _parse_csv_ground_truth(path, fmt, tramex_wet_pct)
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "resolutions" in data:
            return _parse_resolutions_map(data["resolutions"], path, tramex_wet_pct)
        return _parse_json_pin_list(data, path, fmt, tramex_wet_pct)
    raise ValueError(f"Unsupported ground-truth file extension {suffix!r}; expected .csv or .json.")
