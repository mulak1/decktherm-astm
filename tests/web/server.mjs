import fs from 'node:fs';
import { createServer } from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import os from 'node:os';
import { extname, join, normalize, resolve, sep } from 'node:path';

const require = createRequire(import.meta.url);

export async function loadPlaywright(appRoot) {
  const candidates = [
    ...(process.env.PLAYWRIGHT_MODULE_PATH ? [process.env.PLAYWRIGHT_MODULE_PATH] : []),
    join(appRoot, 'node_modules/playwright/index.js'),
    resolve(appRoot, '../node_modules/playwright/index.js'),
    resolve(appRoot, '../studio/abandon-alpha/node_modules/playwright/index.js'),
    resolve(appRoot, '../studio/sponsor-radar/node_modules/playwright/index.js'),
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

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.txt': 'text/plain; charset=utf-8',
  '.zip': 'application/zip',
  '.dxf': 'application/dxf',
};

const SECURITY_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self' mailto:; frame-ancestors 'none'",
};

async function fileExists(path) {
  try {
    const info = await stat(path);
    return info.isFile();
  } catch {
    return false;
  }
}

export async function startStaticServer({ rootDir, port = 0 }) {
  const absRoot = resolve(rootDir);

  const server = createServer(async (req, res) => {
    try {
      const reqUrl = new URL(req.url || '/', 'http://127.0.0.1');
      let pathname = decodeURIComponent(reqUrl.pathname);
      if (pathname === '/') {
        pathname = '/index.html';
      }

      const safeRel = normalize(pathname).replace(/^(\.\.(\/|\\|$))+/, '').replace(/^\/+/, '');
      let target = resolve(absRoot, safeRel);
      if (target !== absRoot && !target.startsWith(absRoot + sep)) {
        res.writeHead(403, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Forbidden');
        return;
      }

      let status = 200;
      if (!(await fileExists(target))) {
        if (!extname(target) && (await fileExists(`${target}.html`))) {
          target = `${target}.html`;
        } else if (!extname(target) && (await fileExists(join(target, 'index.html')))) {
          target = join(target, 'index.html');
        } else {
          status = 404;
          const notFoundPage = join(absRoot, '404.html');
          target = (await fileExists(notFoundPage)) ? notFoundPage : null;
        }
      }

      if (!target) {
        res.writeHead(404, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
        res.end('Not Found');
        return;
      }

      const content = await readFile(target);
      const mime = MIME_TYPES[extname(target).toLowerCase()] || 'application/octet-stream';
      const extraHeaders = (target.includes(`${sep}data${sep}`) || target.includes(`${sep}assets${sep}`))
        ? { 'Cache-Control': 'public, max-age=300' } : {};
      res.writeHead(status, { ...SECURITY_HEADERS, ...extraHeaders, 'Content-Type': mime });
      res.end(content);
    } catch (err) {
      res.writeHead(500, { ...SECURITY_HEADERS, 'Content-Type': 'text/plain; charset=utf-8' });
      res.end(err.message);
    }
  });

  await new Promise((resolveListen) => server.listen(port, '127.0.0.1', resolveListen));
  const address = server.address();
  return {
    server,
    baseUrl: `http://127.0.0.1:${address.port}`,
    close: () => new Promise((resolveClose) => server.close(resolveClose)),
  };
}
