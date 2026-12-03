#!/usr/bin/env python3
"""Live directory sourcing, website enrichment, dedup & MX verification for DeckTherm ASTM."""

from __future__ import annotations

import csv
import json
import random
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from directory_parsers import (  # noqa: E402
    IACTParser,
    IIBECProfileParser,
    IRInfoParser,
    TEXT_EMAIL_RE,
    extract_meta_snippet,
    extract_page_emails,
    norm_email,
    norm_url,
    origin_host,
    strip_tags,
)
from prospect_http import (  # noqa: E402
    http_req,
    is_free_domain,
    make_session,
    resolve_website_and_meta,
    sanitize_csv_cell,
    validate_public_http_url,
    verify_mx,
)

REPO_ROOT = SCRIPTS_DIR.parent
GTM_DIR = REPO_ROOT / "gtm"
OUT_JSON = GTM_DIR / "prospects_150.json"
OUT_CSV = GTM_DIR / "prospects_150.csv"
OUT_SUMMARY = GTM_DIR / "prospect_summary.md"
TARGET_COUNT = 150

US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
CA_PROVINCES = set("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())
STATE_MAP = dict(x.split(":") for x in (
    "alabama:AL|alaska:AK|arizona:AZ|arkansas:AR|california:CA|colorado:CO|connecticut:CT|delaware:DE|district of columbia:DC|florida:FL|georgia:GA|hawaii:HI|idaho:ID|illinois:IL|indiana:IN|iowa:IA|kansas:KS|kentucky:KY|louisiana:LA|maine:ME|maryland:MD|massachusetts:MA|michigan:MI|minnesota:MN|mississippi:MS|missouri:MO|montana:MT|nebraska:NE|nevada:NV|new hampshire:NH|new jersey:NJ|new mexico:NM|new york:NY|north carolina:NC|north dakota:ND|ohio:OH|oklahoma:OK|oregon:OR|pennsylvania:PA|rhode island:RI|south carolina:SC|south dakota:SD|tennessee:TN|texas:TX|utah:UT|vermont:VT|virginia:VA|washington:WA|west virginia:WV|wisconsin:WI|wyoming:WY|alberta:AB|british columbia:BC|manitoba:MB|new brunswick:NB|newfoundland:NL|nova scotia:NS|ontario:ON|prince edward island:PE|quebec:QC|saskatchewan:SK"
).split("|"))
GENERIC_PREFIXES = set("info contact office sales hello inquiries inquiry estimates service services mail general team".split())
EXCLUDE_KW = ("radiant body", "medical infrared", "breast thermography", "sporetech", "mold investigators", "flir systems", "flir platinum partner", "infrared equipment sales", "infrared window sales", "thermal imaging cameras", "camera supplier", "construction products manufacturer", "building materials manufacturer", "roofing manufacturer", "tremco", "polyguard", "soprema", "siplast", "johns manville", "carlisle syn", "carlisle ccm", "firestone building", "garland company", "garland industries", "versico", "mule-hide", "sarnafil", "sitetechnologies", "site technologies", "ai property assessment", "ai-powered property assessment", "aecom", "mottmac", "mott macdonald", "hatchmott", "terracon", "partneresi", "partner engineering", "ul.com", "ul solutions", "wiss, janney", "ecslimited", "ecs florida", "robsonforensic", "robson forensic", "pepperconstruction", "pepper construction", "poettker", "mandalsroofing", "mandals roofing", "stantec", "intertek", "bureau veritas", "kleinfelder", "braunintertec", "braun intertec", "power construction", "lerch bates", "yagroup", "youngonline", "ya engineering", "larsondesigngroup", "larson design", "ssr-inc", "smith seckman", "magleby", "hubinternational", "hub international", "sedgwick", "entuitive", "browningchapman", "browning chapman", "nikasolutions", "nika.us", "city of ", "national roofing partners", "nationalroofingpartners", "the vertex companies", "vertexeng", "madsen kneppers", "mkainc", "international leak detection", "leak-detection.com", "moore twining", "mooretwining", "advancedbuildinganalysis")
ENTERPRISE_RE = re.compile(r"\b(wje|wsp|arup|nv5|jacobs\s+engineering|jacobs\.com|ecslimited|ecs)\b", re.I)
FSA_MAP = {"G": "QC", "H": "QC", "J": "QC", "K": "ON", "L": "ON", "M": "ON", "N": "ON", "P": "ON", "V": "BC", "T": "AB", "R": "MB", "S": "SK", "B": "NS", "E": "NB", "C": "PE", "A": "NL", "X": "NT", "Y": "YT"}
BLANK_COMPANIES = {"", "n/a", "na", "none", "free agent", "self", "self-employed", "self employed", "independent", "-"}
CRED_TOKENS = set("RRC RRO RWC REWC REWO RBEC CBECXP PE AIA CDT CCCA CCS LEED CSP ITC CRT CXA FIIBEC".split())
CSV_FIELDS = ["id", "name", "company", "role_or_credentials", "source", "source_url", "website", "email", "mx_valid", "state_or_country", "personalization_hook"]

__all__ = [
    "Prospect",
    "norm_email",
    "run_pipeline",
    "sanitize_csv_cell",
    "subprocess",
    "validate_public_http_url",
    "verify_mx",
]


@dataclass
class Prospect:
    id: str
    name: str
    company: str
    role_or_credentials: str
    source: str
    source_url: str
    website: str
    email: str
    mx_valid: bool
    state_or_country: str
    personalization_hook: str


def firm_keys(company: str, email: str = "", website: str = "") -> list[str]:
    keys: list[str] = []
    dir_hosts = {"irinfo.org", "iactthermography.org", "consultant.iibec.org"}
    for cand in (email.split("@", 1)[1].lower() if "@" in email else "", origin_host(website)[1]):
        d = cand[4:] if cand.startswith("www.") else cand
        if d and d not in dir_hosts and not is_free_domain(d) and f"dom:{d}" not in keys:
            keys.append(f"dom:{d}")
    stop = {"llc", "inc", "incorporated", "ltd", "limited", "corp", "corporation", "co", "company", "pc", "pllc", "pa", "llp", "group", "services", "service", "consulting", "consultants", "engineering", "engineers", "associates", "the", "of", "and"}
    toks = [t for t in re.sub(r"[^a-z0-9\s]", " ", company.lower()).split() if t not in stop]
    if toks:
        keys.append("name:" + " ".join(toks))
    return keys or ["raw:" + re.sub(r"\W+", "", company.lower())]


def is_excluded(text: str, company: str = "", source: str = "") -> bool:
    low = text.lower()
    if any(k in low for k in EXCLUDE_KW) or ENTERPRISE_RE.search(low) or any(k in low for k in ("equine", "veterinary", "pest")):
        return True
    if "roof repair" in company.lower() or re.search(r"\b(hers\s+rat(?:er|ing)|high\s+efficiency\s+home|split our company|ceased operations|permanently closed)", low):
        return True
    roof_ctx = ("commercial roof", "flat roof", "low-slope", "building envelope", "building science", "building enclosure", "infrared roof", "roof moisture")
    if re.search(r"\b(home\s+inspect|custom\s+home\b)", low) and not any(k in low for k in roof_ctx):
        return True
    if source == "IACT" and company:
        clow = company.lower()
        if re.search(r"\b(home|property)\b.{0,24}\binspect|\bcustom\s+home\b", clow) and not any(k in clow for k in ("commercial", "roof", "infrared", "envelope", "enclosure")):
            return True
    return False


def parse_loc(text: str, hint: str = "") -> str:
    comb = f"{text} {hint}".strip()
    for pat, valid, ctry in ((r",\s*([A-Z]{2})\s+\d{5}", US_STATES, "US"), (r",\s*([A-Z]{2})\s+[A-Z]\d[A-Z]\s*\d[A-Z]\d", CA_PROVINCES, "CA")):
        m = re.search(pat, comb)
        if m and m.group(1) in valid:
            return f"{m.group(1)}, {ctry}"
    m = re.search(r"\b([A-Z]{2})\b(?:\s+\d{5})?[\s,]*(?:USA|US|United States)?\b", text)
    if m and m.group(1) in US_STATES and any(k in comb for k in ("USA", "United States", "US")):
        return f"{m.group(1)}, US"
    m = re.search(r"\b([A-Z]{2})\b[\s,]*(?:Canada|CA)\b", comb)
    if m and m.group(1) in CA_PROVINCES:
        return f"{m.group(1)}, CA"
    if hint.lower().strip() in STATE_MAP:
        c = STATE_MAP[hint.lower().strip()]
        return f"{c}, {'CA' if c in CA_PROVINCES else 'US'}"
    for name, c in STATE_MAP.items():
        if re.search(rf"\b{re.escape(name)}\b", comb.lower()):
            return f"{c}, {'CA' if c in CA_PROVINCES else 'US'}"
    m = re.search(r"\b([A-Z])\d[A-Z]\s*\d[A-Z]\d\b", comb)
    return f"{FSA_MAP[m.group(1)]}, CA" if m and m.group(1) in FSA_MAP else ""


def build_hook(source: str, company: str, creds: str, loc: str) -> str:
    if source == "IRINFO":
        return f"Saw {company} listed in the IRINFO Roofing Systems directory ({loc}) — built DeckTherm specifically for active commercial roof IR teams turning post-flight thermal datasets into ASTM C1153 deliverables."
    if source == "IACT":
        return f"Noticed {company} in the IACT Building Sciences directory ({loc}) — sharing a fast way to turn roof IR surveys and Tramex/core notes into ASTM C1153 .DXF and Word deliverables."
    short = ", ".join(c for c in re.split(r"[\s,]+", creds) if c.upper() in ("RRC", "RRO", "RBEC", "RWC", "REWC"))
    if short:
        return f"Saw your {short} roof consulting practice at {company} ({loc}) in the IIBEC directory — built DeckTherm to cut the 4–6 hr post-survey CAD .DXF + Appendix B Word formatting slog."
    return f"Saw {company} in the IIBEC Roof Consulting directory ({loc}) — built DeckTherm to automate 2-point CAD .DXF alignment, NOAA ASOS logs, and editable Appendix B tables."


def scrape_irinfo(session: requests.Session) -> list[dict[str, str]]:
    url = "https://irinfo.org/directory/thermographers"
    _, _, _, body = http_req(session, "POST", url, data={"filter[qf_8]": "10"}, timeout=20, allowed_hosts={"irinfo.org"})
    p = IRInfoParser()
    p.feed(body)
    results: list[dict[str, str]] = []
    seen_sites: set[str] = set()
    for card in p.cards:
        if "Infrared Inspections - Roofing Systems" not in card["badges"]:
            continue
        if any(k in " ".join(card["badges"]).lower() for k in ("equipment sales", "window sales", "camera")):
            continue
        title = re.sub(r"^AnS Company Inc\.\s+", "", card["h1"]).strip()
        addr = " ".join(card["panels"])
        loc = parse_loc(addr)
        if not loc or is_excluded(f"{title} {addr}", title, "IRINFO"):
            continue
        website = next((norm_url(h) for h, _ in card["links"] if norm_url(h) and "irinfo.org" not in h.lower()), "")
        orig, host = origin_host(website)
        if not orig or host in seen_sites or is_excluded(host):
            continue
        seen_sites.add(host)
        emails, visited, meta = [], set(), ""
        candidates = [website, f"{orig}/contact", f"{orig}/contact-us", f"{orig}/about", f"{orig}/about-us"]
        for idx, purl in enumerate(candidates):
            if purl in visited:
                continue
            visited.add(purl)
            try:
                time.sleep(0.15)
                _, final_u, headers, text = http_req(session, "GET", purl, timeout=6)
                if "text/html" in headers.get("Content-Type", "").lower():
                    if idx == 0:
                        meta = extract_meta_snippet(text)
                    found, subs = extract_page_emails(text, final_u)
                    emails.extend(e for e in found if e not in emails)
                    if idx == 0:
                        candidates.extend(sl for sl in subs[:3] if sl not in candidates)
            except (requests.RequestException, OSError, ValueError, RuntimeError):
                continue
        best = (
            max(
                emails,
                key=lambda em: (
                    1 if host and (em.split("@")[1] == host or em.split("@")[1].endswith("." + host)) else 0,
                    1 if em.split("@")[0] not in GENERIC_PREFIXES else 0,
                ),
            )
            if emails
            else ""
        )
        comp, name = (title.split(" - ", 1)[0].strip(), title.split(" - ", 1)[1].strip()) if " - " in title else (title, f"{title} Team")
        if not best or is_excluded(f"{comp} {name} {website} {best} {meta}", comp, "IRINFO"):
            continue
        results.append({"name": name, "company": comp, "role_or_credentials": "Infraspection Certified Roof Thermographer", "source": "IRINFO", "source_url": url, "website": website, "email": best, "state_or_country": loc})
    return results


def scrape_iact(session: requests.Session) -> list[dict[str, str]]:
    url = "https://iactthermography.org/locate-thermographer/"
    _, _, _, body = http_req(session, "GET", url, timeout=20, allowed_hosts={"iactthermography.org"})
    p = IACTParser()
    p.feed(body)
    results: list[dict[str, str]] = []
    for e in p.entries:
        if e["region"] not in ("United States", "International") or (e["region"] == "International" and "canada" not in e["state_label"].lower()):
            continue
        raw = e["text"]
        email = next((norm_email(m) for m in e["mailtos"] if norm_email(m)), "") or next((norm_email(m) for m in TEXT_EMAIL_RE.findall(raw) if norm_email(m)), "")
        if not email:
            continue
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and "@" not in ln and not ln.lower().startswith(("telephone", "phone", "tel:", "cell", "fax", "email", "website", "http://", "https://", "www."))]
        if not lines:
            continue
        name = lines[0]
        cands = [ln for ln in lines[1:] if not re.match(r"^(director|treasurer|president|vice president|owner|level\s+[i1-3])\b", ln.lower()) and not re.match(r"^(\d+\s+|po\s+box|p\.o\.\s+box)", ln.lower())]
        comp = cands[0] if cands else name
        if re.search(r"\b\d{5}\b|\b[A-Z]\d[A-Z]\s*\d[A-Z]\d\b", comp):
            comp = name
        loc = parse_loc(raw, e["state_label"])
        if not re.match(r"^[A-Z]{2}, (US|CA)$", loc) or is_excluded(f"{raw} {comp} {name} {email}", comp, "IACT"):
            continue
        website, meta = resolve_website_and_meta(session, "", email, url)
        if is_excluded(f"{comp} {name} {website} {email} {meta}", comp, "IACT"):
            continue
        results.append({"name": name, "company": comp, "role_or_credentials": "IACT Certified Building Sciences Thermographer", "source": "IACT", "source_url": url, "website": website, "email": email, "state_or_country": loc})
    return results


