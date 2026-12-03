"""HTML parsers and email/URL normalization helpers for directory prospect sourcing."""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from typing import Any

DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)
LOCAL_PART_RE = re.compile(r"^[a-z0-9._%+\-]+$")
TEXT_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,10}")
JUNK_PREFIXES = set(
    "noreply no-reply donotreply do-not-reply webmaster postmaster hostmaster mailer-daemon "
    "abuse privacy support help admin billing accounts careers jobs hr press media unsubscribe "
    "bounce sales-noreply you".split()
)
JUNK_DOMAINS = set(
    "example.com example.org example.net company.com domain.com yourdomain.com email.com test.com "
    "wixpress.com sentry.io sentry-next.wixpress.com cloudflare.com wordpress.com godaddy.com "
    "squarespace.com flir.com tremcoroofing.com tremcoinc.com tremcocpg.com viperimaging.com "
    "sitetechnologies.io".split()
)


def is_valid_rfc1123_domain(domain: str) -> bool:
    """Strictly validate RFC 1123 hostname (blocks leading '-', '+', '..', and control chars)."""
    d = (domain or "").strip().lower().rstrip(".")
    return bool(d) and len(d) <= 253 and bool(DOMAIN_RE.match(d))


def decode_cfemail(hx: str) -> str:
    try:
        key = int(hx[:2], 16)
        return "".join(chr(int(hx[i : i + 2], 16) ^ key) for i in range(2, len(hx), 2))
    except (ValueError, IndexError):
        return ""


def norm_email(raw: str) -> str:
    s = unescape(raw or "").strip()
    if s.lower().startswith("mailto:"):
        s = s[7:]
    s = s.split("?")[0].split("#")[0].strip().strip(".,;:<>()[]{}\"'").lower()
    if "@" not in s or s.count("@") != 1:
        return ""
    loc, dom = s.split("@", 1)
    if not LOCAL_PART_RE.match(loc) or not is_valid_rfc1123_domain(dom):
        return ""
    tld = dom.rsplit(".", 1)[-1]
    if not (2 <= len(tld) <= 10 and tld.isalpha()):
        return ""
    if loc in JUNK_PREFIXES or dom in JUNK_DOMAINS or any(dom.endswith("." + j) for j in JUNK_DOMAINS):
        return ""
    if dom.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")):
        return ""
    return s


def norm_url(raw: str) -> str:
    u = (raw or "").strip()
    if not u or u.startswith(("mailto:", "tel:", "javascript:", "#")):
        return ""
    return ("https://" + u.lstrip("/") if not u.startswith(("http://", "https://")) else u).rstrip("/")


def origin_host(url: str) -> tuple[str, str]:
    if "://" not in url:
        return "", ""
    sch, rest = url.split("://", 1)
    host = rest.split("/", 1)[0].split("?", 1)[0].lower()
    return f"{sch}://{host}", (host[4:] if host.startswith("www.") else host)


def resolve_url(base: str, href: str) -> str:
    href = (href or "").strip()
    if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
        return ""
    if href.startswith(("http://", "https://")):
        return href
    orig, _ = origin_host(base)
    if not orig:
        return ""
    if href.startswith("//"):
        return f"{base.split('://', 1)[0]}:{href}"
    return orig + href if href.startswith("/") else f"{base.rsplit('/', 1)[0]}/{href}"


def strip_tags(frag: str, drop_strong: bool = False) -> str:
    if drop_strong:
        frag = re.sub(r"<strong[^>]*>.*?</strong>", " ", frag, flags=re.S | re.I)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", frag))).strip()


def extract_meta_snippet(html_text: str) -> str:
    t = re.search(r"<title[^>]*>(.*?)</title>", html_text, re.S | re.I)
    m = re.search(
        r'<meta[^>]+name=["\']description["\'][^>]+content=["\'](.*?)["\']', html_text, re.S | re.I
    ) or re.search(
        r'<meta[^>]+content=["\'](.*?)["\'][^>]+name=["\']description["\']', html_text, re.S | re.I
    )
    body = strip_tags(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html_text, flags=re.S | re.I))[:2500]
    parts = (
        unescape(t.group(1)).strip() if t else "",
        unescape(m.group(1)).strip() if m else "",
        body,
    )
    return " ".join(x for x in parts if x)


