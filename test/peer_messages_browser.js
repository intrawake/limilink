// Disposable sidebar_preview --fake-chat only.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw Error('Use the isolated fixture.');
    const check = (ok, why) => { if (!ok) throw Error(why); };
    const target = 'session_c', id = 'a'.repeat(32);
    const peer = {id: 'session_a', label: '<img src=x> ' + 'Z'.repeat(90) + ' · 12345678'};
    const op = {id, session_id: target, sequence: 2, revision: 1, state: 'running',
        message: '!stop', peer, execution_id: 'exec', outcome: null};
    const history = [{role:'user',content:'From #inbox'}];
    await page.setViewportSize({width:320, height:640});
    await page.route('**/sessions/session_c/snapshot*', route => route.fulfill({json:{
        history, revision:String(history.length), busy:true, busy_sessions:[target], send_identities:true,
    }}));
    await page.route('**/sessions/session_c/operations*', route => route.fulfill({json:{operations:[op]}}));
    await page.evaluate(() => localStorage.setItem('limilink_last_session','session_c'));
    await page.reload();
    await page.waitForFunction(() => historyReady && currentSession === 'session_c');
    const input = page.locator('#message-input'), row = page.locator('.message.peer');
    await input.fill('unsent draft');
    check(await page.locator('.message.user').count() === 1 && !await row.count(), 'Fake heading or pending send gained peer badge');
    history.push({role:'peer',content:op.message,request_id:id,peer});
    await page.evaluate(() => syncSnapshot({force:true}));
    await row.waitFor();
    check(await row.locator('button').textContent() === 'From ' + peer.label, 'Sender label changed');
    check(!await row.locator('img').count() && !(await row.getAttribute('data-request-id')), 'Unsafe or optimistic peer row');
    check(await page.locator('#chat-container').evaluate(e=>e.scrollWidth<=e.clientWidth+1), 'Phone overflow');
    op.state = 'failed'; op.revision++; op.outcome = {status:409,body:{detail:'Interrupted'}};
    await page.evaluate(() => syncOperations('session_c'));
    check(await page.evaluate(() => !trackedFor('session_c').length), 'Imported peer operation as local send');
    check(!await page.locator('#unconfirmed-send').isVisible(), 'Peer text available for retry');
    await row.locator('button').click();
    await page.waitForFunction(() => historyReady && currentSession === 'session_a');
    await page.evaluate(() => selectSession('session_c'));
    check(await input.inputValue() === 'unsent draft', 'Draft changed');
    await page.reload();
    await row.waitFor();
    check(await row.count() === 1 && (await row.textContent()).endsWith('!stop'), 'Reload changed attribution');
    await page.route('**/session-sidebar', route => route.fulfill({json:{sessions:[
        {id:target, title:'Gamma'}, {id:'replacement', title:peer.label},
    ]}}));
    await row.locator('button').click();
    await page.waitForFunction(() => document.getElementById('notice').textContent === 'Sending session is unavailable.');
    check(await page.evaluate(() => currentSession === 'session_c'), 'Retargeted a missing sender');
    return '320px, live + reload, no retry, literal heading, original session only, draft';
}