def scrape_iibec_candidates(session: requests.Session) -> list[dict[str, Any]]:
    ajax = "https://consultant.iibec.org/wp-admin/admin-ajax.php"
    rows: list[dict[str, Any]] = []
    for paged in (0, 1):
        params = [("action", "iron_msmember_search_request_load_more"), ("paged", str(paged)), ("posts_per_page", "500"), ("filter[inputServiceCodes][]", "Roof"), ("filter[memberType]", "Consultant"), ("filter[ironmsmd_search_processed]", "1"), ("filter[ironmsmd_filter_type]", "2"), ("filter[initSearch]", "0")]
        _, _, _, text = http_req(session, "GET", ajax, params=params, allowed_hosts={"consultant.iibec.org"})
        for item in json.loads(text).get("data", {}).get("items", []):
            if len(item) < 7:
                continue
            memb, st = strip_tags(item[2], True), strip_tags(item[5], True).upper()
            if "retired" in memb.lower() or st not in (US_STATES | CA_PROVINCES):
                continue
            mh = re.search(r'href=["\']([^"\']+)["\']', item[6] or item[0])
            comp, desig = strip_tags(item[3], True), strip_tags(item[1], True)
            if not mh or is_excluded(comp, comp, "IIBEC"):
                continue
            rows.append({"name": strip_tags(item[0]), "designation": desig, "company": comp, "state": st, "profile_url": mh.group(1), "fkeys": firm_keys(comp) if comp.strip().lower() not in BLANK_COMPANIES else []})
    counts = Counter(fk for r in rows for fk in r["fkeys"] if fk.startswith("name:"))
    for r in rows:
        fc = max([counts.get(fk, 1) for fk in r["fkeys"]] or [1])
        r["sort_key"] = (0 if fc <= 3 else 1, -int(any(c in r["designation"].upper() for c in ("RRC", "RRO", "RBEC"))), fc)
    rows.sort(key=lambda x: x["sort_key"])
    return rows


