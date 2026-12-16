const SESSION_COOLDOWN_KEY = 'hw_toast_cooldown_v1';
const IGNORED_RAGE_SELECTOR = 'input, select, textarea, label, pre, code, summary, a, [data-hotwash-ignore], [data-hw-open], [data-sample], [data-export]';

function getViewportBucket() {
  const w = window.innerWidth || 0;
  if (w < 640) return 'mobile';
  if (w < 1024) return 'tablet';
  return 'desktop';
}

function readCooldown() {
  try {
    return sessionStorage.getItem(SESSION_COOLDOWN_KEY) === '1';
  } catch {
    return false;
  }
}

function writeCooldown() {
  try {
    sessionStorage.setItem(SESSION_COOLDOWN_KEY, '1');
  } catch { /* ignore private-mode storage restrictions */ }
}

function announceLive(message) {
  const liveEl = document.getElementById('hw-live-region');
  if (!liveEl) return;
  liveEl.textContent = '';
  const update = () => { liveEl.textContent = String(message || ''); };
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(update);
  else setTimeout(update, 16);
}

function setStatus(statusEl, text, kind = '') {
  if (!statusEl) return;
  statusEl.textContent = text;
  statusEl.classList.toggle('is-error', kind === 'error');
  statusEl.classList.toggle('is-ok', kind === 'ok');
}

function setFieldInvalid(inputEl, statusEl, invalid) {
  if (!inputEl) return;
  if (invalid) {
    inputEl.setAttribute('aria-invalid', 'true');
    if (statusEl?.id) inputEl.setAttribute('aria-describedby', statusEl.id);
  } else {
    inputEl.removeAttribute('aria-invalid');
    if (statusEl?.id && inputEl.getAttribute('aria-describedby') === statusEl.id) {
      inputEl.removeAttribute('aria-describedby');
    }
  }
}

function clearValidationError(inputEl, statusEl) {
  setFieldInvalid(inputEl, statusEl, false);
  if (statusEl?.classList.contains('is-error')) setStatus(statusEl, '', '');
}

function openToastEl(toastEl) {
  if (!toastEl) return;
  toastEl.hidden = false;
  if (typeof toastEl.showPopover === 'function' && toastEl.hasAttribute('popover')) {
    try {
      if (!toastEl.matches(':popover-open')) toastEl.showPopover();
    } catch { toastEl.removeAttribute('popover'); }
  }
}

function closeToastEl(toastEl, returnFocusEl = null) {
  if (!toastEl) return;
  const hadFocus = toastEl.contains(document.activeElement);
  if (typeof toastEl.hidePopover === 'function' && toastEl.hasAttribute('popover')) {
    try {
      if (toastEl.matches(':popover-open')) toastEl.hidePopover();
    } catch { /* ignore */ }
  }
  toastEl.hidden = true;
  if (hadFocus && returnFocusEl && returnFocusEl.isConnected && typeof returnFocusEl.focus === 'function') {
    try { returnFocusEl.focus(); } catch { /* ignore */ }
  }
}

export function sanitizeErrorCode(raw) {
  const clean = String(raw || '').trim().toUpperCase().replace(/[^A-Z0-9_]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40);
  return /^[A-Z0-9_]{2,40}$/.test(clean) ? clean : '';
}

