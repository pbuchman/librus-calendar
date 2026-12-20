// Check what the reader sees on arrival as well as the target of Back.
const assert = require('node:assert/strict');

async function linkChecks({scenario, page, get, visit, size, report}) {
  const offerCount = {audit:1, default:1, failure:2}[scenario];
  if (!offerCount) return;
  const initial = page.viewportSize();
  const errors = [];
  const settle = () => page.evaluate(() => new Promise(done =>
    requestAnimationFrame(() => requestAnimationFrame(done))));
  const center = async link => {
    await link.evaluate(el => el.scrollIntoView({block:'center'}));
    await settle();
    return (await link.boundingBox()).y;
  };
  const back = async (link, y) => {
    await page.goBack();
    await settle();
    return link.evaluate((el, top) => {
      const box = el.getBoundingClientRect();
      return document.activeElement === el && box.top >= 0 && box.bottom <= innerHeight &&
        (top === null || Math.abs(box.top - top) <= 2);
    }, y);
  };

  const landscape = scenario === 'default' ? [760,360] : [844,390];
  for (let i=0; i<offerCount; i++) {
    for (const [width,height] of [landscape, [...landscape].reverse()]) {
      for (const method of ['click','Enter']) {
        await size(width,height);
        await visit('/review');
        const links = get('.offer-group .proposal-heading a');
        assert.equal(await links.count(), offerCount);
        const link = links.nth(i);
        const origin = await link.getAttribute('id');
        const card = await link.evaluate(el => el.closest('.offer-group').id);
        const message = (await link.getAttribute('href')).split('#')[0];
        await center(link);
        if (method === 'click') await link.click();
        else await link.press('Enter');
        await settle();
        const arrived = await get('article#detail').evaluate(el => {
          const title = el.querySelector('h2').getBoundingClientRect();
          const body = el.querySelector('.material-body .verbatim').getBoundingClientRect();
          return {target:el.matches(':target'), focused:el === document.activeElement,
                  title:Math.round(title.top), text:Math.round(body.top),
                  visible:title.top >= 0 && title.bottom <= innerHeight && body.top + 24 <= innerHeight};
        });
        assert.equal(new URL(page.url()).pathname, message);
        await page.keyboard.press('Tab');
        const next = await get('#detail [data-return-row]').evaluate(el => el === document.activeElement);
        await size(height,width);
        const returned = await back(get('#' + origin), null) && new URL(page.url()).hash === '#' + card;
        const pass = arrived.target && arrived.focused && arrived.visible && next && returned;
        report('UX11 08 46', 'Open at the message, Tab inside it and return to the same offer after rotation',
               {offer:i+1,width,height,method,...arrived,next,returned,pass});
        if (!pass) errors.push('offer ' + i + ' ' + method + ' ' + width);
      }
    }
  }

  async function names(path, selector, count) {
    await size(390,844);
    await visit(path);
    const links = get(selector);
    assert.equal(await links.count(), count);
    const targets = new Set(), labels = new Set();
    let unique = true, returned = true;
    for (const link of await links.all()) {
      const label = await link.getAttribute('aria-label') || await link.innerText();
      const visible = await link.innerText();
      const matches = page.getByRole('link', {name:label,exact:true});
      const id = await link.getAttribute('id');
      const address = page.url();
      const url = new URL(await link.getAttribute('href'), address);
      targets.add(url.href);
      labels.add(label);
      const exact = label.startsWith(visible + ', ') && await matches.count() === 1 &&
                    await matches.getAttribute('id') === id;
      unique &&= exact;
      const y = await center(link);
      await (exact ? matches : link).press('Enter');
      await settle();
      assert.equal(page.url(), url.href);
      assert.equal(await get('#detail').getAttribute('data-action-id'), url.pathname.split('/').at(-1));
      const same = await back(get('#' + id), y);
      returned &&= same && page.url() === address;
    }
    const pass = unique && returned && labels.size === count && targets.size === count;
    report('UX12 U03 23 44', 'Each exact accessible name opens one matching case and Back restores the link',
           {targets:targets.size,names:labels.size,unique,returned,pass});
    if (!pass) errors.push('links ' + path);
  }
  if (scenario === 'audit') {
    await names('/messages/audit-2#detail', '.related [data-open-action]', 2);
    await names('/sources/message%3Aaudit-2?kind=message#detail', '.related [data-open-action]', 2);
  }
  if (scenario === 'default') await names('/messages/demo-training-choice#detail', '.related [data-open-action]', 3);
  if (scenario !== 'audit') await names('/preview', '.planned a[id^="preview-case-"]', scenario === 'failure' ? 3 : 2);
  await size(initial.width,initial.height);
  assert.deepEqual(errors, []);
}

module.exports = {linkChecks};
