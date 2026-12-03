"""Tier 2 Boundary & Corner Web/GTM E2E Tests: F1 (5), F2 (6), F6 (5), F7 (5), F8 (5) — 26 tests."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import requests

from .conftest import REPO_ROOT, require_live_or_skip
from .fixtures_factory import make_synthetic_outreach, make_synthetic_prospects
from .validators import HEX64_RE, WET_INSULATION_RE, http_get, validate_outreach, validate_prospects


def _find_route(pw_audit: dict[str, Any], route: str, width: int) -> dict[str, Any]:
    for row in pw_audit["matrix"]:
        if row["routePath"] == route and row["viewport"]["width"] == width:
            return row
    raise AssertionError(f"Missing pw_audit entry for {route}@{width}")


# --- F1 Boundaries (5 Tests) ---

def test_T2_F1_01_empty_firm_name_blocked_on_nda(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    txt = pw_audit["nda"]["blankBlockedText"].lower()
    assert "required" in txt or "enter" in txt or "firm" in txt
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F1_02_unchecked_itar_attestation_blocked(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    txt = pw_audit["nda"]["itarBlockedText"].lower()
    assert "itar" in txt or "required" in txt or "defense" in txt
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F1_03_xss_payload_escaped_in_nda_receipt(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    nda = pw_audit["nda"]
    assert nda["dialogsTriggered"] == 0
    assert nda["injectedImgCount"] == 0
    assert "O'Connor" in nda["xssReceiptText"]
    assert HEX64_RE.match(nda["xssSha256"])
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F1_04_rapid_double_click_nda_idempotent(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    nda = pw_audit["nda"]
    assert nda["dialogsTriggered"] == 0
    assert len(re.findall(r"\b[0-9a-fA-F]{64}\b", nda["xssReceiptText"])) == 1
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F1_05_privacy_and_nda_mobile_375_zero_overflow(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    for route in ("/privacy", "/nda"):
        row = _find_route(pw_audit, route, 375)
        assert row["layout"]["docOverflow"] is False
        assert row["layout"]["smallTargets"] == []
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


# --- F2 Boundaries (6 Tests) ---

def test_T2_F2_01_mobile_375_zero_overflow_and_tap_targets(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    row = _find_route(pw_audit, "/", 375)
    assert row["layout"]["docOverflow"] is False
    assert row["layout"]["smallTargets"] == []
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F2_02_tablet_768_reflow_zero_overflow(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    for route in ("/", "/privacy", "/nda"):
        row = _find_route(pw_audit, route, 768)
        assert row["layout"]["docOverflow"] is False
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F2_03_ibc_simulator_boundaries_0_24_99_25_01_100(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    p = pw_audit["preview"]
    assert p["ibcLowText"] != p["ibcHighText"]
    assert "nan" not in (p["ibcZeroText"] + p["ibcFullText"]).lower()
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F2_04_rapid_stage1_stage2_toggling_no_wet_leak(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    txt = pw_audit["preview"]["rapidStage1Text"]
    assert "Unverified Suspect Thermal Anomalies" in txt
    assert not WET_INSULATION_RE.search(txt)
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F2_05_worst_case_metadata_zero_overflow(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    for row in pw_audit["matrix"]:
        assert row["layout"]["docOverflow"] is False
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


def test_T2_F2_06_zero_ellipsis_truncation_on_badges_counters(pw_audit: dict[str, Any], real_web_ready: bool) -> None:
    for row in pw_audit["matrix"]:
        assert row["layout"]["clippedBadges"] == []
    require_live_or_skip(real_web_ready, "M2/M4 web app DECKTHERM_BASE_URL not yet deployed")


# --- F6 Boundaries (5 Tests) ---

def _require_prospects(repo_root: Path) -> list[dict[str, Any]]:
    p = repo_root / "gtm" / "prospects_150.json"
    require_live_or_skip(p.is_file(), "M3 gtm/prospects_150.json not yet generated")
    return json.loads(p.read_text(encoding="utf-8"))


def test_T2_F6_01_case_insensitive_email_deduplication(repo_root: Path) -> None:
    syn = make_synthetic_prospects(150)
    syn[1]["email"] = syn[0]["email"].upper()
    assert any("Duplicate" in e for e in validate_prospects(syn))
    data = _require_prospects(repo_root)
    assert len({r["email"].strip().lower() for r in data}) == len(data) >= 150


def test_T2_F6_02_invalid_and_missing_mx_rejected(repo_root: Path) -> None:
    syn = make_synthetic_prospects(150)
    syn[0]["email"] = "not-an-email"
    syn[1]["mx_valid"] = False
    errs = validate_prospects(syn)
    assert any("invalid email" in e for e in errs) and any("mx_valid" in e for e in errs)
    data = _require_prospects(repo_root)
    assert validate_prospects(data) == []


def test_T2_F6_03_cloudflare_email_decode_no_protected_tokens(repo_root: Path) -> None:
    syn = make_synthetic_prospects(150)
    syn[0]["email"] = "[email protected]"
    assert validate_prospects(syn)
    data = _require_prospects(repo_root)
    assert all("[email" not in r["email"].lower() for r in data)


def test_T2_F6_04_non_empty_personalization_hook_and_source_url(repo_root: Path) -> None:
    data = _require_prospects(repo_root)
    assert all(str(r["source_url"]).startswith(("http://", "https://")) for r in data)
    assert all(len(str(r["personalization_hook"]).strip()) >= 10 for r in data)


def test_T2_F6_05_prospect_pii_gitignore_isolation(repo_root: Path) -> None:
    require_live_or_skip((repo_root / ".git").exists(), "M4 git repository not yet initialized")
    res = subprocess.run(["git", "ls-files", "gtm/prospects_*"], cwd=str(repo_root), capture_output=True, text=True)
    assert res.returncode == 0 and res.stdout.strip() == ""


# --- F7 Boundaries (5 Tests) ---

def test_T2_F7_01_unknown_subpath_returns_404(probe_url: str, real_web_ready: bool) -> None:
    resp = http_get(f"{probe_url}/nonexistent-route-e2e-check")
    assert resp.status_code == 404
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


def test_T2_F7_02_trailing_slash_normalization(probe_url: str, real_web_ready: bool) -> None:
    for route in ("/privacy/", "/nda/"):
        resp = http_get(f"{probe_url}{route}")
        assert resp.status_code == 200
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


def test_T2_F7_03_repo_secret_leak_audit(repo_root: Path) -> None:
    require_live_or_skip((repo_root / ".git").exists(), "M4 git repository not yet initialized")
    res = subprocess.run(["git", "ls-files"], cwd=str(repo_root), capture_output=True, text=True)
    tracked = res.stdout.splitlines()
    assert not any(".env" in f for f in tracked)
    assign_re = re.compile(
        r"""^\s*(?:export\s+)?(GODADDY_API_SECRET|INSTANTLY_API_KEY|VERCEL_TOKEN|STRIPE_SECRET_KEY|RESEND_API_KEY)\s*=\s*["']?[A-Za-z0-9_\-]{12,}""",
        re.MULTILINE,
    )
    prefix_re = re.compile(r"\b(?:sk_live_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}|Bearer\s+[A-Za-z0-9._\-]{24,})")
    for rel in tracked:
        p = repo_root / rel
        if p.is_file() and p.stat().st_size < 500_000:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            m = assign_re.search(txt) or prefix_re.search(txt)
            if m:
                raise AssertionError(f"Potential secret leak in tracked file {rel}: {m.group(0)[:24]}...")


