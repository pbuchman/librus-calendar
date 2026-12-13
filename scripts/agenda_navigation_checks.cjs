// Exercise history traversal and responsive layout with the browser's real navigation stack.
const assert = require('node:assert/strict');

async function navigationChecks({page, get, visit, size, focusIs, report}) {
  const errors = [];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(done)))));
  const message = '/messages/audit-5#detail';
  const decision = get('#detail [data-decision]').first();

  async function returnTo(link, name) {
    await link.evaluate(el => el.scrollIntoView({block:'center'}));
    const measure = () => link.evaluate(el => ({
      y:Math.round(el.getBoundingClientRect().top), scroll:scrollY, focused:el === document.activeElement
    }));
    await settle();
    const before = await measure();
    await link.click();
    await focusIs(get(new URL(page.url()).hash));
    await page.goBack();
    await settle();
    const after = await measure();
    report('UX01 11', 'Restore the departure link and reading position', {name,before,after});
    if (!after.focused || Math.abs(after.y-before.y) > 2 || Math.abs(after.scroll-before.scroll) > 2) {
      errors.push('Back: ' + name);
    }
  }

  await size(390,844);
  await visit(message);
  await focusIs(get('#detail'));
  assert.ok((await decision.boundingBox()).y > 2*844);
  await returnTo(decision, 'long message');
  await page.goForward();
  await focusIs(get(new URL(page.url()).hash));
  await page.goBack();
  await settle();
  await get('[data-return-row]').click();
  await focusIs(get('[data-message-row="audit-5"]'));
  await size(320,568);
  await visit('/');
  const row = await get('.entry').nth(2).getAttribute('id');
  await visit('/#' + row);
  await focusIs(get('#' + row));
  const metrics = get('.digest [data-metric]');
  assert.equal(await metrics.count(), 6);
  for (const stat of await metrics.all()) {
    await returnTo(stat, await stat.getAttribute('data-metric'));
    assert.equal(new URL(page.url()).hash, '#' + row);
  }

  for (const [url, link, widths, height] of [
    [message, decision, [897,896,897], 808],
    ['/activity?metric=attempts#results', get('[data-run-row] a').first(), [1280,844,1280], 720]
  ]) {
    await size(widths[0],height);
    await visit(url);
    await focusIs(get(new URL(page.url()).hash));
    for (const [index,width] of widths.entries()) {
      if (index) await size(width,height);
      else {
        for (let i=0; i<8 && !await link.evaluate(el => el === document.activeElement); i++) {
          await page.keyboard.press('Tab');
        }
        await focusIs(link);
      }
      await settle();
      const position = await link.evaluate(el => {
        const box = el.getBoundingClientRect(), style = getComputedStyle(el);
        const margin = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
        return {top:box.top-margin, bottom:box.bottom+margin, margin, scroll:scrollY,
                focused:el === document.activeElement && el.matches(':focus-visible')};
      });
      report('UX02 11 33', 'Keep full keyboard outline on screen during reflow', position);
      if (!position.focused || position.margin < 3 || position.top < 0 || position.bottom > height || !position.scroll) {
        errors.push('Reflow: ' + url + ' at ' + width);
      }
      // Start the reverse resize with the same link visible even when the first direction failed.
      await link.evaluate(el => el.scrollIntoView({block:'center'}));
    }
  }

  for (const [width,height] of [[320,568],[360,640],[1280,720]]) {
    await size(width,height);
    for (const method of ['keyboard','touch']) {
      await visit('/');
      const top = get('footer a');
      const geometry = await top.evaluate(el => ({lines:el.getClientRects().length,height:el.getBoundingClientRect().height}));
      if (method === 'keyboard') {
        await get('.digest .more').focus();
        await page.keyboard.press('Tab');
        await focusIs(top);
        await page.keyboard.press('Enter');
      } else await top.tap();
      await settle();
      const result = await page.evaluate(() => ({
        scroll:scrollY, menu:document.querySelector('.tabs').getBoundingClientRect().top,
        status:document.querySelector('#sync-summary').getBoundingClientRect().top
      }));
      report('UX03 46', 'One footer target returns to menu and data status', {method,...geometry,...result});
      if (result.scroll || result.menu < 0 || result.status < 0 || result.status >= height ||
          geometry.lines !== 1 || geometry.height < 44) errors.push('Top: ' + method + ' at ' + width);
    }
  }
  assert.deepEqual(errors, []);
}

module.exports = {navigationChecks};
