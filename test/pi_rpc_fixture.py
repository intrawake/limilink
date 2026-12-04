"""Script one settled Pi RPC turn for tests that mock process creation."""

import json
from collections import deque
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock


def assistant(text="", *, reason="stop", blocks=(), **fields):
    return {
        "type": "message_end",
        "message": {
            "role": "assistant",
            "stopReason": reason,
            "content": [{"type": "text", "text": text}, *blocks],
            **fields,
        },
    }


SETTLED = {"type": "agent_settled", "aborted": False}


def pi_process(*events):
    output = deque()

    def submit(line):
        request = json.loads(line)
        assert request["type"] == "prompt"
        output.append(
            {
                "type": "response",
                "command": "prompt",
                "id": request["id"],
                "success": True,
                "data": {"disposition": "started"},
            }
        )
        output.extend(events)

    async def readline():
        if not output:
            return b""
        return json.dumps(output.popleft(), ensure_ascii=False).encode() + b"\n"

    return SimpleNamespace(
        stdin=Mock(write=Mock(side_effect=submit)),
        stdout=SimpleNamespace(readline=readline),
        stderr=SimpleNamespace(read=AsyncMock(return_value=b"")),
        wait=AsyncMock(),
        returncode=0,
    )


def pi_reply(text):
    return pi_process(assistant(text), SETTLED)
