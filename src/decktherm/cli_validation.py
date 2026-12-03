"""Reusable input & boundary validators for DeckTherm ASTM CLI and engines."""

from __future__ import annotations

import json
import math
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from decktherm.models import Point2D

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_lat_lon(lat: float, lon: float) -> tuple[float, float]:
    """Validate finite WGS84 latitude [-90, 90] and longitude [-180, 180]."""
    if isinstance(lat, bool) or not isinstance(lat, (int, float)) or not math.isfinite(lat):
        raise ValueError(f"Invalid latitude {lat!r}: must be a finite number in [-90, 90].")
    if isinstance(lon, bool) or not isinstance(lon, (int, float)) or not math.isfinite(lon):
        raise ValueError(f"Invalid longitude {lon!r}: must be a finite number in [-180, 180].")
    lat_f = float(lat)
    lon_f = float(lon)
    if not (-90.0 <= lat_f <= 90.0):
        raise ValueError(f"Latitude {lat_f} out of range [-90.0, 90.0].")
    if not (-180.0 <= lon_f <= 180.0):
        raise ValueError(f"Longitude {lon_f} out of range [-180.0, 180.0].")
    return lat_f, lon_f


def validate_survey_date(survey_date: str) -> str:
    """Validate strict YYYY-MM-DD calendar date string."""
    if not isinstance(survey_date, str):
        raise ValueError(f"Survey date must be a string in YYYY-MM-DD format, got {survey_date!r}.")
    cleaned = survey_date.strip()
    if not _ISO_DATE_RE.fullmatch(cleaned):
        raise ValueError(f"Invalid survey date {survey_date!r}: expected YYYY-MM-DD format.")
    try:
        date.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid calendar survey date {survey_date!r}: {exc}") from exc
    return cleaned


def validate_survey_hour(survey_hour: int | None) -> int | None:
    """Validate optional local survey hour (integer 0..23)."""
    if survey_hour is None:
        return None
    if isinstance(survey_hour, bool) or not isinstance(survey_hour, int):
        raise ValueError(f"Invalid survey hour {survey_hour!r}: must be an integer in [0, 23].")
    if not (0 <= survey_hour <= 23):
        raise ValueError(f"Survey hour {survey_hour} out of range [0, 23].")
    return survey_hour


def validate_finite_positive(value: float, name: str) -> float:
    """Validate that a numeric parameter is finite and strictly > 0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Invalid {name} {value!r}: must be a finite positive number.")
    val_f = float(value)
    if val_f <= 0.0:
        raise ValueError(f"Invalid {name} {val_f}: must be > 0.")
    return val_f


def validate_range(
    value: float,
    name: str,
    min_val: float,
    max_val: float,
    *,
    min_inclusive: bool = True,
    max_inclusive: bool = True,
) -> float:
    """Validate that a numeric parameter is finite and within configured bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Invalid {name} {value!r}: must be a finite number.")
    val_f = float(value)
    low_ok = val_f >= min_val if min_inclusive else val_f > min_val
    high_ok = val_f <= max_val if max_inclusive else val_f < max_val
    if not (low_ok and high_ok):
        lb = "[" if min_inclusive else "("
        rb = "]" if max_inclusive else ")"
        raise ValueError(f"Invalid {name} {val_f}: must be in {lb}{min_val}, {max_val}{rb}.")
    return val_f


