import fs from 'node:fs';
import { createRequire } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '../..');
const require = createRequire(import.meta.url);

function resolvePlaywright() {
  const candidates = [
    ...(process.env.PLAYWRIGHT_MODULE_PATH ? [process.env.PLAYWRIGHT_MODULE_PATH] : []),
    path.join(APP_ROOT, 'node_modules/playwright/index.js'),
    path.resolve(APP_ROOT, '../node_modules/playwright/index.js'),
    path.resolve(APP_ROOT, '../studio/sponsor-radar/node_modules/playwright/index.js'),
    path.resolve(APP_ROOT, '../studio/abandon-alpha/node_modules/playwright/index.js'),
    path.resolve(APP_ROOT, '../studio/derm-logic/node_modules/playwright/index.js'),
    path.resolve(APP_ROOT, '../studio/citation-forge/node_modules/playwright/index.js'),
  ];
  const npxDir = path.join(os.homedir(), '.npm/_npx');
  if (fs.existsSync(npxDir)) {
    for (const sub of fs.readdirSync(npxDir)) {
      candidates.push(path.join(npxDir, sub, 'node_modules/playwright/index.js'));
    }
  }
  for (const cand of candidates) {
    if (fs.existsSync(cand)) return require(cand);
  }
  throw new Error('Unable to locate playwright in studio/* or ~/.npm/_npx');
}

function parseArgs(argv) {
  const out = { baseUrl: '', suite: 'all', strict: false };
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--base-url' && argv[i + 1]) out.baseUrl = argv[++i];
    else if (argv[i] === '--suite' && argv[i + 1]) out.suite = argv[++i];
    else if (argv[i] === '--strict') out.strict = true;
  }
  if (!out.baseUrl) throw new Error('--base-url is required');
  return out;
}

const LEAK_PATTERNS = [
  'AI Search Fix Pack',
  'Full 3-File AI Pack',
  '/llms.txt',
  'ChatGPT Citations',
  'Perplexity Prompts',
  'STEP 3 OF 3',
  'TEST ACCOUNT',
  '#SH-',
];

const WET_INSULATION_RE = /wet(?:\\n|\\t|[\s_-])+insulation/i;

async function auditLayout(page, viewport) {
  return page.evaluate((vp) => {
    const docOverflow = document.documentElement.scrollWidth > window.innerWidth + 2;
    const clippedBadges = [];
    for (const el of document.querySelectorAll('[class*="badge"], [class*="pill"], [data-badge], [data-counter]')) {
      const style = getComputedStyle(el);
      if (style.textOverflow === 'ellipsis' || el.scrollWidth > el.clientWidth + 2) {
        clippedBadges.push({ text: (el.textContent || '').trim(), sw: el.scrollWidth, cw: el.clientWidth });
      }
    }
    const smallTargets = [];
    const svgSmallTargets = [];
    if (vp.width <= 420) {
      const selector = 'a, button, input:not([type="checkbox"]):not([type="radio"]):not([type="range"]), select, [role="button"]';
      for (const el of document.querySelectorAll(selector)) {
        const r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) continue;
        if (el.closest('svg')) {
          if (r.height < 44 || r.width < 44) {
            svgSmallTargets.push({
              id: el.getAttribute('data-pin-id') || el.getAttribute('aria-label') || el.tagName,
              w: Math.round(r.width),
              h: Math.round(r.height),
            });
          }
        } else if (r.height < 44) {
          smallTargets.push({
            text: (el.textContent || el.getAttribute('aria-label') || el.id || el.tagName).trim().slice(0, 40),
            h: Math.round(r.height),
          });
        }
      }
    }
    const brokenImages = [];
    for (const img of document.querySelectorAll('img')) {
      if (!img.complete || img.naturalWidth <= 0) brokenImages.push(img.getAttribute('src') || 'img');
    }
    return { docOverflow, clippedBadges, smallTargets, svgSmallTargets, brokenImages };
  }, viewport);
}

