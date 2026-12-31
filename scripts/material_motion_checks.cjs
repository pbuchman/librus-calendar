const assert = require('node:assert/strict');

async function materialMotion(page, control) {
  const evidence = {};
  const measure = () => control.evaluate(el => {
    const style = getComputedStyle(el);
    const bounds = el.getBoundingClientRect();
    const outlineWidth = parseFloat(style.outlineWidth);
    const outlineOffset = parseFloat(style.outlineOffset);
    const margin = outlineWidth + outlineOffset;
    return {
      reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
      radius: style.borderTopLeftRadius,
      transition: style.transitionProperty,
      duration: style.transitionDuration,
      focus: el === document.activeElement && el.matches(':focus-visible'),
      outlineWidth, outlineOffset, outlineStyle: style.outlineStyle,
      ringFits: bounds.left >= margin && bounds.right + margin <= innerWidth &&
        bounds.top >= margin && bounds.bottom + margin <= innerHeight,
      active: el.matches(':active'),
    };
  });
  try {
    for (const mode of ['no-preference', 'reduce']) {
      const reduced = mode === 'reduce';
      await page.emulateMedia({reducedMotion: mode});
      await control.scrollIntoViewIfNeeded();
      await control.focus();
      await page.keyboard.press('Shift+Tab');
      await page.keyboard.press('Tab');
      const idle = await measure();
      assert.equal(idle.reduced, reduced);
      assert.ok(idle.focus && idle.outlineStyle !== 'none' && idle.outlineWidth >= 3 &&
        idle.outlineOffset >= 3 && idle.ringFits, JSON.stringify(idle));
      const durations = idle.duration.split(',').map(duration => {
        const time = duration.trim();
        return parseFloat(time) * (time.endsWith('ms') ? 1 : 1000);
      });
      if (reduced) {
        assert.ok(idle.transition === 'none' || Math.max(...durations) === 0, JSON.stringify(idle));
      } else {
        const properties = idle.transition.split(',').map(property => property.trim());
        const index = properties.findIndex(property => property === 'border-radius' || property === 'all');
        assert.ok(index >= 0, JSON.stringify(idle));
        const duration = durations[index % durations.length];
        assert.ok(duration > 0 && duration <= 300, JSON.stringify(idle));
      }

      const bounds = await control.boundingBox();
      await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + bounds.height / 2);
      await page.mouse.down();
      try {
        await control.evaluate(async el => {
          await new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
          await Promise.all(el.getAnimations().map(animation => animation.finished));
        });
        const pressed = await measure();
        assert.ok(pressed.active, JSON.stringify(pressed));
        assert.equal(pressed.radius === idle.radius, reduced, JSON.stringify({idle, pressed}));
        evidence[mode] = {idle, pressed};
      } finally {
        // Release outside the button so the focus probe cannot submit a form.
        await page.mouse.move(1, 1);
        await page.mouse.up();
      }
    }
  } finally {
    await page.emulateMedia({reducedMotion: 'reduce'});
  }
  return evidence;
}

module.exports = {materialMotion};
