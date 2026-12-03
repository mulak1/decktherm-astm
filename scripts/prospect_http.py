"""SSRF-safe HTTP, DNS MX verification, and CSV sanitization for prospect sourcing."""

from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import time
from typing import Any
from urllib.parse import urljoin, urlparse

import certifi
import requests

from directory_parsers import extract_meta_snippet, is_valid_rfc1123_domain, origin_host

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
FREE_DOMAINS = set(
    "gmail.com yahoo.com hotmail.com outlook.com aol.com icloud.com me.com live.com msn.com "
    "protonmail.com proton.me pm.me comcast.net sbcglobal.net verizon.net att.net netscape.net "
    "earthlink.net cox.net shaw.ca rogers.com telus.net bell.net sympatico.ca insightbb.com "
    "charter.net xmission.com qwestoffice.net nas.com srt.com bellsouth.net windstream.net "
    "centurylink.net frontier.com optonline.net optimum.net juno.com gmx.com prodigy.net "
    "twcny.rr.com rr.com sasktel.net mindspring.com mac.com ymail.com rocketmail.com fastmail.com "
    "hushmail.com zoho.com mail.com usa.net ameritech.net pacbell.net swbell.net suddenlink.net "
    "mediacombb.net wideopenwest.com videotron.ca cogeco.ca eastlink.ca".split()
)
PARKED_KW = (
    "domain for sale",
    "buy this domain",
    "this domain is for sale",
    "is available for purchase",
    "sedoparking",
    "hugedomains",
    "afternic",
    "domain parking",
    "parked domain",
    "best payout online casinos",
    "account suspended",
    "page cannot be displayed",
    "error. page cannot be displayed",
)


def make_session() -> requests.Session:
    session = requests.Session()
    session.verify = certifi.where()
    session.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return session


def is_free_domain(dom: str) -> bool:
    d = dom.lower().strip(".")
    return d in FREE_DOMAINS or any(d.endswith("." + f) for f in FREE_DOMAINS)