async function visitAndAuditRoute(browser, baseUrl, routePath, viewport) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text());
  });
  page.on('pageerror', (err) => pageErrors.push(String(err)));
  page.on('response', (res) => {
    if (res.status() >= 400 && !res.url().includes('nonexistent-route-e2e-check')) {
      failedRequests.push({ url: res.url(), status: res.status() });
    }
  });
  const url = `${baseUrl.replace(/\/$/, '')}${routePath}`;
  const resp = await page.goto(url, { waitUntil: 'load', timeout: 30000 });
  if (routePath === '/') {
    await page.waitForSelector('#roof-floorplan-svg [data-pin-id], #preview-stage', { timeout: 15000 });
  }
  const status = resp ? resp.status() : 0;
  const bodyText = await page.evaluate(() => (document.body ? document.body.innerText : ''));
  const html = await page.content();
  const leaks = LEAK_PATTERNS.filter((p) => bodyText.includes(p) || html.includes(p));
  const layout = await auditLayout(page, viewport);
  await ctx.close();
  return { routePath, viewport, status, consoleErrors, pageErrors, failedRequests, leaks, layout, bodyText };
}

function readPreviewText() {
  for (const sel of ['#deliverable-preview', '#astm-preview', '[data-preview-stage]', '#preview-stage', 'main']) {
    const el = document.querySelector(sel);
    if (el) return el.innerText;
  }
  return document.body ? document.body.innerText : '';
}

async function testLandingPreview(browser, baseUrl) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const consoleErrors = [];
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  await page.goto(`${baseUrl.replace(/\/$/, '')}/`, { waitUntil: 'load', timeout: 30000 });
  await page.waitForSelector('#roof-floorplan-svg [data-pin-id], #preview-stage', { timeout: 15000 });

  const s1Btn = page.locator('#btn-stage1, button:has-text("Stage 1"), [role="tab"]:has-text("Stage 1")').first();
  const s2Btn = page.locator('#btn-stage2, button:has-text("Stage 2"), [role="tab"]:has-text("Stage 2")').first();
  await s1Btn.click();
  await page.waitForTimeout(80);

  // Verify IR_VERIFIED_WET is disabled/hidden in Stage 1 (do NOT click disabled #layer-wet in Stage 1)
  const stage1WetStatus = await page.evaluate(() => {
    const wetInput = document.querySelector('#layer-wet, input[data-layer="IR_VERIFIED_WET"]');
    const wetSvg = document.querySelector('svg g[data-layer="IR_VERIFIED_WET"]');
    return {
      inputExists: Boolean(wetInput),
      inputDisabled: wetInput ? Boolean(wetInput.disabled) : false,
      svgHidden: wetSvg ? wetSvg.getAttribute('visibility') === 'hidden' : true,
    };
  });

  // Check #tab-weather when present so "Nearest Station Reference" is verified inside the weather tab panel
  let weatherPanelText = '';
  const weatherTab = page.locator('#tab-weather').first();
  if (await weatherTab.count()) {
    await weatherTab.click();
    await page.waitForTimeout(50);
    weatherPanelText = await page.evaluate(() => {
      const wp = document.querySelector('#panel-weather');
      return wp ? wp.innerText : '';
    });
    const docxTab = page.locator('#tab-docx').first();
    if (await docxTab.count()) {
      await docxTab.click();
      await page.waitForTimeout(40);
    }
  }

  let stage1Text = await page.evaluate(readPreviewText);
  if (weatherPanelText && !stage1Text.includes(weatherPanelText)) {
    stage1Text = `${stage1Text}\n${weatherPanelText}`;
  }

  // Switch to Stage 2
  await s2Btn.click();
  await page.waitForTimeout(80);
  const docxTab = page.locator('#tab-docx').first();
  if (await docxTab.count()) {
    await docxTab.click();
    await page.waitForTimeout(40);
  }
  const stage2Text = await page.evaluate(readPreviewText);

  // DXF layer toggles MUST execute while Stage 2 is active so IR_VERIFIED_WET is enabled
  const dxfLayers = ['IR_SUSPECT', 'IR_VERIFIED_WET', 'CORE_CUT_PINS', 'DRY_CONTROL'];
  const layerResults = {};
  for (const lyr of dxfLayers) {
    const ctrl = page.locator(`input[data-layer="${lyr}"], button[data-layer="${lyr}"], label:has-text("${lyr}") input`).first();
    if (await ctrl.count() && !(await ctrl.isDisabled())) {
      await ctrl.click();
      await page.waitForTimeout(30);
      await ctrl.click();
      layerResults[lyr] = true;
    } else {
      layerResults[lyr] = false;
    }
  }

  // IBC 25% simulator boundary check while Stage 2 is active
  const threshInput = page.locator('#ibc-threshold-input').first();
  const wetInput = page.locator('#ibc-wet-input, input[data-ibc-wet], input[type="range"]').first();
  let ibcLowText = '';
  let ibcHighText = '';
  let ibcZeroText = '';
  let ibcFullText = '';
  let ibcUnroundedText = '';
  let multiPinWetText = '';

  const setIbcVal = async (loc, val) => {
    await loc.evaluate((el, v) => {
      el.value = String(v);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    }, val);
    await page.waitForTimeout(40);
    return page.evaluate(() => {
      for (const sel of ['#ibc-verdict-badge', '#ibc-verdict', '[data-ibc-verdict]', '#astm-preview', 'main']) {
        const el = document.querySelector(sel);
        if (el) return el.innerText;
      }
      return document.body ? document.body.innerText : '';
    });
  };

  if (await threshInput.count()) {
    // M2 sample_roof.json has verified_wet_pct = 14.2679%: threshold 25 => localized; threshold 10 => full replacement
    ibcLowText = await setIbcVal(threshInput, 25);
    ibcHighText = await setIbcVal(threshInput, 10);
    ibcZeroText = await setIbcVal(threshInput, 1);
    ibcFullText = await setIbcVal(threshInput, 100);
    ibcUnroundedText = await setIbcVal(threshInput, 14.265);
    await setIbcVal(threshInput, 25.0);
    if (await page.locator('#pin-class-select').count()) {
      await page.click('.pin-chip:has-text("C-01")');
      await page.selectOption('#pin-class-select', 'Dry');
      multiPinWetText = (await page.locator('#metric-second-value').innerText()).trim();
      await page.selectOption('#pin-class-select', 'Wet');
    }
  } else if (await wetInput.count()) {
    ibcLowText = await setIbcVal(wetInput, 24.99);
    ibcHighText = await setIbcVal(wetInput, 25.01);
    ibcZeroText = await setIbcVal(wetInput, 0);
    ibcFullText = await setIbcVal(wetInput, 100);
  }

  // Rapid toggling ending on Stage 1
  await s1Btn.click();
  await s2Btn.click();
  await s1Btn.click();
  await page.waitForTimeout(120);
  const rapidStage1Text = await page.evaluate(readPreviewText);

  await ctx.close();
  return {
    consoleErrors,
    stage1WetStatus,
    weatherPanelText,
    stage1Text,
    stage2Text,
    rapidStage1Text,
    layerResults,
    ibcLowText,
    ibcHighText,
    ibcZeroText,
    ibcFullText,
    ibcUnroundedText,
    multiPinWetText,
  };
}

