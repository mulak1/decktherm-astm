const SVG_NS = 'http://www.w3.org/2000/svg';

export const svgX = (xFt) => 95 + xFt * 2.4;
export const svgY = (yFt) => 616 - yFt * 2.4;

function svgEl(tag, attrs = {}, text = '') {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  if (text) node.textContent = text;
  return node;
}

function pinColor(stage, classification) {
  if (stage === 'stage1') return '#F59E0B';
  if (classification === 'Wet') return '#EF4444';
  if (classification === 'Dry') return '#38BDF8';
  return '#2DD4BF';
}

function addZoneRects(group, badgeGroup, zones, style, badgeWidth, textFill) {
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
    badgeGroup.appendChild(svgEl('rect', {
      x: bx, y: by, width: badgeWidth, height: 16, rx: 3,
      fill: '#111518', stroke: style.stroke, 'stroke-width': 1,
    }));
    badgeGroup.appendChild(svgEl('text', {
      x: bx + badgeWidth / 2, y: by + 11.5, 'text-anchor': 'middle', fill: textFill,
      'font-size': 10, 'font-weight': 700, 'data-label-box': `zone-${z.id}`,
    }, z.id));
  }
}

function setLayerVisible(node, visible) {
  if (!node) return;
  if (visible) node.removeAttribute('visibility');
  else node.setAttribute('visibility', 'hidden');
}

function mountStaticLayers(svg, data) {
  svg.replaceChildren();
  const pts = data.roof_outline_cad_ft.map(([x, y]) => `${svgX(x)},${svgY(y)}`).join(' ');
  const clipD = `M ${data.roof_outline_cad_ft.map(([x, y]) => `${svgX(x)} ${svgY(y)}`).join(' L ')} Z`;
  const defs = svgEl('defs');
  const clip = svgEl('clipPath', { id: 'roof-outline-clip' });
  clip.appendChild(svgEl('path', { d: clipD }));
  defs.appendChild(clip);
  svg.appendChild(defs);

  const grid = svgEl('g', { 'data-layer': 'DRAFTING_GRID', opacity: '0.32', 'pointer-events': 'none' });
  for (let x = 0; x <= 300; x += 40) {
    grid.appendChild(svgEl('line', { x1: svgX(x), y1: svgY(220), x2: svgX(x), y2: svgY(0), stroke: '#2A343D', 'stroke-width': 1 }));
  }
  for (let y = 0; y <= 220; y += 40) {
    grid.appendChild(svgEl('line', { x1: svgX(0), y1: svgY(y), x2: svgX(300), y2: svgY(y), stroke: '#2A343D', 'stroke-width': 1 }));
  }
  svg.appendChild(grid);

  const outline = svgEl('g', { 'data-layer': 'ROOF_OUTLINE', 'pointer-events': 'none' });
  outline.appendChild(svgEl('polygon', { points: pts, fill: '#182128' }));
  svg.appendChild(outline);

  const ortho = svgEl('g', { 'data-layer': 'ROOF_ORTHO', 'clip-path': 'url(#roof-outline-clip)', 'pointer-events': 'none' });
  ortho.appendChild(svgEl('image', {
    href: '/assets/sample-roof-ortho.jpg',
    x: svgX(0),
    y: svgY(220),
    width: svgX(300) - svgX(0),
    height: svgY(0) - svgY(220),
    preserveAspectRatio: 'xMidYMid slice',
  }));
  ortho.appendChild(svgEl('polygon', { points: pts, fill: '#0F172A', 'fill-opacity': '0.24' }));
  svg.appendChild(ortho);

  const border = svgEl('g', { 'data-layer': 'ROOF_BORDER', 'pointer-events': 'none' });
  border.appendChild(svgEl('polygon', { points: pts, fill: 'none', stroke: '#CBD5E1', 'stroke-width': 2.5 }));
  svg.appendChild(border);

  const suspect = svgEl('g', { 'data-layer': 'IR_SUSPECT', 'pointer-events': 'none' });
  const suspectBadges = svgEl('g', { 'data-layer': 'IR_SUSPECT_BADGES', 'pointer-events': 'none' });
  addZoneRects(suspect, suspectBadges, data.stage1.suspect_zones, {
    fill: '#F59E0B', 'fill-opacity': '0.28', stroke: '#F59E0B', 'stroke-width': 2.2, 'stroke-dasharray': '5 3',
  }, 38, '#FDE68A');
  svg.appendChild(suspect);
  svg.appendChild(svgEl('g', { 'data-layer': 'IR_VERIFIED_WET', 'pointer-events': 'none' }));
  svg.appendChild(suspectBadges);

  const dry = svgEl('g', { 'data-layer': 'DRY_CONTROL', 'pointer-events': 'none' });
  addZoneRects(dry, dry, data.stage1.dry_control_zones, {
    fill: '#38BDF8', 'fill-opacity': '0.24', stroke: '#38BDF8', 'stroke-width': 2,
  }, 42, '#BAE6FD');
  svg.appendChild(dry);

  const align = svgEl('g', { 'data-layer': 'CAD_ALIGNMENT', 'pointer-events': 'none' });
  align.appendChild(svgEl('line', { x1: svgX(0), y1: 56, x2: svgX(300), y2: 56, stroke: '#64748B', 'stroke-width': 1.2 }));
  align.appendChild(svgEl('text', { x: 455, y: 48, 'text-anchor': 'middle', fill: '#CBD5E1', 'font-size': 11, 'font-weight': 600, 'data-label-box': 'dim-top' }, '300.0 ft CAD Span'));
  align.appendChild(svgEl('text', { x: 46, y: 352, 'text-anchor': 'middle', fill: '#CBD5E1', 'font-size': 11, 'font-weight': 600, 'data-label-box': 'dim-left' }, '220.0 ft'));
  align.appendChild(svgEl('circle', { cx: svgX(0), cy: svgY(220), r: 6, fill: 'none', stroke: '#2DD4BF', 'stroke-width': 2 }));
  align.appendChild(svgEl('text', { x: 20, y: 72, fill: '#2DD4BF', 'font-size': 11, 'font-weight': 700, 'data-label-box': 'p1' }, 'P1 (0, 220)'));
  align.appendChild(svgEl('circle', { cx: svgX(270), cy: svgY(0), r: 6, fill: 'none', stroke: '#2DD4BF', 'stroke-width': 2 }));
  align.appendChild(svgEl('text', { x: 756, y: 612, fill: '#2DD4BF', 'font-size': 11, 'font-weight': 700, 'data-label-box': 'p2' }, 'P2 (270, 0)'));
  align.appendChild(svgEl('text', { x: 95, y: 634, fill: '#94A3B8', 'font-size': 11, 'font-weight': 600, 'data-label-box': 'origin' }, 'Origin (0, 0) ft'));
  svg.appendChild(align);
  svg.appendChild(svgEl('g', { 'data-layer': 'CORE_CUT_PINS' }));
  svg.dataset.mountedProject = data.project_id || 'default';
}

