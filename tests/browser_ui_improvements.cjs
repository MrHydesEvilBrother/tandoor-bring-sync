const {chromium}=require('playwright');
const assert=require('assert/strict');
const fs=require('fs');
const expectedVersion='v'+fs.readFileSync('selfservice/VERSION','utf8').trim();
// Review evidence, consent, and return actions are visible in both languages.
async function checkMappingLayouts(page, seed, languageChoice, submit) {
 const screenshots = process.env.MAPPING_SCREENSHOTS_DIR;
 const captureDirectory = 'work/screenshots';
 if (['CAPTURE_SCREENSHOTS','CAPTURE_FEATURE_SCREENSHOTS','CAPTURE_NAVIGATION_SCREENSHOTS']
     .some(flag=>process.env[flag]==='1')) fs.mkdirSync(captureDirectory, {recursive:true});
 if (screenshots) fs.mkdirSync(screenshots, {recursive:true});
 const form = action => page.locator('form[action$="/mapping/' + action + '"]');
 const button = action => form(action).locator('button');
 const review = page.locator('.mapping-review');
 const safety = review.locator('.mapping-safety');
 const cancel = button('cancel');
 const text = {
  en: {observations:'Item observations', safety:'Safety information', paused:'Sync paused',
       blocked:'Action blocked', archive:'Archived', reason:'Current review reason',
       visibility:'Source membership and visibility', last:'Last known', current:'observation now',
       unknown:'actual remote state unknown', itemId:'Tandoor ID:', proposed:'Proposed states after this action'},
  de: {observations:'Artikelbeobachtungen', safety:'Sicherheitshinweise', paused:'Synchronisation pausiert',
       blocked:'Aktion gesperrt', archive:'Archiviert', reason:'Aktueller Prüfgrund',
       visibility:'Quellenzugehörigkeit und Sichtbarkeit', last:'Letzter bekannter', current:'Aktuell in',
       unknown:'Status im jeweiligen Dienst ist unbekannt', itemId:'Tandoor-ID:', proposed:'Vorgeschlagene Zustände nach dieser Aktion'}
 };
 async function layout(view, language, pairs = page.locator('.mapping-review-grid')) {
  for (const theme of ['light','dark']) {
   await page.emulateMedia({colorScheme:theme});
   for (const width of [320,390,768,1440]) {
    await page.setViewportSize({width,height:900});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
     `${view} overflows at ${width}px in ${language}/${theme}`);
    for (const pair of await pairs.all()) {
     const [first, second] = await Promise.all(
      [1, 2].map(i => pair.locator(`:scope > :nth-child(${i})`).boundingBox()));
     assert(first && second, 'Comparison panels must be visible');
     if (width <= 600) {
      assert(Math.abs(first.x - second.x) < 1 && second.y >= first.y + first.height,
       'Comparison panels must stack in reading order');
     } else {
      assert(Math.abs(first.y - second.y) < 1 && Math.abs(first.width - second.width) < 1,
       'Comparison panels must share a row and width');
     }
    }
    const current = page.locator('.mapping-observation dl > div:nth-child(2)');
    if (width > 600 && await current.count() === 2) {
     const [tandoor, bring] = await Promise.all([current.first().boundingBox(), current.last().boundingBox()]);
     assert(Math.abs(tandoor.y - bring.y) < 1, 'Current states must align below the last-known states');
    }
    if (view === 'archive') {
     for (const row of await page.locator('.mapping-archive-row').all()) {
      const status = await row.locator('.mapping-archive-status').boundingBox();
      const action = await row.getByRole('button').boundingBox();
      assert(action.height >= 44);
      assert(width <= 600 ? action.y >= status.y + status.height : action.x >= status.x + status.width);
     }
    }
    if (await cancel.isVisible()) {
     const back = await cancel.boundingBox();
     const primary = await review.locator('button.primary').boundingBox();
     assert(back.height >= 44 && primary.height >= 44);
     assert(width <= 600 ? back.y >= primary.y + primary.height : back.x >= primary.x + primary.width);
    }
    const capture = (width === 1440 && language === 'de' && theme === 'light' && ['review','archive'].includes(view))
      || (width === 390 && language === 'en' && theme === 'dark' && ['review','archive','reactivate','bulk','recovery-blocked'].includes(view));
    if (screenshots && capture) {
     const subject = view === 'archive' ? page.locator('#archived-mappings') : review;
     await subject.screenshot({path:`${screenshots}/${view}-${language}-${theme}-${width}.png`});
    }
   }
  }
 }
 async function assertConsent(action, count) {
  const inputs = form(action).locator('input[type="checkbox"]');
  assert.equal(await inputs.count(), count);
  assert.equal(await form(action).evaluate(el => el.checkValidity()), false);
  for (const input of await inputs.all()) {
   assert.equal(await input.getAttribute('required'), '');
   assert.equal(await input.isChecked(), false);
  }
 }

 for (const language of ['de','en']) {
  const copy = text[language];
  await seed('layout_paused');
  await languageChoice(language);
  const pause = page.locator('.mapping-paused');
  const start = pause.locator('button');
  assert(await pause.isVisible());
  assert.equal(await start.evaluate(el => getComputedStyle(el).color),
   await page.locator('.brand').evaluate(el => getComputedStyle(el.querySelector('.brand-mark')).backgroundColor));
  await submit(start);
  assert.equal(await review.locator('header .mapping-state-label').innerText(), copy.paused);
  for (const heading of [copy.reason, copy.visibility, copy.observations]) {
   assert(await review.getByRole('heading', {name:heading}).isVisible());
  }
  assert(await safety.getByRole('heading', {name:copy.safety}).isVisible());
  assert.equal(await safety.locator('p').count(), 2);
  const observations = review.locator('.mapping-observation');
  assert.deepEqual(await observations.locator('h4').allTextContents(), ['Tandoor','Bring!']);
  for (const provider of await observations.all()) {
   const labels = await provider.locator('dt').allTextContents();
   assert(labels[0].includes(copy.last) && labels[1].includes(copy.current));
  }
  assert((await observations.nth(1).locator('.mapping-unobserved').innerText()).includes(copy.unknown));
  await assertConsent('confirm', 2);
  await layout('review', language);
  const uncertainty = form('confirm').locator('[name="uncertainty"]');
  const confirmation = form('confirm').locator('[name="confirm"]');
  await uncertainty.focus();
  assert(await uncertainty.evaluate(el => el.matches(':focus-visible')));
  await page.keyboard.press('Space');
  assert(await uncertainty.isChecked());
  assert.equal(await form('confirm').evaluate(el => el.checkValidity()), false);
  await page.keyboard.press('Tab');
  assert(await confirmation.evaluate(el => el === document.activeElement));
  await page.keyboard.press('Tab');
  assert(await button('confirm').evaluate(el => el === document.activeElement));
  await page.keyboard.press('Tab');
  assert(await cancel.evaluate(el => el === document.activeElement));
  await Promise.all([page.waitForNavigation(), page.keyboard.press('Enter')]);
  assert(await start.isVisible());

  await seed('long');
  await submit(button('start').first());
  assert((await review.locator('.mapping-review-name').innerText()).length > 150);
  await layout('long-name', language);
  await submit(cancel);

  await seed('layout_archive');
  const archive = page.locator('#archived-mappings');
  await archive.locator(':scope > summary').focus();
  await page.keyboard.press('Enter');
  const rows = archive.locator('.mapping-archive-row');
  assert.equal(await rows.count(), 4);
  for (const row of await rows.all()) {
   assert.equal(await row.locator('.mapping-state-label').innerText(), copy.archive);
   assert(await row.locator('.mapping-archive-status > span').nth(1).isVisible());
   assert(await row.getByRole('button').isVisible());
  }
  await layout('archive', language);

  await seed('layout_paused');
  await submit(button('bulk-start'));
  assert((await review.locator('.mapping-batch-list li').innerText()).includes(copy.itemId));
  assert.equal(await safety.locator('p').count(), 3);
  await assertConsent('bulk-confirm', 2);
  await layout('bulk', language);
  await submit(cancel);
  assert(await start.isVisible());

  await seed('reactivate');
  await page.locator('#archived-mappings > summary').click();
  await submit(button('reactivate'));
  assert.equal(await review.locator('header .mapping-state-label').innerText(), copy.archive);
  assert(await review.getByRole('heading', {name:copy.proposed}).isVisible());
  await assertConsent('reactivate-confirm', 1);
  await layout('reactivate', language);
  await submit(cancel);
  assert(await archive.isVisible());

  await seed('recovery');
  await page.locator('#connection-recovery > summary').click();
  await submit(button('resolve'));
  assert.equal(await form('choose').getByRole('radio').count(), 2);
  await layout('recovery-choice', language);
  await form('choose').locator('[value="tandoor"]').check();
  await submit(button('choose'));
  assert(await review.getByRole('heading', {name:copy.proposed}).isVisible());
  await assertConsent('apply', 1);
  await layout('recovery-proposal', language);
  await submit(cancel);
  assert(await page.locator('#connection-recovery').isVisible());

  await seed('recovery_blocked');
  await page.locator('#connection-recovery > summary').click();
  await submit(button('verify'));
  assert.equal(await review.locator('.mapping-state-blocked').innerText(), copy.blocked);
  assert(await review.locator('.notice.warning').isVisible());
  assert.equal(await form('verify-confirm').getByRole('checkbox').isEnabled(), false);
  assert.equal(await button('verify-confirm').isEnabled(), false);
  assert(await cancel.isEnabled());
  await layout('recovery-blocked', language);
  await submit(cancel);
  assert.equal(await review.count(), 0);
 }
}

