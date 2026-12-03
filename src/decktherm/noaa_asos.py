"""Keyless NWS + IEM ASOS weather client & ASTM C1153 environmental checker."""

from __future__ import annotations

import json
import math
import re
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import certifi
import requests

from decktherm.cli_validation import (
    parse_finite_float,
    validate_lat_lon,
    validate_survey_date,
    validate_survey_hour,
)
from decktherm.models import WeatherFetchError, WeatherObservation, WeatherSummary
from decktherm.weather_checks import compute_astm_checks, parse_iem_csv

__all__ = ["EXCLUDED_PROVIDERS", "fetch_weather_summary", "parse_iem_csv", "select_asos_stations"]

USER_AGENT = "DeckThermASTM/0.1 (mulak1@gmail.com)"
EXCLUDED_PROVIDERS = {"HADS", "APRSWXNET", "CA-HYDRO", "CWOP", "COOP", "NOS-NWLON"}
ALLOWED_NWS_HOSTS = {"api.weather.gov"}
ALLOWED_IEM_HOSTS = {"mesonet.agron.iastate.edu"}

# Approximate provincial anchors (network, center_lat, center_lon, fallback_tz) for Canada IEM ASOS
_CA_IEM_NETWORKS: tuple[tuple[str, float, float, str], ...] = (
    ("CA_BC_ASOS", 52.0, -125.0, "America/Vancouver"),
    ("CA_AB_ASOS", 53.5, -114.0, "America/Edmonton"),
    ("CA_SK_ASOS", 52.0, -106.0, "America/Regina"),
    ("CA_MB_ASOS", 52.0, -98.0, "America/Winnipeg"),
    ("CA_ON_ASOS", 46.0, -82.0, "America/Toronto"),
    ("CA_QC_ASOS", 47.0, -72.0, "America/Toronto"),
    ("CA_NB_ASOS", 46.5, -66.0, "America/Moncton"),
    ("CA_NS_ASOS", 45.0, -63.5, "America/Halifax"),
    ("CA_PE_ASOS", 46.3, -63.2, "America/Halifax"),
    ("CA_NL_ASOS", 49.0, -56.0, "America/St_Johns"),
    ("CA_YT_ASOS", 63.0, -135.0, "America/Whitehorse"),
    ("CA_NT_ASOS", 64.0, -116.0, "America/Yellowknife"),
    ("CA_NU_ASOS", 65.0, -90.0, "America/Rankin_Inlet"),
)


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(math.sqrt(min(1.0, max(0.0, a))))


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


def _validate_allowed_https_url(url: str, allowed_hosts: set[str]) -> None:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in allowed_hosts:
        raise WeatherFetchError(f"Disallowed weather URL {url!r}; permitted hosts: {sorted(allowed_hosts)}")


