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
          !next.dataset.syncEffect || !next.dataset.decisionEffect || !next.dataset.nextPlanned ||
          !next.querySelector('.freshness') || !next.querySelector('.refresh-error') ||
          next.querySelector(':not(div,span,strong,time,small,p)') ||
          !/(?:Z|\+00:00)$/.test(stamp) || !Number.isFinite(Date.parse(stamp))) {
        throw new Error('Invalid summary');
      }
      if (Date.parse(stamp) < Date.parse(root.dataset.asOf)) return;
      if (next.dataset.writesPaused !== root.dataset.writesPaused) explainWrites(next.dataset);
      document.getElementById('next-planned').textContent = next.dataset.nextPlanned;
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
    const target = document.getElementById(point?.id === 'priority-open' ? 'main' : anchor) ||
      document.querySelector('[aria-invalid=true], main > [role=alert], .decision-form [role=alert][tabindex]:not([hidden])') ||
      ((point?.id || anchor.startsWith('decision-')) && document.getElementById('main'));
    if (!target) return;
    // A native fragment may already have focused its section. Do not steal focus
    // back from a control the reader reached before hashchange or the next frame.
    if (document.body.dataset.section === 'evaluation' && document.activeElement !== target &&
        target.contains(document.activeElement)) return;
    const settings = target.closest('details');
    if (settings) settings.open = true;
    target.focus({preventScroll: true});
    // On a rejected edit, show the explanation and the field together
    // if possible. In a short window keep the field label and error.
    const field = target.closest('.field');
    const warning = target.form?.querySelector('[role=alert]');
    if (field && warning) {
      const span = field.getBoundingClientRect().bottom - warning.getBoundingClientRect().top;
      const frame = viewport(warning);
      if (span + 2 * focusInset <= frame.bottom - frame.top && !(window.visualViewport?.scale > 1)) {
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
    if (link.id === 'priority-open') departure.decision = link.hash.slice(1);
    history.replaceState({...history.state, departure}, '', anchor ? '#' + anchor.id : location.href);
  });

  // Six pixels for the outline plus one for fractional scroll rounding.
  const focusInset = 7;

  // Match the reading frame used by review-position.js before this script loads.
  function viewport(target) {
    const view = window.visualViewport;
    const left = view?.offsetLeft || 0, top = view?.offsetTop || 0;
    const right = left + (view?.width || innerWidth);
    let bottom = top + (view?.height || innerHeight);
    const nav = document.querySelector('.app-nav');
    const box = nav?.getBoundingClientRect();
    if (box && !(target instanceof Node && nav.contains(target)) && box.left < right && box.right > left &&
        box.top < bottom && box.bottom >= bottom - 1) {
      const style = getComputedStyle(nav);
      if (style.position === 'sticky' && style.insetBlockEnd !== 'auto') bottom = Math.max(top, box.top);
    }
    return {left, top, right, bottom};
  }

  // Inspect the destination once, after navigation, so manual pans stay put.
  // A native picker can reveal only its active segment even at normal scale
  // or with page zoom, leaving the label and focus outline clipped.
  function revealKeyboardTarget(event) {
    const view = window.visualViewport;
    if (!view) return;
    requestAnimationFrame(() => {
      const target = document.activeElement;
      if (event.defaultPrevented || !target?.matches('a[href], button, summary, input, select')) return;
      const frame = viewport(target);
      const hasBar = frame.bottom < view.offsetTop + view.height;
      if (view.scale <= 1 && !hasBar && !target.matches('input[type=date], input[type=time], .actions button')) return;
      const style = getComputedStyle(target);
      const inset = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
      const context = target.closest('label') || target;
      const box = context.getBoundingClientRect();
      const wide = box.width + 2 * inset > frame.right - frame.left;
      const tall = box.height + 2 * inset > frame.bottom - frame.top;
      const clippedX = box.left - inset < frame.left || box.right + inset > frame.right;
      const clippedY = box.top - inset < frame.top || box.bottom + inset > frame.bottom;
      if (!clippedX && !clippedY) return;
      if (hasBar && view.scale <= 1 && !tall && !clippedX) {
        placeInView(context, box.top);
        return;
      }

      // A long field or row needs its beginning. A wide button needs its
      // centered label. Neither has to fit across the whole viewport.
      if (target !== context && (tall || (wide && target.type === 'radio'))) {
        // The date sits beside the radio even if the description spans screens.
        target.scrollIntoView({inline:'start', block:'center', behavior:'instant'});
        return;
      }
      // Use the nearest edge for small targets. Chrome can clip the leading
      // outline of large targets when it rounds a nearest-edge scroll.
      let inline = box.width > (frame.right - frame.left) / 2 ? 'start' : 'nearest';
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

  function placeInView(target, top) {
    const box = target.getBoundingClientRect();
    if (!box.height) return;
    // Oversized sections keep their heading near the top.
    const frame = viewport(target);
    const inset = frame.top + focusInset;
    const limit = frame.bottom - box.height - focusInset;
    const y = Math.max(inset, Math.min(top, limit >= inset ? limit : frame.top + 20));
    window.scrollBy(0, box.top - y);
  }

  function restoreDeparture(point) {
    // Another item may now occupy the same position, even with the same title.
    if (!point.id || !Number.isFinite(point.top)) return false;
    const link = document.getElementById(point.id);
    if (!link?.matches('a[href]')) return false;
    // The highlight can show another decision. The card anchor also stays the
    // same for an offer whose earliest available option changed.
    if (point.id === 'priority-open' && (!point.decision || link.hash.slice(1) !== point.decision)) return false;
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

  function readingPoint(active) {
    if (active && active !== document.body) {
      const frame = viewport(active);
      const box = active.getBoundingClientRect();
      // Includes native picker buttons, whose input need not match :focus-visible.
      if (box.height && box.top < frame.bottom && box.bottom > frame.top &&
          (box.top >= frame.top || active.matches('a,button,summary,input,select,textarea'))) {
        return active;
      }
    }
    if (!scrollY) return null;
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
    const target = readingPoint(document.activeElement);
    reading = target && {target, top:target.getBoundingClientRect().top, scroll:scrollY};
  }

  // The decision queue tracks its own position from the first paint.
  if (document.body.dataset.section !== 'review') {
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
        placeInView(reading.target, reading.top);
        reading.scroll = scrollY;
      }
    });
    rememberPosition();
  }

  explainValidationReturn();
  for (const form of document.querySelectorAll('form.decision-form')) guardDecision(form);

  function refresh() {
    if (document.hidden) generation++;
    else syncSummary(document.getElementById('sync-summary'));
  }
  document.addEventListener('visibilitychange', refresh);
  window.setInterval(refresh, 55000);
})();
