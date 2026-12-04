/* Required CI browser check against tests/browser_fixture.py; requires Playwright. */
const { chromium } = require('playwright');
const fs = require('fs');
const assert = require('assert/strict');

(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_PATH || undefined,
    args: ['--no-sandbox'] });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1080 }, locale: 'en-GB' });
    await context.addCookies([{ name: 'sessionid', value: 'browser-test-session', domain: '127.0.0.1', path: '/', httpOnly: true, sameSite: 'Lax' }]);
    const page = await context.newPage();
    const failures = [];
    const formPosts = [];
    let postRequests = 0;
    page.on('request', request => {
      if (request.method() === 'POST') {
        postRequests++;
        formPosts.push(request);
      }
    });
    page.on('pageerror', error => failures.push(error.message));
    page.on('response', response => { if (response.status() >= 400) failures.push(`${response.status()} ${response.url()}`); });
    const screenshot = async name => {
      await page.evaluate(() => document.fonts.ready);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Horizontal overflow');
      if (process.env.CAPTURE_SCREENSHOTS === '1') {
        fs.mkdirSync('work/screenshots', { recursive: true });
        await page.screenshot({ path: `work/screenshots/${name}.png`, fullPage: name === 'preview-de' });
      }
    };
    const setLanguage = async language => {
      if (await page.locator('.language select').inputValue() === language) return;
      await Promise.all([
        page.waitForEvent('framenavigated', {predicate: frame => frame === page.mainFrame()}),
        page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/language')),
        page.locator('.language select').selectOption(language)
      ]);
      await page.waitForLoadState('networkidle');
      assert.equal(await page.locator('.language button:visible').count(), 0);
    };
    const click = async name => {
      await Promise.all([page.waitForURL('**/bring-sync/'), page.getByRole('button', { name, exact: false }).click()]);
      await page.waitForLoadState('networkidle');
    };
    const checkMobileHelp = async () => {
      for (const width of [320, 390, 768, 1440]) {
        await page.setViewportSize({ width, height: 900 });
        await page.evaluate(() => scrollTo(0, 0));
        const help = page.locator('.header-tools > a[href="#help"]');
        assert(await help.isVisible(), `Help is hidden at ${width}px`);
        const helpBox = await help.boundingBox();
        const languageBox = await page.locator('.language select').boundingBox();
        assert(helpBox.x >= 0 && helpBox.x + helpBox.width <= width, 'Help overflows');
        assert(helpBox.x + helpBox.width <= languageBox.x || helpBox.y + helpBox.height <= languageBox.y ||
          languageBox.x + languageBox.width <= helpBox.x, 'Help overlaps language selection');
        await help.focus();
        await page.keyboard.press('Enter');
        await page.waitForURL(url => url.hash === '#help');
        assert.equal(new URL(page.url()).hash, '#help');
        const helpTop = await page.locator('#help').evaluate(el => el.getBoundingClientRect().top);
        assert(helpTop >= -1 && helpTop < 900, 'Help anchor does not reveal the help section');
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow at ${width}px`);
      }
      await page.evaluate(() => scrollTo(0, 0));
    };
    const origin = 'http://127.0.0.1:8765';
    const home = origin + '/bring-sync/';
    await context.request.post(origin + '/__fresh_installation');
    const welcome = await page.goto(home);
    assert.equal(welcome.headers()['referrer-policy'], 'same-origin');
    assert.equal(welcome.headers()['x-content-type-options'], 'nosniff');
    // Real form submissions: do not route/intercept requests or supply Origin.
    for (const language of ['de', 'en']) {
      const submitted = page.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/language'));
      await setLanguage(language);
      const response = await submitted;
      assert.equal(response.status(), 303);
      assert.equal(response.headers()['referrer-policy'], 'same-origin');
      assert.equal((await response.request().allHeaders()).origin, origin);
      assert.equal(await page.locator('html').getAttribute('lang'), language);
      await page.reload();
      assert.equal(await page.locator('html').getAttribute('lang'), language, 'Manual language lost on reload');
      assert.equal((await context.cookies()).find(c => c.name === 'bring_sync_language').value, language);
    }
    if (await page.locator('.disconnect').count()) {
      await page.getByText('Manage or disconnect this connection', { exact: true }).click();
      await page.getByLabel('Disconnect this connection and keep remote shopping-list items.').check();
      await click('Disconnect');
    }
    await checkMobileHelp();
    await page.setViewportSize({ width: 1440, height: 1080 });
    await screenshot('welcome-en');
    await click('Set up connection');
    assert(await page.getByLabel('Personal Tandoor API token', { exact: true }).isVisible(), 'Setup did not advance');
    assert(await page.getByRole('link', { name: 'Open Tandoor API settings' }).getAttribute('href') === 'http://127.0.0.1:8765/settings/api');
    assert(await page.getByText('Link not available in your version?', { exact: false }).isVisible());
    assert(await page.getByText('60 minutes', { exact: false }).first().isVisible());
    await page.getByLabel('Personal Tandoor API token', { exact: true }).fill('mock-token');
    await click('Verify Tandoor');
    for (const language of ['en', 'de']) {
      if (language === 'de') {
        await setLanguage('de');
      }
      assert.equal(await page.locator('html').getAttribute('lang'), language);
      await checkMobileHelp();
      const email = page.locator('#email');
      const password = page.locator('#password');
      const loginHint = page.getByRole('complementary', { name: /Google, Apple/ });
      for (const theme of ['light', 'dark']) {
        await page.emulateMedia({ colorScheme: theme });
        for (const width of [320, 390, 768, 1440]) {
          await page.setViewportSize({ width, height: 900 });
          const hintBox = await loginHint.boundingBox();
          const emailBox = await email.boundingBox();
          const passwordBox = await password.boundingBox();
          assert(hintBox && emailBox && passwordBox && hintBox.y + hintBox.height <= emailBox.y &&
            hintBox.y + hintBox.height <= passwordBox.y, `Bring! hint must precede both fields in ${language}/${theme}`);
          assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
            `Bring! login overflows at ${width}px in ${language}/${theme}`);
        }
      }
      await page.emulateMedia({ colorScheme: 'light' });
      await email.fill('draft@example.invalid');
      await password.fill('typed-bring-password');
      const revision = await page.locator('input[name="revision"]').first().inputValue();
      const session = (await context.cookies()).find(cookie => cookie.name === 'sessionid').value;
      const postsBeforeGuides = postRequests;
      const labels = language === 'de' ? ['Ich nutze Google', 'Ich nutze Apple', 'Ich nutze Facebook'] :
        ['I use Google', 'I use Apple', 'I use Facebook'];
      for (const label of labels) {
        const guide = page.locator('.social-guide').filter({ has: page.getByText(label, { exact: true }) });
        assert(await guide.locator('summary').isVisible(), `${label} guide choice is hidden`);
        await guide.locator('summary').focus();
        await page.keyboard.press('Enter');
        assert.notEqual(await guide.getAttribute('open'), null, 'Keyboard did not open provider guide');
        assert.equal(await loginHint.locator('details[open]').count(), 1);
        assert((await guide.innerText()).includes(language === 'de' ? 'Bring!-Passwort' : 'Bring! password'));
        const support = guide.getByRole('link', { name: language === 'de' ? 'Offizielle Bring!-Hilfe' : 'Official Bring! help' });
        assert((await support.getAttribute('href')).startsWith('https://www.getbring.com/'));
        if (label.includes('Apple')) {
          assert((await guide.innerText()).includes(language === 'de' ? 'Relay-Adresse' : 'private-relay'));
        }
        await guide.getByRole('link', { name: language === 'de' ? 'Zurück zu E-Mail und Passwort' : 'Back to email and password' }).click();
        assert.equal(new URL(page.url()).hash, '#email-login');
        assert.equal(await email.inputValue(), 'draft@example.invalid');
        assert.equal(await password.inputValue(), 'typed-bring-password');
        assert.equal(await page.locator('input[name="revision"]').first().inputValue(), revision);
        assert.equal((await context.cookies()).find(cookie => cookie.name === 'sessionid').value, session);
        assert.equal(postRequests, postsBeforeGuides, 'Opening help submitted credentials');
      }
      await email.fill('');
      await password.fill('');
      await page.locator('.social-guide[open] > summary').click();
      await page.setViewportSize({ width: language === 'de' ? 390 : 1440, height: language === 'de' ? 844 : 1080 });
      await page.locator('.social').evaluate(el => el.scrollIntoView({ block: 'start' }));
      await screenshot(language === 'de' ? 'bring-de-mobile' : 'provider-guides-en');
    }
    await page.getByLabel('Bring!-E-Mail', { exact: true }).fill('demo@example.invalid');
    await page.getByLabel('Bring!-Passwort', { exact: true }).fill('mock-password');
    await click('Verbinden & Listen laden');
    const householdHints = {
      en: 'You may see lists for other households here. Choose your household’s list.',
      de: 'Hier können auch Listen anderer Haushalte erscheinen. Wähle die Liste deines Haushalts.'
    };
    for (const language of ['en', 'de']) {
      await setLanguage(language);
      const sources = page.getByRole('group', { name: language === 'de' ? 'Tandoor-Quellen' : 'Tandoor sources' });
      const hint = sources.locator('#source-household-hint');
      assert.equal(await sources.getAttribute('aria-describedby'), 'source-household-hint');
      assert.equal(await hint.innerText(), householdHints[language]);
      for (const colorScheme of ['light', 'dark']) {
        await page.emulateMedia({ colorScheme });
        await page.setViewportSize({ width: 320, height: 900 });
        assert(await hint.isVisible());
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Source hint overflows');
      }
    }
    await page.emulateMedia({ colorScheme: null });
    await page.getByRole('checkbox', { name: 'Weekly meal plan', exact: true }).check();
    await page.getByLabel('Bring!-Einkaufsliste', { exact: true }).selectOption('weekly');
    await click('Weiter');
    await click('Vorschau des ersten Abgleichs');
    await page.setViewportSize({ width: 1440, height: 1080 });
    await screenshot('preview-de');
    const html = await page.content();
    assert(!html.includes('mock-token') && !html.includes('mock-password') && !html.includes('demo@example.invalid'), 'Credentials leaked into output');
    await page.getByLabel('Ich habe Listen, Umfang und Vorschau geprüft', { exact: false }).check();
    const reconcile = page.locator('input[name="reconcile"]');
    assert.equal(await reconcile.count(), 1);
    assert.equal(await reconcile.isChecked(), false, 'Overwrite approval must default to off');
    assert((await page.content()).includes('&lt;Older oat milk&gt;'), 'Difference was not escaped');
    const beforeUnapproved = postRequests;
    await page.getByRole('button', {name: 'Synchronisierung aktivieren'}).click();
    assert.equal(postRequests, beforeUnapproved, 'Unapproved reconciliation submitted');
    await reconcile.check();
    await click('Synchronisierung aktivieren');
    assert((await page.locator('.dashboard-header .status').innerText()).includes('Erster Abgleich steht aus'));
    await setLanguage('en');
    await page.emulateMedia({ colorScheme: 'dark' });
    assert.equal(await page.locator('.list-pair').innerText().then(text => text.includes('↔')), false);
    const syncDetails = page.locator('.dashboard-help');
    assert.equal(await syncDetails.getAttribute('open'),null);
    await syncDetails.locator(':scope > summary').click();
    assert(await page.locator('.sync-directions').innerText().then(text => text.includes('Tandoor → Bring!') && text.includes('Tandoor ↔ Bring!')));
    await syncDetails.locator(':scope > summary').click();
    await screenshot('dashboard-en-dark');
    assert(await page.getByText('Family groceries', { exact: true }).isVisible());
    await page.setViewportSize({ width: 390, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Mobile dashboard overflow');
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Overflow at ${width}px`);
    }
    await page.keyboard.press('Tab');
    assert(await page.evaluate(() => document.activeElement !== document.body), 'Keyboard focus is unavailable');
    // Create a new unassigned-only connection, then edit it without credentials.
    await click('Review disconnect');
    await page.getByLabel('Disconnect this connection and keep remote shopping-list items.', { exact: true }).check();
    await click('Disconnect');
    // New activation reserves even unmapped selected entries. Keep that retired
    // history intact and use a distinct disposable installation for this case.
    assert.equal((await context.request.post(origin+'/__fresh_installation')).status(),200);
    await page.goto(home);
    await click('Set up connection');
    await page.getByLabel('Personal Tandoor API token', { exact: true }).fill('mock-token');
    await click('Verify Tandoor');
    await page.getByLabel('Bring! email', { exact: true }).fill('demo@example.invalid');
    await page.getByLabel('Bring! password', { exact: true }).fill('mock-password');
    await click('Connect & find lists');
    await page.getByRole('checkbox', { name: 'Without list assignment', exact: true }).check();
    await page.getByLabel('Bring! shopping list', { exact: true }).selectOption('weekly');
    await click('Continue');
    await click('Show first-sync preview');
    await page.locator('input[name="confirm"]').check();
    await click('Activate synchronization');
    assert(await page.locator('.list-pair').innerText().then(text => text.includes('Without list assignment')));
    assert.equal(await page.locator('form[action$="/disconnect"]').count(), 0);
    await click('Edit Tandoor sources');
    assert.equal(await page.locator('input[name="password"],input[name="token"],input[name="email"]').count(), 0);
    assert(await page.locator('#target-list').isDisabled());
    await page.getByRole('checkbox', { name: 'Weekly meal plan', exact: true }).check();
    await page.getByRole('checkbox', { name: 'Weekend baking', exact: true }).check();
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `Source selection overflow at ${width}px`);
    }
    await click('Continue');
    assert(await page.getByText('Sources to add', { exact: true }).isVisible());
    assert(await page.getByText('Sources to remove', { exact: true }).isVisible());
    await page.locator('input[name="confirm"]').check();
    await click('Save sources');
    const sourceSummary = await page.locator('.list-pair').innerText();
    for (const name of ['Weekly meal plan', 'Weekend baking', 'Without list assignment']) assert(sourceSummary.includes(name));
    assert(await page.getByText('The selected sources are awaiting their first processing run.', { exact: false }).isVisible());
    // B2: complete the actual second wizard, manage only it, then retain A.
    assert.equal((await context.request.post(origin+'/__b2_before')).status(),200);
    await click('Add another connection');
    await page.locator('.credential-manual > summary').click();
    await page.getByLabel('Personal Tandoor API token',{exact:true}).fill('synthetic-second-token');
    await click('Verify Tandoor');
    await page.locator('.credential-manual > summary').click();
    await page.getByLabel('Bring! email',{exact:true}).fill('second@example.invalid');
    await page.getByLabel('Bring! password',{exact:true}).fill('synthetic-second-password');
    await click('Connect & find lists');
    await page.getByRole('checkbox',{name:'Independent errands',exact:true}).check();
    await page.getByLabel('Bring! shopping list',{exact:true}).selectOption('weekend');
    await click('Continue'); await click('Show first-sync preview');
    await page.locator('input[name="confirm"]').check();
    await Promise.all([page.waitForURL('**/connections/*'),page.getByRole('button',{name:'Activate synchronization',exact:false}).click()]);
    await page.waitForLoadState('networkidle');
    assert.equal((await context.request.get(origin+'/__b2_assert')).status(),200);
    const secondPath = new URL(page.url()).pathname;
    assert(await page.locator('form[action$="/setup/edit"]').isVisible());
    assert((await page.locator('.list-pair').innerText()).includes('Independent errands'));
    await page.getByRole('link',{name:'Back to my connections',exact:true}).click();
    assert.equal(await page.locator('.connection-card').count(),2);
    for (const width of [320,390,768,1440]) {
      await page.setViewportSize({width,height:1000});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'B2 overview overflow');
    }
    await page.locator('.connection-card').filter({has:page.locator('a[href="'+secondPath+'"]')}).locator('.connection-disclosure > summary').click();
    await page.locator('a[href="'+secondPath+'"]').click();
    await page.locator('form[action$="/disconnect/start"] button').click(); await page.waitForLoadState('networkidle');
    await page.locator('input[name="confirm"]').check();
    await page.locator('form[action$="/disconnect/confirm"] button').click(); await page.waitForLoadState('networkidle');
    assert.equal((await context.request.get(origin+'/__b2_assert?count=1')).status(),200);
    await click('Review disconnect');
    assert(await page.getByRole('heading', {name: 'Disconnect this connection?', exact: true}).isVisible());
    assert.equal(await page.locator('input[name="connection_id"],input[name="password"],input[name="token"]').count(), 0);
    await page.getByLabel('Disconnect this connection and keep remote shopping-list items.', {exact: true}).check();
    await click('Disconnect');
    assert(await page.getByRole('button', {name: 'Set up connection', exact: true}).isVisible());
    // Disposable stale mappings: actual bilingual navigation and confirmation.
    assert.equal((await context.request.post(origin + '/__mapping_fixture')).status(), 200);
    for (const language of ['de', 'en']) {
      await page.goto(home);
      await setLanguage(language);

      await page.waitForLoadState('networkidle');
      assert.equal(await page.locator('form[action$="/profile/names"]').count(), 0);
      assert.equal(await page.locator('input[name="entry_id"],input[name="connection_id"]').count(), 0);
      const reviewButton = page.locator('form[action$="/mapping/start"] button').first();
      assert.equal(await reviewButton.locator('span').first().innerText(), language === 'de' ? 'Prüfen' : 'Review');
      assert((await reviewButton.evaluate(el => el.textContent)).includes('Synthetic missing'));
      await reviewButton.focus();
      await page.keyboard.press('Enter');
      const confirmForm = page.locator('form[action$="/mapping/confirm"]');
      await confirmForm.waitFor({state: 'visible'});
      assert(await confirmForm.isVisible());
      const mappingRevision = await confirmForm.locator('input[name="revision"]').inputValue();
      const mappingCsrf = await confirmForm.locator('input[name="csrf"]').inputValue();
      // Rejected browser-generated mapping confirmations must preserve the draft.
      const attackPage = await context.newPage();
      for (const attack of ['csrf', 'origin']) {
        await attackPage.goto(home);
        const attackForm = attackPage.locator('form[action$="/mapping/confirm"]');
        await attackForm.locator('input[type="checkbox"]').evaluateAll(inputs => inputs.forEach(input => { input.checked = true; }));
        if (attack === 'csrf') {
          await attackForm.locator('input[name="csrf"]').evaluate(input => { input.value = 'wrong'; });
        } else {
          await attackPage.evaluate(() => {
            const meta = document.createElement('meta'); meta.name = 'referrer'; meta.content = 'no-referrer'; document.head.append(meta);
          });
        }
        const deniedPost = attackPage.waitForResponse(r => r.request().method() === 'POST' && r.url().endsWith('/mapping/confirm'));
        await attackForm.locator('button').click();
        assert.equal((await deniedPost).status(), 403);
        await attackPage.waitForLoadState('networkidle');
      }
      await attackPage.close();
      assert.equal(await confirmForm.locator('input[type="checkbox"]:checked').count(), 0);
      assert.equal(await confirmForm.locator('input[type="checkbox"][required]').count(), 2);
      assert((await page.locator('.card').innerText()).includes('404'));
      for (const width of [320, 390, 768, 1440]) {
        await page.setViewportSize({ width, height: 900 });
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
          `Mapping review overflows at ${width}px in ${language}`);
        assert(await page.locator('.page-heading h1').evaluate(heading => heading.scrollWidth <= heading.clientWidth),
          `Mapping review heading overflows at ${width}px in ${language}`);
      }
      await confirmForm.locator('input[name="uncertainty"]').check();
      await confirmForm.locator('input[name="confirm"]').check();
      assert.equal(await confirmForm.locator('button').innerText(), language === 'de' ? 'Zuordnung abschließen' : 'Resolve mapping');
      await confirmForm.locator('button').click();
      await page.waitForLoadState('networkidle');
      const replay = await context.request.post(home + 'profile/mapping/confirm', {
        headers: {Origin: origin}, form: {csrf: mappingCsrf, revision: mappingRevision, confirm: 'yes', uncertainty: 'yes'}, maxRedirects: 0
      });
      assert.equal(replay.status(), 409, 'Replayed mapping confirmation was accepted');
      assert.equal(await page.locator('form[action$="/mapping/start"]').count(), language === 'de' ? 1 : 0);
      await page.getByText((language === 'de' ? 'Archivierte Zuordnungen' : 'Archived mappings') +
        (language === 'de' ? ' (1)' : ' (2)'), {exact:true}).click();
      assert(await page.getByText('Synthetic missing 1',{exact:true}).isVisible());
    }
    assert.equal((await context.request.get(origin + '/__mapping_assert')).status(), 200);
    for (const language of ['de', 'en']) {
      await setLanguage(language);
      assert.equal((await context.request.post(origin + '/__mapping_fixture?scenario=reactivate')).status(), 200);
      await page.goto(home);
      await page.locator('#archived-mappings > summary').click();
      const label = language === 'de' ? 'Abgleich fortsetzen' : 'Resume sync';
      const start = page.locator('form[action$="/mapping/reactivate"] button');
      assert((await start.innerText()).includes(label));
      await start.click();
      await page.waitForLoadState('networkidle');
      assert.equal(await page.getByRole('heading', {name: label, exact: true}).count(), 1);
      const form = page.locator('form[action$="/mapping/reactivate-confirm"]');
      await form.locator('input[name="confirm"]').check();
      await form.locator('button').click();
      await page.waitForLoadState('networkidle');
      assert.equal(await page.locator('#archived-mappings').count(), 0);
    }
    // Dashboard-only scenarios use the same disposable fixture endpoint.
    for (const language of ['de','en']) {
      await setLanguage(language);

      await page.waitForLoadState('networkidle');
      for (const [scenario, active, archived, state] of [
        ['empty',0,0,'success'], ['single',1,0,'conflict'], ['mixed',3,4,'conflict'], ['long',3,4,'conflict'],
        ['archived',0,4,'success'], ['visible',0,4,'success'], ['failure',0,4,'failed'], ['pending',0,0,'waiting'], ['uncertain',0,0,'partial'], ['quarantine',0,0,'partial'], ['ownership',0,0,'conflict']
      ]) {
        assert.equal((await context.request.post(origin + '/__mapping_fixture?scenario=' + scenario)).status(),200);
        await page.goto(home);
        const labels = language === 'de' ? {success:'Abgleich erfolgreich', conflict:'Bitte prüfe die betroffenen Artikel',
          partial:'Teilweise synchronisiert · Artikel in Quarantäne', failed:'Fehler beim Abgleich', waiting:'Erster Abgleich steht aus'} :
          {success:'Synchronization successful', conflict:'Your attention is needed', partial:'Partially synchronized — items quarantined', failed:'Synchronization paused by an error', waiting:'Waiting for first sync'};
        assert((await page.locator('.dashboard-header .status').innerText()).includes(labels[state]), scenario);
        if (scenario === 'uncertain') assert((await page.locator('body').innerText()).includes(
          language === 'de' ? 'ohne automatische Wiederholung' : 'without automatic retries'));
        if (scenario === 'ownership') assert((await page.locator('body').innerText()).includes(
          language === 'de' ? 'geschützten Zuordnungen' : 'retained ownership'));
        assert.equal(await page.locator('.mapping-row').count(),active);
        assert.equal(await page.locator('.mapping-warnings').count(),active ? 1 : 0);
        if (active) {
          assert((await page.locator('#mapping-review-heading').innerText()).startsWith(String(active)));
          const first = page.locator('.mapping-review-button').first();
          // Tab into the row action: focus must remain visible, with a unique name.
          await first.focus(); await page.keyboard.press('Tab'); await page.keyboard.press('Shift+Tab');
          assert(await first.evaluate(el => document.activeElement === el && el.matches(':focus-visible')));
          assert(await first.evaluate(el => getComputedStyle(el).outlineStyle !== 'none' && parseFloat(getComputedStyle(el).outlineWidth) >= 2));
        }
        assert.equal(await page.locator('.mapping-archive-panel').count(),archived ? 1 : 0);
        if (archived) {
          const archive = page.locator('.mapping-archive-panel');
          assert.equal(await archive.getAttribute('open'),null,'Archive must start collapsed');
          assert((await archive.locator(':scope > summary').innerText()).endsWith('(' + archived + ')'));
          await archive.locator(':scope > summary').focus();
          await page.keyboard.press('Enter');
          assert.equal(await page.locator('.mapping-archive-row:visible').count(),archived);
          assert((await archive.innerText()).includes(language === 'de' ? 'Archiviert' : 'Archived'));
          assert.equal(await page.locator('.mapping-archive-notice').count(),scenario === 'visible' ? 1 : 0);
          assert.equal(await archive.evaluate(el => getComputedStyle(el).backgroundColor),
            await page.locator('body').evaluate(el => getComputedStyle(el).backgroundColor), 'Archive must retain a neutral background');
        }
        assert((await page.locator('.connection-details').innerText()).includes(language === 'de' ? 'ausgewählten Tandoor-Quellen' : 'selected Tandoor sources'));
        if (['mixed','long'].includes(scenario)) {
          for (const theme of ['light','dark']) {
            await page.emulateMedia({colorScheme:theme});
            for (const width of [320,390,768,1440]) {
              await page.setViewportSize({width,height:1000});
              assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Dashboard overflow');
              if (process.env.DASHBOARD_SCREENSHOTS_DIR && [390,1440].includes(width)) {
                fs.mkdirSync(process.env.DASHBOARD_SCREENSHOTS_DIR,{recursive:true});
                await page.screenshot({path: `${process.env.DASHBOARD_SCREENSHOTS_DIR}/${scenario}-${language}-${theme}-${width}.png`,fullPage:true});
              }
              for (const row of await page.locator('.mapping-row').all()) {
                const box = await row.boundingBox();
                const button = await row.locator('button').boundingBox();
                assert(button.height >= 44, 'Review target must remain usable');
                assert(button.x >= box.x && button.x + button.width <= box.x + box.width + 1, 'Review action overflows row');
                if (width === 1440) {
                  const name = await row.locator('strong').boundingBox();
                  const reason = await row.locator(':scope > span').boundingBox();
                  assert(Math.abs((name.y + name.height/2) - (reason.y + reason.height/2)) < 2,'Desktop row must align on one line');
                  if (scenario === 'mixed') assert(box.height <= 54,'Desktop warning row must remain compact');
                }
              }
            }
          }
          await page.emulateMedia({colorScheme:'light'});
        }
      }
    }
    // Guidance reads existing state/journal and links only to existing controls.
    for (const language of ['en','de']) {
      for (const [scenario,kind] of [
        ['guide_changes','changes'],['guide_text','text'],['single','mapping'],['failure','failure'],
        ['guide_initial','initial'],['guide_approved','approval_waiting'],['guide_expired','approval_blocked'],
        ['guide_invalidated','approval_blocked'],['guide_attempted','approval_blocked'],
        ['guide_inactive','inactive'],['guide_overlap','ownership'],['guide_other','other'],['quarantine','uncertain']
      ]) {
        assert.equal((await context.request.post(origin+'/__mapping_fixture?scenario='+scenario)).status(),200);
        await page.goto(home);await setLanguage(language);
        assert.equal((await context.request.post(origin+'/__b2_before')).status(),200);
        const guide=page.locator('.conflict-guidance');
        assert.equal(await guide.locator(':scope > summary').innerText(),language==='de'?'Sichere nächste Schritte':'Safe next steps');
        assert.equal(await guide.getAttribute('open'),null);
        await guide.locator(':scope > summary').focus();await page.keyboard.press('Enter');
        assert(await guide.locator('[data-guidance="'+kind+'"]').isVisible());
        assert.equal(await guide.locator('form,button,input').count(),0,'Guidance must not add a writer');
        assert(!(await guide.innerText()).includes('Synthetic private exception token'));
        assert.equal(await guide.locator('a[href="#connection-source-edit"]').count(),
          ['initial','inactive','ownership','other','mapping'].includes(kind)?1:0);
        for (const link of await guide.locator('a').all()) {
          const href=await link.getAttribute('href');
          assert(href.startsWith('#')||href==='/bring-sync/connections','Unexpected guidance action');
          if(href.startsWith('#'))assert.equal(await page.locator(href).count(),1,'Missing guidance destination');
        }
        for (const scheme of ['light','dark'])for (const width of [320,390,768,1440]) {
          await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width,height:1000});
          assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Conflict guidance overflow');
          for(const link of await guide.locator('a').all())assert((await link.boundingBox()).height>=44,'Guidance touch target');
        }
        await guide.locator('a[href="#connection-activity"]').click();
        assert(new URL(page.url()).hash==='#connection-activity');
        await page.locator('.activity-history > summary').click();
        assert.equal(await page.locator('.activity-history').getAttribute('open'),'');
        if(kind==='mapping') {
          await guide.locator('a[href="#mapping-review-heading"]').click();
          await page.locator('form[action$="/mapping/start"] button').first().click();await page.waitForLoadState('networkidle');
          assert.equal(await page.locator('form[action$="/mapping/confirm"]').count(),1);
          await page.locator('form[action$="/mapping/cancel"] button').click();await page.waitForLoadState('networkidle');
        }
        if(kind==='initial') {
          await page.locator('form[action$="/setup/edit"] button').click();await page.waitForLoadState('networkidle');
          assert.equal(await page.locator('#target-list:disabled').count(),1);
          await page.locator('form[action$="/setup/cancel"] button.quiet').click();await page.waitForLoadState('networkidle');
        }
        assert.equal((await context.request.get(origin+'/__b2_assert?count=1')).status(),200);
      }
      for(const scenario of ['empty','archived','pending','activity']) {
        await context.request.post(origin+'/__mapping_fixture?scenario='+scenario);await page.goto(home);
        assert.equal(await page.locator('.conflict-guidance').count(),0,'Healthy or historical state gained a conflict');
      }
    }
    // Real owner-confirmed resolution, renewal and read-only recovery forms.
    for (const language of ['en','de']) {
      for (const choice of ['tandoor','bring']) {
        await context.request.post(origin+'/__mapping_fixture?scenario=recovery');
        await page.goto(home);await setLanguage(language);
        const controls=page.locator('#connection-recovery');
        assert.equal(await controls.getAttribute('open'),null);
        await controls.locator('summary').focus();await page.keyboard.press('Enter');
        assert(await controls.locator('form[action$="/resolve"] button').isVisible());
        for (const theme of ['light','dark'])for (const width of [320,390,768,1440]) {
          await page.emulateMedia({colorScheme:theme});await page.setViewportSize({width,height:1000});
          assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Recovery actions overflow');
        }
        await controls.locator('form[action$="/resolve"] button').click();await page.waitForLoadState('networkidle');
        assert((await page.locator('body').innerText()).includes(language==='en'?'Last known Tandoor state':'Letzter bekannter Stand in Tandoor'));
        const radio=page.locator('input[name="choice"][value="'+choice+'"]');
        assert(!(await radio.isChecked()));await radio.focus();await page.keyboard.press('Space');
        await page.locator('form[action$="/choose"] button').click();await page.waitForLoadState('networkidle');
        const confirm=page.locator('form[action$="/apply"]');
        assert(!(await confirm.locator('[name="confirm"]').isChecked()));
        assert((await page.locator('body').innerText()).includes(language==='en'?'Proposed states after this action':'Vorgeschlagene Zustände nach dieser Aktion'));
        assert((await page.locator('body').innerText()).includes('Oat milk'));
        assert((await page.locator('body').innerText()).includes('Changed Bring article'));
        for (const theme of ['light','dark'])for (const width of [320,390,768,1440]) {
          await page.emulateMedia({colorScheme:theme});await page.setViewportSize({width,height:1000});
          assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Resolution preview overflow');
          const box=await confirm.locator('button').boundingBox();assert(box.height>=44,'Resolution touch target');
        }
        await confirm.locator('[name="confirm"]').focus();await page.keyboard.press('Space');
        await confirm.locator('button').focus();
        const [applied]=await Promise.all([page.waitForResponse(r=>r.request().method()==='POST'&&r.url().endsWith('/mapping/apply')),
          page.waitForEvent('framenavigated',{predicate:frame=>frame===page.mainFrame()}),page.keyboard.press('Enter')]);
        assert.equal(applied.status(),303);await page.waitForLoadState('networkidle');
        assert.equal(await page.locator('form[action$="/apply"]').count(),0);
        const state=await (await context.request.get(origin+'/__recovery_assert')).json();
        assert.equal(state.operation,'completed');assert.equal(state.bring_writes,choice==='tandoor'?1:0);
        assert.equal(state.tandoor_writes,choice==='bring'?1:0);assert.equal(state.text_warning,choice==='bring');
      }
      for (const [scenario,action,allowed] of [
        ['recovery_verify','verify',true],['recovery_blocked','verify',false],['recovery_renew','renew',true]
      ]) {
        await context.request.post(origin+'/__mapping_fixture?scenario='+scenario);
        await page.goto(home);await setLanguage(language);
        await page.locator('#connection-recovery > summary').click();
        await page.locator('form[action$="/mapping/'+action+'"] button').click();await page.waitForLoadState('networkidle');
        const form=page.locator('form[action$="/mapping/'+action+'-confirm"]');
        assert.equal(await form.locator('button').isEnabled(),allowed);
        if(allowed){
          await form.locator('[name="confirm"]').check();await form.locator('button').click();await page.waitForLoadState('networkidle');
        }
        const state=await (await context.request.get(origin+'/__recovery_assert')).json();
        assert.equal(state.bring_writes,0);assert.equal(state.tandoor_writes,0);
        if(action==='renew')assert(state.renewed);else assert.equal(state.operation,allowed?'completed':'uncertain');
      }
    }
    // Owner history retains a removed article without rendering it as HTML.
    for (const language of ['en','de']) {
      assert.equal((await context.request.post(origin+'/__mapping_fixture?scenario=activity')).status(),200);
      await page.goto(home);await setLanguage(language);
      const history=page.locator('.activity-history');
      assert.equal(await history.getAttribute('open'),null);
      await history.locator(':scope > summary').focus();await page.keyboard.press('Enter');
      assert.equal(await history.locator('li:visible').count(),3);
      assert.equal(await history.locator('form,button,script,b').count(),0);
      assert((await history.innerText()).includes('<b>Private synthetic article</b>'));
      assert((await history.innerText()).includes(language==='de'?'Entfernen geprüft und gespeichert':'Removal verified and saved'));
      assert((await history.innerText()).includes('600'));
      for (const scheme of ['light','dark'])for (const width of [320,390,768,1440]) {
        await page.emulateMedia({colorScheme:scheme});await page.setViewportSize({width,height:1000});
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Activity history overflow');
      }
      await history.locator('ol').focus();assert(await history.locator('ol').evaluate(el=>el.matches(':focus-visible')));
      await history.locator(':scope > summary').click();assert.equal(await history.getAttribute('open'),null);
    }
    // Actual retained-history retirement, including browser-required new acknowledgement.
    for (const language of ['en','de']) {
      assert.equal((await context.request.post(origin + '/__mapping_fixture?scenario=quarantine')).status(),200);
      await page.goto(home);
      await setLanguage(language);
       await page.waitForLoadState('networkidle');
      const warning = page.locator('.notice[role="alert"]').filter({hasText: language === 'de' ? '1 ungeklärte' : '1 unresolved'});
      assert(await warning.isVisible(), 'Durable uncertainty must be prominent before opening any details');
      await page.locator('form[action$="/disconnect/start"] button').click(); await page.waitForLoadState('networkidle');
      const form = page.locator('form[action$="/disconnect/confirm"]');
      assert.equal(await form.locator('input[type="checkbox"][required]').count(),2);
      await form.locator('input[name="confirm"]').check();
      assert.equal(await form.evaluate(el => el.checkValidity()),false,'Unreviewed retirement accepted');
      await form.locator('input[name="retain_uncertain"]').check();
      assert(await form.evaluate(el => el.checkValidity()));
      for (const width of [320,390,768,1440]) {
        await page.setViewportSize({width,height:1000});
        assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),'Retirement review overflow');
      }
      await form.locator('button').click(); await page.waitForLoadState('networkidle');
      assert.equal((await context.request.get(origin + '/__retirement_assert')).status(),200);
    }
    // Restored, unreviewed multi-record history stays paused; selected controls remain owner-bound.
    for (const language of ['en','de']) {
      const seeded=await context.request.post(origin+'/__mapping_fixture?scenario=multi');
      assert.equal(seeded.status(),200);const ids=await seeded.json();
      await page.goto(home);
      await setLanguage(language);
      await page.waitForLoadState('networkidle');
      assert(await page.getByRole('heading',{name:language==='de'?'Meine Verbindungen':'My connections',exact:true}).isVisible());
      assert.equal(await page.locator('.connection-card').count(),2);
      for (const card of await page.locator('.connection-card').all()) {
        assert.equal(await card.locator('.status').innerText(),language==='de'?'Abgleich pausiert':'Synchronization paused');
      }
      for (const summary of await page.locator('.connection-disclosure > summary').all()) await summary.click();
      const collectionText=await page.locator('.connection-collection').innerText();
      for (const label of ['Family groceries','Weekend shopping','Shared weekly','1970-01-01 00:20 UTC','1970-01-01 00:39 UTC']) assert(collectionText.includes(label));
      assert(!collectionText.includes('PRIVATE OTHER OWNER'));
      assert(!collectionText.includes(language==='de'?'Abgleich erfolgreich':'Synchronization successful'));
      assert.equal(await page.locator('form:not(.language)').count(),1);
      assert(await page.locator('.connection-management button').isEnabled());
      for (const width of [320,390,768,1440]) {
        await page.setViewportSize({width,height:1000});
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Connection collection overflow');
      }
      if (process.env.DASHBOARD_SCREENSHOTS_DIR) await page.screenshot({path:`${process.env.DASHBOARD_SCREENSHOTS_DIR}/collection-${language}.png`,fullPage:true});
      const detailLink=page.locator(`a[href$="/connections/${ids.first}"]`);
      await detailLink.focus();await page.keyboard.press('Tab');await page.keyboard.press('Shift+Tab');
      assert(await detailLink.evaluate(el=>el===document.activeElement&&el.matches(':focus-visible')));
      await page.keyboard.press('Enter');await page.waitForURL(home+'connections/'+ids.first);
      assert.equal(await page.locator('.dashboard-card').count(),1);
      assert(await page.locator('form[action$="/setup/edit"]').isVisible());
      assert.equal(await page.locator('.mapping-review-button').count(),1);
      assert((await page.locator('.dashboard-card').innerText()).includes('Family groceries'));
      assert(!(await page.locator('.dashboard-card').innerText()).includes('Weekend shopping'));
      assert.equal(await page.locator('.mapping-archive-panel').getAttribute('open'),null);
      await page.locator('.mapping-archive-panel > summary').click();
      assert.equal(await page.locator('.mapping-archive-row:visible').count(),1);
      for (const width of [320,390,768,1440]) {
        await page.setViewportSize({width,height:1000});
        assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Connection detail overflow');
      }
      for (const cid of [ids.foreign,'malformed','00000000-0000-4000-8000-000000000000']) {
        const denied=await context.request.get(home+'connections/'+cid);assert.equal(denied.status(),404);
        assert(!(await denied.text()).includes('PRIVATE OTHER OWNER'));
      }
      const csrf=await page.locator('.language input[name="csrf"]').inputValue();
      for (const path of ['setup/edit','disconnect','profile/mapping/start','profile/disconnect/start']) {
        const blocked=await context.request.post(home+path,{headers:{Origin:origin},
          form:{csrf,confirm:'yes',connection_id:ids.second,user_id:'2'},maxRedirects:0});
        assert.equal(blocked.status(),409,'Multi-record management must stay blocked');
      }
      await page.getByRole('link',{name:language==='de'?'Zurück zu meinen Verbindungen':'Back to my connections',exact:true}).click();
      assert.equal(await page.locator('.connection-card').count(),2);
      const html=await page.content();
      for (const secret of ['synthetic-token','synthetic-password','synthetic@example.invalid','PRIVATE OTHER OWNER']) assert(!html.includes(secret));
    }
    // Real owner-bound destination replacement, cancellation and retained history.
    // These checks run in the existing CI browser command, with no workflow change.
    for (const language of ['en', 'de']) {
      await context.request.post(origin + '/__mapping_fixture?scenario=replacement');
      await page.goto(home); await setLanguage(language);
      await context.request.post(origin + '/__b2_before');
      const enterReplacement = async () => {
        await page.locator('form[action$="/replacement/setup/start"] button').click();
        await page.waitForLoadState('networkidle');
        await page.locator('.credential-reuse button').click();
        await page.waitForLoadState('networkidle');
        await page.locator('#replacement-target').selectOption('weekend');
        await page.locator('form[action$="/replacement/setup/lists"] button').click();
        await page.waitForLoadState('networkidle');
        assert.equal(await page.locator('.replacement-review').count(), 1);
        assert.equal(await page.locator('input[name="replacement_ack"]').isChecked(), false);
        assert(!(await page.content()).includes('synthetic-password'));
        assert(!(await page.content()).includes('synthetic-token'));
        for (const width of [320, 390, 768, 1440]) {
          await page.setViewportSize({width, height:1000});
          assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Replacement preview overflow');
        }
      };
      await enterReplacement();
      await page.locator('.wizard-navigation form button').click();
      await page.waitForLoadState('networkidle');
      assert.equal((await context.request.get(origin + '/__b2_assert?count=1')).status(), 200);
      await enterReplacement();
      await page.locator('input[name="replacement_ack"]').check();
      await page.locator('input[name="confirm"]').check();
      if (await page.locator('input[name="reconcile"]').count()) await page.locator('input[name="reconcile"]').check();
      await page.locator('form[action$="/replacement/setup/activate"] button').click();
      await page.waitForLoadState('networkidle');
      const verified = await context.request.get(origin + '/__replacement_assert');
      assert.equal(verified.status(), 200); const ids = await verified.json();
      assert(new URL(page.url()).pathname.endsWith('/connections/' + ids.successor));
      await page.goto(home + 'connections/' + ids.original);
      assert.equal(await page.locator('form[action$="/setup/edit"]').count(), 0);
      assert.equal(await page.locator('form[action$="/replacement/setup/start"]').count(), 0);
      assert.equal(await page.locator('form[action$="/profile/disconnect/start"]').count(), 0);
      await page.locator('.notice a[href$="/connections/' + ids.successor + '"]').click();
      await page.waitForLoadState('networkidle');
      assert(new URL(page.url()).pathname.endsWith('/connections/' + ids.successor));
      await context.request.post(origin + '/__b2_before?cid=' + ids.successor);
      const renewal = page.getByRole('button', {name: language === 'de' ? 'Zugangsdaten erneuern' : 'Renew credentials', exact:true});
      await renewal.click();
      await page.locator('form[action$="/renewal/cancel"] button').click();
      await renewal.click();
      await page.locator('#renew-token').fill('browser-renewed-token');
      await page.locator('#renew-password').fill('browser-renewed-password');
      await page.locator('form[action$="/renewal/preview"] button').click();
      await page.getByRole('heading', {name: language === 'de' ? 'Erneuerung der Zugangsdaten prüfen' : 'Review credential renewal'}).waitFor();
      for (const secret of ['browser-renewed-token','browser-renewed-password','synthetic-password','synthetic-token']) {
        assert(!(await page.content()).includes(secret));
        assert(!page.url().includes(secret));
      }
      await page.locator('form[action$="/renewal/confirm"] button').click();
      await renewal.waitFor();
      assert(new URL(page.url()).pathname.endsWith('/connections/' + ids.successor));
      assert.equal((await context.request.get(origin + '/__renewal_assert')).status(), 200);
    }
    assert.deepEqual(failures, [], 'Browser/asset errors');
    for (const request of formPosts) {
      assert(request.isNavigationRequest(), 'Expected an ordinary HTML form navigation');
      assert.equal((await request.allHeaders()).origin, origin, 'Browser form sent an invalid Origin');
    }
    // Isolate expected failures from the successful wizard's response checks.
    const securityPage = await context.newPage();
    for (const csrf of [null, 'wrong']) {
      await securityPage.goto(home);
      await securityPage.locator('.language input[name="csrf"]').evaluate((input, value) => {
        if (value === null) input.remove(); else input.value = value;
      }, csrf);
      const posted = securityPage.waitForResponse(r => r.request().method() === 'POST');
      await securityPage.locator('form.language').evaluate(form => form.requestSubmit());
      const denied = await posted;
      assert.equal((await denied.request().allHeaders()).origin, origin);
      assert.equal(denied.status(), 403, 'Missing/invalid CSRF was accepted');
      await securityPage.waitForURL('**/bring-sync/language');
      await securityPage.waitForLoadState('networkidle');
    }
    // Reproduce the original policy conflict without fabricating an Origin header.
    await securityPage.goto(home);
    await securityPage.evaluate(() => {
      const meta = document.createElement('meta');
      meta.name = 'referrer'; meta.content = 'no-referrer'; document.head.append(meta);
    });
    const nullPosted = securityPage.waitForResponse(r => r.request().method() === 'POST');
    await securityPage.locator('form.language').evaluate(form => form.requestSubmit());
    const nullDenied = await nullPosted;
    assert.equal((await nullDenied.request().allHeaders()).origin, 'null');
    assert.equal(nullDenied.status(), 403, 'Null Origin was accepted');
    await securityPage.waitForURL('**/bring-sync/language');
    await securityPage.waitForLoadState('networkidle');
    // API requests cover omitted/foreign Origin; successful browser forms never set it.
    await securityPage.goto(home);
    const csrf = await securityPage.locator('.language input[name="csrf"]').inputValue();
    for (const headers of [{}, { Origin: 'https://attacker.invalid' }]) {
      const denied = await context.request.post(home + 'language', {
        headers, form: { csrf, language: 'de' }, maxRedirects: 0
      });
      assert.equal(denied.status(), 403, 'Missing/foreign Origin was accepted');
    }
    for (const session of [null, 'expired-session']) {
      await securityPage.goto(home);
      await context.clearCookies({ name: 'sessionid' });
      if (session) await context.addCookies([{ name: 'sessionid', value: session, domain: '127.0.0.1', path: '/' }]);
      const posted = securityPage.waitForResponse(r => r.request().method() === 'POST');
      await securityPage.locator('form.language').evaluate(form => form.requestSubmit());
      assert.equal((await posted).status(), 401, 'Missing/expired Tandoor session was accepted');
      await securityPage.waitForURL('**/bring-sync/language');
      await securityPage.waitForLoadState('networkidle');
      await context.addCookies([{ name: 'sessionid', value: 'browser-test-session', domain: '127.0.0.1', path: '/' }]);
    }
    await securityPage.close();
    await context.close();
    console.log('PASS: browser-generated form Origins, policy, bilingual persistence, actual independent B2 second-connection setup and selected disconnect, multi-source setup/editing, pending status, confirmed local disconnect, durable partial synchronization and retained-history retirement, bilingual mapping review/archive without remote writes, mobile layout, CSRF/session/Origin rejection, provider guides, reconciliation and credential renewal');
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exit(1); });

