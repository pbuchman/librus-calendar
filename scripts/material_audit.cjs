// Audit the production templates and assets with synthetic responses only.
const fs = require('node:fs/promises');
const path = require('node:path');
const {materialMotion} = require('./material_motion_checks.cjs');
const [scratch, output, playwright, axeModule, executablePath, revision, mode, ...only] = process.argv.slice(2);
const { chromium } = require(playwright);
const axe = require(axeModule);
const origin = 'https://librus.example.test';
const sizes = [
  { name: 'desktop', viewport: { width: 1440, height: 1080 }, scale: 1 },
  { name: 'mobile', viewport: { width: 390, height: 844 }, scale: 1, hasTouch: true, isMobile: true },
  { name: 'narrow-text200', viewport: { width: 320, height: 640 }, scale: 2, hasTouch: true, isMobile: true },
];

// Freeze each computed size before scaling so inherited, rem and px text all grow once.
function scaleText() {
  const styles = [...document.querySelectorAll('body, body *')].filter(el => el instanceof HTMLElement).map(el => {
    const style = getComputedStyle(el);
    return [el, parseFloat(style.fontSize), parseFloat(style.lineHeight)];
  });
  const groups = new Map();
  for (const [el, size, line] of styles) {
    const rule = `font-size:${size * 2}px!important;` +
      (Number.isFinite(line) ? `line-height:${line * 2}px!important;` : '');
    if (!groups.has(rule)) groups.set(rule, groups.size);
    el.setAttribute('data-audit-text-scale', groups.get(rule));
  }
  const sheet = document.createElement('style');
  sheet.textContent = [...groups].map(([rule, index]) => `html [data-audit-text-scale="${index}"]{${rule}}`).join('\n');
  document.head.append(sheet);
}

