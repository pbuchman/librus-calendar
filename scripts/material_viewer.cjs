const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {materialMotion} = require('./material_motion_checks.cjs');

async function settingsFromStdin() {
  process.stdin.setEncoding('utf8');
  let input = '';
  for await (const chunk of process.stdin) input += chunk;
  return JSON.parse(input);
}

const variants = [
  { name: 'desktop-light', width: 1440, height: 900, colorScheme: 'light', scale: 1 },
  { name: 'desktop-dark', width: 1440, height: 900, colorScheme: 'dark', scale: 1 },
  { name: 'mobile-light', width: 320, height: 844, colorScheme: 'light', scale: 1 },
  { name: 'mobile-dark-200', width: 320, height: 844, colorScheme: 'dark', scale: 2 },
];

function statesFor({source, production, pair}) {
  return {
    archive: '/',
    'archive-filtered': '/?q=ceramiki',
    'archive-empty': '/?q=brak-fikcyjnych-wynikow',
    'archive-detail': `/?item=${source}`,
    production: '/?page=production',
    'production-detail': `/?page=production&event=${production}`,
    'production-empty': '/?page=production&q=brak-fikcyjnych-wynikow',
    timeline: '/?page=timeline',
    'timeline-step': '/?page=timeline&step=10',
    'timeline-choice': '/?page=timeline&step=12',
    'timeline-error': '/?page=timeline&step=-1',
    baseline: '/?page=baseline',
    'baseline-absent': '/?page=baseline&fixture=absent',
    'baseline-running': '/?page=baseline&fixture=running',
    'baseline-calendar': '/?page=baseline&tab=calendar',
    'baseline-history': '/?page=baseline&tab=history',
    'baseline-choices': '/?page=baseline&tab=choices',
    'baseline-detail': `/?page=baseline&case=${pair}`,
    assessment: '/?page=assessment',
    'assessment-absent': '/?page=assessment&fixture=absent',
    'assessment-revision': '/?page=assessment&rev=1',
    stage8: '/?page=stage8',
    'stage8-absent': '/?page=stage8&fixture=absent',
    'stage8-running': '/?page=stage8&fixture=running',
    'stage8-empty': '/?page=stage8&q=brak-fikcyjnych-wynikow',
    'stage8-calendar': '/?page=stage8&tab=calendar&show=sol',
    'stage8-history': '/?page=stage8&tab=history',
    'stage8-old': '/?page=stage8&base=old',
    'stage8-detail': `/?page=stage8&case=${pair}`,
    stage9: '/?page=stage9',
    'stage9-absent': '/?page=stage9&fixture=absent',
    'stage9-blind': '/?page=stage9&fixture=blind',
    'stage9-filtered': '/?page=stage9&pair=BC&grade=unknown',
    'stage9-detail': '/?page=stage9&case=1',
    'stage9-blind-detail': '/?page=stage9&fixture=blind&case=1',
    'unknown-route': '/unknown',
    'archive-imports': ['/', /^Importy i luki/],
    'timeline-known-versions': ['/?page=timeline', /^Znane wersje/],
    'timeline-known-gaps': ['/?page=timeline', /^Luki w pełnym zbiorze/],
    'timeline-production-operations': ['/?page=timeline', /^Operacje PROD do tej chwili/],
    'baseline-method': ['/?page=baseline', 'Co obejmuje porównanie?'],
    'baseline-open-proposals': ['/?page=baseline&tab=history', 'Otwarte propozycje'],
    'assessment-source': ['/?page=assessment', 'Oryginalna treść'],
    'stage8-earlier-trace': [`/?page=stage8&case=${pair}`, 'Pierwszy SOL'],
    'stage9-billing': ['/?page=stage9', 'Rozliczenie'],
    'stage9-source': ['/?page=stage9&case=1', /^Źródło 1 ·/],
  };
}