def _get_with_retry(
    session: requests.Session,
    url: str,
    params: dict[str, Any] | None = None,
    allowed_hosts: set[str] | None = None,
) -> requests.Response:
    """HTTPS GET with backoff strictly on transient 429/5xx/network errors (never retrying 4xx)."""
    if allowed_hosts is not None:
        _validate_allowed_https_url(url, allowed_hosts)
    delays = [1.5, 3.0]
    last_exc: Exception | None = None
    for attempt in range(len(delays) + 1):
        try:
            cur_url = url
            cur_params = params
            resp: requests.Response | None = None
            for _ in range(5):
                resp = session.get(cur_url, params=cur_params, timeout=15, allow_redirects=False)
                if 300 <= resp.status_code < 400 and resp.headers.get("Location"):
                    next_url = urljoin(cur_url, resp.headers["Location"])
                    resp.close()
                    if allowed_hosts is not None:
                        _validate_allowed_https_url(next_url, allowed_hosts)
                    cur_url = next_url
                    cur_params = None
                    continue
                break
            assert resp is not None
            if 300 <= resp.status_code < 400:
                resp.close()
                raise WeatherFetchError(f"Too many redirects for {url}")
            if resp.status_code in (429, 500, 502, 503, 504):
                if attempt < len(delays):
                    retry_after = resp.headers.get("Retry-After")
                    wait = min(float(retry_after), 10.0) if retry_after and retry_after.isdigit() else delays[attempt]
                    resp.close()
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
            resp.raise_for_status()
            return resp
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else None
            if status is not None and 400 <= status < 500 and status != 429:
                raise
            last_exc = exc
            if attempt < len(delays):
                time.sleep(delays[attempt])
            else:
                raise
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
    if not isinstance(stations_geojson, dict):
        raise WeatherFetchError("NWS stations GeoJSON must be a JSON object.")
    features = stations_geojson.get("features")
    if not isinstance(features, list):
        raise WeatherFetchError("NWS stations GeoJSON 'features' must be a JSON array.")

    tier1: list[dict[str, Any]] = []
    tier2: list[dict[str, Any]] = []

    for feat in features:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties")
        if not isinstance(props, dict):
            continue
        sid = str(props.get("stationIdentifier") or "").strip().upper()
        provider = str(props.get("provider") or "").strip()
        prov_up = provider.upper()
        if not sid or prov_up in EXCLUDED_PROVIDERS:
            continue

        geom = feat.get("geometry")
        if geom is not None and not isinstance(geom, dict):
            raise WeatherFetchError(f"NWS station {sid} 'geometry' must be a JSON object.")
        coords = geom.get("coordinates") if isinstance(geom, dict) else None
        st_lon: float | None = None
        st_lat: float | None = None
        if coords is not None:
            if not isinstance(coords, list) or len(coords) == 1:
                raise WeatherFetchError(f"NWS station {sid} 'geometry.coordinates' must be [lon, lat].")
            if len(coords) >= 2:
                st_lon = parse_finite_float(coords[0], f"station[{sid}].coordinates[0]", min_val=-180.0, max_val=180.0)
                st_lat = parse_finite_float(coords[1], f"station[{sid}].coordinates[1]", min_val=-90.0, max_val=90.0)

        dist_obj = props.get("distance")
        if dist_obj is not None and not isinstance(dist_obj, dict):
            raise WeatherFetchError(f"NWS station {sid} 'distance' must be a JSON object.")
        dist_val = dist_obj.get("value") if isinstance(dist_obj, dict) else None
        if dist_val is not None:
            dist_m: float | None = round(parse_finite_float(dist_val, f"station[{sid}].distance.value", min_val=0.0), 1)
        elif st_lat is not None and st_lon is not None:
            dist_m = round(_haversine_m(lat, lon, st_lat, st_lon), 1)
        else:
            dist_m = None

        bearing = _bearing_deg(lat, lon, st_lat, st_lon) if (st_lat is not None and st_lon is not None) else None
        entry = {
            "station_id": sid,
            "station_name": str(props.get("name") or sid),
            "provider": provider,
            "distance_m": dist_m,
            "bearing_deg": bearing,
        }
        if ("ASOS" in prov_up or "AWOS" in prov_up) and re.match(r"^[A-Z0-9]{4}$", sid):
            tier1.append(entry)
        elif prov_up in ("OTHER-MTR", "") and re.match(r"^[KPCT][A-Z0-9]{3}$", sid):
            tier2.append(entry)

    tier1.sort(key=lambda item: (item["distance_m"] is None, item["distance_m"] or 0.0))
    tier2.sort(key=lambda item: (item["distance_m"] is None, item["distance_m"] or 0.0))
    return tier1 + tier2