export function initHotwashFeedback(options = {}) {
  if (document.documentElement?.dataset.hwInit === '1') return;
  if (document.documentElement) document.documentElement.dataset.hwInit = '1';

  const endpoint = options.endpoint || '/api/feedback';
  const frictionEventName = options.frictionEventName || 'app:friction';
  const resetEventName = options.resetEventName === undefined ? 'app:reset' : options.resetEventName;
  const enableRageClick = options.enableRageClick !== false;
  const enableExitIntent = options.enableExitIntent === true; // OFF by default for B2B/technical trust
  const pricingSelector = options.pricingSelector || '#pricing';
  const sanitizeDiagnostic = typeof options.sanitizeDiagnostic === 'function' ? options.sanitizeDiagnostic : null;
  const prompts = {
    manual_snag: 'Spotted a snag? Tell us what broke or confused you in one line.',
    rage_click: 'Something not responding? Tell us what you expected to happen.',
    checkout_canceled: 'Paused checkout? Tell us what stopped you in one line.',
    pricing_exit: 'Before you go: what stopped you from starting today?',
    parse_error: 'File or data import hit a snag? Tell us what broke in one line.',
    empty_result: 'Expected results did not show up? Tell us what was missing.',
    app_error: 'Hit a snag? Tell us what broke in one line.',
    ...(options.prompts || {}),
  };

  async function submitFeedback(payload, statusEl, submitBtn, issueInput, { useLiveRegion = false, hasDiagnosticOption = false } = {}) {
    const submitHadFocus = Boolean(submitBtn && document.activeElement === submitBtn);
    if (!payload.category && String(payload.issueText || '').trim().length < 3 && !payload.diagnosticMeta) {
      const msg = hasDiagnosticOption
        ? 'Pick a category, attach the structural diagnostic, or tell us what broke (3+ characters).'
        : 'Pick a category or tell us what broke (3+ characters).';
      setStatus(statusEl, msg, 'error');
      setFieldInvalid(issueInput, statusEl, true);
      if (useLiveRegion) announceLive(msg);
      if (submitHadFocus && issueInput?.isConnected) issueInput.focus({ preventScroll: true });
      return { ok: false, submitHadFocus };
    }
    setFieldInvalid(issueInput, statusEl, false);
    if (submitBtn) submitBtn.disabled = true;
    setStatus(statusEl, 'Sending...', '');
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    const timeoutId = controller ? setTimeout(() => controller.abort(), 15000) : null;
    try {
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          routePath: window.location.pathname || '/',
          viewportBucket: getViewportBucket(),
          ...payload,
        }),
        ...(controller ? { signal: controller.signal } : {}),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) {
        const errMsg = data.error || 'Could not send feedback. Please try again.';
        setStatus(statusEl, errMsg, 'error');
        setFieldInvalid(issueInput, statusEl, res.status === 400);
        if (useLiveRegion) announceLive(errMsg);
        return { ok: false, submitHadFocus };
      }
      const okMsg = 'Received. Thank you for helping fix this.';
      setStatus(statusEl, okMsg, 'ok');
      if (useLiveRegion) announceLive(okMsg);
      return { ok: true, submitHadFocus };
    } catch {
      const netMsg = 'Network error or timeout. Please try again.';
      setStatus(statusEl, netMsg, 'error');
      if (useLiveRegion) announceLive(netMsg);
      return { ok: false, submitHadFocus };
    } finally {
      if (timeoutId) clearTimeout(timeoutId);
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  function wireChipGroup(formEl, hiddenInput, onSelect = null) {
    const chips = [...formEl.querySelectorAll('.hw-chip[data-hw-category]')];
    chips.forEach((chip) => {
      chip.addEventListener('click', () => {
        const nextVal = chip.getAttribute('aria-pressed') === 'true' ? '' : (chip.dataset.hwCategory || '');
        chips.forEach((c) => {
          const active = Boolean(nextVal) && c === chip;
          c.setAttribute('aria-pressed', active ? 'true' : 'false');
          c.classList.toggle('is-selected', active);
        });
        if (hiddenInput) hiddenInput.value = nextVal;
        if (typeof onSelect === 'function') onSelect(nextVal);
      });
    });
    return () => {
      chips.forEach((c) => {
        c.setAttribute('aria-pressed', 'false');
        c.classList.remove('is-selected');
      });
      if (hiddenInput) hiddenInput.value = '';
    };
  }

  const footerDisclosure = document.getElementById('hw-footer-disclosure');
  function scrollFooterDisclosure() {
    if (!footerDisclosure || !footerDisclosure.open) return;
    const go = () => {
      try { footerDisclosure.scrollIntoView({ block: 'start', behavior: 'instant' }); }
      catch { footerDisclosure.scrollIntoView({ block: 'start' }); }
    };
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(go);
    else go();
  }
  function syncFooterHash() {
    if (!footerDisclosure || window.location.hash !== '#hw-footer-disclosure') return;
    footerDisclosure.open = true;
    scrollFooterDisclosure();
  }
  if (footerDisclosure) {
    syncFooterHash();
    window.addEventListener('hashchange', syncFooterHash);
    if (document.readyState !== 'complete') {
      window.addEventListener('load', () => {
        if (window.location.hash === '#hw-footer-disclosure') scrollFooterDisclosure();
      }, { once: true });
    }
  }

  const footerForm = document.getElementById('hw-footer-form');
  if (footerForm) {
    const catInput = footerForm.querySelector('input[name="category"]');
    const statusEl = footerForm.querySelector('.hw-status');
    const submitBtn = footerForm.querySelector('button[type="submit"]');
    const issueInput = footerForm.querySelector('[name="issueText"]');
    const resetChips = wireChipGroup(footerForm, catInput, () => clearValidationError(issueInput, statusEl));
    issueInput?.addEventListener('input', () => clearValidationError(issueInput, statusEl));
    let footerInFlight = false;
    footerForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      if (footerInFlight) return;
      footerInFlight = true;
      try {
        const result = await submitFeedback({
          triggerCode: 'footer_prompt',
          category: catInput?.value || '',
          intentText: footerForm.querySelector('[name="intentText"]')?.value || '',
          issueText: issueInput?.value || '',
          hp_website: footerForm.querySelector('[name="hp_website"]')?.value || '',
        }, statusEl, submitBtn, issueInput, { useLiveRegion: false });
        if (result.ok) {
          footerForm.reset();
          resetChips();
          if (result.submitHadFocus && document.activeElement === document.body && submitBtn?.isConnected) {
            submitBtn.focus({ preventScroll: true });
          }
        } else if (result.submitHadFocus && document.activeElement === document.body) {
          const target = issueInput?.getAttribute('aria-invalid') === 'true' ? issueInput : submitBtn;
          if (target?.isConnected) target.focus({ preventScroll: true });
        }
      } finally {
        footerInFlight = false;
      }
    });
  }

  const toastEl = document.getElementById('hw-toast');
  const toastForm = document.getElementById('hw-toast-form');
  if (!toastEl || !toastForm) return;

  const toastHeading = document.getElementById('hw-toast-prompt');
  const toastClose = document.getElementById('hw-toast-close');
  const toastCatInput = toastForm.querySelector('input[name="category"]');
  const toastStatus = toastForm.querySelector('.hw-status');
  const toastSubmit = toastForm.querySelector('button[type="submit"]');
  const toastIssueInput = toastForm.querySelector('[name="issueText"]');
  const diagBox = document.getElementById('hw-diag-box');
  const diagOptIn = document.getElementById('hw-diag-optin');
  const diagDetails = document.getElementById('hw-diag-details');
  const diagPreview = document.getElementById('hw-diag-preview');
  const diagCopyBtn = document.getElementById('hw-diag-copy');
  const resetToastChips = wireChipGroup(toastForm, toastCatInput, () => clearValidationError(toastIssueInput, toastStatus));
  toastIssueInput?.addEventListener('input', () => clearValidationError(toastIssueInput, toastStatus));
  diagOptIn?.addEventListener('change', () => clearValidationError(toastIssueInput, toastStatus));
  let activeTrigger = 'app_error';
  let activeErrorCode = '';
  let activeDiagnostic = null;
  let activeDiagnosticJson = '';
  let latestUserDiagnostic = null;
  let toastShown = readCooldown();
  let toastInFlight = false;
  let toastSubmitted = false;
  let pendingActiveDiagClear = false;
  let closeTimer = null;
  let lastFocusedOutside = null;

  document.addEventListener('focusin', (ev) => {
    const target = ev.target instanceof Element ? ev.target : null;
    if (target && !toastEl.contains(target)) lastFocusedOutside = target;
  });

  diagCopyBtn?.addEventListener('click', async () => {
    if (!activeDiagnostic || !activeDiagnosticJson) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(activeDiagnosticJson);
        setStatus(toastStatus, 'Diagnostic JSON copied to clipboard.', 'ok');
        announceLive('Diagnostic JSON copied to clipboard.');
        return;
      }
    } catch { /* fallback below */ }
    if (diagDetails) diagDetails.open = true;
    setStatus(toastStatus, 'Opened diagnostic JSON above so you can copy it.', '');
    announceLive('Clipboard unavailable. Opened diagnostic JSON preview above so you can copy it.');
  });

  function markCooldown() { toastShown = true; writeCooldown(); }

  function normalizeDiagnostic(raw) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { value: null, json: '' };
    try {
      let val = raw;
      if (sanitizeDiagnostic) {
        const res = sanitizeDiagnostic(raw);
        if (!res?.ok || !res.value || typeof res.value !== 'object' || Array.isArray(res.value)) return { value: null, json: '' };
        val = res.value;
      }
      const serialized = JSON.stringify(val, null, 2);
      if (typeof serialized !== 'string' || !serialized) return { value: null, json: '' };
      const parsed = JSON.parse(serialized);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { value: null, json: '' };
      return { value: parsed, json: serialized };
    } catch { return { value: null, json: '' }; }
  }

  function clearActiveDiagnosticUi() {
    activeDiagnostic = null;
    activeDiagnosticJson = '';
    if (diagBox) diagBox.hidden = true;
    if (diagOptIn) diagOptIn.checked = false;
    if (diagDetails) diagDetails.open = false;
    if (diagPreview) diagPreview.textContent = '';
  }

  function clearDiagnosticState() {
    latestUserDiagnostic = null;
    if (toastInFlight) { pendingActiveDiagClear = true; return; }
    pendingActiveDiagClear = false;
    clearActiveDiagnosticUi();
  }

  function showFrictionToast(triggerCode, { errorCode = '', customPrompt = '', diagnosticMeta = null, force = false, returnFocusEl = null } = {}) {
    if (document.querySelector('dialog[open]') || toastInFlight) return;
    if (!force && (toastShown || !toastEl.hidden)) return;
    if (closeTimer) { clearTimeout(closeTimer); closeTimer = null; }
    pendingActiveDiagClear = false;
    toastSubmitted = false;
    if (toastSubmit) toastSubmit.disabled = false;
    toastForm.reset();
    resetToastChips();
    if (!force) markCooldown();
    const norm = String(triggerCode || '').trim().toLowerCase();
    activeTrigger = Object.prototype.hasOwnProperty.call(prompts, norm) ? norm : 'app_error';
    activeErrorCode = sanitizeErrorCode(errorCode);
    const diag = normalizeDiagnostic(diagnosticMeta);
    activeDiagnostic = diag.value;
    activeDiagnosticJson = diag.json;
    if (diagBox) {
      diagBox.hidden = !activeDiagnostic;
      if (diagOptIn) diagOptIn.checked = false;
      if (diagDetails) diagDetails.open = false;
      if (diagPreview) diagPreview.textContent = activeDiagnosticJson;
    }
    const promptText = customPrompt || prompts[activeTrigger] || prompts.app_error;
    if (toastHeading) toastHeading.textContent = promptText;
    setStatus(toastStatus, '', '');
    setFieldInvalid(toastIssueInput, toastStatus, false);
    if (returnFocusEl instanceof Element && !toastEl.contains(returnFocusEl)) {
      lastFocusedOutside = returnFocusEl;
    } else if (document.activeElement instanceof Element && document.activeElement !== document.body && !toastEl.contains(document.activeElement)) {
      lastFocusedOutside = document.activeElement;
    }
    openToastEl(toastEl);
    if (force && toastIssueInput?.isConnected) toastIssueInput.focus({ preventScroll: true });
    announceLive(`${promptText} Press Escape to dismiss.`);
  }

  function dismissToast() {
    if (closeTimer) { clearTimeout(closeTimer); closeTimer = null; }
    markCooldown();
    closeToastEl(toastEl, lastFocusedOutside);
  }

  toastClose?.addEventListener('click', dismissToast);
  document.addEventListener('keydown', (ev) => {
    if (ev.isComposing) return;
    if (ev.key === 'Escape' && !toastEl.hidden && !document.querySelector('dialog[open]')) {
      dismissToast();
    }
  });

  toastForm.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    if (toastInFlight || toastSubmitted) return;
    toastInFlight = true;
    pendingActiveDiagClear = false;
    const toastHadFocus = toastEl.contains(document.activeElement);
    try {
      const includeDiag = Boolean(activeDiagnostic && diagOptIn?.checked);
      const result = await submitFeedback({
        triggerCode: activeTrigger,
        errorCode: activeErrorCode,
        category: toastCatInput?.value || '',
        issueText: toastIssueInput?.value || '',
        hp_website: toastForm.querySelector('[name="hp_website"]')?.value || '',
        ...(includeDiag ? { diagnosticMeta: activeDiagnostic } : {}),
      }, toastStatus, toastSubmit, toastIssueInput, { useLiveRegion: true, hasDiagnosticOption: Boolean(activeDiagnostic) });
      if (result.ok) {
        toastSubmitted = true;
        if (toastSubmit) toastSubmit.disabled = true;
        markCooldown();
        toastForm.reset();
        resetToastChips();
        const shouldFocusClose = !toastEl.hidden
          && (toastEl.contains(document.activeElement) || (toastHadFocus && document.activeElement === document.body));
        if (shouldFocusClose && toastClose?.isConnected) toastClose.focus({ preventScroll: true });
        closeTimer = setTimeout(() => {
          closeTimer = null;
          closeToastEl(toastEl, lastFocusedOutside);
        }, 3200);
      } else if (result.submitHadFocus && document.activeElement === document.body) {
        const target = toastIssueInput?.getAttribute('aria-invalid') === 'true' ? toastIssueInput : toastSubmit;
        if (target?.isConnected) target.focus({ preventScroll: true });
      }
    } finally {
      toastInFlight = false;
      if (toastSubmitted && toastSubmit) toastSubmit.disabled = true;
      if (pendingActiveDiagClear) { pendingActiveDiagClear = false; clearActiveDiagnosticUi(); }
    }
  });

  document.addEventListener('click', (ev) => {
    const triggerBtn = ev.target instanceof Element ? ev.target.closest('[data-hw-open]') : null;
    if (!triggerBtn) return;
    const rawTrig = (triggerBtn.getAttribute('data-hw-open') || '').trim() || 'manual_snag';
    showFrictionToast(rawTrig, {
      diagnosticMeta: latestUserDiagnostic,
      force: true,
      returnFocusEl: triggerBtn,
    });
  });

  if (resetEventName) window.addEventListener(resetEventName, clearDiagnosticState);

  window.addEventListener(frictionEventName, (ev) => {
    const d = ev?.detail || {};
    if (d.isSample) { clearDiagnosticState(); return; }
    latestUserDiagnostic = normalizeDiagnostic(d.diagnosticMeta || null).value;
    showFrictionToast(d.triggerCode || 'app_error', {
      errorCode: d.errorCode || '',
      customPrompt: d.prompt || '',
      diagnosticMeta: latestUserDiagnostic,
    });
  });

  const sp = new URLSearchParams(window.location.search);
  const billingParam = (sp.get('billing') || '').toLowerCase();
  const checkoutParam = (sp.get('checkout') || '').toLowerCase();
  if (billingParam === 'cancelled' || billingParam === 'canceled' || sp.get('canceled') === '1' || checkoutParam === 'canceled' || checkoutParam === 'cancelled') {
    showFrictionToast('checkout_canceled');
  }

  if (enableRageClick) {
    let clicks = [];
    document.addEventListener('click', (ev) => {
      if (toastShown || !ev.isTrusted || ev.detail === 0 || document.querySelector('dialog[open]')) return;
      const target = ev.target instanceof Element ? ev.target : null;
      if (!target || target.closest('#hw-toast, #hw-footer-disclosure') || target.closest(IGNORED_RAGE_SELECTOR)) return;
      const selectedText = window.getSelection?.()?.toString().trim() || '';
      if (selectedText.length > 0) return;
      const now = Date.now();
      clicks = clicks.filter((c) => now - c.t <= 900);
      clicks.push({ t: now, x: ev.clientX, y: ev.clientY });
      if (clicks.length >= 4) {
        const recent = clicks.slice(-4);
        const anchor = recent[0];
        if (recent.every((c) => Math.hypot(c.x - anchor.x, c.y - anchor.y) <= 32)) {
          clicks = [];
          showFrictionToast('rage_click');
        }
      }
    }, { passive: true });
  }

  if (enableExitIntent && window.matchMedia?.('(pointer: fine)').matches) {
    const pricingEl = document.querySelector(pricingSelector);
    if (pricingEl) {
      const loadedAt = Date.now();
      let sawPricing = false;
      if ('IntersectionObserver' in window) {
        const io = new IntersectionObserver((entries) => {
          if (entries.some((e) => e.isIntersecting)) {
            sawPricing = true;
            io.disconnect();
          }
        }, { threshold: 0.05 });
        io.observe(pricingEl);
      }
      document.addEventListener('mouseout', (ev) => {
        if (toastShown || !sawPricing || Date.now() - loadedAt < 25000) return;
        if (!ev.relatedTarget && ev.clientY <= 4) showFrictionToast('pricing_exit');
      });
    }
  }
}
