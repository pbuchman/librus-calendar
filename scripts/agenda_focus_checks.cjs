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
  // Keep both ends of a short filter or a field with a native picker button.
  const needsBothEdges = el.matches('.filters a, input[type=date], input[type=time]');
  const ring = inset >= 6 && horizontal && !(needsBothEdges && wide) && rect.top - inset >= v.offsetTop &&
    (tall ? rect.top + v.height / 2 <= bottom : rect.bottom + inset <= bottom);

  const label = el.closest('label');
  const caption = label?.querySelector('.option-content strong, .field > span') || label ||
    el.querySelector('.app-nav-label, .directory strong') || el;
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

async function focusChecks({page, visit, size, report, mobileOnly = false}) {
  const initial = page.viewportSize();
  const cdp = await page.context().newCDPSession(page);
  const failures = [];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));

  async function panIssueLabel(point) {
    if (point.scale <= 1 || !point.control.startsWith('issue-')) return null;
    const lines = await page.evaluate(() => {
      const link = document.activeElement;
      if (!link.matches('#issues a')) return [];
      const range = document.createRange();
      range.selectNodeContents(link);
      return [...range.getClientRects()].map(({left,top,right,bottom}) => ({left,top,right,bottom}));
    });
    const [left,top,right,bottom] = point.view;
    const width = right - left;
    if (!lines.some(line => line.right - line.left > width)) return null;
    for (const line of lines) {
      const readableRight = line.right - line.left > width ? line.left + width / 2 : line.right;
      assert.ok(line.top >= top && line.bottom <= bottom && line.left >= left && readableRight <= right);
    }

    // Pinch zoom does not wrap wide issue links. Read the rest by panning
    // across overlapping windows while the keyboard focus stays on the link.
    const end = Math.max(...lines.map(line => line.right));
    const views = [point.view];
    let reached = right;
    while (reached < end) {
      await page.mouse.move(12,12);
      await page.mouse.wheel(Math.floor(width / 2),0);
      await page.waitForFunction(right => visualViewport.offsetLeft + visualViewport.width > right, reached);
      await settle();
      const next = await page.evaluate(focusedControl);
      assert.equal(next.control,point.control);
      assert.equal(next.scale,point.scale);
      assert.ok(next.view[0] < reached && next.view[2] > reached);
      assert.ok(lines.every(line => line.top >= next.view[1] && line.bottom <= next.view[3]));
      views.push(next.view);
      reached = next.view[2];
    }
    return {lines,views};
  }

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
      [1440,900,'/review',null,'all_day'],
      [1280,720,'/sources',14,'filter-substitution'],
      [1210,480,'/sources',14,'filter-substitution'],
      [1280,520,'/review',null,'all_day'],
      [390,844,'/review',null,'all_day'],
      [320,640,'/review',null,'all_day'],
      [844,390,'/review',null,'all_day',true]
    ]) {
      if (mobileOnly && (path !== '/review' || ![320,390].includes(width))) continue;
      await size(width,height);
      await visit(path);
      await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:2});
      await settle();
      for (const key of ['Tab','Shift+Tab']) {
        const seen = new Set(), missed = [];
        const issuePans = [];
        let steps = 0, pans = 0, checks = 0;
        async function press(move) {
          await page.keyboard.press(move);
          await settle();
          const point = await page.evaluate(focusedControl);
          checks++;
          assert.equal(point.scale,2);
          assert.notEqual(point.type,'BODY');
          const issuePan = point.ring && !point.name && await panIssueLabel(point);
          if (issuePan) issuePans.push(issuePan);
          if (!point.ring || (!point.name && !issuePan)) missed.push({move,steps,...point});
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
          for (const control of ['title','all_day','start','start_time','end','end_time','proposal_id','action','decision']) {
            assert.ok(seen.has(control),control);
          }
          const order = [...seen];
          const formFields = ['title','all_day','start','start_time','end','end_time'];
          assert.deepEqual(order.filter(control => formFields.includes(control)),
                           key === 'Tab' ? formFields : formFields.reverse());
          assert.ok(order.some(control => control.startsWith('issue-')));
        }
        report('V07 33 35', 'Reveal the focused control and caption, and read oversized issue labels by panning',
               {path,key,steps,pans,checks,targets:seen.size,issuePans,missed,pass:!missed.length});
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

// Chrome reports native date/time segments in its accessibility tree even
// when document.activeElement stays on the same input. Box model quads for
// these segments and generated check marks use visual viewport coordinates.
async function keyboardContextChecks({page, scenario, visit, size, report}) {
  const initial = page.viewportSize();
  const cdp = await page.context().newCDPSession(page);
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const missed = [];
  async function inView(backendNodeId, point) {
    if (!backendNodeId) return false;
    const {model} = await cdp.send('DOM.getBoxModel', {backendNodeId});
    const [x,y,right,bottom] = point.view;
    return model.width > 0 && model.height > 0 &&
      model.content.every((n,i) => n >= 0 && n <= (i % 2 ? bottom - y : right - x));
  }

  async function ranges(width, height) {
    const labels = {'24h':'24 godziny', '7d':'7 dni', '30d':'30 dni', all:'Cała dostępna historia'};
    const periods = Object.keys(labels);
    await size(width,height);
    for (const selected of periods) {
      await visit('/activity?period=' + selected);
      await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:2});
      await settle();
      const {root} = await cdp.send('DOM.getDocument');
      for (let i = 0; i < 20 && !await page.evaluate(() => document.activeElement.id === 'refresh-activity'); i++) {
        await page.keyboard.press('Tab');
      }
      assert.equal(await page.evaluate(() => document.activeElement.id), 'refresh-activity');
      for (const key of ['Tab','Shift+Tab']) {
        if (key === 'Shift+Tab') await page.keyboard.press('Tab');
        for (const period of key === 'Tab' ? periods : [...periods].reverse()) {
          await page.keyboard.press(key);
          await settle();
          const point = await page.evaluate(focusedControl);
          assert.equal(point.scale,2);
          assert.equal(point.control,'period-' + period);
          const active = selected === period;
          const state = await page.evaluate(() => {
            const link = document.activeElement;
            return [link.textContent.trim(), link.getAttribute('aria-current'),
                    getComputedStyle(link,'::before').content.includes('✓')];
          });
          assert.deepEqual(state, [labels[period], active ? 'true' : null, active]);
          const {nodeId} = await cdp.send('DOM.querySelector',{nodeId:root.nodeId,selector:'.filters a:focus'});
          const {node} = await cdp.send('DOM.describeNode',{nodeId});
          const mark = node.pseudoElements?.find(el => el.pseudoType === 'before');
          const marker = active ? await inView(mark?.backendNodeId,point) : !mark;
          const pass = marker && point.name && point.ring;
          report('V07 V08', 'Show the complete history range, selection mark and focus outline',
                 {key,selected,period,marker,...point,pass});
          if (!pass) missed.push({key,selected,period,marker,...point});
        }
      }
      await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:1});
    }
  }

  async function segment() {
    const {nodes} = await cdp.send('Accessibility.getFullAXTree');
    const focused = nodes.find(n => n.role.value === 'spinbutton' &&
      n.properties.some(p => p.name === 'focused' && p.value.value));
    assert.ok(focused, 'Expected a focused native date or time segment');
    return focused;
  }

  async function fields() {
    const deadline = scenario === 'failure';
    const remaining = new Set(deadline ? ['start','due_time'] : ['start','start_time','end','end_time']);
    await size(844,390);
    await visit('/review');
    await settle();
    await cdp.send('Accessibility.enable');
    for (let step = 1; remaining.size; step++) {
      assert.ok(step <= 160, 'Missing native controls: ' + [...remaining]);
      await page.keyboard.press('Tab');
      const name = await page.evaluate(deadline => {
        const el = document.activeElement;
        return !deadline || el.form?.elements.due_time ? el.name : null;
      },deadline);
      if (!remaining.has(name)) continue;
      assert.equal(name,[...remaining][0]);
      remaining.delete(name);
      await settle();
      const field = await page.evaluateHandle(() => document.activeElement);
      const identity = el => el === document.activeElement && [el.closest('.proposal').id, el.value];
      const original = await field.evaluate(identity);
      const first = await segment();
      for (const key of ['Tab','Shift+Tab']) {
        const before = await page.evaluate(focusedControl);
        const forward = key === 'Tab';
        // Leave part of the control showing, so native focus scrolling
        // alone isn't enough to recover its caption and outline.
        await page.mouse.move(12,12);
        await page.mouse.wheel(0,Math.round(before.top) + (forward ? 16 : 16 - before.view[3]));
        await page.waitForFunction(forward => {
          const r = document.activeElement.getBoundingClientRect();
          return forward ? r.top < 0 : r.bottom > innerHeight;
        },forward);
        await settle();
        const panned = await page.evaluate(focusedControl);
        assert.ok(!panned.ring && panned.bottom > 0 && panned.top < panned.view[3]);
        await settle();
        assert.deepEqual(await page.evaluate(focusedControl),panned);
        await page.keyboard.press(key);
        await settle();
        const point = await page.evaluate(focusedControl);
        const part = await segment();
        assert.equal(part.backendDOMNodeId === first.backendDOMNodeId,!forward);
        assert.deepEqual(await field.evaluate(identity),original);
        const visible = await inView(part.backendDOMNodeId,point);
        const pass = point.scale === 1 && point.ring && point.name && visible;
        report('V03 V07', 'Recover the same native field and its caption on segment navigation',
               {key,step,visible,manualTop:panned.top,...point,pass});
        if (!pass) missed.push({key,step,visible,...point});
      }
      await field.dispose();
    }
  }

  try {
    if (scenario === 'audit') {
      await ranges(320,640);
      await ranges(360,760);
    }
    await fields();
  } finally {
    await cdp.detach();
    await size(initial.width,initial.height);
  }
  assert.deepEqual(missed, []);
}

module.exports = {focusChecks, keyboardContextChecks, focusedControl};
