import { COMPARE_REF_STORAGE_KEY, sanitizeRef } from './astm_math.js';

const LIVE_STRIPE_LINK_RE = /^https:\/\/buy\.stripe\.com\/(?!test_)[A-Za-z0-9_-]{8,64}$/;
const NDA_STORAGE_KEY = 'decktherm_mnda_receipt_v1';
export const UTM_REF_STORAGE_KEY = 'decktherm_utm_ref_v1';
const UNSAFE_UTM_RE = /[<>'"`()\\;\x00-\x1f\x7f]/;
const FORBIDDEN_UTM_VALUES = new Set(['__proto__', 'constructor', 'prototype']);

export const TIER_LABELS = Object.freeze({
  free_pilot: 'Free 1st Past Roof Pilot ($0)',
  payg_roof: 'Pay-As-You-Go Roof ($99)',
  large_deck: 'Large Commercial Deck ($149)',
  pack_10: '10-Roof Rollover Credit Pack ($790)',
});

export function isValidStripePaymentLink(url) {
  return typeof url === 'string' && LIVE_STRIPE_LINK_RE.test(url.trim());
}

export function buildCheckoutHref(baseUrl, { clientRef = '' } = {}) {
  const trimmed = typeof baseUrl === 'string' ? baseUrl.trim() : '';
  if (!isValidStripePaymentLink(trimmed)) return '';
  const safeRef = sanitizeRef(clientRef);
  if (!safeRef) return trimmed;
  const parsed = new URL(trimmed);
  parsed.searchParams.set('client_reference_id', safeRef);
  return parsed.toString();
}

function readStorageJson(win, key) {
  try {
    return JSON.parse(win.localStorage.getItem(key) || 'null');
  } catch {
    return null;
  }
}

function sanitizeUtmToken(raw, maxLen = 28) {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed || UNSAFE_UTM_RE.test(trimmed) || FORBIDDEN_UTM_VALUES.has(trimmed)) return '';
  const cleaned = trimmed.replace(/[^a-zA-Z0-9_-]+/g, '-').replace(/^-+|-+$/g, '').slice(0, maxLen);
  return FORBIDDEN_UTM_VALUES.has(cleaned) ? '' : cleaned;
}

export function buildAttributionRef(search) {
  const params = new URLSearchParams(search || '');
  const ref = sanitizeRef(params.get('ref'));
  const src = sanitizeUtmToken(params.get('utm_source'), 24);
  const camp = sanitizeUtmToken(params.get('utm_campaign'), 28);
  if (!src && !camp) return ref;
  const parts = [];
  if (ref) parts.push(ref.slice(0, 20));
  if (src) parts.push(`src_${src}`);
  if (camp) parts.push(`cmp_${camp}`);
  return sanitizeRef(parts.join('-').slice(0, 64));
}

function composeRefs(...segments) {
  const clean = segments.filter(Boolean);
  if (clean.length === 0) return '';
  if (clean.length === 1) return sanitizeRef(clean[0].slice(0, 64));
  const joined = clean.join('-').slice(0, 64).replace(/[-_]+$/, '');
  return sanitizeRef(joined);
}

export function resolveClientRef(win) {
  let storedUtm = sanitizeRef(readStorageJson(win, UTM_REF_STORAGE_KEY)?.ref);
  let qsRef = '';
  let qsUtm = '';
  try {
    const params = new URLSearchParams(win.location.search || '');
    qsRef = sanitizeRef(params.get('ref'));
    const src = sanitizeUtmToken(params.get('utm_source'), 20);
    const camp = sanitizeUtmToken(params.get('utm_campaign'), 22);
    if (src || camp) {
      const utmParts = [];
      if (src) utmParts.push(`src_${src}`);
      if (camp) utmParts.push(`cmp_${camp}`);
      qsUtm = sanitizeRef(utmParts.join('-').slice(0, 44));
    }
  } catch {}

  if (!storedUtm && qsUtm) {
    storedUtm = qsUtm;
    try { win.localStorage.setItem(UTM_REF_STORAGE_KEY, JSON.stringify({ ref: storedUtm })); } catch {}
  }

  const activeUtm = storedUtm || qsUtm;
  const savedNda = readStorageJson(win, NDA_STORAGE_KEY);
  const ndaRef = sanitizeRef(savedNda?.referenceId);

  if (ndaRef && activeUtm) {
    return composeRefs(ndaRef.slice(0, 19), activeUtm) || ndaRef;
  }
  if (qsRef && activeUtm) {
    return composeRefs(qsRef.slice(0, 19), activeUtm) || activeUtm;
  }
  if (qsRef) return qsRef;
  if (ndaRef) return ndaRef;
  if (activeUtm) return activeUtm;

  const storedRef = readStorageJson(win, COMPARE_REF_STORAGE_KEY);
  const slugRef = sanitizeRef(storedRef?.slug);
  return slugRef ? `compare-${slugRef}` : '';
}

