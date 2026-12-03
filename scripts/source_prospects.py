#!/usr/bin/env python3
"""Live directory sourcing, website enrichment, dedup & MX verification for DeckTherm ASTM."""

from __future__ import annotations

from collections import Counter
import csv, json, random, re, subprocess, time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
import certifi, requests

REPO_ROOT = Path(__file__).resolve().parent.parent
GTM_DIR = REPO_ROOT / "gtm"
OUT_JSON, OUT_CSV, OUT_SUMMARY = GTM_DIR / "prospects_150.json", GTM_DIR / "prospects_150.csv", GTM_DIR / "prospect_summary.md"
TARGET_COUNT, UA = 150, "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
CA_PROVINCES = set("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())
STATE_MAP = dict(x.split(":") for x in (
    "alabama:AL|alaska:AK|arizona:AZ|arkansas:AR|california:CA|colorado:CO|connecticut:CT|delaware:DE|district of columbia:DC|florida:FL|georgia:GA|hawaii:HI|idaho:ID|illinois:IL|indiana:IN|iowa:IA|kansas:KS|kentucky:KY|louisiana:LA|maine:ME|maryland:MD|massachusetts:MA|michigan:MI|minnesota:MN|mississippi:MS|missouri:MO|montana:MT|nebraska:NE|nevada:NV|new hampshire:NH|new jersey:NJ|new mexico:NM|new york:NY|north carolina:NC|north dakota:ND|ohio:OH|oklahoma:OK|oregon:OR|pennsylvania:PA|rhode island:RI|south carolina:SC|south dakota:SD|tennessee:TN|texas:TX|utah:UT|vermont:VT|virginia:VA|washington:WA|west virginia:WV|wisconsin:WI|wyoming:WY|alberta:AB|british columbia:BC|manitoba:MB|new brunswick:NB|newfoundland:NL|nova scotia:NS|ontario:ON|prince edward island:PE|quebec:QC|saskatchewan:SK"
).split("|"))
EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,10}$")
TEXT_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,10}")
JUNK_PREFIXES = set("noreply no-reply donotreply do-not-reply webmaster postmaster hostmaster mailer-daemon abuse privacy support help admin billing accounts careers jobs hr press media unsubscribe bounce sales-noreply you".split())
GENERIC_PREFIXES = set("info contact office sales hello inquiries inquiry estimates service services mail general team".split())
JUNK_DOMAINS = set("example.com example.org example.net company.com domain.com yourdomain.com email.com test.com wixpress.com sentry.io sentry-next.wixpress.com cloudflare.com wordpress.com godaddy.com squarespace.com flir.com tremcoroofing.com tremcoinc.com tremcocpg.com viperimaging.com sitetechnologies.io".split())
FREE_DOMAINS = set("gmail.com yahoo.com hotmail.com outlook.com aol.com icloud.com me.com live.com msn.com protonmail.com proton.me pm.me comcast.net sbcglobal.net verizon.net att.net netscape.net earthlink.net cox.net shaw.ca rogers.com telus.net bell.net sympatico.ca insightbb.com charter.net xmission.com qwestoffice.net nas.com srt.com bellsouth.net windstream.net centurylink.net frontier.com optonline.net optimum.net juno.com gmx.com prodigy.net twcny.rr.com rr.com sasktel.net mindspring.com mac.com ymail.com rocketmail.com fastmail.com hushmail.com zoho.com mail.com usa.net ameritech.net pacbell.net swbell.net suddenlink.net mediacombb.net wideopenwest.com videotron.ca cogeco.ca eastlink.ca".split())
EXCLUDE_KW = ("radiant body", "medical infrared", "breast thermography", "sporetech", "mold investigators", "flir systems", "flir platinum partner", "infrared equipment sales", "infrared window sales", "thermal imaging cameras", "camera supplier", "construction products manufacturer", "building materials manufacturer", "roofing manufacturer", "tremco", "polyguard", "soprema", "siplast", "johns manville", "carlisle syn", "carlisle ccm", "firestone building", "garland company", "garland industries", "versico", "mule-hide", "sarnafil", "sitetechnologies", "site technologies", "ai property assessment", "ai-powered property assessment", "aecom", "mottmac", "mott macdonald", "hatchmott", "terracon", "partneresi", "partner engineering", "ul.com", "ul solutions", "wiss, janney", "ecslimited", "ecs florida", "robsonforensic", "robson forensic", "pepperconstruction", "pepper construction", "poettker", "mandalsroofing", "mandals roofing", "stantec", "intertek", "bureau veritas", "kleinfelder", "braunintertec", "braun intertec", "power construction", "lerch bates", "yagroup", "youngonline", "ya engineering", "larsondesigngroup", "larson design", "ssr-inc", "smith seckman", "magleby", "hubinternational", "hub international", "sedgwick", "entuitive", "browningchapman", "browning chapman", "nikasolutions", "nika.us", "city of ")
ENTERPRISE_RE = re.compile(r"\b(wje|wsp|arup|nv5|jacobs\s+engineering|jacobs\.com|ecslimited|ecs)\b", re.I)
PARKED_KW = ("domain for sale", "buy this domain", "this domain is for sale", "is available for purchase", "sedoparking", "hugedomains", "afternic", "domain parking", "parked domain", "best payout online casinos", "account suspended")
FSA_MAP = {"G": "QC", "H": "QC", "J": "QC", "K": "ON", "L": "ON", "M": "ON", "N": "ON", "P": "ON", "V": "BC", "T": "AB", "R": "MB", "S": "SK", "B": "NS", "E": "NB", "C": "PE", "A": "NL", "X": "NT", "Y": "YT"}
BLANK_COMPANIES = {"", "n/a", "na", "none", "free agent", "self", "self-employed", "self employed", "independent", "-"}
CRED_TOKENS = set("RRC RRO RWC REWC REWO RBEC CBECXP PE AIA CDT CCCA CCS LEED CSP ITC CRT CXA FIIBEC".split())
CSV_FIELDS = ["id", "name", "company", "role_or_credentials", "source", "source_url", "website", "email", "mx_valid", "state_or_country", "personalization_hook"]


