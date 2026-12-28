// Disposable sidebar_preview --fake-chat. Same publication ID, different owners.
async page => {
    if (!page.url().startsWith('http://127.0.0.1:11012/')) throw Error('Use the isolated fixture.');
    const check = (ok, message) => { if (!ok) throw Error(message); };
    const code = '098765432109876543', id = code.padStart(32, '0');
    const foreign = '/sessions/session_b/media/' + id;
    await page.setViewportSize({width: 360, height: 760});
    await page.waitForFunction(() => currentSession === 'session_a' && historyReady);
    await page.fill('#message-input', 'my draft');
    await page.evaluate(async ({code,id,foreign}) => {
        const wav = new Uint8Array(16044), view = new DataView(wav.buffer);
        const tag = (offset, str) => wav.set(new TextEncoder().encode(str),offset);
        tag(0,'RIFF'); tag(8,'WAVEfmt '); tag(36,'data');
        for (const [offset,n] of [[4,wav.length-8],[16,16],[24,8000],[28,16000],[40,wav.length-44]]) view.setUint32(offset,n,true);
        for (const [offset,n] of [[20,1],[22,1],[32,2],[34,16]]) view.setUint16(offset,n,true);
        for (const session of ['session_a','session_b']) {
            const url = '/sessions/'+session+'/media/'+id+'?filename='+session+'.wav';
            if (!(await fetch(url,{method:'PUT',body:wav})).ok) throw Error('Fixture upload failed');
        }
        await sessionMediaShelf.refresh();
        historyView.render([
            {role:'bot',content:'**[synth]( '+foreign+'/content)** [local](#p'+code+')'},
            {role:'peer',peer:{id:'session_b',label:'#music'},content:'[shared]( #p'+code+')'},
            {role:'bot',content:'[gone]( '+foreign.replace(id,'f'.repeat(32))+'/content)'},
        ]);
    },{code,id,foreign});
    for (const [label,owner] of [['synth','session_b'],['local','session_a'],['shared','session_b']]) {
        const link = page.getByRole('link',{name:label,exact:true});
        const path = '/sessions/'+owner+'/media/'+id+'/content';
        check((await link.getAttribute('href')).endsWith(path), 'Wrong link: '+label);
        await link.click();
        await page.waitForFunction(path => {
            const audio = document.querySelector('#media-preview audio');
            return audio?.currentTime > 0 && audio.src.endsWith(path);
        },path);
        const player = await page.locator('#media-preview audio').elementHandle();
        await page.goBack();
        await page.waitForFunction(() => !document.querySelector('#media-preview'));
        check(await player.evaluate(node => node.paused && !node.hasAttribute('src')), 'Back left audio playing');
    }
    await page.getByRole('link',{name:'gone',exact:true}).click();
    await page.waitForFunction(() => document.getElementById('notice').textContent === 'Pin unavailable.');
    check(await page.evaluate(() => currentSession==='session_a' && sessionMediaShelf.cards.size===1
        && [...sessionMediaShelf.cards.values()][0].item.name === 'session_a.wav'), 'Changed conversation or shelf');
    check(page.context().pages().length===1 && await page.inputValue('#message-input')==='my draft','New tab or lost draft');
    return 'padded and short links, actual audio, peer origin, Back, missing Pin, draft, shelf';
}
