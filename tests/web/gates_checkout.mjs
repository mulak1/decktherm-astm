import assert from 'node:assert/strict';

export async function runCheckoutGate(page, baseUrl) {
  await page.setViewportSize({ width: 1440, height: 900 });

  // 1. Live web/data/checkout.json activates direct Stripe Payment Links on all 3 paid tiers
  await page.goto(`${baseUrl}/`, { waitUntil: 'networkidle' });
  await page.waitForSelector('#cta-tier-payg_roof');
  for (const tier of ['payg_roof', 'large_deck', 'pack_10']) {
    const cta = page.locator(`#cta-tier-${tier}`);
    assert.equal(await cta.getAttribute('data-checkout-mode'), 'stripe');
    const href = (await cta.getAttribute('href')) || '';
    assert.match(href, /^https:\/\/buy\.stripe\.com\/(?!test_)[A-Za-z0-9_-]{8,64}$/);
    assert.equal(await cta.getAttribute('rel'), 'noopener noreferrer');
    assert.ok((await cta.getAttribute('aria-label') || '').includes('opens Stripe checkout in a new tab'));
  }

  // 2. Unconfigured checkout.json falls back cleanly to #intake + tier pre-select + submit button sync
  await page.route('**/data/checkout.json', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ schema_version: 1, currency: 'USD', tiers: {} }),
    });
  });
  await page.goto(`${baseUrl}/`, { waitUntil: 'networkidle' });
  assert.equal(await page.locator('#cta-tier-payg_roof').getAttribute('data-checkout-mode'), 'intake');
  assert.equal(await page.locator('#cta-tier-payg_roof').getAttribute('aria-label'), null);
  await page.click('#cta-tier-large_deck');
  assert.equal(await page.locator('#intake-tier').inputValue(), 'large_deck');
  assert.equal((await page.locator('#intake-submit-btn').innerText()).trim(), 'Submit Paid Roof Dataset');
  await page.selectOption('#intake-tier', 'free_pilot');
  assert.equal((await page.locator('#intake-submit-btn').innerText()).trim(), 'Send Free 1st-Roof Request');
  await page.unroute('**/data/checkout.json');

  // 3. Strict URL allowlist rejects test_ sandbox & non-Stripe domains + corrupted NDA localStorage fallback
  await page.route('**/data/checkout.json', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        schema_version: 1,
        currency: 'USD',
        tiers: {
          payg_roof: { name: 'Pay-As-You-Go Roof', amount_usd: 99, payment_link_url: 'https://buy.stripe.com/livePaygRoof99' },
          large_deck: { name: 'Large Commercial Deck', amount_usd: 149, payment_link_url: 'https://buy.stripe.com/test_sandboxBlocked' },
          pack_10: { name: '10-Roof Rollover Credit Pack', amount_usd: 790, payment_link_url: 'https://evil.example/phish' },
        },
      }),
    });
  });

  await page.evaluate(() => {
    localStorage.setItem('decktherm_mnda_receipt_v1', '{broken-json');
    localStorage.setItem('decktherm_compare_ref_v1', JSON.stringify({ slug: 'dronedeploy' }));
  });
  await page.goto(`${baseUrl}/?checkout=success&tier=pack_10#intake`, { waitUntil: 'networkidle' });
  assert.equal(await page.locator('#cta-tier-payg_roof').getAttribute('data-checkout-mode'), 'stripe');
  assert.equal(
    await page.locator('#cta-tier-payg_roof').getAttribute('href'),
    'https://buy.stripe.com/livePaygRoof99?client_reference_id=compare-dronedeploy',
  );
  assert.equal(await page.locator('#cta-tier-large_deck').getAttribute('data-checkout-mode'), 'intake');
  assert.equal(await page.locator('#cta-tier-pack_10').getAttribute('data-checkout-mode'), 'intake');
  await page.waitForFunction(() => (document.getElementById('checkout-return-banner')?.textContent || '').includes('10-Roof Rollover Credit Pack'));
  assert.equal(await page.locator('#intake-tier').inputValue(), 'pack_10');
  assert.equal((await page.locator('#intake-submit-btn').innerText()).trim(), 'Submit Paid Roof Dataset');

  // 4. Paid tier submission updates #intake-success-title & mailto with Tier:
  await page.fill('#intake-name', 'Morgan Reyes');
  await page.fill('#intake-firm', 'Summit IR Group');
  await page.fill('#intake-email', 'morgan@summitir.com');
  await page.check('#intake-attest');
  await page.click('#intake-submit-btn');
  await page.waitForSelector('#intake-success:not(.is-hidden)');
  assert.ok((await page.locator('#intake-success-title').innerText()).includes('10-Roof Rollover Credit Pack ($790)'));
  assert.ok(decodeURIComponent(await page.locator('#intake-mailto-link').getAttribute('href') || '').includes('Tier: 10-Roof Rollover Credit Pack ($790)'));

  // 5. ?checkout=canceled renders .pill-warn & ?tier=constructor does not leak prototype
  await page.goto(`${baseUrl}/?checkout=canceled&tier=constructor#intake`, { waitUntil: 'networkidle' });
  await page.waitForFunction(() => (document.getElementById('checkout-return-banner')?.textContent || '').includes('Checkout was canceled'));
  assert.ok((await page.locator('#checkout-return-banner').getAttribute('class') || '').includes('pill-warn'));
  await page.evaluate(() => localStorage.clear());
  await page.unroute('**/data/checkout.json');
}
