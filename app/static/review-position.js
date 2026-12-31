// The queue can be read before the deferred script loads. Keep a single
// position through loading, manual pans and subsequent layout changes.
(() => {
  'use strict';

  // A failed POST renders the queue with its draft. Make a reload or
  // history traversal a read of that queue before any links can be used.
  const {reviewOffset, validation} = document.currentScript.dataset;
  if (reviewOffset !== undefined) {
    const url = reviewOffset === '0' ? '/review' : '/review?offset=' + reviewOffset;
    history.replaceState({validation:JSON.parse(validation)}, '', url);
  }

  const view = window.visualViewport;
  const focusInset = 7;
  let width = innerWidth, height = innerHeight, anchor;
  let loading = true;

  // Rects and elementFromPoint use layout coordinates. Under pinch zoom the
  // bottom bar may cover part of the visual viewport or lie outside it.
  function viewport(target) {
    const left = view?.offsetLeft || 0, top = view?.offsetTop || 0;
    const right = left + (view?.width || innerWidth);
    let bottom = top + (view?.height || innerHeight);
    const nav = document.querySelector('.app-nav');
    const box = nav?.getBoundingClientRect();
    if (box && !nav.contains(target || null) && box.left < right && box.right > left &&
        box.top < bottom && box.bottom >= bottom - 1) {
      const style = getComputedStyle(nav);
      if (style.position === 'sticky' && style.insetBlockEnd !== 'auto') bottom = Math.max(top, box.top);
    }
    return {left, top, right, bottom};
  }

  function readable(button, frame) {
    const label = document.createRange();
    label.selectNodeContents(button);
    const box = label.getBoundingClientRect();
    return box.height && box.top >= frame.top && box.bottom <= frame.bottom &&
      box.left >= frame.left && box.right <= frame.right;
  }

  function visiblePoint() {
    const frame = viewport();
    const visible = (box, bounds=frame) => box.height && box.width && bounds.top < bounds.bottom &&
      box.top < bounds.bottom && box.bottom > bounds.top && box.left < bounds.right && box.right > bounds.left;
    const active = document.activeElement;
    if (active && active !== document.body) {
      const box = active.getBoundingClientRect();
      const bounds = active.closest('.app-nav') ? viewport(active) : frame;
      if (visible(box, bounds) && (box.top >= bounds.top || active.matches('a,button,summary,input,select,textarea')) &&
          (!active.matches('.actions button') || readable(active, bounds))) {
        return active.closest('.decision-form :is(.field, .checkbox)') || active;
      }
    }

    const list = document.querySelector('.decisions');
    if (!list || frame.bottom - frame.top < 2 || !(view?.pageTop ?? scrollY)) return null;
    const column = list.getBoundingClientRect();
    const zoomed = view?.scale > 1;
    const x = zoomed ? (Math.max(frame.left,column.left) + Math.min(frame.right,column.right)) / 2 :
      column.left + column.width / 3;
    const y = (frame.top + frame.bottom) / 2;
    const hit = document.elementFromPoint(x, y);
    // At normal scale the only actions may be in a strip above the next
    // heading. Under zoom, keep the field at the actual reading point.
    if (!zoomed) {
      for (const point of [hit, document.elementFromPoint(x, frame.top + 1), document.elementFromPoint(x, frame.bottom - 1)]) {
        const actions = point?.closest('.proposal')?.querySelector('.actions');
        if (!actions) continue;
        for (const button of actions.querySelectorAll('button')) {
          const box = button.getBoundingClientRect();
          const middle = box.top + box.height / 2;
          if (box.height && middle > frame.top && middle < frame.bottom) return actions;
        }
      }
    }
    const card = hit?.closest('.proposal');
    if (!card) return null;
    const step = hit.closest('label, summary, .proposal-heading, .decision-effect');
    if (step) return step;
    // A gap between grid rows belongs to the form, not the nearest field.
    if (hit.matches('form, fieldset, .form-grid')) {
      let nearest, distance = Infinity;
      for (const label of hit.querySelectorAll('label')) {
        const box = label.getBoundingClientRect();
        if (!visible(box)) continue;
        const gap = Math.hypot(Math.max(y - box.bottom, box.top - y, 0), Math.max(x - box.right, box.left - x, 0));
        if (gap < distance) {
          nearest = label;
          distance = gap;
        }
      }
      if (nearest) return nearest;
    }
    const caret = document.caretPositionFromPoint?.(x, y);
    const node = caret?.offsetNode;
    if (node?.nodeType === Node.TEXT_NODE && node.length && hit.contains(node)) {
      const text = document.createRange();
      const index = Math.min(caret.offset, node.length - 1);
      text.setStart(node, index);
      text.setEnd(node, index + 1);
      if (visible(text.getBoundingClientRect())) return text;
    }
    return hit.getBoundingClientRect().height <= frame.bottom - frame.top ? hit : card;
  }

  function position() {
    return {x:view?.pageLeft ?? scrollX, y:view?.pageTop ?? scrollY, scale:view?.scale ?? 1};
  }

  function remember() {
    if (width !== innerWidth || height !== innerHeight) return;
    const point = visiblePoint();
    const button = point?.matches?.('.actions button') ? point : null;
    const target = button?.closest('.actions') || point;
    anchor = target && {target, button, top:target.getBoundingClientRect().top, ...position()};
  }

  function moved() {
    const {x,y,scale} = position();
    if (x !== anchor?.x || y !== anchor?.y || scale !== anchor?.scale) remember();
  }

  function restore() {
    if (width === innerWidth && height === innerHeight) return;
    width = innerWidth;
    height = innerHeight;
    if (!anchor) return;
    const {target,button} = anchor;
    const box = target.getBoundingClientRect();
    if (!box.height) return;
    const element = target instanceof Range ? target.startContainer.parentElement : target;
    const frame = viewport(element);
    if (view?.scale > 1) {
      if (target instanceof Range) {
        // A text fragment has no scrollIntoView. Center the reading point.
        window.scrollBy(box.left + box.width/2 - (frame.left + frame.right)/2,
                        box.top + box.height/2 - (frame.top + frame.bottom)/2);
      } else {
        (button || target).scrollIntoView({inline:button ? 'center' : 'start', block:'center', behavior:'instant'});
      }
      // Near a card edge, centering can also bring a neighbor's actions
      // back. Keep the visible area within the card when it is tall enough.
      const current = viewport(element);
      const card = element.closest('.proposal')?.getBoundingClientRect();
      if (card && card.height >= current.bottom - current.top) {
        const top = card.top - current.top;
        const bottom = card.bottom - current.bottom;
        window.scrollBy(0, Math.max(top, Math.min(0, bottom)));
      }
    } else if (button && box.height + 2 * focusInset > frame.bottom - frame.top) {
      button.scrollIntoView({inline:'center', block:'center', behavior:'instant'});
    } else {
      const inset = frame.top + focusInset;
      const limit = frame.bottom - box.height - focusInset;
      const top = Math.max(inset, Math.min(anchor.top, limit >= inset ? limit : frame.top + 20));
      window.scrollBy(0, box.top - top);
    }
    // Ignore the scroll events generated by this adjustment.
    Object.assign(anchor, position());
  }

  // A manual scroll can leave keyboard focus on a button far outside
  // the visible area. Keep Tab navigation intact, but never submit that
  // unseen operation on Enter or Space (Space activates on key release).
  function guardActivation(event) {
    if (!['Enter', ' '].includes(event.key) || !event.target.matches('.decision-form .actions button')) return;
    if (!readable(event.target, viewport(event.target))) event.preventDefault();
  }
  document.addEventListener('keydown', guardActivation);
  document.addEventListener('keyup', guardActivation);

  document.addEventListener('focusin', event => {
    remember();
    // Until the deferred keyboard handler takes over, Chrome may show
    // only the left edge of a wide button under pinch zoom.
    const button = event.target;
    if (loading && view?.scale > 1 && button.matches('.actions button:focus-visible')) {
      requestAnimationFrame(() => {
        if (document.activeElement === button) {
          button.scrollIntoView({inline:'center', block:'center', behavior:'instant'});
        }
      });
    }
  });
  document.addEventListener('focusout', remember);
  window.addEventListener('scroll', moved, {passive:true});
  view?.addEventListener('scroll', moved, {passive:true});
  view?.addEventListener('resize', moved);
  window.addEventListener('resize', restore);
  document.addEventListener('DOMContentLoaded', () => {
    loading = false;
    restore();
    if (!anchor) remember();
  }, {once:true});
})();