@dataclass
class Prospect:
    id: str; name: str; company: str; role_or_credentials: str; source: str
    source_url: str; website: str; email: str; mx_valid: bool; state_or_country: str; personalization_hook: str


def make_session() -> requests.Session:
    s = requests.Session(); s.verify = certifi.where()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    return s


def http_req(session: requests.Session, method: str, url: str, **kw: Any) -> requests.Response:
    kw.setdefault("timeout", 15); last_exc: Exception | None = None
    for i in range(2):
        try:
            r = session.request(method, url, **kw)
            if r.status_code in (429, 500, 502, 503, 504): time.sleep(1.0 * (i + 1)); continue
            r.raise_for_status(); return r
        except requests.HTTPError: raise
        except Exception as exc: last_exc = exc; time.sleep(0.8 * (i + 1))
    raise RuntimeError(f"HTTP {method} failed for {url}: {last_exc}")


def decode_cfemail(hx: str) -> str:
    try: k = int(hx[:2], 16); return "".join(chr(int(hx[i : i + 2], 16) ^ k) for i in range(2, len(hx), 2))
    except (ValueError, IndexError): return ""

def norm_email(raw: str) -> str:
    s = unescape(raw or "").strip()
    if s.lower().startswith("mailto:"): s = s[7:]
    s = s.split("?")[0].split("#")[0].strip().strip(".,;:<>()[]{}\"'").lower()
    if not EMAIL_RE.match(s): return ""
    loc, dom = s.split("@", 1)
    if loc in JUNK_PREFIXES or dom in JUNK_DOMAINS or any(dom.endswith("." + j) for j in JUNK_DOMAINS): return ""
    return "" if dom.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")) else s

def norm_url(raw: str) -> str:
    u = (raw or "").strip()
    if not u or u.startswith(("mailto:", "tel:", "javascript:", "#")): return ""
    return ("https://" + u.lstrip("/") if not u.startswith(("http://", "https://")) else u).rstrip("/")

def origin_host(url: str) -> tuple[str, str]:
    if "://" not in url: return "", ""
    sch, rest = url.split("://", 1); h = rest.split("/", 1)[0].split("?", 1)[0].lower()
    return f"{sch}://{h}", (h[4:] if h.startswith("www.") else h)

def resolve_url(base: str, href: str) -> str:
    href = (href or "").strip()
    if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")): return ""
    if href.startswith(("http://", "https://")): return href
    orig, _ = origin_host(base)
    if not orig: return ""
    if href.startswith("//"): return f"{base.split('://', 1)[0]}:{href}"
    return orig + href if href.startswith("/") else f"{base.rsplit('/', 1)[0]}/{href}"

def is_free_domain(dom: str) -> bool:
    d = dom.lower().strip("."); return d in FREE_DOMAINS or any(d.endswith("." + f) for f in FREE_DOMAINS)

