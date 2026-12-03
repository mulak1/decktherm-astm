"""Pytest fixtures, dual-mode guards, CLI runner, and Mode-0 ephemeral fixture server."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator

import pytest

REPO_ROOT = Path("/Users/kadermula/Downloads/Ideas/decktherm-astm")
E2E_DIR = Path(__file__).resolve().parent
PW_PROBE = E2E_DIR / "pw_probe.mjs"

_FIXTURE_INDEX_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DeckTherm ASTM — E2E Fixture</title>
<style>
*{box-sizing:border-box}body{font-family:system-ui,sans-serif;margin:0;padding:16px;max-width:100vw;overflow-x:hidden}
button,a.cta{min-height:44px;padding:10px 16px;display:inline-flex;align-items:center;gap:8px}
.badge{display:inline-block;padding:4px 8px;border:1px solid #334;white-space:normal}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
</style></head><body><main>
<h1>DeckTherm ASTM</h1>
<p>100-250 ft AGL commercial flat-roof IR imagery contains zero consumer PII. Send closed, non-NDA, or anonymized past roof datasets. ITAR and defense facilities excluded.</p>
<p>Free 24-hour 1st-roof conversion: editable .DOCX, 2-point aligned .DXF, and NOAA weather log.</p>
<div class="grid"><div>$99/roof PAYG</div><div>$149/roof (&gt;100k sq ft)</div><div>$790/yr 10-Roof Rollover Pack</div></div>
<nav><a class="cta" href="/privacy">Privacy Policy</a> <a class="cta" href="/nda">1-Click Mutual NDA</a></nav>
<section id="astm-preview">
  <button type="button" id="btn-s1">Stage 1</button>
  <button type="button" id="btn-s2">Stage 2</button>
  <div id="preview-stage" data-preview-stage></div>
  <div>
    <label><input type="checkbox" data-layer="IR_SUSPECT" checked> IR_SUSPECT</label>
    <label><input type="checkbox" data-layer="IR_VERIFIED_WET" checked> IR_VERIFIED_WET</label>
    <label><input type="checkbox" data-layer="CORE_CUT_PINS" checked> CORE_CUT_PINS</label>
    <label><input type="checkbox" data-layer="DRY_CONTROL" checked> DRY_CONTROL</label>
  </div>
  <label>IBC Wet % <input id="ibc-wet-input" data-ibc-wet type="range" min="0" max="100" step="0.01" value="18.5"></label>
  <div id="ibc-verdict" data-ibc-verdict class="badge">18.5% — Below 25% IBC threshold (Localized tear-off/recover)</div>
  <div id="weather-panel">Nearest Station Reference: KMDW (Wind 6 mph, 0.00 in 24h precip) | On-Roof Editable Field: [ ]</div>
</section></main><script>
const stageEl=document.getElementById('preview-stage');
function renderS1(){stageEl.innerHTML='<span class="badge">Unverified Suspect Thermal Anomalies</span><p>Stage 1 Pre-Ground-Truth: Nearest Station Reference logged beside editable on-roof fields. CAD layers: IR_SUSPECT, CORE_CUT_PINS, DRY_CONTROL.</p>';}
function renderS2(){stageEl.innerHTML='<span class="badge">Verified Ground Truth</span><p>Verified Wet: 18,450 sq ft (21.7% of roof). Resolutions: Wet, Dry, False Positive (Ponding, Thermal Bridge, Ballast, HVAC). CAD layers: IR_SUSPECT, IR_VERIFIED_WET, CORE_CUT_PINS, DRY_CONTROL.</p>';}
document.getElementById('btn-s1').addEventListener('click',renderS1);
document.getElementById('btn-s2').addEventListener('click',renderS2);
document.getElementById('ibc-wet-input').addEventListener('input',e=>{
  const v=Math.max(0,Math.min(100,parseFloat(e.target.value||'0')));
  document.getElementById('ibc-verdict').textContent=v>25?`${v.toFixed(2)}% — Exceeds 25% IBC threshold (Full roof section replacement)`:`${v.toFixed(2)}% — Below 25% IBC threshold (Localized tear-off/recover)`;
});
renderS1();
</script></body></html>"""