def test_T2_F7_04_web_bundle_zero_internal_ids_or_localhost(pw_audit: dict[str, Any], run_live: bool, real_web_ready: bool) -> None:
    for row in pw_audit["matrix"]:
        assert row["leaks"] == []
        if run_live:
            assert "http://localhost" not in row["bodyText"] and "127.0.0.1" not in row["bodyText"]
    require_live_or_skip(real_web_ready, "M4 live HTTPS site DECKTHERM_BASE_URL not yet deployed")


def test_T2_F7_05_unreachable_url_fails_closed() -> None:
    with pytest.raises(requests.RequestException):
        http_get("http://127.0.0.1:1/health", timeout=2)


# --- F8 Boundaries (5 Tests) ---

def _require_outreach(repo_root: Path) -> tuple[dict[str, Any], str]:
    lp = repo_root / "gtm" / "outreach_send_log.json"
    cp = repo_root / "gtm" / "outreach_copy.md"
    require_live_or_skip(lp.is_file() and cp.is_file(), "M5 gtm/outreach_send_log.json not yet generated")
    return json.loads(lp.read_text(encoding="utf-8")), cp.read_text(encoding="utf-8")


def test_T2_F8_01_phone_calls_made_nonzero_rejected() -> None:
    syn_p = make_synthetic_prospects(150)
    bad_log, copy_txt = make_synthetic_outreach(syn_p, phone_calls=1)
    assert any("phone_calls_made" in e for e in validate_outreach(bad_log, copy_txt))
    lp = REPO_ROOT / "gtm" / "outreach_send_log.json"
    require_live_or_skip(lp.is_file(), "M5 gtm/outreach_send_log.json not yet generated")
    real_log = json.loads(lp.read_text(encoding="utf-8"))
    assert type(real_log["phone_calls_made"]) is int and real_log["phone_calls_made"] == 0


def test_T2_F8_02_under_150_send_count_rejected(repo_root: Path) -> None:
    syn_p = make_synthetic_prospects(149)
    bad_log, copy_txt = make_synthetic_outreach(syn_p, phone_calls=0)
    assert any("150" in e for e in validate_outreach(bad_log, copy_txt))
    log_data, copy_real = _require_outreach(repo_root)
    assert validate_outreach(log_data, copy_real) == []


def test_T2_F8_03_html_tags_rejected_in_plain_text_outreach(repo_root: Path) -> None:
    syn_p = make_synthetic_prospects(150)
    log_ok, copy_ok = make_synthetic_outreach(syn_p, phone_calls=0)
    assert any("HTML" in e for e in validate_outreach(log_ok, copy_ok + "<div>pixel</div>"))
    log_data, copy_real = _require_outreach(repo_root)
    assert validate_outreach(log_data, copy_real) == []


def test_T2_F8_04_missing_canspam_footer_rejected(repo_root: Path) -> None:
    syn_p = make_synthetic_prospects(150)
    log_ok, _ = make_synthetic_outreach(syn_p, phone_calls=0)
    stripped = "Hi, send anonymized non-NDA non-ITAR roof files."
    errs = validate_outreach(log_ok, stripped)
    assert any("opt-out" in e for e in errs) and any("ZIP" in e for e in errs)
    log_data, copy_real = _require_outreach(repo_root)
    assert validate_outreach(log_data, copy_real) == []


def test_T2_F8_05_send_log_gitignore_isolation(repo_root: Path) -> None:
    require_live_or_skip((repo_root / ".git").exists(), "M4 git repository not yet initialized")
    res = subprocess.run(["git", "ls-files", "gtm/outreach_send_log*"], cwd=str(repo_root), capture_output=True, text=True)
    assert res.returncode == 0 and res.stdout.strip() == ""