def firm_keys(company: str, email: str = "", website: str = "") -> list[str]:
    keys, dir_hosts = [], {"irinfo.org", "iactthermography.org", "consultant.iibec.org"}
    for cand in (email.split("@", 1)[1].lower() if "@" in email else "", origin_host(website)[1]):
        d = cand[4:] if cand.startswith("www.") else cand
        if d and d not in dir_hosts and not is_free_domain(d) and f"dom:{d}" not in keys: keys.append(f"dom:{d}")
    stop = {"llc", "inc", "incorporated", "ltd", "limited", "corp", "corporation", "co", "company", "pc", "pllc", "pa", "llp", "group", "services", "service", "consulting", "consultants", "engineering", "engineers", "associates", "the", "of", "and"}
    toks = [t for t in re.sub(r"[^a-z0-9\s]", " ", company.lower()).split() if t not in stop]
    if toks: keys.append("name:" + " ".join(toks))
    return keys or ["raw:" + re.sub(r"\W+", "", company.lower())]

def is_excluded(text: str, company: str = "", source: str = "") -> bool:
    low = text.lower()
    if any(k in low for k in EXCLUDE_KW) or ENTERPRISE_RE.search(low) or any(k in low for k in ("equine", "veterinary", "pest")): return True
    roof_ctx = ("commercial roof", "flat roof", "low-slope", "building envelope", "building science", "building enclosure", "infrared roof", "roof moisture")
    if re.search(r"\b(home\s+inspect|custom\s+home\b|hers\s+rating)", low) and not any(k in low for k in roof_ctx): return True
    if source == "IACT" and company:
        clow = company.lower()
        if re.search(r"\b(home|property)\b.{0,24}\binspect|\bcustom\s+home\b", clow) and not any(k in clow for k in ("commercial", "roof", "infrared", "envelope", "enclosure")): return True
    return False

def parse_loc(text: str, hint: str = "") -> str:
    comb = f"{text} {hint}".strip()
    for pat, valid, ctry in ((r",\s*([A-Z]{2})\s+\d{5}", US_STATES, "US"), (r",\s*([A-Z]{2})\s+[A-Z]\d[A-Z]\s*\d[A-Z]\d", CA_PROVINCES, "CA")):
        m = re.search(pat, comb)
        if m and m.group(1) in valid: return f"{m.group(1)}, {ctry}"
    m = re.search(r"\b([A-Z]{2})\b(?:\s+\d{5})?[\s,]*(?:USA|US|United States)?\b", text)
    if m and m.group(1) in US_STATES and any(k in comb for k in ("USA", "United States", "US")): return f"{m.group(1)}, US"
    m = re.search(r"\b([A-Z]{2})\b[\s,]*(?:Canada|CA)\b", comb)
    if m and m.group(1) in CA_PROVINCES: return f"{m.group(1)}, CA"
    if hint.lower().strip() in STATE_MAP:
        c = STATE_MAP[hint.lower().strip()]; return f"{c}, {'CA' if c in CA_PROVINCES else 'US'}"
    for name, c in STATE_MAP.items():
        if re.search(rf"\b{re.escape(name)}\b", comb.lower()): return f"{c}, {'CA' if c in CA_PROVINCES else 'US'}"
    m = re.search(r"\b([A-Z])\d[A-Z]\s*\d[A-Z]\d\b", comb)
    return f"{FSA_MAP[m.group(1)]}, CA" if m and m.group(1) in FSA_MAP else ""

def extract_meta_snippet(html: str) -> str:
    t = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    m = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', html, re.S | re.I) or re.search(r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']', html, re.S | re.I)
    body = strip_tags(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))[:2500]
    return " ".join(x for x in (unescape(t.group(1)).strip() if t else "", unescape(m.group(1)).strip() if m else "", body) if x)

def probe_site_meta(session: requests.Session, url: str) -> tuple[bool, str, str]:
    try:
        with session.get(url, timeout=(3, 4), allow_redirects=True, stream=True) as r:
            if 200 <= r.status_code < 400 and ("html" in r.headers.get("Content-Type", "").lower() or not r.headers.get("Content-Type")):
                buf = b""
                for c in r.iter_content(8192):
                    buf += c
                    if len(buf) >= 32768: break
                meta = extract_meta_snippet(buf.decode(r.encoding or "utf-8", "ignore"))
                if any(k in meta.lower() for k in PARKED_KW): return False, "", meta
                return True, r.url.split("?")[0].split("#")[0].rstrip("/"), meta
    except Exception: pass
    return False, "", ""

def resolve_website_and_meta(session: requests.Session, website: str, email: str, source_url: str) -> tuple[str, str]:
    if website: return website, probe_site_meta(session, website)[2]
    dom = email.split("@", 1)[1].lower()
    if not is_free_domain(dom):
        for cand in (f"https://{dom}", f"https://www.{dom}"):
            ok, final_u, meta = probe_site_meta(session, cand)
            if ok: return final_u, meta
    return source_url, ""

