// Screenshot the actual local app. No remote sites, accounts or model calls.
const [baseURL, output, calendarFile, qaOutput, playwrightModule, browserExecutable, scenario='default', probe=''] = process.argv.slice(2);
const {chromium} = require(playwrightModule);
const {checkAgenda} = require('./agenda_checks.cjs');
const {pathToFileURL} = require('node:url');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');

async function captureThrough(page, filename, section, adjacentRows) {
  const sectionBottom = await section.evaluate(element => element.getBoundingClientRect().bottom + scrollY);
  let bottom = sectionBottom + 16;
  if (adjacentRows) {
    // End between rows so the adjacent column has no partial entry.
    const rowEnd = await adjacentRows.evaluateAll((rows, minimum) => rows
      .map(row => row.getBoundingClientRect().bottom + scrollY)
      .find(end => Math.floor(end) >= minimum), sectionBottom);
    bottom = rowEnd ?? bottom;
  }
  await page.screenshot({path:path.join(output, filename), fullPage:true,
    clip:{x:0, y:0, width:page.viewportSize().width, height:Math.floor(bottom)}});
}

async function testLateSummary(page) {
  const endpoint = baseURL + '/activity/summary';
  const fragment = await (await page.request.get(endpoint)).text();
  const older = '2030-03-06T09:16:00+00:00';
  const newer = '2030-03-06T09:17:00+00:00';
  const summary = page.locator('#sync-summary');
  const draft = 'Kółko próbne – zmieniony tytuł';
  const resume = () => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
  for (const path of ['/review', '/activity']) {
    await page.goto(baseURL + path);
    if (path === '/activity') {
      await page.locator('.filters a[href*="period=7d"]').click();
      await page.locator('[data-metric="ok"]').click();
      await page.waitForLoadState('load');
    }
    const selected = page.url();
    const title = page.locator('.decision-form input[name="title"]').first();
    let release;
    const delay = new Promise(resolve => { release = resolve; });
    let requests = 0;
    const intercept = async route => {
      const index = ++requests;
      if (index === 1) await delay;
      const body = fragment.replace(/data-as-of="[^"]+"/, 'data-as-of="' + (index === 2 ? newer : older) + '"');
      await route.fulfill({body, contentType:'text/html; charset=utf-8'});
    };
    await page.route(endpoint, intercept);
    try {
      const request = page.waitForRequest(endpoint, {timeout:3000});
      await resume();
      const first = await request;
      if (path === '/review') await title.fill(draft);
      await resume();
      await page.waitForSelector('#sync-summary[data-as-of="' + newer + '"]');
      release();
      await (await first.response()).finished();
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
      assert.strictEqual(await summary.getAttribute('data-as-of'), newer);
      assert.strictEqual(page.url(), selected);
      if (path === '/review') {
        assert.strictEqual(await title.inputValue(), draft);
        assert.strictEqual(await title.evaluate(e => e === document.activeElement), true);
        await title.evaluate(e => e.form.reset());
        assert.strictEqual(await title.inputValue(), await title.getAttribute('data-original'));
      } else {
        assert.strictEqual(new URL(selected).searchParams.get('period'), '7d');
        assert.ok(new URL(selected).searchParams.get('at'));
        assert.strictEqual(await page.locator('.stat[aria-current]').getAttribute('data-metric'), 'ok');
      }
    } finally {
      release();
      await page.unroute(endpoint, intercept);
    }
  }
}