(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROMIUM_PATH,args:['--no-sandbox']});
 try {
  const context=await browser.newContext({viewport:{width:390,height:844},hasTouch:true});
  await context.addCookies([{name:'sessionid',value:'browser-test-session',domain:'127.0.0.1',path:'/'}]);
  const page=await context.newPage();const origin='http://127.0.0.1:8765',home=origin+'/bring-sync/';
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await context.request.post(origin+'/__fresh_installation');await page.goto(home);
  assert.equal(await page.locator('.connection-card').count(),0);
  const before=await page.locator('html').getAttribute('lang');
  await page.locator('.language select').selectOption(before==='en'?'de':'en');await page.waitForLoadState('networkidle');
  assert.notEqual(await page.locator('html').getAttribute('lang'),before);
  await page.locator('form[action$="/setup/start"] button').click();await page.waitForLoadState('networkidle');
  const help=page.locator('details.field-help');
  await help.locator('summary').tap();assert(await help.getAttribute('open')!==null);
  await page.locator('#token').tap();assert.equal(await help.getAttribute('open'),null);
  await help.locator('summary').focus();await page.keyboard.press('Enter');assert(await help.getAttribute('open')!==null);
  await page.keyboard.press('Escape');assert.equal(await help.getAttribute('open'),null);assert(await help.locator('summary').evaluate(e=>e===document.activeElement));
  // Reusable dismissal must leave native provider help alone.
  await context.request.post(origin+'/__mapping_fixture?scenario=empty');await page.goto(home);
  assert(await page.locator('.connection-management button').isVisible());
  for(const [scenario,count] of [['empty',1],['multi',2],['multi&three=1',3]]) {
   await context.request.post(origin+'/__mapping_fixture?scenario='+scenario);await page.goto(home);
   if(count>1)assert.equal(await page.locator('.connection-card').count(),count);
   for(const language of ['en','de']) {
    if(await page.locator('.language select').inputValue()!==language)
     await Promise.all([page.waitForNavigation({waitUntil:'networkidle'}),page.locator('.language select').selectOption(language)]);
    const disclosures=page.locator('.connection-disclosure');
    assert.equal(await disclosures.count(),count>1?count:0);
    for(const card of await page.locator('.connection-card').all()) {
     if(count<2)continue;
     const details=card.locator('.connection-disclosure'),summary=details.locator(':scope > summary');
     assert.equal(await details.getAttribute('open'),null);
     for(const name of ['Tandoor','Bring!'])assert((await summary.innerText()).includes(name));
     assert(await summary.locator('.status').isVisible());
     assert.equal(await summary.locator('a,button,input').count(),0);
     assert.equal(await card.locator('.connection-details').isVisible(),false);
     await summary.focus();await page.keyboard.press('Enter');
     assert(await card.locator('.connection-details').isVisible());
     await page.keyboard.press('Space');assert.equal(await details.getAttribute('open'),null);
     await summary.tap();assert(await card.locator('.connection-details').isVisible());
     await summary.click();assert.equal(await details.getAttribute('open'),null);
    }
   }
   for(const width of [320,390,768,1440]) {
    await page.setViewportSize({width,height:1000});await page.evaluate(()=>scrollTo(0,0));
    const button=page.locator('.connection-management button');const box=await button.boundingBox();
    assert(box&&box.y+box.height<1000,'Add connection requires scrolling');
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Overflow');
    for(const summary of await page.locator('.connection-disclosure > summary').all())await summary.click();
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Expanded connection overflow');
    for(const summary of await page.locator('.connection-disclosure > summary').all())await summary.click();
   }
  }
  const overview=await context.request.get(origin+'/bring-sync/connections/',{maxRedirects:0});
  assert.equal(overview.status(),308);assert.equal(overview.headers().location,'/bring-sync/connections');
  const href=await page.locator('.connection-card a[href*="/connections/"]').first().getAttribute('href');
  const detail=await context.request.get(origin+href+'/',{maxRedirects:0});assert.equal(detail.status(),308);assert.equal(detail.headers().location,href);
  for(const path of ['/connections/',href.replace('/bring-sync','')+'/']) {
   const post=await context.request.post(origin+'/bring-sync'+path,{maxRedirects:0});assert.equal(post.status(),405);
  }
  await context.request.post(origin+'/__mapping_fixture');await page.goto(home);
  await page.locator('form[action$="/mapping/bulk-start"] button').click();await page.waitForLoadState('networkidle');
  const form=page.locator('form[action$="/mapping/bulk-confirm"]');assert.equal(await form.locator('input[type="checkbox"][required]').count(),2);
  assert.equal(await form.evaluate(f=>f.checkValidity()),false);
  await form.locator('input[name="confirm"]').check();await form.locator('input[name="uncertainty"]').check();
  for(const scheme of ['light','dark']) {
   await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width:390,height:844});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
   if(process.env.CAPTURE_SCREENSHOTS==='1')await page.screenshot({path:captureDirectory+'/bulk-'+scheme+'.png',fullPage:true});
  }
  await form.locator('button').click();await page.waitForLoadState('networkidle');
  assert.equal((await context.request.get(origin+'/__mapping_assert')).status(),200);
  assert.equal(await page.locator('footer .version').innerText(),expectedVersion);
  assert.equal(await page.locator('footer a[rel="noopener noreferrer"]').count(),3);assert.deepEqual(errors,[]);
  // Footer sentences, accessible GitHub destinations and layout in both languages/themes.
  const submit=async locator=>Promise.all([page.waitForNavigation({waitUntil:'networkidle'}),locator.click()]);
  const languageChoice=async language=>{
   if(await page.locator('.language select').inputValue()!==language)
    await Promise.all([page.waitForNavigation({waitUntil:'networkidle'}),page.locator('.language select').selectOption(language)]);
  };
  const footerText={en:['Visit the tandoor-bring-sync project','Built on Tandoor Recipes and the unofficial Bring! Python API.'],
   de:['Besuche das Projekt tandoor-bring-sync','Aufbauend auf Tandoor Recipes und der inoffiziellen Bring! Python API.']};
  const repositories=['MrHydesEvilBrother/tandoor-bring-sync','TandoorRecipes/recipes','miaucl/bring-api'];
  for(const language of ['en','de']) {
   await languageChoice(language);
   assert.deepEqual(await page.locator('.footer-credits p').allTextContents(),footerText[language]);
   assert.equal(await page.locator('footer .version').innerText(),expectedVersion);
   for(let i=0;i<repositories.length;i++) {
    const link=page.locator('.footer-credits a').nth(i);
    assert.equal(await link.getAttribute('href'),'https://github.com/'+repositories[i]);
    assert((await link.getAttribute('aria-label')).includes('GitHub'));
    assert.equal(await link.locator('svg[aria-hidden="true"]').count(),1);
   }
   for(const scheme of ['light','dark'])for(const width of [320,390,768,1440]) {
    await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Footer overflow');
    const footer=page.locator('footer');const box=await footer.boundingBox();
    assert(box.height<250,'Footer should stay compact');
    for(const link of await footer.locator('a').all()) {
     const bounds=await link.boundingBox();assert(bounds.x>=0&&bounds.x+bounds.width<=width,'Footer link overflow');
    }
    if(process.env.CAPTURE_FEATURE_SCREENSHOTS==='1'&&[390,1440].includes(width))
     await footer.screenshot({path:captureDirectory+'/footer-'+language+'-'+scheme+'-'+width+'.png'});
   }
  }
  // Native disclosure keeps manual entry available while reuse is the default.
  await context.request.post(origin+'/__mapping_fixture?scenario=empty');await page.goto(home);
  await languageChoice('en');
  await submit(page.locator('.connection-management button'));
  assert.equal(await page.locator('.credential-reuse select option').count(),1);
  assert.equal(await page.locator('#token').isVisible(),false);
  await page.locator('.credential-manual > summary').focus();await page.keyboard.press('Enter');
  assert(await page.locator('#token').isVisible());
  await page.locator('.credential-manual > summary').click();
  for(const language of ['en','de']) {
   await languageChoice(language);
   assert((await page.locator('.credential-reuse label').innerText()).includes(language==='de'?'Tandoor-API-Token':'Tandoor API token'));
   for(const scheme of ['light','dark'])for(const width of [320,390,768,1440]) {
    await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Reuse form overflow');
   }
  }
  const posted=[];page.on('request',request=>{if(request.method()==='POST'&&request.url().includes('/setup/'))posted.push(request.postData()||'');});
  await submit(page.locator('.credential-reuse button'));
  assert(await page.locator('#credential-source option').innerText().then(text=>text.includes('synthetic@example.invalid')));
  assert.equal(await page.locator('#password').isVisible(),false);
  assert((await page.locator('.credential-reuse label').innerText()).includes('Bring!'));
  await languageChoice('en');
  await submit(page.locator('.credential-reuse button'));
  assert(await page.locator('form[action$="/setup/lists"]').isVisible());
  assert.equal(posted.length,2);
  for(const body of posted) {
   assert(body.includes('credential_mode=reuse'));
   assert(!body.includes('synthetic-token')&&!body.includes('synthetic-password'));
  }
  for(const secret of ['synthetic-token','synthetic-password'])assert(!(await page.content()).includes(secret));
  await submit(page.locator('form[action$="/setup/cancel"] button'));
  assert.equal(await page.locator('form[action$="/setup/lists"]').count(),0);
  assert.equal(await page.locator('.connection-management button').count(),1);
  for(const language of ['en','de'])for(const step of ['tandoor','bring','lists','scope','preview']) {
   await context.request.post(origin+'/__mapping_fixture?scenario=archived');await page.goto(home);
   assert.equal((await context.request.post(origin+'/__b2_before')).status(),200);
   await languageChoice(language);
   await submit(page.locator('.connection-management button'));
   if(step!=='tandoor')await submit(page.locator('.credential-reuse button'));
   if(!['tandoor','bring'].includes(step))await submit(page.locator('.credential-reuse button'));
   if(['scope','preview'].includes(step)) {
    await page.locator('input[name="list_id"][value="9"]').check();
    await page.locator('#target-list').selectOption('weekend');
    await submit(page.locator('form[action$="/setup/lists"] button'));
   }
   if(step==='preview')await submit(page.locator('form[action$="/setup/scope"] button'));
   const nav=page.locator('.wizard-navigation');
   const back=nav.locator('a'),cancel=nav.locator('form[action$="/setup/cancel"]');
   const revision=await cancel.locator('input[name="revision"]').inputValue();
   assert.equal(await cancel.count(),1);assert(await cancel.locator('button').isVisible());
   assert.equal(await back.innerText(),language==='de'?'Zurück zu meinen Verbindungen':'Back to my connections');
   const help=nav.locator('#wizard-navigation-help');assert(await help.isVisible());
   assert((await help.innerText()).includes(language==='de'?'Beim Abbrechen wird er verworfen':'Cancel discards'));
   for(const scheme of ['light','dark'])for(const width of [320,390,768,1440]) {
    await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Wizard navigation overflow');
    for(const control of [back,cancel.locator('button')]) {
     assert.equal(await control.getAttribute('aria-describedby'),'wizard-navigation-help');
     const box=await control.boundingBox();assert(box.height>=44&&box.width>=44);
     assert(box.x>=0&&box.x+box.width<=width);
     const style=await control.evaluate(el=>{const s=getComputedStyle(el);return {border:s.borderTopStyle,width:parseFloat(s.borderTopWidth),color:s.borderTopColor,background:s.backgroundColor};});
     assert.equal(style.border,'solid');assert(style.width>=1);
     assert.notEqual(style.color,'rgba(0, 0, 0, 0)');assert.notEqual(style.background,'rgba(0, 0, 0, 0)');
    }
    assert.notEqual(await back.evaluate(el=>getComputedStyle(el).borderTopColor),await cancel.locator('button').evaluate(el=>getComputedStyle(el).borderTopColor));
    if(process.env.CAPTURE_NAVIGATION_SCREENSHOTS==='1'&&step==='tandoor'&&[390,1440].includes(width))
     await nav.screenshot({path:captureDirectory+'/navigation-'+language+'-'+scheme+'-'+width+'.png'});
   }
   await page.keyboard.press('Tab');
   for(const control of [back,cancel.locator('button')]) {
    await control.focus();assert(await control.evaluate(el=>el.matches(':focus-visible')));
    assert(await control.evaluate(el=>parseFloat(getComputedStyle(el).outlineWidth)>=2));
   }
   await back.focus();await Promise.all([page.waitForNavigation({waitUntil:'networkidle'}),page.keyboard.press('Enter')]);
   assert.equal(new URL(page.url()).pathname,'/bring-sync/connections');
   assert.equal((await context.request.get(origin+'/__b2_assert?count=1')).status(),200);
   await page.goto(home);
   // The same revision and active step prove that navigating back kept the draft.
   assert.equal(await page.locator('.wizard-navigation input[name="revision"]').inputValue(),revision);
   if(['tandoor','bring'].includes(step))assert(await page.locator('form.credential-reuse[action$="/setup/'+step+'"]').isVisible());
   else assert(await page.locator('form[action$="/setup/'+(step==='preview'?'activate':step)+'"]').isVisible());
   assert.equal(await cancel.locator('button').innerText(),language==='de'?'Einrichtung abbrechen':'Cancel setup');
   await cancel.locator('button').focus();
   await Promise.all([page.waitForNavigation({waitUntil:'networkidle'}),page.keyboard.press('Enter')]);
   assert.equal(new URL(page.url()).pathname,'/bring-sync/connections');
   assert.equal((await context.request.get(origin+'/__b2_assert?count=1')).status(),200);
   await page.goto(home);
   assert.equal(await page.locator('form[action$="/setup/cancel"]').count(),0);
   assert.equal(await page.locator('.connection-management button').count(),1);
   await page.goto(origin+'/bring-sync/connections');
   assert.equal(await page.locator('.connection-card').count(),1);
   assert.equal(await page.locator('.connection-disclosure').count(),0);
  }
  // Explicit risk consent is required once; management uses the existing source editor.
  for(const language of ['en','de']) {
   await context.request.post(origin+'/__mapping_fixture?scenario=empty');await page.goto(home);
   const originalID=(await page.locator('.connection-detail-link').getAttribute('href')).split('/').pop();
   await languageChoice(language);
   await submit(page.locator('.connection-management button'));
   await submit(page.locator('.credential-reuse button'));await submit(page.locator('.credential-reuse button'));
   await page.locator('input[name="list_id"][value="9"]').check();await page.locator('#target-list').selectOption('weekend');
   await submit(page.locator('form[action$="/setup/lists"] button'));
   assert.equal(await page.locator('input[name="auto_tandoor_delete"]').isChecked(),false);
   assert.equal(await page.locator('input[name="deletion_consent"]').isChecked(),false);
   for(const width of [320,390,768,1440]) {
    await page.setViewportSize({width,height:1000});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Deletion consent overflow');
   }
   await page.locator('input[name="auto_tandoor_delete"]').check();
   await submit(page.locator('form[action$="/setup/scope"] button'));
   assert(await page.locator('.notice.warning').isVisible());
   await page.locator('input[name="auto_tandoor_delete"]').check();await page.locator('input[name="deletion_consent"]').check();
   await submit(page.locator('form[action$="/setup/scope"] button'));
   await page.locator('input[name="confirm"]').check();await submit(page.locator('form[action$="/setup/activate"] button'));
   assert.equal((await context.request.post(origin+'/__b2_before?cid='+originalID)).status(),200);
   await submit(page.locator('form[action$="/setup/edit"] button'));
   assert(await page.locator('input[name="auto_tandoor_delete"]').isChecked());
   await page.locator('input[name="auto_tandoor_delete"]').uncheck();
   await submit(page.locator('form[action$="/setup/lists"] button'));
   await page.locator('input[name="confirm"]').check();await submit(page.locator('form[action$="/setup/activate"] button'));
   assert.equal((await context.request.get(origin+'/__b2_assert')).status(),200);
  }
  await checkMappingLayouts(page, async scenario => {
   assert.equal((await context.request.post(origin+'/__mapping_fixture?scenario='+scenario)).status(), 200);
   await page.goto(home);
  }, languageChoice, submit);
  assert.deepEqual(errors,[]);
  console.log('PASS: bilingual mapping, archive, bulk, recovery and reactivation layouts at 320/390/768/1440px in both themes, keyboard consent and cancellation, and blocked actions');
  await context.close();console.log('PASS: 0/1/2/3 connections, visible controls, touch/keyboard tooltip, automatic language, actual slash GET/POST, atomic bulk browser confirmation, localized responsive light/dark footer and owner credential reuse without secret submission; outlined bilingual wizard controls, focus, Back retention and Cancel cleanup with unchanged saved credentials/mappings/archives');
 } finally {await browser.close();}
})().catch(e=>{console.error(e);process.exit(1)});
