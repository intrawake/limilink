#!/usr/bin/env python3
"""Disposable Limilink service using stock Pi with a local scripted provider."""

import argparse
import json
import os
from pathlib import Path
from shlex import quote
import sys
from tempfile import TemporaryDirectory


EXTENSION = """\
import {createReadStream} from 'node:fs';
import {createInterface} from 'node:readline';
import {createAssistantMessageEventStream} from '@earendil-works/pi-ai';

export default function(pi) {
    const release = kind => new Promise(resolve => {
        const stream = createReadStream(`${process.env.FIXTURE_ROOT}/${kind}.fifo`);
        const lines = createInterface({input: stream});
        lines.once('line', line => { lines.close(); stream.destroy(); resolve(line); });
    });
    pi.registerTool({
        name:'hold', label:'Hold', description:'Wait for the fixture controller',
        parameters:{type:'object', properties:{}},
        async execute() {
            pi.appendEntry('fixture.hold', {});
            if (await release('tool') !== 'release') throw Error('Wrong fixture gate');
            return {content:[{type:'text',text:'Released.'}]};
        },
    });
    pi.on('input', async event => {
        if (event.text === 'Boundary send') {
            pi.appendEntry('fixture.preflight', {});
            if (await release('preflight') !== 'release') throw Error('Wrong preflight gate');
        }
    });
    pi.registerProvider('fixture', {
        api:'offline', apiKey:'fixture-only', baseUrl:'http://127.0.0.1:1',
        models:[{id:'chat',name:'chat',reasoning:false,input:['text'],contextWindow:32768,
                 maxTokens:1024,cost:{input:0,output:0,cacheRead:0,cacheWrite:0}}],
        streamSimple(model, context) {
            const stream=createAssistantMessageEventStream();
            const users=context.messages.filter(m=>m.role==='user');
            const input=m=>typeof m.content==='string'?m.content:m.content.map(c=>c.text).join('');
            const user=input(users.at(-1));
            const hold=user.startsWith('Hold') && context.messages.at(-1)?.role==='user';
            const content=hold ? [
                {type:'text',phase:'commentary',text:'Looking at the candidates.'},
                {type:'thinking',thinking:'PRIVATE THINKING'},
                {type:'toolCall',id:'early_'+Date.now(),name:'early_reply',arguments:{text:'Four candidates so far.'}},
                {type:'toolCall',id:'hold_'+Date.now(),name:'hold',arguments:{}},
            ] : [{type:'text',phase:'final_answer',text:'Final: '+user}];
            const message={role:'assistant',api:model.api,provider:model.provider,model:model.id,
                content,timestamp:Date.now(),stopReason:hold?'toolUse':'stop',
                usage:{input:1,output:1,cacheRead:0,cacheWrite:0,totalTokens:2,
                       cost:{input:0,output:0,cacheRead:0,cacheWrite:0,total:0}}};
            queueMicrotask(()=>{
                stream.push({type:'start',partial:message});
                stream.push({type:'done',reason:message.stopReason,message});
                stream.end();
            });
            return stream;
        },
    });
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--npm-root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=11019)
    args = parser.parse_args()
    package = args.npm_root / "@earendil-works/pi-coding-agent"
    binary = json.loads((package / "package.json").read_text())["bin"]
    cli = package / (binary if isinstance(binary, str) else binary["pi"])
    with TemporaryDirectory(prefix="limilink-live-chat-fixture-") as temporary:
        root = Path(temporary)
        sessions = root / "sessions"
        (sessions / "session_live").mkdir(parents=True)
        (root / "node_modules").symlink_to(
            args.npm_root.resolve(), target_is_directory=True
        )
        fixture = root / "fixture.mjs"
        fixture.write_text(EXTENSION)
        fifos = {kind: root / f"{kind}.fifo" for kind in ("tool", "preflight")}
        for fifo in fifos.values():
            os.mkfifo(fifo, 0o600)
        attempts = root / "network-attempts"
        guard = root / "no-network.mjs"
        guard.write_text(
            "import {Socket} from 'node:net';import {appendFileSync} from 'node:fs';"
            f"const deny=()=>{{appendFileSync({json.dumps(str(attempts))},'blocked\\n');"
            "throw Error('Network forbidden');};globalThis.fetch=deny;Socket.prototype.connect=deny;"
        )
        wrapper = root / "pi-fixture"
        wrapper.write_text(
            '#!/bin/sh\nexport NODE_OPTIONS="--import=' + str(guard) + '"\n'
            f"export HOME={quote(str(root))} FIXTURE_ROOT={quote(str(root))}\n"
            f"exec node {quote(str(cli))} --offline --no-extensions --no-skills --no-mcp "
            f'--extension {quote(str(fixture))} "$@"\n'
        )
        wrapper.chmod(0o700)
        config = root / "config.sxpb"
        config.write_text(
            "(agent_by_alias () (fixture (harness pi) (model fixture/chat)))\n"
            f"(pi_agent_exepath {wrapper})\n(pi_live_chat +true)\n"
        )
        os.environ.update(
            LIMILINK_CONFIG=str(config), LIMILINK_SESSIONS_DIR=str(sessions)
        )
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
        import main as application
        import uvicorn

        @application.app.post("/__fixture/release/{kind}")
        def release(kind: str):
            fd = os.open(fifos[kind], os.O_WRONLY | os.O_NONBLOCK)
            try:
                os.write(fd, b"release\n")
            finally:
                os.close(fd)

        @application.app.post("/__fixture/lose-pi")
        async def lose_pi():
            lane = application.get_delivery_owner().lane("session_live")
            if lane.active is None or lane.active.process is None:
                raise application.HTTPException(409, "No Pi to stop")
            lane.active.process.kill()

        @application.app.get("/__fixture/evidence")
        def evidence():
            entries = []
            directory = sessions / "session_live/.pi/agent/session"
            for path in sorted(directory.glob("*.jsonl")):
                for line in path.read_bytes().split(b"\n")[:-1]:
                    entry = json.loads(line)
                    if entry.get("customType", "").startswith("fixture."):
                        entries.append(entry["customType"])
                    elif entry.get("message", {}).get("role") == "user":
                        message = entry["message"]["content"]
                        entries.append(
                            message if isinstance(message, str) else message[0]["text"]
                        )
            return {"entries": entries, "network_attempted": attempts.exists()}

        application.app.router.routes.sort(
            key=lambda route: (
                not str(getattr(route, "path", "")).startswith("/__fixture/")
            )
        )
        # Keep the read stream attached across phases; a gate release never uses polling.
        pipes = [os.open(fifo, os.O_RDWR | os.O_NONBLOCK) for fifo in fifos.values()]
        try:
            uvicorn.run(
                application.app, host="127.0.0.1", port=args.port, log_level="warning"
            )
        finally:
            for pipe in pipes:
                os.close(pipe)


if __name__ == "__main__":
    main()
