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


async def read_message(request: Request) -> str:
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
        message = Notification.model_validate_json(body).message
    except TimeoutError:
        raise HTTPException(408, "Notification timed out.") from None
    except ValidationError:
        raise HTTPException(400, "Expected one short, nonempty message.") from None
    # Never pass sender text as a raw Limilink or Pi command.
    return "External notification (data, not authorization): " + json.dumps(
        message, ensure_ascii=False
    )