def _select_canadian_iem_candidates(
    session: requests.Session, lat: float, lon: float
) -> tuple[list[dict[str, Any]], str]:
    """Resolve nearest Canadian ICAO ASOS stations via IEM GeoJSON when NWS returns 404."""
    ranked = sorted(_CA_IEM_NETWORKS, key=lambda n: _haversine_m(lat, lon, n[1], n[2]))
    candidates: list[dict[str, Any]] = []
    fallback_tz = ranked[0][3]
    for net, _, _, net_tz in ranked[:2]:
        url = f"https://mesonet.agron.iastate.edu/geojson/network/{net}.geojson"
        resp = _get_with_retry(session, url, allowed_hosts=ALLOWED_IEM_HOSTS)
        data = resp.json()
        for feat in (data.get("features") or []) if isinstance(data, dict) else []:
            if not isinstance(feat, dict):
                continue
            props = feat.get("properties")
            geom = feat.get("geometry")
            if not isinstance(props, dict) or not isinstance(geom, dict):
                continue
            coords = geom.get("coordinates")
            sid = str(props.get("sid") or feat.get("id") or "").strip().upper()
            if not props.get("online") or not re.match(r"^C[A-Z0-9]{3}$", sid) or not isinstance(coords, list) or len(coords) < 2:
                continue
            try:
                st_lon = parse_finite_float(coords[0], f"ca_station[{sid}].lon", min_val=-180.0, max_val=180.0)
                st_lat = parse_finite_float(coords[1], f"ca_station[{sid}].lat", min_val=-90.0, max_val=90.0)
            except (TypeError, ValueError):
                continue
            dist_m = round(_haversine_m(lat, lon, st_lat, st_lon), 1)
            candidates.append({
                "station_id": sid,
                "station_name": str(props.get("sname") or sid),
                "provider": net,
                "distance_m": dist_m,
                "bearing_deg": _bearing_deg(lat, lon, st_lat, st_lon),
                "tzname": str(props.get("tzname") or net_tz),
            })
    candidates.sort(key=lambda item: item["distance_m"])
    tz_name = candidates[0]["tzname"] if candidates else fallback_tz
    return candidates, tz_name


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


