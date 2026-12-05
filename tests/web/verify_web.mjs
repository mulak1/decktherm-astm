import assert from 'node:assert/strict';
import fs from 'node:fs';
import { mkdir, readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import os from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startStaticServer } from './server.mjs';

const __dirname = dirname(fileURLToPath(import.meta.url));
const APP_ROOT = resolve(__dirname, '../..');
const WEB_DIR = resolve(__dirname, '../../web');
const SCREENSHOT_DIR =
  process.env.DECKTHERM_SCREENSHOT_DIR ||
  join(os.tmpdir(), 'decktherm-screenshots');
const require = createRequire(import.meta.url);

async function loadPlaywright() {
  const candidates = [
    ...(process.env.PLAYWRIGHT_MODULE_PATH ? [process.env.PLAYWRIGHT_MODULE_PATH] : []),
    join(APP_ROOT, 'node_modules/playwright/index.js'),
    resolve(APP_ROOT, '../node_modules/playwright/index.js'),
    resolve(APP_ROOT, '../studio/abandon-alpha/node_modules/playwright/index.js'),
    resolve(APP_ROOT, '../studio/sponsor-radar/node_modules/playwright/index.js'),
  ];
  const npxDir = join(os.homedir(), '.npm/_npx');
  if (fs.existsSync(npxDir)) {
    for (const sub of fs.readdirSync(npxDir)) {
      candidates.push(join(npxDir, sub, 'node_modules/playwright/index.js'));
    }
  }
  for (const cand of candidates) {
    if (fs.existsSync(cand)) return require(cand);
  }
  return await import('playwright');
}

const FORBIDDEN_LEAK_RE =
  /AI Search Fix Pack|Full 3-File AI Pack|\/llms\.txt|ChatGPT Citations|Perplexity Prompts|STEP 3 OF 3|Built for Founders & Marketers|#SH-|TEST ACCOUNT|SAMPLE ACCOUNT|Lorem ipsum/i;

const VIEWPORTS = [
  { name: 'mobile', width: 375, height: 667 },
  { name: 'tablet', width: 768, height: 1024 },
  { name: 'desktop', width: 1440, height: 900 },
];

async function checkLayoutAndLeaks(page, label) {
  const result = await page.evaluate(() => {
    const overflowX = document.documentElement.scrollWidth > window.innerWidth;
    const clipped = [];
    const targets = document.querySelectorAll('.pill, button, .brand-link, .site-nav a, h1, h2, h3, .tab-panel label, .tab-panel textarea, .tab-panel p');
    for (const el of targets) {
      const style = getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden' || el.offsetParent === null) continue;
      if (style.textOverflow === 'ellipsis') {
        clipped.push({ text: el.textContent.trim().slice(0, 40), reason: 'text-overflow: ellipsis' });
      }
      if (el.scrollWidth > el.clientWidth + 2) {
        clipped.push({ text: el.textContent.trim().slice(0, 40), reason: `scrollWidth ${el.scrollWidth} > clientWidth ${el.clientWidth}` });
      }
    }
    return {
      overflowX,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      clipped,
      bodyText: document.body.innerText,
    };
  });

  assert.equal(result.overflowX, false, `${label}: horizontal overflow (${result.scrollWidth} > ${result.innerWidth})`);
  assert.deepEqual(result.clipped, [], `${label}: clipped/ellipsis elements detected`);
  assert.equal(FORBIDDEN_LEAK_RE.test(result.bodyText), false, `${label}: template leak found`);
  return result.bodyText;
}

async function checkMobileTouchTargets(page, label) {
  const bad = await page.evaluate(() => {
    const sel = '.pin-chip, .stage-btn, .seg-btn, .tab-btn, .btn, .site-nav a, .layer-toggle, a.pill, .brand-link, .footer-links a, .checkbox-row, select, input:not([type="checkbox"])';
    const failures = [];
    for (const el of document.querySelectorAll(sel)) {
      const st = getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden' || el.offsetParent === null) continue;
      const rect = el.getBoundingClientRect();
      if (rect.height < 43.9) {
        failures.push(`${el.tagName}.${el.className}#${el.id} height=${rect.height.toFixed(1)}px (<44px)`);
      }
      if (el.scrollWidth > el.clientWidth + 2) {
        failures.push(`${el.tagName}.${el.className}#${el.id} scrollWidth=${el.scrollWidth} > clientWidth=${el.clientWidth}`);
      }
    }
    return failures;
  });
  assert.deepEqual(bad, [], `${label}: mobile touch target / overflow failures`);
}

