const SVG_NS = 'http://www.w3.org/2000/svg';
const NDA_STORAGE_KEY = 'decktherm_mnda_receipt_v1';
const INTAKE_STORAGE_KEY = 'decktherm_intake_last_v1';

const state = {
  data: null,
  stage: 'stage1',
  layers: {
    IR_SUSPECT: true,
    IR_VERIFIED_WET: false,
    CORE_CUT_PINS: true,
    DRY_CONTROL: true,
    CAD_ALIGNMENT: true,
  },
  ibcThresholdPct: 25.0,
  ibcThresholdError: '',
  selectedPinId: 'C-01',
  pinOverrides: {},
  docxDrafts: { stage1: '', stage2: '' },
};

const svgX = (xFt) => 95 + xFt * 2.4;
const svgY = (yFt) => 616 - yFt * 2.4;
const byId = (id) => document.getElementById(id);

function svgEl(tag, attrs = {}, text = '') {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  if (text) node.textContent = text;
  return node;
}

const getEffectiveClass = (pin) => state.pinOverrides[pin.pin_id] || pin.classification;

function pinColor(classification) {
  if (state.stage === 'stage1') return '#F59E0B';
  if (classification === 'Wet') return '#EF4444';
  if (classification === 'Dry') return '#38BDF8';
  return '#2DD4BF';
}

function computeStage2Metrics() {
  const { data } = state;
  const pinsByZone = new Map();
  for (const pin of data.stage2.pin_resolutions) {
    if (!pinsByZone.has(pin.zone_id)) pinsByZone.set(pin.zone_id, []);
    pinsByZone.get(pin.zone_id).push(pin);
  }
  const wetZoneIds = new Set();
  const allZones = [...data.stage1.suspect_zones, ...data.stage1.dry_control_zones];
  let wetSqft = 0;
  for (const z of allZones) {
    const zPins = pinsByZone.get(z.id) || [];
    if (!zPins.length) continue;
    const wetCount = zPins.filter((p) => getEffectiveClass(p) === 'Wet').length;
    if (wetCount > 0) {
      wetZoneIds.add(z.id);
      wetSqft += Math.round((z.sqft * wetCount / zPins.length) * 100) / 100;
    }
  }
  wetSqft = Math.round(wetSqft * 100) / 100;
  const wetPct = (wetSqft / data.total_roof_sqft) * 100;
  const thresholdValid = !state.ibcThresholdError && state.ibcThresholdPct !== null;
  const exceeds = thresholdValid ? wetPct > state.ibcThresholdPct : null;
  return { wetZoneIds, wetSqft, wetPct, exceeds };
}

function addZoneRects(group, zones, style, badgeWidth, textFill) {
  for (const z of zones) {
    const [x1, y1, x2, y2] = z.cad_bounds;
    const rx = svgX(x1);
    const ry = svgY(y2);
    group.appendChild(svgEl('rect', {
      x: rx, y: ry, width: svgX(x2) - rx, height: svgY(y1) - ry, rx: 3, ...style,
    }));
    const [tx, ty] = z.tag_cad_xy;
    const bx = svgX(tx);
    const by = svgY(ty) - 8;
    group.appendChild(svgEl('rect', { x: bx, y: by, width: badgeWidth, height: 16, rx: 3, fill: '#111518', stroke: style.stroke, 'stroke-width': 1 }));
    group.appendChild(svgEl('text', {
      x: bx + badgeWidth / 2, y: by + 11.5, 'text-anchor': 'middle', fill: textFill,
      'font-size': 10, 'font-weight': 700, 'data-label-box': `zone-${z.id}`,
    }, z.id));
  }
}