export function renderSvgMap({ svg, state, metrics, getEffectiveClass, onSelectPin }) {
  if (!svg || !state.data) return;
  const activeEl = document.activeElement;
  const focusedPinId = activeEl && svg.contains(activeEl) ? activeEl.getAttribute('data-pin-id') : null;
  const { data } = state;
  const projectKey = data.project_id || 'default';
  if (svg.dataset.mountedProject !== projectKey) mountStaticLayers(svg, data);

  setLayerVisible(svg.querySelector('[data-layer="ROOF_ORTHO"]'), state.layers.ROOF_ORTHO);
  setLayerVisible(svg.querySelector('[data-layer="IR_SUSPECT"]'), state.layers.IR_SUSPECT);
  setLayerVisible(svg.querySelector('[data-layer="IR_SUSPECT_BADGES"]'), state.layers.IR_SUSPECT);
  setLayerVisible(svg.querySelector('[data-layer="DRY_CONTROL"]'), state.layers.DRY_CONTROL);
  setLayerVisible(svg.querySelector('[data-layer="CAD_ALIGNMENT"]'), state.layers.CAD_ALIGNMENT);

  const wetGroup = svg.querySelector('[data-layer="IR_VERIFIED_WET"]');
  wetGroup.replaceChildren();
  const showWet = state.stage === 'stage2' && state.layers.IR_VERIFIED_WET;
  setLayerVisible(wetGroup, showWet);
  if (state.stage === 'stage2') {
    const allZones = [...data.stage1.suspect_zones, ...data.stage1.dry_control_zones];
    for (const z of allZones) {
      if (!metrics.wetZoneIds.has(z.id)) continue;
      const [x1, y1, x2, y2] = z.cad_bounds;
      const rx = svgX(x1);
      const ry = svgY(y2);
      wetGroup.appendChild(svgEl('rect', {
        x: rx, y: ry, width: svgX(x2) - rx, height: svgY(y1) - ry, rx: 3,
        fill: '#EF4444', 'fill-opacity': '0.42', stroke: '#EF4444', 'stroke-width': 2.6,
      }));
    }
  }

  const pins = svg.querySelector('[data-layer="CORE_CUT_PINS"]');
  pins.replaceChildren();
  setLayerVisible(pins, state.layers.CORE_CUT_PINS);
  for (const pin of data.stage2.pin_resolutions) {
    const cx = svgX(pin.cad_xy[0]);
    const cy = svgY(pin.cad_xy[1]);
    const color = pinColor(state.stage, getEffectiveClass(pin));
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
    g.appendChild(svgEl('rect', { x: hx, y: hy, width: hitSize, height: hitSize, fill: 'transparent', stroke: 'none' }));
    g.appendChild(svgEl('circle', {
      cx, cy, r: isSel ? 9 : 7, fill: color, stroke: isSel ? '#FFFFFF' : '#111518',
      'stroke-width': isSel ? 2.5 : 1.5, 'data-pin-marker': pin.pin_id,
    }));
    g.appendChild(svgEl('rect', { x: lx, y: ly, width: 34, height: 16, rx: 3, fill: '#111518', stroke: color, 'stroke-width': 1 }));
    g.appendChild(svgEl('text', {
      x: lx + 17, y: ly + 11.5, 'text-anchor': 'middle', fill: '#F8FAFC',
      'font-size': 10, 'font-weight': 700, 'data-label-box': `pin-${pin.pin_id}`,
    }, pin.pin_id));
    g.addEventListener('click', () => onSelectPin(pin.pin_id));
    g.addEventListener('keydown', (evt) => {
      if (evt.key === 'Enter' || evt.key === ' ') { evt.preventDefault(); onSelectPin(pin.pin_id); }
    });
    pins.appendChild(g);
  }
  if (focusedPinId) {
    const nextFocused = svg.querySelector(`[data-pin-id="${CSS.escape(focusedPinId)}"]`);
    if (nextFocused) nextFocused.focus({ preventScroll: true });
  }
}
