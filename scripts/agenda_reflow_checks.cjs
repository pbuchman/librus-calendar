// Resize real pages without re-focusing or scrolling the target back into view.
const assert = require('node:assert/strict');

async function reflowChecks({scenario, page, get, visit, size, focusIs, report}) {
  if (!['history','audit'].includes(scenario)) return;
  const initial = page.viewportSize();
  const failures = [];
  // The detail moves beside the list above the 61rem breakpoint.
  const phone = [390,844], rotated = [844,390], narrow = [976,720], wide = [977,720];
  const bothWays = (a,b) => [[a,b],[b,a]];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const record = (ids, name, from, before, after, pass) => {
    report(ids, name, {from,before,after,pass});
    if (!pass) failures.push(name + ' from ' + from);
  };
  const position = locator => locator.evaluate(el => {
    const box = el.getBoundingClientRect(), style = getComputedStyle(el);
    const margin = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
    return {top:Math.round(box.top),bottom:Math.round(box.bottom),margin,
            focused:document.activeElement === el,within:el.matches(':focus-within'),
            visible:box.width > 0 && box.height > 0 && box.left >= margin &&
                    box.right <= innerWidth - margin && box.top >= margin && box.bottom <= innerHeight - margin};
  });
  async function resize(from, to) {
    const url = page.url();
    assert.deepEqual(page.viewportSize(), {width:from[0],height:from[1]});
    await size(...to);
    await settle();
    assert.equal(page.url(), url);
  }
  async function wheelTo(target, y) {
    const delta = Math.round((await target.boundingBox()).y - y);
    await page.mouse.wheel(0, delta);
    await page.waitForFunction(([el,y]) => Math.abs(el.getBoundingClientRect().top - y) < 3,
                               [await target.elementHandle(),y]);
    await settle();
  }

  if (scenario === 'history') {
    const activity = '/activity?period=24h&metric=ok#results';
    for (const [from,to] of [...bothWays(wide,narrow), ...bothWays([1280,720],[844,720])]) {
      await size(...from);
      await visit(activity);
      await focusIs(get('#results'));
      for (const name of ['results','run']) {
        const section = get('#' + name);
        if (name === 'run') {
          await get('[data-run-row] a').first().press('Enter');
          await page.reload();
          await focusIs(section);
        }
        const target = name === 'results' ? get('#results-heading') : section;
        const before = await position(target);
        assert.ok(before.visible && (await position(section)).focused);
        await resize(from,to);
        const after = await position(target);
        record('UX02 33 46', name + ' heading or complete focus ring', from, before, after,
               after.visible && (await position(section)).focused && (name === 'results' || after.margin >= 6));
        await size(...from);
      }
      const row = get('[data-run-row]').nth(13);
      await wheelTo(row, 90);
      const before = await position(row);
      assert.ok((await position(get('#run'))).bottom < 0);
      await resize(from,to);
      const after = await position(row);
      record('UX02 33', 'Keep reading below an old attempt', from, before, after,
             after.visible && (await position(get('#run'))).bottom < 0);
    }
  } else {
    await nativeFields();
    await draftBetweenFields();
    await reading();
    await paragraphs();
    await menuZoom();
  }
  await size(initial.width,initial.height);
  assert.deepEqual(failures, []);

  // Page-scale emulation changes VisualViewport without narrowing the CSS layout.
  async function menuZoom() {
    const cdp = await page.context().newCDPSession(page);
    const order = ['skip-to-content','site-home','menu-agenda','menu-review','menu-sources','menu-state',
                   'settings','tab-sources','menu-messages'];
    try {
      for (const from of [[1280,720],[1440,900]]) {
        await size(...from);
        await visit('/messages');
        await cdp.send('Emulation.setPageScaleFactor', {pageScaleFactor:2});
        await settle();
        for (const [key,targets] of [['Tab',order],['Shift+Tab',order.slice(0,-1).reverse()]]) {
          for (const id of targets) {
            await page.keyboard.press(key);
            await settle();
            const result = await page.evaluate(() => {
              const el = document.activeElement, v = visualViewport;
              const r = el.getBoundingClientRect(), style = getComputedStyle(el);
              const margin = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
              const inside = (box, pad) => box.left - pad >= v.offsetLeft &&
                box.top - pad >= v.offsetTop && box.right + pad <= v.offsetLeft + v.width &&
                box.bottom + pad <= v.offsetTop + v.height;
              const range = document.createRange();
              range.selectNodeContents(el.querySelector('.app-nav-label') || el);
              const label = [...range.getClientRects()];
              return {id:el.id || (el.matches('#settings > summary') && 'settings'),
                      scale:v.scale,width:innerWidth,x:v.offsetLeft,end:v.offsetLeft+v.width,
                      left:r.left,right:r.right,ring:margin >= 6 && inside(r,margin),
                      name:label.length > 0 && label.every(box => inside(box,0))};
            });
            record('V07 33 35', 'Show the full menu name and focus ring at page scale 2',
                   from, {id,key}, result, result.scale === 2 && result.width === from[0] &&
                   result.id === id && result.ring && result.name);
            if (key === 'Tab' && id === 'menu-sources') {
              const position = () => page.evaluate(() => [visualViewport.pageLeft,visualViewport.pageTop]);
              const before = await position();
              await page.mouse.move(180,135);
              await page.mouse.wheel(-280,256);
              await page.waitForFunction(([x,y]) =>
                visualViewport.pageLeft !== x || visualViewport.pageTop !== y, before);
              await settle();
              const panned = await position();
              await settle();
              assert.deepEqual(await position(), panned);
              assert.equal(await page.evaluate(() => document.activeElement.id), id);
            }
          }
        }
        await cdp.send('Emulation.setPageScaleFactor', {pageScaleFactor:1});
      }
    } finally {
      await cdp.detach();
    }
  }

  async function draftBetweenFields() {
    for (const [from,to] of bothWays(phone,rotated)) {
      await size(...from);
      await visit('/review');
      const card = get('.decisions [data-proposal-id]:has(button[value=approve])');
      const title = card.locator('[name=title]');
      const time = card.locator('[name=start_time]');
      await title.fill('Termin po zmianie');
      await time.fill('17:15');
      await page.mouse.click(3, 55);
      // The reading line lands in the gap just below the edited field.
      await wheelTo(title, from[1]/2 - (await title.boundingBox()).height - 3);
      const before = await position(title);
      assert.ok(before.visible && !before.focused);
      await resize(from,to);
      const after = await position(title);
      record('33 46', 'Keep the edited field by a form gap', from, before, after,
             after.visible && !after.focused && await title.inputValue() === 'Termin po zmianie' &&
             await time.inputValue() === '17:15');
      await card.locator('button[type=reset]').click();
    }
  }

  async function nativeFields() {
    for (const type of ['date','time']) {
      for (const [from,to] of [...bothWays(phone,[760,844]), ...bothWays(wide,narrow),
                               ...bothWays(phone,rotated), ...bothWays([768,1024],[896,1024])]) {
        await size(...from);
        await visit('/review');
        const card = get('.decisions [data-proposal-id]:has(button[value=approve])');
        if (type === 'date') await card.locator('[name=all_day]').check();
        const field = card.locator('input[type=' + type + ']').last();
        const approve = card.locator('button[value=approve]');
        await card.locator('.evidence > summary').focus();
        for (let n=0; n<24 && !await approve.evaluate(el => el === document.activeElement); n++) {
          await page.keyboard.press('Tab');
        }
        await focusIs(approve);
        // First the native picker button, then a segment of the date or time.
        for (const part of ['picker','segment']) {
          await page.keyboard.press('Shift+Tab');
          await focusIs(field);
          await settle();
          const value = await field.inputValue();
          const before = await position(field);
          assert.ok(before.focused && before.within && before.bottom > 0 && before.top < from[1]);
          await resize(from,to);
          const after = await position(field);
          record('UX02 33 46', type + ' ' + part, from, before, after,
                 after.visible && after.focused && after.within && after.margin >= 6 && await field.inputValue() === value);
          await size(...from);
        }
      }
    }
  }

  // Identify an actual word around the middle of the old window. Do not
  // rely on the application's anchor, scroll offset or focused container.
  async function paragraphs() {
    for (const url of ['/messages/audit-6#detail', '/sources/message%3Aaudit-6?kind=message#detail']) {
      for (const [from,to] of bothWays(phone,rotated)) {
        for (const section of [3,15,32]) {
          await size(...from);
          await visit(url);
          await page.reload();
          await focusIs(get('#detail'));
          if (section === 15) await page.mouse.click(3, 55);
          const body = get('#detail .material-body .verbatim');
          const y = await body.evaluate((el,index) => {
            const range = new Range();
            range.setStart(el.firstChild, el.textContent.indexOf('Zajęcia ' + index + '.'));
            range.setEnd(el.firstChild, range.startOffset + 1);
            return range.getBoundingClientRect().top;
          }, section);
          // Leave the preceding blank paragraph in the upper reading area.
          const start = await page.evaluate(() => scrollY);
          const delta = Math.round(y - 145);
          await page.mouse.wheel(0, delta);
          await page.waitForFunction(y => Math.abs(scrollY - y) < 3, start + delta);
          await settle();
          const word = await body.evaluateHandle(el => {
            const range = new Range();
            const text = el.firstChild;
            for (const match of text.data.matchAll(/\S+/gu)) {
              range.setStart(text, match.index);
              range.setEnd(text, match.index + match[0].length);
              if (range.getBoundingClientRect().bottom >= innerHeight / 2) return range;
            }
            throw Error('No readable word in the middle of the letter');
          });
          const measure = () => word.evaluate(range => {
            const b = range.getBoundingClientRect();
            return {top:Math.round(b.top), bottom:Math.round(b.bottom), offset:range.startOffset,
                    readable:b.width > 0 && b.top >= innerHeight * .04 && b.bottom <= innerHeight * .93};
          });
          const before = await measure();
          assert.ok(before.readable);
          await resize(from,to);
          const after = await measure();
          record('UX10 11 16', 'Same word after scrolling ' + url.split('/')[1] + ', section ' + section, from,
                 before, after, after.readable && before.offset === after.offset);
          await word.dispose();
        }
      }
    }
  }

  async function reading() {
    for (const [from,to] of [...bothWays(phone,rotated), ...bothWays(wide,narrow)]) {
      // Keep enough rows below the detail in the desktop side-by-side layout.
      const filter = from[1] === 720 ? '' : '?kind=message';
      const path = '/sources/message%3Aaudit-5' + filter + '#detail';
      await size(...from);
      await visit(path);
      const article = get('#detail'), title = article.locator('h2').first();
      await focusIs(article);
      const start = await position(title);
      await resize(from,to);
      const heading = await position(title);
      record('UX10 11', 'Initial message heading', from, start, heading,
             start.visible && heading.visible && (await position(article)).focused);

      await size(...from);
      await visit('/messages/audit-5#detail');
      await focusIs(article);
      const text = article.locator('.material-body .verbatim');
      // Track the same character in a single paragraph spanning multiple screens.
      const marker = await text.evaluateHandle(el => {
        const range = document.createRange();
        range.setStart(el.firstChild, Math.floor(el.firstChild.length / 2));
        range.setEnd(el.firstChild, range.startOffset + 1);
        return range;
      });
      const line = () => marker.evaluate(r => Math.round(r.getBoundingClientRect().top));
      await page.mouse.wheel(0, (await line()) - 120);
      await page.waitForFunction(r => Math.abs(r.getBoundingClientRect().top - 120) < 3, marker);
      await settle();
      const beforeText = await line();
      await resize(from,to);
      const afterText = await line();
      record('UX10 11', 'Keep the same passage in view', from, beforeText, afterText,
             Math.abs(afterText - beforeText) < 80 && (await position(article)).focused);
      await marker.dispose();

      await size(...from);
      await visit(path);
      await focusIs(article);
      const decision = get('#detail [data-decision]').first();
      await wheelTo(decision, from[1] > 700 ? 231 : 146);
      assert.ok((await position(article)).focused && (await position(title)).bottom < 0);
      const beforeLink = await position(decision);
      await resize(from,to);
      const afterLink = await position(decision);
      record('UX10 11', 'Manual scroll to a related decision', from, beforeLink, afterLink,
             afterLink.visible && Math.abs(afterLink.top - beforeLink.top) < 80 && (await position(article)).focused);
      await decision.focus();
      await decision.evaluate(el => el.scrollIntoView({block:'center'}));
      await settle();
      const focused = await position(decision);
      await resize(to,from);
      const link = await position(decision);
      record('UX02 UX10 11', 'Real focus on the decision', to, focused, link, link.visible && link.focused);
      await article.locator('[data-return-row]').click();
      await focusIs(get('[data-source-row="message:audit-5"]'));
      const query = new URL(page.url()).searchParams;
      assert.equal(query.get('kind'), filter ? 'message' : null);
      assert.equal(query.get('offset'), '0');

      for (const focus of ['link','margin']) {
        await size(...from);
        await visit(path);
        await focusIs(article);
        if (focus === 'link') await article.locator('[data-return-row]').focus();
        else await page.mouse.click(3, 60);
        await wheelTo(decision, from[1] > 700 ? 231 : 146);
        const before = await position(decision);
        const previous = await page.evaluateHandle(() => document.activeElement);
        await resize(from,to);
        const after = await position(decision);
        record('UX02 UX10 11', 'Read away from old focus: ' + focus, from, before, after,
               after.visible && Math.abs(after.top - before.top) < 80 &&
               await previous.evaluate(el => el === document.activeElement));
        await previous.dispose();
      }

      await size(...from);
      await visit('/sources');
      const rows = get('[data-source-row]');
      await rows.nth(42).click();
      await page.reload();
      await focusIs(article);
      // The first rows may already be in use while the end of a short
      // material still shows above or beside them.
      const first = rows.nth(from === wide ? 1 : 0);
      await wheelTo(first, from === wide ? 70 : 91);
      const end = await position(article);
      assert.ok(end.focused && end.top < 0 && end.bottom > 0, JSON.stringify({from, end}));
      const near = await position(first);
      await resize(from,to);
      const result = await position(first);
      record('UX10 16', 'Keep reading where list and material meet', from, near, result,
             result.visible && Math.abs(result.top - near.top) < 50);
      await size(...from);
      const row = rows.nth(43);
      await wheelTo(row, from[1] > 700 ? 72 : 90);
      const beforeRow = await position(row);
      assert.ok((await position(article)).focused && (await position(article)).bottom < 0);
      await resize(from,to);
      const afterRow = await position(row);
      record('UX10 16', 'Keep source row 44 after leaving the material', from, beforeRow, afterRow,
             afterRow.visible && Math.abs(afterRow.top - beforeRow.top) < 50 && (await position(article)).bottom < 0);
    }
  }
}

module.exports = {reflowChecks};
