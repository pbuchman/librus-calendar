// Install before the first form can be scrolled. A deferred script cannot
// reconstruct an earlier layout after the browser has already rotated.
(() => {
  'use strict';

  const loading = new AbortController();
  const options = {signal:loading.signal, passive:true};
  let width = innerWidth, height = innerHeight, anchor;

  function visiblePoint() {
    const list = document.querySelector('.decisions');
    if (!list) return null;
    const active = document.activeElement;
    if (list.contains(active) && active.matches('a, button, summary, input, select, textarea')) {
      const box = active.getBoundingClientRect();
      if (box.height && box.top < height && box.bottom > 0) {
        return active.closest('.actions, .field, .checkbox') || active;
      }
    }
    const column = list.getBoundingClientRect();
    const x = column.left + column.width / 3;
    const middle = document.elementFromPoint(x, height / 2);
    // The next heading may already be at the center while the only buttons
    // still in view belong to the preceding proposal.
    for (const hit of [middle, document.elementFromPoint(x, 1), document.elementFromPoint(x, height - 1)]) {
      const actions = hit?.closest('.proposal')?.querySelector('.actions');
      if (!actions) continue;
      for (const button of actions.querySelectorAll('button')) {
        const box = button.getBoundingClientRect();
        const y = box.top + box.height / 2;
        if (box.height && y > 0 && y < height) return actions;
      }
    }
    return middle?.closest('.proposal') ? middle : null;
  }

  function remember() {
    if (width !== innerWidth || height !== innerHeight) return;
    const target = visiblePoint();
    anchor = target && {target, top:target.getBoundingClientRect().top, scroll:scrollY};
  }

  function restore() {
    if (width === innerWidth && height === innerHeight) return;
    width = innerWidth;
    height = innerHeight;
    if (!anchor) return;
    const box = anchor.target.getBoundingClientRect();
    if (!box.height) return;
    if (window.visualViewport?.scale > 1 && anchor.target.matches('.actions')) {
      // The visible area can be much smaller than the layout viewport.
      const active = document.activeElement;
      const target = anchor.target.contains(active) ? active : anchor.target;
      target.scrollIntoView({inline:'start', block:'center', behavior:'instant'});
      anchor.scroll = scrollY;
      return;
    }
    const top = Math.max(7, Math.min(anchor.top, height - box.height - 7));
    window.scrollBy(0, box.top - top);
    anchor.scroll = scrollY;
  }

  document.addEventListener('focusin', remember, options);
  document.addEventListener('focusout', remember, options);
  window.addEventListener('scroll', () => {
    if (scrollY !== anchor?.scroll) remember();
  }, options);
  window.addEventListener('resize', restore, options);
  document.addEventListener('DOMContentLoaded', () => {
    // A new layout can be measurable before its resize event is dispatched.
    restore();
    loading.abort();
  }, {once:true});
})();
