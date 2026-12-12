"""Probe live chat on stock Pi without a provider or network access.

PI_PROOF_NPM_ROOT=/absolute/node_modules python test/pi_live_chat_native_smoke.py
"""

import asyncio
import json
import os
from pathlib import Path
import tempfile


SCRIPT = """\
import {createReadStream} from 'node:fs';
import {createInterface} from 'node:readline';
import {createAssistantMessageEventStream} from '@earendil-works/pi-ai';

const gates = createInterface({input: createReadStream(null, {fd: Number(process.env.GATE_FD)})})[Symbol.asyncIterator]();
export default function(pi) {
    pi.registerTool({
        name: 'early_reply', label: 'Early reply', description: 'Send a public update',
        parameters: {type: 'object', properties: {text: {type: 'string'}}, required: ['text']},
        async execute(_id, {text}) {
            pi.appendEntry('limilink.early_reply', {text});
            if ((await gates.next()).value !== 'release tool') throw Error('Wrong tool gate');
            return {content: [{type: 'text', text: 'Sent'}]};
        },
    });
    let runs = 0;
    pi.on('agent_settled', async () => {
        if (++runs !== 1) return;
        pi.appendEntry('fixture.settling', {});
        if ((await gates.next()).value !== 'release settlement') throw Error('Wrong settlement gate');
    });
    const text = (value, phase) => ({type: 'text', text: value, phase});
    pi.registerProvider('fixture', {
        api: 'offline', apiKey: 'fixture-only', baseUrl: 'http://127.0.0.1:1',
        models: [{id:'chat', name:'chat', reasoning:false, input:['text'], contextWindow:8192,
                  maxTokens:1024, cost:{input:0, output:0, cacheRead:0, cacheWrite:0}}],
        streamSimple(model, context) {
            const stream = createAssistantMessageEventStream();
            const user = context.messages.findLast(m => m.role === 'user');
            const input = typeof user.content === 'string' ? user.content : user.content.map(c => c.text).join('');
            const first = input === 'Start work';
            const done = input === 'Mark done' && context.messages.at(-1).role === 'user';
            const content = first ? [text('Commentary opener', 'commentary'), {
                type:'toolCall', id:'early_1', name:'early_reply',
                arguments:{text:'I found four candidates.'},
            }] : done ? [{type:'toolCall', id:'finish_1', name:'wake', arguments:{action:'done'}}]
                : [text('I received: ' + input, 'final_answer')];
            const stopReason = first || done ? 'toolUse' : 'stop';
            const message = {role:'assistant', api:model.api, provider:model.provider,
                model:model.id, timestamp:Date.now(), content, stopReason,
                usage:{input:1, output:1, cacheRead:0, cacheWrite:0, totalTokens:2,
                       cost:{input:0, output:0, cacheRead:0, cacheWrite:0, total:0}}};
            queueMicrotask(() => {
                stream.push({type:'start', partial:message});
                stream.push({type:'done', reason:stopReason, message});
                stream.end();
            });
            return stream;
        },
    });
}
"""


