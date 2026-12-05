import assert from 'node:assert/strict';
import fs from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadPlaywright, startStaticServer } from './server.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = resolve(__dirname, '../..');
const WEB_DIR = resolve(__dirname, '../../web');

async function run() {
  const { chromium } = await loadPlaywright(APP_ROOT);
  const cfg = JSON.parse(fs.readFileSync(join(WEB_DIR, 'data', 'comparisons.json'), 'utf8'));
  const sitemap = fs.readFileSync(join(WEB_DIR, 'sitemap.xml'), 'utf8');
  const srv = await startStaticServer({ rootDir: WEB_DIR });
  const browser = await chromium.launch();
  try {
    const routes = ['/compare', ...cfg.competitors.map((c) => `/compare/${c.slug}`)];
    for (const r of routes) {
      assert.ok(sitemap.includes(`<loc>${cfg.siteUrl}${r}</loc>`), `Missing in sitemap.xml: ${r}`);
    }

    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('response', (res) => { if (res.status() >= 400) errors.push(`${res.status()} ${res.url()}`); });

    for (const route of routes) {
      const resp = await page.goto(`${srv.baseUrl}${route}`, { waitUntil: 'networkidle' });
      assert.equal(resp.status(), 200, `${route} returned ${resp.status()}`);
      const canonical = await page.locator('link[rel="canonical"]').getAttribute('href');
      assert.equal(canonical, `${cfg.siteUrl}${route}`, `Bad canonical on ${route}: ${canonical}`);
      if (route !== '/compare') {
        const ldText = await page.locator('script[type="application/ld+json"]').textContent();
        const ld = JSON.parse(ldText || '[]');
        assert.ok(Array.isArray(ld) && ld.some((x) => x['@type'] === 'FAQPage'), `Missing FAQPage JSON-LD on ${route}`);
      }
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2);
      assert.equal(overflow, false, `Desktop horizontal overflow on ${route}`);
    }

    // Verify computed CSS tokens resolved (non-transparent card background & visible border)
    await page.goto(`${srv.baseUrl}/compare`, { waitUntil: 'networkidle' });
    const cardStyle = await page.locator('.compare-card').first().evaluate((el) => {
      const cs = getComputedStyle(el);
      return { bg: cs.backgroundColor, borderW: parseFloat(cs.borderTopWidth) };
    });
    assert.notEqual(cardStyle.bg, 'rgba(0, 0, 0, 0)', 'compare-card background collapsed to transparent');
    assert.ok(cardStyle.borderW >= 1, `compare-card border missing: ${cardStyle.borderW}`);

    // Verify ungated Trojan Horse calculator interactivity, boundaries & watermarked snippet
    await page.goto(`${srv.baseUrl}/compare/dronedeploy`, { waitUntil: 'networkidle' });
    const shellStyle = await page.locator('.trojan-shell').evaluate((el) => {
      const cs = getComputedStyle(el);
      return { bg: cs.backgroundColor, borderW: parseFloat(cs.borderTopWidth) };
    });
    assert.notEqual(shellStyle.bg, 'rgba(0, 0, 0, 0)', 'trojan-shell background collapsed to transparent');
    assert.ok(shellStyle.borderW >= 1, `trojan-shell border missing: ${shellStyle.borderW}`);

    assert.ok((await page.locator('#tc-ibc-badge').innerText()).includes('Localized Recover Eligible'));
    // Precision boundary: 9160 / 64200 = 14.2679% vs 14.269%
    await page.fill('#tc-threshold', '14.269');
    assert.ok((await page.locator('#tc-ibc-badge').innerText()).includes('14.268%'));
    await page.fill('#tc-threshold', '25.0');
    await page.fill('#tc-wet-sqft', '20000');
    assert.ok((await page.locator('#tc-ibc-badge').innerText()).includes('Full Replacement Review'));
    // Invalid area must NOT fabricate (0.00%)
    await page.fill('#tc-wet-sqft', '90000');
    const invalidSnippet = await page.locator('#tc-snippet').innerText();
    assert.ok(invalidSnippet.includes('INVALID_INPUT') && !invalidSnippet.includes('(0.00%)'), `Bad invalid snippet: ${invalidSnippet}`);
    await page.fill('#tc-wet-sqft', '9160');

    // Weather boundaries aligned with weather_checks.py (15.0 PASS, 15.1 CAUTION, 3.0 F spread CAUTION, precip > 0 CAUTION)
    await page.fill('#tc-wind', '15.0');
    assert.ok((await page.locator('#tc-weather-badge').innerText()).includes('PASS'));
    await page.fill('#tc-wind', '15.1');
    assert.ok((await page.locator('#tc-weather-badge').innerText()).includes('CAUTION'));
    await page.fill('#tc-wind', '8.1');
    await page.fill('#tc-ambient', '44.0'); // 44 - 41 = 3.0 F spread (< 4.0 F WARN)
    assert.ok((await page.locator('#tc-weather-badge').innerText()).includes('CAUTION'));
    await page.fill('#tc-ambient', '65.1'); // IEEE-754 boundary: 65.1 - 61.1 == 4.0 F -> PASS
    await page.fill('#tc-dewpoint', '61.1');
    assert.ok((await page.locator('#tc-weather-badge').innerText()).includes('PASS'));
    await page.fill('#tc-ambient', '54.0');
    await page.fill('#tc-dewpoint', '41.0');
    await page.fill('#tc-precip', '0.10');
    assert.ok((await page.locator('#tc-weather-badge').innerText()).includes('CAUTION'));
    await page.fill('#tc-precip', '0.00');
    assert.ok((await page.locator('#tc-weather-badge').innerText()).includes('PASS'));

    const snippet = await page.locator('#tc-snippet').innerText();
    assert.ok(snippet.includes('Powered by DeckTherm ASTM (https://decktherm.io)'), 'Missing watermark in snippet');
    await page.click('#tc-copy-btn');
    await page.waitForFunction(() => (document.getElementById('tc-copy-status')?.textContent || '').length > 0);
    assert.ok((await page.locator('#tc-copy-status').innerText()).length > 0, 'Copy status did not update');

    // Verify FAQ <details> expands
    await page.locator('.faq-item summary').first().click();
    assert.equal(await page.locator('.faq-item').first().evaluate((el) => el.open), true);

    // Verify Tablet (768x1024) and Mobile (390x844) viewports have zero horizontal overflow
    for (const vp of [{ width: 768, height: 1024, name: 'tablet' }, { width: 390, height: 844, name: 'mobile' }]) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      for (const r of ['/compare', '/compare/dronedeploy']) {
        await page.goto(`${srv.baseUrl}${r}`, { waitUntil: 'networkidle' });
        const ov = await page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2);
        assert.equal(ov, false, `${vp.name} horizontal overflow on ${r}`);
      }
    }

    // Verify localStorage fallback attribution (visiting /compare/dronedeploy -> /#intake WITHOUT ?ref=)
    await page.goto(`${srv.baseUrl}/compare/dronedeploy`, { waitUntil: 'networkidle' });
    await page.goto(`${srv.baseUrl}/compare`, { waitUntil: 'networkidle' }); // hub must NOT overwrite dronedeploy slug
    await page.goto(`${srv.baseUrl}/#intake`, { waitUntil: 'networkidle' });
    await page.fill('#intake-name', 'Taylor Roof');
    await page.fill('#intake-firm', 'Apex IR');
    await page.fill('#intake-email', 'taylor@apexir.com');
    await page.check('#intake-attest');
    await page.click('#intake-submit-btn');
    const mailtoLs = decodeURIComponent((await page.locator('#intake-mailto-link').getAttribute('href')) || '');
    assert.ok(mailtoLs.includes('Ref: compare-dronedeploy'), `Missing localStorage ref fallback: ${mailtoLs}`);

    // Verify explicit ?ref= query override and sanitizeRef rejection fallback
    await page.goto(`${srv.baseUrl}/?ref=bad%20ref%0aInjected#intake`, { waitUntil: 'networkidle' });
    await page.fill('#intake-name', 'Taylor Roof');
    await page.fill('#intake-firm', 'Apex IR');
    await page.fill('#intake-email', 'taylor@apexir.com');
    await page.check('#intake-attest');
    await page.click('#intake-submit-btn');
    const mailtoBad = decodeURIComponent((await page.locator('#intake-mailto-link').getAttribute('href')) || '');
    assert.ok(!mailtoBad.includes('Injected') && mailtoBad.includes('Ref: compare-dronedeploy'), `Unsanitized ref leaked: ${mailtoBad}`);

    await page.goto(`${srv.baseUrl}/?ref=compare-flir-thermal-studio#intake`, { waitUntil: 'networkidle' });
    await page.fill('#intake-name', 'Taylor Roof');
    await page.fill('#intake-firm', 'Apex IR');
    await page.fill('#intake-email', 'taylor@apexir.com');
    await page.check('#intake-attest');
    await page.click('#intake-submit-btn');
    const mailtoQs = decodeURIComponent((await page.locator('#intake-mailto-link').getAttribute('href')) || '');
    assert.ok(mailtoQs.includes('Ref: compare-flir-thermal-studio'), `Missing query ref override: ${mailtoQs}`);

    assert.deepEqual(errors, [], `Console/network errors: ${errors.join('; ')}`);
    console.log(`ALL ${routes.length} COMPARE PAGES + TOKENS + BOUNDARIES + TABLET/MOBILE + LOCALSTORAGE REF PASSED.`);
  } finally {
    await browser.close();
    await srv.close();
  }
}

run().catch((err) => { console.error(err); process.exit(1); });
