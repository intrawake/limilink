"""Optional one-shot Rendezqueue wake. No relay data enters the prompt."""

import asyncio
from collections import OrderedDict
from hashlib import sha256
from importlib import import_module
import json
import os
import re
from urllib.parse import urlsplit

try:
    RendezqueueClient = import_module("rendezqueue.client").RendezqueueClient
except ImportError:
    RendezqueueClient = None


LISTEN_SECONDS = 1800
MAX_LISTENERS = 16


def allowed_urls(cfg):
    urls = cfg.get("rendezqueue_api_url_allowlist")
    if RendezqueueClient is None or not isinstance(urls, list):
        return ()
    for url in urls:
        if not isinstance(url, str) or not url.startswith(("ws://", "wss://")):
            return ()
        try:
            parsed = urlsplit(url)
            if (
                not parsed.hostname
                or parsed.port == 0
                or parsed.username is not None
                or re.search(r"[?*#\\\s\x00-\x1f\x7f]", url)
            ):
                return ()
        except ValueError:
            return ()
    return tuple(urls)


def read_descriptor(path):
    # Only a direct child directory of the session. Reject symlinks at both
    # levels and never block the delivery loop on a substituted FIFO.
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:

        def opener(name, flags):
            return os.open(
                name, flags | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=directory
            )

        with open("bell.json", "rb", opener=opener) as stream:
            return stream.read(4097)
    finally:
        os.close(directory)


class Bell:
    def __init__(self, slot, url, room, notify):
        self.slot = slot
        self.address = (url, room)
        self.pending = False
        loop = asyncio.get_running_loop()
        received = False

        def receive(values):
            nonlocal received
            # Latch on the client's thread before crossing to the delivery loop.
            if received:
                return
            received = True
            self.client.stop()
            if not loop.is_closed():
                loop.call_soon_threadsafe(notify, self, values == [b"1"])

        assert RendezqueueClient is not None
        self.client = RendezqueueClient(
            url, room, "wake", on_data=receive, on_error=lambda _: None
        )
        self.client.send(b"?")
        self.client.start()
        self.expiry: asyncio.TimerHandle | None = None

    def arm(self, seconds, message, descriptor, expire):
        self.message = message
        self.descriptor = descriptor
        if self.expiry:
            self.expiry.cancel()
        if not self.pending:
            self.expiry = asyncio.get_running_loop().call_later(seconds, expire, self)

    def close(self):
        if self.expiry:
            self.expiry.cancel()
        self.client.stop()

    def eligible(self, now=None):
        if not self.pending:
            return False
        if self.descriptor is None:
            return True
        path, key = self.descriptor
        try:
            return sha256(read_descriptor(path)).hexdigest() == key
        except OSError:
            return False

    def reminder(self):
        return f"[Rendezqueue wake] {self.message}"


class Bells:
    """Independent slots; keep signalled ones in arrival order until idle."""

    def __init__(self):
        self.slots: OrderedDict[str, Bell] = OrderedDict()

    def clear(self):
        for bell in self.slots.values():
            bell.close()
        self.slots.clear()

    def owns(self, bell):
        return self.slots.get(bell.slot) is bell

    def cancel(self, bell):
        if self.owns(bell):
            self.slots.pop(bell.slot).close()

    def next_pending(self):
        for bell in list(self.slots.values()):
            if bell.pending:
                if bell.eligible():
                    return bell
                self.cancel(bell)
        return None

    def control(self, root, urls, data, ready):
        if not isinstance(data, dict):
            return
        slot = data.get("slot")
        if not isinstance(slot, str) or not slot:
            return
        current = self.slots.get(slot)
        if data == {"slot": slot, "action": "off"}:
            if current:
                self.cancel(current)
            return
        if current is None and len(self.slots) >= MAX_LISTENERS:
            return
        message = data.get("message", "The notification you requested arrived.")
        seconds = data.get("seconds", LISTEN_SECONDS)
        if (
            not isinstance(message, str)
            or not message.strip()
            or len(message) > 500
            or type(seconds) is not int
            or not 1 <= seconds <= 86400
        ):
            return
        message.encode("utf-8")
        descriptor = None
        fields = data.keys() - {"slot", "message", "seconds"}
        if fields == {"url", "room"}:
            url, room = data["url"], data["room"]
        elif fields == {"sha256"}:
            # Older extensions bind a wait to the bytes of a local descriptor.
            if not re.fullmatch(r"\.?[a-zA-Z0-9_-]{1,64}", slot):
                return
            raw = read_descriptor(root / slot)
            if len(raw) > 4096 or sha256(raw).hexdigest() != data["sha256"]:
                return
            value = json.loads(raw)
            if not isinstance(value, dict) or set(value) != {"url", "room"}:
                return
            url, room = value["url"], value["room"]
            descriptor = (root / slot, data["sha256"])
        else:
            return
        if url not in urls or not isinstance(room, str) or not room:
            return

        def notify(bell, valid):
            if not self.owns(bell):
                return
            if not valid or asyncio.get_running_loop().time() >= bell.expiry.when():
                self.cancel(bell)
                return
            bell.expiry.cancel()
            bell.pending = True
            self.slots.move_to_end(slot)
            ready()

        if not current or current.address != (url, room):
            # Two listeners in one room could swap with each other.
            if any(b.address == (url, room) for b in self.slots.values()):
                return
            bell = Bell(slot, url, room, notify)
            if current:
                self.cancel(current)
            self.slots[slot] = bell
        self.slots[slot].arm(seconds, message, descriptor, self.cancel)