async function testNdaFlows(browser, baseUrl) {
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true });
  const page = await ctx.newPage();
  let dialogsTriggered = 0;
  page.on('dialog', async (d) => { dialogsTriggered += 1; await d.dismiss(); });

  const ndaUrl = `${baseUrl.replace(/\/$/, '')}/nda`;
  await page.goto(ndaUrl, { waitUntil: 'load', timeout: 30000 });
  await page.evaluate(() => { try { localStorage.clear(); } catch {} });
  await page.reload({ waitUntil: 'load', timeout: 30000 });
  await page.waitForSelector('#nda-form', { timeout: 15000 });

  const firmInput = page.locator('#nda-firm, input[name*="firm" i], input[name*="company" i]').first();
  const signerInput = page.locator('#nda-signer, #nda-name, input[name*="signer" i], input[name*="name" i]').first();
  const emailInput = page.locator('#nda-email, input[type="email"], input[name*="email" i]').first();
  const itarBox = page.locator('#nda-itar-attest, #nda-itar, input[type="checkbox"]').first();
  const submitBtn = page.locator('#nda-execute-btn, #nda-submit, button[type="submit"], button:has-text("Execute"), button:has-text("NDA")').first();
  const receiptSels = ['#nda-receipt-panel', '#nda-receipt', '[data-nda-receipt]', 'main'];

  // 1. Blank firm blocked
  await firmInput.fill('   ');
  await signerInput.fill('Jane Doe, RRC');
  if (await emailInput.count()) await emailInput.fill('jane.doe@midwestenvelope.example.com');
  if (!(await itarBox.isChecked())) await itarBox.check();
  await submitBtn.click();
  await page.waitForTimeout(80);
  const blankBlockedText = await page.evaluate(() => document.body.innerText);

  // 2. Unchecked ITAR blocked
  await firmInput.fill('Midwest Envelope Consulting LLC');
  await itarBox.uncheck();
  await submitBtn.click();
  await page.waitForTimeout(80);
  const itarBlockedText = await page.evaluate(() => document.body.innerText);

  // 3. Valid 1-Click NDA execution + certificate download (T1-F1-05, T1-F1-06)
  await firmInput.fill('Midwest Envelope Consulting LLC');
  await signerInput.fill('Jane Doe, RRC');
  if (await emailInput.count()) await emailInput.fill('jane.doe@midwestenvelope.example.com');
  await itarBox.check();
  await submitBtn.click();
  await page.waitForTimeout(120);
  const receiptText = await page.evaluate((sels) => {
    for (const sel of sels) {
      const el = document.querySelector(sel);
      if (el) return el.innerText;
    }
    return document.body ? document.body.innerText : '';
  }, receiptSels);
  const shaMatch = receiptText.match(/\b[0-9a-fA-F]{64}\b/);

  let downloadedText = '';
  const dlBtn = page.locator('#nda-download-txt-btn, #nda-download, a:has-text("Download"), button:has-text("Download")').first();
  if (await dlBtn.count()) {
    try {
      const [download] = await Promise.all([
        page.waitForEvent('download', { timeout: 5000 }),
        dlBtn.click(),
      ]);
      const dlPath = await download.path();
      if (dlPath) downloadedText = fs.readFileSync(dlPath, 'utf-8');
    } catch {
      const href = await dlBtn.getAttribute('href');
      if (href && href.startsWith('data:')) {
        downloadedText = decodeURIComponent(href.split(',').slice(1).join(','));
      }
    }
  }

  // 4. XSS payload + rapid double-click (T2-F1-03, T2-F1-04)
  await page.goto(ndaUrl, { waitUntil: 'load', timeout: 30000 });
  await page.evaluate(() => { try { localStorage.clear(); } catch {} });
  await page.reload({ waitUntil: 'load', timeout: 30000 });
  await page.waitForSelector('#nda-form', { timeout: 15000 });
  const xssFirm = "O'Connor <img src=x onerror=alert(1)> & Co.";
  await firmInput.fill(xssFirm);
  await signerInput.fill('José Müller, RRO');
  if (await emailInput.count()) await emailInput.fill('jose.muller@oconnor.example.com');
  await itarBox.check();
  await Promise.all([submitBtn.click(), submitBtn.click()]);
  await page.waitForTimeout(150);

  const injectedImgCount = await page.locator('#nda-receipt-panel img, #nda-receipt img, img[src="x"]').count();
  const xssReceiptText = await page.evaluate((sels) => {
    for (const sel of sels) {
      const el = document.querySelector(sel);
      if (el) return el.innerText;
    }
    return document.body ? document.body.innerText : '';
  }, receiptSels);
  const xssShaMatch = xssReceiptText.match(/\b[0-9a-fA-F]{64}\b/);

  await ctx.close();
  return {
    dialogsTriggered,
    injectedImgCount,
    blankBlockedText,
    itarBlockedText,
    receiptText,
    sha256: shaMatch ? shaMatch[0] : '',
    downloadedText,
    xssReceiptText,
    xssSha256: xssShaMatch ? xssShaMatch[0] : '',
  };
}