function measurements(viewport) {
  const round = value => Math.round(value * 10) / 10;
  const rect = ({ x, y, width, height }) => ({ x: round(x), y: round(y), width: round(width), height: round(height) });
  const selector = el => el.id ? `#${el.id}` : `${el.localName}${[...el.classList].map(c => `.${c}`).join('')}`;
  const rendered = el => {
    const box = el.getBoundingClientRect();
    return box.width > 0 && box.height > 0 && el.checkVisibility({ visibilityProperty: true });
  };
  const label = el => (el.getAttribute('aria-label') || el.innerText || el.getAttribute('name') || '').trim().slice(0, 100);
  const rail = document.querySelector('.app-nav');
  const railStyle = rail && getComputedStyle(rail);
  const bottomOverlay = railStyle?.position === 'sticky' && railStyle.insetBlockEnd !== 'auto';
  function fullyVisible(el) {
    const box = el.getBoundingClientRect();
    let [top, right, bottom, left] = [0, viewport.width, viewport.height, 0];
    if (bottomOverlay && !rail.contains(el)) bottom = Math.min(bottom, rail.getBoundingClientRect().top);
    for (let parent = el.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      const css = getComputedStyle(parent);
      if (css.overflowX === 'visible' && css.overflowY === 'visible') continue;
      const clip = parent.getBoundingClientRect();
      if (css.overflowX !== 'visible') {
        left = Math.max(left, clip.left + parent.clientLeft);
        right = Math.min(right, clip.left + parent.clientLeft + parent.clientWidth);
      }
      if (css.overflowY !== 'visible') {
        top = Math.max(top, clip.top + parent.clientTop);
        bottom = Math.min(bottom, clip.top + parent.clientTop + parent.clientHeight);
      }
    }
    return box.top >= top - 1 && box.bottom <= bottom + 1 && box.left >= left - 1 && box.right <= right + 1;
  }
  const visible = query => [...document.querySelectorAll(query)].filter(rendered);
  const rows = Object.fromEntries(['entry', 'proposal'].map(name => {
    const items = visible(`.${name}`).map(el => {
      const heading = el.querySelector('h2,h3') || el;
      return { selector: selector(el), title: label(heading), fontSize: getComputedStyle(heading).fontSize,
        ...rect(el.getBoundingClientRect()), fullyVisible: fullyVisible(el) };
    });
    return [name, { total: items.length, fullyVisible: items.filter(item => item.fullyVisible).length, items }];
  }));
  const controls = 'a[href], button, input:not([type=hidden]), summary, select, textarea, [role=button], [role=checkbox], [role=radio]';
  const active = visible(controls).filter(el => !el.matches(':disabled,[aria-disabled=true],.skip'));
  const targets = active.map(el => {
    const hit = el.matches('input[type=checkbox],input[type=radio]') ? el.labels?.[0] || el : el;
    return { selector: selector(el), label: label(el), hit: selector(hit), ...rect(hit.getBoundingClientRect()) };
  });
  const fonts = {};
  for (const el of visible('body, body *')) {
    if (!el.matches('input, select, textarea') && ![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const { fontSize, fontFamily, fontWeight, lineHeight } = getComputedStyle(el);
    const key = [fontFamily, fontSize, fontWeight, lineHeight].join(' | ');
    fonts[key] = (fonts[key] || 0) + 1;
  }
  const overflowing = el => {
    const box = el.getBoundingClientRect();
    const parentScrolls = node => {
      for (let p = node.parentElement; p && p !== document.body; p = p.parentElement) {
        if (/^(auto|scroll)$/.test(getComputedStyle(p).overflowX) && p.scrollWidth > p.clientWidth + 1) return true;
      }
      return false;
    };
    if ((box.left < -1 || box.right > viewport.width + 1) && !parentScrolls(el)) return true;
    return el.clientWidth > 0 && !el.matches('input,select,textarea') &&
      !/^(auto|scroll)$/.test(getComputedStyle(el).overflowX) && el.scrollWidth > el.clientWidth + 1;
  };
  const pageWidth = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth);
  const clipped = [...new Set([...active, ...visible('main .verbatim, #google-calendar strong')])]
    .filter(overflowing).map(el => ({ selector: selector(el), label: label(el), ...rect(el.getBoundingClientRect()),
      clientWidth: el.clientWidth, scrollWidth: el.scrollWidth }));
  return { viewport, layoutWidth: document.documentElement.clientWidth,
    visualViewport: { width: visualViewport.width, height: visualViewport.height },
    clock: document.querySelector('#sync-summary')?.dataset.asOf, pageWidth, overflowPx: Math.max(0, pageWidth - viewport.width), clipped, rows, fonts, targets,
    targetsUnder24: targets.filter(target => target.height < 24 || target.width < 24).length,
    targetsUnder48: targets.filter(target => target.height < 48 || target.width < 48).length };
}

async function runProfile(browser, profile, fixtures, staticFiles) {
  const { name, scale, ...options } = profile;
  const slug = `${name}-${options.colorScheme}`;
  const context = await browser.newContext({ ...options, locale: 'pl-PL', timezoneId: 'Europe/Warsaw',
    reducedMotion: 'reduce', deviceScaleFactor: 1, serviceWorkers: 'block' });
  const results = [];
  const folder = path.join(output, slug);
  await fs.mkdir(folder, { recursive: true });
  try {
    let current;
    await context.route('**/*', route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== origin || request.method() !== 'GET') return route.abort();
      if (staticFiles.has(url.pathname)) return route.fulfill({ path: staticFiles.get(url.pathname) });
      if (url.pathname === '/activity/summary') {
        if (current.summaryFailure) return route.fulfill({ status: 503, body: 'Fictional refresh failure' });
        return route.fulfill({ path: path.join(scratch, `summary-${current.seed}.html`), contentType: 'text/html; charset=utf-8' });
      }
      if (request.isNavigationRequest() && request.url() === new URL(current.url, origin).href.split('#')[0]) {
        return route.fulfill({ path: path.join(scratch, current.name + '.html'), status: current.status,
          contentType: current.contentType });
      }
      return route.abort();
    });
    const page = await context.newPage();
    // Six simultaneous Chrome profiles can spend most of a step waiting for a full-page capture.
    page.setDefaultTimeout(90000);
    for (const fixture of fixtures) {
      current = fixture;
      const appDocument = fixture.contentType.startsWith('text/html');
      const result = { ...fixture, profile, appDocument, capture: slug + '/' + fixture.name };
      results.push(result);
      try {
        await page.goto('about:blank');
        const response = await page.goto(origin + fixture.url, { waitUntil: 'load' });
        if (response?.status() !== fixture.status) throw Error(`Unexpected status ${response?.status()}`);
        for (const step of fixture.openSteps) await page.locator(step).first().click({ noWaitAfter: true });
        if (fixture.fill) await page.locator(fixture.fill[0]).first().fill(fixture.fill[1]);
        if (fixture.summaryFailure) await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
        await page.locator(fixture.ready).first().waitFor({ state: 'visible' });
        if (scale === 2) await page.evaluate(scaleText);
        await page.evaluate(async () => {
          await document.fonts.ready;
          window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        });
        result.measures = await page.evaluate(measurements, options.viewport);
        if (!appDocument) {
          result.axe = { skipped: 'HTTP response rendered by the browser without an app document template' };
        } else {
          await page.evaluate(axe.source);
          result.axe = await page.evaluate(async () => {
            const { violations, incomplete } = await window.axe.run({ resultTypes: ['violations', 'incomplete'] });
            const findings = rules => rules.map(({ id, impact, description, helpUrl, nodes }) => ({
              id, impact, description, helpUrl, nodes: nodes.map(({ target, impact, failureSummary }) => ({ target, impact, failureSummary })),
            }));
            return { violations: findings(violations), incomplete: findings(incomplete) };
          });
        }
        await page.screenshot({ path: path.join(folder, fixture.name + '.png'), fullPage: true, animations: 'disabled' });
        await fs.writeFile(path.join(folder, fixture.name + '.aria.yml'), await page.locator('body').ariaSnapshot(), 'utf8');
        if (fixture.name === 'settings' && name !== 'narrow-text200') {
          result.motion = await materialMotion(page, page.locator('#sync-control button'));
        }
      } catch (error) {
        result.error = String(error);
        process.stderr.write(`${slug}/${fixture.name}: ${error}\n`);
      }
    }
  } finally {
    await context.close();
  }
  return results;
}

