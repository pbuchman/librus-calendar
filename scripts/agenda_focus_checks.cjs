// Measure after real keyboard navigation. A locator action would scroll the
// target into view before we could observe the browser's actual position.
const assert = require('node:assert/strict');

function focusedControl() {
  const el = document.activeElement;
  const v = visualViewport;
  const right = v.offsetLeft + v.width, bottom = v.offsetTop + v.height;
  const style = getComputedStyle(el);
  const inset = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
  const rect = el.getBoundingClientRect();
  const wide = rect.width + 2 * inset > v.width;
  const tall = rect.height + 2 * inset > v.height;
  const centered = el.matches('button, .button, .switch');

  // For a control wider than the viewport, check the edges that can fit,
  // plus the centered button text or at least half a viewport of the field.
  const horizontal = wide && centered ? rect.left < v.offsetLeft && rect.right > right :
    rect.left - inset >= v.offsetLeft && (wide ? rect.left + v.width / 2 <= right : rect.right + inset <= right);
  const ring = inset >= 6 && horizontal && rect.top - inset >= v.offsetTop &&
    (tall ? rect.top + v.height / 2 <= bottom : rect.bottom + inset <= bottom);

  const label = el.closest('label');
  const caption = label?.querySelector('.option-content strong, .field > span') || label ||
    el.querySelector('.directory strong') || el;
  const range = document.createRange();
  const nodes = document.createTreeWalker(caption, NodeFilter.SHOW_TEXT);
  const text = [];
  for (let node = nodes.nextNode(); node; node = nodes.nextNode()) {
    if (!node.data.trim()) continue;
    range.setStart(node, node.data.length - node.data.trimStart().length);
    range.setEnd(node, node.data.trimEnd().length);
    for (const box of range.getClientRects()) if (box.width && box.height) text.push(box);
  }
  const readable = box => box.left >= v.offsetLeft && box.top >= v.offsetTop &&
    box.right <= right && box.bottom <= bottom;
  const first = text[0];
  const longRow = el.matches('[data-source-row]') && (wide || tall);
  const name = text.length > 0 && (text.every(readable) ||
    (longRow && first.left >= v.offsetLeft && first.top >= v.offsetTop && first.bottom <= bottom &&
     Math.min(first.right,first.left + v.width / 2) <= right));
  return {control:el.id || el.name || el.tagName, type:el.type || el.tagName, ring, name,
          scale:v.scale, left:rect.left, top:rect.top, right:rect.right, bottom:rect.bottom,
          view:[v.offsetLeft,v.offsetTop,right,bottom]};
}

async function focusChecks({page, visit, size, report}) {
  const initial = page.viewportSize();
  const cdp = await page.context().newCDPSession(page);
  const failures = [];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));

  async function manualPan(key) {
    const target = await page.evaluateHandle(() => document.activeElement);
    const position = () => page.evaluate(() => [visualViewport.pageLeft,visualViewport.pageTop]);
    try {
      const before = await position();
      await page.mouse.move(12,12);
      await page.mouse.wheel(before[0] > 120 ? -430 : 410, key === 'Tab' ? 355 : -355);
      await page.waitForFunction(([x,y]) => visualViewport.pageLeft !== x || visualViewport.pageTop !== y, before);
      await settle();
      const panned = await position();
      await settle();
      assert.deepEqual(await position(), panned);
      assert.ok(await target.evaluate(el => document.activeElement === el));
    } finally {
      await target.dispose();
    }
  }

  try {
    for (const [width,height,path,stop,expected,expandSources] of [
      [1440,900,'/review',18,'all_day'],
      [1280,720,'/sources',14,'filter-substitution'],
      [1210,480,'/sources',14,'filter-substitution'],
      [1280,520,'/review',18,'all_day'],
      [390,844,'/review',18,'all_day'],
      [320,640,'/review',18,'all_day'],
      [844,390,'/review',null,'all_day',true]
    ]) {
      await size(width,height);
      await visit(path);
      await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:2});
      await settle();
      for (const key of ['Tab','Shift+Tab']) {
        const seen = new Set(), missed = [];
        let steps = 0, pans = 0, checks = 0;
        async function press(move) {
          await page.keyboard.press(move);
          await settle();
          const point = await page.evaluate(focusedControl);
          checks++;
          assert.equal(point.scale,2);
          assert.notEqual(point.type,'BODY');
          if (!point.name || !point.ring) missed.push({move,steps,...point});
          return point.control;
        }
        for (;;) {
          assert.ok(++steps < 100, 'Keyboard traversal did not reach its destination');
          const control = await press(key);
          if (key === 'Tab' && steps === stop) assert.equal(control,expected);
          if (expandSources && key === 'Tab' && control === 'SUMMARY' &&
              await page.locator('.evidence > summary:focus').count()) {
            assert.equal(await press('Enter'), control);
          }
          if (!seen.has(control) && (control === expected || control === 'start_time')) {
            await manualPan(key);
            pans++;
          }
          if (control === 'proposal_id') {
            const offer = await page.evaluateHandle(() => document.activeElement.closest('.proposal'));
            const initialChoice = await page.evaluate(() => document.activeElement.value);
            for (const arrow of ['ArrowDown','ArrowUp']) {
              assert.equal(await press(arrow), control);
              assert.ok(await offer.evaluate(el => el.contains(document.activeElement) && document.activeElement.checked));
              assert.equal(await page.evaluate(value => document.activeElement.value === value, initialChoice),
                           arrow === 'ArrowUp');
            }
            await offer.dispose();
          }
          // The settings summary moves across the grid when expanded.
          if (control === 'SUMMARY' && key === 'Shift+Tab' && await page.locator('#settings > summary:focus').count()) {
            assert.equal(await press('Enter'), control);
            assert.equal(await press('Space'), control);
          }
          seen.add(control);
          if (key === 'Tab' ? control === 'back-to-top' || (path === '/sources' && steps === 17)
                            : control === 'skip-to-content') break;
        }
        assert.ok(seen.has(expected));
        if (expandSources) assert.ok([...seen].some(id => id.startsWith('source-')));
        if (path === '/review') {
          for (const control of ['title','start','start_time','end','end_time','proposal_id','action','decision']) {
            assert.ok(seen.has(control),control);
          }
        }
        report('V07 33 35', 'Keep the focused control, its caption and outline in the visible viewport',
               {path,key,steps,pans,checks,targets:seen.size,missed,pass:!missed.length});
        failures.push(...missed);
      }
      await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:1});
    }
  } finally {
    await cdp.detach();
    await size(initial.width,initial.height);
  }
  assert.deepEqual(failures, []);
}

module.exports = {focusChecks};
