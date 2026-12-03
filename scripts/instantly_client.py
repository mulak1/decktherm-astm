"""Instantly v2 API client and live campaign validators for DeckTherm ASTM."""

from __future__ import annotations

import hashlib
import html
import re
from typing import Any

import certifi
import requests

INSTANTLY_BASE = "https://api.instantly.ai/api/v2"


def format_instantly_body(body: str) -> str:
    """Wrap plain-text lines in Instantly v2 text_only <div> blocks."""
    return "".join(
        f"<div>{html.escape(line, quote=False)}</div>" if line else "<div><br /></div>"
        for line in body.splitlines()
    )


def has_visible_email_text(em_rec: dict[str, Any] | None) -> bool:
    """Return True if an Instantly email record contains non-empty visible body text."""
    if not em_rec:
        return False
    body = em_rec.get("body")
    if isinstance(body, dict):
        raw = str(body.get("html") or body.get("text") or "")
    else:
        raw = str(body or em_rec.get("content_preview") or "")
    return bool(html.unescape(re.sub(r"<[^>]+>", "", raw)).strip())


def index_emails_by_lead(instantly_emails: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Index Instantly email records by normalized lowercase recipient email."""
    out: dict[str, dict[str, Any]] = {}
    for em in instantly_emails:
        raw_to = em.get("to_address_email_list")
        if isinstance(raw_to, str):
            fallback = raw_to.split(",", 1)[0]
        elif isinstance(raw_to, list) and raw_to:
            fallback = str(raw_to[0] or "")
        else:
            fallback = ""
        lead_email = str(em.get("lead") or fallback or "").strip().lower()
        if lead_email:
            out[lead_email] = em
    return out


class InstantlyClient:
    """Bounded, context-managed Instantly v2 HTTP client."""

    def __init__(self, api_key: str) -> None:
        self.session = requests.Session()
        self.session.headers.update(
            {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        )

    def __enter__(self) -> InstantlyClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self.session.close()

    def req(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self.session.request(
            method, f"{INSTANTLY_BASE}{path}", verify=certifi.where(), timeout=30, **kwargs
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Instantly {method} {path} -> HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json() if resp.content else {}

    def _paginate(self, method: str, path: str, max_pages: int = 100, **kwargs: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(max_pages):
            kw = {k: (dict(v) if isinstance(v, dict) else v) for k, v in kwargs.items()}
            if cursor:
                kw["json" if method == "POST" else "params"]["starting_after"] = cursor
            data = self.req(method, path, **kw)
            batch = data.get("items") or []
            items.extend(batch)
            next_cursor = data.get("next_starting_after")
            if not next_cursor or not batch:
                return items
            next_str = str(next_cursor)
            if next_str in seen_cursors:
                raise RuntimeError(f"Instantly pagination cursor cycle detected on {path}: {next_str!r}")
            seen_cursors.add(next_str)
            cursor = next_str
        raise RuntimeError(f"Instantly pagination exceeded max_pages={max_pages} on {path}")

    def get_plan_capacity(self) -> dict[str, int]:
        bundle = (self.req("GET", "/workspace-billing/plan-details").get("subscriptions") or {}).get("bundle") or {}
        limit = int(bundle.get("total_lead_limit") or 0)
        used = int(bundle.get("current_lead_count") or 0)
        return {"total_lead_limit": limit, "current_lead_count": used, "remaining_in_plan": max(0, limit - used)}

    def get_active_accounts(self) -> list[dict[str, Any]]:
        accounts = self._paginate("GET", "/accounts", params={"limit": 100})
        return [a for a in accounts if a.get("status") == 1 and a.get("provider_code") != 11]

    def pause_campaign(self, cid: str) -> dict[str, Any]:
        return self.req("POST", f"/campaigns/{cid}/pause", json={})

    def patch_campaign(self, cid: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.req("PATCH", f"/campaigns/{cid}", json=payload)

    def activate_campaign(self, cid: str) -> dict[str, Any]:
        return self.req("POST", f"/campaigns/{cid}/activate", json={})

    def get_campaign(self, cid: str) -> dict[str, Any]:
        return self.req("GET", f"/campaigns/{cid}")

    def get_or_create_campaign(
        self, name: str, subject: str, body: str, email_list: list[str]
    ) -> tuple[dict[str, Any], bool]:
        seq_body = format_instantly_body(body)
        sequences = [
            {
                "steps": [
                    {
                        "type": "email",
                        "delay": 0,
                        "delay_unit": "days",
                        "variants": [{"subject": subject, "body": seq_body}],
                    }
                ]
            }
        ]
        req_vars = ["greeting", "hook", "company", "credentials", "state_or_country", "prospect_id"]
        campaigns = self._paginate("GET", "/campaigns", params={"limit": 100})
        found = next((self.get_campaign(str(c["id"])) for c in campaigns if c.get("name") == name), None)
        created = False
        if found is None:
            payload = {
                "name": name,
                "text_only": True,
                "first_email_text_only": True,
                "open_tracking": False,
                "link_tracking": False,
                "stop_on_reply": True,
                "insert_unsubscribe_header": False,
                "daily_limit": 150,
                "email_list": email_list,
                "campaign_schedule": {
                    "schedules": [
                        {
                            "name": "Default Schedule",
                            "timing": {"from": "07:00", "to": "19:00"},
                            "days": {str(i): True for i in range(7)},
                            "timezone": "America/Detroit",
                        }
                    ]
                },
                "sequences": sequences,
            }
            found = self.req("POST", "/campaigns", json=payload)
            created = True
            if found.get("status") == 1:
                found = self.pause_campaign(str(found["id"]))

        v0 = (((found.get("sequences") or [{}])[0].get("steps") or [{}])[0].get("variants") or [{}])[0]
        needs_patch = (
            v0.get("body") != seq_body
            or v0.get("subject") != subject
            or found.get("text_only") is not True
            or found.get("first_email_text_only") is not True
            or found.get("open_tracking") is not False
            or found.get("link_tracking") is True
        )
        if needs_patch:
            if found.get("status") == 1:
                self.pause_campaign(str(found["id"]))
            found = self.patch_campaign(
                str(found["id"]),
                {
                    "sequences": sequences,
                    "text_only": True,
                    "first_email_text_only": True,
                    "open_tracking": False,
                    "link_tracking": False,
                    "insert_unsubscribe_header": False,
                },
            )
        cv = found.get("custom_variables") or {}
        if any(not cv.get(k) for k in req_vars):
            self.req("POST", f"/campaigns/{found['id']}/variables", json={"variables": req_vars})
        return self.get_campaign(str(found["id"])), created

    def list_campaign_leads(self, cid: str) -> list[dict[str, Any]]:
        return self._paginate("POST", "/leads/list", json={"campaign": cid, "limit": 100})

    def list_campaign_emails(self, cid: str) -> list[dict[str, Any]]:
        return self._paginate("GET", "/emails", params={"campaign_id": cid, "limit": 100})

    def add_leads(self, cid: str, leads_payload: list[dict[str, Any]], batch_tag: str) -> dict[str, Any]:
        emails_key = ",".join(sorted(str(ld.get("email") or "").strip().lower() for ld in leads_payload))
        digest = hashlib.sha256(f"{cid}:{batch_tag}:{emails_key}".encode("utf-8")).hexdigest()[:16]
        return self.req(
            "POST",
            "/leads/add",
            json={
                "campaign_id": cid,
                "idempotency_key": f"dt-m5-{digest}",
                "skip_if_in_workspace": False,
                "skip_if_in_campaign": True,
                "leads": leads_payload,
            },
        )


def verify_live_campaign(
    campaign: dict[str, Any], subject: str, leads: list[dict[str, Any]] | None = None
) -> None:
    """Assert live Instantly campaign preserves plain-text, tracking, and CAN-SPAM invariants."""
    v0 = (((campaign.get("sequences") or [{}])[0].get("steps") or [{}])[0].get("variants") or [{}])[0]
    if v0.get("subject") != subject:
        raise RuntimeError(f"Live campaign subject mismatch: {v0.get('subject')!r}")
    raw_body = str(v0.get("body") or "")
    plain = html.unescape(re.sub(r"<[^>]+>", "\n", raw_body))
    if "<div>" not in raw_body or len(plain.strip()) < 200:
        raise RuntimeError(f"Live campaign sequence body missing <div> blocks or empty (plain_len={len(plain.strip())})")
    required_tokens = (
        "{{greeting}}",
        "{{hook}}",
        "ASTM C1153",
        "https://decktherm.io",
        "https://decktherm.io/privacy",
        "https://decktherm.io/nda",
        "1000 Fulton St",
        "Reply STOP to opt out.",
    )
    for tok in required_tokens:
        if tok not in plain:
            raise RuntimeError(f"Live campaign sequence missing required token: {tok}")
    if (
        campaign.get("text_only") is not True
        or campaign.get("open_tracking") is not False
        or campaign.get("link_tracking") is True
    ):
        raise RuntimeError(
            f"Live campaign flags invalid: text_only={campaign.get('text_only')}, "
            f"open={campaign.get('open_tracking')}, link={campaign.get('link_tracking')}"
        )
    cv = campaign.get("custom_variables") or {}
    if not cv.get("greeting") or not cv.get("hook"):
        raise RuntimeError(f"Live campaign missing greeting/hook custom_variables: {cv}")
    for ld in leads or []:
        pl = ld.get("payload") or {}
        if not str(pl.get("greeting") or "").strip() or not str(pl.get("hook") or "").strip():
            raise RuntimeError(f"Lead {ld.get('id')} missing greeting/hook payload")