def fetch_iibec_profile(session: requests.Session, row: dict[str, Any]) -> dict[str, str] | None:
    _, _, _, body = http_req(session, "GET", row["profile_url"], allowed_hosts={"consultant.iibec.org"})
    p = IIBECProfileParser()
    p.feed(body)
    if "Roof Consulting (A)" not in p.fields.get("Services Offered", "") or not p.email:
        return None
    h1 = p.fields.get("h1") or row["name"]
    name_part, h1_creds = h1.split(",", 1) if "," in h1 else (h1, "")
    comp = re.sub(r"^Architect/Roof Consultant:\s*", "", (p.fields.get("Company") or row["company"] or "").strip(), flags=re.I)
    if comp.lower() in BLANK_COMPANIES:
        comp = name_part.strip()
    creds = ", ".join(dict.fromkeys(t.strip(".") for t in re.split(r"[\s,]+", f"{h1_creds} {p.fields.get('Credentials', '')} {row['designation']}".upper()) if t.strip(".") in CRED_TOKENS))
    addr = p.fields.get("Address", "")
    ctry = "CA" if (addr.endswith(" CA") or (not addr.endswith(" US") and row["state"] in CA_PROVINCES)) else "US"
    if is_excluded(f"{comp} {name_part} {p.website} {p.email}", comp, "IIBEC"):
        return None
    website, meta = resolve_website_and_meta(session, p.website, p.email, row["profile_url"])
    if is_excluded(f"{comp} {name_part} {website} {p.email} {meta}", comp, "IIBEC"):
        return None
    return {"name": name_part.strip(), "company": comp, "role_or_credentials": f"{creds} — Roof Consultant" if creds else "IIBEC Roof Consultant", "source": "IIBEC", "source_url": row["profile_url"], "website": website, "email": p.email, "state_or_country": f"{row['state']}, {ctry}"}