function syncSubmitButtonLabel(doc, tierKey) {
  const btn = doc.getElementById('intake-submit-btn');
  if (!btn) return;
  btn.textContent = tierKey && tierKey !== 'free_pilot'
    ? 'Submit Paid Roof Dataset'
    : 'Send Free 1st-Roof Request';
}

function selectIntakeTier(doc, tierKey) {
  const select = doc.getElementById('intake-tier');
  if (!select || !Object.hasOwn(TIER_LABELS, tierKey)) return;
  select.value = tierKey;
  syncSubmitButtonLabel(doc, tierKey);
}

function announceBanner(win, banner, className, message) {
  banner.className = className;
  banner.textContent = '';
  const raf = typeof win.requestAnimationFrame === 'function'
    ? win.requestAnimationFrame.bind(win)
    : (cb) => cb();
  raf(() => {
    banner.textContent = message;
  });
}

function renderReturnBanner(doc, win, tiers) {
  const banner = doc.getElementById('checkout-return-banner');
  if (!banner) return;
  const params = new URLSearchParams(win.location.search);
  const status = (params.get('checkout') || '').trim().toLowerCase();
  const tierKey = sanitizeRef(params.get('tier'));
  const hasTierCfg = Boolean(tierKey && Object.hasOwn(tiers, tierKey));
  const hasTierLabel = Boolean(tierKey && Object.hasOwn(TIER_LABELS, tierKey));

  if (status === 'success') {
    const tierName = (hasTierCfg && tiers[tierKey]?.name)
      || (hasTierLabel && TIER_LABELS[tierKey])
      || 'DeckTherm ASTM Order';
    announceBanner(
      win,
      banner,
      'alert-box pill-ok',
      `Payment received for ${tierName}. Submit your roof GeoTIFF or PDF link below for 24-hour .DXF and .DOCX delivery.`,
    );
    if (hasTierLabel) selectIntakeTier(doc, tierKey);
  } else if (status === 'canceled') {
    announceBanner(
      win,
      banner,
      'alert-box pill-warn',
      'Checkout was canceled before payment. You can retry a paid tier above or submit 1 free past roof below.',
    );
  } else {
    banner.textContent = '';
    banner.classList.add('is-hidden');
  }
}

export async function initCheckout({
  doc = document,
  win = window,
  fetchImpl = fetch,
} = {}) {
  let config = { tiers: {} };
  try {
    const res = await fetchImpl('/data/checkout.json');
    if (res.ok) config = await res.json();
  } catch {}

  const tiers = config?.tiers && typeof config.tiers === 'object' ? config.tiers : {};
  const clientRef = resolveClientRef(win);

  const tierSelect = doc.getElementById('intake-tier');
  if (tierSelect) {
    tierSelect.addEventListener('change', () => {
      syncSubmitButtonLabel(doc, tierSelect.value);
    });
    syncSubmitButtonLabel(doc, tierSelect.value);
  }

  for (const el of doc.querySelectorAll('[data-checkout-tier]')) {
    const tierKey = el.getAttribute('data-checkout-tier') || '';
    const tierCfg = Object.hasOwn(tiers, tierKey) ? tiers[tierKey] : null;
    const liveHref = buildCheckoutHref(tierCfg?.payment_link_url, { clientRef });
    const label = (el.textContent || '').trim();

    if (liveHref) {
      el.setAttribute('href', liveHref);
      el.setAttribute('target', '_blank');
      el.setAttribute('rel', 'noopener noreferrer');
      if (label) el.setAttribute('aria-label', `${label} (opens Stripe checkout in a new tab)`);
      el.setAttribute('data-checkout-mode', 'stripe');
    } else {
      el.setAttribute('href', '#intake');
      el.removeAttribute('target');
      el.removeAttribute('rel');
      el.removeAttribute('aria-label');
      el.setAttribute('data-checkout-mode', 'intake');
      el.addEventListener('click', () => {
        selectIntakeTier(doc, tierKey);
      });
    }
  }

  renderReturnBanner(doc, win, tiers);
  return { tiers, clientRef };
}
