"""Offline unit tests for scripts/launch_outreach.py, instantly_client.py, and gmail_receipts.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[2] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import launch_outreach  # noqa: E402

LIVE_SUBJECT = "Free 24-hr ASTM C1153 .DXF + .DOCX conversion for 1 past roof"


def _sample_body() -> str:
    return (
        "{{greeting}}\n\n"
        "{{hook}}\n\n"
        "Send 1 closed, non-NDA, or anonymized past roof dataset (no ITAR or defense facilities) "
        "for a free 24-hour ASTM C1153 .DXF, .DOCX, and NOAA weather log conversion.\n"
        "https://decktherm.io\nhttps://decktherm.io/privacy\nhttps://decktherm.io/nda\n\n"
        "DeckTherm ASTM, 1000 Fulton St, San Francisco, CA 94117\n"
        "Reply STOP to opt out."
    )


def test_gmail_search_phrase_boundaries_and_quotes() -> None:
    phrase = launch_outreach.gmail_search_phrase(LIVE_SUBJECT)
    assert phrase == "Free 24-hr ASTM C1153 .DXF + .DOCX"
    assert "conve" not in phrase and len(phrase) <= 40
    assert launch_outreach.gmail_search_phrase("Short roof note") == "Short roof note"
    exact_40 = "Alpha Beta Gamma Delta Epsilon Zeta Eta1"
    assert launch_outreach.gmail_search_phrase(f"{exact_40} overflow") == exact_40
    assert launch_outreach.gmail_search_phrase("X" * 64) == "X" * 40
    assert launch_outreach.gmail_search_phrase("") == ""
    assert launch_outreach.gmail_search_phrase("Any subject", max_len=0) == ""


def test_fetch_gmail_sent_receipts_scrubs_secrets_and_filters_exact_subject(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INSTANTLY_API_KEY", "super-secret-instantly-token")
    rows = [
        {"to": "Jordan Lee <JORDAN.LEE@EXAMPLE.COM>", "subject": LIVE_SUBJECT, "date": "Wed, 03 Dec 2026 08:15:30 -0500", "message_id": "<msg-1@example.com>"},
        {"to": "jordan.lee@example.com", "subject": LIVE_SUBJECT, "date": "Wed, 03 Dec 2026 08:20:00 -0500", "message_id": "<msg-1-dup@example.com>"},
        {"to": "other@example.com", "subject": f"{LIVE_SUBJECT} (follow-up)", "date": "Wed, 03 Dec 2026 09:00:00 +0000", "message_id": "<msg-2@example.com>"},
        {"to": "Taylor <taylor@example.com>", "subject": LIVE_SUBJECT, "date": "not-a-valid-date", "uid": 99},
    ]
    proc = MagicMock(returncode=0, stdout=json.dumps(rows), stderr="")
    with patch.object(launch_outreach.subprocess, "run", return_value=proc) as mock_run:
        receipts = launch_outreach.fetch_gmail_sent_receipts(LIVE_SUBJECT)

    called_args, called_kwargs = mock_run.call_args
    assert called_args[0] == ["gmail", "search", 'in:sent "Free 24-hr ASTM C1153 .DXF + .DOCX"', "--max", "200", "--json"]
    assert "INSTANTLY_API_KEY" not in called_kwargs["env"]
    assert set(receipts.keys()) == {"jordan.lee@example.com", "taylor@example.com"}
    assert receipts["jordan.lee@example.com"]["message_id"] == "<msg-1-dup@example.com>"
    assert receipts["taylor@example.com"]["message_id"] == "gmail-uid-99"


def test_fetch_gmail_sent_receipts_retries_and_errors() -> None:
    rows = [{"to": "retry@example.com", "subject": LIVE_SUBJECT, "date": "Wed, 03 Dec 2026 12:00:00 +0000", "message_id": "m-retry"}]
    ok_proc = MagicMock(returncode=0, stdout=json.dumps(rows), stderr="")
    with patch.object(launch_outreach.subprocess, "run", side_effect=[subprocess.TimeoutExpired(cmd="gmail", timeout=25), ok_proc]) as mock_run:
        assert "retry@example.com" in launch_outreach.fetch_gmail_sent_receipts(LIVE_SUBJECT)
    assert mock_run.call_count == 2

    for side_effect, expected_msg in [
        ([subprocess.TimeoutExpired(cmd="gmail", timeout=25), subprocess.TimeoutExpired(cmd="gmail", timeout=25)], "timed out"),
        (OSError("gmail binary missing"), "OS error"),
        ([MagicMock(returncode=1, stdout="", stderr="auth expired")], "gmail search failed"),
        ([MagicMock(returncode=0, stdout="{bad json", stderr="")], "invalid JSON"),
        ([MagicMock(returncode=0, stdout='{"not": "a list"}', stderr="")], "did not return a JSON list"),
    ]:
        with patch.object(launch_outreach.subprocess, "run", side_effect=side_effect):
            with pytest.raises(RuntimeError, match=expected_msg):
                launch_outreach.fetch_gmail_sent_receipts(LIVE_SUBJECT)


def test_load_gmail_receipts_merges_cached_and_live(tmp_path: Path) -> None:
    prev_log = {"recipients": [{"email": "Cached.One@Example.com", "status": "sent", "timestamp": "2026-12-03T10:00:00Z", "rail": "gmail_cli", "message_id": "cached-1"}]}
    live_rows = [
        {"to": "cached.one@example.com", "subject": LIVE_SUBJECT, "date": "Wed, 03 Dec 2026 14:00:00 +0000", "message_id": "live-override-1"},
        {"to": "fresh.two@example.com", "subject": LIVE_SUBJECT, "date": "Wed, 03 Dec 2026 14:05:00 +0000", "message_id": "live-2"},
    ]
    proc = MagicMock(returncode=0, stdout=json.dumps(live_rows), stderr="")
    with patch.object(launch_outreach.subprocess, "run", return_value=proc):
        merged = launch_outreach.load_gmail_receipts(LIVE_SUBJECT, prev_log=prev_log)
    assert merged["cached.one@example.com"]["message_id"] == "live-override-1"
    assert merged["fresh.two@example.com"]["message_id"] == "live-2"


def test_index_emails_by_lead_handles_string_and_list() -> None:
    emails = [
        {"to_address_email_list": "alice@example.com, bob@example.com", "message_id": "m1"},
        {"to_address_email_list": ["carol@example.com"], "message_id": "m2"},
        {"lead": "dave@example.com", "to_address_email_list": "ignored@example.com", "message_id": "m3"},
    ]
    idx = launch_outreach.index_emails_by_lead(emails)
    assert set(idx.keys()) == {"alice@example.com", "carol@example.com", "dave@example.com"}
    assert "a" not in idx


def test_add_leads_idempotency_key_hashes_emails_and_skips_in_campaign() -> None:
    client = launch_outreach.InstantlyClient("fake-key")
    captured: list[dict] = []
    with patch.object(client, "req", side_effect=lambda m, p, **kw: captured.append(kw["json"]) or {"leads_uploaded": 1}):
        client.add_leads("camp-1", [{"email": "a@example.com"}], "initial")
        client.add_leads("camp-1", [{"email": "b@example.com"}], "initial")
    assert captured[0]["idempotency_key"] != captured[1]["idempotency_key"]
    assert captured[0]["skip_if_in_campaign"] is True


def test_paginate_stops_on_cursor_cycle_and_max_pages() -> None:
    client = launch_outreach.InstantlyClient("fake-key")
    with patch.object(client, "req", return_value={"items": [{"id": "1"}], "next_starting_after": "cur-1"}):
        with pytest.raises(RuntimeError, match="cursor cycle"):
            client._paginate("GET", "/accounts", params={"limit": 100})

    counter = iter(range(1, 20))
    with patch.object(client, "req", side_effect=lambda *a, **kw: {"items": [{"id": "1"}], "next_starting_after": f"c{next(counter)}"}):
        with pytest.raises(RuntimeError, match="max_pages"):
            client._paginate("GET", "/accounts", max_pages=3, params={"limit": 100})


def test_run_live_capacity_split_respects_remaining_when_existing_leads_at_tail(tmp_path: Path) -> None:
    prospects = [
        {
            "id": f"DT-{i:03d}",
            "name": f"Jane Doe{i}",
            "company": f"Roof Co {i}",
            "role_or_credentials": "RRC",
            "state_or_country": "IL, US",
            "source": "IIBEC",
            "website": f"https://roof{i}.example.com",
            "email": f"p{i}@roof{i}.example.com",
            "personalization_hook": f"Saw Roof Co {i}",
        }
        for i in range(6)
    ]
    body = _sample_body()
    raw_copy = f"Subject: {LIVE_SUBJECT}\n---\n{body}"
    campaign = {
        "id": "camp-1",
        "name": launch_outreach.CAMPAIGN_NAME,
        "status": 1,
        "text_only": True,
        "first_email_text_only": True,
        "open_tracking": False,
        "link_tracking": False,
        "custom_variables": {"greeting": "Hi", "hook": "Hook"},
        "sequences": [{"steps": [{"variants": [{"subject": LIVE_SUBJECT, "body": launch_outreach.format_instantly_body(body)}]}]}],
    }
    # Tail prospects 4 & 5 already exist in campaign; remaining_in_plan = 2 -> only 2 new leads (0 & 1) may upload!
    existing = [
        {"id": "L4", "email": "p4@roof4.example.com", "status": 1, "payload": {"greeting": "Hi", "hook": "H"}},
        {"id": "L5", "email": "p5@roof5.example.com", "status": 1, "payload": {"greeting": "Hi", "hook": "H"}},
    ]
    client = MagicMock(spec=launch_outreach.InstantlyClient)
    client.get_active_accounts.return_value = [{"email": "sender@example.com"}]
    client.get_or_create_campaign.return_value = (campaign, False)
    client.get_campaign.return_value = campaign
    client.get_plan_capacity.return_value = {"total_lead_limit": 1000, "current_lead_count": 998, "remaining_in_plan": 2}
    uploaded_batches: list[list[dict]] = []

    def fake_add(cid: str, payload: list[dict], batch_tag: str) -> dict:
        uploaded_batches.append(payload)
        return {"leads_uploaded": len(payload), "skipped_count": 0, "duplicated_leads": 0, "remaining_in_plan": 0}

    client.add_leads.side_effect = fake_add
    after_leads = existing + [
        {"id": f"L{i}", "email": f"p{i}@roof{i}.example.com", "status": 1, "payload": {"greeting": "Hi", "hook": "H"}}
        for i in (0, 1)
    ]
    client.list_campaign_leads.side_effect = [existing, after_leads]
    client.list_campaign_emails.return_value = []
    gmail_sent: list[str] = []

    with (
        patch.object(launch_outreach, "validate_copy_constraints", return_value=[]),
        patch.object(launch_outreach, "load_gmail_receipts", return_value={}),
        patch.object(launch_outreach, "check_gmail_status", return_value={"authenticated": True}),
        patch.object(launch_outreach, "send_via_gmail", side_effect=lambda to, s, b: gmail_sent.append(to) or {"email": to, "status": "sent", "timestamp": "2026-12-03T12:00:00Z", "rail": "gmail_cli", "message_id": f"g-{to}"}),
        patch.object(launch_outreach.time, "sleep"),
        patch.object(launch_outreach, "SEND_LOG_PATH", tmp_path / "send_log.json"),
        patch.object(launch_outreach, "SUMMARY_PATH", tmp_path / "summary.md"),
    ):
        launch_outreach.run_live(client, prospects, raw_copy, LIVE_SUBJECT, body)

    assert len(uploaded_batches) == 1
    assert [ld["email"] for ld in uploaded_batches[0]] == ["p0@roof0.example.com", "p1@roof1.example.com"]
    assert gmail_sent == ["p2@roof2.example.com", "p3@roof3.example.com"]
    saved = json.loads((tmp_path / "send_log.json").read_text(encoding="utf-8"))
    assert saved["total_covered"] == 6
    assert saved["total_sent"] == saved["sent_count"] == 2
    assert saved["queued_count"] == 4


def test_validate_copy_constraints_and_render_and_load_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    body = _sample_body()
    raw = f"Subject: {LIVE_SUBJECT}\n---\n{body}"
    assert launch_outreach.validate_copy_constraints(raw, LIVE_SUBJECT, body, check_urls=False) == []
    bad_errs = launch_outreach.validate_copy_constraints("<b>hi</b>", "Re: $99", "plain", check_urls=False)
    assert any("HTML" in e for e in bad_errs) and any("Re:" in e for e in bad_errs)

    local_env = tmp_path / ".env"
    local_env.write_text('INSTANTLY_API_KEY="local-key-123"\n', encoding="utf-8")
    monkeypatch.delenv("INSTANTLY_API_KEY", raising=False)
    with patch.object(launch_outreach, "ENV_LOCAL", local_env):
        assert launch_outreach.load_instantly_key() == "local-key-123"
    assert "INSTANTLY_API_KEY" not in os.environ


def test_gmail_truncation_fails_closed_and_send_via_gmail_scrubs_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INSTANTLY_API_KEY", "secret-instantly")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "test-stripe-dummy")
    rows_200 = [
        {"to": f"p{i}@example.com", "subject": LIVE_SUBJECT, "date": "Wed, 03 Dec 2026 12:00:00 +0000", "message_id": f"m{i}"}
        for i in range(200)
    ]
    with patch.object(launch_outreach.subprocess, "run", return_value=MagicMock(returncode=0, stdout=json.dumps(rows_200), stderr="")):
        with pytest.raises(RuntimeError, match="truncated"):
            launch_outreach.fetch_gmail_sent_receipts(LIVE_SUBJECT)

    with patch.object(launch_outreach.subprocess, "run", return_value=MagicMock(returncode=0, stdout='{"id": "msg-json-1"}', stderr="")) as mock_run:
        res = launch_outreach.send_via_gmail("target@example.com", LIVE_SUBJECT, "plain body")
    assert res["message_id"] == "msg-json-1" and res["rail"] == "gmail_cli"
    env_passed = mock_run.call_args.kwargs["env"]
    assert "INSTANTLY_API_KEY" not in env_passed and "STRIPE_SECRET_KEY" not in env_passed

    with patch.object(launch_outreach.subprocess, "run", return_value=MagicMock(returncode=0, stdout="Sent OK message_id=abc-99", stderr="")):
        assert launch_outreach.send_via_gmail("target@example.com", LIVE_SUBJECT, "plain")["message_id"] == "abc-99"
    with patch.object(launch_outreach.subprocess, "run", return_value=MagicMock(returncode=0, stdout="Sent OK", stderr="")):
        assert launch_outreach.send_via_gmail("target@example.com", LIVE_SUBJECT, "plain")["message_id"].startswith("gmail-")
    with patch.object(launch_outreach.subprocess, "run", return_value=MagicMock(returncode=1, stdout="", stderr="quota")):
        with pytest.raises(RuntimeError, match="gmail send failed"):
            launch_outreach.send_via_gmail("target@example.com", LIVE_SUBJECT, "plain")
