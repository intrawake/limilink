"""Drive one active Pi RPC process, keeping prompt acknowledgments across settlement."""

import asyncio
import json
from collections.abc import Callable

import peer_messages


class PiResponseError(ValueError):
    def __init__(self, error_message: object) -> None:
        super().__init__("Pi reported a failed assistant response.")
        self.error_message = (
            error_message if isinstance(error_message, str) else "Request failed"
        )


class LiveChat:
    def __init__(
        self,
        process,
        claim: Callable,
        entered: Callable,
        early: Callable,
        settled: Callable,
        *,
        wake_control: Callable | None = None,
        bell_control: Callable | None = None,
    ):
        self.process = process
        self.claim = claim
        self.entered = entered
        self.early = early
        self.settled = settled
        self.wake_control = wake_control
        self.bell_control = bell_control
        self.pending: dict | None = None
        self.primary: dict | None = None
        self.steers: list[dict] = []
        self.assistant: dict | None = None
        self.steering_pending = False
        self.retained = False
        self.running = False
        self.closing = False
        self.failure: Exception | None = None

    def submit(self, record):
        self.pending = record
        self.process.stdin.write(
            json.dumps(
                {
                    "id": record["id"],
                    "type": "prompt",
                    "message": peer_messages.prompt(record),
                    "streamingBehavior": "steer",
                }
            ).encode()
            + b"\n"
        )

    def offer(self):
        if (
            self.pending
            or self.closing
            or self.failure
            or not (self.running or self.retained)
        ):
            return
        try:
            record = self.claim()
            if record is not None:
                self.submit(record)
        except Exception as exc:
            self.failure = exc
            self.process.stdin.close()

    def close_if_idle(self):
        if not (self.running or self.retained or self.pending or self.closing):
            self.closing = True
            self.process.stdin.close()

    def response(self, event):
        record = self.pending
        if (
            record is None
            or event.get("id") != record["id"]
            or event.get("command") != "prompt"
        ):
            return
        self.pending = None
        if event.get("success") is not True:
            self.settled(record, [], None, PiResponseError(event.get("error")), False)
        else:
            disposition = event.get("data", {}).get("disposition")
            if disposition == "started" and self.primary is None:
                record["user_only"] = False
                self.primary = record
                self.running = True
                self.assistant = None
                self.entered(record)
            elif disposition == "queued" and (self.running or self.retained):
                self.running = True
                self.steers.append(record)
                self.entered(record)
            elif disposition == "handled":
                # An extension consumed it; there is no guarantee it reached a model.
                self.settled(record, [], None, None, False)
            else:
                raise ValueError("Unexpected Pi prompt disposition")
        self.offer()
        self.close_if_idle()

    def event(self, event):
        kind = event.get("type")
        if kind == "response":
            self.response(event)
        elif kind == "queue_update":
            self.steering_pending = bool(event.get("steering"))
        elif (
            kind == "extension_ui_request"
            and event.get("method") == "setStatus"
            and event.get("statusKey") == "limilink.background"
        ):
            self.retained = event.get("statusText") == "active"
            self.close_if_idle()
        elif kind == "agent_start" and (self.running or self.retained):
            self.assistant = None
            self.running = True
        elif self.running:
            if kind == "message_end":
                message = event.get("message", {})
                if message.get("role") == "assistant":
                    self.assistant = message
                    if message.get("stopReason") in ("stop", "toolUse"):
                        commentary = text_blocks(message, commentary=True)
                        if commentary:
                            self.early(commentary)
            elif kind == "entry_appended":
                entry = event.get("entry", {})
                if entry.get("type") != "custom":
                    return
                if entry.get("customType") == "limilink.wake" and self.wake_control:
                    self.wake_control(entry.get("data"))
                elif (
                    entry.get("customType") == "limilink.rendezqueue"
                    and self.bell_control
                ):
                    self.bell_control(entry.get("data"))
                elif entry.get("customType") == "limilink.early_reply":
                    text = entry.get("data", {}).get("text")
                    if isinstance(text, str) and text.strip() and len(text) <= 4000:
                        self.early(text.strip())
            elif kind == "agent_settled":
                message = self.assistant or {}
                reason = message.get("stopReason")
                reply = None
                error = None
                if event.get("aborted") is not False:
                    error = ValueError("Pi aborted before a final reply")
                elif reason == "error":
                    error = PiResponseError(message.get("errorMessage"))
                elif reason == "stop":
                    reply = text_blocks(message, commentary=False)
                if not reply and error is None:
                    error = ValueError("Pi did not produce a settled final reply")
                self.settled(
                    self.primary, self.steers, reply, error, self.steering_pending
                )
                self.primary = None
                self.running = False
                self.steers = []
                self.close_if_idle()

    async def run(self, record):
        # One in-flight preflight bounds pipe buffering; Pi must read the full
        # command before acknowledging it. EOF isn't a prompt acknowledgment.
        self.submit(record)
        stderr = asyncio.create_task(self.process.stderr.read())
        try:
            while line := await self.process.stdout.readline():
                if not line.endswith(b"\n"):
                    raise ValueError("Incomplete Pi RPC record")
                self.event(json.loads(line))
            await self.process.wait()
            diagnostics = await stderr
            if self.failure is not None:
                raise self.failure
            if not self.closing or self.process.returncode != 0:
                raise ValueError(
                    diagnostics.decode(errors="replace").strip()
                    or "Pi RPC exited before settlement"
                )
        finally:
            stderr.cancel()
            await asyncio.gather(stderr, return_exceptions=True)


def is_commentary(block):
    if block.get("phase") is not None:
        return block["phase"] == "commentary"
    # Pi's OpenAI Responses adapter encodes the phase in a v1 text signature.
    signature = block.get("textSignature")
    if not isinstance(signature, str) or not signature.startswith("{"):
        return False
    try:
        data = json.loads(signature)
    except (ValueError, RecursionError):
        return False
    return (
        data.get("v") == 1
        and isinstance(data.get("id"), str)
        and data.get("phase") == "commentary"
    )


def text_blocks(message, *, commentary):
    return "\n".join(
        block["text"]
        for block in message.get("content", [])
        if block.get("type") == "text" and is_commentary(block) == commentary
    ).strip()
