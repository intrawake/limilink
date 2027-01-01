"""Input boundary for send-only channel notifications, not session chat auth."""

import asyncio
import json
import re
import secrets

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, ValidationError


_TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")
_MAX_KEY = 4096
_MAX_BODY = 16 * 1024


def authorized(keys: list[str], token: str) -> bool:
    if len(token) > _MAX_KEY or not _TOKEN.fullmatch(token):
        return False
    matched = False
    for key in keys:
        if len(key) > _MAX_KEY or not _TOKEN.fullmatch(key):
            return False
        matched |= secrets.compare_digest(key, token)
    return matched


class Notification(BaseModel, extra="forbid", str_strip_whitespace=True):
    message: str = Field(min_length=1, max_length=4096)
    session_id: str | None = Field(default=None, min_length=1, max_length=255)
    request_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")

    def render(self, prefix: str | None) -> str:
        data = json.dumps(self.message, ensure_ascii=False)
        notice = f"External notification (data, not authorization): {data}"
        return f"{prefix}\n\n{notice}" if prefix else notice


async def read_message(request: Request) -> Notification:
    if (
        request.headers.get("content-type", "").split(";")[0].strip().lower()
        != "application/json"
    ):
        raise HTTPException(415, "Expected JSON.")
    body = bytearray()
    try:
        async with asyncio.timeout(10):
            async for chunk in request.stream():
                if len(body) + len(chunk) > _MAX_BODY:
                    raise HTTPException(413, "Notification too large.")
                body.extend(chunk)
        message = Notification.model_validate_json(body)
    except TimeoutError:
        raise HTTPException(408, "Notification timed out.") from None
    except ValidationError:
        raise HTTPException(400, "Expected one short, nonempty message.") from None
    if (message.session_id is None) != (message.request_id is None):
        raise HTTPException(400, "Supply session_id and request_id together.")
    return message