function collectStrictViolations(matrix, preview, nda, mobile390) {
  const v = [];
  for (const r of matrix) {
    const tag = `${r.routePath}@${r.viewport.width}`;
    if (r.status !== 200) v.push(`${tag}: status ${r.status}`);
    if (r.consoleErrors.length) v.push(`${tag}: consoleErrors (${r.consoleErrors.length})`);
    if (r.pageErrors.length) v.push(`${tag}: pageErrors (${r.pageErrors.length})`);
    if (r.failedRequests.length) v.push(`${tag}: failedRequests (${r.failedRequests.length})`);
    if (r.leaks.length) v.push(`${tag}: template leaks ${r.leaks.join(',')}`);
    if (r.layout.docOverflow) v.push(`${tag}: horizontal overflow`);
    if (r.layout.clippedBadges.length) v.push(`${tag}: clippedBadges (${r.layout.clippedBadges.length})`);
    if (r.layout.smallTargets.length) v.push(`${tag}: smallTargets (${r.layout.smallTargets.length})`);
    if (r.layout.svgSmallTargets.length) v.push(`${tag}: svgSmallTargets (${r.layout.svgSmallTargets.length})`);
    if (r.layout.brokenImages.length) v.push(`${tag}: brokenImages (${r.layout.brokenImages.length})`);
  }
  if (mobile390) {
    if (mobile390.status !== 200) v.push(`/@390: status ${mobile390.status}`);
    if (mobile390.layout.docOverflow) v.push('/@390: horizontal overflow');
    if (mobile390.layout.smallTargets.length) v.push(`/@390: smallTargets (${mobile390.layout.smallTargets.length})`);
    if (mobile390.layout.svgSmallTargets.length) v.push(`/@390: svgSmallTargets (${mobile390.layout.svgSmallTargets.length})`);
  }
  if (preview.consoleErrors.length) v.push(`preview: consoleErrors (${preview.consoleErrors.length})`);
  if (!preview.stage1Text.includes('Unverified Suspect Thermal Anomalies')) v.push('preview: missing Stage-1 label');
  if (!preview.stage1Text.includes('Nearest Station Reference')) v.push('preview: missing Nearest Station Reference');
  if (WET_INSULATION_RE.test(preview.stage1Text)) v.push('preview: Stage-1 leaked Wet Insulation');
  if (WET_INSULATION_RE.test(preview.rapidStage1Text)) v.push('preview: rapid Stage-1 leaked Wet Insulation');
  for (const [k, val] of Object.entries(preview.layerResults)) {
    if (!val) v.push(`preview: DXF layer ${k} not toggleable in Stage 2`);
  }
  if (!preview.ibcLowText || preview.ibcLowText === preview.ibcHighText) v.push('preview: IBC simulator did not flip');
  if (preview.ibcUnroundedText && (!preview.ibcUnroundedText.includes('>') || preview.ibcUnroundedText.includes('Recover Eligible'))) {
    v.push(`preview: unrounded IBC check failed (${preview.ibcUnroundedText})`);
  }
  if (preview.multiPinWetText && preview.multiPinWetText !== '5,950 sq ft') {
    v.push(`preview: multi-pin S-01 proportional wet mismatch (${preview.multiPinWetText})`);
  }
  if (nda.dialogsTriggered > 0) v.push(`nda: dialogsTriggered=${nda.dialogsTriggered}`);
  if (nda.injectedImgCount > 0) v.push(`nda: injectedImgCount=${nda.injectedImgCount}`);
  if (!/^[0-9a-fA-F]{64}$/.test(nda.sha256)) v.push('nda: missing sha256 receipt');
  if (!nda.downloadedText) v.push('nda: missing downloaded certificate');
  if (!/^[0-9a-fA-F]{64}$/.test(nda.xssSha256)) v.push('nda: missing xssSha256 receipt');
  return v;
}

