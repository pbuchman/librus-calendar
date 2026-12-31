// Run last: each tested decision below resolves one fictional proposal.
const assert = require('node:assert/strict');

async function decisionViewChecks({page, get, visit, size, report}) {
  const phone = [390,844], landscape = [844,390];
  const cards = get('.decisions .proposal');
  const failures = [];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const card = cards.nth(3);
  const reject = card.locator('button[value=reject]');
  const railHeight = () => page.locator('.app-rail').evaluate(el => {
    const style = getComputedStyle(el);
    return style.position === 'sticky' && style.insetBlockEnd !== 'auto' ?
      innerHeight - el.getBoundingClientRect().top : 0;
  });
  async function scrollTo(element, y) {
    await page.mouse.wheel(0, Math.round((await element.boundingBox()).y - y));
    await page.waitForFunction(([el,y]) => Math.abs(el.getBoundingClientRect().top - y) < 3,
                               [await element.elementHandle(),y]);
    await settle();
  }

  // No locator.click, focus or scrollIntoView between resize and measurement.
  const inspect = () => card.evaluate(el => {
    const label = el.querySelector('.action-context');
    const context = label?.getBoundingClientRect();
    const rail = document.querySelector('.app-rail');
    const style = getComputedStyle(rail);
    const bottom = style.position === 'sticky' && style.insetBlockEnd !== 'auto' ?
      rail.getBoundingClientRect().top : innerHeight;
    const visible = box => box && box.height > 0 && box.top >= 0 && box.bottom <= bottom &&
                           box.left >= 0 && box.right <= document.documentElement.clientWidth;
    const buttons = [...el.querySelectorAll('button')].map(button => {
      const b = button.getBoundingClientRect();
      const x = (b.left + b.right)/2, y = (b.top + b.bottom)/2;
      const hits = [[x,y],[b.left+4,y],[b.right-4,y],[x,b.top+4],[x,b.bottom-4]]
        .filter(([cx,cy]) => button.contains(document.elementFromPoint(cx,cy))).length;
      return {action:button.value || button.type,x,y,hits,visible:visible(b)};
    });
    const title = el.querySelector('h2').innerText;
    const date = el.querySelector('[name=start]').value.split('-').reverse().join('.');
    const text = label?.innerText || '';
    const contextual = !!visible(context) && text.includes(title) && text.includes(date) && text.includes('Propozycja 4');
    return {id:el.dataset.proposalId,date,contextual,buttons,active:el.contains(document.activeElement),top:el.getBoundingClientRect().top};
  });

  const visibleActions = view => view.contextual && view.buttons.length === 3 &&
    view.buttons.every(b => b.visible && b.hits === 5);
  const sameCard = (view, original) => visibleActions(view) &&
    view.id === original.id && view.date === original.date;

  async function rejectVisible(view) {
    const ids = () => cards.evaluateAll(list => list.map(el => el.dataset.proposalId));
    const before = await ids();
    assert.equal(before[3], view.id);
    const {x,y} = view.buttons.find(b => b.action === 'reject');
    const posts = [];
    const record = request => {
      if (request.method() === 'POST') posts.push(new URL(request.url()).pathname);
    };
    page.on('request', record);
    try {
      const posted = page.waitForResponse(r => r.request().method() === 'POST');
      await page.mouse.click(x,y);
      assert.equal((await posted).status(), 303);
      await page.waitForURL('**/review?notice=resolved');
      await page.reload();
      const after = await ids();
      assert.deepEqual(posts, ['/proposals/' + view.id]);
      assert.ok(!after.includes(view.id) && before.every(id => id === view.id || after.includes(id)));
    } finally {
      page.off('request', record);
    }
  }

  // Test both orders. The wheel can finish before the deferred script arrives,
  // and the first orientation change can finish before it arrives too.
  async function scrollBeforeScript(from, to, rotateFirst) {
    await visit('/');
    const script = new URL('/static/agenda.js', page.url()).href;
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    await page.route(script, async route => {
      await pending;
      return route.continue();
    }, {times:1});
    const stillLoading = () => page.evaluate(() => document.readyState === 'interactive' &&
      !location.hash && document.activeElement === document.body);
    let before, rotated;
    try {
      await get('#menu-review').click({noWaitAfter:true});
      await page.waitForURL('**/review', {waitUntil:'commit'});
      await page.waitForFunction(() => document.readyState === 'interactive');
      // At the trailing edge in portrait, only approve and reject fit.
      const y = (rotateFirst ? (from === phone ? 794 : 169) : (from === phone ? 720 : 200)) - await railHeight();
      await scrollTo(reject, y);
      assert.ok(await stillLoading());
      before = await inspect();
      assert.ok(before.id && before.date && before.contextual);
      assert.equal(before.buttons.find(b => b.action === 'reject').hits, 5);
      if (rotateFirst) {
        await size(...to);
        await settle();
        assert.ok(await stillLoading());
        rotated = await inspect();
      } else {
        assert.ok(visibleActions(before));
      }
    } finally {
      release();
    }
    await page.waitForLoadState('load');
    if (!rotateFirst) await size(...to);
    await settle();
    const after = await inspect();
    const correct = (!rotateFirst || sameCard(rotated, before)) && sameCard(after, before) &&
      await page.evaluate(() => !location.hash && document.activeElement === document.body);
    const mode = rotateFirst ? 'pending' : 'early';
    report('U03 33 46', 'Keep the same actions while the deferred script is in flight',
           {mode,from,before,rotated,after,correct});
    if (!correct) failures.push([from,mode]);
    if (correct && rotateFirst && to === phone) await rejectVisible(after);
  }

  const directions = [[phone,landscape],[landscape,phone]];
  for (const [from,to] of directions) {
    for (const rotateFirst of [false,true]) {
      await size(...from);
      await scrollBeforeScript(from, to, rotateFirst);
    }
  }
  for (const [from,to] of directions) {
    for (const mode of ['menu','edge','draft','fragment']) {
      await size(...from);
      if (mode === 'fragment') {
        await visit('/');
        await get('.entry [data-decision][aria-label$="pozycja 4"]').click();
        await get('.decisions .proposal:focus').waitFor();
        assert.ok(await card.evaluate(el => el === document.activeElement));
      } else {
        await visit('/review');
      }
      const title = card.locator('input[name=title]');
      const time = card.locator('input[name=start_time]');
      if (mode === 'draft') {
        assert.equal(await time.inputValue(), '11:00');
        await title.fill('Szkic terminu');
        await time.fill('11:15');
        await page.mouse.click(3, 60);
      }
      // A short strip of this card can hold the only visible operations
      // while the next proposal already occupies the middle of the viewport.
      const trailing = mode === 'edge' && from === phone;
      await scrollTo(trailing ? card.locator('button[type=reset]') : reject,
                     mode === 'edge' ? 34 : (from === phone ? 780 : 164) - await railHeight());
      const before = await inspect();
      assert.equal(before.buttons.find(b => b.action === (trailing ? 'reset' : 'reject')).hits, 5);
      const focus = await page.evaluateHandle(() => document.activeElement);
      await size(...to);
      await settle();
      const after = await inspect();
      const correct = sameCard(after, before) &&
        await focus.evaluate(el => document.activeElement === el);
      await focus.dispose();
      report('U03 33 46', 'Keep the current proposal and identify every operation',
             {mode,from,before,after,correct});
      if (!correct) failures.push([from,mode]);
      if (mode === 'draft') {
        assert.equal(await title.inputValue(), 'Szkic terminu');
        assert.equal(await time.inputValue(), '11:15');
        const note = card.locator('[data-unsaved]');
        const context = await card.locator('.action-context').innerText();
        if (!await note.isVisible() || !/11:00.*sprzed edycji.*zmiany w formularzu/s.test(context)) {
          failures.push([from,'distinguish the original time from the draft']);
        }
        await card.getByRole('button',{name:/^Przywróć wartości/}).click();
        assert.ok(!await note.isVisible());
        assert.equal(await time.inputValue(), '11:00');
      }
      if (mode === 'fragment' && to === landscape && correct) {
        await rejectVisible(after);
      }
    }
  }
  assert.deepEqual(failures, []);
}

module.exports = {decisionViewChecks};