_FIXTURE_PRIVACY_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Privacy Policy — DeckTherm ASTM</title>
<style>body{font-family:system-ui,sans-serif;margin:0;padding:16px}a.cta{min-height:44px;display:inline-flex;align-items:center}</style></head>
<body><main><h1>Zero-AI-Training &amp; 7-Day Auto-Purge Privacy Policy</h1>
<p>Commercial flat-roof IR imagery captured at 100-250 ft AGL contains zero consumer PII.</p>
<p>Zero-AI-Training commitment: uploaded roof files are never used to train AI models.</p>
<p>7-Day Auto-Purge: all uploaded client files are automatically purged after 7 days.</p>
<p>ITAR and defense facilities are strictly excluded. Submit closed, non-NDA, or anonymized datasets.</p>
<a class="cta" href="/">Back Home</a> <a class="cta" href="/nda">1-Click Mutual NDA</a></main></body></html>"""

_FIXTURE_NDA_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>1-Click Mutual NDA — DeckTherm ASTM</title>
<style>body{font-family:system-ui,sans-serif;margin:0;padding:16px}button,input{min-height:44px}</style></head>
<body><main><h1>1-Click Standard Mutual NDA</h1>
<form id="nda-form"><label>Firm Name <input id="nda-firm" name="firm"></label>
<label>Signer Name <input id="nda-signer" name="signer"></label>
<label><input id="nda-itar" type="checkbox"> Confirm non-ITAR / non-defense facility</label>
<button id="nda-submit" type="submit">Execute 1-Click Mutual NDA</button></form>
<div id="nda-err" role="alert"></div><div id="nda-receipt" data-nda-receipt></div>
<a id="nda-download" style="display:none" download="decktherm-mutual-nda.txt">Download Certificate</a>
</main><script>
async function sha256Hex(s){const b=new TextEncoder().encode(s);const h=await crypto.subtle.digest('SHA-256',b);return [...new Uint8Array(h)].map(x=>x.toString(16).padStart(2,'0')).join('');}
document.getElementById('nda-form').addEventListener('submit',async e=>{
  e.preventDefault();
  const firm=document.getElementById('nda-firm').value.trim();
  const signer=document.getElementById('nda-signer').value.trim();
  const itar=document.getElementById('nda-itar').checked;
  const err=document.getElementById('nda-err');const rec=document.getElementById('nda-receipt');const dl=document.getElementById('nda-download');
  rec.textContent='';dl.style.display='none';
  if(!firm||!signer){err.textContent='Firm name and signer name are required.';return;}
  if(!itar){err.textContent='ITAR non-defense attestation checkbox is required.';return;}
  err.textContent='';
  const ts=new Date().toISOString();
  const body=`DeckTherm ASTM Standard Mutual NDA\\nFirm: ${firm}\\nSigner: ${signer}\\nTimestamp: ${ts}\\nZero-AI-Training & 7-Day Auto-Purge`;
  const hash=await sha256Hex(body);
  const full=`${body}\\nSHA-256: ${hash}`;
  rec.textContent=`Executed Mutual NDA | Firm: ${firm} | Signer: ${signer} | ${ts} | SHA-256: ${hash}`;
  dl.href='data:text/plain;charset=utf-8,'+encodeURIComponent(full);
  dl.style.display='inline-block';
});
</script></body></html>"""


def is_live_mode() -> bool:
    return os.environ.get("DECKTHERM_RUN_LIVE", "0") == "1"


def require_live_or_skip(condition: bool, reason: str) -> None:
    """Fail closed in DECKTHERM_RUN_LIVE=1; honestly skip in DECKTHERM_RUN_LIVE=0."""
    if condition:
        return
    if is_live_mode():
        pytest.fail(f"LIVE GATE FAILURE: {reason}")
    pytest.skip(reason)


def get_cli_cmd() -> list[str] | None:
    """Return python command list for `python -m decktherm`, or None if unbuilt."""
    if not (REPO_ROOT / "src" / "decktherm").is_dir():
        return None
    venv_py = REPO_ROOT / ".venv" / "bin" / "python"
    if venv_py.is_file():
        return [str(venv_py)]
    if shutil.which("uv") and (REPO_ROOT / "pyproject.toml").is_file():
        return ["uv", "run", "--project", str(REPO_ROOT), "python"]
    return [sys.executable]


def run_cli(args: list[str], timeout: int = 90) -> subprocess.CompletedProcess[str]:
    cmd = get_cli_cmd()
    if cmd is None:
        raise RuntimeError("M1 CLI package src/decktherm not available")
    env = dict(os.environ)
    src_path = str(REPO_ROOT / "src")
    env["PYTHONPATH"] = f"{src_path}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else src_path
    return subprocess.run(
        [*cmd, "-m", "decktherm", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


class _FixtureHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        routes = {
            "/": (200, _FIXTURE_INDEX_HTML),
            "/privacy": (200, _FIXTURE_PRIVACY_HTML),
            "/privacy/": (200, _FIXTURE_PRIVACY_HTML),
            "/nda": (200, _FIXTURE_NDA_HTML),
            "/nda/": (200, _FIXTURE_NDA_HTML),
        }
        status, html = routes.get(path, (404, "<!doctype html><html><body><h1>404 Not Found</h1></body></html>"))
        payload = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


@pytest.fixture(scope="session")
def run_live() -> bool:
    return is_live_mode()


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def base_url() -> str | None:
    val = os.environ.get("DECKTHERM_BASE_URL", "").strip()
    return val.rstrip("/") if val else None


@pytest.fixture(scope="session")
def real_web_ready(base_url: str | None) -> bool:
    return bool(base_url)


@pytest.fixture(scope="session")
def ephemeral_fixture_url(run_live: bool, base_url: str | None) -> Iterator[str | None]:
    """Start minimal local fixture HTTP server ONLY when Mode 0 and DECKTHERM_BASE_URL is unset."""
    if run_live or base_url:
        yield None
        return
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.fixture(scope="session")
def probe_url(run_live: bool, base_url: str | None, ephemeral_fixture_url: str | None) -> str:
    if run_live:
        require_live_or_skip(bool(base_url), "DECKTHERM_BASE_URL must be set when DECKTHERM_RUN_LIVE=1")
        assert base_url is not None
        return base_url
    return base_url or ephemeral_fixture_url or ""


@pytest.fixture(scope="session")
def pw_audit(probe_url: str) -> dict[str, Any]:
    """Execute Node ESM Playwright probe once per session against probe_url."""
    proc = subprocess.run(
        ["node", str(PW_PROBE), "--base-url", probe_url, "--suite", "all", "--strict"],
        cwd=str(E2E_DIR),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        pytest.fail(f"pw_probe.mjs failed (exit {proc.returncode}):\n{proc.stderr}\n{proc.stdout}")
    return json.loads(proc.stdout)