function renderSvgMap() {
  const svg = byId('roof-floorplan-svg');
  if (!svg || !state.data) return;
  const activeEl = document.activeElement;
  const focusedPinId = activeEl && svg.contains(activeEl) ? activeEl.getAttribute('data-pin-id') : null;
  svg.replaceChildren();
  const { data } = state;
  const metrics = computeStage2Metrics();

  const grid = svgEl('g', { 'data-layer': 'DRAFTING_GRID', opacity: '0.32', 'pointer-events': 'none' });
  for (let x = 0; x <= 300; x += 40) grid.appendChild(svgEl('line', { x1: svgX(x), y1: svgY(220), x2: svgX(x), y2: svgY(0), stroke: '#2A343D', 'stroke-width': 1 }));
  for (let y = 0; y <= 220; y += 40) grid.appendChild(svgEl('line', { x1: svgX(0), y1: svgY(y), x2: svgX(300), y2: svgY(y), stroke: '#2A343D', 'stroke-width': 1 }));
  svg.appendChild(grid);

  const pts = data.roof_outline_cad_ft.map(([x, y]) => `${svgX(x)},${svgY(y)}`).join(' ');
  const outline = svgEl('g', { 'data-layer': 'ROOF_OUTLINE', 'pointer-events': 'none' });
  outline.appendChild(svgEl('polygon', { points: pts, fill: '#182128', stroke: '#94A3B8', 'stroke-width': 2.5 }));
  svg.appendChild(outline);

  const suspect = svgEl('g', { 'data-layer': 'IR_SUSPECT', 'pointer-events': 'none' });
  if (!state.layers.IR_SUSPECT) suspect.setAttribute('visibility', 'hidden');
  addZoneRects(suspect, data.stage1.suspect_zones, {
    fill: '#F59E0B', 'fill-opacity': '0.16', stroke: '#F59E0B', 'stroke-width': 1.8, 'stroke-dasharray': '5 3',
  }, 38, '#FDE68A');
  svg.appendChild(suspect);

  const wetGroup = svgEl('g', { 'data-layer': 'IR_VERIFIED_WET', 'pointer-events': 'none' });
  if (state.stage !== 'stage2' || !state.layers.IR_VERIFIED_WET) wetGroup.setAttribute('visibility', 'hidden');
  if (state.stage === 'stage2') {
    const allZones = [...data.stage1.suspect_zones, ...data.stage1.dry_control_zones];
    for (const z of allZones) {
      if (!metrics.wetZoneIds.has(z.id)) continue;
      const [x1, y1, x2, y2] = z.cad_bounds;
      const rx = svgX(x1);
      const ry = svgY(y2);
      wetGroup.appendChild(svgEl('rect', {
        x: rx, y: ry, width: svgX(x2) - rx, height: svgY(y1) - ry, rx: 3,
        fill: '#EF4444', 'fill-opacity': '0.32', stroke: '#EF4444', 'stroke-width': 2.4,
      }));
    }
  }
  svg.appendChild(wetGroup);

  const dry = svgEl('g', { 'data-layer': 'DRY_CONTROL', 'pointer-events': 'none' });
  if (!state.layers.DRY_CONTROL) dry.setAttribute('visibility', 'hidden');
  addZoneRects(dry, data.stage1.dry_control_zones, {
    fill: '#38BDF8', 'fill-opacity': '0.14', stroke: '#38BDF8', 'stroke-width': 1.6,
  }, 42, '#BAE6FD');
  svg.appendChild(dry);

  const align = svgEl('g', { 'data-layer': 'CAD_ALIGNMENT', 'pointer-events': 'none' });
  if (!state.layers.CAD_ALIGNMENT) align.setAttribute('visibility', 'hidden');
  align.appendChild(svgEl('line', { x1: svgX(0), y1: 56, x2: svgX(300), y2: 56, stroke: '#64748B', 'stroke-width': 1.2 }));
  align.appendChild(svgEl('text', { x: 455, y: 48, 'text-anchor': 'middle', fill: '#CBD5E1', 'font-size': 11, 'font-weight': 600, 'data-label-box': 'dim-top' }, '300.0 ft CAD Span'));
  align.appendChild(svgEl('text', { x: 46, y: 352, 'text-anchor': 'middle', fill: '#CBD5E1', 'font-size': 11, 'font-weight': 600, 'data-label-box': 'dim-left' }, '220.0 ft'));
  align.appendChild(svgEl('circle', { cx: svgX(0), cy: svgY(220), r: 6, fill: 'none', stroke: '#2DD4BF', 'stroke-width': 2 }));
  align.appendChild(svgEl('text', { x: 20, y: 72, fill: '#2DD4BF', 'font-size': 11, 'font-weight': 700, 'data-label-box': 'p1' }, 'P1 (0, 220)'));
  align.appendChild(svgEl('circle', { cx: svgX(270), cy: svgY(0), r: 6, fill: 'none', stroke: '#2DD4BF', 'stroke-width': 2 }));
  align.appendChild(svgEl('text', { x: 756, y: 612, fill: '#2DD4BF', 'font-size': 11, 'font-weight': 700, 'data-label-box': 'p2' }, 'P2 (270, 0)'));
  align.appendChild(svgEl('text', { x: 95, y: 634, fill: '#94A3B8', 'font-size': 11, 'font-weight': 600, 'data-label-box': 'origin' }, 'Origin (0, 0) ft'));
  svg.appendChild(align);

  const pins = svgEl('g', { 'data-layer': 'CORE_CUT_PINS' });
  if (!state.layers.CORE_CUT_PINS) pins.setAttribute('visibility', 'hidden');
  for (const pin of data.stage2.pin_resolutions) {
    const cx = svgX(pin.cad_xy[0]);
    const cy = svgY(pin.cad_xy[1]);
    const color = pinColor(getEffectiveClass(pin));
    const isSel = pin.pin_id === state.selectedPinId;
    const g = svgEl('g', {
      role: 'button', tabindex: '0', 'data-pin-id': pin.pin_id, 'aria-pressed': String(isSel),
      'aria-label': `Inspect pin ${pin.pin_id} in zone ${pin.zone_id}`,
    });
    const lx = pin.pin_id === 'C-07' ? cx - 17 : cx + 11;
    const ly = pin.pin_id === 'C-07' ? cy - 28 : cy - 8;
    const hitSize = 76;
    const hx = Math.max(0, Math.min(920 - hitSize, cx - hitSize / 2));
    const hy = Math.max(0, Math.min(640 - hitSize, cy - hitSize / 2));
    g.appendChild(svgEl('rect', {
      x: hx, y: hy, width: hitSize, height: hitSize,
      fill: 'transparent', stroke: 'none',
    }));
    g.appendChild(svgEl('circle', {
      cx, cy, r: isSel ? 9 : 7, fill: color, stroke: isSel ? '#FFFFFF' : '#111518',
      'stroke-width': isSel ? 2.5 : 1.5, 'data-pin-marker': pin.pin_id,
    }));
    g.appendChild(svgEl('rect', { x: lx, y: ly, width: 34, height: 16, rx: 3, fill: '#111518', stroke: color, 'stroke-width': 1 }));
    g.appendChild(svgEl('text', {
      x: lx + 17, y: ly + 11.5, 'text-anchor': 'middle', fill: '#F8FAFC',
      'font-size': 10, 'font-weight': 700, 'data-label-box': `pin-${pin.pin_id}`,
    }, pin.pin_id));
    g.addEventListener('click', () => { state.selectedPinId = pin.pin_id; renderAll(); });
    g.addEventListener('keydown', (evt) => {
      if (evt.key === 'Enter' || evt.key === ' ') { evt.preventDefault(); state.selectedPinId = pin.pin_id; renderAll(); }
    });
    pins.appendChild(g);
  }
  svg.appendChild(pins);
  if (focusedPinId) {
    const nextFocused = svg.querySelector(`[data-pin-id="${CSS.escape(focusedPinId)}"]`);
    if (nextFocused) nextFocused.focus({ preventScroll: true });
  }
}

