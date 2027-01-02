// Disposable sidebar preview only. Refresh must never turn drafts into sends.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw Error('Use the isolated fixture.');
    const input = page.locator('#message-input');
    const reload = page.getByRole('button', {name: 'Reload Limilink'});
    const requests = [];
    page.on('request', request => requests.push(request));
    await page.setViewportSize({width: 390, height: 844});
    await input.fill('One unsent idea');
    await page.click('#sidebar-toggle');
    await page.click('[data-session-id="session_b"] .session-link');
    await input.fill('Another draft');
    await page.click('#sidebar-toggle');
    await page.route(url => url.pathname.endsWith('.css'), route => route.abort(), {times: 1});
    await reload.click();
    await page.locator('#reload-error').waitFor();
    if (await input.inputValue() !== 'Another draft') throw Error('Failed refresh lost the draft');
    requests.length = 0;
    await Promise.all([page.waitForEvent('load'), reload.click()]);
    await page.waitForFunction(() => document.querySelector('#message-input').value === 'Another draft');
    const fetched = new Set(requests.filter(r => r.resourceType() === 'fetch').map(r => r.url()));
    const assets = await page.locator('script[src], link[rel=stylesheet]').evaluateAll(nodes => nodes.map(n => n.src || n.href));
    if (!assets.every(url => fetched.has(url))) throw Error('Skipped a script or stylesheet');
    await page.click('#sidebar-toggle');
    await page.click('[data-session-id="session_a"] .session-link');
    if (await input.inputValue() !== 'One unsent idea') throw Error('Lost another conversation’s draft');
    if (requests.some(r => r.method() === 'POST')) throw Error('Unexpected POST');
    return {passed: true, assets: assets.length, drafts: 2};
}
