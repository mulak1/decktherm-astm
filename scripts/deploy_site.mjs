#!/usr/bin/env node
/**
 * DeckTherm ASTM — Production Vercel REST Deploy + GoDaddy DNS/TLS Automation
 * Zero external dependencies (Node 22 ESM). Reads ../../.env.autonomous at runtime.
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const APP_ROOT = path.resolve(__dirname, '..');
const WORKSPACE_ENV = path.resolve(APP_ROOT, '../.env.autonomous');
const WEB_DIR = path.join(APP_ROOT, 'web');
const API_DIR = path.join(APP_ROOT, 'api');
const VERCEL_JSON_PATH = path.join(APP_ROOT, 'vercel.json');

function parseArgs(argv) {
  const opts = {
    domain: '',
    project: 'decktherm-astm',
    dryRun: false,
    skipDns: false,
    timeoutSec: 300,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--domain' && argv[i + 1]) opts.domain = argv[++i].trim().toLowerCase();
    else if (arg === '--project' && argv[i + 1]) opts.project = argv[++i].trim();
    else if (arg === '--dry-run') opts.dryRun = true;
    else if (arg === '--skip-dns') opts.skipDns = true;
    else if (arg === '--timeout-sec' && argv[i + 1]) opts.timeoutSec = Number(argv[++i]) || 300;
    else if (arg === '--help' || arg === '-h') {
      console.log('Usage: node scripts/deploy_site.mjs --domain <domain> [--project decktherm-astm] [--dry-run] [--skip-dns] [--timeout-sec 300]');
      process.exit(0);
    }
  }
  if (!opts.domain) throw new Error('--domain is required (e.g. --domain decktherm.io)');
  return opts;
}

function loadEnv() {
  const env = {};
  if (fs.existsSync(WORKSPACE_ENV)) {
    const raw = fs.readFileSync(WORKSPACE_ENV, 'utf8');
    for (const line of raw.split(/\r?\n/)) {
      const m = line.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$/);
      if (!m) continue;
      let val = m[2].trim();
      if ((val.startsWith('"') && val.endsWith('"')) || (val.startsWith("'") && val.endsWith("'"))) {
        val = val.slice(1, -1);
      }
      env[m[1]] = val;
    }
  }
  return {
    VERCEL_TOKEN: process.env.VERCEL_TOKEN || env.VERCEL_TOKEN || '',
    GODADDY_API_KEY: process.env.GODADDY_API_KEY || env.GODADDY_API_KEY || '',
    GODADDY_API_SECRET: process.env.GODADDY_API_SECRET || env.GODADDY_API_SECRET || '',
  };
}

function collectFiles(rootMode = 'nested') {
  const entries = [];
  function walk(dir, prefix) {
    for (const dirent of fs.readdirSync(dir, { withFileTypes: true })) {
      if (dirent.name === '.DS_Store' || dirent.name.startsWith('._')) continue;
      const full = path.join(dir, dirent.name);
      const rel = prefix ? `${prefix}/${dirent.name}` : dirent.name;
      if (dirent.isDirectory()) walk(full, rel);
      else if (dirent.isFile()) {
        const data = fs.readFileSync(full);
        entries.push({
          file: rel,
          data,
          sha: crypto.createHash('sha1').update(data).digest('hex'),
          size: data.byteLength,
        });
      }
    }
  }
  if (!fs.existsSync(WEB_DIR)) throw new Error(`Missing web directory: ${WEB_DIR}`);
  if (rootMode === 'nested') {
    const vj = fs.readFileSync(VERCEL_JSON_PATH);
    entries.push({
      file: 'vercel.json',
      data: vj,
      sha: crypto.createHash('sha1').update(vj).digest('hex'),
      size: vj.byteLength,
    });
    walk(WEB_DIR, 'web');
  } else {
    const vjObj = JSON.parse(fs.readFileSync(VERCEL_JSON_PATH, 'utf8'));
    delete vjObj.outputDirectory;
    const vj = Buffer.from(JSON.stringify(vjObj, null, 2));
    entries.push({
      file: 'vercel.json',
      data: vj,
      sha: crypto.createHash('sha1').update(vj).digest('hex'),
      size: vj.byteLength,
    });
    walk(WEB_DIR, '');
  }
  if (fs.existsSync(API_DIR)) {
    walk(API_DIR, 'api');
  }
  return entries;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function vercelReq(token, teamId, endpoint, init = {}) {
  const sep = endpoint.includes('?') ? '&' : '?';
  const url = `https://api.vercel.com${endpoint}${teamId ? `${sep}teamId=${encodeURIComponent(teamId)}` : ''}`;
  const headers = {
    Authorization: `Bearer ${token}`,
    ...(init.body && typeof init.body === 'string' ? { 'Content-Type': 'application/json' } : {}),
    ...init.headers,
  };
  const res = await fetch(url, { ...init, headers });
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = { raw: text };
  }
  return { ok: res.ok, status: res.status, json };
}

async function godaddyReq(creds, endpoint, init = {}) {
  const url = `https://api.godaddy.com${endpoint}`;
  const headers = {
    Authorization: `sso-key ${creds.GODADDY_API_KEY}:${creds.GODADDY_API_SECRET}`,
    Accept: 'application/json',
    ...(init.body ? { 'Content-Type': 'application/json' } : {}),
    ...init.headers,
  };
  const res = await fetch(url, { ...init, headers });
  const text = await res.text();
  let json = null;
  try {
    json = text ? JSON.parse(text) : null;
  } catch {
    json = { raw: text };
  }
  return { ok: res.ok, status: res.status, json };
}

async function resolveTeamId(token) {
  const r = await vercelReq(token, '', '/v2/user');
  if (!r.ok) throw new Error(`Vercel auth failed: HTTP ${r.status}`);
  return r.json?.user?.defaultTeamId || '';
}

async function ensureProject(token, teamId, project) {
  let proj;
  const getRes = await vercelReq(token, teamId, `/v9/projects/${encodeURIComponent(project)}`);
  if (getRes.status === 404) {
    const createRes = await vercelReq(token, teamId, '/v9/projects', {
      method: 'POST',
      body: JSON.stringify({ name: project, framework: null }),
    });
    if (!createRes.ok) throw new Error(`Failed creating Vercel project: HTTP ${createRes.status} ${JSON.stringify(createRes.json)}`);
    proj = createRes.json;
  } else if (!getRes.ok) {
    throw new Error(`Failed reading Vercel project: HTTP ${getRes.status}`);
  } else {
    proj = getRes.json;
  }
  if (proj?.ssoProtection) {
    await vercelReq(token, teamId, `/v9/projects/${encodeURIComponent(project)}`, {
      method: 'PATCH',
      body: JSON.stringify({ ssoProtection: null }),
    });
  }
  return proj;
}

async function deployFiles(token, teamId, project, mode) {
  const files = collectFiles(mode);
  for (const f of files) {
    const up = await vercelReq(token, teamId, '/v2/files', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/octet-stream',
        'x-vercel-digest': f.sha,
        'x-vercel-size': String(f.size),
      },
      body: f.data,
    });
    if (!up.ok && up.status !== 200 && up.status !== 204) {
      throw new Error(`File upload failed (${f.file}): HTTP ${up.status} ${JSON.stringify(up.json)}`);
    }
  }
  const projectSettings = mode === 'nested'
    ? { framework: null, buildCommand: '', outputDirectory: 'web' }
    : { framework: null, buildCommand: '', outputDirectory: null };
  const dep = await vercelReq(token, teamId, '/v13/deployments?skipAutoDetectionConfirmation=1', {
    method: 'POST',
    body: JSON.stringify({
      name: project,
      project,
      target: 'production',
      files: files.map((f) => ({ file: f.file, sha: f.sha, size: f.size })),
      projectSettings,
    }),
  });
  if (!dep.ok) throw new Error(`Deployment creation failed: HTTP ${dep.status} ${JSON.stringify(dep.json)}`);

  const depId = dep.json.id;
  for (let i = 0; i < 60; i += 1) {
    const check = await vercelReq(token, teamId, `/v13/deployments/${encodeURIComponent(depId)}`);
    if (!check.ok) throw new Error(`Deployment poll failed: HTTP ${check.status}`);
    const state = check.json.readyState;
    if (state === 'READY') return { id: depId, url: `https://${check.json.url}`, mode, fileCount: files.length };
    if (state === 'ERROR' || state === 'CANCELED') {
      throw new Error(`Deployment ${depId} ended in ${state}: ${check.json.errorMessage || ''}`);
    }
    await sleep(2000);
  }
  throw new Error(`Deployment ${depId} timed out waiting for READY`);
}

async function probeRoutes(baseUrl) {
  const cleanBase = baseUrl.replace(/\/$/, '');
  const results = {};
  for (const route of ['/', '/privacy', '/nda']) {
    const res = await fetch(`${cleanBase}${route}`, { redirect: 'manual' });
    const body = await res.text();
    results[route] = {
      status: res.status,
      hasHtml: body.toLowerCase().includes('<html'),
      nosniff: (res.headers.get('x-content-type-options') || '').toLowerCase() === 'nosniff',
    };
  }
  const slashRes = await fetch(`${cleanBase}/privacy/`, { redirect: 'follow' });
  results['/privacy/'] = { status: slashRes.status };
  const notFoundRes = await fetch(`${cleanBase}/nonexistent-route-e2e-check`, { redirect: 'manual' });
  results['/nonexistent-route-e2e-check'] = { status: notFoundRes.status };
  return results;
}

function routesHealthy(r) {
  return (
    r['/'].status === 200 &&
    r['/'].hasHtml &&
    r['/'].nosniff &&
    r['/privacy'].status === 200 &&
    r['/privacy'].hasHtml &&
    r['/nda'].status === 200 &&
    r['/nda'].hasHtml &&
    r['/privacy/'].status === 200 &&
    r['/nonexistent-route-e2e-check'].status === 404
  );
}

async function attachDomain(token, teamId, project, body) {
  const res = await vercelReq(token, teamId, `/v10/projects/${encodeURIComponent(project)}/domains`, {
    method: 'POST',
    body: JSON.stringify(body),
  });
  if (res.ok) return res.json;
  if (res.status === 409) {
    const existing = await vercelReq(token, teamId, `/v9/projects/${encodeURIComponent(project)}/domains/${encodeURIComponent(body.name)}`);
    if (existing.ok) return existing.json;
  }
  throw new Error(`Failed attaching domain ${body.name}: HTTP ${res.status} ${JSON.stringify(res.json)}`);
}

async function configureGodaddyDns(creds, domain, apexIp, cnameTarget, txtChallenges) {
  for (let i = 0; i < 18; i += 1) {
    const z = await godaddyReq(creds, `/v1/domains/${encodeURIComponent(domain)}/records`);
    if (z.ok) break;
    if (i === 17) throw new Error(`GoDaddy DNS zone not ready for ${domain}: HTTP ${z.status}`);
    await sleep(5000);
  }
  const putA = await godaddyReq(creds, `/v1/domains/${encodeURIComponent(domain)}/records/A/%40`, {
    method: 'PUT',
    body: JSON.stringify([{ type: 'A', name: '@', data: apexIp, ttl: 600 }]),
  });
  if (!putA.ok) throw new Error(`GoDaddy PUT A @ failed: HTTP ${putA.status} ${JSON.stringify(putA.json)}`);

  const putCname = await godaddyReq(creds, `/v1/domains/${encodeURIComponent(domain)}/records/CNAME/www`, {
    method: 'PUT',
    body: JSON.stringify([{ type: 'CNAME', name: 'www', data: cnameTarget.replace(/\.$/, ''), ttl: 600 }]),
  });
  if (!putCname.ok) throw new Error(`GoDaddy PUT CNAME www failed: HTTP ${putCname.status} ${JSON.stringify(putCname.json)}`);

  const appliedTxt = [];
  for (const ch of txtChallenges) {
    const suffix = `.${domain}`;
    const label = ch.domain.endsWith(suffix) ? ch.domain.slice(0, -suffix.length) : '_vercel';
    const putTxt = await godaddyReq(creds, `/v1/domains/${encodeURIComponent(domain)}/records/TXT/${encodeURIComponent(label)}`, {
      method: 'PUT',
      body: JSON.stringify([{ type: 'TXT', name: label, data: ch.value, ttl: 600 }]),
    });
    if (!putTxt.ok) throw new Error(`GoDaddy PUT TXT ${label} failed: HTTP ${putTxt.status} ${JSON.stringify(putTxt.json)}`);
    appliedTxt.push(label);
  }
  return { apexIp, cnameTarget: cnameTarget.replace(/\.$/, ''), appliedTxt };
}

async function waitForLiveHttps(token, teamId, project, domain, timeoutSec) {
  const deadline = Date.now() + timeoutSec * 1000;
  let lastState = {};
  while (Date.now() < deadline) {
    const vApex = await vercelReq(token, teamId, `/v9/projects/${encodeURIComponent(project)}/domains/${encodeURIComponent(domain)}/verify`, { method: 'POST' });
    const vWww = await vercelReq(token, teamId, `/v9/projects/${encodeURIComponent(project)}/domains/${encodeURIComponent(`www.${domain}`)}/verify`, { method: 'POST' });
    const cfg = await vercelReq(token, teamId, `/v6/domains/${encodeURIComponent(domain)}/config`);
    const apexVerified = Boolean(vApex.json?.verified);
    const wwwVerified = Boolean(vWww.json?.verified);
    const misconfigured = Boolean(cfg.json?.misconfigured);
    lastState = { apexVerified, wwwVerified, misconfigured };

    if (apexVerified && !misconfigured) {
      try {
        const apexRoutes = await probeRoutes(`https://${domain}`);
        const wwwRes = await fetch(`https://www.${domain}/`, { redirect: 'follow' });
        lastState.apexRoutes = apexRoutes;
        lastState.wwwStatus = wwwRes.status;
        if (routesHealthy(apexRoutes) && wwwRes.status === 200) {
          return lastState;
        }
      } catch (err) {
        lastState.probeError = err.message;
      }
    }
    await sleep(5000);
  }
  throw new Error(`Timed out waiting for live HTTPS on ${domain}: ${JSON.stringify(lastState)}`);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const creds = loadEnv();
  if (!creds.VERCEL_TOKEN) throw new Error('Missing VERCEL_TOKEN');
  if (!opts.skipDns && (!creds.GODADDY_API_KEY || !creds.GODADDY_API_SECRET)) {
    throw new Error('Missing GODADDY_API_KEY or GODADDY_API_SECRET');
  }

  const teamId = await resolveTeamId(creds.VERCEL_TOKEN);
  const files = collectFiles('nested');
  if (opts.dryRun) {
    const gdCheck = opts.skipDns ? { status: 'skipped' } : await godaddyReq(creds, `/v1/domains/${encodeURIComponent(opts.domain)}`);
    console.log(JSON.stringify({
      dryRun: true,
      domain: opts.domain,
      project: opts.project,
      teamIdPresent: Boolean(teamId),
      fileCount: files.length,
      godaddyDomainStatus: gdCheck.json?.status || gdCheck.status,
    }, null, 2));
    return;
  }

  await ensureProject(creds.VERCEL_TOKEN, teamId, opts.project);
  let deployment = await deployFiles(creds.VERCEL_TOKEN, teamId, opts.project, 'nested');
  let previewRoutes = await probeRoutes(deployment.url);
  if (!routesHealthy(previewRoutes)) {
    deployment = await deployFiles(creds.VERCEL_TOKEN, teamId, opts.project, 'flat');
    previewRoutes = await probeRoutes(deployment.url);
    if (!routesHealthy(previewRoutes)) {
      throw new Error(`Preview routes unhealthy on ${deployment.url}: ${JSON.stringify(previewRoutes)}`);
    }
  }

  if (opts.skipDns) {
    console.log(JSON.stringify({ ok: true, skipDns: true, project: opts.project, deployment, previewRoutes }, null, 2));
    return;
  }

  const apexDom = await attachDomain(creds.VERCEL_TOKEN, teamId, opts.project, { name: opts.domain });
  const wwwDom = await attachDomain(creds.VERCEL_TOKEN, teamId, opts.project, {
    name: `www.${opts.domain}`,
    redirect: opts.domain,
    redirectStatusCode: 308,
  });

  const cfgRes = await vercelReq(creds.VERCEL_TOKEN, teamId, `/v6/domains/${encodeURIComponent(opts.domain)}/config`);
  const recIpObj = (cfgRes.json?.recommendedIPv4 || []).find((x) => x.rank === 1) || cfgRes.json?.recommendedIPv4?.[0];
  const apexIp = recIpObj?.value?.[0] || '76.76.21.21';
  const recCnameObj = (cfgRes.json?.recommendedCNAME || []).find((x) => x.rank === 1) || cfgRes.json?.recommendedCNAME?.[0];
  const cnameTarget = recCnameObj?.value || 'cname.vercel-dns.com';

  const txtChallenges = [...(apexDom.verification || []), ...(wwwDom.verification || [])].filter((v) => v.type === 'TXT');
  const dnsApplied = await configureGodaddyDns(creds, opts.domain, apexIp, cnameTarget, txtChallenges);
  const live = await waitForLiveHttps(creds.VERCEL_TOKEN, teamId, opts.project, opts.domain, opts.timeoutSec);

  console.log(JSON.stringify({
    ok: true,
    domain: opts.domain,
    project: opts.project,
    deployment,
    dnsApplied,
    live,
  }, null, 2));
}

main().catch((err) => {
  console.error(err.message || String(err));
  process.exit(1);
});
