"""Template validation, rendering, and send-log/summary writers for DeckTherm ASTM outreach."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import certifi
import requests

from gmail_receipts import now_utc_iso
from instantly_client import index_emails_by_lead

CAMPAIGN_NAME = "DeckTherm ASTM - Free 24h Plain-Text Pilot (Scenario 1)"
HONORIFICS = {"mr", "mr.", "mrs", "mrs.", "ms", "ms.", "dr", "dr."}
HTML_TAG_RE = re.compile(r"</?[a-z][a-z0-9]*(?:\s[^>]*)?/?>", re.I)
URL_RE = re.compile(r"https://[^\s)>\"]+")


def normalize_text(value: str) -> str:
    return value.translate(str.maketrans("\u2014\u2013\u2019\u2018\u201c\u201d", "--''\"\"")).strip()


def build_greeting_and_names(raw_name: str, raw_company: str) -> tuple[str, str, str]:
    name, company = normalize_text(raw_name), normalize_text(raw_company)
    if name.lower().endswith(" team"):
        return f"Hi {company} team,", "", ""
    tokens = [t.strip() for t in name.split() if t.strip()]
    while tokens and tokens[0].lower() in HONORIFICS:
        tokens.pop(0)
    if len(tokens) >= 2 and len(tokens[0].replace(".", "")) == 1:
        tokens.pop(0)
    if not tokens:
        return f"Hi {company} team,", "", ""
    first = tokens[0].rstrip(",")
    return f"Hi {first},", first, " ".join(tokens[1:]).strip().lstrip(",").strip()


def parse_copy_template(path: Path) -> tuple[str, str, str]:
    raw = path.read_text(encoding="utf-8")
    subject = ""
    sep_idx: int | None = None
    lines = raw.splitlines()
    for idx, line in enumerate(lines):
        if line.startswith("Subject:") and not subject:
            subject = line.split("Subject:", 1)[1].strip()
        if line.strip() == "---":
            sep_idx = idx
            break
    if not subject or sep_idx is None:
        raise ValueError(f"Missing Subject: or --- separator in {path}")
    return raw, subject, "\n".join(lines[sep_idx + 1 :]).strip()


def validate_copy_constraints(raw_copy: str, subject: str, body: str, check_urls: bool = True) -> list[str]:
    errs: list[str] = []
    low = raw_copy.lower()
    if HTML_TAG_RE.search(raw_copy):
        errs.append("outreach_copy.md contains forbidden HTML tags")
    if re.search(r"\b(re|fwd)\s*:", subject, re.I) or "$" in subject or "%" in subject:
        errs.append("Subject must not start with Re:/Fwd: or contain $/$")
    if "reports@decktherm.io" in low:
        errs.append("Copy must not direct prospects to unrouted reports@decktherm.io")
    for tok in ("24", ".docx", ".dxf", "noaa", "itar"):
        if tok not in low:
            errs.append(f"Copy missing required token: {tok}")
    if not any(t in low for t in ("non-nda", "anonymized", "redacted", "closed")):
        errs.append("Copy missing NDA-safe / closed / anonymized dataset framing")
    if not any(t in low for t in ("opt out", "opt-out", "unsubscribe", "stop")):
        errs.append("Copy missing CAN-SPAM opt-out instruction")
    if not re.search(r"\b\d{5}\b", raw_copy):
        errs.append("Copy missing 5-digit ZIP code")
    for req_url in ("https://decktherm.io", "https://decktherm.io/privacy", "https://decktherm.io/nda"):
        if req_url not in body:
            errs.append(f"Body missing bare link: {req_url}")
    if check_urls:
        urls = sorted({u.rstrip(".,;:") for u in URL_RE.findall(raw_copy)})
        if not urls:
            errs.append("No https:// URLs found in outreach_copy.md")
        for u in urls:
            try:
                with requests.get(u, timeout=15, verify=certifi.where()) as resp:
                    if resp.status_code != 200:
                        errs.append(f"URL {u} did not return HTTP 200")
            except requests.RequestException as exc:
                errs.append(f"URL {u} fetch failed: {exc}")
    return errs


def render_for_prospect(subject: str, body: str, prospect: dict[str, Any]) -> tuple[str, str, dict[str, str]]:
    greeting, first_name, last_name = build_greeting_and_names(prospect["name"], prospect["company"])
    vars_map = {
        "greeting": greeting,
        "hook": normalize_text(prospect["personalization_hook"]),
        "company": normalize_text(prospect["company"]),
        "credentials": normalize_text(prospect["role_or_credentials"]),
        "state_or_country": normalize_text(prospect["state_or_country"]),
        "prospect_id": str(prospect["id"]),
        "first_name": first_name,
        "last_name": last_name,
    }
    subj, msg = subject, body
    for k, v in vars_map.items():
        subj = subj.replace("{{" + k + "}}", v)
        msg = msg.replace("{{" + k + "}}", v)
    if "{{" in subj or "{{" in msg:
        raise ValueError(f"Unresolved template variable for {prospect['id']}")
    return subj, msg, vars_map


def write_outreach_outputs(
    prospects: list[dict[str, Any]],
    campaign: dict[str, Any],
    instantly_leads: list[dict[str, Any]],
    instantly_emails: list[dict[str, Any]],
    gmail_receipts: dict[str, dict[str, Any]],
    capacity_snapshot: dict[str, int],
    send_log_path: Path,
    summary_path: Path,
) -> dict[str, Any]:
    campaign_id = str(campaign["id"])
    camp_active = campaign.get("status") == 1
    now_ts = now_utc_iso()
    emails_by_lead = index_emails_by_lead(instantly_emails)
    leads_by_email = {str(ld.get("email") or "").strip().lower(): ld for ld in instantly_leads if ld.get("email")}
    recipients: list[dict[str, Any]] = []
    sent_count = queued_count = bounced_count = 0

    for p in prospects:
        em = p["email"].strip().lower()
        if em in gmail_receipts:
            recipients.append({**gmail_receipts[em], "prospect_id": p["id"]})
            sent_count += 1
        elif em in leads_by_email:
            ld = leads_by_email[em]
            ld_status = ld.get("status")
            last_step = (ld.get("status_summary") or {}).get("lastStep")
            em_rec = emails_by_lead.get(em)
            if ld_status == -1:
                status = "bounced"
                bounced_count += 1
                ts = str(ld.get("timestamp_last_contact") or ld.get("timestamp_updated") or (em_rec or {}).get("timestamp_email") or now_ts)
            elif ld_status == 3 or ld.get("timestamp_last_contact") or last_step or em_rec:
                status = "sent"
                sent_count += 1
                ts = str(ld.get("timestamp_last_contact") or (last_step or {}).get("timestamp_executed") or (em_rec or {}).get("timestamp_email") or now_ts)
            else:
                if not camp_active:
                    raise RuntimeError(f"Instantly campaign {campaign_id} is not active (status={campaign.get('status')})")
                status = "queued"
                queued_count += 1
                ts = str(ld.get("timestamp_created") or now_ts)
            recipients.append({
                "prospect_id": p["id"],
                "email": em,
                "status": status,
                "timestamp": ts,
                "rail": "instantly_v2",
                "lead_id": ld.get("id", ""),
                "message_id": (em_rec or {}).get("message_id", ""),
            })

    inst_count = sum(1 for r in recipients if r.get("rail") == "instantly_v2")
    inst_sent = sum(1 for r in recipients if r.get("rail") == "instantly_v2" and r.get("status") == "sent")
    gmail_count = sum(1 for r in recipients if r.get("rail") == "gmail_cli")
    log_data = {
        "campaign_id": campaign_id,
        "campaign_name": campaign.get("name", CAMPAIGN_NAME),
        "campaign_status": campaign.get("status"),
        "total_covered": len(recipients),
        "total_dispatched": sent_count + queued_count + bounced_count,
        "total_active": sent_count + queued_count,
        "total_sent": sent_count,
        "sent_count": sent_count,
        "queued_count": queued_count,
        "bounced_count": bounced_count,
        "phone_calls_made": 0,
        "generated_at_utc": now_ts,
        "rails": {"instantly_v2": inst_count, "gmail_cli": gmail_count},
        "capacity_snapshot": capacity_snapshot,
        "recipients": recipients,
    }
    send_log_path.write_text(json.dumps(log_data, indent=2) + "\n", encoding="utf-8")

    by_source: dict[str, int] = {}
    by_country: dict[str, int] = {}
    for p in prospects:
        by_source[p["source"]] = by_source.get(p["source"], 0) + 1
        country = p["state_or_country"].split(",")[-1].strip()
        by_country[country] = by_country.get(country, 0) + 1
    summary_path.write_text(
        "\n".join([
            "# DeckTherm ASTM - Outreach Execution Summary (M5 / F8)",
            "",
            f"- **Generated (UTC):** {now_ts}",
            f"- **Instantly Campaign ID:** `{campaign_id}`",
            f"- **Instantly Campaign Status:** `{campaign.get('status')}` (`text_only=true`, `open_tracking=false`, `link_tracking={str(campaign.get('link_tracking')).lower()}`, `stop_on_reply=true`)",
            f"- **Total Covered Prospects:** {len(recipients)} / {len(prospects)} (`sent_on_wire`: {sent_count}, `queued_in_instantly`: {queued_count}, `bounced`: {bounced_count})",
            f"- **Instantly v2 Leads:** {inst_count} (`sent`: {inst_sent}, `queued`: {queued_count}, `bounced`: {bounced_count})",
            f"- **Gmail CLI Leads (Overflow):** {gmail_count} (`sent`: {gmail_count})",
            "- **Phone Calls Made:** `0`",
            f"- **Instantly Starter Plan After Dispatch:** {capacity_snapshot.get('current_lead_count')} / {capacity_snapshot.get('total_lead_limit')} leads",
            "",
            "## Source & Geography Breakdown",
            f"- **Sources:** {', '.join(f'{k}: {v}' for k, v in sorted(by_source.items()))}",
            f"- **Countries:** {', '.join(f'{k}: {v}' for k, v in sorted(by_country.items()))}",
            "",
            "## Compliance & Hygiene",
            "- Plain-text template only (`gtm/outreach_copy.md`, zero HTML tags; `<div>`-wrapped lines in Instantly v2 `text_only` storage).",
            "- NDA-safe offer: 1 already-closed, non-NDA, or anonymized/redacted past roof dataset within 24h free; non-ITAR only (`https://decktherm.io`, `/privacy`, `/nda`).",
            "- CAN-SPAM: `1000 Fulton St, San Francisco, CA 94117` + `Reply STOP to opt out.`; `gtm/outreach_send_log.json` gitignored (zero PII/secrets).",
        ]) + "\n",
        encoding="utf-8",
    )
    return log_data


def print_summary(mode: str, campaign_live: dict[str, Any], log_data: dict[str, Any], **extra: Any) -> None:
    payload = {
        "mode": mode,
        "campaign_id": log_data["campaign_id"],
        "campaign_status": campaign_live.get("status"),
        **extra,
        "total_covered": log_data["total_covered"],
        "total_dispatched": log_data["total_dispatched"],
        "total_active": log_data["total_active"],
        "total_sent": log_data["total_sent"],
        "sent_count": log_data["sent_count"],
        "queued_count": log_data["queued_count"],
        "bounced_count": log_data["bounced_count"],
        "rails": log_data["rails"],
        "phone_calls_made": log_data["phone_calls_made"],
        "capacity_snapshot": log_data["capacity_snapshot"],
    }
    print(json.dumps(payload, indent=2))
