"""Pure IEM ASOS CSV parsing and ASTM C1153 weather check computations."""

from __future__ import annotations

import csv
import io
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from astral import LocationInfo
from astral.sun import sun

from decktherm.models import WeatherObservation

SKY_RANK = {"CLR": 0, "FEW": 1, "SCT": 2, "BKN": 3, "OVC": 4, "VV": 5}
KT_TO_MPH = 1.15078
_TZ_SUFFIX_RE = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)


def _parse_float(val: str | None) -> float | None:
    if val is None:
        return None
    s = val.strip()
    if not s or s.upper() == "M":
        return None
    try:
        num = float(s)
    except ValueError:
        return None
    return num if math.isfinite(num) else None


def _dominant_sky_cover(row: dict[str, str], metar: str) -> str | None:
    best_code: str | None = None
    best_rank = -1
    for col in ("skyc1", "skyc2", "skyc3", "skyc4"):
        code = (row.get(col) or "").strip().upper()
        if code in SKY_RANK and SKY_RANK[code] > best_rank:
            best_rank = SKY_RANK[code]
            best_code = code
    if best_code is None and metar:
        for tok in metar.split():
            prefix = tok[:3].upper()
            if prefix in SKY_RANK and SKY_RANK[prefix] > best_rank:
                best_rank = SKY_RANK[prefix]
                best_code = prefix
    return best_code


def parse_iem_csv(csv_text: str) -> list[WeatherObservation]:
    """Parse IEM ASOS CSV rows (`M` missing, `T` trace, knots->mph, `skyc1..4`)."""
    lines = [ln for ln in csv_text.splitlines() if ln.strip() and not ln.startswith("#")]
    if len(lines) < 2:
        return []
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    observations: list[WeatherObservation] = []
    for row in reader:
        valid_raw = (row.get("valid") or "").strip()
        if not valid_raw:
            continue
        ts = valid_raw.replace(" ", "T")
        if not _TZ_SUFFIX_RE.search(ts):
            ts += "Z"
        sknt = _parse_float(row.get("sknt"))
        gust_kt = _parse_float(row.get("gust"))
        p01i_raw = (row.get("p01i") or "").strip().upper()
        if p01i_raw == "T":
            precip_in: float | None = 0.0
            precip_trace = True
        else:
            precip_in = _parse_float(p01i_raw)
            precip_trace = False
        metar = (row.get("metar") or "").strip()
        observations.append(
            WeatherObservation(
                timestamp_utc=ts,
                tmpf=_parse_float(row.get("tmpf")),
                dwpf=_parse_float(row.get("dwpf")),
                relh=_parse_float(row.get("relh")),
                drct=_parse_float(row.get("drct")),
                wind_mph=round(sknt * KT_TO_MPH, 2) if sknt is not None else None,
                gust_mph=round(gust_kt * KT_TO_MPH, 2) if gust_kt is not None else None,
                precip_in=precip_in,
                precip_trace=precip_trace,
                sky_cover=_dominant_sky_cover(row, metar),
                raw_metar=metar,
            )
        )
    return observations


