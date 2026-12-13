// Install before the first form can be scrolled. A deferred script cannot
// reconstruct an earlier layout after the browser has already rotated.
(() => {
  'use strict';

  // A failed POST renders the queue with its draft. Make a reload or
  // history traversal a read of that queue before any links can be used.
  const {reviewOffset, validation} = document.currentScript.dataset;
  if (reviewOffset !== undefined) {
    const url = reviewOffset === '0' ? '/review' : '/review?offset=' + reviewOffset;
    history.replaceState({validation:JSON.parse(validation)}, '', url);
  }

  const loading = new AbortController();
  const options = {signal:loading.signal, passive:true};
  const focusInset = 7;
  let width = innerWidth, height = innerHeight, anchor;

  function visiblePoint() {
    const list = document.querySelector('.decisions');
    if (!list) return null;
    const active = document.activeElement;
    if (list.contains(active) && active.matches('a, button, summary, input, select, textarea')) {
      const box = active.getBoundingClientRect();
      if (box.height && box.top < height && box.bottom > 0) {
        return active.closest('.field, .checkbox') || active;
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
    const point = visiblePoint();
    const button = point?.matches('.actions button') ? point : null;
    const target = button?.closest('.actions') || point;
    anchor = target && {target, button, top:target.getBoundingClientRect().top, scroll:scrollY};
  }

  function restore() {
    if (width === innerWidth && height === innerHeight) return;
    width = innerWidth;
    height = innerHeight;
    if (!anchor) return;
    const box = anchor.target.getBoundingClientRect();
    if (!box.height) return;
    const zoomed = window.visualViewport?.scale > 1;
    if ((anchor.button && box.height + 2 * focusInset > height) || (zoomed && anchor.target.matches('.actions'))) {
      const target = anchor.button || anchor.target;
      target.scrollIntoView({inline:anchor.button ? 'center' : 'start', block:'center', behavior:'instant'});
      anchor.scroll = scrollY;
      return;
    }
    const top = Math.max(focusInset, Math.min(anchor.top, height - box.height - focusInset));
    window.scrollBy(0, box.top - top);
    anchor.scroll = scrollY;
  }

  // A manual scroll can leave keyboard focus on a button far outside
  // the visible area. Keep Tab navigation intact, but never submit that
  // unseen operation on Enter or Space (Space activates on key release).
  function guardActivation(event) {
    if (!['Enter', ' '].includes(event.key) || !event.target.matches('.decision-form .actions button')) return;
    const view = window.visualViewport;
    const label = document.createRange();
    label.selectNodeContents(event.target);
    const box = label.getBoundingClientRect();
    const left = view?.offsetLeft || 0, top = view?.offsetTop || 0;
    if (!box.height || box.top < top || box.bottom > top + (view?.height || innerHeight) ||
        box.left < left || box.right > left + (view?.width || innerWidth)) event.preventDefault();
  }
  document.addEventListener('keydown', guardActivation);
  document.addEventListener('keyup', guardActivation);

  document.addEventListener('focusin', event => {
    remember();
    // Until the deferred keyboard handler takes over, Chrome may show
    // only the left edge of a wide button under pinch zoom.
    const button = event.target;
    if (window.visualViewport?.scale > 1 && button.matches('.actions button:focus-visible')) {
      requestAnimationFrame(() => {
        if (document.activeElement === button) {
          button.scrollIntoView({inline:'center', block:'center', behavior:'instant'});
        }
      });
    }
  }, options);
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
