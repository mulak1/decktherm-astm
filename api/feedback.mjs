import crypto from 'node:crypto';

const ALLOWED_TRIGGERS = new Set([
  'footer_prompt', 'manual_snag', 'rage_click', 'app_error', 'parse_error', 'empty_result', 'checkout_canceled', 'pricing_exit',
]);
const ALLOWED_CATEGORIES = new Set([
  'cad_dxf_or_floorplan', 'astm_docx_or_weather', 'intake_or_nda', 'pricing_or_checkout',
]);
const VIEWPORT_BUCKETS = new Set(['mobile', 'tablet', 'desktop', 'unknown']);
const ERROR_CODE_RE = /^[A-Z0-9_]{2,40}$/;
const ROUTE_PATH_RE = /^\/[a-zA-Z0-9/._-]{0,119}$/;
const EMAIL_RE = /(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b/g;
const PHONE_RE = /(?<!\d)(?:\+\d{1,3}[\s./-]?(?:\(\d{1,4}\)[\s./-]?(?:\d[\s./-]?){6,12}\d|(?:\d[\s./-]?){7,12}\d)|(?:\(\d{3}\)[\s./-]?|\d{3}[\s./-])\d{3}[\s./-]\d{4})(?!\d)/g;
const PATH_RE = /(?:\\\\[^\s"'<>]+|(?<![A-Za-z0-9_])[A-Za-z]:[\\/](?!\/)[^\s"'<>]+|(?:^|(?<=[\s"'(\[]))(?:~|\/(?:Users|home|var|tmp|mnt|Volumes))\/[^\s"'<>]+)/gi;
const FILE_EXT_RE = /(?:(?<![\w.-])[\w.-]+(?:[ \t]+[\w.-]+){0,4}\.(?:pdf|pdb|xlsx|xls|docx|doc|csv|dxf|tif|tiff|pem|key|env)(?![A-Za-z0-9_])|(?:^|(?<=[\s"'(\[]))\.env(?=$|[\s"'.,;:)\]]))/gi;
const RAW_PDF_RE = /%pdf-|data:\s*application\/pdf/i;
const BINARY_RE = /%pdf-|data:\s*application\/pdf|[\x00-\x08\x0B\x0C\x0E-\x1F\x7F-\x9F]/i;
const BASE64_PDF_RE = /JVBERi|JVBCR|VQREYt|UERGL|JXBkZi0|WCVwZGYt/;
const JSON_CT_RE = /^application\/json(?:\s*;|$)/i;

const buckets = new Map();
function checkRateLimit(key, now = Date.now()) {
  const windowMs = 15 * 60 * 1000;
  const cutoff = now - windowMs;
  const list = (buckets.get(key) || []).filter((ts) => ts > cutoff);
  if (list.length >= 15) {
    buckets.delete(key);
    buckets.set(key, list);
    return { allowed: false, retryAfterSec: Math.max(1, Math.ceil((list[0] + windowMs - now) / 1000)) };
  }
  if (!buckets.has(key) && buckets.size >= 2000) {
    for (const [bk, tsList] of buckets) {
      if (!tsList.some((ts) => ts > cutoff)) buckets.delete(bk);
    }
    if (buckets.size >= 2000) {
      const oldest = buckets.keys().next().value;
      if (oldest !== undefined) buckets.delete(oldest);
    }
  }
  list.push(now);
  buckets.delete(key);
  buckets.set(key, list);
  return { allowed: true, retryAfterSec: 0 };
}

function getTrustedIp(req) {
  const realIp = String(req.headers?.['x-real-ip'] || '').trim();
  if (realIp) return realIp;
  const xffParts = String(req.headers?.['x-forwarded-for'] || '').split(',').map((s) => s.trim()).filter(Boolean);
  if (xffParts.length > 0) return xffParts[xffParts.length - 1];
  return req.socket?.remoteAddress || 'unknown';
}

function hasBinaryOrPdfPayload(raw) {
  if (!raw) return false;
  if (BINARY_RE.test(raw)) return true;
  const compact = raw.replace(/\s+/g, '');
  return RAW_PDF_RE.test(compact) || BASE64_PDF_RE.test(compact);
}

export function scrubText(raw, maxLen = 1000) {
  return String(raw ?? '')
    .replace(/\r\n?/g, '\n')
    .replace(/\u2014|\u2013/g, '-')
    .replace(EMAIL_RE, '[REDACTED_EMAIL]')
    .replace(PHONE_RE, '[REDACTED_PHONE]')
    .replace(PATH_RE, '[REDACTED_FILE]')
    .replace(FILE_EXT_RE, '[REDACTED_FILE]')
    .replace(/[ \t]{2,}/g, ' ')
    .trim()
    .slice(0, maxLen)
    .trim();
}

export function normalizeRoute(raw) {
  const stripped = String(raw ?? '/').split(/[?#]/)[0].trim();
  const prefixed = stripped.startsWith('/') ? stripped : `/${stripped}`;
  const collapsed = prefixed.replace(/\/{2,}/g, '/');
  const trimmed = collapsed.length > 1 ? collapsed.replace(/\/+$/, '') : '/';
  if (trimmed.includes('..') || trimmed.includes('\\') || !ROUTE_PATH_RE.test(trimmed)) return '/';
  return trimmed;
}

function sendJson(res, status, payload, extra = {}) {
  res.statusCode = status;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  for (const [k, v] of Object.entries(extra)) res.setHeader(k, v);
  res.end(JSON.stringify(payload));
}

export default async function handler(req, res) {
  const method = String(req.method || 'GET').toUpperCase();
  if (method !== 'POST') return sendJson(res, 405, { ok: false, error: 'Method not allowed.', code: 'METHOD_NOT_ALLOWED' });
  if (!JSON_CT_RE.test(String(req.headers?.['content-type'] || ''))) {
    return sendJson(res, 415, { ok: false, error: 'Content-Type must be application/json.', code: 'UNSUPPORTED_MEDIA_TYPE' });
  }
  if (String(req.headers?.['sec-fetch-site'] || '').toLowerCase() === 'cross-site') {
    return sendJson(res, 403, { ok: false, error: 'Cross-site feedback submissions are not allowed.', code: 'CROSS_SITE_FORBIDDEN' });
  }
  const rl = checkRateLimit(`hw:${getTrustedIp(req)}`);
  if (!rl.allowed) return sendJson(res, 429, { ok: false, error: 'Too many feedback submissions.', code: 'FEEDBACK_RATE_LIMITED' }, { 'Retry-After': String(rl.retryAfterSec) });

  let body;
  try {
    body = req.body;
  } catch (e) {
    return sendJson(res, Number(e?.statusCode || e?.status) || 400, { ok: false, error: 'Invalid JSON body.', code: 'INVALID_JSON' });
  }
  if (body === undefined) {
    const chunks = [];
    let total = 0;
    for await (const c of req) {
      total += c.length;
      if (total > 16 * 1024) return sendJson(res, 413, { ok: false, error: 'Payload too large.', code: 'PAYLOAD_TOO_LARGE' });
      chunks.push(c);
    }
    try { body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}'); } catch { return sendJson(res, 400, { ok: false, error: 'Invalid JSON body.', code: 'INVALID_JSON' }); }
  } else {
    const rawSize = Buffer.byteLength(typeof body === 'string' ? body : JSON.stringify(body), 'utf8');
    if (rawSize > 16 * 1024) return sendJson(res, 413, { ok: false, error: 'Payload too large.', code: 'PAYLOAD_TOO_LARGE' });
    if (typeof body === 'string') {
      try { body = JSON.parse(body || '{}'); } catch { return sendJson(res, 400, { ok: false, error: 'Invalid JSON body.', code: 'INVALID_JSON' }); }
    }
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return sendJson(res, 400, { ok: false, error: 'Invalid feedback payload.', code: 'INVALID_FEEDBACK' });
  }
  for (const hp of ['hp_website', 'website_url']) {
    if (body[hp] !== undefined && body[hp] !== null) {
      if (typeof body[hp] !== 'string') return sendJson(res, 400, { ok: false, error: 'All feedback fields must be strings.', code: 'INVALID_FEEDBACK' });
      if (body[hp].trim().length > 0) return sendJson(res, 200, { ok: true, received: true });
    }
  }
  const getStr = (k, alt, def = '') => {
    const v = body[k] ?? (alt ? body[alt] : undefined);
    if (v === undefined || v === null) return { ok: true, value: def };
    if (typeof v !== 'string') return { ok: false, value: '' };
    return { ok: true, value: v };
  };
  const intentF = getStr('intentText', 'intent_text', '');
  const issueF = getStr('issueText', 'issue_text', '');
  const trigF = getStr('triggerCode', 'trigger_code', 'footer_prompt');
  const catF = getStr('category', '', '');
  const errF = getStr('errorCode', 'error_code', '');
  const vpF = getStr('viewportBucket', 'viewport_bucket', 'unknown');
  const routeF = getStr('routePath', 'route_path', '/');
  if (![intentF, issueF, trigF, catF, errF, vpF, routeF].every((x) => x.ok)) {
    return sendJson(res, 400, { ok: false, error: 'All feedback fields must be strings.', code: 'INVALID_FEEDBACK' });
  }
  if (intentF.value.length > 1200 || issueF.value.length > 4000) {
    return sendJson(res, 400, { ok: false, error: 'Feedback text exceeds allowed length.', code: 'INVALID_FEEDBACK' });
  }
  if (hasBinaryOrPdfPayload(intentF.value) || hasBinaryOrPdfPayload(issueF.value)) {
    return sendJson(res, 400, { ok: false, error: 'Binary or PDF payloads are not accepted.', code: 'BINARY_REJECTED' });
  }
  const triggerCode = trigF.value.trim().toLowerCase();
  if (!ALLOWED_TRIGGERS.has(triggerCode)) return sendJson(res, 400, { ok: false, error: 'Invalid feedback trigger.', code: 'INVALID_TRIGGER' });
  const category = catF.value.trim().toLowerCase();
  if (category && !ALLOWED_CATEGORIES.has(category)) return sendJson(res, 400, { ok: false, error: 'Invalid feedback category.', code: 'INVALID_CATEGORY' });
  const errorCode = errF.value.trim().toUpperCase();
  if (errorCode && !ERROR_CODE_RE.test(errorCode)) return sendJson(res, 400, { ok: false, error: 'Invalid error code.', code: 'INVALID_ERROR_CODE' });

  const intentText = scrubText(intentF.value, 300);
  const issueText = scrubText(issueF.value, 1000);
  if (!category && issueText.length < 3) {
    return sendJson(res, 400, { ok: false, error: 'Select a category or describe what broke (3+ chars).', code: 'EMPTY_FEEDBACK' });
  }
  const id = `hw_${crypto.randomBytes(8).toString('hex')}`;
  const record = {
    id,
    routePath: normalizeRoute(routeF.value),
    triggerCode,
    category,
    intentText,
    issueText,
    errorCode,
    viewportBucket: VIEWPORT_BUCKETS.has(vpF.value.trim().toLowerCase()) ? vpF.value.trim().toLowerCase() : 'unknown',
    createdAt: new Date().toISOString(),
  };
  console.log(JSON.stringify({ event: 'hotwash_feedback', ...record }));
  return sendJson(res, 201, { ok: true, id });
}
