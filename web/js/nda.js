const NDA_STORAGE_KEY = 'decktherm_mnda_receipt_v1';

const SHA256_K = [
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

function rotr(val, bits) {
  return (val >>> bits) | (val << (32 - bits));
}

function sha256SyncHex(text) {
  const bytes = new TextEncoder().encode(text);
  const bitLen = bytes.length * 8;
  const paddedLen = Math.ceil((bytes.length + 9) / 64) * 64;
  const buf = new Uint8Array(paddedLen);
  buf.set(bytes);
  buf[bytes.length] = 0x80;
  const view = new DataView(buf.buffer);
  view.setUint32(paddedLen - 8, Math.floor(bitLen / 0x100000000), false);
  view.setUint32(paddedLen - 4, bitLen >>> 0, false);

  let h0 = 0x6a09e667;
  let h1 = 0xbb67ae85;
  let h2 = 0x3c6ef372;
  let h3 = 0xa54ff53a;
  let h4 = 0x510e527f;
  let h5 = 0x9b05688c;
  let h6 = 0x1f83d9ab;
  let h7 = 0x5be0cd19;
  const w = new Uint32Array(64);

  for (let offset = 0; offset < paddedLen; offset += 64) {
    for (let i = 0; i < 16; i += 1) {
      w[i] = view.getUint32(offset + i * 4, false);
    }
    for (let i = 16; i < 64; i += 1) {
      const s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >>> 3);
      const s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let a = h0;
    let b = h1;
    let c = h2;
    let d = h3;
    let e = h4;
    let f = h5;
    let g = h6;
    let h = h7;

    for (let i = 0; i < 64; i += 1) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g;
      g = f;
      f = e;
      e = (d + temp1) >>> 0;
      d = c;
      c = b;
      b = a;
      a = (temp1 + temp2) >>> 0;
    }

    h0 = (h0 + a) >>> 0;
    h1 = (h1 + b) >>> 0;
    h2 = (h2 + c) >>> 0;
    h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0;
    h5 = (h5 + f) >>> 0;
    h6 = (h6 + g) >>> 0;
    h7 = (h7 + h) >>> 0;
  }

  return [h0, h1, h2, h3, h4, h5, h6, h7].map((x) => x.toString(16).padStart(8, '0')).join('');
}

async function sha256Hex(text) {
  if (globalThis.crypto?.subtle?.digest) {
    const digest = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
    return Array.from(new Uint8Array(digest), (b) => (b < 16 ? '0' : '') + b.toString(16)).join('');
  }
  return sha256SyncHex(text);
}

function buildCanonicalPayload(data) {
  return [
    'DECKTHERM-MNDA-V1',
    `firm=${data.firmName.trim().toLowerCase()}`,
    `contact=${data.contactName.trim().toLowerCase()}`,
    `email=${data.contactEmail.trim().toLowerCase()}`,
    `scope=${data.datasetScope}`,
    'itar_excluded=true',
    'zero_ai_training=true',
    'auto_purge_days=7',
    `executed_at=${data.executedAtIso}`,
  ].join('\n');
}

function buildMutualNdaText(receipt) {
  return [
    'DECKTHERM ASTM - STANDARD MUTUAL NON-DISCLOSURE AGREEMENT',
    '==========================================================',
    `Reference ID:     ${receipt.referenceId}`,
    `Executed (UTC):   ${receipt.executedAtIso}`,
    `Disclosing Firm:  ${receipt.firmName}`,
    `Authorized Sign:  ${receipt.contactName} (${receipt.contactEmail})`,
    `Dataset Scope:    ${receipt.datasetScopeLabel}`,
    `SHA-256 Digest:   ${receipt.sha256}`,
    '',
    '1. Purpose & Scope: Covers commercial/industrial flat-roof thermal imagery',
    '   (100-250 ft AGL), roof PDF base plans, .DXF CAD files, Tramex CSV logs,',
    '   and core-cut records shared for ASTM C1153 deliverable generation.',
    '2. Zero-AI-Training Covenant: Service Provider will never use Client Firm',
    '   imagery, geometries, or field logs to train or fine-tune AI/ML models.',
    '3. 7-Day Auto-Purge: All source datasets and intermediate files are purged',
    '   within seven (7) calendar days of delivery or immediately on request.',
    '4. Non-PII & ITAR Exclusion: Client Firm warrants submitted datasets contain',
    '   zero consumer PII and exclude ITAR, EAR, or defense facility imagery.',
    '5. Term: Mutual confidentiality obligations remain in force for 2 years.',
    '',
    `Verified Client-Side SHA-256 Receipt: ${receipt.referenceId}`,
  ].join('\n');
}

