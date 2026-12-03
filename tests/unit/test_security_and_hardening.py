"""Negative security, trust-boundary, and domain-correctness unit tests (Goldfish R1)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import ezdxf
import pytest
import requests

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import source_prospects  # noqa: E402
from decktherm.dxf_export import export_stage2_dxf  # noqa: E402
from decktherm.ground_truth_parser import parse_ground_truth  # noqa: E402
from decktherm.ingest_geotiff import ingest_geotiff  # noqa: E402
from decktherm.ingest_handheld import ingest_handheld  # noqa: E402
from decktherm.models import Point2D, Stage1Manifest, WeatherFetchError, WeatherObservation  # noqa: E402
from decktherm.noaa_asos import fetch_weather_summary  # noqa: E402
from decktherm.rubber_sheet import fit_similarity_transform  # noqa: E402
from decktherm.stage1_engine import _generate_tramex_grid, run_stage1  # noqa: E402
from decktherm.stage2_engine import run_stage2  # noqa: E402
from decktherm.weather_checks import compute_astm_checks, parse_iem_csv  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _simple_tf() -> object:
    return fit_similarity_transform(
        img_p1=Point2D(x=0.0, y=100.0),
        img_p2=Point2D(x=200.0, y=0.0),
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=100.0),
    )


def test_source_prospects_blocks_dig_argument_injection_and_csv_formula() -> None:
    assert source_prospects.norm_email("info@-f.env") == ""
    assert source_prospects.norm_email("info@--option.com") == ""
    assert source_prospects.norm_email("user@good-domain.com") == "user@good-domain.com"

    with patch.object(source_prospects.subprocess, "run") as mock_dig:
        assert source_prospects.verify_mx("-f.env", MagicMock(), {}) is False
        mock_dig.assert_not_called()

    assert source_prospects.sanitize_csv_cell("=CMD|' /C calc'!A0").startswith("'")
    assert source_prospects.sanitize_csv_cell("+1234").startswith("'")
    assert source_prospects.sanitize_csv_cell("@SUM(A1)").startswith("'")
    assert source_prospects.sanitize_csv_cell("Normal Firm LLC") == "Normal Firm LLC"


def test_source_prospects_ssrf_blocks_loopback_and_metadata_ips() -> None:
    for bad in ("http://127.0.0.1/admin", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
        with pytest.raises(ValueError):
            source_prospects.validate_public_http_url(bad)
    with pytest.raises(ValueError, match="allow-list"):
        source_prospects.validate_public_http_url("https://evil.example/profile", allowed_hosts={"consultant.iibec.org"})


def test_noaa_asos_rejects_ssrf_observation_stations_url() -> None:
    evil_pts = MagicMock(status_code=200)
    evil_pts.json.return_value = {"properties": {"observationStations": "http://169.254.169.254/latest/meta-data/", "timeZone": "UTC"}}
    with patch("decktherm.noaa_asos._get_with_retry", return_value=evil_pts):
        with pytest.raises(WeatherFetchError, match="Disallowed weather URL"):
            fetch_weather_summary(41.8781, -87.6298, "2025-10-15", allow_fallback=False)


def test_noaa_asos_canadian_404_uses_iem_ca_fallback_without_retrying_404() -> None:
    resp_404 = MagicMock(status_code=404)
    err_404 = requests.HTTPError("404 Client Error", response=resp_404)
    ca_geojson = MagicMock(status_code=200)
    ca_geojson.json.return_value = {
        "features": [{
            "id": "CYYZ",
            "properties": {"sid": "CYYZ", "sname": "TORONTO PEARSON", "online": True, "tzname": "America/Toronto"},
            "geometry": {"coordinates": [-79.6306, 43.6772]},
        }]
    }
    iem_csv = MagicMock(status_code=200)
    iem_csv.text = (
        "station,valid,tmpf,dwpf,relh,drct,sknt,gust,p01i,skyc1,skyc2,skyc3,skyc4,vsby,metar\n"
        "CYYZ,2025-10-15 16:00,60.0,45.0,55.0,180,6.0,M,0.00,CLR,M,M,M,10.0,CYYZ\n"
        "CYYZ,2025-10-16 01:00,52.0,42.0,68.0,180,5.0,M,0.00,CLR,M,M,M,10.0,CYYZ\n"
    )
    calls: list[str] = []

    def fake_get(session: object, url: str, params: dict | None = None, allowed_hosts: set[str] | None = None) -> MagicMock:
        calls.append(url)
        if "api.weather.gov/points/" in url:
            raise err_404
        if "geojson/network/" in url:
            return ca_geojson
        return iem_csv

    with patch("decktherm.noaa_asos._get_with_retry", side_effect=fake_get):
        ws = fetch_weather_summary(43.6532, -79.3832, "2025-10-15", allow_fallback=False)
    assert ws.fetch_status == "LIVE_IEM_CA"
    assert ws.station_id == "CYYZ"
    assert sum(1 for u in calls if "api.weather.gov" in u) == 1


def test_ingest_handheld_blocks_path_traversal_and_non_images(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET", encoding="utf-8")
    sub = tmp_path / "bundle"
    sub.mkdir()
    for bad_ref in ("../secret.txt", str(secret), "notes.txt"):
        pins = sub / "pins.json"
        pins.write_text(
            json.dumps({"suspect_pins": [{"zone_id": "S-01", "u": 50, "v": 50, "ir_image_path": bad_ref}]}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError):
            ingest_handheld(FIXTURES / "sample_base_plan.png", pins, _simple_tf(), tmp_path / "out")


def test_stage2_blocks_escaped_rendered_base_plan_path(tmp_path: Path) -> None:
    s1_dir = tmp_path / "s1"
    run_stage1(
        mode="geotiff",
        input_tif=FIXTURES / "sample_roof_kelvin100.tif",
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
        img_p1=Point2D(x=0.0, y=300.0),
        img_p2=Point2D(x=400.0, y=0.0),
        out_dir=s1_dir,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    m_path = s1_dir / "stage1_manifest.json"
    m_data = json.loads(m_path.read_text(encoding="utf-8"))
    m_data["rendered_base_plan_path"] = "/etc/passwd"
    m_path.write_text(json.dumps(m_data), encoding="utf-8")
    gt = tmp_path / "gt.json"
    gt.write_text(json.dumps({"resolutions": {"CC-01": "Wet"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="escapes Stage-1 directory"):
        run_stage2(m_path, gt, tmp_path / "s2")


def test_ingest_geotiff_rejects_decompression_bomb_dimensions(tmp_path: Path) -> None:
    fake_tif = tmp_path / "bomb.tif"
    fake_tif.write_bytes(b"II*\x00")
    fake_src = MagicMock(count=1, width=20000, height=20000)
    fake_src.__enter__.return_value = fake_src
    with patch("decktherm.ingest_geotiff.rasterio.open", return_value=fake_src):
        with pytest.raises(ValueError, match="exceed safety limit"):
            ingest_geotiff(fake_tif, _simple_tf())


def test_weather_checks_missing_precip_unknown_dst_and_negative_offset() -> None:
    csv_neg = (
        "station,valid,tmpf,dwpf,relh,drct,sknt,gust,p01i,skyc1,skyc2,skyc3,skyc4,vsby,metar\n"
        "ORD,2025-11-01T20:00:00-05:00,55.0,45.0,68.0,180,6.0,M,M,CLR,M,M,M,10.0,KORD\n"
    )
    obs = parse_iem_csv(csv_neg)
    assert obs[0].timestamp_utc == "2025-11-01T20:00:00-05:00"
    _, _, _, checks = compute_astm_checks(41.8781, -87.6298, "2025-11-01", "America/Chicago", obs, survey_hour_local=1)
    assert checks["precip_24h"]["status"] == "UNKNOWN"
    assert checks["precip_24h"]["total_in"] is None
    # On DST fall-back night (2025-11-01 -> 2025-11-02 01:00 CDT/CST), UTC delta is strictly validated without crash
    assert checks["post_sunset_window"]["hours_post_sunset"] is not None


def test_narrow_high_aspect_roof_tramex_grid_non_empty() -> None:
    tf = _simple_tf()
    for w, h, sp in ((50000.0, 50.0, 100.0), (200.0, 50.0, 100.0)):
        outline = [Point2D(x=0, y=0), Point2D(x=w, y=0), Point2D(x=w, y=h), Point2D(x=0, y=h)]
        pts, chosen = _generate_tramex_grid(outline, [], tf, requested_spacing_ft=sp, max_points=400)
        assert 0 < len(pts) <= 400
        assert chosen >= sp


def test_mixed_pin_zone_routes_to_partial_mixed_review_dxf_layer(tmp_path: Path) -> None:
    s1_dir = tmp_path / "s1"
    run_stage1(
        mode="geotiff",
        input_tif=FIXTURES / "sample_roof_kelvin100.tif",
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
        img_p1=Point2D(x=0.0, y=300.0),
        img_p2=Point2D(x=400.0, y=0.0),
        out_dir=s1_dir,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    gt = tmp_path / "gt_mixed.json"
    gt.write_text(
        json.dumps({"resolutions": {"P1": {"zone_id": "S-01", "status": "Wet"}, "P2": {"zone_id": "S-01", "tramex_pct": 12}}}),
        encoding="utf-8",
    )
    s2_dir = tmp_path / "s2"
    s2 = run_stage2(s1_dir / "stage1_manifest.json", gt, s2_dir)
    assert s2.verified_wet_zones[0].mixed_pins is True
    doc = ezdxf.readfile(str(s2_dir / "deliverable_aligned.dxf"))
    assert "IR_PARTIAL_MIXED_REVIEW" in doc.layers
    mixed_texts = [e.dxf.text for e in doc.modelspace().query("TEXT") if e.dxf.layer == "IR_PARTIAL_MIXED_REVIEW"]
    assert any("SUBDIVIDE BEFORE BID" in t for t in mixed_texts)


def test_ground_truth_csv_multiline_quoted_notes(tmp_path: Path) -> None:
    f = tmp_path / "multiline.csv"
    f.write_text('pin_id,impedance,classification,notes\nCC-01,88,Wet,"Line 1\nLine 2 core note"\n', encoding="utf-8")
    res = parse_ground_truth(f)
    assert len(res) == 1 and "Line 2 core note" in res[0].notes


def test_noaa_get_with_retry_relative_redirect_ssrf_and_4xx_no_retry() -> None:
    from decktherm.noaa_asos import ALLOWED_NWS_HOSTS, _get_with_retry

    # (a) HTTP 404 returns after exactly 1 session.get call (no retry)
    sess_404 = MagicMock()
    r404 = MagicMock(status_code=404, headers={})
    r404.raise_for_status.side_effect = requests.HTTPError("404", response=r404)
    sess_404.get.return_value = r404
    with patch("decktherm.noaa_asos.time.sleep") as mock_sleep:
        with pytest.raises(requests.HTTPError):
            _get_with_retry(sess_404, "https://api.weather.gov/points/43.65,-79.38", allowed_hosts=ALLOWED_NWS_HOSTS)
    assert sess_404.get.call_count == 1
    mock_sleep.assert_not_called()

    # (b) HTTP 301 with relative Location resolves via urljoin and succeeds
    sess_301 = MagicMock()
    r301 = MagicMock(status_code=301, headers={"Location": "/points/41.87,-87.63"})
    r200 = MagicMock(status_code=200, headers={})
    sess_301.get.side_effect = [r301, r200]
    out = _get_with_retry(sess_301, "https://api.weather.gov/points/41.8700,-87.6300", allowed_hosts=ALLOWED_NWS_HOSTS)
    assert out is r200 and sess_301.get.call_count == 2
    assert sess_301.get.call_args_list[1].args[0] == "https://api.weather.gov/points/41.87,-87.63"

    # (c) HTTP 302 to metadata SSRF target fails closed after 1 call
    sess_ssrf = MagicMock()
    r302 = MagicMock(status_code=302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
    sess_ssrf.get.return_value = r302
    with pytest.raises(WeatherFetchError, match="Disallowed weather URL"):
        _get_with_retry(sess_ssrf, "https://api.weather.gov/points/41.87,-87.63", allowed_hosts=ALLOWED_NWS_HOSTS)
    assert sess_ssrf.get.call_count == 1

    # (d) HTTP 503 retries across delays
    sess_503 = MagicMock()
    r503 = MagicMock(status_code=503, headers={})
    r503.raise_for_status.side_effect = requests.HTTPError("503", response=r503)
    sess_503.get.return_value = r503
    with patch("decktherm.noaa_asos.time.sleep") as mock_sleep:
        with pytest.raises(requests.HTTPError):
            _get_with_retry(sess_503, "https://api.weather.gov/points/41.87,-87.63", allowed_hosts=ALLOWED_NWS_HOSTS)
    assert sess_503.get.call_count == 3 and mock_sleep.call_count == 2


def test_prospect_http_blocks_redirect_ssrf_and_caps_response_bytes() -> None:
    import prospect_http

    sess_redir = MagicMock()
    r302 = MagicMock(status_code=302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
    r302.__enter__.return_value = r302
    sess_redir.request.return_value = r302
    with patch.object(prospect_http.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]):
        with pytest.raises(ValueError, match="non-global IP"):
            prospect_http.http_req(sess_redir, "GET", "https://public.example.com/")
    assert sess_redir.request.call_count == 1

    sess_big = MagicMock()
    r200 = MagicMock(status_code=200, headers={"Content-Type": "text/html"}, encoding="utf-8")
    r200.iter_content.return_value = [b"A" * 1024, b"B" * 1024, b"C" * 1024]
    r200.__enter__.return_value = r200
    sess_big.request.return_value = r200
    with patch.object(prospect_http.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]):
        _, _, _, text = prospect_http.http_req(sess_big, "GET", "https://public.example.com/", max_bytes=1500)
    assert len(text) == 1500


def test_stage2_docx_pdf_ibc_threshold_precision_and_mixed_diagram(tmp_path: Path) -> None:
    from docx import Document
    from decktherm.diagram_render import _build_legend_items
    from decktherm.docx_export import export_stage2_docx

    s1_dir = tmp_path / "s1"
    run_stage1(
        mode="geotiff",
        input_tif=FIXTURES / "sample_roof_kelvin100.tif",
        lat=41.8781,
        lon=-87.6298,
        survey_date="2025-10-15",
        cad_p1=Point2D(x=0.0, y=0.0),
        cad_p2=Point2D(x=200.0, y=150.0),
        img_p1=Point2D(x=0.0, y=300.0),
        img_p2=Point2D(x=400.0, y=0.0),
        out_dir=s1_dir,
        offline_weather=FIXTURES / "weather_chicago_clear.json",
    )
    gt = tmp_path / "gt_prec.json"
    gt.write_text(json.dumps({"resolutions": {"P1": {"zone_id": "S-01", "status": "Wet"}, "P2": {"zone_id": "S-01", "status": "Dry"}}}), encoding="utf-8")
    s2_dir = tmp_path / "s2"
    s2 = run_stage2(s1_dir / "stage1_manifest.json", gt, s2_dir, ibc_threshold_pct=14.26)
    legend_labels = [lbl for _, lbl in _build_legend_items(False, s2.verified_wet_zones)]
    assert "IR_PARTIAL_MIXED_REVIEW" in legend_labels
    docx_out = tmp_path / "prec.docx"
    export_stage2_docx(s2, None, docx_out)
    cells = [c.text for tbl in Document(str(docx_out)).tables for row in tbl.rows for c in row.cells]
    assert "14.26%" in cells and "14.3%" not in cells
    import pypdfium2 as pdfium

    pdf_doc = pdfium.PdfDocument(str(s2_dir / "deliverable_client_report.pdf"))
    try:
        pdf_text = "\n".join(pdf_doc[i].get_textpage().get_text_range() for i in range(len(pdf_doc)))
    finally:
        pdf_doc.close()
    assert "14.26% IBC THRESHOLD" in pdf_text and "14.3% IBC THRESHOLD" not in pdf_text


def test_ingest_handheld_rejects_csv_formula_zone_ids_for_suspect_and_dry(tmp_path: Path) -> None:
    bad_suspect = tmp_path / "bad_s.json"
    bad_suspect.write_text(json.dumps({"suspect_pins": [{"zone_id": "=CMD|calc", "u": 50, "v": 50}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="formula character"):
        ingest_handheld(FIXTURES / "sample_base_plan.png", bad_suspect, _simple_tf(), tmp_path / "out_s")

    bad_dry = tmp_path / "bad_d.json"
    bad_dry.write_text(
        json.dumps({
            "suspect_pins": [{"zone_id": "S-01", "u": 50, "v": 50}],
            "dry_control_pins": [{"zone_id": "+HYPERLINK(1)", "u": 120, "v": 60}],
        }),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="formula character"):
        ingest_handheld(FIXTURES / "sample_base_plan.png", bad_dry, _simple_tf(), tmp_path / "out_d")


def test_geotiff_nan_hole_inside_warm_anomaly_never_poisons_stats(tmp_path: Path) -> None:
    import numpy as np
    import rasterio
    from rasterio.transform import from_origin

    arr = np.full((64, 64), 15.0, dtype=np.float32)
    arr[16:36, 16:36] = 24.0
    arr[25, 25] = np.nan  # 1px NaN cutout inside warm zone
    tif_path = tmp_path / "nan_hole.tif"
    with rasterio.open(
        tif_path, "w", driver="GTiff", height=64, width=64, count=1, dtype="float32",
        crs="EPSG:32616", transform=from_origin(447500.0, 4636500.0, 0.5, 0.5),
    ) as dst:
        dst.write(arr, 1)
    res = ingest_geotiff(tif_path, _simple_tf())
    assert len(res.suspect_zones) == 1
    z = res.suspect_zones[0]
    assert z.max_temp_c is not None and z.mean_temp_c is not None and z.delta_t_c is not None
    assert z.peak_img is not None and (int(z.peak_img.x), int(z.peak_img.y)) != (25, 25)


def test_prospect_http_unknown_charset_falls_back_to_utf8() -> None:
    import prospect_http

    sess = MagicMock()
    resp = MagicMock(status_code=200, headers={"Content-Type": "text/html; charset=bogus-charset"}, encoding="bogus-charset")
    resp.iter_content.return_value = [b"<html><body>Hello Roof</body></html>"]
    resp.__enter__.return_value = resp
    sess.request.return_value = resp
    with patch.object(prospect_http.socket, "getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]):
        status, _, _, text = prospect_http.http_req(sess, "GET", "https://public.example.com/")
    assert status == 200 and "Hello Roof" in text
