/**
 * Shared ASTM C1153 IBC threshold & weather compliance helpers.
 * Mirrors src/decktherm/weather_checks.py (wind <= 15.0 mph PASS, spread >= 4.0 F PASS,
 * 0 < spread < 4.0 F WARN, spread <= 0 F FAIL, 24h precip == 0.00 in PASS).
 */

export const COMPARE_REF_STORAGE_KEY = 'decktherm_compare_ref_v1';
const SAFE_REF_RE = /^[a-zA-Z0-9_-]{1,64}$/;

export function sanitizeRef(raw) {
  const trimmed = String(raw || '').trim();
  return SAFE_REF_RE.test(trimmed) ? trimmed : '';
}

export function formatIbcPct(value, threshold, exceeds) {
  let out = value.toFixed(2);
  for (const digits of [2, 3, 4]) {
    const cand = value.toFixed(digits);
    const num = Number(cand);
    out = cand;
    if (exceeds ? num > threshold : num <= threshold) break;
  }
  return out;
}

export function evaluateAstmWeather({ windMph, ambF, dewF, precipIn }) {
  const valid = Number.isFinite(windMph) && windMph >= 0
    && Number.isFinite(ambF) && Number.isFinite(dewF)
    && Number.isFinite(precipIn) && precipIn >= 0;
  if (!valid) {
    return {
      status: 'INVALID',
      issues: ['Enter valid wind (>=0), ambient/dew point F, and 24h precip (>=0)'],
      spreadF: NaN,
    };
  }
  const spreadF = Math.round((ambF - dewF) * 100) / 100;
  const issues = [];
  if (windMph > 15.0) issues.push(`Wind ${windMph.toFixed(1)} mph > 15.0 mph`);
  if (spreadF <= 0.0) issues.push(`Dew spread ${spreadF.toFixed(1)} F <= 0.0 F (condensation risk)`);
  else if (spreadF < 4.0) issues.push(`Dew spread ${spreadF.toFixed(1)} F < 4.0 F (WARN)`);
  if (precipIn > 0.0) issues.push(`24h precip ${precipIn.toFixed(2)} in > 0.00 in`);
  return { status: issues.length === 0 ? 'PASS' : 'CAUTION', issues, spreadF };
}