def strip_tags(frag: str, drop_strong: bool = False) -> str:
    if drop_strong: frag = re.sub(r"<strong[^>]*>.*?</strong>", " ", frag, flags=re.S | re.I)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", frag))).strip()


class PageEmailParser(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(); self.base, self.emails, self.sublinks, self._in_a, self._href, self._txt = base, [], [], False, "", []
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k.lower(): (v or "") for k, v in attrs}
        if "data-cfemail" in ad:
            e = norm_email(decode_cfemail(ad["data-cfemail"]))
            if e: self.emails.append(e)
        if tag.lower() == "a":
            href = ad.get("href", "").strip()
            if href.lower().startswith("mailto:"):
                e = norm_email(href)
                if e: self.emails.append(e)
            elif href: self._in_a, self._href, self._txt = True, href, []
    def handle_data(self, data: str) -> None:
        if self._in_a: self._txt.append(data)
    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            full = resolve_url(self.base, self._href)
            if full and any(w in (full.lower() + " " + "".join(self._txt).lower()) for w in ("contact", "about", "team", "staff")):
                if origin_host(full)[1] == origin_host(self.base)[1] and full not in self.sublinks: self.sublinks.append(full)
            self._in_a = False

def extract_page_emails(html: str, base: str) -> tuple[list[str], list[str]]:
    p = PageEmailParser(base); p.feed(html)
    vis = strip_tags(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I))
    found = list(dict.fromkeys(p.emails))
    for m in TEXT_EMAIL_RE.findall(vis):
        e = norm_email(m)
        if e and e not in found: found.append(e)
    return found, p.sublinks

class IRInfoParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(); self.tmpl, self.in_c, self.cd, self.cards, self.cur = 0, False, 0, [], {}
        self.cm, self.cb, self.cpd, self.h1, self.h1b, self.ina, self.ab, self.href = "", [], 0, False, [], False, [], ""
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t, ad = tag.lower(), {k.lower(): (v or "") for k, v in attrs}; cls = ad.get("class", "").split()
        if t == "template": self.tmpl += 1; return
        if self.tmpl: return
        if t == "div" and "exhibitor" in cls and not self.in_c: self.in_c, self.cd, self.cur = True, 1, {"h1": "", "panels": [], "badges": [], "links": []}; return
        if not self.in_c: return
        if t == "div":
            self.cd += 1
            if self.cm: self.cpd += 1
            elif "uk-badge" in cls: self.cm, self.cb, self.cpd = "badges", [], 1
            elif "uk-panel" in cls and "uk-width-1-1" not in cls and "uk-text-right" not in cls: self.cm, self.cb, self.cpd = "panels", [], 1
        elif t == "h1" and not self.cur["h1"]: self.h1, self.h1b = True, []
        elif t == "a" and ad.get("href"): self.ina, self.href, self.ab = True, ad["href"].strip(), []
    def handle_data(self, d: str) -> None:
        if self.in_c:
            if self.h1: self.h1b.append(d)
            if self.ina: self.ab.append(d)
            if self.cm: self.cb.append(d)
    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "template": self.tmpl = max(0, self.tmpl - 1); return
        if self.tmpl or not self.in_c: return
        if t == "h1" and self.h1: self.cur["h1"], self.h1 = " ".join("".join(self.h1b).split()), False
        elif t == "a" and self.ina: self.cur["links"].append((self.href, " ".join("".join(self.ab).split()))); self.ina = False
        elif t == "div":
            if self.cm:
                self.cpd -= 1
                if self.cpd == 0:
                    v = " ".join("".join(self.cb).split())
                    if v: self.cur[self.cm].append(v)
                    self.cm = ""
            self.cd -= 1
            if self.cd == 0: self.cards.append(self.cur); self.in_c = False

class IACTParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(); self.disc, self.reg, self.hd, self.hdb, self.in_i, self.id, self.it, self.tb, self.st = "", "", "", [], False, 0, False, [], ""
        self.in_c, self.cd, self.inp, self.pb, self.pm, self.entries = False, 0, False, [], [], []
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t, ad = tag.lower(), {k.lower(): (v or "") for k, v in attrs}; cls = ad.get("class", "")
        if t in ("h2", "h4") and "elementor-heading-title" in cls: self.hd, self.hdb = t, []; return
        if self.disc != "BUILDING SCIENCES": return
        if t == "div" and "elementor-accordion-item" in cls and not self.in_i: self.in_i, self.id, self.st = True, 1, ""; return
        if not self.in_i: return
        if t == "div":
            self.id += 1
            if "elementor-tab-title" in cls: self.it, self.tb = True, []
            elif "elementor-tab-content" in cls and not self.in_c: self.in_c, self.cd = True, 1
            elif self.in_c: self.cd += 1
        elif t == "a" and "elementor-accordion-title" in cls: self.it, self.tb = True, []
        elif self.in_c and t == "p": self.inp, self.pb, self.pm = True, [], []
        elif self.inp and t == "br": self.pb.append("\n")
        elif self.inp and t == "a":
            if ad.get("href", "").lower().startswith("mailto:"): self.pm.append(ad["href"])
            if "data-cfemail" in ad: self.pm.append(decode_cfemail(ad["data-cfemail"]))
    def handle_data(self, d: str) -> None:
        if self.hd: self.hdb.append(d)
        elif self.it: self.tb.append(d)
        elif self.inp: self.pb.append(d)
    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self.hd == t:
            txt = " ".join("".join(self.hdb).split())
            if t == "h2" and txt.upper() in ("BUILDING SCIENCES", "CONDITION MONITORING", "MEDICAL INFRARED THERMOGRAPHY"): self.disc, self.reg = txt.upper(), ""
            elif t == "h4" and "united states" in txt.lower(): self.reg = "United States"
            elif t == "h2" and "international" in txt.lower(): self.reg = "International"
            self.hd = ""; return
        if not self.in_i: return
        if self.it and t in ("div", "a"): self.st, self.it = " ".join("".join(self.tb).split()), False
        if self.inp and t == "p": self.entries.append({"region": self.reg, "state_label": self.st, "text": unescape("".join(self.pb)), "mailtos": self.pm}); self.inp = False
        if t == "div":
            if self.in_c: self.cd -= 1; self.in_c = self.cd > 0
            self.id -= 1; self.in_i = self.id > 0

class IIBECProfileParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(); self.inw, self.wd, self.inh1, self.h1b = False, 0, False, []
        self.inf, self.ins, self.sb, self.lbl, self.vb, self.fields, self.email, self.website = False, False, [], "", [], {}, "", ""
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t, ad = tag.lower(), {k.lower(): (v or "") for k, v in attrs}; cls = ad.get("class", "")
        if t == "div" and "ironmsmd-single-wrap" in cls and not self.inw: self.inw, self.wd = True, 1; return
        if not self.inw: return
        if t == "h1" and "ironmsmd-single-title" in cls: self.inh1, self.h1b = True, []
        elif t == "div":
            self.wd += 1
            if self.wd == 2: self.inf, self.lbl, self.vb = True, "", []
        elif self.inf and t == "strong" and not self.lbl: self.ins, self.sb = True, []
        elif self.inf and t == "br": self.vb.append(", ")
        elif self.inf and t == "a":
            if "data-cfemail" in ad: self.email = norm_email(decode_cfemail(ad["data-cfemail"])) or self.email
            href = ad.get("href", "").strip()
            if href.lower().startswith("mailto:") and not self.email: self.email = norm_email(href)
            elif self.lbl == "Website" and href and not href.startswith("/cdn-cgi"): self.website = norm_url(href)
    def handle_data(self, d: str) -> None:
        if self.inh1: self.h1b.append(d)
        elif self.ins: self.sb.append(d)
        elif self.inf and self.lbl: self.vb.append(d)
    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self.inw: return
        if t == "h1" and self.inh1: self.fields["h1"], self.inh1 = " ".join("".join(self.h1b).split()), False
        elif t == "strong" and self.ins: self.lbl, self.ins = " ".join("".join(self.sb).split()).rstrip(":"), False
        elif t == "div":
            if self.wd == 2 and self.inf:
                if self.lbl: self.fields[self.lbl] = " ".join("".join(self.vb).split()).strip(" ,")
                self.inf = False
            self.wd -= 1; self.inw = self.wd > 0


