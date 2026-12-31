// Real keyboard navigation. Measure before activating, without a locator
// action that could silently move an offscreen target back into the window.
const assert = require('node:assert/strict');
const {focusedControl} = require('./agenda_focus_checks.cjs');

const settle = page => page.evaluate(() => new Promise(done =>
  requestAnimationFrame(() => requestAnimationFrame(done))));

const auditDecision = get => get('.decisions [data-proposal-id]:has(button[value=approve])');

async function earlyActionCheck({page, get, visit, size, report}) {
  await size(320,568);
  await visit('/');
  const cdp = await page.context().newCDPSession(page);
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  await page.route('**/static/agenda.js', async route => {
    await gate;
    await route.continue();
  }, {times:1});
  try {
    await get('#menu-review').click({noWaitAfter:true});
    await page.waitForURL('**/review',{waitUntil:'commit'});
    await page.waitForFunction(() => document.readyState === 'interactive');
    const card = auditDecision(get);
    const reject = card.locator('button[value=reject]');
    await card.locator('button[value=approve]').focus();
    await page.keyboard.press('Tab');
    await settle(page);
    await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:2});
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    await settle(page);
    const before = await page.evaluate(focusedControl);
    await size(320,220);
    const after = await page.evaluate(focusedControl);
    assert.ok(await reject.evaluate(e => e === document.activeElement && document.readyState === 'interactive'));
    report('V07 33 35 46', 'See the focused refusal while the main script is still loading', {before,after});
    assert.ok([before,after].every(s => s.scale === 2 && s.ring && s.name), JSON.stringify({before,after}));
  } finally {
    release();
    await page.waitForLoadState('load');
    await cdp.send('Emulation.setPageScaleFactor',{pageScaleFactor:1});
    await cdp.detach();
  }
}

async function actionResizeChecks({page, get, visit, size, report, scenario, display}) {
  if (scenario === 'audit') await earlyActionCheck({page,get,visit,size,report});
  const card = scenario === 'history' ? get('.decisions [data-proposal-id]').first() : auditDecision(get);
  const approve = card.locator('button[value=approve]');
  const reject = card.locator('button[value=reject]');
  const reset = card.locator('button[type=reset]');
  const posts = [];
  const track = r => { if (r.method() === 'POST') posts.push(new URL(r.url()).pathname); };
  page.on('request', track);
  try {
    for (const hidden of [true,false]) {
      await display.send('Emulation.setScrollbarsHidden',{hidden});
      await size(320,568);
      await visit('/');
      await get('#menu-review').click();
      await page.waitForLoadState('load');
      let tabs = 0;
      while (!await approve.evaluate(el => el === document.activeElement)) {
        assert.ok(++tabs < 80);
        await page.keyboard.press('Tab');
      }
      for (const button of [approve,reject,reset]) {
        if (button !== approve) await page.keyboard.press('Tab');
        await settle(page);
        const measurements = [];
        for (const [w,h] of [[320,568],[320,284],[320,568],[320,220],[320,243],[320,330],
                            [320,390],[390,284],[390,844],[844,390],[390,844],[320,568]]) {
          await size(w,h);
          assert.ok(await button.evaluate(el => el === document.activeElement));
          const box = await page.evaluate(focusedControl);
          measurements.push([w,h,box.top,box.bottom,box.ring,box.name]);
        }
        report('V07 33 35 46', 'Focused decision and its name stay visible across short windows and turns',
               {tabs,action:await button.innerText(),bar:await page.evaluate(() => innerWidth-document.documentElement.clientWidth),measurements});
        assert.ok(measurements.every(row => row[4] && row[5]), JSON.stringify(measurements));
      }
      await page.keyboard.press('Shift+Tab');
      await settle(page);
      assert.ok(await reject.evaluate(el => el === document.activeElement));
      // Reading above the buttons is intentional. Do not snap back to an old
      // focus or fire its decision when the user can no longer see it.
      await page.mouse.wheel(0,-800);
      await page.waitForFunction(el => el.getBoundingClientRect().top > innerHeight, await reject.elementHandle());
      await settle(page);
      await size(320,243);
      const top = await page.evaluate(() => scrollY);
      assert.ok((await reject.boundingBox()).y > 243);
      for (const key of ['Enter','Space']) {
        await page.keyboard.press(key);
        await settle(page);
        assert.deepEqual(posts, []);
        assert.equal(await page.evaluate(() => scrollY), top);
      }
      await page.keyboard.press('Shift+Tab');
      await page.keyboard.press('Tab');
      await settle(page);
      assert.ok(await reject.evaluate(el => el === document.activeElement));
      const box = await page.evaluate(focusedControl);
      assert.ok(box.name && box.ring);
    }
  } finally {
    page.off('request',track);
    await display.send('Emulation.setScrollbarsHidden',{hidden:true});
  }
}

