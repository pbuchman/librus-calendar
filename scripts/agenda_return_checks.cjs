// Exercise Back through ordinary links, including repeated destinations in different panels.
const assert = require('node:assert/strict');

async function panelReturnChecks({scenario, page, get, visit, size, report, example, post}) {
  const errors = [];
  const initial = page.viewportSize();
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const href = selector => get(selector).last().getAttribute('href');
  const measure = link => link.evaluate(el => {
    const box = el.getBoundingClientRect();
    return {top:Math.round(box.top), scroll:scrollY, focused:document.activeElement === el,
            visible:box.width > 0 && box.height > 0 && box.top >= 0 && box.bottom <= innerHeight &&
                    box.left >= 0 && box.right <= innerWidth};
  });
  const record = (name, method, result) => {
    report('UX01 11', 'Back restores the selected link, filters and reading position or a safe fallback',
           {name,method,...result});
    if (!result.correct) errors.push(name + ' / ' + method);
  };

  async function check(name, path, selector, {expand, count, change} = {}) {
    for (const method of ['mouse','keyboard']) {
      if (path.startsWith('sample:')) {
        await visit('/events');
        await example(path.slice(7), 2); // Initial response and Back.
      } else await visit(path);
      await settle();
      const activate = async link => {
        if (method === 'keyboard') await link.press('Enter');
        else if (await link.evaluate(el => !!el.closest('.app-nav'))) {
          // A sticky link is already visible. Locator.click can move the
          // document before clicking and would change the departure position.
          const box = await link.boundingBox();
          await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
        } else await link.click();
      };
      if (expand) await activate(get(expand).last());
      const links = get(selector);
      if (count) assert.equal(await links.count(), count, name);
      const link = links.last();
      await link.waitFor();
      if (selector === '.skip') {
        // The skip link becomes visible on the first Tab, then also accepts a click.
        await page.keyboard.press('Tab');
      } else if (method === 'keyboard') {
        await link.focus();
        await page.keyboard.press('Shift+Tab');
        await page.keyboard.press('Tab');
        assert.ok(await link.evaluate(el => el === document.activeElement && el.matches(':focus-visible')), name);
      }
      await link.evaluate(el => el.scrollIntoView({block:'center'}));
      await settle();
      const before = await measure(link);
      assert.ok(before.visible, name);
      const origin = new URL(page.url());
      const anchor = await link.evaluate(el => {
        if (el.hasAttribute('data-source-row')) return el.id;
        if (el.hasAttribute('data-open-action')) return el.closest('.entry')?.id;
        return el.closest('.proposal')?.id;
      });
      if (anchor) origin.hash = anchor;
      const destination = new URL(await link.getAttribute('href'), origin);
      assert.equal(destination.origin, origin.origin);
      await Promise.all([page.waitForURL(destination.href), activate(link)]);
      await settle();
      if (destination.pathname.startsWith('/messages/')) {
        assert.equal(destination.hash, '#detail', name);
        assert.ok(await get('article#detail').evaluate(el => el === document.activeElement), name);
      }
      if (destination.pathname === origin.pathname && destination.search === origin.search) {
        assert.ok(destination.hash && await get(destination.hash).evaluate(el => el === document.activeElement), name);
      }

      if (change) {
        // The empty demo's manual attempt replaces the last tick, but keeps the old run in the list.
        assert.equal(scenario, 'empty');
        const response = await post(get('#sync-control form'), {});
        assert.equal(response.status(), 303);
      }
      await page.goBack();
      await settle();
      const sameAddress = page.url() === origin.href;
      if (change === 'removed') {
        const fallback = origin.hash || '#main';
        const active = await get(fallback).evaluate(el => el === document.activeElement &&
          Math.abs(el.getBoundingClientRect().top) < 50);
        const replaced = new URL(await link.getAttribute('href'), origin).searchParams.get('run_id') !==
                         destination.searchParams.get('run_id');
        record(name, method, {before,sameAddress,fallback,active,replaced,correct:sameAddress && active && replaced});
        continue;
      }

      const run = destination.searchParams.get('run_id');
      const returned = change === 'shifted' ? get('[data-run-row="' + run + '"] a') : link;
      const after = await measure(returned);
      const actual = new URL(await returned.getAttribute('href'), origin);
      if (change === 'shifted') {
        assert.notEqual(actual.searchParams.get('at'), destination.searchParams.get('at'));
        actual.searchParams.set('at', destination.searchParams.get('at'));
      }
      const sameTarget = actual.href === destination.href;
      const saved = await returned.evaluate(el => {
        const point = history.state?.departure;
        return !!el.id && point?.id === el.id && Object.keys(point).sort().join() === 'id,top';
      });
      const correct = sameAddress && sameTarget && saved && after.focused && after.visible &&
                      Math.abs(after.top-before.top) <= 2 && (change === 'shifted' || Math.abs(after.scroll-before.scroll) <= 2);
      record(name, method, {before,after,sameAddress,sameTarget,saved,correct});
    }
  }

  await size(390,844);
  if (scenario === 'history') {
    await visit('/activity');
    const attempts = await href('[data-metric="attempts"]');
    await check('last attempt', attempts, '[data-run-row] a', {count:24});
    await check('refresh window', attempts, '.switch');
    await check('period filter', attempts, '.filters a');
    await check('queue from activity', attempts, '.range a');
    await visit('/activity?period=30d');
    const latest = await href('.tick.failed');
    await check('problem in interval', latest, '[data-slot-problem]');
    await visit(latest);
    const problem = await href('[data-slot-problem]');
    await check('latest in interval', problem, '[data-slot-latest]');
    await check('back to results', problem, '#run > a');
    await check('same-page metric', attempts.split('#')[0] + '#main', '[data-metric="attempts"]');
    await check('next decisions', '/review', '.pagination a');
    await check('previous decisions', '/review?offset=100', '.pagination a');
    await check('paged inbox', '/messages?offset=50#directory', '[data-source-row]');
  }

  if (scenario === 'audit') {
    await visit('/');
    const detail = await get('.entry [data-open-action]').nth(1).getAttribute('href');
    const decision = await href('.planner [data-decision]');
    await check('third source', detail, '#detail [data-open-source]', {count:3});
    await visit(detail);
    const material = await href('#detail [data-open-source]');
    await check('source back to parent case', material, '[data-back-action]');
    await check('case to agenda', detail, '[data-return-row]');
    await check('case decision', await hrefFrom('/review', '.proposal-heading a[href^="/actions/"]'), '#detail [data-decision]');
    await check('brand', '/sources?kind=message', '.brand');
    await check('main menu', '/messages/audit-5#detail', '#menu-review');
    await check('sources tab', '/messages/audit-5#detail', '#tab-sources');
    await check('state tab', '/preview', '#menu-activity');
    await check('skip to content', '/', '.skip');
    await check('jump to undated', '/', '.undated-link');
    await check('jump to top', '/#main', 'footer a');
    await check('status history', '/sources?offset=50', '#settings .service-data a', {expand:'#settings > summary'});
    await check('agenda entry', '/', '.planner [data-open-action]');
    await check('agenda decision', '/', '.planner [data-decision]');
    await check('history switch', '/?history=1', '.switch');
    await check('decision count', '/', '.review-count');
    await check('full activity', '/', '.digest .more');
    await check('digest metric', '/', '.digest [data-metric]');
    await check('digest timeline', '/', '.digest a.tick');
    await check('activity timeline', '/activity?period=7d#results', 'a.tick');
    await check('activity metric', '/activity?period=7d#results', '[data-metric="message_new"]');
    const facts = '/activity?period=7d&metric=message_new#results';
    const run = await hrefFrom(facts, '.result-list .fact a[href^="/activity"]');
    await check('fact to run', facts, '.result-list .fact a[href^="/activity"]');
    await check('fact to source', run, '.result-list .fact a[href^="/sources/"]');
    await check('run to source', run, '#run .fact a[href^="/sources/"]');
    await check('run to case', run, '#run .fact[data-fact="supports"] a[href^="/actions/"]');
    await check('clear source filter', '/sources?kind=message', '.filters a[href="/sources"]');
    await check('select source filter', '/sources?offset=50#directory', '.filters a[href*="kind="]');
    await check('filtered source', '/sources?kind=school_event', '[data-source-row]');
    await check('next sources', '/sources', '.pagination a');
    await check('previous sources', '/sources?offset=50#directory', '.pagination a');
    await check('last source page', '/sources?offset=50#directory', '[data-source-row]', {count:2});
    for (const [panel, path] of [['message','/messages/audit-5#detail'],['source','/sources/message%3Aaudit-5?kind=message#detail']]) {
      await check(panel + ' to directory', path, '[data-return-row]');
      await check(panel + ' to case', path, '#detail [data-open-action]');
      await check(panel + ' to decision', path, '#detail [data-decision]');
    }
    await check('decisions to agenda', decision, '.switch');
    await check('proposal detail', '/review', '.proposal-heading a[href^="/actions/"]');
    await check('proposal evidence', '/review', '.proposal .evidence [data-open-source]', {expand:'.proposal .evidence > summary'});
    await check('offer message', '/review', '.offer-group a');
    await check('agenda issues', 'sample:issues', '.digest a[href$="#issues"]');
    await check('issue detail', 'sample:conflict', '#issues a');
    await check('current case', 'sample:conflict', '[role="alert"] a');
    await check('blocked offer', 'sample:conflict', '.proposal form a');
    await check('current offer', 'sample:offer-conflict', '[role="alert"] a');
    await check('data gap', 'sample:gap', '#source-health a', {expand:'#source-health > summary', count:2});
  }

  if (scenario === 'failure') {
    await check('preview decisions', '/preview', '.page-heading a');
    await check('preview case', '/preview', '.planned a[href^="/actions/"]');
    await check('repeated preview source', '/preview', '.planned a[href$="offer-1#detail"]', {count:2});
  }
  if (scenario === 'empty') {
    await check('empty history', '/', '.empty a[href="/?history=1"]');
    await check('empty activity', '/', '.empty a[href="/activity"]');
    await check('empty directory', '/messages', '.empty a');
    await check('empty decisions', '/review', '.empty a');
    await check('empty preview', '/preview', '.preview a');
    await check('shifted attempt', '/activity?metric=attempts#results', '[data-run-row] a', {change:'shifted'});
    await check('replaced digest tick', '/', 'a.tick', {change:'removed'});
    await check('replaced activity tick', '/activity?period=24h#results', 'a.tick', {change:'removed'});
  }
  await size(initial.width,initial.height);
  assert.deepEqual(errors, []);

  async function hrefFrom(path, selector) {
    await visit(path);
    return href(selector);
  }
}

module.exports = {panelReturnChecks};