function renderLegend() {
  const legend = byId('cad-legend');
  if (!legend) return;
  legend.replaceChildren();
  const items = [
    { label: 'IR_SUSPECT: Unverified Suspect Thermal Anomalies', cls: 'pill-warn' },
    { label: 'CORE_CUT_PINS: Physical Core / Tramex Target', cls: 'pill' },
    { label: 'DRY_CONTROL: Dry Baseline Reference', cls: 'pill-ok' },
  ];
  if (state.stage === 'stage2') items.splice(1, 0, { label: 'IR_VERIFIED_WET: Confirmed Wet Zone', cls: 'pill-wet' });
  for (const item of items) {
    const span = document.createElement('span');
    span.className = `pill ${item.cls}`;
    span.textContent = item.label;
    legend.appendChild(span);
  }
}

function renderInspector() {
  const { data } = state;
  const isStage2 = state.stage === 'stage2';
  byId('btn-stage1').setAttribute('aria-pressed', String(!isStage2));
  byId('btn-stage2').setAttribute('aria-pressed', String(isStage2));

  const wetCheckbox = byId('layer-wet');
  wetCheckbox.disabled = !isStage2;
  wetCheckbox.checked = isStage2 && state.layers.IR_VERIFIED_WET;
  byId('layer-wet-label').textContent = isStage2 ? 'IR_VERIFIED_WET' : 'IR_VERIFIED_WET (Stage 2)';

  const statusPill = byId('stage-status-pill');
  const ibcInput = byId('ibc-threshold-input');
  const ibcBadge = byId('ibc-verdict-badge');
  const reclassGroup = byId('stage2-reclass-group');
  const thresholdInvalid = Boolean(state.ibcThresholdError || state.ibcThresholdPct === null);
  ibcInput.setAttribute('aria-invalid', String(thresholdInvalid));

  if (!isStage2) {
    statusPill.className = 'pill pill-warn';
    statusPill.textContent = data.stage1.anomaly_label;
    const suspectTotal = data.stage1.suspect_zones.reduce((sum, z) => sum + z.sqft, 0);
    byId('metric-second-label').textContent = 'Unverified Suspect Area';
    byId('metric-second-value').textContent = `${suspectTotal.toLocaleString('en-US')} sq ft`;
    byId('metric-third-label').textContent = 'Suspect Roof Share';
    byId('metric-third-value').textContent = `${((suspectTotal / data.total_roof_sqft) * 100).toFixed(2)}%`;
    ibcBadge.className = 'pill pill-warn';
    ibcBadge.textContent = state.ibcThresholdError || 'Pending physical core-cut or Tramex verification';
    reclassGroup.classList.add('is-hidden');
  } else {
    const metrics = computeStage2Metrics();
    statusPill.className = 'pill pill-wet';
    statusPill.textContent = 'Ground-Truth Verified Survey';
    byId('metric-second-label').textContent = 'Verified Wet Area';
    byId('metric-second-value').textContent = `${metrics.wetSqft.toLocaleString('en-US')} sq ft`;
    byId('metric-third-label').textContent = 'Verified % of Roof';
    byId('metric-third-value').textContent = `${metrics.wetPct.toFixed(2)}%`;
    if (thresholdInvalid) {
      ibcBadge.className = 'pill pill-warn';
      ibcBadge.textContent = state.ibcThresholdError || 'Enter IBC threshold (0%–100%]';
    } else {
      const threshVal = state.ibcThresholdPct;
      const threshLabel = Number(threshVal.toFixed(2)) === threshVal
        ? threshVal.toFixed(2)
        : String(threshVal);
      let wetLabel = metrics.wetPct.toFixed(2);
      for (const digits of [2, 3, 4]) {
        const cand = metrics.wetPct.toFixed(digits);
        const candNum = Number(cand);
        const consistent = metrics.exceeds ? candNum > threshVal : candNum <= threshVal;
        wetLabel = cand;
        if (consistent) break;
      }
      ibcBadge.className = metrics.exceeds ? 'pill pill-wet' : 'pill pill-ok';
      ibcBadge.textContent = metrics.exceeds
        ? `${wetLabel}% > ${threshLabel}% IBC Threshold: Full Replacement Review`
        : `${wetLabel}% <= ${threshLabel}% IBC Limit: Localized Recover Eligible`;
    }
    reclassGroup.classList.remove('is-hidden');
  }

  const pinRow = byId('pin-selector-row');
  const focusedChipId = pinRow.contains(document.activeElement) ? document.activeElement.textContent : null;
  pinRow.replaceChildren();
  for (const pin of data.stage2.pin_resolutions) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'pin-chip';
    btn.textContent = pin.pin_id;
    btn.setAttribute('aria-pressed', String(pin.pin_id === state.selectedPinId));
    btn.addEventListener('click', () => { state.selectedPinId = pin.pin_id; renderAll(); });
    pinRow.appendChild(btn);
    if (focusedChipId === pin.pin_id) btn.focus({ preventScroll: true });
  }

  const activePin = data.stage2.pin_resolutions.find((p) => p.pin_id === state.selectedPinId) || data.stage2.pin_resolutions[0];
  const zone = [...data.stage1.suspect_zones, ...data.stage1.dry_control_zones].find((z) => z.id === activePin.zone_id);
  byId('pin-detail-title').textContent = `${activePin.pin_id} (${zone.id}: ${zone.name})`;
  byId('pin-detail-coords').textContent = `CAD (${activePin.cad_xy[0].toFixed(1)}, ${activePin.cad_xy[1].toFixed(1)}) ft | Delta-T +${zone.delta_t_f.toFixed(1)} F`;

  if (!isStage2) {
    byId('pin-detail-tramex').textContent = 'Field Plan Target: Tramex impedance grid + physical verification';
    byId('pin-detail-note').textContent = 'Labeled as Unverified Suspect Thermal Anomaly pending field ground truth.';
  } else {
    const cls = getEffectiveClass(activePin);
    byId('pin-detail-tramex').textContent = `Tramex Reading: ${activePin.tramex_reading} | Outcome: ${cls}`;
    byId('pin-detail-note').textContent = activePin.core_note;
    byId('pin-class-select').value = cls;
  }
}