async function diagnosticChecks({page, get, visit, size, report}) {
  const summary = get('.technical details:has(.diagnostic-table) > summary');
  const state = () => summary.evaluate(el => {
    const box = el.getBoundingClientRect();
    return {top:box.top,visible:box.top >= 6 && box.bottom <= innerHeight-6,
            focused:el === document.activeElement, open:el.parentElement.open};
  });
  for (const dims of [[390,844],[1512,771]]) {
    await size(...dims);
    for (const pages of [2,3]) for (const key of ['Space','Enter','click']) {
      await visit('/');
      await get('#settings > summary').press('Enter');
      await summary.press('Enter');
      await settle(page);
      for (let n = 0; n < pages; n++) {
        const scroll = await page.evaluateHandle(() => {
          const progress = {done:scrollY + innerHeight >= document.documentElement.scrollHeight - 1};
          document.addEventListener('scrollend', () => { progress.done = true; }, {once:true});
          return progress;
        });
        await page.keyboard.press('PageDown');
        await page.waitForFunction(state => state.done, scroll);
        await scroll.dispose();
      }
      assert.ok((await state()).focused && !(await state()).visible);
      await page.keyboard.press('Space');
      await settle(page);
      assert.equal((await state()).open,false);
      await page.keyboard.press('Enter');
      await settle(page);
      const before = await state();
      assert.ok(before.visible && before.open && before.focused, JSON.stringify(before));
      if (key === 'click') {
        const {x,y} = await summary.boundingBox();
        await page.mouse.click(x+24,y+20);
      } else await page.keyboard.press(key);
      await settle(page);
      const after = await state();
      report('U04 V07 06 33 46', 'Closing diagnostics keeps the summary in place', {pages,key,before,after});
      assert.ok(!after.open && after.visible && after.focused && Math.abs(after.top-before.top) < 2,
                JSON.stringify({before,after}));
    }
  }
}

