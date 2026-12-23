import asyncio
import atexit
import contextlib
import json
import logging
import math
import os
import signal
import sys
import tempfile

import aiohttp
import discord
import httpx2 as httpx
from discord.ext import tasks

import otel_setup
from delivery import command_text
from main import get_sessions_dir, load_config
from runtime_paths import assert_state_ready
from session_layout import DESTINATION_NAME

logger = logging.getLogger(__name__)


def bot_token(config: dict) -> str | None:
    override = os.environ.get("DISCORD_BOT_TOKEN")
    if override is not None:
        return override
    settings = config.get("discord", {})
    if not isinstance(settings, dict):
        return None
    token = settings.get("bot_token", config.get("discord_bot_token"))
    return token if isinstance(token, str) else None


def parse_reconnect_watchdog_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise ValueError(
            "DISCORD_RECONNECT_WATCHDOG_SECONDS must be a positive number"
        ) from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("DISCORD_RECONNECT_WATCHDOG_SECONDS must be a positive number")
    return seconds


RECONNECT_WATCHDOG_SECONDS = parse_reconnect_watchdog_seconds(
    os.environ.get("DISCORD_RECONNECT_WATCHDOG_SECONDS", "300")
)

cfg, config_dir = load_config()

otel_setup.init_otel("limilink-discord", cfg)
if os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"):
    try:
        from opentelemetry.instrumentation.httpx import (
            HTTPXClientInstrumentor,
        )

        HTTPXClientInstrumentor().instrument()
    except ImportError:
        pass

port = int(cfg.get("port", 8000))
TOKEN = bot_token(cfg)

sessions_dir = get_sessions_dir(cfg, config_dir)
assert_state_ready(sessions_dir)
os.makedirs(sessions_dir, mode=0o700, exist_ok=True)

# PID file management
pid_file = os.path.join(sessions_dir, "bot.pid")
with open(pid_file, "w") as f:
    f.write(str(os.getpid()))


def cleanup():
    if os.path.exists(pid_file):
        os.remove(pid_file)


atexit.register(cleanup)


def signal_handler(signum, frame):
    cleanup()
    sys.exit(0)


signal.signal(signal.SIGTERM, signal_handler)
signal.signal(signal.SIGINT, signal_handler)

LIMILINK_URL = f"http://localhost:{port}/chat"
SESSION_TRACKER_FILE: str = os.path.join(sessions_dir, "channel_sessions.json")

intents = discord.Intents.default()
intents.message_content = True
_gateway_watchdog_task: asyncio.Task[None] | None = None

if os.path.exists(SESSION_TRACKER_FILE):
    try:
        with open(SESSION_TRACKER_FILE, "r") as f:
            channel_sessions = json.load(f)
    except Exception:
        channel_sessions = {}
else:
    channel_sessions = {}


def save_sessions():
    """Atomically save the session mapping JSON."""
    dir_path = os.path.dirname(SESSION_TRACKER_FILE)
    if not dir_path:
        dir_path = "."
    os.makedirs(dir_path, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=dir_path, delete=False) as f:
        json.dump(channel_sessions, f)
        temp_name = f.name
    os.rename(temp_name, SESSION_TRACKER_FILE)


async def send_limilink_reply(channel, reply_text, session_id):
    session_path = os.path.join(sessions_dir, session_id)
    outbox_dir = os.path.join(session_path, "outbox")
    files = []
    file_paths = []
    if os.path.isdir(outbox_dir):
        for filename in sorted(os.listdir(outbox_dir)):
            file_path = os.path.join(outbox_dir, filename)
            if os.path.isfile(file_path):
                if os.path.getsize(file_path) < 25 * 1024 * 1024:
                    files.append(discord.File(file_path))
                    file_paths.append(file_path)
                else:
                    await channel.send(f"⚠️ File too large: `{filename}`")

    if len(reply_text) > 2000:
        chunks = [reply_text[i : i + 2000] for i in range(0, len(reply_text), 2000)]
        for i, chunk in enumerate(chunks):
            if i == len(chunks) - 1:
                await channel.send(chunk, files=files[:10])
            else:
                await channel.send(chunk)
    else:
        if not reply_text and files:
            await channel.send(files=files[:10])
        elif reply_text:
            await channel.send(reply_text, files=files[:10])

    for i in range(10, len(files), 10):
        await channel.send(files=files[i : i + 10])

    for f in files:
        f.close()
    for p in file_paths:
        try:
            os.remove(p)
        except Exception:
            logger.debug("Failed to remove file %s", p, exc_info=True)