async function checkSelectOptionFit(page, selId, label) {
  const values = await page.locator(`#${selId} option`).evaluateAll((opts) => opts.map((o) => o.value));
  for (const val of values) {
    await page.selectOption(`#${selId}`, val);
    const fit = await page.evaluate((id) => {
      const sel = document.getElementById(id);
      const cs = getComputedStyle(sel);
      const ctx = document.createElement('canvas').getContext('2d');
      ctx.font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      const avail = sel.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0) - 24;
      const text = sel.options[sel.selectedIndex].text;
      return { text, textW: ctx.measureText(text).width, avail };
    }, selId);
    assert.ok(fit.textW <= fit.avail, `${label} #${selId} option "${fit.text}" (${fit.textW.toFixed(1)}px) clipped in ${fit.avail.toFixed(1)}px`);
  }
}

async function checkSvgLabelCollisions(page, label) {
  const overlaps = await page.evaluate(() => {
    const labels = [...document.querySelectorAll('#roof-floorplan-svg [data-label-box]')].map((node) => ({
      id: node.getAttribute('data-label-box'),
      rect: node.getBoundingClientRect(),
    }));
    const pins = [...document.querySelectorAll('#roof-floorplan-svg [data-pin-marker]')].map((node) => ({
      id: `marker-${node.getAttribute('data-pin-marker')}`,
      rect: node.getBoundingClientRect(),
    }));
    const tol = 1.0;
    const hits = [];
    const intersects = (a, b) =>
      a.width > 0 && b.width > 0 &&
      a.left + tol < b.right && b.left + tol < a.right &&
      a.top + tol < b.bottom && b.top + tol < a.bottom;

    for (let i = 0; i < labels.length; i += 1) {
      for (let j = i + 1; j < labels.length; j += 1) {
        if (intersects(labels[i].rect, labels[j].rect)) {
          hits.push(`${labels[i].id} <-> ${labels[j].id}`);
        }
      }
      for (const pin of pins) {
        if (intersects(labels[i].rect, pin.rect)) {
          hits.push(`${labels[i].id} <-> ${pin.id}`);
        }
      }
    }
    return { labelCount: labels.length, hits };
  });
  assert.ok(overlaps.labelCount >= 10, `${label}: expected >= 10 SVG label boxes, got ${overlaps.labelCount}`);
  assert.deepEqual(overlaps.hits, [], `${label}: SVG label collisions detected`);
}

