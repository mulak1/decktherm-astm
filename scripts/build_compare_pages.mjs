#!/usr/bin/env node
/**
 * DeckTherm ASTM — Programmatic Competitor Comparison & Sitemap Generator
 * Reads web/data/comparisons.json and generates static HTML pages in web/compare/
 * plus updates web/sitemap.xml. Zero external dependencies (Node 22 ESM).
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '..');
const WEB_DIR = path.join(APP_ROOT, 'web');
const DATA_PATH = path.join(WEB_DIR, 'data', 'comparisons.json');
const COMPARE_DIR = path.join(WEB_DIR, 'compare');
const SITEMAP_PATH = path.join(WEB_DIR, 'sitemap.xml');

const esc = (s) =>
  String(s ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');

const safeJsonLd = (obj) => JSON.stringify(obj).replaceAll('<', '\\u003c');

function headerHtml() {
  return `  <header class="site-header">
    <div class="wrap nav-bar">
      <a class="brand-link" href="/">
        <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
          <rect x="2" y="2" width="22" height="22" rx="3" fill="#111518"></rect>
          <polygon points="6,6 20,6 20,16 16,16 16,20 6,20" fill="none" stroke="#F59E0B" stroke-width="1.8"></polygon>
          <circle cx="11" cy="12" r="2.3" fill="#2DD4BF"></circle>
        </svg>
        <span>DeckTherm ASTM</span>
      </a>
      <nav class="site-nav" aria-label="Primary navigation">
        <a href="/#deliverable-preview">Deliverable Preview</a>
        <a href="/#pricing">Pricing</a>
        <a href="/compare">Comparisons</a>
        <a href="/privacy">Privacy Policy</a>
        <a href="/nda">Mutual NDA</a>
        <a class="nav-cta" href="/#intake">Free 1st Roof</a>
      </nav>
    </div>
  </header>`;
}

function footerHtml() {
  return `  <footer class="site-footer">
    <div class="wrap footer-grid">
      <div class="field-stack">
        <strong>DeckTherm ASTM</strong>
        <p class="muted-copy">ASTM C1153 thermal roof CAD and Word deliverable studio. Thermal anomalies require physical impedance or core-cut verification prior to wet insulation designation.</p>
      </div>
      <ul class="footer-links">
        <li><a href="/">Home</a></li>
        <li><a href="/compare">Comparisons</a></li>
        <li><a href="/privacy">Zero-AI-Training Privacy</a></li>
        <li><a href="/nda">1-Click Mutual NDA</a></li>
        <li><a href="/#pricing">Pricing</a></li>
      </ul>
    </div>
  </footer>`;
}

function trojanCalcHtml(slug) {
  const refUrl = `/?ref=compare-${encodeURIComponent(slug)}#intake`;
  return `    <section class="wrap page-section" id="free-calculator">
      <div class="section-head">
        <h2>Free Ungated Tool: ASTM C1153 IBC 25% &amp; Night-Survey Weather Checker</h2>
        <p class="muted-copy">Zero login, zero API keys — calculate your IBC 25% recover-vs-replace verdict and ASTM C1153 night-survey weather pass/caution status, then copy a ready-to-paste Appendix B summary.</p>
      </div>
      <div class="trojan-shell">
        <div class="trojan-head">
          <span class="pill pill-ok">Ungated Utility — Zero Sign-Up</span>
          <a class="btn btn-primary" href="${esc(refUrl)}">Send 1 Free Past Roof →</a>
        </div>
        <div class="trojan-grid">
          <div class="field-stack"><label for="tc-total-sqft">Total Roof Area (sq ft)</label><input type="number" id="tc-total-sqft" value="64200" min="1" step="10"></div>
          <div class="field-stack"><label for="tc-wet-sqft">Verified Wet Area (sq ft)</label><input type="number" id="tc-wet-sqft" value="9160" min="0" step="10"></div>
          <div class="field-stack"><label for="tc-threshold">IBC Threshold (%)</label><input type="number" id="tc-threshold" value="25.0" min="0.01" max="100" step="0.01"></div>
          <div class="field-stack"><label for="tc-wind">On-Roof Wind (mph)</label><input type="number" id="tc-wind" value="8.1" min="0" max="60" step="0.1"></div>
          <div class="field-stack"><label for="tc-ambient">Ambient Temp (F)</label><input type="number" id="tc-ambient" value="54.0" step="0.1"></div>
          <div class="field-stack"><label for="tc-dewpoint">Dew Point (F)</label><input type="number" id="tc-dewpoint" value="41.0" step="0.1"></div>
          <div class="field-stack"><label for="tc-precip">24-Hr Prior Precip (in)</label><input type="number" id="tc-precip" value="0.00" min="0" step="0.01"></div>
        </div>
        <div class="trojan-output">
          <div class="trojan-badges">
            <span id="tc-ibc-badge" class="pill pill-ok" role="status" aria-live="polite">14.27% &lt;= 25.00% IBC Limit</span>
            <span id="tc-weather-badge" class="pill pill-ok" role="status" aria-live="polite">ASTM C1153 Weather: PASS</span>
          </div>
          <pre id="tc-snippet" class="trojan-snippet"></pre>
          <div class="trojan-foot">
            <div>
              <button type="button" class="btn btn-secondary" id="tc-copy-btn">Copy Appendix B Summary</button>
              <span id="tc-copy-status" role="status" aria-live="polite"></span>
            </div>
            <span>Powered by <a href="${esc(refUrl)}">DeckTherm ASTM — 2-Point .DXF + .DOCX in 24 hrs</a></span>
          </div>
        </div>
      </div>
    </section>`;
}

function renderComparePage(cfg, comp) {
  const canonical = `${cfg.siteUrl}/compare/${comp.slug}`;
  const refUrl = `/?ref=compare-${encodeURIComponent(comp.slug)}#intake`;
  const ld = [
    {
      '@context': 'https://schema.org',
      '@type': 'BreadcrumbList',
      itemListElement: [
        { '@type': 'ListItem', position: 1, name: 'Home', item: `${cfg.siteUrl}/` },
        { '@type': 'ListItem', position: 2, name: 'Comparisons', item: `${cfg.siteUrl}/compare` },
        { '@type': 'ListItem', position: 3, name: `vs. ${comp.name}`, item: canonical },
      ],
    },
    {
      '@context': 'https://schema.org',
      '@type': 'FAQPage',
      mainEntity: comp.faqs.map(([q, a]) => ({
        '@type': 'Question',
        name: q,
        acceptedAnswer: { '@type': 'Answer', text: a },
      })),
    },
  ];
  const rowsHtml = comp.rows
    .map(([k, dt, alt]) => `              <tr><td><strong>${esc(k)}</strong></td><td>${esc(dt)}</td><td>${esc(alt)}</td></tr>`)
    .join('\n');
  const faqsHtml = comp.faqs
    .map(([q, a]) => `        <details class="faq-item"><summary>${esc(q)}</summary><p>${esc(a)}</p></details>`)
    .join('\n');
  const otherLinks = cfg.competitors
    .filter((c) => c.slug !== comp.slug)
    .slice(0, 4)
    .map((c) => `<a class="pill" href="/compare/${esc(c.slug)}">vs. ${esc(c.name)}</a>`)
    .join(' ');

  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>${esc(comp.metaTitle)}</title>
  <meta name="description" content="${esc(comp.metaDescription)}">
  <link rel="canonical" href="${esc(canonical)}">
  <meta property="og:type" content="article">
  <meta property="og:url" content="${esc(canonical)}">
  <meta property="og:title" content="${esc(comp.metaTitle)}">
  <meta property="og:description" content="${esc(comp.metaDescription)}">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=Instrument+Sans:wght@600;700&display=swap">
  <link rel="stylesheet" href="/css/styles.css">
  <link rel="stylesheet" href="/css/compare.css">
  <script type="application/ld+json">${safeJsonLd(ld)}</script>
  <script type="module" src="/js/trojan_calc.js"></script>
</head>
<body data-compare-slug="${esc(comp.slug)}">
${headerHtml()}
  <main>
    <section class="wrap hero-section">
      <nav class="breadcrumb" aria-label="Breadcrumb">
        <a href="/">Home</a><span aria-hidden="true">/</span><a href="/compare">Comparisons</a><span aria-hidden="true">/</span><span>vs. ${esc(comp.name)}</span>
      </nav>
      <p class="hero-scope-line">${esc(comp.category)} — Commercial Flat-Roof ASTM C1153 Comparison</p>
      <h1>${esc(comp.headline)}</h1>
      <p class="hero-lead">${esc(comp.summary)}</p>
      <div class="action-row">
        <a class="btn btn-primary" href="${esc(refUrl)}">Test 1 Past Roof Free (24 Hrs)</a>
        <a class="btn btn-secondary" href="#free-calculator">Use Free IBC 25% Calculator ↓</a>
      </div>
      <div class="split-guidance">
        <div class="guidance-box"><h3>When to Keep ${esc(comp.name)}</h3><p>${esc(comp.keepWhen)}</p></div>
        <div class="guidance-box"><h3>When to Add DeckTherm ASTM</h3><p>${esc(comp.switchWhen)}</p></div>
      </div>
    </section>

    <section class="wrap page-section">
      <h2>Side-by-Side Workflow Comparison</h2>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>Capability</th><th>DeckTherm ASTM</th><th>${esc(comp.name)}</th></tr></thead>
          <tbody>
${rowsHtml}
          </tbody>
        </table>
      </div>
    </section>

${trojanCalcHtml(comp.slug)}

    <section class="wrap page-section">
      <h2>Frequently Asked Questions</h2>
      <div class="faq-list">
${faqsHtml}
      </div>
      <div class="trust-pills related-links" aria-label="Related comparisons">
        ${otherLinks}
        <a class="pill" href="/compare">All ${cfg.competitors.length} Comparisons →</a>
      </div>
    </section>
  </main>
${footerHtml()}
</body>
</html>
`;
}

function renderHubPage(cfg) {
  const canonical = `${cfg.siteUrl}/compare`;
  const cards = cfg.competitors
    .map(
      (c) => `        <article class="compare-card">
          <span class="pill">${esc(c.category)}</span>
          <h3>DeckTherm ASTM vs. ${esc(c.name)}</h3>
          <p>${esc(c.summary)}</p>
          <a class="btn btn-secondary" href="/compare/${esc(c.slug)}">Compare Workflow →</a>
        </article>`
    )
    .join('\n');
  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>DeckTherm ASTM Comparisons | Commercial Roof Thermal IR &amp; CAD Alternatives</title>
  <meta name="description" content="Compare DeckTherm ASTM against DroneDeploy Thermal, DJI Thermal Analysis Tool, FLIR Thermal Studio, PIX4Dmatic, EagleView, Raptor Maps, and manual AutoCAD tracing for ASTM C1153 roof surveys.">
  <link rel="canonical" href="${esc(canonical)}">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=Instrument+Sans:wght@600;700&display=swap">
  <link rel="stylesheet" href="/css/styles.css">
  <link rel="stylesheet" href="/css/compare.css">
  <script type="module" src="/js/trojan_calc.js"></script>
</head>
<body data-compare-slug="hub">
${headerHtml()}
  <main>
    <section class="wrap hero-section">
      <nav class="breadcrumb" aria-label="Breadcrumb"><a href="/">Home</a><span aria-hidden="true">/</span><span>Comparisons</span></nav>
      <p class="hero-scope-line">Commercial Roof Infrared Thermography &amp; ASTM C1153 Deliverable Comparisons</p>
      <h1>How DeckTherm ASTM compares to existing roof thermal and CAD workflows.</h1>
      <p class="hero-lead">Honest, technical breakdowns showing where upstream drone mapping and handheld IR tools stop — and where 2-point CAD .DXF alignment and editable ASTM C1153 Word production save 4–6 hours per roof.</p>
      <div class="compare-grid">
${cards}
      </div>
    </section>
${trojanCalcHtml('hub')}
  </main>
${footerHtml()}
</body>
</html>
`;
}

function writeSitemap(cfg) {
  const urls = [
    { loc: `${cfg.siteUrl}/`, changefreq: 'weekly', priority: '1.0' },
    { loc: `${cfg.siteUrl}/compare`, changefreq: 'weekly', priority: '0.8' },
    ...cfg.competitors.map((c) => ({
      loc: `${cfg.siteUrl}/compare/${c.slug}`,
      changefreq: 'monthly',
      priority: '0.8',
    })),
    { loc: `${cfg.siteUrl}/nda`, changefreq: 'monthly', priority: '0.7' },
    { loc: `${cfg.siteUrl}/privacy`, changefreq: 'monthly', priority: '0.6' },
  ];
  const body = urls
    .map(
      (u) => `  <url>
    <loc>${esc(u.loc)}</loc>
    <lastmod>${esc(cfg.updatedDate)}</lastmod>
    <changefreq>${u.changefreq}</changefreq>
    <priority>${u.priority}</priority>
  </url>`
    )
    .join('\n');
  fs.writeFileSync(
    SITEMAP_PATH,
    `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${body}\n</urlset>\n`,
    'utf8'
  );
  return urls.length;
}

const cfg = JSON.parse(fs.readFileSync(DATA_PATH, 'utf8'));
const seenSlugs = new Set();
const expectedFiles = new Set(['index.html']);
for (const comp of cfg.competitors) {
  const slug = String(comp.slug || '');
  if (!/^[a-z0-9-]+$/.test(slug) || slug === 'index' || seenSlugs.has(slug)) {
    throw new Error(`Invalid or duplicate competitor slug: ${JSON.stringify(slug)}`);
  }
  seenSlugs.add(slug);
  expectedFiles.add(`${slug}.html`);
}
fs.mkdirSync(COMPARE_DIR, { recursive: true });
for (const existing of fs.readdirSync(COMPARE_DIR)) {
  if (existing.endsWith('.html') && !expectedFiles.has(existing)) {
    fs.unlinkSync(path.join(COMPARE_DIR, existing));
  }
}
fs.writeFileSync(path.join(COMPARE_DIR, 'index.html'), renderHubPage(cfg), 'utf8');
for (const comp of cfg.competitors) {
  fs.writeFileSync(path.join(COMPARE_DIR, `${comp.slug}.html`), renderComparePage(cfg, comp), 'utf8');
}
const sitemapCount = writeSitemap(cfg);
console.log(JSON.stringify({ ok: true, comparePages: cfg.competitors.length, sitemapUrls: sitemapCount }));
