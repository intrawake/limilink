// Disposable tool/sidebar_preview.py. A self-contained interactive pin, no external assets.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw Error('Use the isolated fixture.');
    const check = (ok, message) => { if (!ok) throw Error(message); };
    await page.setViewportSize({width: 390, height: 844});
    await page.waitForFunction(() => currentSession === 'session_a' && historyReady);
    const item = await page.evaluate(async () => {
        const body = `<!doctype html><style>body{margin:0}button{width:100vw;height:100vh}</style>
            <button>Start</button><script>
            document.querySelector('button').onclick = event => event.target.textContent = 'Played';
            </script>`;
        const response = await fetch(`/sessions/session_a/media/${newSendId()}?filename=demo.html&allow_file=true`, {method: 'PUT', body});
        return (await response.json()).media;
    });
    await page.fill('#message-input', 'An unfinished thought');
    await page.click('#media-toggle');
    const reads = [];
    page.context().on('request', request => { if (request.url().endsWith(item.url)) reads.push(request); });
    const launch = page.getByRole('link', {name:'Open demo demo.html'});
    const embedded = page.frameLocator('#media-demo > iframe');
    await launch.waitFor();
    check(!await page.getByRole('button', {name:'View demo.html'}).count(), 'HTML still has a separate preview');
    check(!reads.length, 'Loaded in-app demo before opening it');
    await launch.click();
    check(await embedded.locator('iframe').evaluate(node => !node.contentDocument && node.sandbox.value === 'allow-scripts'), 'Demo not isolated');
    const game = embedded.frameLocator('iframe');
    await game.getByText('Start').click();
    await game.getByText('Played').waitFor();
    if (await embedded.getByText('Full screen').isVisible()) {
        await embedded.getByText('Full screen').click();
        await page.waitForFunction(() => document.fullscreenElement === document.querySelector('#media-demo iframe'));
        await page.evaluate(() => document.exitFullscreen());
    }
    await page.goBack();
    await page.locator('#media-demo').waitFor({state:'detached'});
    check(await launch.isVisible() && reads.length === 1, 'Back did not return to Pins');
    await page.goBack();
    await page.locator('#session-media').waitFor({state:'hidden'});
    await page.evaluate(id => appendMessage(`[Try it](\u200b/demo.html#session_a/${id})`, 'bot'), item.id);
    await page.getByRole('link', {name:'Try it'}).click();
    await game.getByText('Start').waitFor();
    await embedded.getByRole('button', {name:'Close'}).click();
    await page.waitForFunction(() => !history.state?.pinDepth && !document.querySelector('#media-demo'));
    check(page.context().pages().length === 1 && await page.inputValue('#message-input') === 'An unfinished thought', 'Demo left chat or lost the draft');

    await page.click('#media-toggle');
    reads.length = 0;
    const [viewer] = await Promise.all([
        page.context().waitForEvent('page'),
        launch.click({modifiers:['Control']}),
    ]);
    try {
        await viewer.bringToFront();
        viewer.setDefaultTimeout(5000);
        await viewer.setViewportSize({width:390,height:844});
        await viewer.getByRole('button', {name:'Run demo'}).waitFor();
        check(await viewer.evaluate(() => window.opener === null), 'Viewer retained the chat opener');
        check(!reads.length, 'Loaded the file before Run');
        await viewer.getByRole('button', {name:'Run demo'}).click();
        const frame = viewer.frameLocator('iframe');
        await frame.getByText('Start').waitFor();
        check(reads.length === 1, 'Unexpected demo content fetch count');
        const hasSensorAccess = await frame.locator('body').evaluate(() =>
            ['accelerometer', 'gyroscope', 'magnetometer', 'camera'].some(name => document.featurePolicy.allowsFeature(name)));
        check(!hasSensorAccess, 'Unexpected sensor access');
        const box = await viewer.locator('iframe').boundingBox();
        check(box.width === 390 && box.y + box.height === 844, 'Demo did not fill the phone page');
        await Promise.all([viewer.waitForEvent('close'), viewer.getByRole('button', {name:'Close'}).click()]);
    } finally { if (!viewer.isClosed()) await viewer.close(); }
    return {passed:true, interactive:true, isolated:true};
}
