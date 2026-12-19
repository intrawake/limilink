// Disposable fixture; menu-button drawer, no application edge-swipe interception.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw new Error('Use the isolated fixture.');
    const check = (value, message) => { if (!value) throw new Error(message); };
    const context = await page.context().browser().newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
    const phone = await context.newPage();
    let posts = 0;
    phone.on('request', request => { if (request.method() === 'POST') posts++; });
    try {
        await phone.goto(page.url());
        await phone.waitForFunction(() => !document.querySelector('#new-session-btn').disabled);
        await phone.locator('#message-input').fill('Keep this draft');
        await phone.locator('#message-input').blur();
        // Untrusted events test app interception without exercising Chrome's own back action.
        await phone.evaluate(() => {
            const target = document.querySelector('#chat-container');
            const start = new Touch({ identifier: 1, target, clientX: 12, clientY: 350 });
            const end = new Touch({ identifier: 1, target, clientX: 150, clientY: 350 });
            for (const [type, touches, changedTouches] of [
                ['touchstart', [start], [start]], ['touchmove', [end], [end]], ['touchend', [], [end]],
            ]) {
                const event = new TouchEvent(type, { bubbles: true, cancelable: true, touches, changedTouches });
                if (!target.dispatchEvent(event) || event.defaultPrevented) throw new Error('App still intercepted a side swipe');
            }
        });
        check(await phone.locator('#session-sidebar').evaluate(element => element.inert), 'Side swipe opened the drawer');
        check(await phone.locator('#message-input').inputValue() === 'Keep this draft', 'Swipe changed draft');
        await phone.locator('#sidebar-toggle').click();
        check(await phone.locator('#session-sidebar').isVisible(), 'Menu button no longer opens drawer');
        check(await phone.evaluate(() => document.activeElement.id === 'sidebar-close'), 'Menu focused a text field');
        check(await phone.locator('#reorder-hint').count() === 0, 'Removed help text returned');
        const create = await phone.locator('#new-session-btn').boundingBox();
        const refresh = await phone.locator('#refresh-sessions').boundingBox();
        check(create.x < refresh.x && Math.abs(create.y - refresh.y) < 1 && create.width < 100, 'Compact leftmost New/Refresh row changed');
        await phone.locator('#sidebar-close').click();
        check(await phone.locator('#session-sidebar').evaluate(element => element.inert), 'Close button failed');
        await phone.evaluate(() => history.replaceState({atChat: true}, ''));
        for (const name of ['activity', 'media']) {
            const toggle = phone.locator('#' + name + '-toggle');
            await toggle.tap();
            check(await toggle.getAttribute('aria-expanded') === 'true', name + ' did not open');
            await phone.goBack();
            check(await toggle.getAttribute('aria-expanded') === 'false', 'Back left ' + name + ' open');
            check(await toggle.evaluate(node => document.activeElement === node && !node.closest('#conversation').inert), 'Back lost chat focus');
            check(await phone.inputValue('#message-input') === 'Keep this draft', 'Back lost draft');
            await toggle.tap();
            if (name === 'media') await phone.keyboard.press('Escape');
            else await phone.locator('#activity-close').tap();
            await phone.waitForFunction(() => history.state?.atChat);
            check(await toggle.getAttribute('aria-expanded') === 'false', 'Manual close left panel open');
        }
        const draft = 'A line of draft text\n'.repeat(12);
        const input = phone.locator('#message-input');
        await input.fill(draft);
        await input.blur();
        await phone.setViewportSize({ width: 390, height: 220 });
        await input.focus();
        const header = phone.locator('#conversation > header');
        check((await header.boundingBox()).y === 0, 'Focusing a tall draft scrolled the header away');
        check(await input.evaluate(node => node.getBoundingClientRect().bottom <= innerHeight), 'Keyboard hid the composer');
        await input.blur();
        await phone.setViewportSize({ width: 390, height: 844 });
        // Simulate extra document scroll range left by a mobile viewport change.
        await phone.evaluate(() => { document.body.style.minHeight = '120vh'; });
        await phone.mouse.move(180, 30);
        await phone.mouse.wheel(0, 100);
        await phone.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        check(await phone.evaluate(() => scrollY === 0), 'Scrolling over the toolbar moved the page');
        await phone.evaluate(() => window.scrollTo(0, 100));
        check((await header.boundingBox()).y === 0, 'Outer page scroll moved the toolbar');
        check(await input.inputValue() === draft, 'Viewport change lost the draft');
        // During refresh the first measurement can be stale, then settle without a viewport event.
        await phone.addInitScript(() => {
            Object.defineProperties(visualViewport, {
                height: { configurable: true, get: () => document.querySelector('#new-session-btn')?.disabled ? innerHeight + 80 : innerHeight - 96 },
                scale: { configurable: true, value: 1.0001 },
            });
        });
        await phone.reload();
        await phone.waitForFunction(() => !document.querySelector('#new-session-btn').disabled);
        for (const top of [0, 96]) {
            const visible = await phone.evaluate(async offset => {
                if (offset) {
                    Object.defineProperty(visualViewport, 'offsetTop', { value: offset });
                    visualViewport.dispatchEvent(new Event('scroll'));
                }
                await new Promise(requestAnimationFrame);
                const bar = document.querySelector('#conversation > header').getBoundingClientRect();
                const composer = document.querySelector('#input-area').getBoundingClientRect();
                return bar.top === offset && composer.bottom === offset + visualViewport.height;
            }, top);
            check(visible, `Toolbar and composer did not fit after reload at offset ${top}`);
        }
        await phone.evaluate(async () => {
            Object.defineProperty(visualViewport, 'height', { value: innerHeight + 80 });
            window.dispatchEvent(new Event('resize'));
            await new Promise(requestAnimationFrame);
        });
        check(await phone.locator('#input-area').evaluate(el => el.getBoundingClientRect().bottom === innerHeight), 'Stale height pushed the composer below the layout viewport');
        check(posts === 0, 'Opening/closing drawer sent or created something');
        return { passed: true, edgeInterception: false, compactToolbar: true, menuButton: true, providers: 0 };
    } finally { await context.close(); }
}
