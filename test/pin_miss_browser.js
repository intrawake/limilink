// Run against sidebar_preview --fake-chat only.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw Error('Use the isolated fixture.');
    const check = (ok, why) => { if (!ok) throw Error(why); };
    const entry = page.url();
    const latest = await (await page.request.get(entry)).text();
    await page.setViewportSize({width:360,height:760});
    // A cached shell may not have the new bulk cleanup action.
    const old = latest.replace(/<button id="media-clear".*?<\/button>/, '');
    const ready = async () => {
        await page.waitForFunction(() => currentSession === 'session_a' && historyReady);
        await page.fill('#message-input','Keep me');
    };
    await ready();
    const missing = 'f'.repeat(32);
    const paths = [
        '/sessions/session_a/media/'+missing+'/content',
        '/sessions/session_b/media/'+missing+'/content',
        '/sessions/session_a/media/truncated/content',
        '/demo.html#session_a/'+missing,
        '/demo.html#session_b/'+missing,
    ];
    for (const [i,path] of paths.entries()) {
        if (i === 2) {
            await page.route(entry, route => route.fulfill({body:old,contentType:'text/html'}));
            await page.reload();
            await ready();
        }
        if (i === paths.length - 1) {
            await page.route('**/demo.html', route => route.fulfill({status:404, body:'Not Found'}));
        }
        const label = 'Missing '+i;
        await page.evaluate(({label,path}) => {
            notice();
            appendMessage('['+label+']('+path+')','bot');
        }, {label,path});
        await page.getByRole('link',{name:label,exact:true}).click();
        await page.waitForFunction(() => !document.getElementById('notice').hidden && !document.querySelector('dialog[open]'), null, {timeout:2000});
        await page.click('#media-toggle');
        await page.locator('#session-media').waitFor();
        check(await page.locator('#media-upload').isEnabled(), 'Pins opened but is unresponsive.');
        await page.click('#media-close');
        await page.waitForFunction(()=>!history.state?.panel && !document.getElementById('conversation').inert);
        check(page.context().pages().length===1 && await page.inputValue('#message-input')==='Keep me', 'Left chat or lost the draft.');
    }
    return 'Missing links never blocked Pins or left chat';
}