def _parse_obs_utc(obs: WeatherObservation) -> datetime:
    ts = obs.timestamp_utc.replace("Z", "+00:00")
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _check_solar_and_window(
    lat: float,
    lon: float,
    sdate: date,
    tz: ZoneInfo,
    tz_name: str,
    observations: list[WeatherObservation],
    survey_hour_local: int | None,
) -> tuple[datetime | None, datetime | None, dict[str, str], datetime, datetime, dict[str, Any], dict[str, Any]]:
    loc = LocationInfo("Site", "US", tz_name, lat, lon)
    sunrise_dt: datetime | None = None
    sunset_dt: datetime | None = None
    polar_reason: str | None = None
    try:
        solar = sun(loc.observer, date=sdate, tzinfo=tz)
        sunrise_dt, sunset_dt = solar["sunrise"], solar["sunset"]
    except ValueError as exc:
        polar_reason = f"UNABLE_TO_COMPUTE_POLAR: Solar elevation unavailable at ({lat:.2f}, {lon:.2f}): {exc}"

    if sunrise_dt is None or sunset_dt is None:
        if survey_hour_local is not None:
            target_utc = datetime(sdate.year, sdate.month, sdate.day, survey_hour_local, 0, tzinfo=tz).astimezone(timezone.utc)
            eval_start_utc, eval_end_utc = target_utc - timedelta(hours=1), target_utc + timedelta(hours=1)
        else:
            eval_start_utc = datetime(sdate.year, sdate.month, sdate.day, 0, 0, tzinfo=tz).astimezone(timezone.utc)
            eval_end_utc = eval_start_utc + timedelta(hours=24)
        return (
            None, None, {}, eval_start_utc, eval_end_utc,
            {"status": "UNKNOWN", "hours_post_sunset": None, "detail": polar_reason},
            {"status": "UNKNOWN", "clear_or_sct_pct": None, "detail": polar_reason},
        )

    sunset_utc = sunset_dt.astimezone(timezone.utc)
    rec_start_utc = sunset_utc + timedelta(hours=1)
    rec_end_utc = sunset_utc + timedelta(hours=4)
    rec_win = {"start": rec_start_utc.astimezone(tz).isoformat(), "end": rec_end_utc.astimezone(tz).isoformat()}

    if survey_hour_local is not None:
        target_dt = datetime(sdate.year, sdate.month, sdate.day, survey_hour_local, 0, tzinfo=tz)
        if target_dt.astimezone(timezone.utc) < sunrise_dt.astimezone(timezone.utc):
            next_day = sdate + timedelta(days=1)
            target_dt = datetime(next_day.year, next_day.month, next_day.day, survey_hour_local, 0, tzinfo=tz)
        target_utc = target_dt.astimezone(timezone.utc)
        hours_post = round((target_utc - sunset_utc).total_seconds() / 3600.0, 2)
        eval_start_utc, eval_end_utc = target_utc - timedelta(hours=1), target_utc + timedelta(hours=1)
    else:
        hours_post = 2.0
        eval_start_utc, eval_end_utc = rec_start_utc, rec_end_utc

    if 1.0 <= hours_post <= 4.0:
        win_status, win_detail = "PASS", f"Survey time is {hours_post}h post-sunset (within 1-4h ASTM C1153 window)."
    elif 0.5 <= hours_post <= 5.0:
        win_status, win_detail = "WARN", f"Survey time ({hours_post}h post-sunset) is near edge of 1-4h window."
    else:
        win_status, win_detail = "FAIL", f"Survey time ({hours_post}h post-sunset) outside recommended 1-4h window."
    window_check = {"status": win_status, "hours_post_sunset": hours_post, "detail": win_detail}

    day_start = sunrise_dt.astimezone(timezone.utc) + timedelta(hours=1)
    day_end = sunset_utc - timedelta(hours=1)
    day_obs = [o for o in observations if day_start <= _parse_obs_utc(o) <= day_end and o.sky_cover is not None]
    if day_obs:
        clear_count = sum(1 for o in day_obs if o.sky_cover in ("CLR", "FEW", "SCT"))
        clear_pct = round(100.0 * clear_count / len(day_obs), 1)
        solar_status = "PASS" if clear_pct >= 60.0 else ("WARN" if clear_pct >= 30.0 else "FAIL")
        solar_check: dict[str, Any] = {
            "status": solar_status,
            "clear_or_sct_pct": clear_pct,
            "detail": f"{clear_pct}% daytime observations CLR/FEW/SCT ({clear_count}/{len(day_obs)}).",
        }
    else:
        solar_check = {"status": "UNKNOWN", "clear_or_sct_pct": None, "detail": "No daytime sky-cover observations available."}

    return sunrise_dt, sunset_dt, rec_win, eval_start_utc, eval_end_utc, window_check, solar_check


def _check_precip_24h(observations: list[WeatherObservation], eval_start_utc: datetime) -> dict[str, Any]:
    p_start = eval_start_utc - timedelta(hours=24)
    p_obs = [o for o in observations if p_start <= _parse_obs_utc(o) <= eval_start_utc]
    has_precip_data = any(o.precip_in is not None or o.precip_trace for o in p_obs)
    if not has_precip_data:
        return {
            "status": "UNKNOWN",
            "total_in": None,
            "trace_observed": False,
            "detail": "No precipitation gauge observations in prior 24h; verify dry membrane on roof.",
        }
    total_precip = round(sum(o.precip_in or 0.0 for o in p_obs), 3)
    trace_obs = any(o.precip_trace for o in p_obs)
    if total_precip > 0.0:
        status, detail = "FAIL", f"{total_precip:.2f} in precipitation recorded in prior 24h."
    elif trace_obs:
        status, detail = "WARN", "Trace ('T') precipitation observed in prior 24h; verify dry membrane."
    else:
        status, detail = "PASS", "0.00 in precipitation recorded in prior 24h."
    return {"status": status, "total_in": total_precip, "trace_observed": trace_obs, "detail": detail}


