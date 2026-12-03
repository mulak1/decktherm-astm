"""Keyless NWS + IEM ASOS weather client & ASTM C1153 environmental checker."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import certifi
import requests
from astral import LocationInfo
from astral.sun import sun

from decktherm.models import WeatherFetchError, WeatherObservation, WeatherSummary

USER_AGENT = "DeckThermASTM/0.1 (support@decktherm.io)"
EXCLUDED_PROVIDERS = {"HADS", "APRSWXNET", "CA-HYDRO", "CWOP", "COOP", "NOS-NWLON"}
SKY_RANK = {"CLR": 0, "FEW": 1, "SCT": 2, "BKN": 3, "OVC": 4, "VV": 5}
KT_TO_MPH = 1.15078


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def _bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return round((math.degrees(math.atan2(y, x)) + 360.0) % 360.0, 1)


def _create_session() -> requests.Session:
    session = requests.Session()
    session.verify = certifi.where()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json,text/csv,*/*"})
    return session


def _get_with_retry(
    session: requests.Session, url: str, params: dict[str, Any] | None = None
) -> requests.Response:
    """GET with backoff on transient 429/5xx responses."""
    delays = [1.5, 3.0]
    last_exc: Exception | None = None
    for attempt in range(len(delays) + 1):
        try:
            resp = session.get(url, params=params, timeout=15)
            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt < len(delays):
                    retry_after = resp.headers.get("Retry-After")
                    wait = min(float(retry_after), 10.0) if retry_after and retry_after.isdigit() else delays[attempt]
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < len(delays):
                time.sleep(delays[attempt])
            else:
                raise
    assert last_exc is not None
    raise last_exc


def select_asos_stations(
    stations_geojson: dict[str, Any], lat: float, lon: float
) -> list[dict[str, Any]]:
    """Filter NWS stations strictly to 4-char ICAO ASOS/AWOS stations (no HADS/hydro)."""
    tier1: list[dict[str, Any]] = []
    tier2: list[dict[str, Any]] = []

    for feat in stations_geojson.get("features", []):
        props = feat.get("properties", {})
        sid = str(props.get("stationIdentifier") or "").strip().upper()
        provider = str(props.get("provider") or "").strip()
        prov_up = provider.upper()
        if not sid or prov_up in EXCLUDED_PROVIDERS:
            continue

        coords = (feat.get("geometry") or {}).get("coordinates") or []
        st_lon = float(coords[0]) if len(coords) >= 2 else None
        st_lat = float(coords[1]) if len(coords) >= 2 else None
        dist_val = (props.get("distance") or {}).get("value")
        if dist_val is not None:
            dist_m = float(dist_val)
        elif st_lat is not None and st_lon is not None:
            dist_m = _haversine_m(lat, lon, st_lat, st_lon)
        else:
            dist_m = float("inf")

        bearing = (
            _bearing_deg(lat, lon, st_lat, st_lon)
            if st_lat is not None and st_lon is not None
            else None
        )
        entry = {
            "station_id": sid,
            "station_name": str(props.get("name") or sid),
            "provider": provider,
            "distance_m": round(dist_m, 1),
            "bearing_deg": bearing,
        }
        if ("ASOS" in prov_up or "AWOS" in prov_up) and re.match(r"^[A-Z0-9]{4}$", sid):
            tier1.append(entry)
        elif prov_up in ("OTHER-MTR", "") and re.match(r"^[KPCT][A-Z0-9]{3}$", sid):
            tier2.append(entry)

    tier1.sort(key=lambda item: item["distance_m"])
    tier2.sort(key=lambda item: item["distance_m"])
    return tier1 + tier2


def _parse_float(val: str | None) -> float | None:
    if val is None:
        return None
    s = val.strip()
    if not s or s.upper() == "M":
        return None
    try:
        return float(s)
    except ValueError:
        return None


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
        if not ts.endswith("Z") and "+" not in ts:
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


def compute_astm_checks(
    lat: float,
    lon: float,
    survey_date_str: str,
    tz_name: str,
    observations: list[WeatherObservation],
    survey_hour_local: int | None = None,
) -> tuple[str | None, str | None, dict[str, str], dict[str, Any]]:
    """Evaluate ASTM C1153 solar, post-sunset window, 24h precip, wind, and dew-point spread."""
    tz = ZoneInfo(tz_name)
    sdate = date.fromisoformat(survey_date_str)
    loc = LocationInfo("Site", "US", tz_name, lat, lon)
    solar = sun(loc.observer, date=sdate, tzinfo=tz)
    sunrise_dt = solar["sunrise"]
    sunset_dt = solar["sunset"]

    rec_start = sunset_dt + timedelta(hours=1)
    rec_end = sunset_dt + timedelta(hours=4)
    if survey_hour_local is not None:
        target_dt = datetime(sdate.year, sdate.month, sdate.day, survey_hour_local, 0, tzinfo=tz)
        if target_dt < sunrise_dt:
            target_dt += timedelta(days=1)
        hours_post = round((target_dt - sunset_dt).total_seconds() / 3600.0, 2)
        eval_start = target_dt - timedelta(hours=1)
        eval_end = target_dt + timedelta(hours=1)
    else:
        hours_post = 2.0
        eval_start = rec_start
        eval_end = rec_end

    if 1.0 <= hours_post <= 4.0:
        window_check = {
            "status": "PASS",
            "hours_post_sunset": hours_post,
            "detail": f"Survey time is {hours_post}h post-sunset (within 1-4h ASTM C1153 window).",
        }
    elif 0.5 <= hours_post <= 5.0:
        window_check = {
            "status": "WARN",
            "hours_post_sunset": hours_post,
            "detail": f"Survey time ({hours_post}h post-sunset) is near edge of 1-4h window.",
        }
    else:
        window_check = {
            "status": "FAIL",
            "hours_post_sunset": hours_post,
            "detail": f"Survey time ({hours_post}h post-sunset) outside recommended 1-4h window.",
        }

    # Daytime solar load: [sunrise + 1h, sunset - 1h]
    day_start = (sunrise_dt + timedelta(hours=1)).astimezone(timezone.utc)
    day_end = (sunset_dt - timedelta(hours=1)).astimezone(timezone.utc)
    day_obs = [
        o for o in observations if day_start <= _parse_obs_utc(o) <= day_end and o.sky_cover is not None
    ]
    if day_obs:
        clear_count = sum(1 for o in day_obs if o.sky_cover in ("CLR", "FEW", "SCT"))
        clear_pct = round(100.0 * clear_count / len(day_obs), 1)
        solar_status = "PASS" if clear_pct >= 60.0 else ("WARN" if clear_pct >= 30.0 else "FAIL")
        solar_check = {
            "status": solar_status,
            "clear_or_sct_pct": clear_pct,
            "detail": f"{clear_pct}% daytime observations CLR/FEW/SCT ({clear_count}/{len(day_obs)}).",
        }
    else:
        solar_check = {
            "status": "UNKNOWN",
            "clear_or_sct_pct": None,
            "detail": "No daytime sky-cover observations available.",
        }

    # 24h precip prior to survey window
    p_end = eval_start.astimezone(timezone.utc)
    p_start = p_end - timedelta(hours=24)
    p_obs = [o for o in observations if p_start <= _parse_obs_utc(o) <= p_end]
    total_precip = round(sum(o.precip_in or 0.0 for o in p_obs), 3)
    trace_obs = any(o.precip_trace for o in p_obs)
    if total_precip > 0.0:
        precip_status = "FAIL"
        precip_detail = f"{total_precip:.2f} in precipitation recorded in prior 24h."
    elif trace_obs:
        precip_status = "WARN"
        precip_detail = "Trace ('T') precipitation observed in prior 24h; verify dry membrane."
    else:
        precip_status = "PASS"
        precip_detail = "0.00 in precipitation recorded in prior 24h."
    precip_check = {
        "status": precip_status,
        "total_in": total_precip,
        "trace_observed": trace_obs,
        "detail": precip_detail,
    }

    # Wind <= 15 mph & dew-point spread in survey window
    w_start = eval_start.astimezone(timezone.utc)
    w_end = eval_end.astimezone(timezone.utc)
    win_obs = [o for o in observations if w_start <= _parse_obs_utc(o) <= w_end]
    winds = [o.wind_mph for o in win_obs if o.wind_mph is not None]
    gusts = [o.gust_mph for o in win_obs if o.gust_mph is not None]
    max_wind = max(winds) if winds else None
    max_gust = max(gusts) if gusts else None
    if max_wind is None:
        wind_check = {"status": "UNKNOWN", "max_wind_mph": None, "max_gust_mph": None, "detail": "No wind data."}
    elif max_wind > 15.0:
        wind_check = {
            "status": "FAIL",
            "max_wind_mph": max_wind,
            "max_gust_mph": max_gust,
            "detail": f"Max sustained wind {max_wind} mph exceeds 15 mph ASTM C1153 limit.",
        }
    elif max_gust is not None and max_gust > 15.0:
        wind_check = {
            "status": "WARN",
            "max_wind_mph": max_wind,
            "max_gust_mph": max_gust,
            "detail": f"Sustained wind {max_wind} mph <= 15 mph, but gusts reached {max_gust} mph.",
        }
    else:
        wind_check = {
            "status": "PASS",
            "max_wind_mph": max_wind,
            "max_gust_mph": max_gust,
            "detail": f"Max wind {max_wind} mph within 15 mph limit.",
        }

    spreads = [round(o.tmpf - o.dwpf, 2) for o in win_obs if o.tmpf is not None and o.dwpf is not None]
    if not spreads:
        dew_check = {"status": "UNKNOWN", "min_spread_f": None, "detail": "No temp/dewpoint data."}
    else:
        min_spread = min(spreads)
        dew_status = "PASS" if min_spread >= 4.0 else ("WARN" if min_spread > 0.0 else "FAIL")
        dew_check = {
            "status": dew_status,
            "min_spread_f": min_spread,
            "detail": f"Minimum temp/dew-point spread {min_spread} °F.",
        }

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
    rec_win = {"start": rec_start.isoformat(), "end": rec_end.isoformat()}
    return sunrise_dt.isoformat(), sunset_dt.isoformat(), rec_win, checks


def _build_fallback_summary(lat: float, lon: float, survey_date: str, reason: str) -> WeatherSummary:
    return WeatherSummary(
        source_label="Nearest Station Reference (Unavailable — Enter On-Roof Measurements)",
        fetch_status="FALLBACK_OFFLINE",
        station_id="UNAVAILABLE",
        station_name=f"Offline fallback ({reason})",
        distance_m=None,
        timezone="UTC",
        survey_date=survey_date,
        astm_checks={"overall_status": "VERIFY_ON_ROOF", "detail": reason},
    )


def fetch_weather_summary(
    lat: float,
    lon: float,
    survey_date: str,
    offline_weather_path: Path | None = None,
    survey_hour_local: int | None = None,
    allow_fallback: bool = True,
) -> WeatherSummary:
    """Fetch nearest NWS+IEM ASOS station weather log or parse an offline mock bundle."""
    if offline_weather_path is not None:
        raw = json.loads(offline_weather_path.read_text(encoding="utf-8"))
        if "station_id" in raw and "astm_checks" in raw and "nws_stations" not in raw:
            return WeatherSummary.model_validate(raw)

        # Raw NWS + IEM fixture bundle -> exercise full station filtering & CSV parser
        pts = raw["nws_points"]
        tz_name = str(pts.get("properties", {}).get("timeZone") or raw.get("timezone") or "UTC")
        candidates = select_asos_stations(raw["nws_stations"], lat, lon)
        if not candidates:
            raise WeatherFetchError("No valid ASOS/AWOS station found in offline fixture.")
        chosen = candidates[0]
        csv_text = raw.get("iem_csv") or (raw.get("iem_csv_by_station") or {}).get(
            chosen["station_id"], ""
        )
        obs = parse_iem_csv(csv_text)
        sunrise, sunset, rec_win, checks = compute_astm_checks(
            lat, lon, survey_date, tz_name, obs, survey_hour_local
        )
        return WeatherSummary(
            source_label="Nearest Station Reference",
            fetch_status="OFFLINE_FIXTURE",
            station_id=chosen["station_id"],
            station_name=chosen["station_name"],
            distance_m=chosen["distance_m"],
            bearing_deg=chosen["bearing_deg"],
            timezone=tz_name,
            survey_date=survey_date,
            sunrise_local=sunrise,
            sunset_local=sunset,
            recommended_window_local=rec_win,
            observations=obs,
            astm_checks=checks,
        )

    session = _create_session()
    try:
        pts_resp = _get_with_retry(session, f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}")
        pts_json = pts_resp.json()
        props = pts_json.get("properties", {})
        stations_url = props["observationStations"]
        tz_name = str(props.get("timeZone") or "UTC")

        st_resp = _get_with_retry(session, stations_url)
        candidates = select_asos_stations(st_resp.json(), lat, lon)
        if not candidates:
            raise WeatherFetchError("No 4-char ICAO ASOS/AWOS stations found near site.")

        sdate = date.fromisoformat(survey_date)
        d1 = sdate - timedelta(days=2)
        d2 = sdate + timedelta(days=2)

        chosen: dict[str, Any] | None = None
        obs: list[WeatherObservation] = []
        for cand in candidates[:3]:
            params = {
                "station": cand["station_id"],
                "data": [
                    "tmpf", "dwpf", "relh", "drct", "sknt", "gust",
                    "p01i", "skyc1", "skyc2", "skyc3", "skyc4", "vsby", "metar",
                ],
                "year1": d1.year, "month1": d1.month, "day1": d1.day,
                "year2": d2.year, "month2": d2.month, "day2": d2.day,
                "tz": "Etc/UTC",
                "format": "onlycomma",
                "report_type": ["3", "4"],
                "missing": "M",
                "trace": "T",
                "direct": "no",
            }
            iem_resp = _get_with_retry(
                session, "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py", params=params
            )
            parsed = parse_iem_csv(iem_resp.text)
            if parsed:
                chosen = cand
                obs = parsed
                break

        if chosen is None:
            raise WeatherFetchError("ASOS candidates returned zero METAR/SPECI observations.")

        sunrise, sunset, rec_win, checks = compute_astm_checks(
            lat, lon, survey_date, tz_name, obs, survey_hour_local
        )
        return WeatherSummary(
            source_label="Nearest Station Reference",
            fetch_status="LIVE_NWS_IEM",
            station_id=chosen["station_id"],
            station_name=chosen["station_name"],
            distance_m=chosen["distance_m"],
            bearing_deg=chosen["bearing_deg"],
            timezone=tz_name,
            survey_date=survey_date,
            sunrise_local=sunrise,
            sunset_local=sunset,
            recommended_window_local=rec_win,
            observations=obs,
            astm_checks=checks,
        )
    except Exception as exc:
        if not allow_fallback:
            raise WeatherFetchError(f"Weather fetch failed: {exc}") from exc
        return _build_fallback_summary(lat, lon, survey_date, str(exc))
