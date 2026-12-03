"""Unit & live-network tests for NWS + IEM ASOS weather client."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from decktherm.models import WeatherFetchError
from decktherm.noaa_asos import fetch_weather_summary, parse_iem_csv

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_chicago_clear_offline_fixture_passes_astm_checks() -> None:
    ws = fetch_weather_summary(
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        offline_weather_path=FIXTURES / "weather_chicago_clear.json",
    )
    assert ws.source_label == "Nearest Station Reference"
    assert ws.station_id == "KMDW"
    assert ws.astm_checks["overall_status"] == "PASS"
    assert ws.astm_checks["solar_load"]["status"] == "PASS"
    assert ws.astm_checks["precip_24h"]["status"] == "PASS"
    assert ws.astm_checks["wind_15mph"]["status"] == "PASS"
    assert ws.on_roof_editable_fields["ambient_temp_f"] is None


def test_sf_filters_out_hads_selects_ksfo_and_flags_rain_wind_trace() -> None:
    ws = fetch_weather_summary(
        lat=37.7749,
        lon=-122.4194,
        survey_date="2025-11-13",
        offline_weather_path=FIXTURES / "weather_sf_rain_windy.json",
    )
    # Must skip SFOC1 (HADS) and D3169 (APRSWXNET) -> pick KSFO
    assert ws.station_id == "KSFO"
    assert ws.astm_checks["precip_24h"]["status"] == "FAIL"
    assert ws.astm_checks["precip_24h"]["trace_observed"] is True
    assert ws.astm_checks["wind_15mph"]["status"] == "FAIL"
    assert ws.astm_checks["overall_status"] == "FAIL"
    # Verify OVC in skyc3 was detected on first row
    assert ws.observations[0].sky_cover == "OVC"
    assert ws.observations[0].precip_trace is True
    assert ws.observations[0].wind_mph is not None and abs(ws.observations[0].wind_mph - 14.0 * 1.15078) < 0.05


def test_parse_iem_csv_handles_missing_M_and_trace_T() -> None:
    csv_text = "\n".join([
        "station,valid,tmpf,dwpf,relh,drct,sknt,gust,p01i,skyc1,skyc2,skyc3,skyc4,vsby,metar",
        "ORD,2025-10-15 00:00,M,M,M,M,M,M,M,M,M,M,M,M,KORD 150000Z",
        "ORD,2025-10-15 00:53,61.0,52.0,72.0,180,10.0,M,T,FEW,SCT,BKN,M,10.0,KORD 150053Z",
    ])
    obs = parse_iem_csv(csv_text)
    assert len(obs) == 2
    assert obs[0].tmpf is None and obs[0].wind_mph is None
    assert obs[1].precip_in == 0.0 and obs[1].precip_trace is True
    assert obs[1].sky_cover == "BKN"


def test_network_error_falls_back_gracefully_or_raises_strict() -> None:
    with patch("decktherm.noaa_asos._get_with_retry", side_effect=requests.ConnectionError("offline")):
        fallback = fetch_weather_summary(41.8781, -87.6298, "2025-10-15", allow_fallback=True)
        assert fallback.fetch_status == "FALLBACK_OFFLINE"
        assert fallback.astm_checks["overall_status"] == "VERIFY_ON_ROOF"

        with pytest.raises(WeatherFetchError):
            fetch_weather_summary(41.8781, -87.6298, "2025-10-15", allow_fallback=False)


@pytest.mark.live_network
def test_live_nws_and_iem_asos_chicago() -> None:
    """Live integration test against NWS api.weather.gov and IEM ASOS."""
    ws = fetch_weather_summary(
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        allow_fallback=False,
    )
    assert ws.fetch_status == "LIVE_NWS_IEM"
    assert ws.station_id in ("KMDW", "KORD", "KPWK", "KLOT")
    assert len(ws.observations) >= 10
    assert ws.sunset_local is not None
    assert ws.astm_checks["overall_status"] in ("PASS", "WARN", "FAIL")
