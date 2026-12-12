import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildAttributionRef, buildCheckoutHref, isValidStripePaymentLink, resolveClientRef } from '../../web/js/checkout.js';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = resolve(__dirname, '../..');
const SCRIPT = resolve(APP_ROOT, 'scripts/provision_stripe_links.mjs');

function runProvisioner(args = [], envOverride = {}) {
  return spawnSync(process.execPath, [SCRIPT, ...args], {
    cwd: APP_ROOT,
    encoding: 'utf8',
    env: { ...process.env, ...envOverride },
  });
}

// 1. Default dry-run prints all 3 planned tiers without mutating Stripe
const dry = runProvisioner([], { STRIPE_SECRET_KEY: '' });
assert.equal(dry.status, 0, `dry-run failed: ${dry.stderr}`);
const dryJson = JSON.parse(dry.stdout);
assert.equal(dryJson.dryRun, true);
assert.equal(dryJson.plannedTiers.length, 3);
assert.deepEqual(
  dryJson.plannedTiers.map((t) => [t.tier, t.amountUsd, t.invoiceCreationEnabled]),
  [
    ['payg_roof', 99, true],
    ['large_deck', 149, true],
    ['pack_10', 790, true],
  ],
);

// 2. --apply with sk_test_dummy MUST refuse without --allow-test
const testRefusal = runProvisioner(['--apply'], { STRIPE_SECRET_KEY: 'sk_test_dummy123456' });
assert.notEqual(testRefusal.status, 0, 'sk_test_dummy --apply must fail');
assert.match(testRefusal.stderr, /Refusing to provision with a Stripe test key/i);

// 3. --apply with unrecognized key format MUST refuse
const badKey = runProvisioner(['--apply'], { STRIPE_SECRET_KEY: 'not_a_stripe_key' });
assert.notEqual(badKey.status, 0, 'invalid key format must fail');
assert.match(badKey.stderr, /Unrecognized STRIPE_SECRET_KEY format/i);

// 4. Checkout URL validator + builder unit assertions
assert.equal(isValidStripePaymentLink('https://buy.stripe.com/livePaygRoof99'), true);
assert.equal(isValidStripePaymentLink('https://buy.stripe.com/test_sandbox123'), false);
assert.equal(isValidStripePaymentLink('javascript:alert(1)'), false);
assert.equal(isValidStripePaymentLink('https://evil.example/buy'), false);
assert.equal(
  buildCheckoutHref('https://buy.stripe.com/livePaygRoof99', { clientRef: 'compare-dronedeploy' }),
  'https://buy.stripe.com/livePaygRoof99?client_reference_id=compare-dronedeploy',
);
assert.equal(
  buildCheckoutHref('https://buy.stripe.com/livePaygRoof99', { clientRef: 'bad ref\nnewline' }),
  'https://buy.stripe.com/livePaygRoof99',
);
assert.equal(
  buildAttributionRef('?utm_source=instantly&utm_campaign=decktherm_ir_q4'),
  'src_instantly-cmp_decktherm_ir_q4',
);
assert.equal(
  buildAttributionRef('?ref=DT-008&utm_source=instantly&utm_campaign=decktherm_ir_q4'),
  'DT-008-src_instantly-cmp_decktherm_ir_q4',
);
assert.equal(buildAttributionRef('?utm_source=<script>alert(1)</script>&utm_campaign=constructor'), '');

const memStore = new Map();
const fakeWin = {
  location: { search: '?utm_source=instantly&utm_campaign=ir_wave1' },
  localStorage: {
    getItem: (k) => memStore.get(k) ?? null,
    setItem: (k, v) => memStore.set(k, String(v)),
  },
};
assert.equal(resolveClientRef(fakeWin), 'src_instantly-cmp_ir_wave1');
fakeWin.location.search = '';
assert.equal(resolveClientRef(fakeWin), 'src_instantly-cmp_ir_wave1');

// Later internal ?ref= click or second UTM must NOT overwrite stored first-touch UTM_REF_STORAGE_KEY
fakeWin.location.search = '?ref=internal_nav';
const refWithFirstTouch = resolveClientRef(fakeWin);
assert.equal(JSON.parse(memStore.get('decktherm_utm_ref_v1')).ref, 'src_instantly-cmp_ir_wave1');
assert.equal(refWithFirstTouch, 'internal_nav-src_instantly-cmp_ir_wave1');
fakeWin.location.search = '?utm_source=google&utm_campaign=second_touch';
assert.equal(resolveClientRef(fakeWin), 'src_instantly-cmp_ir_wave1');
assert.equal(JSON.parse(memStore.get('decktherm_utm_ref_v1')).ref, 'src_instantly-cmp_ir_wave1');

// Signing an mNDA directly on a UTM landing URL composes ndaRef + UTM cleanly (<= 64 chars)
memStore.set('decktherm_mnda_receipt_v1', JSON.stringify({ referenceId: 'DT-NDA-1A2B3C4D5E6F' }));
fakeWin.location.search = '?utm_source=instantly&utm_campaign=ir_wave1';
const composedNdaUtm = resolveClientRef(fakeWin);
assert.equal(composedNdaUtm, 'DT-NDA-1A2B3C4D5E6F-src_instantly-cmp_ir_wave1');
assert.ok(composedNdaUtm.length <= 64);

// Long UTM campaign + 19-char mNDA reference truncates cleanly <= 64 chars without trailing separator
const memLong = new Map([
  ['decktherm_mnda_receipt_v1', JSON.stringify({ referenceId: 'DT-NDA-ABCDEF123456' })],
]);
const winLong = {
  location: { search: '?utm_source=instantly_enterprise_outbound&utm_campaign=commercial_roof_thermography_2026_q4' },
  localStorage: { getItem: (k) => memLong.get(k) ?? null, setItem: (k, v) => memLong.set(k, String(v)) },
};
const longComposed = resolveClientRef(winLong);
assert.ok(longComposed.startsWith('DT-NDA-ABCDEF123456-src_'));
assert.ok(longComposed.length <= 64 && /^[a-zA-Z0-9_-]{1,64}$/.test(longComposed));

console.log('ALL CHECKOUT CLI & URL VALIDATOR TESTS PASSED.');
