// Disposable tool/delivery_fixture.py on 11018 only. No provider calls.
async page => {
    const base = 'http://127.0.0.1:11018';
    if (!page.url().startsWith(base + '/')) throw Error('Use disposable fixture');
    const check = (value, message) => { if (!value) throw Error(message); };
    const draft = page.locator('#message-input');
    const pins = page.locator('#media-toggle');
    const trash = page.locator('#media-trash summary');
    const empty = page.getByRole('button', {name:'Empty Trash', exact:true});
    const del = name => page.getByRole('button', {name:'Delete pin ' + name, exact:true});
    const listing = async () => (await page.request.get(base + '/sessions/session_a/media')).json();
    const upload = async name => {
        await page.locator('#media-file').evaluate((picker, name) => {
            // Select a synthetic local file without opening an OS dialog.
            picker.click = () => {
                const selection = new DataTransfer();
                selection.items.add(new File(['Browser upload: ' + name], name, {type:'text/plain'}));
                picker.files = selection.files;
                picker.dispatchEvent(new Event('change', {bubbles:true}));
            };
        }, name);
        await page.getByRole('button', {name:'Upload', exact:true}).click();
        await del(name).waitFor();
    };
    await page.setViewportSize({width:320,height:844});
    await page.evaluate(() => localStorage.setItem('limilink_last_session','session_a'));
    await page.reload();
    await page.waitForFunction(() => historyReady && currentSession === 'session_a');
    await draft.fill('Please read this.');
    await pins.click();
    check(await page.locator('#session-media').getAttribute('aria-modal') === 'true', 'Mobile Pins not modal');
    await upload('note.txt');
    await upload('other.txt');
    const note = (await listing()).media.find(item => item.name === 'note.txt');
    const bytes = await page.request.get(base + note.url);
    check(await bytes.text() === 'Browser upload: note.txt', 'Download changed the file');
    check((await draft.inputValue()) === 'Please read this.', 'Upload changed the draft');
    await page.getByRole('button', {name:'Use note.txt in chat'}).click();
    check((await draft.inputValue()) === 'Please read this.\n\nFile: .media/' + note.id + '/data', 'Use in chat did not add local path');
    check(await page.evaluate(() => document.activeElement.id === 'message-input'), 'Use in chat did not focus composer');
    const operations = await (await page.request.get(base + '/sessions/session_a/operations')).json();
    check(operations.operations.length === 0, 'Upload or Use in chat sent a message');
    await pins.click();
    await page.evaluate(() => { window.pinConfirms = []; window.confirm = text => { pinConfirms.push(text); return false; }; });
    await del('other.txt').click();
    await del('other.txt').waitFor({state:'hidden'});
    check(await page.evaluate(() => pinConfirms.length === 0), 'Delete asked for confirmation');
    check(await page.evaluate(() => document.activeElement.id === 'media-close'), 'Delete lost focus');
    await page.reload();
    await pins.click();
    await trash.waitFor();
    check(await trash.textContent() === 'Trash (1)', 'Trash did not survive reload');
    await trash.click();
    await page.getByRole('button', {name:'Restore other.txt'}).click();
    await del('other.txt').waitFor();
    await del('other.txt').click();
    await del('other.txt').waitFor({state:'hidden'});
    await del('note.txt').click();
    await del('note.txt').waitFor({state:'hidden'});
    if (!await empty.isVisible()) await trash.click();
    await page.evaluate(() => { window.pinConfirms = []; window.confirm = text => { pinConfirms.push(text); return false; }; });
    await empty.click();
    check((await listing()).trash.length === 2, 'Cancelled Empty Trash changed the shelf');
    await page.evaluate(() => { window.confirm = text => { pinConfirms.push(text); return true; }; });
    await empty.click();
    await trash.waitFor({state:'hidden'});
    check(await page.evaluate(() => pinConfirms.length === 2 && pinConfirms.every(s => s.includes('2 files'))), 'Empty Trash did not confirm the group once per click');
    check((await listing()).trash.length === 0, 'Trash not emptied');
    check(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'Mobile overflow');
    return {passed:true,checks:['browser upload and download bytes','draft path without Send','Delete without prompt','reload and Restore','bulk empty confirm/cancel','320px layout and focus']};
}