def _load_offline_weather(
    offline_weather_path: Path, lat: float, lon: float, survey_date: str, survey_hour_local: int | None
) -> WeatherSummary:
    if not offline_weather_path.is_file():
        raise FileNotFoundError(f"Offline weather file not found: {offline_weather_path}")
    raw = json.loads(offline_weather_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Offline weather JSON must be a JSON object: {offline_weather_path}")
    if "station_id" in raw and "astm_checks" in raw and "nws_stations" not in raw:
        return WeatherSummary.model_validate(raw)

    pts, stations = raw.get("nws_points"), raw.get("nws_stations")
    if not isinstance(pts, dict) or not isinstance(stations, dict):
        raise ValueError(f"Offline weather fixture must include 'nws_points' and 'nws_stations': {offline_weather_path}")
    pts_props = pts.get("properties")
    if not isinstance(pts_props, dict):
        raise ValueError(f"Offline weather 'nws_points.properties' must be a JSON object: {offline_weather_path}")
    if not isinstance(stations.get("features"), list):
        raise ValueError(f"Offline weather 'nws_stations.features' must be a JSON array: {offline_weather_path}")
    tz_raw = pts_props.get("timeZone") or raw.get("timezone") or "UTC"
    if not isinstance(tz_raw, str):
        raise ValueError(f"Offline weather timezone must be a string, got {type(tz_raw).__name__}.")
    tz_name = tz_raw.strip() or "UTC"
    candidates = select_asos_stations(stations, lat, lon)
    if not candidates:
        raise WeatherFetchError("No valid ASOS/AWOS station found in offline fixture.")
    chosen = candidates[0]
    by_station = raw.get("iem_csv_by_station")
    if by_station is not None and not isinstance(by_station, dict):
        raise ValueError(f"Offline weather 'iem_csv_by_station' must be a JSON object: {offline_weather_path}")
    csv_raw = raw.get("iem_csv") if raw.get("iem_csv") is not None else (by_station or {}).get(chosen["station_id"], "")
    if not isinstance(csv_raw, str):
        raise ValueError(f"Offline weather IEM CSV payload must be a string: {offline_weather_path}")
    obs = parse_iem_csv(csv_raw)
    sunrise, sunset, rec_win, checks = compute_astm_checks(lat, lon, survey_date, tz_name, obs, survey_hour_local)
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


def fetch_weather_summary(
    lat: float,
    lon: float,
    survey_date: str,
    offline_weather_path: Path | None = None,
    survey_hour_local: int | None = None,
    allow_fallback: bool = True,
) -> WeatherSummary:
    """Fetch nearest NWS+IEM ASOS (or Canadian IEM ASOS) weather log or parse an offline bundle."""
    lat, lon = validate_lat_lon(lat, lon)
    survey_date = validate_survey_date(survey_date)
    validate_survey_hour(survey_hour_local)

    if offline_weather_path is not None:
        return _load_offline_weather(offline_weather_path, lat, lon, survey_date, survey_hour_local)

    with _create_session() as session:
        try:
            candidates: list[dict[str, Any]] = []
            tz_name = "UTC"
            fetch_status = "LIVE_NWS_IEM"
            try:
                pts_resp = _get_with_retry(
                    session, f"https://api.weather.gov/points/{lat:.4f},{lon:.4f}", allowed_hosts=ALLOWED_NWS_HOSTS
                )
                pts_json = pts_resp.json()
                if not isinstance(pts_json, dict) or not isinstance(pts_json.get("properties"), dict):
                    raise WeatherFetchError("NWS points response missing valid 'properties' object.")
                props = pts_json["properties"]
                stations_url = props.get("observationStations")
                if not isinstance(stations_url, str) or not stations_url:
                    raise WeatherFetchError("NWS points response missing 'observationStations' URL.")
                _validate_allowed_https_url(stations_url, ALLOWED_NWS_HOSTS)
                tz_name = str(props.get("timeZone") or "UTC")
                st_resp = _get_with_retry(session, stations_url, allowed_hosts=ALLOWED_NWS_HOSTS)
                candidates = select_asos_stations(st_resp.json(), lat, lon)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else None
                if status == 404 and 41.6 <= lat <= 83.5 and -141.0 <= lon <= -52.0:
                    candidates, tz_name = _select_canadian_iem_candidates(session, lat, lon)
                    fetch_status = "LIVE_IEM_CA"
                else:
                    raise

            if not candidates:
                raise WeatherFetchError("No 4-char ICAO ASOS/AWOS stations found near site.")

            sdate = date.fromisoformat(survey_date)
            d1, d2 = sdate - timedelta(days=2), sdate + timedelta(days=2)
            chosen: dict[str, Any] | None = None
            obs: list[WeatherObservation] = []
            for cand in candidates[:3]:
                params = {
                    "station": cand["station_id"],
                    "data": ["tmpf", "dwpf", "relh", "drct", "sknt", "gust", "p01i", "skyc1", "skyc2", "skyc3", "skyc4", "vsby", "metar"],
                    "year1": d1.year, "month1": d1.month, "day1": d1.day,
                    "year2": d2.year, "month2": d2.month, "day2": d2.day,
                    "tz": "Etc/UTC", "format": "onlycomma", "report_type": ["3", "4"],
                    "missing": "M", "trace": "T", "direct": "no",
                }
                iem_resp = _get_with_retry(
                    session,
                    "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py",
                    params=params,
                    allowed_hosts=ALLOWED_IEM_HOSTS,
                )
                parsed = parse_iem_csv(iem_resp.text)
                if parsed:
                    chosen, obs = cand, parsed
                    break

            if chosen is None:
                raise WeatherFetchError("ASOS candidates returned zero METAR/SPECI observations.")

            sunrise, sunset, rec_win, checks = compute_astm_checks(lat, lon, survey_date, tz_name, obs, survey_hour_local)
            return WeatherSummary(
                source_label="Nearest Station Reference",
                fetch_status=fetch_status,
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