def parse_xy_pair(raw: str) -> Point2D:
    """Parse 'x,y' CLI coordinate pairs and reject non-numeric or NaN/Inf values."""
    if not isinstance(raw, str):
        raise ValueError(f"Expected 'x,y' coordinate pair string, got {raw!r}")
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Expected 'x,y' coordinate pair, got {raw!r}")
    try:
        x_val = float(parts[0])
        y_val = float(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid numeric coordinate pair {raw!r}") from exc
    if not (math.isfinite(x_val) and math.isfinite(y_val)):
        raise ValueError(f"Coordinate pair {raw!r} must contain finite numbers.")
    return Point2D(x=x_val, y=y_val)


def parse_finite_float(
    value: Any,
    name: str,
    *,
    min_val: float | None = None,
    max_val: float | None = None,
    min_inclusive: bool = True,
    max_inclusive: bool = True,
    allow_percent: bool = False,
) -> float:
    """Strictly parse int/float/numeric-string into a finite float, rejecting bool/dict/list/NaN/Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"Invalid {name} {value!r}: expected finite number, got {type(value).__name__}.")
    if isinstance(value, str):
        s = value.strip()
        if allow_percent and s.endswith("%"):
            s = s[:-1].strip()
        if not s:
            raise ValueError(f"Invalid {name} {value!r}: empty string is not a number.")
        try:
            val_f = float(s)
        except ValueError as exc:
            raise ValueError(f"Invalid {name} {value!r}: expected finite number.") from exc
    else:
        val_f = float(value)
    if not math.isfinite(val_f):
        raise ValueError(f"Invalid {name} {value!r}: must be a finite number.")
    if min_val is not None:
        if not (val_f >= min_val if min_inclusive else val_f > min_val):
            lb = "[" if min_inclusive else "("
            rb = "]" if max_inclusive else ")"
            hi = max_val if max_val is not None else "inf"
            raise ValueError(f"Invalid {name} {val_f}: must be in {lb}{min_val}, {hi}{rb}.")
    if max_val is not None:
        if not (val_f <= max_val if max_inclusive else val_f < max_val):
            lb = "[" if min_inclusive else "("
            rb = "]" if max_inclusive else ")"
            lo = min_val if min_val is not None else "-inf"
            raise ValueError(f"Invalid {name} {val_f}: must be in {lb}{lo}, {max_val}{rb}.")
    return val_f


def parse_optional_finite_float(value: Any, name: str, **kwargs: Any) -> float | None:
    """Parse an optional numeric value or return None when value is None."""
    if value is None:
        return None
    return parse_finite_float(value, name, **kwargs)


def parse_strict_int(value: Any, name: str, *, min_val: int | None = None) -> int:
    """Strictly parse int or integer string, rejecting bool/float/list/dict."""
    if isinstance(value, bool) or isinstance(value, float) or not isinstance(value, (int, str)):
        raise ValueError(f"Invalid {name} {value!r}: expected integer, got {type(value).__name__}.")
    if isinstance(value, str):
        s = value.strip()
        if not re.fullmatch(r"[+-]?\d+", s):
            raise ValueError(f"Invalid {name} {value!r}: expected integer.")
        val_i = int(s)
    else:
        val_i = value
    if min_val is not None and val_i < min_val:
        raise ValueError(f"Invalid {name} {val_i}: must be >= {min_val}.")
    return val_i


def parse_point2d_seq(raw: Any, name: str) -> Point2D:
    """Validate and parse a 2-element coordinate sequence [x, y] into finite Point2D."""
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise ValueError(f"Invalid {name}: expected [x, y] coordinate pair, got {raw!r}.")
    return Point2D(
        x=parse_finite_float(raw[0], f"{name}[0]"),
        y=parse_finite_float(raw[1], f"{name}[1]"),
    )


def require_str(value: Any, name: str, *, default: str | None = None) -> str | None:
    """Ensure optional value is None (returning default) or a str (rejecting non-strings)."""
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"Invalid {name}: expected string, got {type(value).__name__}.")
    return value


def validate_out_dir(out_dir: Path) -> Path:
    """Ensure out_dir is creatable and writable before performing network or heavy work."""
    if out_dir.exists() and not out_dir.is_dir():
        raise NotADirectoryError(f"Output path exists and is not a directory: {out_dir}")
    for parent in out_dir.parents:
        if parent.exists() and not parent.is_dir():
            raise NotADirectoryError(f"Output parent path is not a directory: {parent}")
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=out_dir, prefix=".decktherm_probe_", delete=True):
        pass
    return out_dir


def load_on_roof_json(path: Path) -> dict[str, Any]:
    """Load and validate an optional on-roof weather JSON object."""
    if not path.is_file():
        raise FileNotFoundError(f"On-roof weather JSON file not found: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"On-roof weather JSON must be a JSON object: {path}")
    for key in ("ambient_temp_f", "dew_point_f", "wind_speed_mph"):
        if key in data and data[key] is not None and data[key] != "":
            val = parse_finite_float(data[key], f"on_roof.{key}")
            if key == "wind_speed_mph" and val < 0.0:
                raise ValueError("Invalid on_roof.wind_speed_mph: must be >= 0.")
            data[key] = val
    for key in ("surface_dryness", "notes"):
        if key in data and data[key] is not None and not isinstance(data[key], str):
            raise ValueError(f"Invalid on_roof.{key}: expected string, got {type(data[key]).__name__}.")
    return data
