import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildCheckoutHref, isValidStripePaymentLink } from '../../web/js/checkout.js';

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

console.log('ALL CHECKOUT CLI & URL VALIDATOR TESTS PASSED.');
