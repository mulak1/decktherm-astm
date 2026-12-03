"""Tier 1 Web & GTM E2E Tests: F1 (6), F2 (6), F6 (5), F7 (5), F8 (5) — 27 tests."""

from __future__ import annotations

import csv
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from .conftest import require_live_or_skip
from .fixtures_factory import make_synthetic_outreach, make_synthetic_prospects
from .validators import HEX64_RE, WET_INSULATION_RE, http_get, validate_outreach, validate_prospects


def _find_route(pw_audit: dict[str, Any], route: str, width: int = 1440) -> dict[str, Any]:
    for row in pw_audit["matrix"]:
        if row["routePath"] == route and row["viewport"]["width"] == width:
            return row
    raise AssertionError(f"Missing pw_audit entry for {route}@{width}")


# --- F1: Legal / Privacy / 1-Click Mutual NDA (6 Tests) ---

def test_T1_F1_01_privacy_route_http_200(pw_audit: dict[str, Any], probe_url: str, real_web_ready: bool) -> None:
    row = _find_route(pw_audit, "/privacy", 1440)
    assert row["status"] == 200 and len(row["bodyText"].strip()) > 40
    resp = http_get(f"{probe_url}/privacy")
    assert resp.status_code == 200 and "text/html" in resp.headers.get("content-type", "").lower()
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F1_02_zero_ai_training_and_7day_purge_clauses(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    txt = _find_route(pw_audit, "/privacy", 1440)["bodyText"].lower()
    assert "zero-ai-training" in txt or ("zero" in txt and "ai" in txt and "train" in txt)
    assert "7-day" in txt or "7 day" in txt
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F1_03_itar_exclusion_and_non_pii_framing(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    priv = _find_route(pw_audit, "/privacy", 1440)["bodyText"].lower()
    home = _find_route(pw_audit, "/", 1440)["bodyText"].lower()
    assert "itar" in priv and "defense" in priv
    assert "zero consumer pii" in home or "pii" in home
    assert any(k in home for k in ("closed", "non-nda", "anonymized"))
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F1_04_nda_route_form_and_tap_target(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    row_mob = _find_route(pw_audit, "/nda", 375)
    assert row_mob["status"] == 200
    assert row_mob["layout"]["smallTargets"] == []
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F1_05_nda_1click_execution_and_sha256_receipt(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    nda = pw_audit["nda"]
    assert "Midwest Envelope Consulting LLC" in nda["receiptText"]
    assert "Jane Doe" in nda["receiptText"]
    assert HEX64_RE.match(nda["sha256"])
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F1_06_nda_downloadable_certificate_contents(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    nda = pw_audit["nda"]
    dl = nda["downloadedText"]
    assert dl and "decktherm astm" in dl.lower()
    assert "Midwest Envelope Consulting LLC" in dl and "Jane Doe" in dl
    assert nda["sha256"] in dl
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


# --- F2: Landing Page & Interactive ASTM C1153 Preview (6 Tests) ---

def test_T1_F2_01_landing_hero_pricing_and_zero_template_leaks(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    row = _find_route(pw_audit, "/", 1440)
    assert row["status"] == 200 and row["leaks"] == []
    txt = row["bodyText"]
    assert "$99" in txt and "$149" in txt and "$790" in txt
    assert "24" in txt and ".DOCX" in txt and ".DXF" in txt
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F2_02_stage1_preview_enforces_astm_c1153_language(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    s1 = pw_audit["preview"]["stage1Text"]
    assert "Unverified Suspect Thermal Anomalies" in s1
    assert "Nearest Station Reference" in s1
    assert not WET_INSULATION_RE.search(s1)
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F2_03_stage2_preview_displays_verified_wet_and_false_positives(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    s2 = pw_audit["preview"]["stage2Text"]
    assert "sq ft" in s2.lower() and "%" in s2
    for tok in ("Wet", "Dry", "False Positive", "Ponding", "Thermal Bridge", "Ballast", "HVAC"):
        assert tok in s2
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F2_04_interactive_dxf_layer_toggles(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    preview = pw_audit["preview"]
    assert preview["consoleErrors"] == []
    for lyr in ("IR_SUSPECT", "IR_VERIFIED_WET", "CORE_CUT_PINS", "DRY_CONTROL"):
        assert preview["layerResults"].get(lyr) is True
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F2_05_appendix_b_and_noaa_weather_panel(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    txt = _find_route(pw_audit, "/", 1440)["bodyText"]
    assert "Nearest Station Reference" in txt
    assert "on-roof" in txt.lower() or "editable" in txt.lower()
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T1_F2_06_interactive_ibc_25_threshold_simulator(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    p = pw_audit["preview"]
    assert p["ibcLowText"] != p["ibcHighText"]
    assert any(w in p["ibcLowText"].lower() for w in ("below", "localized", "recover"))
    assert any(w in p["ibcHighText"].lower() for w in ("exceed", "full", "replacement"))
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


# --- F6: 150-Pro Prospecting & Enrichment (5 Tests) ---

def _load_real_prospects(repo_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    syn = make_synthetic_prospects(150)
    assert validate_prospects(syn) == []
    jpath = repo_root / "gtm" / "prospects_150.json"
    cpath = repo_root / "gtm" / "prospects_150.csv"
    require_live_or_skip(jpath.is_file() and cpath.is_file(), "M3 gtm/prospects_150.json/.csv not yet built")
    data = json.loads(jpath.read_text(encoding="utf-8"))
    with cpath.open(encoding="utf-8") as fh:
        csv_rows = list(csv.DictReader(fh))
    return data, csv_rows


def test_T1_F6_01_prospect_count_ge_150_json_and_csv(repo_root: Path) -> None:
    data, csv_rows = _load_real_prospects(repo_root)
    assert len(data) >= 150 and len(csv_rows) == len(data)


def test_T1_F6_02_prospect_schema_completeness(repo_root: Path) -> None:
    data, _ = _load_real_prospects(repo_root)
    assert validate_prospects(data) == []


def test_T1_F6_03_prospect_distinctness_and_provenance(repo_root: Path) -> None:
    data, _ = _load_real_prospects(repo_root)
    emails = [r["email"].strip().lower() for r in data]
    assert len(set(emails)) == len(data)
    assert all(any(s in r["source"].upper() for s in ("IIBEC", "IRINFO", "IACT", "WEB")) for r in data)


def test_T1_F6_04_prospect_email_syntax_and_mx_valid(repo_root: Path) -> None:
    data, _ = _load_real_prospects(repo_root)
    assert all(r.get("mx_valid") is True for r in data)


def test_T1_F6_05_prospect_icp_and_north_america_relevance(repo_root: Path) -> None:
    data, _ = _load_real_prospects(repo_root)
    icp_terms = ("rrc", "rro", "rbec", "itc", "thermograph", "roof", "envelope", "infrared", "level")
    matches = sum(1 for r in data if any(t in r["role_or_credentials"].lower() for t in icp_terms))
    assert matches >= 150


# --- F7: .io Domain Registration, GitHub Repo & Live Deploy (5 Tests) ---

def test_T1_F7_01_live_https_200_routes(probe_url: str, run_live: bool, real_web_ready: bool) -> None:
    for route in ("/", "/privacy", "/nda"):
        resp = http_get(f"{probe_url}{route}")
        assert resp.status_code == 200
    if run_live:
        assert probe_url.startswith("https://"), f"Live DECKTHERM_BASE_URL must use HTTPS: {probe_url}"
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


def test_T1_F7_02_clean_urls_serve_html(probe_url: str, real_web_ready: bool) -> None:
    for route in ("/privacy", "/nda"):
        resp = http_get(f"{probe_url}{route}", allow_redirects=False)
        assert resp.status_code == 200 and "<html" in resp.text.lower()
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


def test_T1_F7_03_zero_console_and_network_errors_desktop(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    for route in ("/", "/privacy", "/nda"):
        row = _find_route(pw_audit, route, 1440)
        assert row["consoleErrors"] == [] and row["pageErrors"] == [] and row["failedRequests"] == []
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


def test_T1_F7_04_github_repo_and_parent_gitignore(repo_root: Path) -> None:
    parent_gi = repo_root.parent / ".gitignore"
    gi_exists = parent_gi.is_file() and "decktherm-astm" in parent_gi.read_text(encoding="utf-8", errors="ignore")
    require_live_or_skip(gi_exists and (repo_root / ".git").exists(), "M4 GitHub repo & parent .gitignore not yet finalized")
    res = subprocess.run(["git", "remote", "-v"], cwd=str(repo_root), capture_output=True, text=True, timeout=15)
    assert "decktherm-astm" in res.stdout


def test_T1_F7_05_security_headers_and_asset_integrity(pw_audit: dict[str, Any], probe_url: str, real_web_ready: bool) -> None:
    resp = http_get(f"{probe_url}/")
    assert "x-content-type-options" in {k.lower() for k in resp.headers}
    for row in pw_audit["matrix"]:
        assert row["layout"]["brokenImages"] == []
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


# --- F8: Plain-Text Email Outreach (150 Pros, Zero Calls) (5 Tests) ---

def _load_real_outreach(repo_root: Path, base_url: str | None) -> tuple[dict[str, Any], str]:
    syn_p = make_synthetic_prospects(150)
    syn_log, syn_copy = make_synthetic_outreach(syn_p, phone_calls=0)
    assert validate_outreach(syn_log, syn_copy, {p["email"].lower() for p in syn_p}, "https://decktherm.io") == []
    log_path = repo_root / "gtm" / "outreach_send_log.json"
    copy_path = repo_root / "gtm" / "outreach_copy.md"
    require_live_or_skip(log_path.is_file() and copy_path.is_file(), "M5 gtm/outreach_send_log.json not yet generated")
    return json.loads(log_path.read_text(encoding="utf-8")), copy_path.read_text(encoding="utf-8")


def test_T1_F8_01_send_log_count_and_zero_phone_calls(repo_root: Path, base_url: str | None) -> None:
    log_data, _ = _load_real_outreach(repo_root, base_url)
    assert log_data.get("total_dispatched", log_data["total_sent"]) >= 150
    assert type(log_data["phone_calls_made"]) is int and log_data["phone_calls_made"] == 0
    assert str(log_data.get("campaign_id", "")).strip()


def test_T1_F8_02_per_recipient_receipt_schema_and_timestamps(repo_root: Path, base_url: str | None) -> None:
    log_data, _ = _load_real_outreach(repo_root, base_url)
    recips = log_data["recipients"]
    assert len({r["email"].strip().lower() for r in recips}) >= 150
    assert all(r.get("timestamp") and r.get("status") for r in recips)


def test_T1_F8_03_plain_text_body_enforcement(repo_root: Path, base_url: str | None) -> None:
    log_data, copy_txt = _load_real_outreach(repo_root, base_url)
    assert validate_outreach(log_data, copy_txt) == []


def test_T1_F8_04_nda_safe_and_24h_free_offer_copy(repo_root: Path, base_url: str | None) -> None:
    _, copy_txt = _load_real_outreach(repo_root, base_url)
    low = copy_txt.lower()
    assert "24" in low and ".docx" in low and ".dxf" in low and "noaa" in low
    assert "itar" in low and (base_url or "https://decktherm.io") in copy_txt


def test_T1_F8_05_canspam_address_and_opt_out(repo_root: Path, base_url: str | None) -> None:
    log_data, copy_txt = _load_real_outreach(repo_root, base_url)
    assert validate_outreach(log_data, copy_txt) == []