(async () => {
  // The review checks switch between normal and hidden scrollbars. A launch
  // flag hiding them globally would silently exercise the same layout twice.
  const measureBars = scenario === 'audit' || scenario === 'history';
  const browser = await chromium.launch({headless:true,
    ...(measureBars ? {ignoreDefaultArgs:['--hide-scrollbars']} : {}),
    ...(browserExecutable ? {executablePath:browserExecutable} : {channel:'chromium'})});
  try {
    assert.match(baseURL, /^http:\/\/127\.0\.0\.1:\d+$/);
    const context = await browser.newContext({viewport:{width:1440,height:1080}, deviceScaleFactor:1, hasTouch:true});
    const errors = [];
    const blockedRequests = [];
    context.on('weberror', error => errors.push(String(error.error())));
    context.on('console', message => { if(message.type()==='error') errors.push({url:message.location().url, text:message.text()}); });
    await context.route('**/*', route => {
      const url = route.request().url();
      if(url.startsWith(baseURL+'/') || url === pathToFileURL(calendarFile).href) return route.continue();
      blockedRequests.push(url);
      return route.abort();
    });
    const page = await context.newPage();
    const display = measureBars && await context.newCDPSession(page);
    if (display) await display.send('Emulation.setScrollbarsHidden',{hidden:true});
    await page.goto(baseURL+'/');
    page.setDefaultTimeout(6000);
    if(await page.title() !== 'Agenda | Szkolny terminarz') throw Error('Wrong app page identity');
    await page.getByText('Demo — dane fikcyjne / fictional data', {exact:true}).waitFor();
    await page.getByRole('heading',{name:'Agenda',exact:true,level:1}).waitFor();
    if (scenario === 'default') {
      await captureThrough(page, 'agenda.png', page.locator('.digest'), page.locator('.planner > .entry'));
    }
    const linkEvidence = await checkAgenda(page, {baseURL, scenario, probe, qaOutput, browser, errors, blockedRequests, display,
                                                 scratch:path.dirname(calendarFile)});
    if (scenario !== 'default' || probe) return;
    await testLateSummary(page);
    await page.goto(baseURL+'/messages');
    await page.getByRole('heading',{name:'Wiadomości',exact:true}).waitFor();
    await page.screenshot({path:path.join(output,'inbox.png'),fullPage:true});
    await page.locator('#menu-state').click();
    await page.locator('#menu-preview').click();
    await page.getByRole('heading',{name:'Podgląd agendy',exact:true}).waitFor();
    await page.getByText('To samo wyjście w trzech źródłach: jedno działanie i jeden wpis.',{exact:true}).waitFor();
    await page.getByText('Zachowano wcześniejsze odrzucenie udziału przez rodzica.',{exact:true}).waitFor();
    if(await page.locator('form').count()) throw Error('Preview contains mutation controls');
    if(await page.getByText('Proponowana zmiana wobec obecnego działania',{exact:true}).count()) throw Error('Link/ignore incorrectly displayed as field removal');
    if(!await page.getByText(/Ostatnie pobranie źródeł/).count()) throw Error('Preview has no stored-source freshness evidence');
    await page.screenshot({path:path.join(qaOutput,'agenda-preview.png'),fullPage:true});
    await page.getByRole('link',{name:'Otwórz powiązaną sprawę, Powiązano, pozycja 2',exact:true}).click();
    await page.getByRole('heading',{name:'Wyjście do planetarium',exact:true,level:1}).waitFor();
    if(await page.locator('#detail a[data-open-source]').count() !== 3) throw Error('Shared trip lost a supporting source');
    await page.goto(baseURL+'/messages');
    await page.getByRole('link').filter({hasText:'Wyjście klasy do planetarium'}).click();
    await page.getByRole('heading',{name:'Wyjście klasy do planetarium',exact:true,level:2}).waitFor();
    await page.getByRole('link',{name:'Wyjście do planetarium',exact:true}).waitFor();
    await captureThrough(page, 'message-detail.png', page.locator('#detail'), page.locator('.directory > li'));
    await page.locator('#menu-review').click();
    await page.getByRole('heading',{name:'Dodatkowe warsztaty robotyki',exact:true}).waitFor();
    const robotics = page.locator('article.proposal').filter({
      has:page.getByRole('heading',{name:'Dodatkowe warsztaty robotyki',exact:true})
    });
    const evidence = robotics.locator('details.evidence');
    const quote = evidence.locator('blockquote').filter({hasText:'Udział jest dobrowolny i wymaga zapisu przez rodzica.'});
    await evidence.locator('summary').click();
    assert.ok(await quote.isVisible());
    await evidence.locator('summary').click();
    await page.evaluate(()=>window.scrollTo(0,0));
    assert.equal(await page.locator('blockquote').evaluateAll(items=>items.some(e=>!e.textContent.trim())),false);
    const firstDecision = page.locator('.decisions > article').first();
    assert.equal(await firstDecision.getByRole('heading', {level:2}).innerText(), 'Cykl teatralny — spotkanie 2');
    await firstDecision.locator('details.evidence summary').click();
    assert.ok(await firstDecision.getByText('Uczestnicy biorą udział w obu spotkaniach.', {exact:true}).isVisible());
    await captureThrough(page, 'extracurricular-review.png', firstDecision);
    await robotics.getByRole('button',{name:/^Tak, dodaj, Dodatkowe warsztaty/}).click();
    // The redirected queue can still be parsing the script before its first form.
    await page.waitForURL(baseURL+'/review?notice=resolved', {waitUntil:'domcontentloaded'});
    const proposals = await (await page.request.get(baseURL+'/api/proposals')).json();
    if(!proposals.some(p=>p.message_id==='demo-robotics' && p.status==='pending' && p.user_approved===true)) throw Error('Approval did not persist');
    const offer = page.locator('.offer-group');
    const [openOffer] = await (await page.request.get(baseURL+'/api/proposal-groups')).json();
    assert.equal(openOffer.members.length, 3);
    const expired = openOffer.members.find(option => option.start.startsWith('2030-03-05'));
    assert.equal(expired.status, 'ignored');
    const options = offer.getByRole('radio');
    assert.equal(await options.count(), 2);
    assert.deepEqual(await options.evaluateAll(inputs => inputs.map(input => input.value).sort()),
      openOffer.members.filter(option => option.id !== expired.id).map(option => option.id).sort());
    if(await offer.locator('input[type=radio]:checked').count()) throw Error('Offer preselects a date');
    await offer.getByRole('radio',{name:/09\.03\.2030/}).check();
    await offer.getByRole('button',{name:/^Dodaj wybrany termin, Szkolenie pierwszej pomocy, pozycja /}).click();
    await page.goto(baseURL+'/messages/demo-training-choice');
    await page.getByText('Wybrano termin',{exact:true}).waitFor();
    if(await page.getByRole('radio').count()) throw Error('Closed offer still selectable');
    const groups = await (await page.request.get(baseURL+'/api/proposal-groups')).json();
    if(groups.length !== 1 || groups[0].status !== 'selected' || !groups[0].selected_proposal_id) throw Error('Group selection did not persist');
    if(groups[0].members.filter(option=>option.status==='pending' && option.user_approved).length !== 1 || groups[0].members.some(option=>option.id!==groups[0].selected_proposal_id && option.status!=='ignored')) throw Error('Selection did not close every sibling');
    await page.screenshot({path:path.join(qaOutput,'offer-selected.png'),fullPage:true});
    await page.goto(baseURL+'/messages/demo-training-choice');
    await page.getByText('Wybrano termin',{exact:true}).waitFor();
    await page.goto(baseURL+'/');
    await page.locator('#settings > summary').click();
    await page.getByRole('button',{name:'Wstrzymaj zapisy',exact:true}).click();
    await page.locator('#settings > summary').click();
    await page.getByRole('button',{name:'Wznów zapisy',exact:true}).waitFor();
    await page.getByRole('button',{name:'Sprawdź teraz',exact:true}).click();
    await page.getByRole('status').filter({hasText:'Zlecono sprawdzenie'}).waitFor();
    const mobile = await browser.newPage({viewport:{width:390,height:844}, deviceScaleFactor:1});
    mobile.on('pageerror', error => errors.push(String(error)));
    await mobile.route('**/*', route => {
      const url = route.request().url();
      if(url.startsWith(baseURL+'/')) return route.continue();
      blockedRequests.push(url); return route.abort();
    });
    await mobile.goto(baseURL+'/preview');
    await mobile.getByRole('heading',{name:'Podgląd agendy',exact:true}).waitFor();
    if(await mobile.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth)) throw Error('Mobile agenda horizontal overflow');
    await mobile.screenshot({path:path.join(qaOutput,'mobile-agenda-preview.png'),fullPage:true});
    await mobile.goto(baseURL+'/messages');
    await mobile.getByRole('link').filter({hasText:'Szkolenie pierwszej pomocy — wybierz jeden termin'}).click();
    await mobile.getByRole('heading',{name:'Szkolenie pierwszej pomocy — wybierz jeden termin',exact:true,level:2}).waitFor();
    await mobile.getByText('Wybrano termin',{exact:true}).waitFor();
    if(await mobile.evaluate(()=>document.documentElement.scrollWidth>window.innerWidth)) throw Error('Mobile horizontal overflow');
    await mobile.screenshot({path:path.join(qaOutput,'mobile-detail.png'),fullPage:true});
    await page.goto(pathToFileURL(calendarFile).href);
    await page.getByText('Demo — dane fikcyjne / fictional data',{exact:true}).waitFor();
    await page.screenshot({path:path.join(output,'calendar-week.png'),fullPage:true});
    if(errors.length) throw Error('Browser errors: '+JSON.stringify(errors));
    if(blockedRequests.length) throw Error('Unexpected remote requests attempted: '+blockedRequests.join('\n'));
    fs.writeFileSync(path.join(qaOutput,'checks.json'),JSON.stringify({
      browser:browser.version(),desktop:[1440,1080],mobile:[390,844],
      identity:true,nonblank:true,noFrameworkOverlay:true,consoleErrors:errors,evidence:linkEvidence,
      interactions:['out-of-order status replies keep the latest summary, draft, focus and fixed history window','whole-agenda preview → one trip with three sources → shared action detail; preview has no mutation forms','inbox → source detail → recognized event','review → approve standalone → pending with user_approved=true','offer → no default, expired date hidden and stored as ignored → select future → all siblings closed → same state in message detail','pause writes → paused','check now → demo-only request notice','mobile inbox → detail'],
      network:'Only localhost app assets and local illustration; no service/model/calendar calls.',
      blockedRequests,
      screenshots:['agenda.png','inbox.png','message-detail.png','extracurricular-review.png','calendar-week.png']
    },null,2));
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1)});
