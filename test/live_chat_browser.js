// Run against tool/live_chat_fixture.py; stock Pi, scripted local model, network blocked.
async page => {
    const base = 'http://127.0.0.1:11019';
    if (!page.url().startsWith(`${base}/`)) throw Error('Use the disposable live-chat fixture.');
    const check = (condition, detail) => { if (!condition) throw Error(detail); };
    const input = page.locator('#message-input');
    const send = async text => { await input.fill(text); await input.press('Enter'); };
    const bot = text => page.locator('#chat-container .bot').getByText(text, {exact: true});
    const operations = async () => (await (await page.request.get(`${base}/sessions/session_live/operations`)).json()).operations;
    const evidence = async () => (await (await page.request.get(`${base}/__fixture/evidence`)).json());
    const until = async (predicate, label) => {
        const deadline = Date.now() + 10000;
        while (!(await predicate())) {
            if (Date.now() > deadline) throw Error(`Timed out: ${label}; ${JSON.stringify(await operations())}`);
            await page.waitForTimeout(500);
        }
    };
    const count = (ops, text, state) => ops.filter(op => op.message === text && op.state === state).length;
    const release = async kind => check((await page.request.post(`${base}/__fixture/release/${kind}`)).ok(), 'Release failed');
    await page.waitForFunction(() => document.querySelector('#session-directory').textContent === 'session_live');
    await send('Hold initial');
    await bot('Four candidates so far.').waitFor({timeout: 10000});
    await bot('Looking at the candidates.').waitFor();
    check(!await bot('Final: Hold initial').count(), 'Final appeared while tool was held');
    check(!await page.getByText('PRIVATE THINKING', {exact: true}).count(), 'Private thinking leaked to chat');
    await page.reload();
    await bot('Four candidates so far.').waitFor();
    await send('!trace tool');
    await until(async () => count(await operations(), '!trace tool', 'succeeded'), 'trace bypassed hold');

    await send('Check first');
    await send('Check first');
    await until(async () => count(await operations(), 'Check first', 'running') === 2, 'two exact steering IDs');
    await send('Boundary send');
    await until(async () => (await evidence()).entries.includes('fixture.preflight'), 'preflight reached Pi');
    await release('tool');
    await bot('Final: Check first').waitFor({timeout: 10000});
    check(!await bot('Final: Boundary send').count(), 'Boundary preflight was not held');
    await release('preflight');
    await bot('Final: Boundary send').waitFor({timeout: 10000});
    check(await bot('Final: Check first').count() === 1, 'Steering duplicated the final');
    const delivered = await evidence();
    check(delivered.entries.filter(text => text === 'Check first').length === 2, 'Same-text steers were lost or duplicated');
    check(delivered.entries.filter(text => text === 'Boundary send').length === 1, 'Boundary input was lost or duplicated');

    await send('Hold then stop');
    await until(async () => (await evidence()).entries.filter(e => e === 'fixture.hold').length === 2, 'second tool hold');
    await send('Keep this steer');
    await until(async () => count(await operations(), 'Keep this steer', 'running'), 'steer attached');
    await send('!stop');
    await until(async () => count(await operations(), 'Keep this steer', 'cancelled'), 'cancelled steer retained');
    check(!(await evidence()).entries.includes('Keep this steer'), 'Held tool unexpectedly consumed steer before stop');

    await send('Hold then lose Pi');
    await until(async () => (await evidence()).entries.filter(e => e === 'fixture.hold').length === 3, 'third tool hold');
    await send('Steer lost with Pi');
    await until(async () => count(await operations(), 'Steer lost with Pi', 'running'), 'steer attached before loss');
    await send('!agent fixture');
    await send('Keep this after the switch');
    await until(async () => count(await operations(), 'Keep this after the switch', 'queued'), 'settings barrier retained');
    check((await page.request.post(`${base}/__fixture/lose-pi`)).ok(), 'Did not simulate Pi loss');
    await until(async () => count(await operations(), 'Steer lost with Pi', 'indeterminate'), 'unconfirmed steer retained');
    await until(async () => count(await operations(), 'Keep this after the switch', 'interrupted_not_started'), 'proved-unstarted successor retained');
    await page.reload();
    await page.waitForFunction(() => document.querySelector('#unconfirmed-text').textContent.includes('Steer lost with Pi'));
    const afterLoss = await evidence();
    check(!afterLoss.entries.includes('Steer lost with Pi'), 'Unconfirmed steer unexpectedly delivered or replayed');
    check(!afterLoss.network_attempted, 'Unexpected network use');
    return {earlyReply: true, steering: true, settlementHandoff: true, cancelledSteerRetained: true, lostSteerRetained: true};
}