def sanitize_csv_cell(value: str) -> str:
    """Neutralize spreadsheet formula injection (CWE-1236) on CSV export."""
    if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def validate_public_http_url(url: str, allowed_hosts: set[str] | None = None) -> str:
    """Reject non-http(s) URLs, disallowed hosts, and non-global (loopback/LAN/metadata) IPs."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or not host:
        raise ValueError(f"Disallowed URL scheme or missing host: {url!r}")
    if allowed_hosts is not None and host not in allowed_hosts:
        raise ValueError(f"URL host {host!r} not in allow-list {sorted(allowed_hosts)}")
    try:
        ip_obj = ipaddress.ip_address(host)
        if not ip_obj.is_global:
            raise ValueError(f"Blocked non-global IP target: {host}")
    except ValueError as exc:
        if "Blocked non-global IP" in str(exc):
            raise
        if not is_valid_rfc1123_domain(host):
            raise ValueError(f"Invalid hostname: {host!r}")
        for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP):
            ip = ipaddress.ip_address(info[4][0])
            if not ip.is_global:
                raise ValueError(f"Hostname {host!r} resolved to non-global IP {ip}")
    return url


def _read_capped_body(resp: requests.Response, max_bytes: int = MAX_RESPONSE_BYTES) -> bytes:
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_content(8192):
        if not chunk:
            continue
        remaining = max_bytes - total
        if remaining <= 0:
            break
        chunks.append(chunk[:remaining])
        total += min(len(chunk), remaining)
        if total >= max_bytes:
            break
    return b"".join(chunks)


def http_req(
    session: requests.Session,
    method: str,
    url: str,
    *,
    allowed_hosts: set[str] | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    **kw: Any,
) -> tuple[int, str, dict[str, str], str]:
    """SSRF-safe, memory-capped HTTP request returning (status, final_url, headers, text)."""
    kw.setdefault("timeout", 15)
    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            cur_url = validate_public_http_url(url, allowed_hosts=allowed_hosts)
            cur_method = method
            req_kw = dict(kw)
            for _ in range(5):
                with session.request(cur_method, cur_url, allow_redirects=False, stream=True, **req_kw) as resp:
                    if 300 <= resp.status_code < 400 and resp.headers.get("Location"):
                        cur_url = validate_public_http_url(
                            urljoin(cur_url, resp.headers["Location"]), allowed_hosts=allowed_hosts
                        )
                        cur_method = "GET"
                        req_kw.pop("data", None)
                        req_kw.pop("params", None)
                        continue
                    if resp.status_code in (429, 500, 502, 503, 504):
                        last_exc = RuntimeError(f"HTTP {resp.status_code}")
                        time.sleep(1.0 * (attempt + 1))
                        break
                    resp.raise_for_status()
                    body = _read_capped_body(resp, max_bytes=max_bytes)
                    try:
                        decoded = body.decode(resp.encoding or "utf-8", "ignore")
                    except LookupError:
                        decoded = body.decode("utf-8", "ignore")
                    return resp.status_code, cur_url, dict(resp.headers), decoded
            else:
                raise RuntimeError(f"Too many redirects for {url}")
        except (requests.HTTPError, ValueError):
            raise
        except (requests.RequestException, OSError, RuntimeError) as exc:
            last_exc = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"HTTP {method} failed for {url}: {last_exc}")


def probe_site_meta(session: requests.Session, url: str) -> tuple[bool, str, str]:
    if "business.site" in url.lower():
        return False, "", ""
    try:
        status, final_u, headers, raw_html = http_req(session, "GET", url, timeout=(4, 6), max_bytes=32768)
        final_u = final_u.split("?")[0].split("#")[0].rstrip("/")
        if "business.site" in final_u.lower():
            return False, "", ""
        ctype = headers.get("Content-Type", "").lower()
        if 200 <= status < 400 and ("html" in ctype or not ctype):
            raw_low, meta = raw_html.lower(), extract_meta_snippet(raw_html)
            if (
                re.search(r"""window\.location(?:\.href)?\s*=\s*["']/?lander["']""", raw_low)
                or "parking-lander" in raw_low
                or any(k in raw_low or k in meta.lower() for k in PARKED_KW)
                or ("consentmanager.net" in raw_low and len(meta.strip()) < 100)
                or (len(raw_html) < 500 and not meta.strip())
            ):
                return False, "", ""
            return True, final_u, meta
    except requests.HTTPError as exc:
        if exc.response is not None and exc.response.status_code in (403, 406):
            return True, url.split("?")[0].split("#")[0].rstrip("/"), ""
    except (requests.RequestException, OSError, ValueError, RuntimeError):
        return False, "", ""
    return False, "", ""


def resolve_website_and_meta(session: requests.Session, website: str, email: str, source_url: str) -> tuple[str, str]:
    cands: list[str] = []
    if website and "business.site" not in website.lower():
        cands.append(website)
        _, bare = origin_host(website)
        if bare and (website.startswith("http://") or f"://www.{bare}" in website.lower()):
            cands.append(f"https://{bare}")
    dom = email.split("@", 1)[1].lower()
    if not is_free_domain(dom):
        cands.extend(u for u in (f"https://{dom}", f"https://www.{dom}") if u not in cands)
    for cand in cands:
        ok, final_u, meta = probe_site_meta(session, cand)
        if ok:
            return final_u, meta
    return source_url, ""


def verify_mx(domain: str, session: requests.Session, cache: dict[str, bool]) -> bool:
    """Verify domain has live MX records after strict RFC 1123 validation (zero CWE-88 arg injection)."""
    domain = (domain or "").lower().strip(".")
    if not is_valid_rfc1123_domain(domain):
        return False
    if domain in cache:
        return cache[domain]
    valid = False
    try:
        proc = subprocess.run(
            ["/usr/bin/dig", "+short", "-t", "MX", "-q", domain],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        valid = any(re.match(r"^\d+\s+\S+", ln.strip()) and ln.strip() != "0 ." for ln in proc.stdout.splitlines())
    except (OSError, subprocess.SubprocessError):
        valid = False
    if not valid:
        try:
            with session.get(
                "https://cloudflare-dns.com/dns-query",
                params={"name": domain, "type": "MX"},
                headers={"Accept": "application/dns-json"},
                timeout=5,
            ) as resp:
                if resp.ok:
                    data = resp.json()
                    valid = data.get("Status") == 0 and any(
                        a.get("type") == 15 and a.get("data", "").strip() != "0 ."
                        for a in (data.get("Answer") or [])
                    )
        except (requests.RequestException, ValueError):
            valid = False
    cache[domain] = valid
    return valid
