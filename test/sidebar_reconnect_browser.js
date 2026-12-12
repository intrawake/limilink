// Disposable tool/delivery_fixture.py only.
async page => {
    const base = 'http://127.0.0.1:11018';
    if (!page.url().startsWith(base + '/') || !(await page.request.get(base + '/__fixture/events')).ok()) {
        throw Error('Use the disposable delivery fixture.');
    }
    const check = (value, message) => { if (!value) throw Error(message); };
    const sidebar = '**/session-sidebar';
    await page.addInitScript(() => localStorage.setItem('limilink_last_session', 'session_b'));
    let failedList = false;
    await page.route(sidebar, route => {
        failedList = true;
        return route.abort('internetdisconnected');
    }, { times: 1 });
    await page.reload();
    await page.waitForFunction(() => document.querySelector('#session-directory').textContent === 'session_b');
    check(failedList, 'Did not exercise sidebar recovery after a failed first load');
    const input = page.locator('#message-input');
    await input.fill('keep this draft');

    const response = await page.request.post(base + '/sessions');
    check(response.ok(), 'Could not create a conversation in the disposable fixture');
    const { session_id: created } = await response.json();
    const row = page.locator(`.session-row[data-session-id="${created}"]`);
    check(await row.count() === 0, 'Expected the restored page to start with a stale list');
    await page.evaluate(() => dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true })));
    await row.waitFor();
    check(await page.locator('#session-directory').textContent() === 'session_b', 'Refreshing moved to another conversation');
    check(await input.inputValue() === 'keep this draft', 'Refreshing lost the draft');
    check((await (await page.request.get(base + '/__fixture/events')).json()).events.length === 0, 'Refreshing sent a message');
}