async function snapshot(page, axeSource, folder, name, url, variant, disclosure) {
  const response = await page.goto(url, {waitUntil:'load'});
  const status = name === 'timeline-error' ? 400 : name === 'unknown-route' ? 404 : 200;
  assert.equal(response.status(), status, name);
  if (variant.scale !== 1) {
    await page.evaluate(scale => {
      const elements = [...document.querySelectorAll('html, body, body *')];
      const fontSizes = elements.map(el => parseFloat(getComputedStyle(el).fontSize));
      elements.forEach((el, index) => { el.style.fontSize = `${fontSizes[index] * scale}px`; });
    }, variant.scale);
  }
  if (disclosure) {
    const summary = page.locator('summary').filter({hasText:disclosure}).first();
    await summary.focus();
    await page.keyboard.press('Enter');
    assert.equal(await summary.locator('..').getAttribute('open'), '');
    await page.evaluate(() => window.scrollTo(0, 0));
  }
  await page.screenshot({path:path.join(folder, `${name}.png`), fullPage:true, animations:'disabled'});
  const tree = await page.locator('body').ariaSnapshot();
  await fs.writeFile(path.join(folder, `${name}.aria.yml`), tree);
  // DevTools evaluation avoids adding an application script or relaxing its CSP.
  const axe = await page.evaluate(`${axeSource}\naxe.run({runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']}})`);
  await fs.writeFile(path.join(folder, `${name}.axe.json`), JSON.stringify(axe.violations, null, 2));
  const metrics = await page.evaluate(() => {
    const main = document.querySelector('main') || document.body;
    const rows = [...main.querySelectorAll('.item, a.line, .viewer-row, a.viewer-comparison, table tr')];
    const controls = [...main.querySelectorAll('a[href], summary, button, select, input:not([type=hidden])')]
      .filter(el => el.getClientRects().length > 0);
    const rects = controls.map(el => el.getBoundingClientRect());
    const title = main.querySelector('h1');
    const scores = main.querySelector('.viewer-score .viewer-scroll');
    return {
      title: title?.textContent.trim(),
      totalRows: rows.length,
      visibleRows: rows.filter(el => {
        const box = el.getBoundingClientRect();
        return box.height > 0 && box.top >= 0 && box.bottom <= innerHeight;
      }).length,
      viewport: innerWidth,
      documentWidth: document.documentElement.scrollWidth,
      documentHeight: document.documentElement.scrollHeight,
      scoreTableOverflow: scores ? scores.scrollWidth - scores.clientWidth : null,
      controls: controls.length,
      controlsBelow24: rects.filter(rect => rect.height < 24 || rect.width < 24).length,
      primaryActions: controls.filter(el => el.matches('button, input, select')).map(el => {
        const target = el.matches('input[type=checkbox]') && el.labels.length ? el.labels[0] : el;
        const {height, width} = target.getBoundingClientRect();
        return {name: el.getAttribute('name') || el.textContent.trim(), height, width};
      }),
      textSize: parseFloat(getComputedStyle(main).fontSize),
      htmlTextSize: parseFloat(getComputedStyle(document.documentElement).fontSize),
      font: getComputedStyle(main).fontFamily,
      pageBackground: getComputedStyle(document.body).backgroundColor,
      headingSize: title ? parseFloat(getComputedStyle(title).fontSize) : null,
    };
  });
  return {status, ...metrics, findings: axe.violations.map(({id, impact, nodes}) => ({id, impact, count:nodes.length}))};
}