async function run() {
  await mkdir(SCREENSHOT_DIR, { recursive: true });
  const { chromium } = await loadPlaywright();
  const srv = await startStaticServer({ rootDir: WEB_DIR });
  const browser = await chromium.launch({ headless: true });

  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];

  try {
    const context = await browser.newContext({ acceptDownloads: true });
    const page = await context.newPage();

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(err.message));
    page.on('response', (resp) => {
      const url = resp.url();
      if (url.includes('/nonexistent-404-check')) return;
      if (resp.status() >= 400) failedRequests.push(`${resp.status()} ${url}`);
    });

    // Gate 1-4: Multi-viewport layout, headers, zero leaks, logical step order
    for (const vp of VIEWPORTS) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      const resp = await page.goto(`${srv.baseUrl}/`, { waitUntil: 'networkidle' });
      assert.equal(resp.status(), 200);
      assert.equal(resp.headers()['x-content-type-options'], 'nosniff');
      await page.waitForSelector('#roof-floorplan-svg polygon');

      const homeText = await checkLayoutAndLeaks(page, `home-${vp.name}`);
      const s1 = homeText.indexOf('Step 1:');
      const s2 = homeText.indexOf('Step 2:');
      const s3 = homeText.indexOf('Step 3:');
      assert.ok(s1 >= 0 && s2 > s1 && s3 > s2, `Step order invalid on ${vp.name}`);

      await checkSvgLabelCollisions(page, `home-${vp.name}`);
      if (vp.name === 'mobile') await checkMobileTouchTargets(page, 'home-mobile-stage1');
      await page.screenshot({ path: join(SCREENSHOT_DIR, `${vp.name}-home.png`), fullPage: true });
    }

    // Gate 6: Stage-1 strict ASTM C1153 compliance (zero "Wet Insulation" inside #deliverable-preview)
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`${srv.baseUrl}/`, { waitUntil: 'networkidle' });
    await page.waitForSelector('#roof-floorplan-svg polygon');

    const stage1PreviewText = await page.locator('#deliverable-preview').innerText();
    assert.ok(stage1PreviewText.includes('Unverified Suspect Thermal Anomalies'), 'Stage 1 missing Unverified Suspect Thermal Anomalies');
    assert.equal(/Wet Insulation/i.test(stage1PreviewText), false, 'Stage 1 #deliverable-preview leaked "Wet Insulation"');
    assert.equal(await page.locator('#layer-wet').isDisabled(), true, 'IR_VERIFIED_WET must be disabled in Stage 1');

    // Gate 7: Stage-2, 6 pin categories, IBC threshold, DXF layers, editable DOCX & NOAA KORD
    await page.click('#btn-stage2');
    assert.equal(await page.locator('#layer-wet').isDisabled(), false, 'IR_VERIFIED_WET must enable in Stage 2');
    await checkSvgLabelCollisions(page, 'stage2-desktop');

    // Regression: zero SVG pin hit-box overlap + direct clicks on adjacent C-05/C-09/C-07 + keyboard Enter focus retention on C-02
    const pinOverlaps = await page.evaluate(() => {
      const boxes = [...document.querySelectorAll('#roof-floorplan-svg [data-pin-id]')].map((n) => ({ id: n.getAttribute('data-pin-id'), r: n.getBoundingClientRect() }));
      const hits = [];
      for (let i = 0; i < boxes.length; i += 1) for (let j = i + 1; j < boxes.length; j += 1) {
        const a = boxes[i].r, b = boxes[j].r;
        if (a.left + 1 < b.right && b.left + 1 < a.right && a.top + 1 < b.bottom && b.top + 1 < a.bottom) hits.push(`${boxes[i].id}<->${boxes[j].id}`);
      }
      return hits;
    });
    assert.deepEqual(pinOverlaps, [], `Overlapping SVG pin hit targets: ${pinOverlaps.join(', ')}`);
    for (const pid of ['C-05', 'C-09', 'C-07']) {
      await page.click(`#roof-floorplan-svg [data-pin-id="${pid}"]`);
      assert.ok((await page.locator('#pin-detail-title').innerText()).includes(pid), `Direct click on ${pid} <g> failed`);
    }
    await page.focus('#roof-floorplan-svg [data-pin-id="C-02"]');
    await page.keyboard.press('Enter');
    assert.ok((await page.locator('#pin-detail-title').innerText()).includes('C-02'), 'Keyboard Enter on C-02 failed');
    assert.equal(await page.evaluate(() => document.activeElement?.getAttribute('data-pin-id')), 'C-02', 'SVG pin focus lost');
    await page.focus('.pin-chip:has-text("C-04")');
    await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(() => document.activeElement?.textContent?.trim()), 'C-04', '.pin-chip keyboard focus lost');

    // Regression: IBC threshold rounding parity, precision expansion, aria-invalid & invalid input sync
    await page.fill('#ibc-threshold-input', '14.26');
    const roundedBadge = await page.locator('#ibc-verdict-badge').innerText();
    assert.ok(roundedBadge.includes('14.27% > 14.26%'), `Expected 2-decimal parity, got: ${roundedBadge}`);
    assert.equal(roundedBadge.includes('14.3%'), false, `Contradictory 1-decimal rounding in badge: ${roundedBadge}`);
    await page.fill('#ibc-threshold-input', '14.269');
    const precBadge = await page.locator('#ibc-verdict-badge').innerText();
    assert.ok(precBadge.includes('14.268% <= 14.269%'), `Contradictory rounded inequality: ${precBadge}`);
    for (const badThreshold of ['0', '-5', '']) {
      await page.fill('#ibc-threshold-input', badThreshold);
      assert.equal(await page.locator('#ibc-threshold-input').getAttribute('aria-invalid'), 'true');
      const badBadge = await page.locator('#ibc-verdict-badge').innerText();
      assert.ok(badBadge.includes('Enter IBC threshold'), `Threshold "${badThreshold}" desynced badge: ${badBadge}`);
      assert.equal(badBadge.includes('100.0%'), false, `Stale 100.0% badge shown for "${badThreshold}"`);
    }
    await page.fill('#ibc-threshold-input', '25.0');
    assert.equal(await page.locator('#ibc-threshold-input').getAttribute('aria-invalid'), 'false');
    assert.ok((await page.locator('#ibc-verdict-badge').innerText()).includes('14.27% <= 25.00%'));

    const optionsText = await page.locator('#pin-class-select').innerText();
    for (const cat of ['Wet', 'Dry', 'False Positive: Ponding', 'False Positive: Thermal Bridge', 'False Positive: Ballast', 'False Positive: HVAC']) {
      assert.ok(optionsText.includes(cat), `Missing Stage-2 pin class: ${cat}`);
    }

    // Reclassify C-04 (1,480 sq ft) to Wet -> 9,160 + 1,480 = 10,640 sq ft (16.57%)
    await page.click('.pin-chip:has-text("C-04")');
    await page.selectOption('#pin-class-select', 'Wet');
    assert.equal(await page.locator('#metric-second-value').innerText(), '10,640 sq ft');

    // Adjust IBC threshold 25 -> 15 -> 30
    await page.fill('#ibc-threshold-input', '15');
    assert.ok((await page.locator('#ibc-verdict-badge').innerText()).includes('Exceeds') || (await page.locator('#ibc-verdict-badge').innerText()).includes('Full Replacement'));
    await page.fill('#ibc-threshold-input', '30');
    assert.ok((await page.locator('#ibc-verdict-badge').innerText()).includes('Recover Eligible'));

    // Verify ROOF_ORTHO asset MIME + clip-path + toggle + stable <image> node, plus DXF layers
    const orthoResp = await page.request.get(`${srv.baseUrl}/assets/sample-roof-ortho.jpg`);
    assert.equal(orthoResp.status(), 200);
    assert.ok((orthoResp.headers()['content-type'] || '').startsWith('image/jpeg'));
    const orthoLayer = page.locator('#roof-floorplan-svg g[data-layer="ROOF_ORTHO"]');
    assert.equal(await page.locator('#roof-floorplan-svg defs clipPath#roof-outline-clip path').count(), 1);
    assert.equal(await orthoLayer.getAttribute('clip-path'), 'url(#roof-outline-clip)');
    assert.equal(await orthoLayer.locator('image[href="/assets/sample-roof-ortho.jpg"]').count(), 1);
    await page.evaluate(() => { window.__orthoImg = document.querySelector('#roof-floorplan-svg g[data-layer="ROOF_ORTHO"] image'); });
    await page.uncheck('#layer-ortho');
    assert.equal(await orthoLayer.getAttribute('visibility'), 'hidden');
    await page.check('#layer-ortho');
    assert.equal(await orthoLayer.getAttribute('visibility'), null);
    assert.equal(await page.evaluate(() => document.querySelector('#roof-floorplan-svg g[data-layer="ROOF_ORTHO"] image') === window.__orthoImg), true, 'ROOF_ORTHO <image> torn down on re-render');
    for (const sel of ['#layer-suspect', '#layer-wet', '#layer-pins', '#layer-dry']) { await page.uncheck(sel); await page.check(sel); }

    // Edit DOCX narrative & inspect NOAA Weather and DXF tabs
    await page.fill('#docx-narrative-input', 'Edited Appendix B note for corporate Word integration.');
    assert.ok((await page.locator('#docx-narrative-rendered').innerText()).includes('Edited Appendix B note'));

    await page.click('#tab-weather');
    const weatherText = await page.locator('#panel-weather').innerText();
    assert.ok(weatherText.includes('Nearest Station Reference') && weatherText.includes('KORD'), 'NOAA KORD reference missing');
    await page.fill('#onroof-wind', '17.0');
    assert.ok((await page.locator('#check-wind').innerText()).includes('CAUTION'));
    await page.fill('#onroof-wind', '-5');
    assert.equal(await page.locator('#onroof-wind').getAttribute('aria-invalid'), 'true');
    const negWindText = await page.locator('#check-wind').innerText();
    assert.ok(!negWindText.includes('PASS') && negWindText.includes('INVALID'), `Negative wind must be INVALID: ${negWindText}`);
    await page.fill('#onroof-wind', '7.5');
    assert.equal(await page.locator('#onroof-wind').getAttribute('aria-invalid'), 'false');
    await page.click('#tab-dxf');
    assert.ok((await page.locator('#panel-dxf').innerText()).includes('IR_VERIFIED_WET'));
    await page.screenshot({ path: join(SCREENSHOT_DIR, 'desktop-stage2.png'), fullPage: true });

    // Switch back to Stage 1 and re-verify zero "Wet Insulation"
    await page.click('#btn-stage1');
    const stage1ReturnText = await page.locator('#deliverable-preview').innerText();
    assert.equal(/Wet Insulation/i.test(stage1ReturnText), false, 'Stage 1 return leaked "Wet Insulation"');

    // Gate 8: /privacy route & policy content
    const privResp = await page.goto(`${srv.baseUrl}/privacy`, { waitUntil: 'networkidle' });
    assert.equal(privResp.status(), 200);
    const privText = await checkLayoutAndLeaks(page, 'privacy-desktop');
    for (const term of ['Zero-AI-Training', '7-Day Auto-Purge', '100-250 ft', 'ITAR']) {
      assert.ok(privText.includes(term), `/privacy missing required term: ${term}`);
    }
    await page.screenshot({ path: join(SCREENSHOT_DIR, 'desktop-privacy.png'), fullPage: true });

    // Gate 9: /nda route, validation, SHA-256 execution, persistence, download, reset
    const ndaResp = await page.goto(`${srv.baseUrl}/nda`, { waitUntil: 'networkidle' });
    assert.equal(ndaResp.status(), 200);
    await checkLayoutAndLeaks(page, 'nda-desktop');

    await page.click('#nda-execute-btn');
    assert.equal(await page.locator('#nda-error').isVisible(), true);
    assert.equal(await page.locator('#nda-receipt-panel').isVisible(), false);
    await page.fill('#nda-firm', 'Midwest Envelope Diagnostics');
    await page.fill('#nda-name', 'Alex Mercer');
    await page.fill('#nda-email', 'alex@midwestenvelope.com');
    await page.check('#nda-itar-attest');
    await page.click('#nda-execute-btn');
    await page.waitForSelector('#nda-receipt-panel:not(.is-hidden)');
    const sha = (await page.locator('#nda-sha256').innerText()).trim();
    assert.match(sha, /^[a-f0-9]{64}$/);
    const refId = (await page.locator('#nda-ref-id').innerText()).trim();
    assert.match(refId, /^DT-NDA-[A-F0-9]{12}$/);
    await page.reload({ waitUntil: 'networkidle' });
    assert.equal(await page.locator('#nda-receipt-panel').isVisible(), true);
    const [download] = await Promise.all([page.waitForEvent('download'), page.click('#nda-download-txt-btn')]);
    assert.ok(download.suggestedFilename().endsWith('.txt'));
    const dlPath = await download.path();
    const dlContent = await readFile(dlPath, 'utf8');
    assert.ok(dlContent.includes('Midwest Envelope Diagnostics') && dlContent.includes(sha));
    await page.screenshot({ path: join(SCREENSHOT_DIR, 'desktop-nda.png'), fullPage: true });

    // Regression: @media print layout hides form/nav and retains agreement + receipt
    await page.emulateMedia({ media: 'print' });
    assert.equal(await page.locator('#nda-form').isVisible(), false, '@media print should hide #nda-form');
    assert.equal(await page.locator('.site-header').isVisible(), false, '@media print should hide .site-header');
    assert.equal(await page.locator('#nda-printable-doc').isVisible(), true, '@media print should show #nda-printable-doc');
    assert.equal(await page.locator('#nda-receipt-panel').isVisible(), true, '@media print should show #nda-receipt-panel');
    await page.emulateMedia({ media: 'screen' });

    // Gate 10: Intake form prefill from NDA + submission (keep NDA first, then test reset later)
    await page.goto(`${srv.baseUrl}/`, { waitUntil: 'networkidle' });
    assert.equal(await page.locator('#intake-nda-ref').inputValue(), refId);
    await page.click('#intake-submit-btn');
    assert.equal(await page.locator('#intake-error').isVisible(), true);

    await page.fill('#intake-name', 'Alex Mercer');
    await page.fill('#intake-firm', 'Midwest Envelope Diagnostics');
    await page.fill('#intake-email', 'alex@midwestenvelope.com');
    await page.fill('#intake-notes', 'Closed 2025 TPO survey GeoTIFF + Tramex CSV');
    await page.check('#intake-attest');
    await page.click('#intake-submit-btn');
    await page.waitForSelector('#intake-success:not(.is-hidden)');
    const mailHref = await page.locator('#intake-mailto-link').getAttribute('href');
    assert.ok(mailHref.startsWith('mailto:mulak1@gmail.com'));

    // Verify 1-click NDA reset
    await page.goto(`${srv.baseUrl}/nda`, { waitUntil: 'networkidle' });
    await page.click('#nda-reset-btn');
    assert.equal(await page.locator('#nda-receipt-panel').isVisible(), false);

    // Regression: Mobile 375x667 120-char unbroken string & XSS payload overflow guard
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto(`${srv.baseUrl}/`, { waitUntil: 'networkidle' });
    await page.evaluate(() => localStorage.clear());
    await page.reload({ waitUntil: 'networkidle' });
    await page.waitForSelector('#roof-floorplan-svg polygon');
    const longUnbrokenPayload = '<img src=x onerror=window.__xss=1>' + 'A'.repeat(120);
    await page.fill('#docx-narrative-input', longUnbrokenPayload);
    await page.fill('#intake-name', 'Jordan Vance');
    await page.fill('#intake-firm', longUnbrokenPayload);
    await page.fill('#intake-email', 'jordan@example.com');
    await page.check('#intake-attest');
    await page.click('#intake-submit-btn');
    await page.waitForSelector('#intake-success:not(.is-hidden)');
    const mobileOverflow = await page.evaluate(() => {
      const docxEl = document.getElementById('docx-narrative-rendered');
      const boxEl = document.getElementById('intake-success');
      const bodyEl = document.getElementById('intake-success-body');
      return {
        docScroll: document.documentElement.scrollWidth,
        innerWidth: window.innerWidth,
        docxOverflow: docxEl.scrollWidth > docxEl.clientWidth + 2,
        boxOverflow: boxEl.scrollWidth > boxEl.clientWidth + 2,
        bodyOverflow: bodyEl.scrollWidth > bodyEl.clientWidth + 2,
        bodyText: bodyEl.innerText,
        xssFired: window.__xss,
      };
    });
    assert.equal(mobileOverflow.xssFired, undefined, 'XSS payload executed on 120-char test');
    assert.ok(mobileOverflow.docScroll <= 375, `Mobile 375px overflow on unbroken string: ${mobileOverflow.docScroll}`);
    assert.equal(mobileOverflow.docxOverflow, false, '#docx-narrative-rendered overflowed 375px');
    assert.equal(mobileOverflow.boxOverflow, false, '#intake-success overflowed 375px');
    assert.equal(mobileOverflow.bodyOverflow, false, '#intake-success-body overflowed 375px');
    assert.ok(mobileOverflow.bodyText.includes(longUnbrokenPayload), 'Unbroken literal firm string missing from confirmation');
    await page.evaluate(() => localStorage.clear());

    // Regression (Challenger R2 #1 & R3): All 3 viewports (1440x900, 768x1024, 375x667) <select> options fit without clipping
    for (const vp of [{ name: 'desktop', width: 1440, height: 900 }, { name: 'tablet', width: 768, height: 1024 }, { name: 'mobile', width: 375, height: 667 }]) {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(`${srv.baseUrl}/`, { waitUntil: 'networkidle' });
      await page.waitForSelector('#intake-path');
      for (const selId of ['intake-path', 'intake-dataset-status']) {
        await checkSelectOptionFit(page, selId, vp.name);
      }
      await page.click('#btn-stage2');
      await checkSelectOptionFit(page, 'pin-class-select', vp.name);
      if (vp.name === 'mobile') await checkMobileTouchTargets(page, 'home-mobile-stage2');
      if (vp.name === 'desktop') {
        await page.selectOption('#intake-path', 'b-lite');
        await page.selectOption('#intake-dataset-status', 'anonymized');
        await page.locator('#intake-form').scrollIntoViewIfNeeded();
        await page.screenshot({ path: join(SCREENSHOT_DIR, 'desktop-intake-selects.png') });
      }
      await page.goto(`${srv.baseUrl}/nda`, { waitUntil: 'networkidle' });
      await checkSelectOptionFit(page, 'nda-dataset-scope', vp.name);
      if (vp.name === 'mobile') await checkMobileTouchTargets(page, 'nda-mobile');
    }

    // Regression (Challenger R2 #2): Mobile 375x667 #panel-weather inputs keep readable width without page overflow
    await page.setViewportSize({ width: 375, height: 667 });
    await page.goto(`${srv.baseUrl}/`, { waitUntil: 'networkidle' });
    await page.waitForSelector('#tab-weather');
    await page.click('#tab-weather');
    await page.locator('#panel-weather').scrollIntoViewIfNeeded();
    const weatherMobile = await page.evaluate(() => {
      const ids = ['onroof-wind', 'onroof-ambient', 'onroof-surface', 'onroof-note'];
      const inputs = ids.map((id) => {
        const el = document.getElementById(id);
        return { id, offsetWidth: el.offsetWidth, clientWidth: el.clientWidth, scrollWidth: el.scrollWidth };
      });
      return { docScroll: document.documentElement.scrollWidth, innerWidth: window.innerWidth, inputs };
    });
    assert.ok(weatherMobile.docScroll <= 375, `Mobile weather doc overflow: ${weatherMobile.docScroll}`);
    for (const inp of weatherMobile.inputs) {
      assert.ok(inp.offsetWidth >= 88, `Mobile #${inp.id} squished to ${inp.offsetWidth}px`);
      if (inp.id === 'onroof-wind' || inp.id === 'onroof-ambient') {
        assert.ok(inp.scrollWidth <= inp.clientWidth + 2, `Mobile #${inp.id} clipped: ${inp.scrollWidth} > ${inp.clientWidth}`);
      }
    }
    await page.screenshot({ path: join(SCREENSHOT_DIR, 'mobile-weather.png') });

    // Regression (Challenger R2 #3): Mobile 375x667 /nda receipt wraps 200-char unbroken firm without table stretch
    await page.goto(`${srv.baseUrl}/nda`, { waitUntil: 'networkidle' });
    const firm200 = '<img src=x onerror=window.__xss=1>' + 'X'.repeat(200);
    await page.fill('#nda-firm', firm200);
    await page.fill('#nda-name', 'Alex Mercer');
    await page.fill('#nda-email', 'alex@midwestenvelope.com');
    await page.check('#nda-itar-attest');
    await page.click('#nda-execute-btn');
    await page.waitForSelector('#nda-receipt-panel:not(.is-hidden)');
    const ndaMobile = await page.evaluate(() => {
      const ts = document.querySelector('#nda-receipt-panel .table-scroll');
      const stamp = document.getElementById('nda-timestamp');
      const shaEl = document.getElementById('nda-sha256');
      return {
        docScroll: document.documentElement.scrollWidth,
        tsScroll: ts.scrollWidth,
        tsClient: ts.clientWidth,
        stampRect: stamp.getBoundingClientRect().toJSON(),
        shaRect: shaEl.getBoundingClientRect().toJSON(),
        xssFired: window.__xss,
      };
    });
    assert.equal(ndaMobile.xssFired, undefined, 'XSS payload executed on /nda 200-char test');
    assert.ok(ndaMobile.docScroll <= 375, `Mobile /nda doc overflow: ${ndaMobile.docScroll}`);
    assert.ok(ndaMobile.tsScroll <= ndaMobile.tsClient + 2, `Mobile /nda receipt .table-scroll stretched: ${ndaMobile.tsScroll} > ${ndaMobile.tsClient}`);
    assert.ok(ndaMobile.stampRect.right <= 375 && ndaMobile.shaRect.right <= 375, 'Mobile /nda timestamp or SHA-256 clipped off-screen');
    await page.locator('#nda-receipt-panel').scrollIntoViewIfNeeded();
    await page.screenshot({ path: join(SCREENSHOT_DIR, 'mobile-nda-receipt-200.png') });
    await page.evaluate(() => localStorage.clear());

    assert.deepEqual(consoleErrors, [], `Console errors: ${consoleErrors.join('; ')}`);
    assert.deepEqual(pageErrors, [], `Page errors: ${pageErrors.join('; ')}`);
    assert.deepEqual(failedRequests, [], `Failed network requests: ${failedRequests.join('; ')}`);

    // Verify real HTTP 404 page status on unknown route
    const notFoundResp = await page.goto(`${srv.baseUrl}/nonexistent-404-check`);
    assert.equal(notFoundResp.status(), 404);
    assert.deepEqual(pageErrors, [], `Page errors on 404: ${pageErrors.join('; ')}`);
    console.log('ALL 10 PLAYWRIGHT GATES PASSED ACROSS MOBILE (375x667), TABLET (768x1024), AND DESKTOP (1440x900).');
  } finally {
    await browser.close();
    await srv.close();
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
