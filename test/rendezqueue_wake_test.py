"""The relay can ring an armed session, not enqueue text or control the lane."""

import asyncio
from hashlib import sha256
import json
from unittest.mock import Mock

import pytest

import main
import rendezqueue_wake
from test.delivery_test import harness as harness, submit
from test.pi_rpc_fixture import SETTLED, assistant, pi_process
from test.wake_test import ARM, worker

pytestmark = pytest.mark.asyncio
URL = "ws://localhost/"


async def listen(harness, monkeypatch):
    root, cfg, client, _, _ = harness
    cfg["rendezqueue_api_url_allowlist"] = ["wss://relay.example/", URL]
    path = root / "x/.example/bell.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"url": URL, "room": "bakery: closing time"}))
    key = sha256(path.read_bytes()).hexdigest()
    relay = Mock()
    monkeypatch.setattr(rendezqueue_wake, "RendezqueueClient", relay)
    lane = main.get_delivery_owner().lane("x")

    async def pi(*args, **kwargs):
        arm = {
            "type": "entry_appended",
            "entry": {
                "type": "custom",
                "customType": "limilink.rendezqueue",
                "data": {"slot": ".example", "sha256": key},
            },
        }
        return pi_process(arm, arm, assistant("Listening"), SETTLED)

    with monkeypatch.context() as patch:
        patch.setattr(asyncio, "create_subprocess_exec", pi)
        await submit(client, "wait for mail", 1)
        await worker(lane)
    relay.assert_called_once()
    assert relay.call_args.args[:2] == (URL, "bakery: closing time")
    relay.return_value.send.assert_called_once_with(b"?")
    return lane, relay.call_args.kwargs["on_data"], path


async def test_allowlist_defaults_off_and_requires_the_extra(monkeypatch):
    cfg = {"rendezqueue_api_url_allowlist": [URL]}
    monkeypatch.setattr(rendezqueue_wake, "RendezqueueClient", None)
    assert not rendezqueue_wake.allowed_urls(cfg)
    monkeypatch.setattr(rendezqueue_wake, "RendezqueueClient", Mock())
    assert not rendezqueue_wake.allowed_urls({})
    for invalid in (
        [],
        URL,
        [URL, "https://relay.example/"],
        ["ws://localhost/?q=1"],
        ["wss://*.example/"],
    ):
        assert not rendezqueue_wake.allowed_urls(
            {"rendezqueue_api_url_allowlist": invalid}
        )


async def test_invalid_control_cannot_replace_or_cancel_another_slot(
    harness, monkeypatch
):
    root, _, client, event, release = harness
    lane, _, path = await listen(harness, monkeypatch)
    original = lane.bells.slots[".example"]
    await submit(client, "working", 2)
    held = await event()
    other = path.parent.with_name("other")
    other.mkdir()
    relay = Mock()
    monkeypatch.setattr(rendezqueue_wake, "RendezqueueClient", relay)
    for url, room in (
        ("ws://localhost/other", "other"),
        ("ws://localhost", "other"),
        ("wss://localhost/", "other"),
        (URL, ""),
        (URL, 42),
    ):
        raw = json.dumps({"url": url, "room": room}).encode()
        (other / "bell.json").write_bytes(raw)
        lane.active.listen((URL,), {"slot": "other", "sha256": sha256(raw).hexdigest()})
    raw = json.dumps({"url": URL, "room": "other"}).encode()
    (other / "bell.json").write_bytes(raw)
    key = sha256(raw).hexdigest()
    lane.active.listen((URL,), {"slot": "other", "sha256": key, "message": 42})
    (root / "x/alias").symlink_to(other)
    lane.active.listen((URL,), {"slot": "alias", "sha256": key})
    lane.active.listen((URL,), {"slot": "other", "action": "off"})
    relay.assert_not_called()
    assert lane.bells.slots == {".example": original}
    lane.active.listen((URL,), {"slot": ".example", "action": "off"})
    assert not lane.bells.slots
    release(held)
    await worker(lane)


