import { test } from 'node:test';
import assert from 'node:assert/strict';
import load from '../tool/message-session.mjs';

test('only the parent can send; never retry on lost acknowledgement', async t => {
    const key = 'a'.repeat(64);
    let tool;
    const pi = { registerTool(value) { tool = value; } };
    const start = () => {
        process.env.LIMILINK_PEER_KEY = key;
        process.env.LIMILINK_PEER_PORT = '12345';
        load(pi);
        assert.equal(process.env.LIMILINK_PEER_KEY, undefined);
    };
    process.env.PI_SUBAGENT_CHILD = '1';
    start();
    delete process.env.PI_SUBAGENT_CHILD;
    assert.equal(tool, undefined);
    start();
    assert.equal(tool.name, 'message_session');
    assert.deepEqual(Object.keys(tool.parameters.properties), ['to','message']);
    const posts = [];
    t.mock.method(globalThis, 'fetch', async (url, options) => {
        assert.equal(options.redirect, 'error');
        assert.equal(url, 'http://127.0.0.1:12345/sessions/original/peer-messages');
        assert.equal(options.headers.Authorization, 'Bearer ' + key);
        const body = JSON.parse(options.body);
        assert.deepEqual(Object.keys(body).sort(), ['message','request_id']);
        assert.match(body.request_id, /^[a-f0-9]{32}$/);
        posts.push(body);
        if (posts.length === 1) throw Error('acknowledgement lost');
        if (posts.length === 2) return Response.json({detail:'Peer limit reached.'}, {status:429});
        return Response.json({accepted:true, request_id:body.request_id, session_id:'original'}, {status:202});
    });
    const send = async to => (await tool.execute('call', {to,message:'!stop'})).content[0].text;
    const uncertain = await send('original');
    assert.equal(posts.length, 1);
    assert.match(uncertain, new RegExp('Unconfirmed: original / ' + posts[0].request_id));
    assert.equal(await send('original'), 'Refused: Peer limit reached.');
    assert.match(await send('original'), new RegExp('Accepted by Limilink: original / ' + posts[2].request_id));
});