async function validationReturnChecks({scenario, page, get, visit, size, focusIs, submit, report}) {
  const later = scenario === 'history';
  const path = later ? '/review?offset=100' : '/review';
  const card = later ? get('.decisions [data-proposal-id]').first() : auditDecision(get);
  const field = card.locator('[name=start]');
  const title = card.locator('[name=title]');
  const draft = 'Próbna zmiana tytułu';
  const alert = card.locator('form [role=alert]:not([hidden])');
  for (const [width,height,method,exit] of [
    [390,844,'click','details'],[1512,771,'Enter','details'],
    [390,844,'Enter','source'],[1512,771,'click','reset'],[390,844,'Enter','reload']
  ]) {
    await size(width,height);
    await visit('/'); await get('#menu-review').click();
    if (later) {
      await get('#decisions-next').click();
      await get('#decisions-previous').waitFor();
    }
    const id = await card.getAttribute('id');
    const original = await title.inputValue();
    const edited = later || exit === 'reset' || exit === 'source';
    const calls = [];
    const inspect = r => {
      const url = new URL(r.url());
      if (r.method() === 'POST' || url.pathname.startsWith('/proposals/')) calls.push(r.method());
    };
    page.on('request',inspect);
    try {
      if (edited) await title.fill(draft);
      await field.fill('');
      await submit(card.locator('button[value=approve]'),422);
      await focusIs(field);
      assert.equal(await field.getAttribute('aria-invalid'),'true');
      assert.match(await field.locator('..').innerText(), /Wpisz dzień/);
      const warning = await alert.boundingBox();
      const label = await field.locator('..').boundingBox();
      assert.ok(label.y >= 0 && label.y + label.height <= height);
      if (label.y + label.height - warning.y <= height - 40) assert.ok(warning.y >= 0);
      assert.equal(await title.inputValue(), edited ? draft : original);
      const clean = async () => {
        const url = new URL(page.url());
        assert.equal(url.pathname + url.search, path);
        assert.ok(!url.hash || url.hash === '#' + id);
        assert.ok(await card.evaluate((c, draft) => {
          const state = JSON.stringify(history.state);
          return !localStorage.length && !sessionStorage.length &&
            [draft,c.dataset.proposalId,...['csrf','expected_revision','title'].map(n => c.querySelector('[name='+n+']').value)]
              .every(value => !state.includes(value));
        },draft));
      };
      const reset = exit === 'reset';
      if (reset) await card.locator('button[type=reset]').click();
      let confirmed = false;
      if (edited && !reset) {
        if (exit === 'source') {
          const prompt = page.waitForEvent('dialog');
          const leaving = card.locator('.proposal-heading a').click({noWaitAfter:true});
          const dialog = await prompt;
          assert.equal(dialog.type(),'beforeunload');
          await dialog.dismiss();
          await leaving;
          assert.equal(await title.inputValue(),draft);
        }
        page.once('dialog', dialog => {
          confirmed = dialog.type() === 'beforeunload';
          return dialog.accept();
        });
      }
      const source = exit === 'source' || reset;
      if (exit === 'reload') {
        await clean();
        assert.equal((await page.reload()).status(),200);
      } else {
        if (source) await card.locator('.evidence summary').click();
        const link = source ? card.locator('[data-open-source]').first() : card.locator('.proposal-heading a');
        const linkId = await link.getAttribute('id');
        if (method === 'click') await link.click();
        else await link.press('Enter');
        await focusIs(get('#detail'));
        const response = await page.goBack();
        if (response) assert.equal(response.status(),200);
        await focusIs(get('#' + linkId));
      }
      await clean();
      assert.equal(await card.getAttribute('id'),id);
      assert.ok(await get('#menu-review').isVisible());
      assert.equal(await title.inputValue(),original);
      if (reset) assert.equal(await alert.count(),0);
      else {
        assert.match(await alert.innerText(), /nie została zapisana/);
        assert.match(await alert.innerText(), /Początek.*Wpisz dzień/s);
        if (exit === 'reload') assert.ok(await card.evaluate(c => c.contains(document.activeElement)));
      }
      assert.equal(confirmed,edited && !reset);
      assert.deepEqual(calls,['POST']);
      report('F07 28 46', 'Return to the same decision without replaying a failed submission',
             {method,exit,later,edited,posts:calls.length});
    } finally {
      page.off('request',inspect);
    }
  }
}

// Run only after the checks that need the full fictional queue.
async function keyboardDecisionChecks({page, get, visit, size, report}) {
  const cards = get('.decisions .proposal');
  const ids = () => cards.evaluateAll(list => list.map(el => el.dataset.proposalId));
  for (const action of ['reset','reject','approve']) {
    await size(320,568);
    await visit('/review');
    const before = await ids();
    const first = cards.first();
    const button = first.locator(action === 'reset' ? 'button[type=reset]' : 'button[value='+action+']');
    const title = first.locator('[name=title]');
    const original = await title.inputValue();
    if (action === 'reset') await title.fill('Tytuł roboczy');
    for (let i = 0; !await button.evaluate(el => el === document.activeElement); i++) {
      assert.ok(i < 50);
      await page.keyboard.press('Tab');
    }
    await settle(page);
    await size(320,284);
    await size(320,568);
    await size(320,220);
    const focused = await page.evaluate(focusedControl);
    assert.ok(focused.ring && focused.name && await button.evaluate(e => e === document.activeElement));
    const posts = [];
    const track = r => {
      if (r.method() === 'POST') posts.push([new URL(r.url()).pathname,new URLSearchParams(r.postData()).get('action')]);
    };
    page.on('request',track);
    try {
      const response = action !== 'reset' && page.waitForResponse(r => r.request().method() === 'POST');
      await page.keyboard.press('Enter');
      if (response) {
        assert.equal((await response).status(),303);
        await page.waitForURL('**/review?notice=resolved');
        await page.reload();
        assert.deepEqual(posts,[['/proposals/'+before[0],action]]);
        assert.deepEqual(await ids(),before.slice(1));
      } else {
        assert.equal(await title.inputValue(), original);
        assert.deepEqual(posts,[]);
        assert.deepEqual(await ids(),before);
      }
      report('V07 33 35 46', 'Enter acts only on the visible operation', {action,posts:posts.length});
    } finally {
      page.off('request',track);
    }
  }
}