async def probe(root, cli):
    extension = root / "fixture.mjs"
    extension.write_text(SCRIPT)
    guard = root / "network-guard.mjs"
    attempts = root / "network-attempts"
    guard.write_text(
        "import {Socket} from 'node:net';import {appendFileSync} from 'node:fs';"
        f"const deny=()=>{{appendFileSync({json.dumps(str(attempts))}, 'blocked\\n');"
        "throw Error('Network forbidden');};globalThis.fetch=deny;Socket.prototype.connect=deny;"
    )
    read_fd, write_fd = os.pipe()
    try:
        with (root / "stderr").open("wb") as stderr:
            child = await asyncio.create_subprocess_exec(
                "node",
                str(cli),
                "--mode",
                "rpc",
                "--no-extensions",
                "--no-skills",
                "--tools",
                "early_reply,wake",
                "--extension",
                str(extension),
                "--extension",
                str(Path(__file__).resolve().parents[1] / "tool/wake.mjs"),
                "--model",
                "fixture/chat",
                "--session-dir",
                str(root / "journal"),
                cwd=root,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                limit=2 * 1024 * 1024,
                stderr=stderr,
                pass_fds=(read_fd,),
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": str(root),
                    "TMPDIR": str(root),
                    "PI_CODING_AGENT_DIR": str(root / "agent"),
                    "GATE_FD": str(read_fd),
                    "NODE_OPTIONS": f"--import={guard}",
                    "CI": "1",
                    "NO_COLOR": "1",
                },
            )
        stdin, stdout = child.stdin, child.stdout
        assert stdin is not None and stdout is not None
        events = []

        async def send(n, command="prompt", **args):
            if command == "prompt":
                args["streamingBehavior"] = "steer"
            stdin.write(json.dumps(dict(id=n, type=command, **args)).encode() + b"\n")
            await stdin.drain()

        async def until(kind, **fields):
            while line := await stdout.readline():
                event = json.loads(line)
                events.append(event)
                assert event["type"] != "extension_error", event
                if event["type"] == kind and all(
                    event.get(k) == v for k, v in fields.items()
                ):
                    return event
            raise AssertionError((kind, fields, events, (root / "stderr").read_text()))

        async def accepted(n, disposition):
            event = await until("response", id=n)
            assert (
                event.get("success") and event["data"]["disposition"] == disposition
            ), event

        def stopped_text():
            message = next(
                e["message"]
                for e in reversed(events)
                if e["type"] == "message_end"
                and e["message"].get("stopReason") == "stop"
            )
            return message["content"][0]

        try:
            async with asyncio.timeout(20):
                await send("initial", message="Start work")
                await accepted("initial", "started")
                early = await until("entry_appended")
                assert early["entry"]["customType"] == "limilink.early_reply", [
                    e
                    for e in events
                    if e["type"]
                    in {"entry_appended", "tool_execution_end", "message_end"}
                ]
                assert early["entry"]["data"] == {"text": "I found four candidates."}
                assert any(
                    b.get("phase") == "commentary" and b["text"] == "Commentary opener"
                    for e in events
                    if e["type"] == "message_end"
                    for b in e["message"]["content"]
                )
                assert not any(
                    e["type"] in {"tool_execution_end", "agent_settled"} for e in events
                )

                await send("redirect", message="Check only the first candidate")
                await accepted("redirect", "queued")
                os.write(write_fd, b"release tool\n")
                assert (await until("entry_appended"))["entry"][
                    "customType"
                ] == "fixture.settling"
                assert stopped_text() == {
                    "type": "text",
                    "text": "I received: Check only the first candidate",
                    "phase": "final_answer",
                }

                # A new prompt reaches Pi's input handler before its first settlement event.
                # Closing stdin on that event would be too early: preflight is still pending.
                await send("boundary", message="Now summarize")
                await send("barrier", "get_state")
                assert (await until("response", id="barrier"))["success"]
                assert not any(
                    e["type"] == "agent_settled" or e.get("id") == "boundary"
                    for e in events
                )
                os.write(write_fd, b"release settlement\n")
                assert (await until("agent_settled"))["aborted"] is False
                await accepted("boundary", "started")
                assert (await until("agent_settled"))["aborted"] is False
                assert stopped_text()["text"] == "I received: Now summarize"

                await send("done", message="Mark done")
                await accepted("done", "started")
                entry = (await until("entry_appended"))["entry"]
                assert entry["customType"] == "limilink.wake"
                assert entry["data"] == {"action": "done"}
                assert (await until("agent_settled"))["aborted"] is False
                assert stopped_text()["text"] == "I received: Mark done"
                os.close(write_fd)
                write_fd = None
                await child.communicate()
                assert child.returncode == 0, (root / "stderr").read_text()
        finally:
            if child.returncode is None:
                child.kill()
                await child.communicate()
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)
    assert not attempts.exists()


if __name__ == "__main__":
    package = (
        Path(os.environ["PI_PROOF_NPM_ROOT"]).resolve()
        / "@earendil-works/pi-coding-agent"
    )
    manifest = json.loads((package / "package.json").read_text())
    binary = manifest["bin"]
    with tempfile.TemporaryDirectory(prefix="limilink-live-chat-") as temp:
        asyncio.run(
            probe(
                Path(temp),
                package / (binary if isinstance(binary, str) else binary["pi"]),
            )
        )
    print(
        f"Pi {manifest['version']}: early reply, steering, settlement handoff and wake control passed; no network"
    )