async function main() {
  const { baseUrl, strict } = parseArgs(process.argv.slice(2));
  const { chromium } = resolvePlaywright();
  const browser = await chromium.launch({ headless: true });
  try {
    const viewports = [
      { width: 375, height: 667 },
      { width: 768, height: 1024 },
      { width: 1440, height: 900 },
    ];
    const routes = ['/', '/privacy', '/nda'];
    const matrix = [];
    for (const r of routes) {
      for (const vp of viewports) {
        matrix.push(await visitAndAuditRoute(browser, baseUrl, r, vp));
      }
    }
    const mobile390 = await visitAndAuditRoute(browser, baseUrl, '/', { width: 390, height: 844 });
    const preview = await testLandingPreview(browser, baseUrl);
    const nda = await testNdaFlows(browser, baseUrl);
    const violations = collectStrictViolations(matrix, preview, nda, mobile390);
    const ok = strict ? violations.length === 0 : true;
    process.stdout.write(JSON.stringify({ ok, strict, violations, baseUrl, matrix, mobile390, preview, nda }));
    if (strict && violations.length > 0) process.exitCode = 1;
  } finally {
    await browser.close();
  }
}

main().catch((err) => {
  process.stderr.write(`${err.stack || err.message}\n`);
  process.exit(1);
});
