import test from 'node:test';
import assert from 'node:assert/strict';
import handler, { scrubText, normalizeRoute } from '../api/feedback.mjs';

function runMock(req) {
  return new Promise((resolve) => {
    const headers = {};
    const res = {
      statusCode: 200,
      setHeader(k, v) { headers[k.toLowerCase()] = v; },
      end(body) { resolve({ status: res.statusCode, headers, body: JSON.parse(body) }); },
    };
    Promise.resolve(handler(req, res)).catch((e) => resolve({ status: 500, body: { error: e.message } }));
  });
}

test('DeckTherm ASTM Hotwash API enforces 415/403/honeypot/201 and scrubs PII/filenames', async () => {
  assert.ok(scrubText('ortho.tif roofer@firm.com 415-555-0199').includes('[REDACTED_FILE]'));
  assert.ok(scrubText('ortho.tif roofer@firm.com 415-555-0199').includes('[REDACTED_EMAIL]'));
  assert.equal(normalizeRoute('/compare?x=1#top'), '/compare');

  assert.equal((await runMock({ method: 'POST', headers: { 'content-type': 'text/plain' }, body: {} })).status, 415);
  assert.equal((await runMock({ method: 'POST', headers: { 'content-type': 'application/json', 'sec-fetch-site': 'cross-site' }, body: { category: 'cad_dxf_or_floorplan' } })).status, 403);
  assert.equal((await runMock({ method: 'POST', headers: { 'content-type': 'application/json' }, body: { category: 'cad_dxf_or_floorplan', hp_website: 'spam' } })).status, 200);
  const ok = await runMock({ method: 'POST', headers: { 'content-type': 'application/json' }, body: { category: 'cad_dxf_or_floorplan', issueText: 'DXF alignment off' } });
  assert.equal(ok.status, 201);
  assert.equal(ok.body.ok, true);
});
