// Server-rendered pages and ordinary POSTs remain usable without this enhancement.
(() => {
  'use strict';

  let generation = 0;
  function explainWrites({writesPaused, writeMode, syncEffect, decisionEffect}) {
    const controls = document.getElementById('write-control');
    if (!controls) return;
    document.getElementById('sync-effect').textContent = syncEffect;
    document.getElementById('write-mode').textContent = writeMode;
    // Never silently reverse the intent of a POST in an already open tab.
    const changed = controls.dataset.initialPause !== writesPaused;
    controls.querySelector('form, #resume-unavailable').hidden = changed;
    document.getElementById('write-changed').hidden = !changed;
    for (const note of document.querySelectorAll('.decision-effect')) note.textContent = decisionEffect;
  }

  async function syncSummary(root) {
    if (!root?.isConnected || document.hidden) return;
    const request = ++generation;
    const context = location.href;
    const current = () => request === generation && root.isConnected && !document.hidden && context === location.href;
    try {
      const response = await fetch('/activity/summary', {
        cache: 'no-store', mode: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(15000)
      });
      if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== 'text/html') {
        throw new Error('Invalid response');
      }
      const template = document.createElement('template');
      template.innerHTML = await response.text();
      if (!current()) return;
      const next = template.content.firstElementChild;
      const stamp = next?.dataset.asOf;
      if (template.content.childElementCount !== 1 || !next?.matches('section#sync-summary[data-coverage]') ||
          !['true', 'false'].includes(next.dataset.writesPaused) || !next.dataset.writeMode ||
          !next.dataset.syncEffect || !next.dataset.decisionEffect ||
          !next.querySelector('.freshness') || !next.querySelector('.refresh-error') ||
          next.querySelector(':not(div,span,strong,time,small,p)') ||
          !/(?:Z|\+00:00)$/.test(stamp) || !Number.isFinite(Date.parse(stamp))) {
        throw new Error('Invalid summary');
      }
      if (Date.parse(stamp) < Date.parse(root.dataset.asOf)) return;
      if (next.dataset.writesPaused !== root.dataset.writesPaused) explainWrites(next.dataset);
      root.replaceWith(next);
    } catch {
      if (current()) root.querySelector('.refresh-error').hidden = false;
    }
  }

  const drafts = new Set();
  let submitting = null;
  function beforeLeave(event) {
    const otherDraft = [...drafts].some(form => form !== submitting);
    submitting = null;
    if (otherDraft) {
      event.preventDefault();
      event.returnValue = true;
    }
  }

  function guardDecision(form) {
    const fields = [...form.querySelectorAll('[data-original],input[type=radio]')];
    const checkable = input => ['checkbox', 'radio'].includes(input.type);
    const original = input => input.dataset.original ?? String(input.defaultChecked);
    function check() {
      const changed = fields.some(input =>
        (checkable(input) ? String(input.checked) : input.value) !== original(input));
      if (changed) drafts.add(form);
      else drafts.delete(form);
      if (drafts.size) window.addEventListener('beforeunload', beforeLeave);
      else window.removeEventListener('beforeunload', beforeLeave);
    }

    form.addEventListener('input', check);
    form.addEventListener('change', check);
    form.addEventListener('submit', event => {
      if (!event.defaultPrevented) submitting = form;
    });
    form.addEventListener('reset', event => {
      // On a validation response the HTML defaults contain the attempted edit.
      event.preventDefault();
      for (const input of fields) {
        if (checkable(input)) input.checked = original(input) === 'true';
        else input.value = original(input);
        input.removeAttribute('aria-invalid');
        input.removeAttribute('aria-describedby');
      }
      for (const message of form.querySelectorAll('.field-error,[role=alert]')) message.hidden = true;
      check();
    });
    window.addEventListener('pageshow', check);
    check();
  }

  function focusSelection() {
    const selected = document.getElementById(location.hash.slice(1));
    const target = selected || document.querySelector('[aria-invalid=true],main > [role=alert]');
    if (!target) return;
    const settings = target.closest('details');
    if (settings) settings.open = true;
    target.focus({preventScroll: true});
    target.scrollIntoView({block: target.id.startsWith('row-') ? 'center' : 'start'});
  }

  // Keep only the opaque row anchor in the URL that Back returns to.
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.shiftKey || event.ctrlKey || event.altKey) return;
    const link = event.target.closest('a[data-source-row],a[data-open-action]');
    const row = link?.closest('[id^="row-"]');
    if (row) history.replaceState(null, '', '#' + row.id);
  });
  window.addEventListener('hashchange', focusSelection);
  window.addEventListener('pageshow', event => {
    submitting = null;
    requestAnimationFrame(focusSelection);
    if (event.persisted) refresh();
  });
  matchMedia('(orientation: portrait)').addEventListener('change', () => {
    const active = document.activeElement;
    if (active && active !== document.body) {
      // A tall article can straddle both viewport edges. "nearest" then
      // leaves its heading off-screen even when the article itself has focus.
      const block = active.matches('article:target') ? 'start' : 'nearest';
      requestAnimationFrame(() => {
        if (document.activeElement === active) active.scrollIntoView({block});
      });
    }
  });

  for (const form of document.querySelectorAll('form.decision-form')) guardDecision(form);
  function refresh() {
    if (document.hidden) generation++;
    else syncSummary(document.getElementById('sync-summary'));
  }
  document.addEventListener('visibilitychange', refresh);
  window.setInterval(refresh, 55000);
})();
