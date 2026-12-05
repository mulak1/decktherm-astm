/**
 * Ungated ASTM C1153 IBC 25% Threshold & Night-Survey Weather Calculator
 * Embedded Trojan Horse micro-tool on /compare and /compare/<slug> pages.
 * Zero innerHTML, zero login, watermarked copyable Appendix B snippet.
 */

import { COMPARE_REF_STORAGE_KEY, evaluateAstmWeather, formatIbcPct } from './astm_math.js';

const byId = (id) => document.getElementById(id);

function readNum(id) {
  const el = byId(id);
  if (!el) return NaN;
  const raw = el.value.trim();
  if (raw === '') return NaN;
  const n = Number(raw);
  return Number.isFinite(n) ? n : NaN;
}

function evaluateIbcArea(totalSqft, wetSqft, threshold) {
  const valid = totalSqft > 0 && wetSqft >= 0 && wetSqft <= totalSqft && threshold > 0 && threshold <= 100;
  if (!valid) {
    return {
      valid: false,
      cls: 'pill pill-warn',
      text: 'Enter valid roof sq ft (> 0), wet sq ft (0..total), and IBC threshold (0..100].',
      verdictShort: 'INVALID_INPUT',
      pctLabel: 'N/A',
    };
  }
  const wetPct = (wetSqft * 100) / totalSqft;
  const exceeds = wetPct > threshold;
  const pctLabel = formatIbcPct(wetPct, threshold, exceeds);
  const threshLabel = Number(threshold.toFixed(2)) === threshold ? threshold.toFixed(2) : String(threshold);
  return {
    valid: true,
    cls: exceeds ? 'pill pill-wet' : 'pill pill-ok',
    text: exceeds
      ? `${pctLabel}% > ${threshLabel}% IBC Threshold — Full Replacement Review`
      : `${pctLabel}% <= ${threshLabel}% IBC Limit — Localized Recover Eligible`,
    verdictShort: exceeds ? 'FULL_REPLACEMENT_REVIEW' : 'LOCALIZED_RECOVER_ELIGIBLE',
    pctLabel,
  };
}

function computeAndRender() {
  const ibcBadge = byId('tc-ibc-badge');
  const wxBadge = byId('tc-weather-badge');
  const snippetEl = byId('tc-snippet');
  if (!ibcBadge || !wxBadge || !snippetEl) return;

  const totalSqft = readNum('tc-total-sqft');
  const wetSqft = readNum('tc-wet-sqft');
  const ibc = evaluateIbcArea(totalSqft, wetSqft, readNum('tc-threshold'));
  ibcBadge.className = ibc.cls;
  ibcBadge.textContent = ibc.text;

  const windMph = readNum('tc-wind');
  const wx = evaluateAstmWeather({
    windMph,
    ambF: readNum('tc-ambient'),
    dewF: readNum('tc-dewpoint'),
    precipIn: readNum('tc-precip'),
  });
  wxBadge.className = wx.status === 'PASS' ? 'pill pill-ok' : 'pill pill-warn';
  wxBadge.textContent = wx.status === 'PASS'
    ? `ASTM C1153 Weather: PASS (Wind ${windMph.toFixed(1)} mph, +${wx.spreadF.toFixed(1)} F spread, 0.00 in)`
    : `ASTM C1153 Weather: CAUTION (${wx.issues.join('; ')})`;

  const areaLine = ibc.valid
    ? `${totalSqft.toLocaleString('en-US')} sq ft | Verified Wet Area: ${wetSqft.toLocaleString('en-US')} sq ft (${ibc.pctLabel}%)`
    : 'N/A sq ft | Verified Wet Area: N/A sq ft (N/A)';
  snippetEl.textContent = [
    'ASTM C1153 Appendix B — Pre-Flight & IBC 25% Threshold Summary',
    `- Roof Deck Area: ${areaLine}`,
    `- IBC Threshold Verdict: ${ibc.verdictShort} (${ibc.text})`,
    `- On-Roof Weather Check: ${wxBadge.textContent} (excludes solar load & 1-4h post-sunset verification)`,
    '- Note: Wet insulation designation requires physical core-cut or Tramex impedance verification.',
    'Powered by DeckTherm ASTM (https://decktherm.io) — 2-Point Aligned .DXF & Editable .DOCX in 24 hrs.',
  ].join('\n');
}

function initTrojanCalculator() {
  const slug = document.body.dataset.compareSlug || 'hub';
  try {
    const existing = JSON.parse(localStorage.getItem(COMPARE_REF_STORAGE_KEY) || 'null');
    if (slug !== 'hub' || !existing?.slug) {
      localStorage.setItem(COMPARE_REF_STORAGE_KEY, JSON.stringify({ slug, ts: new Date().toISOString() }));
    }
  } catch {}

  for (const id of ['tc-total-sqft', 'tc-wet-sqft', 'tc-threshold', 'tc-wind', 'tc-ambient', 'tc-dewpoint', 'tc-precip']) {
    const el = byId(id);
    if (el) el.addEventListener('input', computeAndRender);
  }

  const copyBtn = byId('tc-copy-btn');
  const copyStatus = byId('tc-copy-status');
  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      const txt = byId('tc-snippet')?.textContent || '';
      try {
        await navigator.clipboard.writeText(txt);
        if (copyStatus) copyStatus.textContent = 'Copied Appendix B snippet with DeckTherm attribution.';
      } catch {
        if (copyStatus) copyStatus.textContent = 'Select and copy the snippet box above.';
      }
    });
  }
  computeAndRender();
}

initTrojanCalculator();