def _check_wind_and_dew(
    observations: list[WeatherObservation], eval_start_utc: datetime, eval_end_utc: datetime
) -> tuple[dict[str, Any], dict[str, Any]]:
    win_obs = [o for o in observations if eval_start_utc <= _parse_obs_utc(o) <= eval_end_utc]
    winds = [o.wind_mph for o in win_obs if o.wind_mph is not None]
    gusts = [o.gust_mph for o in win_obs if o.gust_mph is not None]
    max_wind = max(winds) if winds else None
    max_gust = max(gusts) if gusts else None
    if max_wind is None:
        wind_check: dict[str, Any] = {"status": "UNKNOWN", "max_wind_mph": None, "max_gust_mph": None, "detail": "No wind data."}
    elif max_wind > 15.0:
        wind_check = {"status": "FAIL", "max_wind_mph": max_wind, "max_gust_mph": max_gust, "detail": f"Max sustained wind {max_wind} mph exceeds 15 mph ASTM C1153 limit."}
    elif max_gust is not None and max_gust > 15.0:
        wind_check = {"status": "WARN", "max_wind_mph": max_wind, "max_gust_mph": max_gust, "detail": f"Sustained wind {max_wind} mph <= 15 mph, but gusts reached {max_gust} mph."}
    else:
        wind_check = {"status": "PASS", "max_wind_mph": max_wind, "max_gust_mph": max_gust, "detail": f"Max wind {max_wind} mph within 15 mph limit."}

    spreads = [round(o.tmpf - o.dwpf, 2) for o in win_obs if o.tmpf is not None and o.dwpf is not None]
    if not spreads:
        dew_check: dict[str, Any] = {"status": "UNKNOWN", "min_spread_f": None, "detail": "No temp/dewpoint data."}
    else:
        min_spread = min(spreads)
        dew_status = "PASS" if min_spread >= 4.0 else ("WARN" if min_spread > 0.0 else "FAIL")
        dew_check = {"status": dew_status, "min_spread_f": min_spread, "detail": f"Minimum temp/dew-point spread {min_spread} °F."}
    return wind_check, dew_check


def compute_astm_checks(
    lat: float,
    lon: float,
    survey_date_str: str,
    tz_name: str,
    observations: list[WeatherObservation],
    survey_hour_local: int | None = None,
) -> tuple[str | None, str | None, dict[str, str], dict[str, Any]]:
    """Evaluate ASTM C1153 solar, post-sunset window, 24h precip, wind, and dew-point spread."""
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Invalid timezone {tz_name!r}: {exc}") from exc
    sdate = date.fromisoformat(survey_date_str)
    sunrise_dt, sunset_dt, rec_win, eval_start_utc, eval_end_utc, window_check, solar_check = _check_solar_and_window(
        lat, lon, sdate, tz, tz_name, observations, survey_hour_local
    )
    precip_check = _check_precip_24h(observations, eval_start_utc)
    wind_check, dew_check = _check_wind_and_dew(observations, eval_start_utc, eval_end_utc)

    statuses = [c["status"] for c in (solar_check, window_check, precip_check, wind_check, dew_check)]
    if "FAIL" in statuses:
        overall = "FAIL"
    elif "WARN" in statuses:
        overall = "WARN"
    elif all(s == "PASS" for s in statuses):
        overall = "PASS"
    else:
        overall = "WARN"

    checks = {
        "solar_load": solar_check,
        "post_sunset_window": window_check,
        "precip_24h": precip_check,
        "wind_15mph": wind_check,
        "dew_point_spread": dew_check,
        "overall_status": overall,
    }
    return (
        sunrise_dt.isoformat() if sunrise_dt is not None else None,
        sunset_dt.isoformat() if sunset_dt is not None else None,
        rec_win,
        checks,
    )
