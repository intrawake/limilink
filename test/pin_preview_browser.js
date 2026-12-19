// Disposable tool/sidebar_preview.py. Generate a small real clip; no external media or model calls.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw Error('Use the disposable preview.');
    const check = (ok, reason) => { if (!ok) throw Error(reason); };
    const reads = [], unexpected = [], downloads = [];
    page.on('response', response => {
        if (response.url().endsWith('/content')) reads.push(response);
    });
    // Chromium also emits request events for frames blocked by CSP before routing.
    await page.route('**/must-not-load', route => {
        unexpected.push(route.request().url());
        return route.abort();
    });
    page.on('download', file => downloads.push(file));
    await page.setViewportSize({width: 390, height: 844});
    await page.waitForFunction(() => currentSession === 'session_a' && historyReady);
    const report = await page.evaluate(async () => {
        async function pin(filename, body) {
            const url = `/sessions/session_a/media/${newSendId()}?allow_file=true&filename=${filename}`;
            const response = await fetch(url, {method: 'PUT', body});
            if (!response.ok) throw Error('Fixture upload failed');
            return (await response.json()).media;
        }
        const canvas = document.createElement('canvas');
        canvas.width = 160; canvas.height = 90;
        const ctx = canvas.getContext('2d');
        const stream = canvas.captureStream(15);
        const recorder = new MediaRecorder(stream, {mimeType:'video/webm'});
        const chunks = [];
        recorder.ondataavailable = event => chunks.push(event.data);
        const done = new Promise(resolve => { recorder.onstop = resolve; });
        recorder.start();
        for (let i = 0; i < 16; i++) {
            ctx.fillStyle = `rgb(${i * 15},40,90)`; ctx.fillRect(0,0,160,90);
            await new Promise(requestAnimationFrame);
        }
        recorder.stop(); await done; stream.getTracks().forEach(track => track.stop());
        await pin('clip.webm', new Blob(chunks));
        const png = await new Promise(resolve => canvas.toBlob(resolve));
        for (let i = 0; i < 5; i++) await pin(`photo${i}.png`, png);
        const html = await pin('report.html', `<!doctype html><!--${'x'.repeat(8 * 1024**2)}--><style>h1 {color: green; background:url(/must-not-load)}</style>
            <h1>Report</h1><script>
                document.querySelector('h1').textContent = 'Demo title';
                try { top.previewRan = true; } catch {}
            </script><img src="/must-not-load"><iframe src="/must-not-load"></iframe>`);
        await sessionMediaShelf.refresh();
        return html;
    });
    await page.waitForFunction(() => sessionMediaShelf.cards.size === 7);
    await page.click('#media-toggle');
    await page.locator('#media-items').getByRole('button', {name:'Play clip.webm'}).scrollIntoViewIfNeeded();
    check(!reads.length, 'Opening or scrolling Pins fetched files');
    await page.getByRole('button', {name:'Play clip.webm'}).click();
    await page.waitForFunction(() => document.querySelector('#media-preview video')?.videoWidth === 160);
    check(reads.some(r => r.status() === 206 && r.request().headers().range), 'No ranged video playback');
    await page.locator('#media-preview button').click();
    await page.getByRole('button', {name:'View photo1.png'}).click();
    await page.waitForFunction(() => document.querySelector('#media-preview img')?.naturalWidth === 160);
    check(reads.filter(r => r.headers()['content-type'] === 'image/png').length === 1, 'Fetched unselected images');
    await page.keyboard.press('Escape');
    await page.locator('#media-close').click();
    await page.evaluate(url => appendMessage(`[Report](${url})`, 'bot'), report.url);
    await page.getByRole('link', {name:'Report'}).click();
    const viewer = page.frameLocator('#media-demo > iframe');
    const frame = viewer.frameLocator('iframe');
    await frame.getByRole('heading', {name:'Demo title'}).waitFor();
    check(await frame.locator('h1').evaluate(el => getComputedStyle(el).color) === 'rgb(0, 128, 0)', 'Lost report styling');
    check(!unexpected.length && !downloads.length && !await page.evaluate(() => window.previewRan), 'Demo escaped its sandbox or triggered a request or download');
    return {passed:true, files:7, previews:2, demos:1, downloads:0};
}