function renderReceipt(receipt) {
  const panel = document.getElementById('nda-receipt-panel');
  document.getElementById('nda-ref-id').textContent = receipt.referenceId;
  document.getElementById('nda-timestamp').textContent = receipt.executedAtIso;
  document.getElementById('nda-party-summary').textContent =
    `${receipt.firmName} | ${receipt.contactName} (${receipt.contactEmail}) | ${receipt.datasetScopeLabel} | Non-ITAR Attested`;
  document.getElementById('nda-sha256').textContent = receipt.sha256;
  panel.classList.remove('is-hidden');
  panel.dataset.activeReceipt = JSON.stringify(receipt);
}

function initNdaPage() {
  const form = document.getElementById('nda-form');
  const errBox = document.getElementById('nda-error');
  const panel = document.getElementById('nda-receipt-panel');
  const scopeSelect = document.getElementById('nda-dataset-scope');

  try {
    const saved = JSON.parse(localStorage.getItem(NDA_STORAGE_KEY) || 'null');
    if (saved?.sha256 && saved?.referenceId) {
      renderReceipt(saved);
    }
  } catch {}

  form.addEventListener('submit', async (evt) => {
    evt.preventDefault();
    errBox.classList.add('is-hidden');

    const firmName = document.getElementById('nda-firm').value.trim();
    const contactName = document.getElementById('nda-name').value.trim();
    const contactEmail = document.getElementById('nda-email').value.trim();
    const datasetScope = scopeSelect.value;
    const datasetScopeLabel = scopeSelect.options[scopeSelect.selectedIndex].text;
    const attested = document.getElementById('nda-itar-attest').checked;

    if (firmName.length < 2 || contactName.length < 2 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(contactEmail) || !attested) {
      errBox.textContent = 'Enter firm name, signatory name, valid work email, and check the non-ITAR commercial attestation.';
      errBox.classList.remove('is-hidden');
      return;
    }

    const executedAtIso = new Date().toISOString();
    const payload = buildCanonicalPayload({ firmName, contactName, contactEmail, datasetScope, executedAtIso });
    const sha256 = await sha256Hex(payload);
    const referenceId = `DT-NDA-${sha256.slice(0, 12).toUpperCase()}`;
    const receipt = {
      referenceId,
      sha256,
      executedAtIso,
      firmName,
      contactName,
      contactEmail,
      datasetScope,
      datasetScopeLabel,
    };

    try {
      localStorage.setItem(NDA_STORAGE_KEY, JSON.stringify(receipt));
    } catch {}
    renderReceipt(receipt);
  });

  document.getElementById('nda-download-txt-btn').addEventListener('click', () => {
    const raw = panel.dataset.activeReceipt;
    if (!raw) return;
    const receipt = JSON.parse(raw);
    const txt = buildMutualNdaText(receipt);
    const slug = receipt.firmName.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'firm';
    const blob = new Blob([txt], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `decktherm-mutual-nda-${slug}.txt`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });

  document.getElementById('nda-print-btn').addEventListener('click', () => {
    window.print();
  });

  document.getElementById('nda-reset-btn').addEventListener('click', () => {
    try {
      localStorage.removeItem(NDA_STORAGE_KEY);
    } catch {}
    delete panel.dataset.activeReceipt;
    panel.classList.add('is-hidden');
    form.reset();
    errBox.classList.add('is-hidden');
  });
}

initNdaPage();