(async () => {
  const manifest = JSON.parse(await fs.readFile(path.join(scratch, 'manifest.json'), 'utf8')).map(fixture => ({
    ...fixture, contentType: fixture.contentType ?? (fixture.status === 404 ? 'application/json' : 'text/html; charset=utf-8'),
  }));
  const fixtures = only.length ? manifest.filter(state => only.includes(state.name)) : manifest;
  if (new Set(only).size > fixtures.length) throw Error('Unknown --state filter');
  const directory = path.resolve(__dirname, '../app/static');
  const staticFiles = new Map((await fs.readdir(directory, { recursive: true })).map(p => ['/static/' + p, path.join(directory, p)]));
  const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : { channel: 'chrome' }) });
  try {
    const profiles = sizes.flatMap(size => ['light', 'dark'].map(colorScheme => ({ ...size, colorScheme })));
    const results = (await Promise.all(profiles.map(profile => runProfile(browser, profile, fixtures, staticFiles)))).flat();
    const errors = results.filter(result => result.error);
    const overflow = results.filter(({ appDocument, measures }) => appDocument && measures &&
      (measures.overflowPx > 1 || measures.clipped.length));
    const serious = results.filter(({ axe }) => axe?.violations?.some(rule => ['serious', 'critical'].includes(rule.impact)));
    await fs.writeFile(path.join(output, 'report.json'), JSON.stringify({ revision, browser: browser.version(),
      playwright: require(path.join(path.dirname(require.resolve(playwright)), 'package.json')).version,
      axe: axe.version, errors: errors.map(r => r.capture), overflow: overflow.map(r => r.capture),
      serious: serious.map(r => r.capture), results }, null, 2) + '\n');
    console.log(`${results.length} captures: ${errors.length} errors, ${overflow.length} overflow, ${serious.length} serious/critical axe`);
    for (const {capture, measures} of overflow) {
      const {overflowPx, clipped} = measures;
      console.error(JSON.stringify({capture, overflowPx,
        clipped: clipped.map(({selector, x, width, clientWidth, scrollWidth}) =>
          ({selector, x, width, clientWidth, scrollWidth}))}));
    }
    if (errors.length || (mode === 'check' && (overflow.length || serious.length))) process.exitCode = 1;
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