async def test_slots_renew_and_deliver_local_messages_in_signal_order(
    harness, monkeypatch
):
    _, _, client, event, release = harness
    relay = Mock()
    monkeypatch.setattr(rendezqueue_wake, "RendezqueueClient", relay)
    await submit(client, "working", 1)
    busy = await event()
    lane = main.get_delivery_owner().lane("x")
    assert lane.active and lane.active.listen
    control = lane.active.listen
    arm = {"slot": "job #1", "room": "first", "url": URL, "seconds": 5}

    def listen(**fields):
        control((URL,), {**arm, **fields})

    listen()
    first = relay.call_args.kwargs["on_data"]
    expiry = lane.bells.slots["job #1"].expiry
    listen(seconds=60, message="Check the build log.")
    renewed = lane.bells.slots["job #1"].expiry
    assert expiry and expiry.cancelled()
    assert renewed and renewed.when() > expiry.when()
    listen(slot="duplicate")
    listen(url=URL + "other")
    listen(seconds=True)
    listen(seconds=-1)
    listen(message=" ")
    relay.assert_called_once()

    listen(slot="second", room="second", message="!stop")
    second = relay.call_args.kwargs["on_data"]
    listen(slot="third", room="third")
    third = relay.call_args.kwargs["on_data"]
    second([b"1"])
    third([b"1"])
    first([b"1"])
    await asyncio.sleep(0)
    control((URL,), {"slot": "third", "action": "off"})
    release(busy)
    for message in ("!stop", "Check the build log."):
        wake = await event()
        assert wake["message"] == "[Rendezqueue wake] " + message
        release(wake)
    await worker(lane)
    assert not lane.bells.slots


async def test_burst_waits_for_idle_and_cannot_rearm_itself(harness, monkeypatch):
    root, _, client, event, release = harness
    lane, ring, _ = await listen(harness, monkeypatch)
    await submit(client, ARM, 2)
    await submit(client, "first", 3)
    held = await event()
    await submit(client, "followup", 4)
    for _ in range(100):
        ring([b"1"])
    await asyncio.sleep(0)
    assert lane.bells.next_pending() and len(lane.queue) == 2
    release(held)
    followup = await event()
    assert followup["message"] == "followup"
    release(followup)
    wake = await event()
    assert wake["message"].startswith("[Rendezqueue wake]") and wake["session"] == "x"
    assert not lane.bells.slots and lane.alarm.wake_count == 0
    ring([b"1"])
    release(wake)
    await worker(lane)
    assert not lane.bells.slots and lane.alarm.timer is not None
    assert not (root / "y/starts").exists()
    assert len((root / "x/starts").read_text().splitlines()) == 3


async def test_only_the_expected_byte_can_wake(harness, monkeypatch):
    root, _, _, _, _ = harness
    lane, ring, _ = await listen(harness, monkeypatch)
    ring([b"!wake until 15:00PST"])
    await asyncio.sleep(0)
    assert not lane.bells.slots and lane.alarm is None and lane.task.done()
    assert not (root / "x/starts").exists()


@pytest.mark.parametrize("cancel", ["stop", "trash", "expire", "replace", "close"])
async def test_late_delivery_cannot_revive_listener(harness, monkeypatch, cancel):
    root, _, client, _, _ = harness
    lane, ring, path = await listen(harness, monkeypatch)
    bell = lane.bells.slots[".example"]
    if cancel == "stop":
        await submit(client, "!stop", 2)
    elif cancel == "trash":
        assert (await client.post("/sessions/x/trash")).status_code == 200
        assert (await client.delete("/sessions/x/trash")).status_code == 200
    elif cancel == "expire":
        now = asyncio.get_running_loop().time
        monkeypatch.setattr(asyncio.get_running_loop(), "time", lambda: now() + 1801)
        await asyncio.sleep(0)
    elif cancel == "replace":
        path.write_text("{}")
    else:
        await main.get_delivery_owner().close()
    ring([b"1"])
    await asyncio.sleep(0)
    assert not lane.bells.slots
    assert bell.expiry.cancelled()
    assert not (root / "x/starts").exists()