@tasks.loop(seconds=10.0)
async def poll_notifyme():
    for channel_id_str, session_id in list(channel_sessions.items()):
        try:
            async with httpx.AsyncClient() as http_client:
                poll_url = f"http://localhost:{port}/sessions/{session_id}/poll"
                response = await http_client.get(poll_url)
                if response.status_code == 200:
                    data = response.json()
                    messages = data.get("messages", [])
                    for msg in messages:
                        channel = client.get_channel(int(channel_id_str))
                        if channel:
                            await send_limilink_reply(channel, msg, session_id)
                        else:
                            logger.warning(
                                f"poll_notifyme: channel {channel_id_str} not in cache, "
                                f"dropping notification for session {session_id}"
                            )
        except Exception:
            logger.debug("poll_notifyme error", exc_info=True)


def restart_process():
    logger.error(
        "Discord gateway has not reconnected for %.0f seconds; restarting the bot",
        RECONNECT_WATCHDOG_SECONDS,
    )
    logging.shutdown()
    os.execv(sys.executable, [sys.executable, *sys.argv])


async def restart_after_gateway_outage():
    await asyncio.sleep(RECONNECT_WATCHDOG_SECONDS)
    restart_process()


async def gateway_connected():
    global _gateway_watchdog_task
    task = _gateway_watchdog_task
    _gateway_watchdog_task = None
    if task is not None and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def on_disconnect():
    global _gateway_watchdog_task
    if _gateway_watchdog_task is None or _gateway_watchdog_task.done():
        logger.warning(
            "Discord gateway disconnected; restarting if it stays down for %.0f seconds",
            RECONNECT_WATCHDOG_SECONDS,
        )
        _gateway_watchdog_task = asyncio.create_task(restart_after_gateway_outage())


async def on_connect():
    await gateway_connected()


async def on_resumed():
    await gateway_connected()


async def on_ready():
    print(
        f"Limilink Discord Bot logged in as {client.user} connected to proxy on port {port}"
    )
    if not poll_notifyme.is_running():
        poll_notifyme.start()


async def handle_dm(message):
    settings = cfg.get("discord")
    users = settings.get("session_by_user_id") if isinstance(settings, dict) else None
    name = users.get(str(message.author.id)) if isinstance(users, dict) else None
    if not isinstance(name, str) or not DESTINATION_NAME.fullmatch(name):
        return
    if message.author.bot or not message.content.strip():
        return

    async with message.channel.typing():
        async with httpx.AsyncClient(timeout=None) as http_client:
            try:
                lookup = await http_client.get(
                    f"http://localhost:{port}/named-sessions/{name}", timeout=5
                )
                lookup.raise_for_status()
                # A request ID selects strict admission: never recreate a reset session.
                payload = {
                    "session_id": lookup.json()["session_id"],
                    "request_id": f"{message.id:032x}",
                    "interactive": True,
                    "message": f"Discord DM from user {message.author.id}: "
                    + json.dumps(message.content, ensure_ascii=False),
                }
                response = await http_client.post(LIMILINK_URL, json=payload)
                response.raise_for_status()
                reply = response.json()["reply"]
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                await message.channel.send("I couldn’t confirm a reply from Limilink.")
                return

        # Named sessions can also receive private web messages and files.
        # Never poll them or forward their shared outbox to a DM.
        for start in range(0, len(reply), 2000):
            await message.channel.send(reply[start : start + 2000])


