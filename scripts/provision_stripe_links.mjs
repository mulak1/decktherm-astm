#!/usr/bin/env node
/**
 * DeckTherm ASTM — Live Stripe Product, Price & Payment Link Provisioner
 * Zero external dependencies (Node 22 ESM).
 * Defaults to --dry-run (zero Stripe mutations). Pass --apply ONLY after user approval.
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '..');
const WORKSPACE_ENV = path.resolve(APP_ROOT, '../.env.autonomous');
const CHECKOUT_JSON = path.join(APP_ROOT, 'web/data/checkout.json');
const LIVE_STRIPE_LINK_RE = /^https:\/\/buy\.stripe\.com\/(?!test_)[A-Za-z0-9_-]{8,64}$/;

const TIER_SPECS = [
  {
    key: 'payg_roof',
    productName: 'DeckTherm ASTM — Pay-As-You-Go Roof (<= 100k sq ft)',
    description: '2-point aligned .DXF, editable ASTM C1153 .DOCX Appendix B, NOAA ASOS weather log, and branded PDF in 24 hours.',
    unitAmountCents: 9900,
  },
  {
    key: 'large_deck',
    productName: 'DeckTherm ASTM — Large Commercial Deck (> 100k sq ft)',
    description: 'Multi-section commercial roof deck (>100,000 sq ft) with multiple base-plan CAD sheets and expanded core-cut resolution tables.',
    unitAmountCents: 14900,
  },
  {
    key: 'pack_10',
    productName: 'DeckTherm ASTM — 10-Roof Rollover Credit Pack',
    description: '10 prepaid commercial roof survey credits ($79/roof equivalent) with 12-month rollover.',
    unitAmountCents: 79000,
  },
];

function parseArgs(argv) {
  return {
    apply: argv.includes('--apply'),
    allowTest: argv.includes('--allow-test'),
    force: argv.includes('--force'),
    help: argv.includes('--help') || argv.includes('-h'),
  };
}

function loadStripeKey() {
  if (process.env.STRIPE_SECRET_KEY) return process.env.STRIPE_SECRET_KEY.trim();
  if (fs.existsSync(WORKSPACE_ENV)) {
    const raw = fs.readFileSync(WORKSPACE_ENV, 'utf8');
    for (const line of raw.split(/\r?\n/)) {
      const m = line.match(/^\s*STRIPE_SECRET_KEY\s*=\s*(.*)\s*$/);
      if (!m) continue;
      return m[1].trim().replace(/^["']|["']$/g, '');
    }
  }
  return '';
}

function classifyStripeKey(key) {
  if (/^(sk|rk)_live_[A-Za-z0-9_]+$/.test(key)) return 'live';
  if (/^(sk|rk)_test_[A-Za-z0-9_]+$/.test(key)) return 'test';
  return 'invalid';
}

async function stripePost(key, endpoint, params, idempotencyKey) {
  const body = new URLSearchParams(params);
  const res = await fetch(`https://api.stripe.com/v1/${endpoint}`, {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${key}`,
      'Content-Type': 'application/x-www-form-urlencoded',
      'Idempotency-Key': idempotencyKey,
    },
    body,
    signal: AbortSignal.timeout(15_000),
  });
  const raw = await res.text();
  let json = null;
  try {
    json = raw ? JSON.parse(raw) : null;
  } catch {
    json = null;
  }
  if (!res.ok) {
    const detail = json?.error?.message || raw.slice(0, 160).replace(/\s+/g, ' ').trim() || 'unknown error';
    throw new Error(`Stripe POST /v1/${endpoint} failed (HTTP ${res.status}): ${detail}`);
  }
  if (!json || typeof json !== 'object') {
    throw new Error(`Stripe POST /v1/${endpoint} returned non-JSON response (HTTP ${res.status})`);
  }
  return json;
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    console.log('Usage: node scripts/provision_stripe_links.mjs [--apply] [--force] [--allow-test]');
    console.log('Default is --dry-run (prints planned products/prices/payment links without calling Stripe).');
    return;
  }

  const checkoutCfg = JSON.parse(fs.readFileSync(CHECKOUT_JSON, 'utf8'));
  const plan = TIER_SPECS.map((spec) => {
    const existingUrl = String(checkoutCfg?.tiers?.[spec.key]?.payment_link_url || '').trim();
    return {
      tier: spec.key,
      productName: spec.productName,
      amountUsd: spec.unitAmountCents / 100,
      currency: 'usd',
      invoiceCreationEnabled: true,
      afterCompletionUrl: checkoutCfg.success_url_template.replace('{tier}', spec.key),
      alreadyConfigured: LIVE_STRIPE_LINK_RE.test(existingUrl),
    };
  });

  if (!opts.apply) {
    console.log(JSON.stringify({ dryRun: true, checkoutConfigPath: CHECKOUT_JSON, plannedTiers: plan }, null, 2));
    return;
  }

  const key = loadStripeKey();
  if (!key) throw new Error(`Missing STRIPE_SECRET_KEY in environment or ${WORKSPACE_ENV}`);
  const keyKind = classifyStripeKey(key);
  if (keyKind === 'invalid') {
    throw new Error('Unrecognized STRIPE_SECRET_KEY format (expected sk_live_/rk_live_, or sk_test_/rk_test_ with --allow-test)');
  }
  const isTestKey = keyKind === 'test';
  if (isTestKey && !opts.allowTest) {
    throw new Error('Refusing to provision with a Stripe test key without --allow-test');
  }

  const results = {};
  for (const spec of TIER_SPECS) {
    const existingUrl = String(checkoutCfg?.tiers?.[spec.key]?.payment_link_url || '').trim();
    if (!opts.force && !isTestKey && LIVE_STRIPE_LINK_RE.test(existingUrl)) {
      results[spec.key] = { skipped: true, url: existingUrl };
      continue;
    }

    const product = await stripePost(key, 'products', {
      name: spec.productName,
      description: spec.description,
      'metadata[project]': 'decktherm-astm',
      'metadata[tier]': spec.key,
    }, `decktherm-astm-${spec.key}-product-v1`);

    const price = await stripePost(key, 'prices', {
      product: product.id,
      unit_amount: String(spec.unitAmountCents),
      currency: 'usd',
      'metadata[project]': 'decktherm-astm',
      'metadata[tier]': spec.key,
    }, `decktherm-astm-${spec.key}-price-v1`);

    const link = await stripePost(key, 'payment_links', {
      'line_items[0][price]': price.id,
      'line_items[0][quantity]': '1',
      'invoice_creation[enabled]': 'true',
      'after_completion[type]': 'redirect',
      'after_completion[redirect][url]': checkoutCfg.success_url_template.replace('{tier}', spec.key),
      'custom_fields[0][key]': 'project_code',
      'custom_fields[0][label][type]': 'custom',
      'custom_fields[0][label][custom]': 'Building / Project Code (for pass-through invoice)',
      'custom_fields[0][type]': 'text',
      'custom_fields[0][optional]': 'true',
      'metadata[project]': 'decktherm-astm',
      'metadata[tier]': spec.key,
    }, `decktherm-astm-${spec.key}-payment-link-v1`);

    results[spec.key] = { productId: product.id, priceId: price.id, paymentLinkId: link.id, url: link.url };
    if (!isTestKey) {
      checkoutCfg.tiers[spec.key].payment_link_url = link.url;
      fs.writeFileSync(CHECKOUT_JSON, `${JSON.stringify(checkoutCfg, null, 2)}\n`, 'utf8');
    }
  }

  console.log(JSON.stringify({
    ok: true,
    mode: isTestKey ? 'test_no_config_write' : 'live_config_updated',
    updatedConfig: isTestKey ? null : CHECKOUT_JSON,
    created: results,
  }, null, 2));
}

main().catch((err) => {
  console.error(err.message || String(err));
  process.exit(1);
});