def verify_mx(domain: str, session: requests.Session, cache: dict[str, bool]) -> bool:
    domain = domain.lower().strip(".")
    if domain in cache: return cache[domain]
    valid = False
    try:
        proc = subprocess.run(["/usr/bin/dig", "+short", "MX", domain], capture_output=True, text=True, timeout=4, check=False)
        valid = any(re.match(r"^\d+\s+\S+", ln.strip()) and ln.strip() != "0 ." for ln in proc.stdout.splitlines())
    except Exception: pass
    if not valid:
        try:
            r = session.get("https://cloudflare-dns.com/dns-query", params={"name": domain, "type": "MX"}, headers={"Accept": "application/dns-json"}, timeout=5)
            if r.ok:
                d = r.json(); valid = d.get("Status") == 0 and any(a.get("type") == 15 and a.get("data", "").strip() != "0 ." for a in (d.get("Answer") or []))
        except Exception: valid = False
    cache[domain] = valid; return valid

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
    p = IRInfoParser(); p.feed(http_req(session, "POST", url, data={"filter[qf_8]": "10"}, timeout=20).text)
    results, seen_sites = [], set()
    for card in p.cards:
        if "Infrared Inspections - Roofing Systems" not in card["badges"]: continue
        if any(k in " ".join(card["badges"]).lower() for k in ("equipment sales", "window sales", "camera")): continue
        title = re.sub(r"^AnS Company Inc\.\s+", "", card["h1"]).strip()
        addr = " ".join(card["panels"]); loc = parse_loc(addr)
        if not loc or is_excluded(f"{title} {addr}", title, "IRINFO"): continue
        website = next((norm_url(h) for h, _ in card["links"] if norm_url(h) and "irinfo.org" not in h.lower()), "")
        orig, host = origin_host(website)
        if not orig or host in seen_sites or is_excluded(host): continue
        seen_sites.add(host); emails, visited, meta = [], set(), ""
        candidates = [website, f"{orig}/contact", f"{orig}/contact-us", f"{orig}/about", f"{orig}/about-us"]
        for idx, purl in enumerate(candidates):
            if purl in visited: continue
            visited.add(purl)
            try:
                time.sleep(0.15); r = http_req(session, "GET", purl, timeout=6)
                if "text/html" in r.headers.get("Content-Type", ""):
                    if idx == 0: meta = extract_meta_snippet(r.text)
                    found, subs = extract_page_emails(r.text, purl)
                    emails.extend(e for e in found if e not in emails)
                    if idx == 0: candidates.extend(sl for sl in subs[:3] if sl not in candidates)
            except Exception: continue
        best = max(emails, key=lambda em: (1 if host and (em.split("@")[1] == host or em.split("@")[1].endswith("." + host)) else 0, 1 if em.split("@")[0] not in GENERIC_PREFIXES else 0)) if emails else ""
        comp, name = (title.split(" - ", 1)[0].strip(), title.split(" - ", 1)[1].strip()) if " - " in title else (title, f"{title} Team")
        if not best or is_excluded(f"{comp} {name} {website} {best} {meta}", comp, "IRINFO"): continue
        results.append({"name": name, "company": comp, "role_or_credentials": "Infraspection Certified Roof Thermographer", "source": "IRINFO", "source_url": url, "website": website, "email": best, "state_or_country": loc})
    return results


def scrape_iact(session: requests.Session) -> list[dict[str, str]]:
    url = "https://iactthermography.org/locate-thermographer/"
    p = IACTParser(); p.feed(http_req(session, "GET", url, timeout=20).text); results = []
    for e in p.entries:
        if e["region"] not in ("United States", "International") or (e["region"] == "International" and "canada" not in e["state_label"].lower()): continue
        raw = e["text"]
        email = next((norm_email(m) for m in e["mailtos"] if norm_email(m)), "") or next((norm_email(m) for m in TEXT_EMAIL_RE.findall(raw) if norm_email(m)), "")
        if not email: continue
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip() and "@" not in ln and not ln.lower().startswith(("telephone", "phone", "tel:", "cell", "fax", "email", "website", "http://", "https://", "www."))]
        if not lines: continue
        name = lines[0]
        cands = [ln for ln in lines[1:] if not re.match(r"^(director|treasurer|president|vice president|owner|level\s+[i1-3])\b", ln.lower()) and not re.match(r"^(\d+\s+|po\s+box|p\.o\.\s+box)", ln.lower())]
        comp = cands[0] if cands else name
        if re.search(r"\b\d{5}\b|\b[A-Z]\d[A-Z]\s*\d[A-Z]\d\b", comp): comp = name
        loc = parse_loc(raw, e["state_label"])
        if not re.match(r"^[A-Z]{2}, (US|CA)$", loc) or is_excluded(f"{raw} {comp} {name} {email}", comp, "IACT"): continue
        website, meta = resolve_website_and_meta(session, "", email, url)
        if is_excluded(f"{comp} {name} {website} {email} {meta}", comp, "IACT"): continue
        results.append({"name": name, "company": comp, "role_or_credentials": "IACT Certified Building Sciences Thermographer", "source": "IACT", "source_url": url, "website": website, "email": email, "state_or_country": loc})
    return results


