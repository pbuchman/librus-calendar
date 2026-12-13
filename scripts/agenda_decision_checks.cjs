// Run after the queue checks. One click below resolves a fictional proposal.
const assert = require('node:assert/strict');

async function decisionViewChecks({page, get, visit, size, report}) {
  const phone = [390,844], landscape = [844,390];
  const cards = get('.decisions .proposal');
  const failures = [];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const card = cards.nth(3);
  const reject = card.locator('button[value=reject]');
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
    const visible = box => box && box.height > 0 && box.top >= 0 && box.bottom <= innerHeight &&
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
    return {contextual,buttons,active:el.contains(document.activeElement),top:el.getBoundingClientRect().top};
  });

  // The server-rendered queue is scrollable while the deferred script is in flight.
  // Let a real wheel event finish before the browser receives the script.
  async function scrollBeforeScript(from) {
    await visit('/');
    const script = new URL('/static/agenda.js', page.url()).href;
    let release;
    const pending = new Promise(resolve => { release = resolve; });
    await page.route(script, async route => {
      await pending;
      return route.continue();
    }, {times:1});
    try {
      await get('#menu-review').click({noWaitAfter:true});
      await page.waitForURL('**/review', {waitUntil:'commit'});
      await page.waitForFunction(() => document.readyState === 'interactive');
      await scrollTo(reject, from === phone ? 720 : 200);
      assert.ok(await page.evaluate(() => document.readyState === 'interactive' &&
        !location.hash && document.activeElement === document.body));
      const early = await inspect();
      assert.ok(early.contextual && early.buttons.every(b => b.visible && b.hits === 5));
    } finally {
      release();
    }
    await page.waitForLoadState('load');
  }

  for (const [from,to] of [[phone,landscape],[landscape,phone]]) {
    for (const mode of ['early','menu','edge','draft','fragment']) {
      await size(...from);
      if (mode === 'early') {
        await scrollBeforeScript(from);
      } else if (mode === 'fragment') {
        await visit('/');
        await get('.entry [data-decision][aria-label$="pozycja 4"]').click();
        await page.waitForFunction(() => document.activeElement.matches('.proposal'));
      } else {
        await visit('/review');
      }
      const id = await card.getAttribute('data-proposal-id');
      const neighbor = await cards.nth(4).getAttribute('data-proposal-id');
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
      if (mode !== 'early') {
        await scrollTo(trailing ? card.locator('button[type=reset]') : reject,
                       mode === 'edge' ? 34 : (from === phone ? 780 : 164));
      }
      const before = await inspect();
      assert.equal(before.buttons.find(b => b.action === (trailing ? 'reset' : 'reject')).hits, 5);
      const focus = await page.evaluateHandle(() => document.activeElement);
      await size(...to);
      await settle();
      const after = await inspect();
      const correct = after.contextual && after.buttons.length === 3 &&
        after.buttons.every(b => b.visible && b.hits === 5) &&
        await focus.evaluate(el => document.activeElement === el) &&
        await card.getAttribute('data-proposal-id') === id;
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
        const {x,y} = after.buttons.find(b => b.action === 'reject');
        const posted = page.waitForResponse(r => r.request().method() === 'POST');
        await page.mouse.click(x,y);
        assert.equal((await posted).status(),303);
        await page.waitForURL('**/review?notice=resolved');
        await page.reload();
        const ids = await cards.evaluateAll(list => list.map(c => c.dataset.proposalId));
        assert.ok(!ids.includes(id) && ids.includes(neighbor));
      }
    }
  }
  assert.deepEqual(failures, []);
}

module.exports = {decisionViewChecks};