async def on_message(message):
    if message.author == client.user:
        return
    if isinstance(message.channel, discord.DMChannel):
        await handle_dm(message)
        return
    if isinstance(message.channel, discord.GroupChannel):
        return
    if not getattr(message.channel, "name", "").startswith("limilink"):
        return

    channel_id_str = str(message.channel.id)

    parts = command_text(message.content.strip()).split(maxsplit=1)
    if parts and parts[0] == "!new":
        agent_arg = parts[1].strip() if len(parts) > 1 else None

        # Ask the server to create a new session (server generates the ID)
        try:
            async with httpx.AsyncClient() as http_client:
                create_url = f"http://localhost:{port}/sessions"
                if agent_arg:
                    create_url += f"?agent={agent_arg}"
                create_resp = await http_client.post(create_url)
                if create_resp.status_code != 200:
                    detail = "Unknown error"
                    try:
                        detail = create_resp.json().get("detail", create_resp.text)
                    except Exception:
                        detail = create_resp.text
                    await message.channel.send(f"⚠️ Failed to create session: {detail}")
                    return
                new_session_id = create_resp.json()["session_id"]
        except Exception as e:
            await message.channel.send(f"⚠️ Error communicating with Limilink: {e}")
            return

        channel_sessions[channel_id_str] = new_session_id
        save_sessions()

        msg = f"🔄 Started a fresh Limilink session for this channel! (Session ID: `{new_session_id}`)"
        if agent_arg:
            msg += f"\n🤖 Agent: `{agent_arg}`"
        await message.channel.send(msg)
        return

    if channel_id_str not in channel_sessions:
        channel_sessions[channel_id_str] = f"discord_channel_{channel_id_str}_default"
        save_sessions()

    session_id = channel_sessions[channel_id_str]

    async with message.channel.typing():
        try:
            async with httpx.AsyncClient(timeout=None) as http_client:
                payload = {
                    "message": message.content,
                    "session_id": session_id,
                    "interactive": getattr(message.author, "bot", True) is False,
                }
                response = await http_client.post(LIMILINK_URL, json=payload)
                response.raise_for_status()

                data = response.json()
                reply_text = data.get("reply", "No reply received from Limilink.")
                await send_limilink_reply(message.channel, reply_text, session_id)
        except httpx.HTTPStatusError as e:
            error_detail = "Unknown error"
            try:
                error_detail = e.response.json().get("detail", str(e))
            except Exception:
                error_detail = str(e)

            error_msg = f"⚠️ **Error {e.response.status_code}**: {error_detail}"
            if len(error_msg) > 2000:
                error_msg = error_msg[:1996] + "..."
            await message.channel.send(error_msg)
        except Exception as e:
            error_msg = f"Error communicating with Limilink on port {port}: {e}"
            if len(error_msg) > 2000:
                error_msg = error_msg[:1996] + "..."
            await message.channel.send(error_msg)


def create_client():
    new_client = discord.Client(intents=intents)
    for event in (on_disconnect, on_connect, on_resumed, on_ready, on_message):
        new_client.event(event)
    return new_client


client = create_client()


async def run_bot(token: str):
    global client
    # discord.py retries gateway connections, but Client.start's login is one-shot.
    delay = 1.0
    while True:
        async with client:
            try:
                await client.login(token)
            except discord.HTTPException as exc:
                if not 500 <= exc.status < 600:
                    raise
                reason = f"HTTP {exc.status}"
            except (
                aiohttp.ClientConnectionError,
                aiohttp.ClientPayloadError,
                TimeoutError,
            ) as exc:
                reason = type(exc).__name__
            else:
                await client.connect(reconnect=True)
                return
        logger.warning(
            "Discord login unavailable (%s); retrying in %.0f seconds", reason, delay
        )
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60.0)
        # Each login allocates a session; close it above and use a fresh connector.
        client = create_client()


if __name__ == "__main__":
    if not TOKEN:
        logger.error("Set discord.bot_token in config.sxpb or DISCORD_BOT_TOKEN.")
        sys.exit(1)
    discord.utils.setup_logging()
    asyncio.run(run_bot(TOKEN))
