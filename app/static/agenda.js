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
    const anchor = location.hash.slice(1);
    const target = document.getElementById(anchor) || document.querySelector('[aria-invalid=true],main > [role=alert]') ||
      (anchor.startsWith('decision-') && document.getElementById('main'));
    if (!target) return;
    const settings = target.closest('details');
    if (settings) settings.open = true;
    target.focus({preventScroll: true});
    target.scrollIntoView({block: target.id.startsWith('row-') ? 'center' : 'start'});
  }

  // A fragment marks where reading started, not where the reader left.
  // Scope the return position to this one history entry. Never store a URL,
  // label, draft, or material text. Stable IDs survive list reordering.
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.shiftKey || event.ctrlKey || event.altKey) return;
    const link = event.target.closest('a[href]');
    if (!link || link.target || link.hasAttribute('download') || link.origin !== location.origin ||
        (link.pathname === location.pathname && link.search === location.search && link.hash)) return;
    const anchor = link.matches('[data-source-row],[data-open-action]')
      ? link.closest('[id^="row-"]') : link.closest('.proposal[id]');
    const departure = link.id ? {id:link.id, top:link.getBoundingClientRect().top} : null;
    history.replaceState({departure}, '', anchor ? '#' + anchor.id : location.href);
  });

  function restoreDeparture() {
    const point = history.state?.departure;
    // A different decision can now occupy the old index, even with the same title.
    // If the link is gone, use the card fragment or the start of the queue.
    if (!point?.id || !Number.isFinite(point.top)) return false;
    const link = document.getElementById(point.id);
    if (!link?.matches('a[href]')) return false;
    for (let parent = link.closest('details'); parent; parent = parent.parentElement.closest('details')) {
      parent.open = true;
    }
    if (!link.getClientRects().length) return false;
    link.focus({preventScroll:true});
    const box = link.getBoundingClientRect();
    const y = Math.max(6, Math.min(point.top, innerHeight - box.height - 6));
    window.scrollBy(0, box.top - y);
    return true;
  }
  window.addEventListener('hashchange', focusSelection);
  window.addEventListener('pageshow', event => {
    submitting = null;
    const traversal = event.persisted || performance.getEntriesByType('navigation')[0]?.type === 'back_forward';
    requestAnimationFrame(() => {
      if (!traversal || !restoreDeparture()) focusSelection();
    });
    if (event.persisted) refresh();
  });

  const portrait = matchMedia('(orientation: portrait)');
  let wasPortrait = portrait.matches;
  let resizing = false;
  window.addEventListener('resize', () => {
    if (resizing) return;
    resizing = true;
    requestAnimationFrame(() => {
      resizing = false;
      const turned = portrait.matches !== wasPortrait;
      wasPortrait = portrait.matches;
      const active = document.activeElement;
      if (!active || active === document.body) return;
      // A tall article straddling both edges needs its heading after rotation.
      if (turned && active.matches('article:target')) active.scrollIntoView({block:'start'});
      else if (turned || active.matches(':is(a,button,summary,input,select,textarea):focus-visible')) {
        const box = active.getBoundingClientRect();
        if (box.top < 6 || box.bottom > innerHeight - 6 || box.left < 6 || box.right > innerWidth - 6) {
          active.scrollIntoView({block:'nearest', inline:'nearest'});
        }
      }
    });
  });

  for (const form of document.querySelectorAll('form.decision-form')) guardDecision(form);
  function refresh() {
    if (document.hidden) generation++;
    else syncSummary(document.getElementById('sync-summary'));
  }
  document.addEventListener('visibilitychange', refresh);
  window.setInterval(refresh, 55000);
})();
