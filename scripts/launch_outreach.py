#!/usr/bin/env python3
"""Plain-text NDA-safe outreach dispatcher and live verifier for DeckTherm ASTM (M5/F8)."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from gmail_receipts import (  # noqa: E402
    check_gmail_status,
    fetch_gmail_sent_receipts,
    gmail_search_phrase,
    load_gmail_receipts as _load_gmail_receipts,
    send_via_gmail,
)
from instantly_client import (  # noqa: E402
    InstantlyClient,
    format_instantly_body,
    has_visible_email_text,
    index_emails_by_lead,
    verify_live_campaign,
)
from outreach_reports import (  # noqa: E402
    CAMPAIGN_NAME,
    HTML_TAG_RE,
    build_greeting_and_names,
    parse_copy_template,
    print_summary,
    render_for_prospect,
    validate_copy_constraints,
    write_outreach_outputs,
)

REPO_ROOT = SCRIPTS_DIR.parent
ENV_LOCAL = REPO_ROOT / ".env"
ENV_AUTONOMOUS = REPO_ROOT.parent / ".env.autonomous"
PROSPECTS_PATH = REPO_ROOT / "gtm" / "prospects_150.json"
COPY_PATH = REPO_ROOT / "gtm" / "outreach_copy.md"
SEND_LOG_PATH = REPO_ROOT / "gtm" / "outreach_send_log.json"
SUMMARY_PATH = REPO_ROOT / "gtm" / "outreach_summary.md"

__all__ = [
    "CAMPAIGN_NAME",
    "InstantlyClient",
    "build_and_write_outputs",
    "build_greeting_and_names",
    "check_gmail_status",
    "fetch_gmail_sent_receipts",
    "format_instantly_body",
    "gmail_search_phrase",
    "has_visible_email_text",
    "index_emails_by_lead",
    "load_gmail_receipts",
    "load_instantly_key",
    "parse_copy_template",
    "render_for_prospect",
    "run_live",
    "run_poll",
    "send_via_gmail",
    "subprocess",
    "validate_copy_constraints",
    "verify_live_campaign",
]


def load_gmail_receipts(subject: str, prev_log: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    return _load_gmail_receipts(subject, SEND_LOG_PATH, prev_log=prev_log)


def build_and_write_outputs(
    prospects: list[dict[str, Any]],
    campaign: dict[str, Any],
    instantly_leads: list[dict[str, Any]],
    instantly_emails: list[dict[str, Any]],
    gmail_receipts: dict[str, dict[str, Any]],
    capacity_snapshot: dict[str, int],
) -> dict[str, Any]:
    return write_outreach_outputs(
        prospects=prospects,
        campaign=campaign,
        instantly_leads=instantly_leads,
        instantly_emails=instantly_emails,
        gmail_receipts=gmail_receipts,
        capacity_snapshot=capacity_snapshot,
        send_log_path=SEND_LOG_PATH,
        summary_path=SUMMARY_PATH,
    )


def load_instantly_key() -> str:
    """Read INSTANTLY_API_KEY from env, local .env, or workspace .env.autonomous without mutating os.environ."""
    key = os.environ.get("INSTANTLY_API_KEY", "").strip()
    if key:
        return key
    for candidate in (ENV_LOCAL, ENV_AUTONOMOUS):
        if not candidate.is_file():
            continue
        for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if stripped.startswith("INSTANTLY_API_KEY="):
                val = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    return val
    raise RuntimeError("INSTANTLY_API_KEY not found in os.environ, .env, or .env.autonomous")


def run_dry_run(
    client: InstantlyClient, prospects: list[dict[str, Any]], raw_copy: str, subject: str, body: str
) -> None:
    errs = validate_copy_constraints(raw_copy, subject, body, check_urls=True)
    if errs:
        raise SystemExit(f"Copy validation failed: {errs}")
    samples: dict[str, dict[str, str]] = {}
    for p in prospects:
        subj, msg, vm = render_for_prospect(subject, body, p)
        if HTML_TAG_RE.search(subj) or HTML_TAG_RE.search(msg):
            raise SystemExit(f"Rendered HTML tag detected for {p['id']}")
        samples.setdefault(p["source"], {"id": p["id"], "greeting": vm["greeting"], "hook": vm["hook"]})
    print(json.dumps({
        "mode": "dry-run",
        "prospects_loaded": len(prospects),
        "copy_validation": "PASS",
        "instantly_plan": client.get_plan_capacity(),
        "active_instantly_accounts": len(client.get_active_accounts()),
        "gmail_authenticated": bool(check_gmail_status().get("authenticated")),
        "sample_personalizations_anonymized": samples,
    }, indent=2))


def _dispatch_gmail(
    targets: list[dict[str, Any]], gmail_receipts: dict[str, dict[str, Any]], subject: str, body: str
) -> None:
    pending = [p for p in targets if p["email"].strip().lower() not in gmail_receipts]
    if not pending:
        return
    if not check_gmail_status().get("authenticated"):
        raise RuntimeError(f"Gmail CLI required for {len(pending)} leads but not authenticated")
    for idx, p in enumerate(pending):
        subj, msg, _ = render_for_prospect(subject, body, p)
        if HTML_TAG_RE.search(subj) or HTML_TAG_RE.search(msg):
            raise RuntimeError(f"Rendered HTML tag detected for {p['id']}")
        em = p["email"].strip().lower()
        gmail_receipts[em] = send_via_gmail(em, subj, msg)
        if idx + 1 < len(pending):
            time.sleep(2.5)


def run_live(
    client: InstantlyClient,
    prospects: list[dict[str, Any]],
    raw_copy: str,
    subject: str,
    body: str,
    rescue_blank: bool = False,
) -> None:
    errs = validate_copy_constraints(raw_copy, subject, body, check_urls=True)
    if errs:
        raise SystemExit(f"Copy validation failed: {errs}")
    accts = client.get_active_accounts()
    if not accts:
        raise RuntimeError("No active Instantly sender accounts found")
    campaign, created = client.get_or_create_campaign(CAMPAIGN_NAME, subject, body, [a["email"] for a in accts])
    verify_live_campaign(campaign, subject)
    campaign_id = str(campaign["id"])

    existing_leads = client.list_campaign_leads(campaign_id)
    existing_emails = {str(ld.get("email") or "").strip().lower() for ld in existing_leads if ld.get("email")}
    gmail_receipts = load_gmail_receipts(subject)
    remaining = client.get_plan_capacity()["remaining_in_plan"]

    instantly_targets: list[dict[str, Any]] = []
    overflow_targets: list[dict[str, Any]] = []
    seen_overflow: set[str] = set()
    new_instantly = 0
    for p in prospects:
        em = p["email"].strip().lower()
        if em in gmail_receipts:
            overflow_targets.append(p)
            seen_overflow.add(em)
        elif em in existing_emails:
            instantly_targets.append(p)
        elif new_instantly < remaining:
            instantly_targets.append(p)
            new_instantly += 1
        else:
            overflow_targets.append(p)
            seen_overflow.add(em)

    to_upload = [p for p in instantly_targets if p["email"].strip().lower() not in existing_emails]
    upload_summary: dict[str, Any] = {"uploaded": 0, "skipped": 0, "duplicated": 0}
    if to_upload:
        payload = []
        for p in to_upload:
            _, _, vm = render_for_prospect(subject, body, p)
            payload.append({
                "email": p["email"].strip().lower(),
                "first_name": vm["first_name"],
                "last_name": vm["last_name"],
                "company_name": vm["company"],
                "website": p["website"],
                "personalization": vm["hook"],
                "custom_variables": {
                    k: vm[k] for k in ("greeting", "hook", "company", "credentials", "state_or_country", "prospect_id")
                },
            })
        resp = client.add_leads(campaign_id, payload, batch_tag="initial")
        upload_summary = {
            "uploaded": int(resp.get("leads_uploaded") or 0),
            "skipped": int(resp.get("skipped_count") or 0),
            "duplicated": int(resp.get("duplicated_leads") or 0),
            "remaining_in_plan": resp.get("remaining_in_plan"),
        }

    if rescue_blank:
        existing_email_recs = index_emails_by_lead(client.list_campaign_emails(campaign_id))
        prospect_by_email = {p["email"].strip().lower(): p for p in prospects}
        for ld in existing_leads:
            em = str(ld.get("email") or "").strip().lower()
            if (
                ld.get("status") == 3
                and em in prospect_by_email
                and em not in gmail_receipts
                and em not in seen_overflow
                and not has_visible_email_text(existing_email_recs.get(em))
            ):
                overflow_targets.append(prospect_by_email[em])
                seen_overflow.add(em)

    _dispatch_gmail(overflow_targets, gmail_receipts, subject, body)
    client.activate_campaign(campaign_id)

    expected_in_camp = {p["email"].strip().lower() for p in instantly_targets}
    instantly_leads = client.list_campaign_leads(campaign_id)
    in_camp = {str(ld.get("email") or "").strip().lower() for ld in instantly_leads if ld.get("email")}
    if to_upload and not expected_in_camp.issubset(in_camp):
        for delay in (2.0, 4.0, 6.0):
            time.sleep(delay)
            instantly_leads = client.list_campaign_leads(campaign_id)
            in_camp = {str(ld.get("email") or "").strip().lower() for ld in instantly_leads if ld.get("email")}
            if expected_in_camp.issubset(in_camp):
                break

    uploaded_set = {p["email"].strip().lower() for p in to_upload} if upload_summary.get("uploaded", 0) >= len(to_upload) else set()
    for p in prospects:
        em = p["email"].strip().lower()
        if em not in in_camp and em not in uploaded_set and em not in gmail_receipts and em not in seen_overflow:
            overflow_targets.append(p)
            seen_overflow.add(em)
    _dispatch_gmail(overflow_targets, gmail_receipts, subject, body)

    campaign_live = client.get_campaign(campaign_id)
    verify_live_campaign(campaign_live, subject, leads=instantly_leads)
    log_data = build_and_write_outputs(
        prospects, campaign_live, instantly_leads, client.list_campaign_emails(campaign_id), gmail_receipts, client.get_plan_capacity()
    )
    print_summary("live", campaign_live, log_data, campaign_created=created, upload_summary=upload_summary)


def run_poll(client: InstantlyClient, prospects: list[dict[str, Any]], subject: str) -> None:
    if not SEND_LOG_PATH.is_file():
        raise SystemExit(f"Cannot poll: {SEND_LOG_PATH} does not exist")
    prev = json.loads(SEND_LOG_PATH.read_text(encoding="utf-8"))
    campaign_id = str(prev.get("campaign_id") or "").strip()
    if not campaign_id:
        raise SystemExit("Missing campaign_id in outreach_send_log.json")
    campaign_live = client.get_campaign(campaign_id)
    instantly_leads = client.list_campaign_leads(campaign_id)
    verify_live_campaign(campaign_live, subject, leads=instantly_leads)
    log_data = build_and_write_outputs(
        prospects,
        campaign_live,
        instantly_leads,
        client.list_campaign_emails(campaign_id),
        load_gmail_receipts(subject, prev),
        client.get_plan_capacity(),
    )
    print_summary("poll", campaign_live, log_data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeckTherm ASTM plain-text outreach dispatcher (M5/F8)")
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--dry-run", action="store_true", help="Validate copy, personalizations, and live capacity (default)")
    grp.add_argument("--live", action="store_true", help="Create/activate Instantly campaign, upload leads, and send overflow")
    grp.add_argument("--poll", action="store_true", help="Re-poll live Instantly state and refresh send log without sending")
    parser.add_argument("--rescue-blank", action="store_true", help="Explicitly re-send via Gmail for status==3 leads lacking visible body")
    args = parser.parse_args(argv)
    prospects = json.loads(PROSPECTS_PATH.read_text(encoding="utf-8"))
    if len(prospects) != 150:
        raise SystemExit(f"Expected 150 prospects, got {len(prospects)}")
    raw_copy, subject, body = parse_copy_template(COPY_PATH)
    with InstantlyClient(load_instantly_key()) as client:
        if args.live:
            run_live(client, prospects, raw_copy, subject, body, rescue_blank=args.rescue_blank)
        elif args.poll:
            run_poll(client, prospects, subject)
        else:
            run_dry_run(client, prospects, raw_copy, subject, body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