// Run after checks that require an intact queue. Only the last case submits.
async function zoomedQueueChecks({page, get, visit, size, report, display}) {
  const cards = get('.decisions .proposal');
  const ids = () => cards.evaluateAll(list => list.map(card => card.dataset.proposalId));
  const posts = [];
  const track = request => {
    if (request.method() === 'POST') {
      posts.push([new URL(request.url()).pathname, new URLSearchParams(request.postData()).get('action')]);
    }
  };
  page.on('request', track);
  try {
    for (const {index, wheel, early, bars, heightOnly} of [
      {index:0, wheel:520}, {index:3, wheel:520, early:true},
      {index:0, wheel:404, bars:true}, {index:3, wheel:684, heightOnly:true},
      // The center is in the next card's explanation, close to its top edge.
      {index:0, wheel:300}, {index:3, wheel:-250}, {index:0, wheel:0}
    ]) {
      await display.send('Emulation.setScrollbarsHidden', {hidden:!bars});
      await size(390,844);
      await visit('/');
      let release;
      const pending = new Promise(done => { release = done; });
      if (early) await page.route('**/static/agenda.js', async route => {
        await pending;
        await route.continue();
      }, {times:1});
      try {
        await get('#menu-review').click({noWaitAfter:true});
        await page.waitForURL('**/review', {waitUntil:'commit'});
        if (early) await page.waitForFunction(() => document.readyState === 'interactive');
        else await page.waitForLoadState('load');
        await display.send('Emulation.setPageScaleFactor', {pageScaleFactor:2});
        const before = await ids();
        const reject = cards.nth(index).locator('button[value=reject]');
        for (let i=0; !await reject.evaluate(el => el === document.activeElement); i++) {
          assert.ok(i < 120);
          await page.keyboard.press('Tab');
        }
        await settle(page);
        // Use the visible section of the layout, including the pan offset.
        const read = () => reject.evaluate(el => {
          const v = visualViewport, rect = el.getBoundingClientRect();
          const x = v.offsetLeft + v.width / 2, y = v.offsetTop + v.height / 2;
          const card = document.elementFromPoint(x,y)?.closest('.proposal');
          const oldActions = [...el.closest('.actions').querySelectorAll('button')].some(button => {
            const box = button.getBoundingClientRect();
            return box.top < v.offsetTop + v.height && box.bottom > v.offsetTop &&
              box.left < v.offsetLeft + v.width && box.right > v.offsetLeft && box.width && box.height;
          });
          return {center:card?.dataset.proposalId, oldActions, scale:v.scale, scrollY, pan:v.offsetTop,
                  pageTop:v.pageTop, height:v.height, top:rect.top-v.offsetTop, bottom:rect.bottom-v.offsetTop,
                  focused:document.activeElement === el, ready:document.readyState};
        });
        const start = await read();
        assert.ok(start.scale === 2 && start.focused && start.top >= 6 && start.bottom <= start.height-6);
        if (wheel) {
          await page.mouse.wheel(0,wheel);
          await page.waitForFunction(y => Math.abs(visualViewport.pageTop-y) < 2, start.pageTop+wheel);
          await settle(page);
        }
        const moved = await read();
        const expected = before[wheel > 0 ? index+1 : index];
        const reading = view => view.scale === 2 && view.center === expected &&
          (wheel > 0 ? view.bottom < 0 : view.top > view.height);
        if (wheel) {
          assert.ok(reading(moved), JSON.stringify(moved));
          if (wheel < 0) {
            assert.equal(moved.scrollY,start.scrollY);
            assert.notEqual(moved.pan,start.pan);
          }
          await page.keyboard.press('Enter');
          await settle(page);
          assert.deepEqual(posts,[]);
        }
        await size(...(heightOnly ? [390,666] : [844,390]));
        const turned = await read();
        if (early) assert.equal(turned.ready,'interactive');
        release();
        await page.waitForLoadState('load');
        await settle(page);
        const loaded = await read();
        if (wheel) {
          assert.ok(reading(turned) && reading(loaded), JSON.stringify({moved,turned,loaded}));
          for (const key of ['Enter','Space']) {
            await page.keyboard.press(key);
            await settle(page);
            assert.deepEqual(posts,[]);
          }
          await size(390,844);
          const restored = await read();
          assert.ok(reading(restored), JSON.stringify(restored));
          if (wheel > 0) {
            for (const view of [turned,loaded,restored]) assert.equal(view.oldActions,false,JSON.stringify(view));
          }
          assert.deepEqual(await ids(),before);
          report('V07 33 35 46', 'Keep the manually panned decision in the visual viewport',
                 {index,wheel,start,moved,turned,loaded,restored});
        } else {
          const focus = await page.evaluate(focusedControl);
          assert.ok(loaded.focused && loaded.center === expected && focus.ring && focus.name);
          const count = async () => Number.parseInt(await get('.page-heading .muted').innerText(),10);
          const total = await count();
          const response = page.waitForResponse(r => r.request().method() === 'POST');
          await page.keyboard.press('Enter');
          assert.equal((await response).status(),303);
          await page.waitForURL('**/review?notice=resolved');
          await page.reload();
          assert.deepEqual(posts,[['/proposals/'+expected,'reject']]);
          const after = await ids();
          assert.equal(await count(), total-1);
          assert.ok(!after.includes(expected));
          // A full page can gain the first proposal from the next page.
          assert.equal(after.length, Math.min(before.length,total-1));
          assert.deepEqual(after.slice(0,before.length-1),before.slice(1));
          report('V07 33 35 46', 'Enter still activates a visible decision after zoom and rotation',
                 {index,start,loaded,focus,posts:posts.length});
        }
      } finally {
        release();
        await display.send('Emulation.setPageScaleFactor', {pageScaleFactor:1});
      }
    }
  } finally {
    page.off('request',track);
    await display.send('Emulation.setScrollbarsHidden', {hidden:true});
  }
}