def scrape_iibec_candidates(session: requests.Session) -> list[dict[str, Any]]:
    ajax, rows = "https://consultant.iibec.org/wp-admin/admin-ajax.php", []
    for paged in (0, 1):
        params = [("action", "iron_msmember_search_request_load_more"), ("paged", str(paged)), ("posts_per_page", "500"), ("filter[inputServiceCodes][]", "Roof"), ("filter[memberType]", "Consultant"), ("filter[ironmsmd_search_processed]", "1"), ("filter[ironmsmd_filter_type]", "2"), ("filter[initSearch]", "0")]
        for item in http_req(session, "GET", ajax, params=params).json().get("data", {}).get("items", []):
            if len(item) < 7: continue
            memb, st = strip_tags(item[2], True), strip_tags(item[5], True).upper()
            if "retired" in memb.lower() or st not in (US_STATES | CA_PROVINCES): continue
            mh = re.search(r'href=["\']([^"\']+)["\']', item[6] or item[0])
            comp, desig = strip_tags(item[3], True), strip_tags(item[1], True)
            if not mh or is_excluded(comp, comp, "IIBEC"): continue
            rows.append({"name": strip_tags(item[0]), "designation": desig, "company": comp, "state": st, "profile_url": mh.group(1), "fkeys": firm_keys(comp) if comp.strip().lower() not in BLANK_COMPANIES else []})
    counts = Counter(fk for r in rows for fk in r["fkeys"] if fk.startswith("name:"))
    for r in rows:
        fc = max([counts.get(fk, 1) for fk in r["fkeys"]] or [1])
        r["sort_key"] = (0 if fc <= 3 else 1, -int(any(c in r["designation"].upper() for c in ("RRC", "RRO", "RBEC"))), fc)
    rows.sort(key=lambda x: x["sort_key"]); return rows


def fetch_iibec_profile(session: requests.Session, row: dict[str, Any]) -> dict[str, str] | None:
    p = IIBECProfileParser(); p.feed(http_req(session, "GET", row["profile_url"]).text)
    if "Roof Consulting (A)" not in p.fields.get("Services Offered", "") or not p.email: return None
    h1 = p.fields.get("h1") or row["name"]; name_part, h1_creds = h1.split(",", 1) if "," in h1 else (h1, "")
    comp = (p.fields.get("Company") or row["company"] or "").strip()
    if comp.lower() in BLANK_COMPANIES: comp = name_part.strip()
    creds = ", ".join(dict.fromkeys(t.strip(".") for t in re.split(r"[\s,]+", f"{h1_creds} {p.fields.get('Credentials', '')} {row['designation']}".upper()) if t.strip(".") in CRED_TOKENS))
    addr = p.fields.get("Address", "")
    ctry = "CA" if (addr.endswith(" CA") or (not addr.endswith(" US") and row["state"] in CA_PROVINCES)) else "US"
    if is_excluded(f"{comp} {name_part} {p.website} {p.email}", comp, "IIBEC"): return None
    website, meta = resolve_website_and_meta(session, p.website, p.email, row["profile_url"])
    if is_excluded(f"{comp} {name_part} {website} {p.email} {meta}", comp, "IIBEC"): return None
    return {"name": name_part.strip(), "company": comp, "role_or_credentials": f"{creds} — Roof Consultant" if creds else "IIBEC Roof Consultant", "source": "IIBEC", "source_url": row["profile_url"], "website": website, "email": p.email, "state_or_country": f"{row['state']}, {ctry}"}


