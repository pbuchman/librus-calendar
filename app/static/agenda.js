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

  function explainValidationReturn() {
    const invalid = history.state?.validation;
    if (!invalid) return;
    const form = document.getElementById(invalid.id)?.querySelector('form.decision-form');
    // The original 422 already has the attempted values and field-level errors.
    if (form?.querySelector('[role=alert]')) return;
    const note = document.createElement('p');
    note.className = 'error';
    note.setAttribute('role', 'alert');
    note.tabIndex = -1;
    note.textContent = 'Decyzja nie została zapisana. ';
    if (form) {
      const issues = JSON.parse(form.closest('.decisions').dataset.reviewIssues);
      const errors = [];
      for (const input of form.querySelectorAll('.field input')) {
        const message = issues[invalid.fields[input.name]];
        const label = input.closest('label').querySelector('span').textContent;
        if (message) errors.push(label + ' — ' + message);
      }
      note.textContent += 'Poprzedni formularz zawierał błąd. ' + errors.join(' ') + ' ';
      note.textContent += 'Wczytano aktualne dane propozycji bez Twoich zmian.';
    } else {
      note.textContent += 'Tej propozycji nie ma już na tej stronie.';
    }
    (form || document.getElementById('main')).prepend(note);
  }

  function guardDecision(form) {
    const fields = [...form.querySelectorAll('[data-original],input[type=radio]')];
    const checkable = input => ['checkbox', 'radio'].includes(input.type);
    const original = input => input.dataset.original ?? String(input.defaultChecked);
    function check() {
      const choice = form.querySelector('[data-choice-time]');
      if (choice) {
        const selected = form.querySelector('.offer-option input:checked + .option-content strong');
        choice.textContent = selected?.textContent || '';
      }
      const changed = fields.some(input =>
        (checkable(input) ? String(input.checked) : input.value) !== original(input));
      const unsaved = form.querySelector('[data-unsaved]');
      if (unsaved) unsaved.hidden = !changed;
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
      if (history.state?.validation?.id === form.closest('.proposal').id) {
        history.replaceState({departure:history.state.departure}, '');
      }
      check();
    });
    window.addEventListener('pageshow', check);
    check();
  }

  function focusSelection(traversal) {
    const point = traversal && history.state?.departure;
    if (point && restoreDeparture(point)) return;
    // If the link disappeared, prefer the original fragment to the start of the panel.
    const anchor = location.hash.slice(1);
    const target = document.getElementById(anchor) ||
      document.querySelector('[aria-invalid=true], main > [role=alert], .decision-form [role=alert][tabindex]:not([hidden])') ||
      ((point?.id || anchor.startsWith('decision-')) && document.getElementById('main'));
    if (!target) return;
    const settings = target.closest('details');
    if (settings) settings.open = true;
    target.focus({preventScroll: true});
    // On a rejected edit, show the explanation and the field together
    // if possible. In a short window keep the field label and error.
    const field = target.closest('.field');
    const warning = target.form?.querySelector('[role=alert]');
    if (field && warning) {
      const span = field.getBoundingClientRect().bottom - warning.getBoundingClientRect().top;
      if (span + 2 * focusInset <= innerHeight && !(window.visualViewport?.scale > 1)) {
        placeInView(warning, focusInset);
      } else field.scrollIntoView({block:'start'});
      return;
    }
    target.scrollIntoView({block: target.id.startsWith('row-') ? 'center' : 'start'});
  }

  // A fragment marks where reading started, not where the reader left.
  // Scope the return position to this one history entry. Never store a URL,
  // label, draft, or material text. Stable IDs survive list reordering.
  document.addEventListener('click', event => {
    if (event.defaultPrevented || event.button || event.metaKey || event.shiftKey || event.ctrlKey || event.altKey) return;
    const link = event.target.closest('a[href]');
    if (!link || link.target || link.hasAttribute('download') || link.origin !== location.origin ||
        link.href === location.href) return;
    const anchor = link.matches('[data-source-row],[data-open-action]')
      ? link.closest('[id^="row-"]') : link.closest('.proposal[id]');
    const departure = link.id ? {id:link.id, top:link.getBoundingClientRect().top} : null;
    history.replaceState({...history.state, departure}, '', anchor ? '#' + anchor.id : location.href);
  });

  // Six pixels for the outline plus one for fractional scroll rounding.
  const focusInset = 7;

  // Inspect the destination once, after navigation, so manual pans stay put.
  // A native picker can reveal only its active segment even at normal scale
  // or with page zoom, leaving the label and focus outline clipped.
  function revealKeyboardTarget(event) {
    const view = window.visualViewport;
    if (!view) return;
    requestAnimationFrame(() => {
      const target = document.activeElement;
      if (event.defaultPrevented || !target?.matches('a[href], button, summary, input, select')) return;
      if (view.scale <= 1 && !target.matches('input[type=date], input[type=time], .actions button')) return;
      const style = getComputedStyle(target);
      const inset = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
      const context = target.closest('label') || target;
      const box = context.getBoundingClientRect();
      const wide = box.width + 2 * inset > view.width;
      const tall = box.height + 2 * inset > view.height;
      const clippedX = box.left - inset < view.offsetLeft || box.right + inset > view.offsetLeft + view.width;
      const clippedY = box.top - inset < view.offsetTop || box.bottom + inset > view.offsetTop + view.height;
      if (!clippedX && !clippedY) return;

      // A long field or row needs its beginning. A wide button needs its
      // centered label. Neither has to fit across the whole viewport.
      if (target !== context && (tall || (wide && target.type === 'radio'))) {
        // The date sits beside the radio even if the description spans screens.
        target.scrollIntoView({inline:'start', block:'center', behavior:'instant'});
        return;
      }
      // Use the nearest edge for small targets. Chrome can clip the leading
      // outline of large targets when it rounds a nearest-edge scroll.
      let inline = box.width > view.width / 2 ? 'start' : 'nearest';
      if (wide && (style.textAlign === 'center' || target.matches('.filters a'))) inline = 'center';
      context.scrollIntoView({inline, block:tall ? 'start' : 'nearest', behavior:'instant'});
    });
  }

  // Tab can move between segments of a native picker without a new focusin.
  document.addEventListener('keydown', event => {
    if (event.key === 'Tab' || (event.key.startsWith('Arrow') && event.target.matches('input[type=radio]'))) {
      revealKeyboardTarget(event);
    }
  });
  // Expanding settings by keyboard moves its summary into a full-width row.
  document.addEventListener('click', event => {
    const summary = event.target.closest('.technical details > summary');
    if (summary) {
      // Closing a long table can make the browser restore a scroll position
      // from its previous collapse. Anchor this toggle, not later reading.
      const top = summary.getBoundingClientRect().top;
      requestAnimationFrame(() => {
        if (!event.defaultPrevented && document.activeElement === summary) placeInView(summary, top);
      });
    }
    if (event.detail === 0 && event.target.matches('summary:focus-visible')) revealKeyboardTarget(event);
  });

  function placeInView(target, top, button) {
    const box = target.getBoundingClientRect();
    if (!box.height) return;
    // Keep the group together when it fits. Otherwise show the operation
    // that was actually in view, never an old focus left behind by a scroll.
    const zoomed = window.visualViewport?.scale > 1;
    if (button && (zoomed || box.height + 2 * focusInset > innerHeight)) {
      button.scrollIntoView({inline:'center', block:'center', behavior:'instant'});
      return;
    }
    if (zoomed && target.matches?.('.decisions .actions')) {
      target.scrollIntoView({inline:'start', block:'center', behavior:'instant'});
      return;
    }
    // Oversized sections keep their heading near the top.
    const limit = innerHeight - box.height - focusInset;
    const y = Math.max(focusInset, Math.min(top, limit >= focusInset ? limit : 20));
    window.scrollBy(0, box.top - y);
  }

  function restoreDeparture(point) {
    // Another item may now occupy the same position, even with the same title.
    if (!point.id || !Number.isFinite(point.top)) return false;
    const link = document.getElementById(point.id);
    if (!link?.matches('a[href]')) return false;
    for (let parent = link.closest('details'); parent; parent = parent.parentElement.closest('details')) {
      parent.open = true;
    }
    if (!link.getClientRects().length) return false;
    link.focus({preventScroll:true});
    placeInView(link, point.top);
    return true;
  }
  // Same-document jumps have a history entry too, but no new pageshow.
  window.addEventListener('hashchange', () => focusSelection(true));
  window.addEventListener('pageshow', event => {
    submitting = null;
    const traversal = event.persisted || performance.getEntriesByType('navigation')[0]?.type === 'back_forward';
    requestAnimationFrame(() => focusSelection(traversal));
    if (event.persisted) refresh();
  });

  // Snapshot the old layout. By the time resize fires, a breakpoint may have
  // moved an entire column. A fragment or stale focus is not a reading position.
  let width = innerWidth, height = innerHeight;
  let reading = null;

  // A caret on a paragraph break can have a zero-sized box. Anchor a
  // printed character close to the reading line without changing selection.
  function readingCharacter(hit, x, y) {
    const caret = document.caretPositionFromPoint?.(x, y);
    const node = caret?.offsetNode;
    if (node?.nodeType !== Node.TEXT_NODE || !hit.contains(node)) return null;
    const range = document.createRange();
    const previous = node.data.slice(0, caret.offset).trimEnd().length - 1;
    const next = node.length - node.data.slice(caret.offset).trimStart().length;
    for (const offset of [next, previous]) {
      if (offset < 0 || offset >= node.length) continue;
      range.setStart(node, offset);
      range.setEnd(node, offset + 1);
      const box = range.getBoundingClientRect();
      if (box.width && box.top < height && box.bottom > 0) return range;
    }
    return null;
  }

  // The only visible operations may belong to a card that ends above
  // the middle of the screen. Keep their subject and buttons together.
  function decisionPoint(list) {
    const column = list.getBoundingClientRect();
    const x = column.left + column.width / 3;
    const y = height / 2;
    const hit = document.elementFromPoint(x, y);
    for (const point of [hit, document.elementFromPoint(x, 1), document.elementFromPoint(x, height - 1)]) {
      const actions = point?.closest('.proposal')?.querySelector('.actions');
      if (!actions) continue;
      const first = actions.querySelector('button').getBoundingClientRect();
      const last = actions.querySelector('button:last-of-type').getBoundingClientRect();
      if (first.top + first.height / 2 < height && last.bottom - last.height / 2 > 0) return actions;
    }
    const card = hit?.closest('.proposal');
    if (!card) return null;
    const step = hit.closest('label, summary, .proposal-heading, .decision-effect');
    if (step) return step;
    // A gap between grid rows belongs to the form itself. Anchoring its
    // top would discard the field the reader was just editing.
    if (hit.matches('form, fieldset, .form-grid')) {
      let nearest, distance = Infinity;
      for (const label of hit.querySelectorAll('label')) {
        const box = label.getBoundingClientRect();
        if (!box.height || box.top >= height || box.bottom <= 0) continue;
        const gap = Math.max(y - box.bottom, box.top - y, 0);
        if (gap < distance) {
          nearest = label;
          distance = gap;
        }
      }
      if (nearest) return nearest;
    }
    const text = readingCharacter(hit, x, y);
    if (text) return text;
    return hit.getBoundingClientRect().height <= height ? hit : card;
  }

  function readingPoint(active) {
    if (active && active !== document.body) {
      const box = active.getBoundingClientRect();
      // Includes native picker buttons, whose input need not match :focus-visible.
      if (box.height && box.top < height && box.bottom > 0 &&
          (box.top >= 0 || active.matches('a,button,summary,input,select,textarea'))) {
        return active.closest('.decision-form :is(.field, .checkbox)') || active;
      }
    }
    if (!scrollY) return null;
    const decisions = document.querySelector('.decisions');
    if (decisions) return decisionPoint(decisions);
    // Keep a point near the top of the column being read, including the list
    // below a detail that will move to the other column in landscape.
    const y = Math.min(120, height / 3);
    let pane = active?.closest('.results, #detail, #directory') || document.getElementById('detail');
    if (!pane) return null;
    if (pane.id === 'detail') {
      const directory = document.getElementById('directory');
      const detail = pane.getBoundingClientRect();
      // A clipped short material can still be visible beside the first rows.
      if (directory && (detail.bottom < y ||
          (detail.top < 0 && detail.height <= height && directory.getBoundingClientRect().top <= y))) {
        pane = directory;
      }
    }
    const box = pane.getBoundingClientRect();
    const x = box.left + box.width / 2;
    const hit = document.elementFromPoint(x, y);
    if (!hit || !pane.contains(hit)) return null;
    const row = hit.closest('[data-source-row], [data-run-row], .related li');
    if (row) return row;
    const text = readingCharacter(hit, x, y);
    if (text) return text;
    return hit.getBoundingClientRect().height <= height ? hit : null;
  }

  function rememberPosition() {
    // Ignore automatic scroll adjustments from the new layout until restored.
    if (width !== innerWidth || height !== innerHeight) return;
    const point = readingPoint(document.activeElement);
    const button = point?.matches?.('.actions button') ? point : null;
    const target = button?.closest('.actions') || point;
    reading = target && {target, button, top:target.getBoundingClientRect().top, scroll:scrollY};
  }
  document.addEventListener('focusin', rememberPosition);
  document.addEventListener('focusout', rememberPosition);
  window.addEventListener('scroll', () => {
    // Our own adjustment must not reselect a now-visible old focus on the next turn.
    if (scrollY !== reading?.scroll) rememberPosition();
  }, {passive:true});
  window.addEventListener('resize', () => {
    if (width === innerWidth && height === innerHeight) return;
    width = innerWidth;
    height = innerHeight;
    if (reading) {
      placeInView(reading.target, reading.top, reading.button);
      reading.scroll = scrollY;
    }
  });

  explainValidationReturn();
  for (const form of document.querySelectorAll('form.decision-form')) guardDecision(form);

  // The queue can already be scrolled when this deferred script starts.
  // Capture that position after the forms have settled, before the first resize.
  rememberPosition();

  function refresh() {
    if (document.hidden) generation++;
    else syncSummary(document.getElementById('sync-summary'));
  }
  document.addEventListener('visibilitychange', refresh);
  window.setInterval(refresh, 55000);
})();