function defaultNarrative() {
  const { data } = state;
  if (state.stage === 'stage1') {
    const zones = data.stage1.suspect_zones;
    const suspectSqft = zones.reduce((sum, z) => sum + z.sqft, 0);
    const station = data.weather?.station_id || 'KORD';
    const dist = data.weather?.distance_mi ?? 9.2;
    return `Stage-1 infrared survey identified ${zones.length} ${data.stage1.anomaly_label} (${suspectSqft.toLocaleString('en-US')} sq ft total) requiring physical Tramex impedance grid checks and core-cut verification prior to moisture classification. Weather reference from ${station} (${dist} mi) verified clear post-sunset conditions.`;
  }
  const metrics = computeStage2Metrics();
  return `Stage-2 physical core cuts and Tramex readings confirmed ${metrics.wetSqft.toLocaleString('en-US')} sq ft (${metrics.wetPct.toFixed(2)}% of ${data.total_roof_sqft.toLocaleString('en-US')} sq ft deck) as Wet Insulation across verified zones, while isolating false-positive anomalies.`;
}

function renderAppendices() {
  const { data } = state;
  const isStage2 = state.stage === 'stage2';
  byId('docx-heading').textContent = isStage2
    ? 'Appendix B: ASTM C1153 Stage-2 Ground-Truth Verified Report'
    : 'Appendix B: ASTM C1153 Stage-1 Field Verification Draft';
  const badge = byId('docx-scope-badge');
  badge.className = isStage2 ? 'pill pill-ok' : 'pill pill-warn';
  badge.textContent = isStage2 ? 'Scope: Verified Wet Insulation and Resolved False Positives' : `Scope: ${data.stage1.anomaly_label}`;

  const draft = state.docxDrafts[state.stage] || defaultNarrative();
  if (byId('docx-narrative-input').value !== draft) byId('docx-narrative-input').value = draft;
  byId('docx-narrative-rendered').textContent = draft;

  const tbody = byId('docx-summary-tbody');
  tbody.replaceChildren();
  for (const z of [...data.stage1.suspect_zones, ...data.stage1.dry_control_zones]) {
    const tr = document.createElement('tr');
    const pins = data.stage2.pin_resolutions.filter((p) => p.zone_id === z.id);
    const statusText = isStage2 && pins.length
      ? pins.map((p) => `${p.pin_id}: ${getEffectiveClass(p)}`).join('; ')
      : (z.id.startsWith('DC-') ? 'Dry Control Baseline' : data.stage1.anomaly_label);
    for (const c of [z.id, z.name, `${z.sqft.toLocaleString('en-US')} sq ft`, `+${z.delta_t_f.toFixed(1)} F`, statusText]) {
      const td = document.createElement('td');
      td.textContent = c;
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
  }

  const dxfTbody = byId('dxf-manifest-tbody');
  dxfTbody.replaceChildren();
  for (const [layerName, info] of Object.entries(data.dxf_layers)) {
    const tr = document.createElement('tr');
    const active = layerName === 'IR_VERIFIED_WET' ? (isStage2 && state.layers[layerName]) : state.layers[layerName];
    for (const v of [layerName, info.description, active ? 'Active in CAD Preview' : 'Hidden / Stage-2 Only']) {
      const td = document.createElement('td');
      td.textContent = v;
      tr.appendChild(td);
    }
    dxfTbody.appendChild(tr);
  }
}

function renderAll() {
  if (!state.data) return;
  renderSvgMap();
  renderLegend();
  renderInspector();
  renderAppendices();
}

function bindEvents() {
  byId('btn-stage1').addEventListener('click', () => { state.stage = 'stage1'; state.layers.IR_VERIFIED_WET = false; renderAll(); });
  byId('btn-stage2').addEventListener('click', () => { state.stage = 'stage2'; state.layers.IR_VERIFIED_WET = true; renderAll(); });

  for (const [id, key] of [['layer-suspect', 'IR_SUSPECT'], ['layer-wet', 'IR_VERIFIED_WET'], ['layer-pins', 'CORE_CUT_PINS'], ['layer-dry', 'DRY_CONTROL'], ['layer-align', 'CAD_ALIGNMENT']]) {
    byId(id).addEventListener('change', (evt) => { state.layers[key] = evt.target.checked; renderAll(); });
  }
  const syncIbcThreshold = (evt) => {
    const raw = evt.target.value.trim();
    const val = Number(raw);
    if (raw === '' || !Number.isFinite(val) || val <= 0 || val > 100) {
      state.ibcThresholdPct = null;
      state.ibcThresholdError = 'Enter IBC threshold (0%–100%]';
    } else {
      state.ibcThresholdPct = val;
      state.ibcThresholdError = '';
    }
    renderAll();
  };
  byId('ibc-threshold-input').addEventListener('input', syncIbcThreshold);
  byId('ibc-threshold-input').addEventListener('change', syncIbcThreshold);
  byId('pin-class-select').addEventListener('change', (evt) => { state.pinOverrides[state.selectedPinId] = evt.target.value; renderAll(); });
  byId('docx-narrative-input').addEventListener('input', (evt) => {
    state.docxDrafts[state.stage] = evt.target.value;
    byId('docx-narrative-rendered').textContent = evt.target.value;
  });

  const updateWeather = () => {
    const windInput = byId('onroof-wind');
    const windRaw = windInput.value.trim();
    const wind = Number(windRaw);
    const windInvalid = windRaw === '' || !Number.isFinite(wind) || wind < 0;
    windInput.setAttribute('aria-invalid', String(windInvalid));
    byId('check-wind').className = windInvalid || wind >= 15.0 ? 'pill pill-warn' : 'pill pill-ok';
    byId('check-wind').textContent = windInvalid ? 'INVALID (Enter >= 0 mph)' : (wind < 15.0 ? 'PASS (< 15 mph)' : 'CAUTION (>= 15 mph)');

    const dewPoint = state.data?.weather?.observations?.dew_point_f ?? 41.0;
    const ambInput = byId('onroof-ambient');
    const ambRaw = ambInput.value.trim();
    const amb = Number(ambRaw);
    const ambInvalid = ambRaw === '' || !Number.isFinite(amb);
    ambInput.setAttribute('aria-invalid', String(ambInvalid));
    const dewOk = !ambInvalid && amb > dewPoint;
    byId('check-dew').className = dewOk ? 'pill pill-ok' : 'pill pill-warn';
    byId('check-dew').textContent = ambInvalid ? 'INVALID (Enter Ambient F)' : (dewOk ? 'PASS (Above Dew Point)' : 'CAUTION (Near Dew Point)');
  };
  byId('onroof-wind').addEventListener('input', updateWeather);
  byId('onroof-ambient').addEventListener('input', updateWeather);

  const tabs = [['tab-docx', 'panel-docx'], ['tab-weather', 'panel-weather'], ['tab-dxf', 'panel-dxf']];
  const activateTab = (idx, focusBtn = false) => {
    const [targetBtn] = tabs[idx];
    for (const [b, p] of tabs) {
      const active = b === targetBtn;
      byId(b).setAttribute('aria-selected', String(active));
      byId(p).classList.toggle('is-hidden', !active);
    }
    if (focusBtn) byId(targetBtn).focus();
  };
  tabs.forEach(([btnId], idx) => {
    byId(btnId).addEventListener('click', () => activateTab(idx));
    byId(btnId).addEventListener('keydown', (evt) => {
      if (evt.key === 'ArrowRight' || evt.key === 'ArrowLeft') {
        evt.preventDefault();
        activateTab((idx + (evt.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length, true);
      }
    });
  });
}

function initIntakeForm() {
  const form = byId('intake-form');
  const ndaInput = byId('intake-nda-ref');
  const errBox = byId('intake-error');
  const okBox = byId('intake-success');

  const showConfirmation = (payload) => {
    byId('intake-success-body').textContent =
      `Saved for ${payload.firm} (${payload.email}) under ${payload.datasetStatus}. Use the email link below to attach or link your closed/anonymized roof dataset.`;
    const subject = encodeURIComponent(`DeckTherm ASTM Free 1st Roof: ${payload.firm}`);
    const body = encodeURIComponent(
      `Name: ${payload.name}\nFirm: ${payload.firm}\nPath: ${payload.path}\nStatus: ${payload.datasetStatus}\nNDA Ref: ${payload.ndaRef || 'None'}\nNotes: ${payload.notes}`
    );
    byId('intake-mailto-link').setAttribute('href', `mailto:mulak1@gmail.com?subject=${subject}&body=${body}`);
    okBox.classList.remove('is-hidden');
  };

  try {
    const savedNda = JSON.parse(localStorage.getItem(NDA_STORAGE_KEY) || 'null');
    if (savedNda?.referenceId && !ndaInput.value) ndaInput.value = savedNda.referenceId;
    const savedIntake = JSON.parse(localStorage.getItem(INTAKE_STORAGE_KEY) || 'null');
    if (savedIntake?.firm) showConfirmation(savedIntake);
  } catch {}

  form.addEventListener('submit', (evt) => {
    evt.preventDefault();
    errBox.classList.add('is-hidden');
    okBox.classList.add('is-hidden');
    const name = byId('intake-name').value.trim();
    const firm = byId('intake-firm').value.trim();
    const email = byId('intake-email').value.trim();
    const attested = byId('intake-attest').checked;
    if (name.length < 2 || firm.length < 2 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || !attested) {
      errBox.textContent = 'Please provide your name, firm name, valid work email, and confirm the non-ITAR commercial dataset attestation.';
      errBox.classList.remove('is-hidden');
      return;
    }
    const payload = {
      name, firm, email, path: byId('intake-path').value, datasetStatus: byId('intake-dataset-status').value,
      ndaRef: ndaInput.value.trim(), notes: byId('intake-notes').value.trim(), savedAt: new Date().toISOString(),
    };
    try { localStorage.setItem(INTAKE_STORAGE_KEY, JSON.stringify(payload)); } catch {}
    showConfirmation(payload);
  });
}

async function init() {
  bindEvents();
  initIntakeForm();
  try {
    const res = await fetch('/data/sample_roof.json');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.data = await res.json();
    renderAll();
  } catch (err) {
    byId('stage-status-pill').textContent = `Unable to load sample dataset (${err.message})`;
  }
}

init();