async function archiveJourney(page, base) {
  await page.goto(base);
  const search = page.locator('input[name=q]');
  await search.focus();
  await page.keyboard.type('ceramiki');
  await page.keyboard.press('Enter');
  await page.getByRole('heading', {name:'Wyniki · 3', exact:true}).waitFor();
  const result = page.getByRole('link', {name:'Fikcyjne warsztaty z ceramiki', exact:true});
  await result.focus();
  await page.keyboard.press('Enter');
  await page.getByRole('heading', {name:'Fikcyjne warsztaty z ceramiki', exact:true, level:1}).waitFor();
  assert.equal(await page.locator('main script').count(), 0);
  assert.match(await page.getByText('Przynieś fartuch.', {exact:false}).innerText(), /<script>to jest treść źródła<\/script>/);
  await page.reload();
  await page.getByRole('heading', {name:'Fikcyjne warsztaty z ceramiki', exact:true, level:1}).waitFor();
  await page.goBack();
  await page.getByRole('heading', {name:'Wyniki · 3', exact:true}).waitFor();
  assert.equal(await search.inputValue(), 'ceramiki');
  await search.fill('xxyyzz');
  await page.keyboard.press('Enter');
  await page.getByRole('heading', {name:'Wyniki · 0', exact:true}).waitFor();
  await page.getByRole('link', {name:'Wyczyść', exact:true}).click();
  await page.getByRole('heading', {name:'Wyniki · 12', exact:true}).waitFor();
  assert.equal(await search.inputValue(), '');
  const imports = page.getByText(/^Importy i luki/);
  await imports.focus();
  const focus = await imports.evaluate(el => {
    const {outlineStyle, outlineWidth, outlineColor} = getComputedStyle(el);
    return {visible:el.matches(':focus-visible'), outlineStyle, outlineWidth, outlineColor};
  });
  await page.keyboard.press('Enter');
  assert.equal(await imports.locator('..').getAttribute('open'), '');
  await page.keyboard.press('Enter');
  assert.equal(await imports.locator('..').getAttribute('open'), null);
  return {stepsToDetail:2, browserBackRestoresFilter:true, reloadKeepsSelectedSource:true,
          emptyFilterRecovered:true, disclosureToggledByKeyboard:true, focus};
}

async function comparisonJourneys(page, base) {
  const activity = 'Fikcyjne warsztaty z ceramiki';
  await page.goto(`${base}/?page=production`);
  await page.getByRole('link', {name:'Przejdź do listy', exact:true}).click();
  assert.equal(new URL(page.url()).hash, '#list');
  await page.locator('#list').getByRole('link', {name:activity, exact:true}).click();
  await page.getByRole('heading', {name:activity, exact:true, level:1}).waitFor();
  await page.getByRole('link', {name:activity, exact:true}).click();
  await page.getByRole('heading', {name:activity, exact:true, level:1}).waitFor();
  assert.ok(new URL(page.url()).searchParams.has('item'));

  await page.goto(`${base}/?page=timeline&step=10`);
  await page.getByRole('link', {name:'Krok dalej', exact:true}).click();
  assert.equal(new URL(page.url()).searchParams.get('step'), '11');
  await page.getByRole('button', {name:'Idź do dnia', exact:true}).click();
  assert.equal(new URL(page.url()).searchParams.get('on'), '2032-09-01');

  await page.goto(`${base}/?page=stage8`);
  await page.locator('input[name=q]').fill('ceramiki');
  await page.getByRole('button', {name:'Filtruj', exact:true}).click();
  await page.getByRole('link', {name:new RegExp(activity)}).first().click();
  await page.getByRole('heading', {name:activity, exact:true, level:1}).waitFor();
  await page.getByRole('link', {name:'← Wróć do porównania', exact:true}).first().click();
  assert.equal(await page.locator('input[name=q]').inputValue(), 'ceramiki');

  await page.goto(`${base}/?page=stage9&pair=BC`);
  await page.getByRole('link', {name:new RegExp(activity)}).click();
  const source = page.getByText(/^Źródło 1 ·/);
  await source.focus();
  await page.keyboard.press('Enter');
  await page.getByText(/Przynieś fartuch/).waitFor();
  await page.getByRole('link', {name:'← Wróć do listy', exact:true}).click();
  const url = new URL(page.url());
  assert.equal(url.searchParams.get('pair'), 'BC');
  assert.equal(url.hash, '#c1');
  return {productionToSource:true, chronologyStep:true, comparisonKeepsFilter:true, stage9RestoresCaseAnchor:true};
}