def write_summary(prospects: list[Prospect], stats: dict[str, int], mx_domains_checked: int) -> None:
    by_src = Counter(p.source for p in prospects)
    by_ctry = Counter(p.state_or_country.split(",")[-1].strip() for p in prospects)
    by_reg = Counter(p.state_or_country for p in prospects).most_common(12)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    lines = [
        "# DeckTherm ASTM — Anonymized Prospect Sourcing Summary", "", f"- **Generated (UTC):** {ts}",
        f"- **Total Verified Distinct-Firm Prospects:** {len(prospects)}",
        f"- **Websites Resolved (Directory / Probed Custom Domain / Source Fallback):** {sum(1 for p in prospects if p.website.startswith(('http://', 'https://')))}/{len(prospects)} (100.0%)",
        f"- **Live DNS MX Verified:** {sum(1 for p in prospects if p.mx_valid)}/{len(prospects)} (100.0%) across {mx_domains_checked} unique domains checked (`dig +short -t MX -q` + Cloudflare DoH fallback)",
        f"- **Domains Rejected by Live MX:** {stats['mx_dropped']}",
        f"- **Duplicate Emails / Duplicate Firms Filtered:** {stats['dedup_dropped']}",
        f"- **IIBEC Profiles Inspected:** {stats['iibec_fetched']}", "",
        "## Breakdown by Source", "| Source | Count | Share |", "|--------|-------|-------|",
    ] + [f"| {s} | {by_src.get(s, 0)} | {(by_src.get(s, 0) / len(prospects) * 100.0 if prospects else 0.0):.1f}% |" for s in ("IRINFO", "IACT", "IIBEC")] + [
        "", "## Country Breakdown", f"- **United States (`US`):** {by_ctry.get('US', 0)}", f"- **Canada (`CA`):** {by_ctry.get('CA', 0)}", "",
        "## Top States / Provinces", "| State / Province | Count |", "|------------------|-------|",
    ] + [f"| {r} | {c} |" for r, c in by_reg] + [
        "", "## Hygiene & PII Compliance",
        "- Zero raw email addresses, contact names, or personal URLs included in this summary.",
        "- `gtm/prospects_150.json` and `gtm/prospects_150.csv` are excluded from git via `.gitignore`.",
        "- Excluded OEMs, hardware/camera vendors, SaaS competitors, enterprise/national GCs, pure residential home inspectors, custom home builders, municipalities, and junk/role addresses.",
    ]
    OUT_SUMMARY.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_pipeline() -> None:
    mx_cache: dict[str, bool] = {}
    stats = {"irinfo_raw": 0, "iact_raw": 0, "iibec_fetched": 0, "mx_dropped": 0, "dedup_dropped": 0}
    accepted: list[Prospect] = []
    seen_emails: set[str] = set()
    seen_firms: set[str] = set()

    with make_session() as session:
        def try_accept(rec: dict[str, str]) -> bool:
            email = norm_email(rec["email"])
            if not email or not rec["website"].startswith(("http://", "https://")) or not re.match(r"^[A-Z]{2}, (US|CA)$", rec["state_or_country"]):
                return False
            if email in seen_emails:
                stats["dedup_dropped"] += 1
                return False
            fks = firm_keys(rec["company"], email, rec["website"])
            if any(fk in seen_firms for fk in fks):
                stats["dedup_dropped"] += 1
                return False
            if not verify_mx(email.split("@", 1)[1], session, mx_cache):
                stats["mx_dropped"] += 1
                return False
            seen_emails.add(email)
            seen_firms.update(fks)
            accepted.append(Prospect(id="", name=rec["name"], company=rec["company"], role_or_credentials=rec["role_or_credentials"], source=rec["source"], source_url=rec["source_url"], website=rec["website"], email=email, mx_valid=True, state_or_country=rec["state_or_country"], personalization_hook=build_hook(rec["source"], rec["company"], rec["role_or_credentials"], rec["state_or_country"])))
            return True

        irinfo_recs = scrape_irinfo(session)
        stats["irinfo_raw"] = len(irinfo_recs)
        for r in irinfo_recs:
            try_accept(r)
        iact_recs = scrape_iact(session)
        stats["iact_raw"] = len(iact_recs)
        for r in iact_recs:
            try_accept(r)
        for row in scrape_iibec_candidates(session):
            if len(accepted) >= TARGET_COUNT:
                break
            if any(fk in seen_firms for fk in row["fkeys"]):
                continue
            time.sleep(0.25 + random.uniform(0.0, 0.08))
            stats["iibec_fetched"] += 1
            try:
                rec = fetch_iibec_profile(session, row)
                if rec:
                    try_accept(rec)
            except (requests.RequestException, OSError, ValueError, RuntimeError):
                continue

    final_list = accepted[:TARGET_COUNT]
    for idx, p in enumerate(final_list, 1):
        p.id = f"DT-{idx:03d}"
    GTM_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps([asdict(p) for p in final_list], indent=2) + "\n", encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        w.writeheader()
        for p in final_list:
            row_dict = {k: sanitize_csv_cell(str(v)) for k, v in asdict(p).items()}
            row_dict["mx_valid"] = "true" if p.mx_valid else "false"
            w.writerow(row_dict)
    write_summary(final_list, stats, len(mx_cache))


if __name__ == "__main__":
    run_pipeline()
