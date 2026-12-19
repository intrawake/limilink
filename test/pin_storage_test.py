"""The local shelf owns identity and lifetime; only payloads live on the mount."""

import asyncio
import threading
import time

import pytest
from starlette.requests import Request

import main
import pin_storage
from test.delivery_test import harness as harness
from test.media_test import PNG, upload, wav


@pytest.mark.asyncio
async def test_mixed_shelf_preserves_urls_and_only_publishes_explicit_uploads(
    harness, tmp_path
):
    root, cfg, client, _, _ = harness
    old = (await upload(client)).json()["media"]
    await main.get_delivery_owner().close()
    pins = tmp_path / "pins"
    pins.mkdir()
    cfg["pin_dirpath"] = str(pins)
    unrelated = pins / "unlisted.txt"
    unrelated.write_bytes(b"not a pin")
    data = wav()
    response = await upload(client, data, "audio.wav", 2)
    assert response.status_code == 201
    item = response.json()["media"]
    assert str(pins) not in response.text
    folder = pins / "x" / item["id"]
    assert [file.read_bytes() for file in folder.iterdir()] == [data]
    assert not (root / "x/.media" / item["id"] / "data").exists()
    assert (await upload(client, data, "audio.wav", 2)).status_code == 200
    assert (await upload(client, PNG, number=2)).status_code == 409
    assert not pin_storage.collect(root, pins)
    assert len(list(folder.iterdir())) == 1
    await main.get_delivery_owner().close()
    assert (await client.get("/sessions/x/media")).json()["media"] == [old, item]
    assert (await client.get(old["url"])).content == PNG
    part = await client.get(item["url"], headers={"Range": "bytes=2-15"})
    assert part.status_code == 206 and part.content == data[2:16]
    assert (await client.delete("/sessions/x")).status_code == 200
    assert not pin_storage.collect(root, pins)
    assert list(pins.iterdir()) == [unrelated]


@pytest.mark.asyncio
async def test_cleanup_defers_for_stream_and_unavailable_mount(harness, tmp_path):
    root, cfg, client, _, _ = harness
    pins = tmp_path / "pins"
    cfg["pin_dirpath"] = str(pins)
    assert (await upload(client)).status_code == 507
    assert (
        not pins.exists()
        and not (await client.get("/sessions/x/media")).json()["media"]
    )
    pins.mkdir()
    item = (await upload(client)).json()["media"]
    path = "/sessions/x/media/" + item["id"]
    scope = {
        "type": "http",
        "method": "GET",
        "headers": [],
        "asgi": {"spec_version": "2.4"},
    }
    response = await main.get_media_store().serve(
        "x", item["id"], Request(scope), False
    )
    try:
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(item["url"])).status_code == 404
        assert (await client.post(path + "/restore")).status_code == 204
        assert (await client.get(item["url"])).content == PNG
        assert (await client.delete(path)).status_code == 204
        assert (
            await client.post(
                "/sessions/x/media/trash/empty", json={"ids": [item["id"]]}
            )
        ).status_code == 204
        assert pin_storage.collect(root, pins)
        assert b"".join([part async for part in response.body_iterator]) == PNG
    finally:
        response.ownership.close()
    offline = pins.rename(tmp_path / "offline")
    assert pin_storage.collect(root, pins)
    offline.rename(pins)
    assert not pin_storage.collect(root, pins)
    assert not list(pins.iterdir())
    assert (await upload(client)).status_code == 410


@pytest.mark.asyncio
async def test_session_undo_and_expiry_reclaim_active_and_trashed_pins(
    harness, tmp_path
):
    root, cfg, client, _, _ = harness
    pins = tmp_path / "pins"
    pins.mkdir()
    cfg["pin_dirpath"] = str(pins)
    first = (await upload(client)).json()["media"]
    second = (await upload(client, number=2)).json()["media"]
    assert (await client.delete("/sessions/x/media/" + second["id"])).status_code == 204
    assert (await client.post("/sessions/x/trash")).status_code == 200
    assert not pin_storage.collect(root, pins)
    assert (await client.delete("/sessions/x/trash")).status_code == 200
    assert (await client.get(first["url"])).content == PNG
    assert (await client.post("/sessions/x/trash")).status_code == 200
    assert main.expire_session_trash(root, lambda _: False, time.time() + 120) == ["x"]
    assert not pin_storage.collect(root, pins)
    assert not list(pins.iterdir())


@pytest.mark.asyncio
async def test_blocked_upload_does_not_block_chat_or_commit_after_trash(
    harness, tmp_path, monkeypatch
):
    root, cfg, client, _, _ = harness
    pins = tmp_path / "pins"
    pins.mkdir()
    cfg["pin_dirpath"] = str(pins)
    entered, release = threading.Event(), threading.Event()
    original = pin_storage.open_blob

    def slow(*args):
        fd = original(*args)
        entered.set()
        assert release.wait(5)
        return fd

    monkeypatch.setattr(pin_storage, "open_blob", slow)
    task = asyncio.create_task(upload(client))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        assert (await client.get("/sessions/y/history")).status_code == 200
        assert (await client.post("/sessions/x/trash")).status_code == 200
    finally:
        release.set()
    assert (await task).status_code == 409
    assert not pin_storage.collect(root, pins)
    assert not list(pins.iterdir())
