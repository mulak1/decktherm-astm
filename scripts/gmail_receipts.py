"""Gmail CLI subprocess helpers for overflow sends and receipt reconciliation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

GMAIL_SEARCH_LIMIT = 200
_SCRUBBED_ENV_KEYS = {"INSTANTLY_API_KEY", "GODADDY_API_SECRET", "VERCEL_TOKEN", "STRIPE_SECRET_KEY", "RESEND_API_KEY"}


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _gmail_env() -> dict[str, str]:
    """Return subprocess environment stripped of unrelated API secrets."""
    return {k: v for k, v in os.environ.items() if k not in _SCRUBBED_ENV_KEYS}


def check_gmail_status() -> dict[str, Any]:
    try:
        res = subprocess.run(
            ["gmail", "status"], capture_output=True, text=True, timeout=25, env=_gmail_env()
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"authenticated": False, "error": str(exc)}
    if res.returncode != 0:
        return {"authenticated": False, "error": res.stderr.strip()}
    try:
        return json.loads(res.stdout)
    except json.JSONDecodeError:
        return {"authenticated": "authenticated" in res.stdout.lower()}


def gmail_search_phrase(subject: str, max_len: int = 40) -> str:
    """Trim subject on a word boundary (and strip quotes) for Gmail search queries."""
    normalized = " ".join(subject.replace('"', "").split())
    if max_len <= 0 or not normalized:
        return ""
    if len(normalized) <= max_len:
        return normalized
    head = normalized[: max_len + 1]
    return head.rsplit(" ", 1)[0] if " " in head else normalized[:max_len]


def fetch_gmail_sent_receipts(subject: str) -> dict[str, dict[str, Any]]:
    """Query Gmail Sent folder for exact subject receipts; fail closed if truncated at limit."""
    res = None
    cmd = ["gmail", "search", f'in:sent "{gmail_search_phrase(subject)}"', "--max", str(GMAIL_SEARCH_LIMIT), "--json"]
    for attempt in range(2):
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=25, env=_gmail_env())
            break
        except subprocess.TimeoutExpired as exc:
            if attempt == 1:
                raise RuntimeError(f"gmail search timed out: {exc}") from exc
        except OSError as exc:
            raise RuntimeError(f"gmail search OS error: {exc}") from exc
    if res is None or res.returncode != 0:
        raise RuntimeError(f"gmail search failed: {getattr(res, 'stderr', '').strip()[:200]}")
    try:
        rows = json.loads(res.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"gmail search invalid JSON: {exc}") from exc
    if not isinstance(rows, list):
        raise RuntimeError("gmail search did not return a JSON list")
    if len(rows) >= GMAIL_SEARCH_LIMIT:
        raise RuntimeError(
            f"gmail search returned {len(rows)} rows (>= {GMAIL_SEARCH_LIMIT}); results truncated — refusing to proceed with incomplete receipts."
        )

    receipts: dict[str, dict[str, Any]] = {}
    parsed_flags: dict[str, bool] = {}
    for row in rows:
        to_email = parseaddr(str(row.get("to") or ""))[1].strip().lower()
        if row.get("subject") != subject or not to_email:
            continue
        parsed_ok = True
        try:
            dt = parsedate_to_datetime(str(row.get("date") or ""))
            ts = (
                (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc))
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z")
            )
        except (TypeError, ValueError):
            parsed_ok = False
            ts = now_utc_iso()
        prev = receipts.get(to_email)
        if prev is not None:
            prev_ok = parsed_flags.get(to_email, False)
            if prev_ok and not parsed_ok:
                continue
            if parsed_ok == prev_ok and ts < str(prev.get("timestamp") or ""):
                continue
        parsed_flags[to_email] = parsed_ok
        receipts[to_email] = {
            "email": to_email,
            "status": "sent",
            "timestamp": ts,
            "rail": "gmail_cli",
            "message_id": str(row.get("message_id") or f"gmail-uid-{row.get('uid', '')}"),
        }
    return receipts


def load_gmail_receipts(
    subject: str, send_log_path: Path, prev_log: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    data = (
        prev_log
        if prev_log is not None
        else (json.loads(send_log_path.read_text(encoding="utf-8")) if send_log_path.is_file() else {})
    )
    receipts = {
        str(r["email"]).strip().lower(): r
        for r in (data.get("recipients") or [])
        if r.get("rail") == "gmail_cli" and r.get("email")
    }
    receipts.update(fetch_gmail_sent_receipts(subject))
    return receipts


def send_via_gmail(to_email: str, subject: str, body: str) -> dict[str, Any]:
    res = subprocess.run(
        ["gmail", "send", "--to", to_email, "--subject", subject, "--body", body],
        capture_output=True,
        text=True,
        timeout=60,
        env=_gmail_env(),
    )
    if res.returncode != 0:
        raise RuntimeError(f"gmail send failed (exit {res.returncode}): {res.stderr.strip()[:200]}")
    ts = now_utc_iso()
    raw = res.stdout.strip()
    msg_id = ""
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            msg_id = str(parsed.get("id") or parsed.get("message_id") or parsed.get("threadId") or "")
    except json.JSONDecodeError:
        m = re.search(r"(?:id|message[_ ]id)\s*[:=]\s*([A-Za-z0-9_<>.@-]+)", raw, re.I)
        msg_id = m.group(1) if m else ""
    fallback_id = f"gmail-{hashlib.sha256(f'{to_email}:{ts}'.encode('utf-8')).hexdigest()[:12]}"
    return {
        "email": to_email.lower(),
        "status": "sent",
        "timestamp": ts,
        "rail": "gmail_cli",
        "message_id": msg_id or fallback_id,
    }