def run_pipeline() -> None:
    session, mx_cache = make_session(), {}
    stats = {"irinfo_raw": 0, "iact_raw": 0, "iibec_fetched": 0, "mx_dropped": 0, "dedup_dropped": 0}
    accepted: list[Prospect] = []; seen_emails, seen_firms = set(), set()
    def try_accept(rec: dict[str, str]) -> bool:
        email = norm_email(rec["email"])
        if not email or not rec["website"].startswith(("http://", "https://")) or not re.match(r"^[A-Z]{2}, (US|CA)$", rec["state_or_country"]): return False
        if email in seen_emails: stats["dedup_dropped"] += 1; return False
        fks = firm_keys(rec["company"], email, rec["website"])
        if any(fk in seen_firms for fk in fks): stats["dedup_dropped"] += 1; return False
        if not verify_mx(email.split("@", 1)[1], session, mx_cache): stats["mx_dropped"] += 1; return False
        seen_emails.add(email); seen_firms.update(fks)
        accepted.append(Prospect(id="", name=rec["name"], company=rec["company"], role_or_credentials=rec["role_or_credentials"], source=rec["source"], source_url=rec["source_url"], website=rec["website"], email=email, mx_valid=True, state_or_country=rec["state_or_country"], personalization_hook=build_hook(rec["source"], rec["company"], rec["role_or_credentials"], rec["state_or_country"])))
        return True
    print("Fetching IRINFO Roofing Systems directory...", flush=True)
    irinfo_recs = scrape_irinfo(session); stats["irinfo_raw"] = len(irinfo_recs)
    for r in irinfo_recs: try_accept(r)
    print(f"  IRINFO verified: {len(accepted)} (from {stats['irinfo_raw']} website-enriched)", flush=True)
    print("Fetching IACT Building Sciences directory...", flush=True)
    iact_recs = scrape_iact(session); stats["iact_raw"] = len(iact_recs); b_iact = len(accepted)
    for r in iact_recs: try_accept(r)
    print(f"  IACT verified: {len(accepted) - b_iact} (from {stats['iact_raw']} parsed)", flush=True)
    print("Fetching IIBEC Roof Consultants index...", flush=True)
    iibec_rows = scrape_iibec_candidates(session)
    print(f"  IIBEC active US/CA candidates: {len(iibec_rows)}; fetching profiles until {TARGET_COUNT}...", flush=True)
    for row in iibec_rows:
        if len(accepted) >= TARGET_COUNT: break
        if any(fk in seen_firms for fk in row["fkeys"]): continue
        time.sleep(0.25 + random.uniform(0.0, 0.08)); stats["iibec_fetched"] += 1
        try:
            rec = fetch_iibec_profile(session, row)
            if rec: try_accept(rec)
        except Exception: continue
        if stats["iibec_fetched"] % 20 == 0: print(f"  IIBEC progress: fetched={stats['iibec_fetched']} total_accepted={len(accepted)}", flush=True)
    final_list = accepted[:TARGET_COUNT]
    for idx, p in enumerate(final_list, 1): p.id = f"DT-{idx:03d}"
    GTM_DIR.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps([asdict(p) for p in final_list], indent=2) + "\n", encoding="utf-8")
    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS); w.writeheader()
        for p in final_list: d = asdict(p); d["mx_valid"] = "true" if p.mx_valid else "false"; w.writerow(d)
    write_summary(final_list, stats, len(mx_cache))
    print(f"Done: wrote {len(final_list)} verified distinct-firm prospects to {OUT_JSON} & {OUT_CSV}.", flush=True)


def write_summary(prospects: list[Prospect], stats: dict[str, int], mx_domains_checked: int) -> None:
    by_src, by_ctry = Counter(p.source for p in prospects), Counter(p.state_or_country.split(",")[-1].strip() for p in prospects)
    by_reg, ts = Counter(p.state_or_country for p in prospects).most_common(12), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    lines = [
        "# DeckTherm ASTM — Anonymized Prospect Sourcing Summary", "", f"- **Generated (UTC):** {ts}",
        f"- **Total Verified Distinct-Firm Prospects:** {len(prospects)}",
        f"- **Websites Resolved (Directory / Probed Custom Domain / Source Fallback):** {sum(1 for p in prospects if p.website.startswith(('http://', 'https://')))}/{len(prospects)} (100.0%)",
        f"- **Live DNS MX Verified:** {sum(1 for p in prospects if p.mx_valid)}/{len(prospects)} (100.0%) across {mx_domains_checked} unique domains checked (`dig +short MX` + Cloudflare DoH fallback)",
        f"- **Domains Rejected by Live MX:** {stats['mx_dropped']}", f"- **Duplicate Emails / Duplicate Firms Filtered:** {stats['dedup_dropped']}", f"- **IIBEC Profiles Inspected:** {stats['iibec_fetched']}", "",
        "## Breakdown by Source", "| Source | Count | Share |", "|--------|-------|-------|",
    ] + [f"| {s} | {by_src.get(s, 0)} | {(by_src.get(s, 0) / len(prospects) * 100.0 if prospects else 0.0):.1f}% |" for s in ("IRINFO", "IACT", "IIBEC")] + [
        "", "## Country Breakdown", f"- **United States (`US`):** {by_ctry.get('US', 0)}", f"- **Canada (`CA`):** {by_ctry.get('CA', 0)}", "",
        "## Top States / Provinces", "| State / Province | Count |", "|------------------|-------|",
    ] + [f"| {r} | {c} |" for r, c in by_reg] + [
        "", "## Hygiene & PII Compliance", "- Zero raw email addresses, contact names, or personal URLs included in this summary.",
        "- `gtm/prospects_150.json` and `gtm/prospects_150.csv` are excluded from git via `.gitignore`.",
        "- Excluded OEMs, hardware/camera vendors, SaaS competitors, enterprise/national GCs, pure residential home inspectors, custom home builders, municipalities, and junk/role addresses.",
    ]
    OUT_SUMMARY.write_text("\n".join(lines) + "\n", encoding="utf-8")

if __name__ == "__main__": run_pipeline()