class PageEmailParser(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__()
        self.base = base
        self.emails: list[str] = []
        self.sublinks: list[str] = []
        self._in_a = False
        self._href = ""
        self._txt: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k.lower(): (v or "") for k, v in attrs}
        if "data-cfemail" in ad:
            e = norm_email(decode_cfemail(ad["data-cfemail"]))
            if e:
                self.emails.append(e)
        if tag.lower() == "a":
            href = ad.get("href", "").strip()
            if href.lower().startswith("mailto:"):
                e = norm_email(href)
                if e:
                    self.emails.append(e)
            elif href:
                self._in_a, self._href, self._txt = True, href, []

    def handle_data(self, data: str) -> None:
        if self._in_a:
            self._txt.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._in_a:
            full = resolve_url(self.base, self._href)
            hay = full.lower() + " " + "".join(self._txt).lower()
            if full and any(w in hay for w in ("contact", "about", "team", "staff")):
                if origin_host(full)[1] == origin_host(self.base)[1] and full not in self.sublinks:
                    self.sublinks.append(full)
            self._in_a = False


def extract_page_emails(html_text: str, base: str) -> tuple[list[str], list[str]]:
    parser = PageEmailParser(base)
    parser.feed(html_text)
    vis = strip_tags(re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html_text, flags=re.S | re.I))
    found = list(dict.fromkeys(parser.emails))
    for match in TEXT_EMAIL_RE.findall(vis):
        email = norm_email(match)
        if email and email not in found:
            found.append(email)
    return found, parser.sublinks


class IRInfoParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tmpl = 0
        self.in_c = False
        self.cd = 0
        self.cards: list[dict[str, Any]] = []
        self.cur: dict[str, Any] = {}
        self.cm = ""
        self.cb: list[str] = []
        self.cpd = 0
        self.h1 = False
        self.h1b: list[str] = []
        self.ina = False
        self.ab: list[str] = []
        self.href = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = ad.get("class", "").split()
        if t == "template":
            self.tmpl += 1
            return
        if self.tmpl:
            return
        if t == "div" and "exhibitor" in cls and not self.in_c:
            self.in_c, self.cd = True, 1
            self.cur = {"h1": "", "panels": [], "badges": [], "links": []}
            return
        if not self.in_c:
            return
        if t == "div":
            self.cd += 1
            if self.cm:
                self.cpd += 1
            elif "uk-badge" in cls:
                self.cm, self.cb, self.cpd = "badges", [], 1
            elif "uk-panel" in cls and "uk-width-1-1" not in cls and "uk-text-right" not in cls:
                self.cm, self.cb, self.cpd = "panels", [], 1
        elif t == "h1" and not self.cur["h1"]:
            self.h1, self.h1b = True, []
        elif t == "a" and ad.get("href"):
            self.ina, self.href, self.ab = True, ad["href"].strip(), []

    def handle_data(self, d: str) -> None:
        if self.in_c:
            if self.h1:
                self.h1b.append(d)
            if self.ina:
                self.ab.append(d)
            if self.cm:
                self.cb.append(d)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "template":
            self.tmpl = max(0, self.tmpl - 1)
            return
        if self.tmpl or not self.in_c:
            return
        if t == "h1" and self.h1:
            self.cur["h1"], self.h1 = " ".join("".join(self.h1b).split()), False
        elif t == "a" and self.ina:
            self.cur["links"].append((self.href, " ".join("".join(self.ab).split())))
            self.ina = False
        elif t == "div":
            if self.cm:
                self.cpd -= 1
                if self.cpd == 0:
                    val = " ".join("".join(self.cb).split())
                    if val:
                        self.cur[self.cm].append(val)
                    self.cm = ""
            self.cd -= 1
            if self.cd == 0:
                self.cards.append(self.cur)
                self.in_c = False


class IACTParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.disc = self.reg = self.hd = self.st = ""
        self.hdb: list[str] = []
        self.in_i = self.it = self.in_c = self.inp = False
        self.id = self.cd = 0
        self.tb: list[str] = []
        self.pb: list[str] = []
        self.pm: list[str] = []
        self.entries: list[dict[str, Any]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = ad.get("class", "")
        if t in ("h2", "h4") and "elementor-heading-title" in cls:
            self.hd, self.hdb = t, []
            return
        if self.disc != "BUILDING SCIENCES":
            return
        if t == "div" and "elementor-accordion-item" in cls and not self.in_i:
            self.in_i, self.id, self.st = True, 1, ""
            return
        if not self.in_i:
            return
        if t == "div":
            self.id += 1
            if "elementor-tab-title" in cls:
                self.it, self.tb = True, []
            elif "elementor-tab-content" in cls and not self.in_c:
                self.in_c, self.cd = True, 1
            elif self.in_c:
                self.cd += 1
        elif t == "a" and "elementor-accordion-title" in cls:
            self.it, self.tb = True, []
        elif self.in_c and t == "p":
            self.inp, self.pb, self.pm = True, [], []
        elif self.inp and t == "br":
            self.pb.append("\n")
        elif self.inp and t == "a":
            if ad.get("href", "").lower().startswith("mailto:"):
                self.pm.append(ad["href"])
            if "data-cfemail" in ad:
                self.pm.append(decode_cfemail(ad["data-cfemail"]))

    def handle_data(self, d: str) -> None:
        if self.hd:
            self.hdb.append(d)
        elif self.it:
            self.tb.append(d)
        elif self.inp:
            self.pb.append(d)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self.hd == t:
            txt = " ".join("".join(self.hdb).split())
            if t == "h2" and txt.upper() in ("BUILDING SCIENCES", "CONDITION MONITORING", "MEDICAL INFRARED THERMOGRAPHY"):
                self.disc, self.reg = txt.upper(), ""
            elif t == "h4" and "united states" in txt.lower():
                self.reg = "United States"
            elif t == "h2" and "international" in txt.lower():
                self.reg = "International"
            self.hd = ""
            return
        if not self.in_i:
            return
        if self.it and t in ("div", "a"):
            self.st, self.it = " ".join("".join(self.tb).split()), False
        if self.inp and t == "p":
            self.entries.append({"region": self.reg, "state_label": self.st, "text": unescape("".join(self.pb)), "mailtos": self.pm})
            self.inp = False
        if t == "div":
            if self.in_c:
                self.cd -= 1
                self.in_c = self.cd > 0
            self.id -= 1
            self.in_i = self.id > 0


class IIBECProfileParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inw = self.inh1 = self.inf = self.ins = False
        self.wd = 0
        self.h1b: list[str] = []
        self.sb: list[str] = []
        self.vb: list[str] = []
        self.lbl = self.email = self.website = ""
        self.fields: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        cls = ad.get("class", "")
        if t == "div" and "ironmsmd-single-wrap" in cls and not self.inw:
            self.inw, self.wd = True, 1
            return
        if not self.inw:
            return
        if t == "h1" and "ironmsmd-single-title" in cls:
            self.inh1, self.h1b = True, []
        elif t == "div":
            self.wd += 1
            if self.wd == 2:
                self.inf, self.lbl, self.vb = True, "", []
        elif self.inf and t == "strong" and not self.lbl:
            self.ins, self.sb = True, []
        elif self.inf and t == "br":
            self.vb.append(", ")
        elif self.inf and t == "a":
            if "data-cfemail" in ad:
                self.email = norm_email(decode_cfemail(ad["data-cfemail"])) or self.email
            href = ad.get("href", "").strip()
            if href.lower().startswith("mailto:") and not self.email:
                self.email = norm_email(href)
            elif self.lbl == "Website" and href and not href.startswith("/cdn-cgi"):
                self.website = norm_url(href)

    def handle_data(self, d: str) -> None:
        if self.inh1:
            self.h1b.append(d)
        elif self.ins:
            self.sb.append(d)
        elif self.inf and self.lbl:
            self.vb.append(d)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if not self.inw:
            return
        if t == "h1" and self.inh1:
            self.fields["h1"], self.inh1 = " ".join("".join(self.h1b).split()), False
        elif t == "strong" and self.ins:
            self.lbl, self.ins = " ".join("".join(self.sb).split()).rstrip(":"), False
        elif t == "div":
            if self.wd == 2 and self.inf:
                if self.lbl:
                    self.fields[self.lbl] = " ".join("".join(self.vb).split()).strip(" ,")
                self.inf = False
            self.wd -= 1
            self.inw = self.wd > 0