async function coveredDecisionCheck({page, get, visit, size, report}) {
  await size(390,844);
  await visit('/review');
  const reject = get('.decision-form .actions button[value=reject]').nth(2);
  const endpoint = await reject.evaluate(button => new URL(button.form.getAttribute('action'),document.baseURI).href);
  const read = () => reject.evaluate(button => {
    const rail = document.querySelector('.app-nav');
    const railBox = rail.getBoundingClientRect();
    const label = document.createRange();
    label.selectNodeContents(button);
    const text = label.getBoundingClientRect();
    const x = text.left + text.width / 2, y = text.top + text.height / 2;
    const hit = document.elementFromPoint(x,y);
    return {
      scroll:scrollY, focused:button === document.activeElement && button.matches(':focus-visible'),
      labelTop:text.top, labelBottom:text.bottom, railTop:railBox.top, railBottom:railBox.bottom,
      railHit:rail.contains(hit), buttonHit:button.contains(hit),
    };
  });
  const wheelTo = async y => {
    const start = await read();
    await page.mouse.wheel(0, Math.round((start.labelTop + start.labelBottom) / 2 - y));
    await page.waitForFunction(([button,y]) => {
      const label = document.createRange();
      label.selectNodeContents(button);
      const box = label.getBoundingClientRect();
      return Math.abs((box.bottom + box.top) / 2 - y) < 3;
    }, [await reject.elementHandle(),y]);
    await settle(page);
  };
  await reject.focus();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Tab');
  const start = await read();
  assert.ok(start.focused, JSON.stringify(start));
  await wheelTo((start.railTop + start.railBottom) / 2);
  const covered = await read();
  assert.ok(covered.focused && covered.railHit && !covered.buttonHit &&
    covered.labelTop > covered.railTop && covered.labelBottom < covered.railBottom, JSON.stringify(covered));
  const posts = [];
  const record = request => {
    if (request.method() === 'POST') posts.push({url:request.url(), action:request.postDataJSON().action});
  };
  page.on('request',record);
  try {
    for (const key of ['Enter','Space']) {
      await page.keyboard.press(key);
      await settle(page);
      assert.deepEqual(posts, []);
      assert.deepEqual(await read(), covered);
    }
    await wheelTo(600);
    const revealed = await read();
    assert.ok(revealed.focused && revealed.buttonHit && revealed.labelBottom < revealed.railTop, JSON.stringify(revealed));
    const response = page.waitForResponse(r => r.url() === endpoint && r.request().method() === 'POST');
    await page.keyboard.press('Enter');
    assert.equal((await response).status(),303);
    await page.waitForURL('**/review?notice=resolved');
    assert.deepEqual(posts, [{url:endpoint, action:'reject'}]);
    report('EXPRESSIVE', 'A covered focused decision preserves reading and only submits after being uncovered',
      {covered,revealed,posts:posts.length});
  } finally {
    page.off('request',record);
  }
}

module.exports = {
  actionResizeChecks, diagnosticChecks, validationReturnChecks, keyboardDecisionChecks, zoomedQueueChecks, coveredDecisionCheck,
};