async function main() {
  const config = await settingsFromStdin();
  const {chromium} = require(path.join(config.modules, 'playwright'));
  const axeSource = await fs.readFile(path.join(config.modules, 'axe-core/axe.min.js'), 'utf8');
  const browser = await chromium.launch({executablePath:config.chrome, headless:true});
  const states = Object.entries(statesFor(config.ids)).filter(([name]) => !config.pilot || name.startsWith('archive'));
  const blockedRequests = [];
  const report = {revision:config.revision, browser:browser.version(), locale:'pl-PL', timeZone:'Europe/Warsaw', states:{}};
  try {
    for (const variant of variants) {
      const folder = path.join(config.output, variant.name);
      await fs.mkdir(folder);
      const context = await browser.newContext({
        viewport:{width:variant.width, height:variant.height}, deviceScaleFactor:1,
        colorScheme:variant.colorScheme, reducedMotion:'reduce', locale:report.locale, timezoneId:report.timeZone,
      });
      await context.route('**/*', route => {
        const url = new URL(route.request().url());
        if (url.origin === config.base) return route.continue();
        blockedRequests.push(url.origin);
        return route.abort();
      });
      const page = await context.newPage();
      page.setDefaultTimeout(5000);
      const variantReport = report.states[variant.name] = {variant, pages:{}};
      for (const [name, state] of states) {
        const [route, disclosure] = Array.isArray(state) ? state : [state];
        variantReport.pages[name] = await snapshot(page, axeSource, folder, name, config.base + route, variant, disclosure);
      }
      variantReport.archiveJourney = await archiveJourney(page, config.base);
      variantReport.motion = await materialMotion(page, page.getByRole('button', {name:'Filtruj', exact:true}));
      if (!config.pilot) variantReport.comparisonJourneys = await comparisonJourneys(page, config.base);
      await context.close();
    }
  } finally {
    await browser.close();
    report.blockedRequests = blockedRequests;
    await fs.writeFile(path.join(config.output, 'report.json'), JSON.stringify(report, null, 2));
  }
  assert.deepEqual(blockedRequests, []);
  if (!config.reportOnly) {
    const regressions = checkPages(report);
    if (config.baseline) regressions.push(...await compare(config, report));
    assert.deepEqual(regressions, []);
  }
}

function checkPages(report) {
  const failures = [];
  for (const [variant, {pages}] of Object.entries(report.states)) {
    for (const [name, page] of Object.entries(pages)) {
      const state = `${variant}/${name}`;
      if (page.documentWidth > page.viewport) failures.push(`${state}: page overflow`);
      if (page.findings.some(f => ['serious','critical'].includes(f.impact))) failures.push(`${state}: axe`);
      if (variant === 'mobile-light' && page.scoreTableOverflow > 0) {
        failures.push(`${state}: assessment table overflow at normal text size`);
      }
      for (const control of page.primaryActions) {
        if (control.height < 24 || control.width < 24) failures.push(`${state}: ${control.name} below 24px`);
      }
    }
  }
  return failures;
}

async function compare(config, report) {
  const prior = JSON.parse(await fs.readFile(config.baseline, 'utf8'));
  const regressions = [];
  const comparison = [];
  for (const [variant, {pages, archiveJourney}] of Object.entries(report.states)) {
    assert.equal(archiveJourney.stepsToDetail, prior.states[variant].archiveJourney.stepsToDetail);
    for (const [name, page] of Object.entries(pages)) {
      const base = prior.states[variant].pages[name];
      assert.equal(page.status, base.status, `${variant}/${name}: status`);
      comparison.push({variant, name, rows: [base.totalRows, page.totalRows], visible: [base.visibleRows, page.visibleRows],
                       overflow: [base.documentWidth - base.viewport, page.documentWidth - page.viewport],
                       findings: [base.findings, page.findings]});
      if (page.status !== 200) continue;
      assert.equal(page.title, base.title, `${variant}/${name}: title`);
      if (page.totalRows < base.totalRows) regressions.push(`${variant}/${name}: record count`);
      if (name.startsWith('archive') && variant.startsWith('desktop') && page.visibleRows < base.visibleRows) {
        regressions.push(`${variant}/${name}: visible archive records`);
      }
      if (name.startsWith('assessment') && variant === 'mobile-light' && page.visibleRows < base.visibleRows) {
        regressions.push(`${variant}/${name}: visible assessment rows`);
      }
    }
  }
  await fs.writeFile(path.join(config.output, 'comparison.json'), JSON.stringify(comparison, null, 2));
  return regressions;
}

main().catch(error => { console.error(error); process.exitCode = 1; });
