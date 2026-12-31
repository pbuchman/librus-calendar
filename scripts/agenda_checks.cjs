// Black-box checks for scripts/ui_fixture.py. No routes are installed in the app.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {navigationChecks, decisionReturnChecks, sectionNavigationChecks} = require('./agenda_navigation_checks.cjs');
const {panelReturnChecks} = require('./agenda_return_checks.cjs');
const {linkChecks} = require('./agenda_link_checks.cjs');
const {reflowChecks} = require('./agenda_reflow_checks.cjs');
const {focusChecks, keyboardContextChecks} = require('./agenda_focus_checks.cjs');
const {decisionViewChecks} = require('./agenda_decision_checks.cjs');
const {
  actionResizeChecks, diagnosticChecks, validationReturnChecks, keyboardDecisionChecks, zoomedQueueChecks, coveredDecisionCheck,
} = require('./agenda_interaction_checks.cjs');

async function checkAgenda(page, {baseURL, scenario, probe, qaOutput, scratch, browser, errors, blockedRequests, display}) {
  const evidence = [];
  const report = (ids, expected, actual) => {
    evidence.push({ids: ids.split(' '), viewport:page.viewportSize(), entry:new URL(page.url()).pathname,
                   expected, actual});
  };
  const get = selector => page.locator(selector);
  const api = async url => {
    const response = await page.request.get(baseURL + '/api/' + url);
    assert.strictEqual(response.status(), 200);
    return response.json();
  };
  async function visit(url) {
    const target = new URL(url, baseURL);
    assert.strictEqual(target.origin, baseURL);
    const response = await page.goto(target.href);
    if (response) assert.strictEqual(response.status(), 200);
    await get('.demo-banner').waitFor();
    assert.equal(await get('script[defer][integrity]').count(), 1);
  }
  async function shot(name) {
    await page.screenshot({path:path.join(qaOutput, name + '.png')});
  }
  async function size(width, height) {
    await page.setViewportSize({width, height});
    await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
    const extra = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert.ok(extra <= 0, 'Horizontal overflow at ' + width + ' by ' + extra + 'px');
  }
  async function visibleInWindow(element) {
    const rect = await element.boundingBox();
    assert.ok(rect && rect.width && rect.height && rect.y + rect.height > 0 && rect.y < page.viewportSize().height,
              'Off screen: ' + element + ' at ' + JSON.stringify(rect));
    return Math.round(rect.y);
  }
  async function focusIs(element) {
    await page.waitForFunction(e => document.activeElement === e, await element.elementHandle(), {timeout:3500});
    await visibleInWindow(element);
  }
  async function hit(element, delta=0) {
    const result = await element.evaluate((el, extra) => {
      el.scrollIntoView({block:'center'});
      if (extra) scrollBy(0, extra);
      const {left:x,top:y,width:w,height:h} = el.getBoundingClientRect();
      const targets = [[w/2,h/2],[4,h/2],[w-4,h/2],[w/2,4],[w/2,h-4]];
      return targets.filter(([dx,dy]) => el.contains(document.elementFromPoint(x+dx,y+dy))).length;
    }, delta);
    assert.equal(result, 5, 'Obstructed control ' + element + ' at ' + JSON.stringify(page.viewportSize()));
    return result;
  }
  async function settings() {
    if (!await get('#settings').evaluate(e => e.open)) await get('#settings > summary').click();
  }
  async function submit(element, expected=303) {
    const form = await element.evaluate(button => new URL(button.form.getAttribute('action'), document.baseURI).href);
    const wait = page.waitForResponse(r => r.url() === form && r.request().method() === 'POST');
    await element.click();
    const posted = await wait;
    assert.equal(posted.status(), expected, form);
    await page.waitForLoadState('load');
    // Chrome also logs HTTP errors for intentional, invalid form submissions.
    if (expected === 422) {
      const index = errors.findIndex(e => e.url === posted.url() &&
        /^Failed to load resource: the server responded with a status of 422\b/.test(e.text));
      if (index !== -1) errors.splice(index, 1);
    }
  }
  async function sync() {
    await settings();
    await submit(get('#sync-control button'));
    await get('.notice').filter({hasText:'Zlecono sprawdzenie'}).waitFor();
  }
  const card = name => get('.proposal').filter({has:page.getByRole('heading',{name,exact:true})});
  const field = (form, name) => form.locator('input[name="' + name + '"]');
  const links = async selector => get(selector).evaluateAll(items => items.map(e => ({
    id: e.dataset.openAction || e.dataset.openSource || e.dataset.sourceRow || e.dataset.decision,
    title: e.textContent.trim(), url: e.href, row:e.id, name:e.getAttribute('aria-label')
  })));
  async function post(form, extra) {
    const request = await form.evaluate(el => ({url:new URL(el.getAttribute('action'),document.baseURI).href, fields:Object.fromEntries(new FormData(el))}));
    assert.equal(new URL(request.url).origin, baseURL);
    return page.request.post(request.url, {
      form:{...request.fields,...extra}, headers:{origin:baseURL}, maxRedirects:0
    });
  }

  try {
    if (probe === 'mobile-focus') {
      await focusChecks({page, visit, size, report, mobileOnly:true});
    } else if (probe === 'priority') {
      await priority();
      await resolvePriority();
    } else if (probe === 'covered-decision') {
      await coveredDecisionCheck({page, get, visit, size, report});
    } else if (scenario.startsWith('evaluation')) {
      await sectionNavigationChecks({page, get, visit, size, focusIs, report, evaluation:true});
      await evaluationChecks();
    } else {
      if (scenario === 'audit') {
        await sectionNavigationChecks({page, get, visit, size, focusIs, report});
        await priority();
      }
      await linkChecks({scenario, page, get, visit, size, report});
      if (scenario === 'default') return evidence;
      if (scenario === 'history' || scenario === 'audit') {
        await actionResizeChecks({scenario, page, get, visit, size, report, display});
        await validationReturnChecks({scenario, page, get, visit, size, focusIs, submit, report});
      }
      if (scenario === 'audit') await diagnosticChecks({page, get, visit, size, report});
      await reflowChecks({scenario, page, get, visit, size, focusIs, report});
      if (scenario === 'audit') await focusChecks({page, visit, size, report});
      if (scenario === 'audit' || scenario === 'failure') await keyboardContextChecks({page, scenario, visit, size, report});
      if (scenario === 'empty') await empty();
      await panelReturnChecks({scenario, page, get, visit, size, report, example, post});
      if (scenario === 'history') await historyChecks();
      if (scenario === 'failure') await failure();
      if (scenario === 'audit') {
        await overview();
        await decisionContext();
        await navigationChecks({page, get, visit, size, focusIs, report});
        await widths();
        await evidencePaths();
        await directories();
        await physicalControls();
        const reviewSnapshot = await page.request.get(baseURL + '/review');
        assert.equal(reviewSnapshot.status(), 200);
        await deadline();
        await resolvePriority();
        await refresh(reviewSnapshot);
      }
    }
    assert.deepEqual(errors, []);
    assert.deepEqual(blockedRequests, []);
    report('37 48', 'Local Chrome, no unexpected network calls or script errors',
           {browser:browser.version(), errors, blockedRequests, emulation:'Chrome viewport, forced colors, keyboard and touch. No physical device, other engine or screen reader.'});
    fs.writeFileSync(path.join(qaOutput, 'checks.json'), JSON.stringify({scenario, probe:probe || undefined, browser:browser.version(), evidence}, null, 2));
  } catch (error) {
    const active = await page.evaluate(() => ({
      focus:document.activeElement?.id, departure:history.state?.departure, scroll:scrollY,
    })).catch(() => null);
    fs.writeFileSync(path.join(qaOutput, 'incomplete.json'),
      JSON.stringify({scenario,entry:new URL(page.url()).pathname,active,errors,blockedRequests,evidence}, null, 2));
    console.error('Last completed check:', evidence.at(-1), 'at', new URL(page.url()).pathname);
    await shot('last-state');
    throw error;
  }

  async function evaluationChecks() {
    const devices = [[320,700],[390,844],[768,1024],[1280,720],[1920,1080],[844,390],[640,360]];
    const selected = process.env.LIBRUS_EVALUATION_AUDIT_WIDTH;
    const device = selected ? devices.find(([width]) => String(width)===selected) : devices[1];
    assert.ok(device,'Unsupported audit viewport');
    await size(...device);
    await visit('/activity');
    const open = n => visit('/evaluation/' + String(n).repeat(32));
    const key = async locator => {
      await locator.focus();
      await focusIs(locator);
      await page.keyboard.press('Enter');
    };
    const screen = async () => {
      await page.waitForLoadState('load');
      const bad = await page.evaluate(async () => {
        await document.fonts.ready;
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const elements = [...document.querySelectorAll('main a, main summary, main input, main select, main button, .app-nav a, .app-tabs a, .evaluation .verbatim')];
        return elements.filter(el => {
          const box = el.getBoundingClientRect();
          return box.height > 0 && (box.left < -1 || box.right > innerWidth+1 ||
            (el.clientWidth && !['INPUT','SELECT'].includes(el.tagName) && el.scrollWidth > el.clientWidth+1));
        }).map(el => ({tag:el.tagName, id:el.id, visible:el.checkVisibility({visibilityProperty:true}),
          collapsed:Boolean(el.closest('details:not([open])')), width:el.clientWidth, content:el.scrollWidth,
          box:el.getBoundingClientRect().toJSON(), viewport:innerWidth, ready:document.readyState}));
      });
      assert.deepEqual(bad, []);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth),false);
    };
    await key(get('#menu-evaluation'));
    await get('.evaluation').waitFor();
    assert.equal(await get('main form').count(),0);
    if (scenario==='evaluation-empty') {
      assert.match(await get('main').innerText(),/Nie ma jeszcze wyników/);
      report('E15 E16','Empty evaluation on a fictional DEV panel',{empty:true});
      await shot('empty');
      return;
    }
    const original = await api('status');
    await open(1);
    const underway = await get('#progress').innerText();
    assert.match(underway,/W toku/);
    assert.match(underway,/47\/288/);
    await page.reload();
    assert.equal(await get('#progress').innerText(),underway);
    await shot('running');
    await open(2);
    assert.match(await get('#progress').innerText(),/Wznów ewaluację/);
    await shot('interrupted');
    await open(4);
    await get('#eval-gaps summary').click();
    assert.match(await get('#eval-gaps').innerText(),/Nieodczytana wiadomość/);
    assert.match(await get('#eval-gaps').innerText(),/Brak daty publikacji/);
    assert.match(await get('#eval-gaps').innerText(),/02[.]03[.]2030, 10:27:04/);
    assert.match(await get('#eval-gaps').innerText(),/Potwierdzono operację, ale brakuje jej stanu kalendarza \(2\)/);
    await shot('gaps');
    report('E15 E16','No start controls; running, refresh, interrupt and partial archive',
           {states:3,progress:'47/288',forms:await get('main form').count()});
    const widths = selected ? [device] : devices;
    for (const [width,height] of widths) {
      await size(width,height);
      await open(3);
      await screen();
      assert.equal(await get('.eval-column').count(),3);
      await get('.eval-day input[type=date]').fill('2030-03-02');
      await key(get('.eval-day button'));
      await get('#eval-hour-10').waitFor();
      // The GET navigates to #hour-inspector. Finish the native fragment
      // navigation before testing keyboard focus on a child summary.
      await page.waitForLoadState('load');
      await focusIs(get('#hour-inspector'));
      assert.equal(await get('.eval-hour').count(),24);
      await key(get('#eval-hour-10 > summary'));
      await key(get('#eval-hour-10 details > summary'));
      await screen();
      const hour = await get('#eval-hour-10').innerText();
      assert.match(hour,/09:00 CET/);
      assert.match(hour,/zbiórka pod zegarem/);
      assert.match(hour,/Zapis prognozy/);
      assert.match(hour,/0[.]003075 USD/);
      assert.match(hour,/Zmiana w kalendarzu/);
      await shot('hour-'+width);
      await key(get('#hour-inspector a.switch'));
      await get('#hour-inspector').waitFor();
      await page.waitForLoadState('load');
      await focusIs(get('#hour-inspector'));
      assert.equal(await get('.eval-hour').count(),0);
      report('E16 E17','Selected 24-hour day, true first receipt and source, decision and three calendars',
             {width,height,selectedDay:'2030-03-02',hour:9,overflow:0});
      const initial = await get('.eval-case time').evaluateAll(rows => rows.map(t=>Date.parse(t.dateTime)));
      assert.deepEqual(initial,[...initial].sort((a,b)=>a-b));
      await get('#variant-B details').first().locator('summary').click();
      await screen();
      await get('#progress').scrollIntoViewIfNeeded();
      await shot('overview-'+width);
      await key(get('#differences-B'));
      await get('#eval-filter-B[aria-current]').waitFor();
      await focusIs(get('#comparisons'));
      assert.equal(await get('.eval-case').count(),2);
      const first = get('.eval-case').first();
      const id = await first.getAttribute('id');
      await key(first.locator('h3 a'));
      await get('#eval-open-source').waitFor();
      await screen();
      await key(get('#eval-open-source'));
      await focusIs(get('#source-evidence'));
      await key(get('#source-evidence summary'));
      await get('.eval-source .verbatim').waitFor();
      assert.match(await get('.eval-source .verbatim').innerText(),/zbiórka pod zegarem/);
      await screen();
      await shot('source-'+width);
      await key(get('#source-evidence a.switch'));
      await focusIs(get('#forecast'));
      assert.match(await get('#forecast').innerText(),/Prognoza przed decyzją[\s\S]*Decyzja właściciela/);
      assert.equal(await get('#forecast h3').count(),3);
      assert.match(await get('#timeline').innerText(),/Utworzono[\s\S]*Zmieniono/);
      await get('#eval-rating details summary').click();
      await screen();
      await hit(get('#eval-rating button'));
      await shot('rating-'+width);
      await key(get('#eval-return'));
      await get('#eval-filter-B[aria-current]').waitFor();
      assert.equal(new URL(page.url()).hash,'#'+id);
      await focusIs(get('#'+id));
      await screen();
      const last = get('.eval-case h3 a').last();
      const oldTop = await last.evaluate(link=>{link.scrollIntoView({block:'center'});return link.getBoundingClientRect().top;});
      await last.click();
      await get('#eval-open-history').waitFor();
      await page.goBack();
      await get('#eval-filter-B[aria-current]').waitFor();
      await focusIs(last);
      assert.ok(Math.abs((await last.boundingBox()).y-oldTop)<20);
      await visit('/');
      assert.equal(await get('.review-count strong').innerText(), '3');
      const decisions = await links('.entry [data-decision]');
      assert.equal(decisions.length,4);
      const distinctDecisions = new Set(decisions.map(q=>q.url)).size;
      assert.equal(distinctDecisions,3);
      const candidates = await get('.entry [data-open-action]').evaluateAll(list => list.map(el=>el.href));
      let found = false;
      for (const href of candidates) {
        await visit(href);
        const source = get('#detail [data-open-source="message:audit-5"]');
        if (!await source.count()) continue;
        await source.first().click();
        await focusIs(get('#detail'));
        await get('#detail [data-decision]').first().click();
        await focusIs(get(new URL(page.url()).hash));
        found = true;
        break;
      }
      assert.equal(found,true);
      report('E17 E19','Calendar → source → human decision, three profiles, chronological rows, filter and keyboard return',
             {width,height,ratings:3,visible:2,decisionLinks:decisions.length,distinctDecisions,overflow:0});
    }
    await size(390,844);
    await open(3);
    await get('.eval-case h3 a').first().click();
    await get('#eval-open-source').click();
    await size(844,390);
    await screen();
    await size(390,844);
    await screen();
    assert.equal(new URL(page.url()).hash,'#source-evidence');
    await size(1280,800);
    await page.evaluate(() => {document.documentElement.style.zoom='200%';});
    await get('.eval-source summary').click();
    await screen();
    await hit(get('#eval-rating button'));
    await shot('zoom-200');
    report('E19','Rotation and 200% content zoom in Mac Chrome; unobstructed rating button',
           {zoom:await page.evaluate(()=>getComputedStyle(document.documentElement).zoom),rotation:'portrait-landscape-portrait'});
    await open(3);
    await size(...device);
    await get('.eval-case h3 a').first().click();
    const stale = await get('#eval-rating').evaluate(el=>({url:el.action,form:Object.fromEntries(new FormData(el))}));
    const rate = async value => {
      await get('#eval-rating input[value="'+value+'"]').check();
      await hit(get('#eval-rating button'));
      await submit(get('#eval-rating button'));
      await get('#rating .notice').waitFor();
    };
    await rate('B');
    const obsolete = await page.request.post(stale.url,{form:{...stale.form,selection:'none'},headers:{origin:baseURL}});
    assert.equal(obsolete.status(),409);
    assert.match(await obsolete.text(),/Ocena zmieniła się/);
    await rate('none');
    await get('#eval-ratings > summary').click();
    assert.equal(await get('#eval-ratings li').count(),2);
    await shot('corrected');
    await get('#eval-return').click();
    assert.equal(await get('[data-verified=B]').innerText(),'0/1');
    assert.equal((await api('status')).proposals_review,original.proposals_review);
    const submitted = [];
    page.on('request', req => {
      if (req.method()==='POST') submitted.push(new URLSearchParams(req.postData()).get('decline_reason'));
    });
    await visit('/review');
    const offer = get('.offer-group form').first();
    await offer.locator('select[name=decline_reason]').selectOption('exception');
    await hit(offer.locator('button[value=reject]'));
    await submit(offer.locator('button[value=reject]'));
    await hit(get('form[action^="/proposals/"] button[value=reject]').first());
    await submit(get('form[action^="/proposals/"] button[value=reject]').first());
    assert.deepEqual(submitted,['exception','']);
    assert.equal((await api('status')).proposals_review,original.proposals_review-3);
    report('E18','Review correction, stale revision, no action by rating, declined offer and individual decision',
           {ratings:2,conflict:409,reasons:submitted});
  }

  async function empty() {
    await size(390,844);
    await visit('/');
    await get('h2').filter({hasText:'Brak nadchodzących'}).waitFor();
    assert.equal(await get('.review-count strong').innerText(), '0');
    for (const [metric,value] of Object.entries({ok:24, message_new:0, message_processed:0, create:0, update:0, cancel:0})) {
      assert.equal(await get('[data-metric="' + metric + '"] strong').textContent(), String(value));
    }
    await get('.digest .more').click();
    assert.equal(await get('[data-run-row]').count(), 24);
    assert.equal(await get('[data-run-row]').filter({hasText:'Brak zarejestrowanych zmian'}).count(), 24);
    assert.match(await get('.history-panel').innerText(), /Brak nowych wiadomości/);
    report('A3 01 45', '24 successful unchanged attempts, known zero, empty agenda', {success:24, changes:0});
    await visit('/preview');
    assert.match(await get('main').innerText(), /Nie ma jeszcze zapisanego podglądu/);
    assert.equal(await get('form').count(), 0);
    await shot('empty-preview');
    await get('main a[href="/review"]').click();
    await get('main h2').filter({hasText:'Brak otwartych decyzji'}).waitFor();
    assert.equal((await api('status')).events, 0);
    report('U06 29 30 44', 'No preview or controls, next step leads to empty review', {forms:0, events:0});
  }

  async function historyChecks() {
    await size(1280,720);
    await visit('/');
    const entries = await links('.entry [data-open-action]');
    assert.equal(entries[0].title, '📅 Pierwsza próba');
    assert.equal(entries.filter(e => e.title.startsWith('📅 Zajęcia ')).length, 101);
    const times = await get('.entry .entry-time time').evaluateAll(rows => rows.map(e => e.dateTime));
    // The hour and date grammar is local Warsaw time. A date-only entry leads a timed one.
    assert.deepEqual(times, [...times].sort());
    await page.reload();
    assert.deepEqual(await links('.entry [data-open-action]'), entries);
    report('F02 17 20', 'Nearest retained entry precedes 101 later entries across New Year, stable ties', {first:times[0],last:times.at(-1), count:entries.length});
    const decisions = await links('.entry [data-decision]');
    assert.equal(decisions.length, 101);
    assert.equal(new Set(decisions.map(link => link.url)).size, 101);
    assert.equal(new Set(decisions.map(link => link.name)).size, 101);
    assert.ok(decisions.every(link => link.name.startsWith(link.title)));
    assert.equal(await get('.entry .hint').filter({hasText:'Klub · grupa'}).count(), 100);
    const target = decisions.find(link => link.url.includes('offset=100'));
    await visit(entries.find(e => e.id === target.id).url);
    await get('#detail [data-decision]').click();
    const anchor = new URL(target.url).hash;
    await focusIs(get(anchor));
    assert.match(page.url(), /offset=100/);
    assert.equal(await get('.proposal').count(), 1);
    const selected = await get(anchor + ' button.primary').getAttribute('aria-label');
    assert.match(selected, /pozycja 101/);
    await get('.pagination a').click();
    await get('#decisions-next').waitFor();
    const names = await get('.proposal button.primary').evaluateAll(list => list.map(e => e.getAttribute('aria-label')));
    assert.equal(new Set([...names,selected]).size, 101);
    const contextual = /Spotkanie koła, \d\d\.\d\d\.\d{4}, .+, pozycja \d+$/;
    for (const [role, prefix] of [['article',''], ['link','Szczegóły sprawy, '], ['button','Przywróć wartości, ']]) {
      const controls = page.getByRole(role, {name:new RegExp('^' + prefix + contextual.source)});
      assert.equal(await controls.count(), 100, role + ' names with dates');
      const actual = await controls.evaluateAll(all => all.map(e => e.getAttribute('aria-label')));
      assert.deepEqual(actual, names.map(n => prefix + n.replace(/^Tak, dodaj, /, '')));
    }
    const drafts = get('.proposal input[name=title]');
    await drafts.nth(1).fill('Projekt drugiej pozycji');
    await drafts.first().fill('Projekt pierwszej pozycji');
    await page.getByRole('button',{name:/^Przywróć wartości, .*pozycja 1$/}).click();
    assert.equal(await drafts.first().inputValue(), 'Spotkanie koła');
    assert.equal(await drafts.nth(1).inputValue(), 'Projekt drugiej pozycji');
    await page.getByRole('button',{name:/^Przywróć wartości, .*pozycja 2$/}).click();
    report('U03 23', 'Matching accessible article, detail and isolated reset names', {each:100,otherDraftPreserved:true});
    assert.match(await get('#attempt-duration').textContent(), /Czas trwania ostatniej próby\s+5 s/);
    report('UX08 04', 'Duration labelled separately from success time', {seconds:5});
    report('U03 23 44', 'One click to a focused exact card on page two and unique button names', {offset:100, unique:names.length+1});
    await visit('/activity');
    const values = {attempts:24, ok:24, message_new:3, message_changed:0, message_processed:3, message_handled_new:3,
                    message_waiting:0, announcement_new:1, create:2, update:1};
    const rows = get('[data-run-row]');
    assert.equal(await rows.filter({hasText:'Brak zarejestrowanych zmian'}).count(), 22);
    assert.match(await get('#sync-summary').innerText(), /Brak potwierdzenia.*10:15/);
    assert.match(await rows.first().innerText(), /10:16[\s\S]*Ręcznie/);
    await shot('activity');
    const changed = page.getByRole('link',{name:/^Zmienione, .*24 godziny/});
    assert.equal(await changed.count(), 5);
    const metricNames = await get('.stat').evaluateAll(items => items.map(e => e.getAttribute('aria-label')));
    assert.equal(new Set(metricNames).size, metricNames.length);
    assert.equal(await page.getByRole('link',{name:/^Zmienione, Ogłoszenia, 0/}).count(),1);
    report('UX04 46', 'Measure names distinguish type, value and period, including zero', {unique:metricNames.length});
    const members = {};
    for (const [metric,value] of Object.entries(values)) {
      const stat = get('[data-metric="' + metric + '"]');
      assert.equal(await stat.locator('strong').textContent(), String(value), metric);
      await stat.click();
      await focusIs(get('#results'));
      assert.equal(await get('[data-member],[data-run-row]').count(), value, metric);
      members[metric] = value;
      if (metric === 'message_new') {
        assert.equal(await get('[data-fact="changed"]').count(), 1);
        const drilldowns = page.getByRole('link',{name:/^Zobacz próbę, .*pozycja /});
        assert.equal(await drilldowns.count(),4);
        const drillNames = await drilldowns.evaluateAll(items => items.map(e => e.getAttribute('aria-label')));
        assert.equal(new Set(drillNames).size,4);
        report('UX04 46', 'Attempt links identify individual results and facts', {unique:drillNames.length});
        const href = await get('[data-fact="changed"] a').last().getAttribute('href');
        await visit(href);
        assert.equal(await get('#run [data-fact="update"]').count(), 1);
        assert.ok(await get('#run a[href^="/sources/"]').count());
        await get('#run a[href^="/actions/"]').first().click();
        await focusIs(get('#detail'));
        await page.goBack();
      }
    }
    report('A3 04 17', 'Drilldowns match independently generated counts and corrections', {members, unchanged:22});
    const attempts = {};
    await visit('/activity?metric=attempts');
    for (const [period,count] of Object.entries({'7d':26, '30d':29, all:32, '24h':24})) {
      await get('.filters [href*="period=' + period + '"]').click();
      attempts[period] = await rows.count();
      assert.equal(attempts[period], count, period);
      assert.match(await get('.range').innerText(), /101 decyzji/);
      if (period === 'all') {
        const text = await get('#results').innerText();
        assert.match(text, /02:15 CEST/);
        assert.match(text, /02:15 CET\b/);
        assert.match(await get('[data-metric="message_new"] small').innerText(), /Dane od/);
        assert.equal(await page.getByRole('link',{name:/^Nowe, Wiadomości, .*Cała dostępna historia.*Dane od/}).count(),1);
      }
      if (period === '30d') {
        const slot = get('.tick.failed').last();
        const latest = await slot.getAttribute('href');
        const count = Number(await slot.getAttribute('data-attempts'));
        assert.equal(count,25);
        await slot.click();
        await focusIs(get('#run'));
        assert.match(await get('#run h3').innerText(), /Pełny sukces/);
        assert.match(await get('#run').innerText(), /Wykrzyknik/);
        await get('[data-slot-problem]').click();
        await focusIs(get('#run'));
        assert.match(await get('#run h3').innerText(), /Częściowo wykonano/);
        assert.equal(await get('[data-slot-latest]').getAttribute('href'),latest);
        await get('[data-slot-latest]').click();
        await focusIs(get('#run'));
        assert.match(await get('#run h3').innerText(), /Pełny sukces/);
        report('UX09 46', 'Mixed interval opens latest success, links to partial attempt and back', {count});
      }
    }
    report('A4 U02 05 44', 'UTC window boundaries, 10:16 manual without 10:15 receipt, repeated hour, independent queue', {attempts, decisions:101});
    // This exercise resolves fictional proposals, so run it after the full queue assertions.
    await decisionReturnChecks({page, get, visit, size, focusIs, report});
    await decisionViewChecks({page, get, visit, size, report});
    await keyboardDecisionChecks({page, get, visit, size, report});
    await zoomedQueueChecks({page, get, visit, size, report, display});
    await coveredDecisionCheck({page, get, visit, size, report});
  }

  async function overview() {
    await visit('/');
    const original = await api('status');
    assert.equal(original.events, 6);
    assert.equal(original.proposals_review, 5);
    assert.equal(original.operations_unknown, 1);
    assert.equal(await get('.review-count strong').innerText(), '3');
    assert.equal(await get('.app-nav [aria-current=location] .app-nav-label').innerText(), 'Agenda');
    const decisions = await links('.entry [data-decision]');
    assert.equal(decisions.length, 4);
    const cardCount = new Set(decisions.map(item => item.url)).size;
    assert.equal(cardCount, 3);
    for (const state of ['confirmed','pending','conflict','unknown','offer','review']) {
      assert.ok(await get('.entry .state.' + state).count(), 'Missing state ' + state);
    }
    assert.match(await get('.planner').first().innerText(), /Propozycja zmiany.*17:00/);
    assert.match(await get('.planner').first().innerText(), /Wpis nadal istnieje/);
    assert.equal(await get('#undated li').count(), 1);
    for (const [w,h] of [[390,844],[1280,720]]) {
      await size(w,h);
      const y = await visibleInWindow(get('.entry h3').first());
      await visibleInWindow(get('#sync-summary .warning').first());
      await shot('home-' + w);
      await settings();
      assert.match(await get('.service-data').innerText(), /Ostatnia próba.*09:15/);
      assert.equal(await get('#attempt-duration time').getAttribute('datetime'), 'PT5S');
      assert.match(await get('.probe-strip').innerText(), /Dostęp potwierdzony/);
      await get('#settings > summary').click();
      report('A1 U04 01 04 19 22', 'First title and unknown write visible, six entries, five review actions, one grouped choice', {firstTitleY:y,events:6,decisions:4});
    }
    const proposals = await api('proposals');
    const before = await api('messages');
    assert.equal((await api('events')).length, 6);
    assert.equal((await api('sources?offset=50')).items.length, 2);
    assert.equal((await api('sources')).items.length, 50);
    assert.equal((await api('proposal-groups')).length, 1);
    assert.equal(before.length, 14); // Retained bodies are omitted by the existing message API.
    for (const url of ['/events','/messages','/sources','/activity','/preview','/review','/activity/summary']) {
      assert.equal((await page.request.get(baseURL + url)).status(), 200);
    }
    assert.deepEqual(await api('proposals'), proposals);
    assert.deepEqual(await api('messages'), before);
    assert.deepEqual(await api('status'), original);
    report('47', 'Read-only APIs retain original limits and data', {events:6,sourcePages:[50,2],messages:14});
    await visit('/review');
    assert.equal(await get('.proposal').count(), cardCount);
    assert.equal(await get('.proposal input[type=radio]:checked').count(), 0);
    assert.equal(await get('blockquote:empty').count(), 0);
    assert.ok(!await get('main').innerText().then(t => t.includes('None')));
    for (const link of decisions) {
      await visit(link.url);
      await focusIs(get(new URL(link.url).hash));
    }
    await get('#menu-agenda').click();
    await get('#agenda-title').waitFor();
    report('F01 U03 V09 01 22 23', 'All active actions reach the current card, focus follows the anchor, empty quotes do not draw bars', {actions:decisions.length,cards:cardCount,preselected:0});
  }

  async function priority() {
    await size(390, 844);
    await visit('/');
    const priority = get('#priority');
    const open = priority.locator('#priority-open');
    const more = priority.locator('#priority-more');
    const title = await priority.locator('h2').innerText();
    assert.equal(title, 'Spotkanie z autorem');
    const cutoff = await priority.locator('.priority-deadline time').getAttribute('datetime');
    assert.equal(cutoff, '2031-01-03T17:00:00+01:00');
    const change = priority.locator('.priority-change');
    assert.deepEqual(await change.locator('.priority-value span').allInnerTexts(), ['W kalendarzu', 'Propozycja']);
    const values = await change.locator('.priority-value strong').allInnerTexts();
    assert.equal(values.length, 2);
    assert.match(values[0], /\b16:00$/);
    assert.match(values[1], /\b17:00$/);
    assert.equal(await more.innerText(), 'Jeszcze 2');
    assert.equal(await more.getAttribute('href'), '/review');
    assert.equal(await open.innerText(), 'Otwórz decyzję');
    const firstFold = await page.evaluate(() => {
      const nav = document.querySelector('.app-nav');
      const navBox = nav.getBoundingClientRect();
      const limit = Math.min(innerHeight, navBox.top);
      const fullyVisible = element => {
        const box = element.getBoundingClientRect();
        return box.width > 0 && box.height > 0 && box.top >= 0 && box.bottom <= limit &&
          box.left >= 0 && box.right <= innerWidth;
      };
      const action = document.querySelector('#priority-open');
      const box = action.getBoundingClientRect();
      const points = [
        [box.left + box.width / 2, box.top + box.height / 2],
        [box.left + 4, box.top + box.height / 2], [box.right - 4, box.top + box.height / 2],
        [box.left + box.width / 2, box.top + 4], [box.left + box.width / 2, box.bottom - 4],
      ];
      return {
        scroll:scrollY, viewport:innerHeight, navPosition:getComputedStyle(nav).position,
        navTop:navBox.top, navBottom:navBox.bottom,
        fullTerms:[...document.querySelectorAll('.planner .entry')].filter(fullyVisible).length,
        actionVisible:fullyVisible(action),
        actionHits:points.filter(([x,y]) => action.contains(document.elementFromPoint(x,y))).length
      };
    });
    assert.equal(firstFold.scroll, 0);
    assert.equal(firstFold.navPosition, 'sticky');
    assert.ok(firstFold.navTop > 0 && firstFold.navTop < firstFold.viewport &&
      Math.abs(firstFold.navBottom - firstFold.viewport) <= 1, JSON.stringify(firstFold));
    assert.ok(firstFold.fullTerms >= 1 && firstFold.actionVisible && firstFold.actionHits === 5, JSON.stringify(firstFold));
    await shot('priority-first-fold');
    await more.click();
    await page.waitForURL('**/review', {waitUntil:'domcontentloaded'});
    await get('.decisions .proposal').first().waitFor();
    assert.equal(await get('.decisions .proposal').count(), 3);
    await page.goBack();
    await focusIs(more);
    report('EXPRESSIVE', 'Three decisions, earliest cutoff and one complete visible term before scrolling',
      {title, cutoff, firstFold, shortcut:'Jeszcze 2'});
    await size(1440,1080);
  }

  async function resolvePriority() {
    await size(390,844);
    await visit('/');
    const priority = get('#priority');
    const open = priority.locator('#priority-open');
    const title = await priority.locator('h2').innerText();
    assert.equal(title, 'Spotkanie z autorem');
    const destination = new URL(await open.getAttribute('href'), page.url());
    const originalAction = await open.getAttribute('data-decision');
    assert.equal(destination.pathname, '/review');
    assert.match(destination.hash, /^#.+/);
    const before = await api('proposals');
    await open.click();
    await page.waitForURL(destination.href, {waitUntil:'domcontentloaded'});
    assert.equal(page.url(), destination.href);
    const decision = get(destination.hash);
    await focusIs(decision);
    assert.equal(await decision.locator('h2').innerText(), title);
    const action = decision.locator('button[value=approve]');
    assert.equal(await action.innerText(), 'Tak, zaktualizuj');
    const approvalGeometry = () => action.evaluate(button => {
      const rect = button.getBoundingClientRect();
      const railTop = document.querySelector('.app-nav').getBoundingClientRect().top;
      const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
      return {top:rect.top, bottom:rect.bottom, railTop, scroll:scrollY,
        cardHeight:button.closest('.proposal').getBoundingClientRect().height,
        hit:button.contains(document.elementFromPoint(x,y))};
    });
    const approvalBefore = await approvalGeometry();
    if (!approvalBefore.hit || approvalBefore.top < 0 || approvalBefore.bottom > approvalBefore.railTop) {
      await page.mouse.wheel(0, Math.round((approvalBefore.top + approvalBefore.bottom - approvalBefore.railTop) / 2));
      await page.waitForFunction(button => {
        const box = button.getBoundingClientRect();
        return button.contains(document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2));
      }, await action.elementHandle());
    }
    const approval = await approvalGeometry();
    assert.ok(approval.top >= 0 && approval.bottom <= approval.railTop && approval.hit, JSON.stringify(approval));
    const id = await decision.getAttribute('data-proposal-id');
    assert.equal(before.find(proposal => proposal.id === id).status, 'review');
    await submit(action);
    assert.equal(new URL(page.url()).searchParams.get('notice'), 'resolved');
    const saved = (await api('proposals')).find(proposal => proposal.id === id);
    assert.equal(saved.status, 'pending');
    assert.equal(saved.user_approved, true);
    report('EXPRESSIVE', 'Open the priority from Agenda and save the update in two actions',
      {title, stepsToResolution:2, scrollPixels:approval.scroll - approvalBefore.scroll, approvalBefore, approval, saved:saved.status});
    await page.goBack();
    if (new URL(page.url()).pathname === '/review') await page.goBack();
    assert.equal(page.url(), baseURL + '/');
    const replacement = await open.getAttribute('data-decision');
    assert.ok(originalAction && replacement);
    assert.notEqual(replacement, originalAction);
    assert.notEqual(new URL(await open.getAttribute('href'), page.url()).href, destination.href);
    await focusIs(get('#main'));
    report('EXPRESSIVE', 'Back returns to Agenda without focusing the replacement decision',
      {replacement:await priority.locator('h2').innerText(), focused:'main'});
  }

  async function decisionContext() {
    await visit('/');
    for (const paused of [false, true]) {
      await settings();
      for (const [width,height] of [[390,844],[1280,720]]) {
        await size(width,height);
        const sync = get('#sync-control button');
        await hit(sync);
        const description = await sync.evaluate(b => b.ariaDescribedByElements?.[0]?.innerText);
        assert.match(description, /pobiera dane z Librusa.*oznaczyć wiadomości jako przeczytane/);
        assert.match(description, paused ? /są wstrzymane/ : /oczekujące zmiany w kalendarzu/);
        const y = await visibleInWindow(get('#sync-effect'));
        assert.ok(y >= 0 && y < await visibleInWindow(sync));
        report('U04 38', 'Visible description above sync matches the current write state', {paused,y});
      }
      await submit(get('#write-control button'));
      if (!paused) {
        await size(390,844);
        const targets = new Set((await links('.entry [data-decision]')).map(d => d.url));
        assert.equal(targets.size, 3);
        const heights = [];
        for (const url of targets) {
          await visit(url);
          const article = get(new URL(url).hash);
          await focusIs(article);
          const button = article.locator('button.primary');
          assert.equal(await button.isEnabled(),true);
          await hit(button);
          const note = await button.evaluate(b => {
            const el = b.ariaDescribedByElements?.[0];
            if (!el || !b.form.contains(el)) return null;
            const box = el.getBoundingClientRect();
            return {top:box.top, bottom:box.bottom, gap:b.getBoundingClientRect().top-box.bottom, text:el.innerText};
          });
          assert.ok(note && note.top >= 0 && note.gap >= 0 && note.gap <= 24);
          assert.match(note.text, /wstrzymane.*Zachowamy decyzję.*po wznowieniu zapisów/);
          heights.push(Math.round(note.gap));
        }
        report('U03 UX05 23 31', 'Anchored active controls with local notice, including offer and cancellation', {gapsPx:heights});
      }
    }
  }

  async function widths() {
    // The same menu must be operable with a short viewport and the normal tab sequence.
    for (const [w,h] of [[760,360],[761,360],[812,375],[844,390],[896,414],[932,430]]) {
      await size(w,h);
      await visit('/');
      await page.keyboard.press('Tab');
      await focusIs(get('.skip'));
      await page.keyboard.press('Enter');
      await focusIs(get('#main'));
      await visit('/events');
      for (let i = 0; i < 4; i++) await page.keyboard.press('Tab');
      const review = get('#menu-review');
      await focusIs(review);
      const outline = await review.evaluate(e => {
        const rect = e.getBoundingClientRect(), css = getComputedStyle(e);
        const radius = parseFloat(css.outlineWidth) + parseFloat(css.outlineOffset);
        return e.matches(':focus-visible') && radius > 0 && rect.left >= radius && rect.top >= radius &&
               rect.right + radius <= innerWidth && rect.bottom + radius <= innerHeight;
      });
      assert.ok(outline, 'Menu focus at ' + w);
      await page.keyboard.press('Enter');
      await get('.decisions').waitFor();
      await get('#menu-agenda').click();
      await review.tap();
      await get('.decisions').waitFor();
      await get('#menu-agenda').click();
      await review.click();
      await get('.decisions').waitFor();
      report('V03 V08 02 33 46', 'Full outline and decisions reached by Tab, Enter, pointer and touch', {outline,touch:true,keyboard:true});
    }
    await visit('/');
    await settings();
    const details = get('.technical details:has(.diagnostic-table)');
    await details.locator('summary').focus();
    await page.keyboard.press('Enter');
    assert.ok(await details.evaluate(e => e.open));
    const last = details.locator('tbody tr').last();
    for (const w of [320,390,540,565,760,761,768,800,817,900,1100,1101,1131,1132,1920]) {
      await size(w,808);
      const cells = await last.locator('td').evaluateAll(list =>
        list.map(e => [e.dataset.label,e.innerText,e.scrollWidth-e.clientWidth]));
      assert.equal(cells.length, 7);
      assert.ok(cells.every(([name,value,extra]) => name && value && extra <= 1), JSON.stringify(cells));
      assert.equal(cells.at(-1)[1], '9 / 9');
      await last.locator('td').last().scrollIntoViewIfNeeded();
      await visibleInWindow(last.locator('td').last());
      report('V04 06 07', 'All seven diagnostic fields fit, including the last row', {fields:cells.length,end:cells.at(-1)[1]});
    }
    for (const visible of [true,false]) {
      await page.evaluate(on => {document.documentElement.style.overflowY = on ? 'scroll' : 'auto';
                                document.documentElement.style.scrollbarGutter = on ? 'stable' : 'auto';}, visible);
      for (const width of [760,761,768,800,817,844,896,900]) {
        await size(width,700);
        await hit(get('#sync-control button'));
        await hit(get('#write-control button'));
        await get('#write-control button').focus();
        await get('#menu-sources').focus();
        await focusIs(get('#menu-sources'));
        report('V02 02 03', 'No overflow, controls remain reachable with and without reserved scrollbar', {reserved:visible,targets:10});
      }
    }
    await size(640,360); // 1280 x 720 at double browser zoom has this CSS layout viewport.
    await hit(get('#write-control button'));
    report('35', 'Equivalent 200% layout viewport, not hardware zoom', {cssWidth:640,overflow:0});
    await size(1280,720);
  }

  async function evidencePaths() {
    await visit('/');
    const entries = await links('.entry [data-open-action]');
    const expected = (await api('events')).map(e => e.id);
    const six = await get('.entry:has(.confirmed,.conflict,.review) [data-open-action]').evaluateAll(list =>
      list.filter(e => e.closest('li').querySelector('.entry-time time')).map(e => ({aid:e.dataset.openAction,href:e.href})));
    assert.equal(six.length, expected.length);
    const kinds = [];
    for (const {aid,href} of six) {
      await visit(href);
      const sources = await links('#detail [data-open-source]');
      const action = await api('actions/' + encodeURIComponent(aid));
      assert.ok(action.event_ids.some(id => expected.includes(id)), aid);
      const primary = sources.find(r => r.id.startsWith('school_event:')) ||
                      sources.find(r => r.id.startsWith('announcement:'));
      assert.ok(primary);
      kinds.push(primary.id.split(':')[0]);
      const cause = await get('#detail').innerText();
      for (const source of sources) {
        await get('#detail [data-open-source="' + source.id + '"]').click();
        await focusIs(get('#detail'));
        assert.equal(await get('#detail').getAttribute('data-selected-source'), source.id);
        assert.equal(await get('.material-body .verbatim').innerText().then(value => value.length > 0), true);
        assert.ok(await get('#detail [data-open-action="' + aid + '"]').count());
        await get('[data-back-action]').click();
        await focusIs(get('#detail'));
        assert.equal(await get('#detail').getAttribute('data-action-id'), aid);
      }
      if (sources.length === 3) assert.match(cause, /Zachowana decyzja rodzica/);
      assert.doesNotMatch(cause, /Liczba przykładów/);
      report('F03 A2 18 21', 'Every material returns to the exact same action', {primary:kinds.at(-1),sources:sources.length});
    }
    assert.equal(kinds.filter(kind => kind === 'school_event').length, 5);
    assert.equal(kinds.filter(kind => kind === 'announcement').length, 1);
    assert.equal(entries.length, 11);
  }

  async function directories() {
    await size(390,844);
    await visit('/sources');
    const all = await links('[data-source-row]');
    assert.equal(all.length, 50);
    const left = get('.pagination a').last();
    await left.click();
    const last = await links('[data-source-row]');
    assert.equal(last.length, 2);
    const sources = [...all, ...last];
    assert.equal(new Set(sources.map(item => item.id)).size, 52);
    const counts = {message:15, announcement:14, school_event:13, substitution:10};
    for (const [kind,count] of Object.entries(counts)) {
      await get('.filters a[href="/sources?kind=' + kind + '"]').click();
      assert.equal(await get('[data-source-row]').count(), count);
      const subset = await links('[data-source-row]');
      assert.deepEqual(subset.map(r => r.id), sources.filter(r => r.id.startsWith(kind + ':')).map(r => r.id));
      if (kind === 'substitution') {
        assert.equal(await get('[data-source-row]').filter({hasText:'Brak daty publikacji'}).count(), 10);
      }
      await roundTrip(subset.at(-1), true);
      assert.equal(new URL(page.url()).searchParams.get('kind'), kind);
      report('F04 F09 U01 13 16 17', 'Filter, count, selected item, back, forward and reload', {kind,count});
    }
    await visit('/sources?offset=50');
    await roundTrip(last[0], false);
    assert.equal(new URL(page.url()).searchParams.get('offset'), '50');
    report('F04 U01 14 16', 'The second page retains its position', {offset:50,rows:last.length});
    await visit('/sources');
    await roundTrip(all.at(-1), true);

    const messages = new Map();
    for (const source of sources) {
      await visit(source.url);
      await focusIs(get('#detail'));
      assert.equal(await get('#detail').getAttribute('data-selected-source'), source.id);
      assert.equal(await get('[data-source-row][aria-current]').getAttribute('data-source-row'), source.id);
      assert.ok((await get('.material-body').innerText()).trim());
      if (source.id.startsWith('message:')) {
        const targets = await links('#detail [data-open-action]');
        messages.set(source.id, {actions:targets.map(e => e.id),result:await get('#detail .source-lead strong').innerText()});
      }
      if (source.id === 'message:audit-5') {
        assert.equal(messages.get(source.id).actions.length, 2);
        await get('#detail [data-decision]').first().click();
        await focusIs(get(new URL(page.url()).hash));
      }
      if (source.id === 'message:audit-6') {
        assert.match(await get('.material-body').innerText(), /Koniec wiadomości/);
        await size(844,390);
        await visibleInWindow(get('#detail h2').first());
        await size(390,844);
        await visibleInWindow(get('#detail h2').first());
        await shot('long-source');
      }
    }
    assert.equal(messages.size, 15);
    await visit('/messages');
    const inbox = await links('[data-message-row]');
    assert.deepEqual(inbox.map(e => e.id), [...messages.keys()]);
    for (const [index,letter] of inbox.entries()) {
      await visit(letter.url);
      assert.equal(await get('#detail').getAttribute('data-selected-source'), letter.id);
      const current = (await links('#detail [data-open-action]')).map(e => e.id);
      assert.deepEqual(current, messages.get(letter.id).actions);
      assert.equal(await get('#detail .source-lead strong').innerText(), messages.get(letter.id).result);
      const expected = {
        'message:audit-7':'Brak treści tekstowej', 'message:audit-8':'tylko załącznik',
        'message:audit-9':'Treść niedostępna', 'message:demo-expired':'Treść usunięto po okresie przechowywania'
      }[letter.id];
      if (expected) assert.ok((await get('.material-body').innerText()).includes(expected), letter.id);
      if (index === inbox.length - 1) await get('[data-return-row]').click();
    }
    assert.equal(messages.get('message:audit-10').result, 'Przetworzono bez działania');
    assert.equal(messages.get('message:audit-1').result, 'Rozpoznano termin');
    assert.equal(new Set(messages.get('message:audit-5').actions).size, 2);
    report('F08 F10 A2 U05 08 09 10 11 13 15 18', 'All 52 distinct materials, 15 identical inbox results, one letter with two actions, four empty reasons', {opened:52, compared:15, unavailableVariants:4});
    await visit('/sources');
    await get('#source-health > summary').click();
    assert.equal(await get('#source-health article').count() >= 4, true);
    report('12', 'Fetch health for all source types', {types:4});
  }

  async function roundTrip(row, keyboard) {
    const link = get('#' + row.row);
    if (keyboard) await link.press('Enter');
    else await link.click();
    await focusIs(get('#detail'));
    await visibleInWindow(get('#detail h2').first());
    await visibleInWindow(get('#detail .material-body'));
    assert.equal(await get('#detail').getAttribute('data-selected-source'), row.id);
    if (row.id.startsWith('announcement:')) {
      const top = [];
      for (const [width,height] of [[844,390],[390,844]]) {
        await size(width,height);
        await focusIs(get('#detail'));
        const heading = await get('#detail h2').first().boundingBox();
        assert.ok(heading.y >= 0 && heading.y + heading.height <= height, JSON.stringify(heading));
        top.push(Math.round(heading.y));
      }
      report('U01 V03 14', 'Entire selected announcement heading remains visible during rotation', {top});
    }
    await page.goBack();
    await focusIs(link);
    await page.goForward();
    await focusIs(get('#detail'));
    assert.equal(await get('#detail').getAttribute('data-selected-source'), row.id);
    await page.reload();
    await focusIs(get('#detail'));
    assert.equal(await get('#detail').getAttribute('data-selected-source'), row.id);
    await get('[data-return-row]').click();
    await focusIs(link);
  }

  async function example(name, times=1) {
    // Only override a synthetic loopback navigation, retaining the real security headers.
    // Match the page used to render each fixture, including its script hashes.
    const routePath = {conflict:'/review', 'offer-conflict':'/review', gap:'/sources',
                       'attempt-reload':'/activity'}[name] || '/';
    const url = baseURL + routePath + '?panel=' + name;
    const body = fs.readFileSync(path.join(scratch,name + '.html'), 'utf8');
    await page.route(url, async route => {
      const response = await route.fetch();
      return route.fulfill({response,body});
    }, {times});
    await visit(url);
  }

  async function physicalControls() {
    await example('picker');
    assert.equal(await get('.environment').innerText(), 'DEV');
    assert.equal(await get('#write-control button').innerText(), 'Wznów zapisy');
    await get('#google-calendar select').selectOption('fictional-id');
    for (const [width,height] of [[320,568],[390,844],[540,700],[760,808],[768,808],[900,640],[1024,660],
                                  [1100,808],[1101,808],[1131,808],[1132,808],[1280,870],[1280,874],[1920,1080]]) {
      await size(width,height);
      const inside = await get('#write-control').evaluate(e => {
        const section = e.getBoundingClientRect(), button = e.querySelector('button').getBoundingClientRect();
        return button.left >= section.left && button.right <= section.right &&
               button.top >= section.top && button.bottom <= section.bottom;
      });
      assert.equal(inside,true);
      let points = 0;
      for (const selector of ['#write-control button','#sync-control button','#google-calendar select',
                              '[action="/integrations/google/preview"] button','[action="/integrations/google/cancel"] button']) {
        points += await hit(get(selector));
        points += await hit(get(selector),12);
      }
      const geometry = await get('#google-calendar').evaluate(section => {
        const x = node => node.getBoundingClientRect().left;
        const header = section.querySelector('h2');
        const label = section.querySelector('label');
        const last = section.querySelector('form:last-child button').getBoundingClientRect();
        return {inset:Math.round(x(header) - x(label)), gap:Math.round(section.getBoundingClientRect().bottom-last.bottom),
                edge:getComputedStyle(section).borderLeftWidth};
      });
      assert.ok(Math.abs(geometry.inset) < 2 && geometry.gap >= 12 && parseFloat(geometry.edge) >= 1, JSON.stringify(geometry));
      report('V01 V05 V10 U04 03 31 32 42', 'Rendered synthetic picker, section alignment, long goal, center and edges before/after scroll', {inside,points,...geometry});
      if (width === 390 || height === 874) await shot('picker-' + width);
    }
    await visit('/sources?kind=message');
    const current = get('.filters [aria-current]');
    const plain = get('.filters a').first();
    const ratios = {};
    ratios.plain = await contrast(plain);
    ratios.selected = await contrast(current);
    await plain.hover();
    ratios.hovered = await contrast(plain);
    await page.keyboard.press('Tab');
    await plain.focus();
    ratios.focused = await contrast(plain, true);
    assert.equal(await current.evaluate(e => getComputedStyle(e,'::before').content.includes('✓')),true);
    await page.emulateMedia({forcedColors:'active'});
    assert.equal(await page.evaluate(() => matchMedia('(forced-colors: active)').matches),true);
    assert.equal(await current.evaluate(e => getComputedStyle(e,'::before').content.includes('✓')),true);
    const selected = await get('.app-nav [aria-current=location], .app-tabs [aria-current=page]').evaluateAll(links =>
      links.map(link => getComputedStyle(link).textDecorationLine.includes('underline')));
    assert.deepEqual(selected, [true, true]);
    await shot('forced-colors');
    await page.emulateMedia({forcedColors:'none'});
    await visit('/review');
    await size(390,844);
    const input = get('.decision-form input[name=title]').first();
    await input.focus();
    ratios.field = await contrast(input, true);
    assert.ok(ratios.field.border >= 3);
    const radio = get('input[type=radio]').first();
    await radio.check();
    assert.equal(await radio.isChecked(),true);
    ratios.choice = await contrast(get('.offer-option:has(:checked)'));
    assert.ok(ratios.choice.border >= 3);
    await radio.evaluate(e => e.form.reset());
    report('V07 V08 33 34', 'Text contrast >= 4.5:1 and focus/border >= 3:1, forced current and selected choices', ratios);
    await example('running');
    assert.match(await get('#sync-summary').innerText(), /Sprawdzanie trwa/);
    assert.match(await get('#sync-summary').innerText(), /Nie udało się przygotować/);
    await settings();
    assert.match(await get('.technical').innerText(), /100001 \/ 100000 B/);
    report('45', 'Running and overflow are visible; sizes remain in diagnostics', {running:true,input:100001,maximum:100000});
  }

  async function contrast(locator, focused=false) {
    const ratios = await locator.evaluate((node, focused) => {
      node.scrollIntoView({block:'center'});
      const style = getComputedStyle(node);
      const bg = current => {
        const color = getComputedStyle(current).backgroundColor;
        return color === 'rgba(0, 0, 0, 0)' && current.parentElement ? bg(current.parentElement) : color;
      };
      const luminance = css => {
        const channels = css.match(/[\d.]+/g).slice(0,3).map(v => Number(v)/255)
          .map(v => v <= .04045 ? v/12.92 : Math.pow((v+.055)/1.055, 2.4));
        return channels[0]*.2126 + channels[1]*.7152 + channels[2]*.0722;
      };
      const ratio = (a,b) => {
        a = luminance(a); b = luminance(b);
        return Math.floor((Math.max(a,b)+.05)/(Math.min(a,b)+.05)*100)/100;
      };
      const rect = node.getBoundingClientRect();
      const radius = parseFloat(style.outlineOffset) + parseFloat(style.outlineWidth);
      const fits = rect.left >= radius && rect.right + radius <= innerWidth && rect.top >= radius && rect.bottom + radius <= innerHeight;
      return {text:ratio(style.color, bg(node)),border:ratio(style.borderTopColor, bg(node.parentElement)),
              outline:focused && node.matches(':focus-visible') && fits && radius >= 2 ?
                      ratio(style.outlineColor, bg(node.parentElement)) : null};
    }, focused);
    assert.ok(ratios.text >= 4.5 && (!focused || ratios.outline >= 3), locator + JSON.stringify(ratios));
    return ratios;
  }

  async function refresh(reviewSnapshot) {
    const endpoint = baseURL + '/activity/summary';
    const fetchVariant = async (name, type='text/html') => {
      const html = fs.readFileSync(path.join(scratch, name + '.html'),'utf8');
      const stamp = html.match(/data-as-of="([^"]+)"/)[1];
      await page.route(endpoint, route => route.fulfill({contentType:type + '; charset=utf-8',body:html}), {times:1});
      const wait = page.waitForResponse(endpoint);
      if (name === 'after') await page.clock.fastForward(56000);
      else await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
      await wait;
      if (type === 'text/html') await get('#sync-summary[data-as-of="' + stamp + '"]').waitFor();
      return stamp;
    };
    // The test clock removes native Navigation Timing entries. Exercise Back
    // first and replay the unchanged queue here for the live refresh checks.
    await page.clock.install();
    await page.route(baseURL + '/review', route => route.fulfill({response:reviewSnapshot}), {times:1});
    await visit('/review');
    const root = get('#sync-summary');
    const title = get('.decision-form input[name=title]').first();
    const draft = 'Czasownik – wpis roboczy';
    await title.fill(draft);
    for (const name of ['before','after','ninety','stale','disabled','paused','resumed']) {
      const stamp = await fetchVariant(name);
      const text = await root.innerText();
      const stale = ['stale','disabled','paused','resumed'].includes(name);
      assert.equal(text.includes('Dane starsze niż 90 minut'), stale, name);
      assert.equal(text.includes('Pobieranie danych jest wyłączone'), name === 'disabled');
      assert.equal(text.includes('Zapisy do kalendarza są wstrzymane'), name === 'paused');
      assert.match(text, /10:00/);
      if (name === 'after') assert.match(text, /Brak potwierdzenia.*10:15/);
      assert.equal(await title.inputValue(), draft);
      assert.ok(await title.evaluate(e => document.activeElement === e));
      if (['paused','resumed'].includes(name)) {
        const paused = name === 'paused';
        const tips = await get('.decision-form .primary').evaluateAll(buttons => buttons.map(b => ({
          value:b.value, text:document.getElementById(b.getAttribute('aria-describedby'))?.innerText
        })));
        assert.deepEqual([...new Set(tips.map(t => t.value))].sort(), ['approve','confirm_cancel','select']);
        assert.ok(tips.every(t => t.text && t.text.includes('po wznowieniu zapisów') === paused));
        assert.equal(await get('#write-control form').evaluate(el => el.hidden),paused);
        assert.equal((await get('#sync-effect').textContent()).includes('są wstrzymane'),paused);
        report('U04 UX05 31 38', 'Live write status, no replacement of drafts or stale action', {name,tips:tips.length});
      }
      report('U02 04 05 36', 'Real rendered summary, fixed success, clock threshold and separate pause state', {name,stamp,stale});
    }
    await settings();
    await title.focus();
    const attemptSnapshot = () => get('#diagnostics').evaluate(section => {
      const read = id => section.querySelector(id)?.textContent.trim();
      return {
        started:read('#diagnostic-attempt-at'),
        result:read('#diagnostic-attempt-result'),
        duration:read('#attempt-duration'),
        error:read('#diagnostic-attempt-error'),
      };
    });
    const previousAttempt = await attemptSnapshot();
    assert.match(previousAttempt.started, /09:15/);
    assert.equal(previousAttempt.result, 'Pełny sukces');
    assert.match(previousAttempt.duration, /5 s/);
    await fetchVariant('attempt-refresh');
    assert.match(await root.innerText(), /Ostatnie sprawdzenie nie powiodło się/);
    assert.equal(await get('#settings').evaluate(el => el.open), true);
    assert.deepEqual(await attemptSnapshot(), previousAttempt);
    assert.equal(await title.inputValue(), draft);
    assert.ok(await title.evaluate(e => document.activeElement === e));
    report('EXPRESSIVE', 'Refresh shows live failure and retains the complete open diagnostics snapshot and draft',
      {snapshot:previousAttempt, draftPreserved:true});
    const previous = await root.getAttribute('data-as-of');
    await fetchVariant('before','text/plain');
    await root.locator('.refresh-error').waitFor();
    assert.equal(await root.getAttribute('data-as-of'), previous);
    assert.equal(await title.inputValue(), draft);
    assert.equal(await root.locator('.refresh-error time').getAttribute('datetime'), previous);
    await title.evaluate(e => e.form.reset());
    report('U02 36', 'Malformed responses preserve the last successful status read and the draft', {previous});
    await example('attempt-reload');
    await settings();
    const reloaded = await attemptSnapshot();
    assert.match(reloaded.started, /11:30/);
    assert.equal(reloaded.result, 'Błąd');
    assert.match(reloaded.duration, /13 s/);
    assert.equal(reloaded.error, 'login_failed');
    report('EXPRESSIVE', 'A new document shows all diagnostics from the later failed attempt', {snapshot:reloaded});
  }

  async function deadline() {
    await visit('/');
    const due = get('.entry').filter({hasText:'Dostarczyć zgodę'});
    for (const seconds of ['09:59:59','10:00:00','10:00:01']) {
      if (seconds !== '09:59:59') await sync();
      const at = await get('#sync-summary').getAttribute('data-as-of');
      const wall = new Date(at).toLocaleTimeString('pl-PL',{timeZone:'Europe/Warsaw'});
      assert.equal(wall, seconds);
      assert.equal(await due.count(), seconds === '10:00:01' ? 0 : 1);
      report('A1 38 44', 'Inclusive Warsaw deadline moves to the past one second later', {wall,upcoming:await due.count()});
    }
    await get('[href="/?history=1"]').first().click();
    assert.equal(await due.count(), 1);
    await due.locator('[data-open-action]').click();
    await get('[data-return-row]').click();
    assert.equal(new URL(page.url()).searchParams.get('history'), '1');
    await get('.switch').click();
    const undated = get('#undated');
    assert.match(await undated.innerText(), /Brak daty rozpoczęcia/);
    assert.equal(await undated.locator('[data-decision], form, button').count(), 0);
    await undated.locator('[data-open-action]').click();
    await focusIs(get('#detail'));
    assert.match(await get('#detail').innerText(), /W ogłoszeniu nie podano daty/);
    assert.equal(await get('#detail [data-decision]').count(), 0);
    await visit('/review');
    assert.equal(await get('.proposal').count(),3);
    report('A1 F05 F09 25 40', 'Undated issue keeps its evidence without opening a decision', {remaining:3});
  }

  async function guardDrafts() {
    await visit('/review');
    const form = card('Zajęcia plastyczne').locator('form');
    const title = field(form,'title');
    const second = field(card('Dni otwarte'),'title');
    const draft = 'Tytuł próbny z zażółconą gęślą';
    const edited = '2030-03-28';
    await title.fill(draft);
    await field(form,'start').fill(edited);
    await second.fill('Drugi szkic');
    await form.locator('button[type=reset]').click();
    assert.equal(await title.inputValue(), 'Zajęcia plastyczne');
    assert.equal(await second.inputValue(), 'Drugi szkic');
    await second.evaluate(e => e.form.reset());
    await title.fill(draft);
    await field(form,'start').fill(edited);
    await card('Zajęcia plastyczne').locator('summary').click();
    assert.match(await card('Zajęcia plastyczne').locator('.verbatim').innerText(), /Sprawdź termin/);
    for (const attempt of [
      () => card('Zajęcia plastyczne').locator('[data-open-source]').click({noWaitAfter:true}),
      () => get('#menu-sources').click({noWaitAfter:true}),
      () => get('#menu-state').click({noWaitAfter:true}),
      () => page.reload(), () => page.goBack()
    ]) {
      const pending = page.waitForEvent('dialog');
      const result = attempt().catch(error => error);
      const dialog = await pending;
      assert.equal(dialog.type(),'beforeunload');
      await dialog.dismiss();
      await result;
      assert.equal(await title.inputValue(), draft);
      assert.equal(await field(form,'start').inputValue(), edited);
    }
    const stored = await page.evaluate(() => [localStorage.length,sessionStorage.length]);
    assert.deepEqual(stored,[0,0]);
    const checkbox = field(form,'all_day');
    assert.equal(await checkbox.isChecked(), false);
    await hit(checkbox);
    await form.locator('.checkbox').click();
    assert.equal(await checkbox.isChecked(), true);
    await checkbox.press('Space');
    assert.equal(await checkbox.isChecked(), false);
    await checkbox.check();
    const label = await form.locator('.checkbox').boundingBox();
    const bounds = await form.boundingBox();
    assert.ok(label.x + label.width < bounds.x + bounds.width - 12);
    await page.mouse.click(bounds.x + bounds.width - 10,label.y + label.height/2);
    assert.equal(await checkbox.isChecked(), true);
    await form.locator('button[type=reset]').click();
    assert.equal(await title.inputValue(), 'Zajęcia plastyczne');
    assert.equal(await checkbox.isChecked(), false);
    assert.equal(await get('.proposal').count(), 9);
    report('F07 V06 27 28', 'Two-field draft, inline evidence, leave protection, reset one, checkbox and whitespace', {blockedNavigations:4,cards:9,stored});
  }

  async function incorrectFields() {
    const form = card('Zajęcia plastyczne').locator('form');
    const title = field(form,'title');
    const badFields = [
      [{title:'    '},'title'], [{title:'ń'.repeat(301)},'title'], [{start:'2030-02-31'},'start'],
      [{end:'2030-03-07'},'end_time'], [{start_time:'24:10'},'start_time'],
      [{start:'2030-03-31',start_time:'02:30'},'start_time'],
      [{start:'2030-10-27',start_time:'02:30'},'start_time']
    ];
    for (const [patch, name] of badFields) {
      const response = await post(form, {action:'approve',...patch});
      assert.equal(response.status(),422);
      assert.ok((await response.text()).includes('aria-describedby="error-' + await card('Zajęcia plastyczne').getAttribute('data-proposal-id') + '-' + name + '"'), name);
    }
    await title.fill('Nie zgub poprawnego tytułu');
    await field(form,'end_time').fill('14:00');
    await submit(form.locator('button.primary'),422);
    await focusIs(field(form,'end_time'));
    assert.equal(await title.inputValue(),'Nie zgub poprawnego tytułu');
    await form.locator('button[type=reset]').click();
    assert.equal(await title.inputValue(), 'Zajęcia plastyczne');
    assert.equal(await get('[aria-invalid=true]').count(),0);
    report('F06 24 25 26', 'Field-bound errors for title, impossible date, reversed range, and both clock changes', {rejected:badFields.length+1,status:422});
  }

  async function accessStatus(recovered) {
    await visit('/sources');
    await get('#source-health > summary').click();
    const login = get('#source-health article').filter({hasText:'Dostęp do Librusa'});
    const text = await login.innerText();
    assert.match(text, recovered ? /Odzyskano dostęp.*10:17[\s\S]*Nie musisz/ : /Nie udało się zalogować[\s\S]*10:15[\s\S]*Sprawdź/);
    assert.doesNotMatch(text, /login_failed/);
    await login.locator('summary').click();
    assert.match(await login.innerText(), /login_failed/);
    report('U07 12', 'Login state, time and next step precede optional diagnostics', {recovered});
  }

  async function failure() {
    await size(1280,720);
    await visit('/');
    await shot('failed');
    assert.match(await get('#sync-summary').innerText(), /nie powiodło się/);
    assert.doesNotMatch(await get('#sync-summary').innerText(), /login_failed/);
    assert.match(await get('#sync-summary').innerText(), /Wynik zapisu nieznany/);
    await accessStatus(false);
    const partial = get('#source-health article').filter({hasText:'source_collection_incomplete'});
    assert.equal(await partial.count(), 3);
    for (const source of await partial.all()) {
      assert.match(await source.innerText(), /Nie udało się pobrać wszystkich danych/);
      assert.doesNotMatch(await source.innerText(), /source_collection_incomplete/);
      await source.locator('summary').click();
      assert.match(await source.innerText(), /source_collection_incomplete/);
    }
    report('U07 12', 'Incomplete collection explained before expanding technical codes', {sources:3});
    const events = await api('events');
    await visit('/preview');
    const cancellation = get('.planned').filter({hasText:'Organizator odwołał próbę.'});
    for (const [width,height] of [[390,844],[1280,720]]) {
      await size(width,height);
      const text = await cancellation.innerText();
      assert.match(text, /Proponowane odwołanie/);
      assert.match(text, /Próba zespołu/);
      assert.match(text, /07.03.2030, 16:00/);
      assert.match(text, /Podgląd nie odwołał wydarzenia/);
      assert.equal(await get('form').count(),0);
      assert.ok(await get('.planned').filter({hasText:'Proponowana zmiana'}).count());
      assert.ok(await get('.planned').filter({hasText:'Proponowany nowy termin'}).count());
      report('UX07 44', 'Saved cancellation without action, separate change and creation previews', {forms:0});
    }
    await cancellation.locator('a[href^="/actions/"]').click();
    await focusIs(get('#detail'));
    assert.match(await get('#detail h1').innerText(), /Próba zespołu/);
    assert.deepEqual(await api('events'),events);
    await visit('/activity');
    assert.equal(await get('[data-metric=interrupted] strong').textContent(),'1');
    await visit('/');
    await get('.entry [data-open-action]').filter({hasText:'Wycieczka klasy'}).click();
    const previous = await get('.history-entry').innerText();
    assert.match(previous, /odrzucono/);
    assert.match(previous, /Poprzednia treść jest niedostępna/);
    assert.doesNotMatch(previous, /Potwierdzamy wyjazd/);
    assert.match(await get('main').innerText(), /Organizator potwierdził/);
    report('A2 45', 'Earlier rejection and missing earlier version are separate from the new proposal', {current:'review', earlier:'ignored'});
    await guardDrafts();
    await incorrectFields();
    await visit('/review');
    const ordinary = card('Zajęcia plastyczne').locator('form');
    const newTitle = 'Ł'.repeat(300);
    await field(ordinary,'title').fill(newTitle);
    await field(ordinary,'start_time').fill('15:30');
    await field(ordinary,'end_time').fill('17:45');
    const old = await ordinary.evaluate(e => ({action:new URL(e.getAttribute('action'),document.baseURI).href, fields:Object.fromEntries(new FormData(e))}));
    await submit(ordinary.locator('button.primary'));
    const duplicate = await page.request.post(old.action, {headers:{origin:baseURL},form:{...old.fields, action:'approve'},maxRedirects:0});
    assert.equal(duplicate.status(),409);
    assert.match(await duplicate.text(), /Sprawdź aktualny stan/);
    await submit(card('Wystawa').locator('button[value=reject]'));
    await submit(card('Próba zespołu').locator('button[value=confirm_cancel]'));
    const changed = card('Turniej');
    assert.match(await changed.innerText(), /16:00[\s\S]*17:00/);
    await submit(changed.locator('button.primary'));
    const fullDay = card('Dni otwarte');
    await field(fullDay,'all_day').check();
    await field(fullDay,'start').fill('2030-03-23');
    await field(fullDay,'end').fill('2030-03-25');
    await submit(fullDay.locator('button.primary'));
    const due = card(/^Oddać kartę/);
    await field(due,'due_time').fill('12:34');
    await submit(due.locator('button.primary'));
    await page.reload();
    const saved = await api('proposals');
    const find = key => saved.find(item => item.message_id === key);
    assert.ok(find('demo-decision').title.endsWith(newTitle));
    assert.ok(find('demo-decision').user_edited);
    assert.ok(find('demo-decision').start.includes('T15:30:00+01:00'));
    assert.ok(find('demo-decision').end.includes('T17:45:00+01:00'));
    assert.equal(find('demo-all-day').end, '2030-03-26');
    assert.equal(find('demo-reject').status,'ignored');
    assert.ok(find('demo-deadline').due_at.includes('T12:34:00+01:00'));
    assert.equal(find('demo-deadline').all_day,true);
    report('A5 F06 24 25 26 40', 'Approval, edited time, inclusive date, deadline, rejection and explicit cancellation, stale retry', {title:300,duplicate:409,exclusiveEnd:find('demo-all-day').end});
    await offersAndEffects();
  }

  async function offersAndEffects() {
    await settings();
    await submit(get('#write-control button'));
    await visit('/review');
    assert.match(await get('#sync-summary').innerText(), /Zapisy do kalendarza są wstrzymane/);
    const first = card('Pracownia A');
    const other = card('Pracownia B');
    assert.equal(await first.getByRole('radio').count(),2);
    assert.equal(await get('.offer-group :checked').count(),0);
    await first.getByRole('radio').last().check();
    const old = await first.locator('form').evaluate(form => ({
      url:new URL(form.getAttribute('action'),document.baseURI).href,fields:Object.fromEntries(new FormData(form))
    }));
    await submit(first.locator('button[value=select]'));
    const stale = await page.request.post(old.url, {form:{...old.fields,decision:'select'},headers:{origin:baseURL},maxRedirects:0});
    assert.equal(stale.status(),409);
    const conflict = await stale.text();
    assert.match(conflict,/Wybrano termin/);
    assert.match(conflict,/Sprawdź aktualny stan oferty/);
    await submit(other.locator('button[value=reject]'));
    const groups = await api('proposal-groups');
    const chosen = groups.find(group => group.message_id === 'offer-0');
    assert.equal(chosen.status,'selected');
    assert.equal(chosen.selected_proposal_id,old.fields.proposal_id);
    assert.equal(groups.find(group => group.message_id === 'offer-1').status,'rejected');
    assert.equal(chosen.members.filter(m => m.status === 'ignored').length,1);
    report('A5 41', 'Single offer choice, stale repeat rejected and other complete offer rejected', {selected:1,stale:409,rejected:1});
    const pending = await api('status');
    assert.equal(chosen.members.find(m => m.id === old.fields.proposal_id).status, 'pending');
    report('UX05 31', 'Selection during pause recorded, delivery still pending', {paused:pending.writes_paused});
    await sync();
    const paused = await api('status');
    assert.equal(paused.events,pending.events);
    assert.equal(paused.operations_unknown,1);
    assert.ok(paused.writes_paused);
    assert.match(await get('#sync-summary').innerText(), /Dostęp odzyskany/);
    assert.equal(await get('#attempt-duration time').getAttribute('datetime'), 'PT0S');
    await shot('recovered');
    await accessStatus(true);
    report('U07 A5 12 38 39', 'Manual recovery with writes paused leaves every operation untouched', {events:paused.events,unknown:paused.operations_unknown});
    await settings();
    await submit(get('#write-control button'));
    assert.equal((await api('status')).writes_paused,false);
    await sync();
    const settled = await api('status');
    assert.equal(settled.operations_unknown,0);
    assert.equal(settled.events_cancelled,1);
    assert.equal(settled.events,5);
    await visit('/review');
    const selected = get('[data-proposal-id="' + old.fields.proposal_id + '"]');
    assert.match(await selected.innerText(), /Wybrany termin wymaga sprawdzenia/);
    await selected.locator('.proposal-heading a').click();
    await focusIs(get('#detail'));
    const checkScope = async container => {
      const text = await container.innerText();
      assert.match(text, /Pozostałe opcje są zamknięte/);
      assert.match(text, /Odrzucenie dotyczy tylko wybranego terminu/);
      assert.match(text, /Brak wiarygodnego wpisu do porównania/);
      assert.doesNotMatch(text, /odrzucić całą ofertę|Wpis różni się od propozycji/);
      await container.getByText('Pierwotne uzasadnienie oferty',{exact:true}).click();
      assert.match(await container.innerText(), /odrzucić całą ofertę/);
    };
    await checkScope(get('#detail'));
    await get('#detail [data-decision]').click();
    await focusIs(selected);
    await page.reload();
    await focusIs(selected);
    await checkScope(selected);
    assert.equal(await selected.getByRole('button',{name:/^Odrzuć wybrany termin,/}).count(),1);
    await visit('/messages/offer-0#detail');
    assert.doesNotMatch(await get('#detail').innerText(), /odrzucić całą ofertę/);
    assert.equal(await get('#detail input[type=radio]').count(),0);
    await get('#detail [data-decision]').click();
    await focusIs(selected);
    report('UX06 41', 'After conflict, closed options, historical reason and unavailable comparison are explicit', {radio:0,selected:1});
    assert.equal(await get('.offer-group :checked').count(),0);
    assert.equal(await get('.proposal').count(),2);
    await submit(selected.locator('button.primary'));
    await sync();
    const after = await api('status');
    assert.equal(after.events,6);
    assert.equal(after.events_cancelled,1);
    await sync();
    await page.reload();
    const all = await api('events');
    assert.equal(all.length,6);
    assert.equal(all.filter(e => e.proposal_id === old.fields.proposal_id).length,1);
    assert.equal(new Set(all.map(e => e.id)).size,6);
    const approved = all.find(e => e.message_id === 'demo-decision');
    assert.ok(approved.snapshot.start.dateTime.includes('T15:30:00+01:00'));
    assert.ok(approved.snapshot.end.dateTime.includes('T17:45:00+01:00'));
    assert.ok(all.some(e => e.snapshot.summary.includes('Turniej') && e.snapshot.start.dateTime.includes('T17:00:00')));
    assert.ok(all.some(e => e.snapshot.start.date === '2030-03-23' && e.snapshot.end.date === '2030-03-26'));
    assert.ok(all.some(e => e.snapshot.start.date && e.snapshot.summary.endsWith('do 12:34')));
    await visit('/activity');
    assert.equal(await get('[data-metric=cancel] strong').innerText(),'1');
    assert.equal(await get('[data-metric=update] strong').innerText(),'1');
    assert.equal(await get('[data-metric=create] strong').innerText(),'7');
    report('A4 A5 38 39 40 41 43', 'Mock readback, chosen-option conflict, correction, one cancellation and repeat-safe effects', {active:6,created:7,updated:1,cancelled:1,unknown:0});
  }

}
module.exports = {checkAgenda};
