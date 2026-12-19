"""Trash preserves copies until explicitly emptied."""

import asyncio

import pytest
from starlette.requests import Request

import main
import session_media as media
from test.delivery_test import harness as harness
from test.media_test import PNG, upload


@pytest.mark.asyncio
async def test_trash_and_restore_survive_restart_without_touching_original(
    harness, tmp_path
):
    root, cfg, client, event, release = harness
    source = tmp_path / "original.png"
    source.write_bytes(PNG)
    item = (await upload(client, source.read_bytes())).json()["media"]
    path = "/sessions/x/media/" + item["id"]
    before = (await client.get("/sessions/x/media")).json()
    assert (await client.delete(path.replace("/x/", "/y/"))).status_code == 404
    assert (await client.get(item["url"])).content == PNG
    response = await client.delete(path)
    assert response.status_code == 204 and response.content == b""
    assert response.headers["cache-control"] == "private, no-store"
    assert source.read_bytes() == PNG
    assert not (root / "x/.media" / item["id"]).exists()
    after = (await client.get("/sessions/x/media")).json()
    assert after["media"] == [] and after["trash"] == [item]
    assert after["revision"] != before["revision"]
    for url in (path, item["url"], item["download_url"]):
        assert (await client.get(url)).status_code == 404
    assert (await client.delete(path)).status_code == 204
    owner = main.delivery_owners.pop(str(root.resolve()))
    await owner.close()
    assert (await client.get("/sessions/x/media")).json()["trash"] == [item]
    assert (await upload(client)).status_code == 409
    assert (await client.post(path + "/restore")).status_code == 204
    assert (await client.get(path)).json()["media"] == item
    assert (await client.get(item["url"])).content == PNG
    assert not (root / "x/chat_history.json").exists()


@pytest.mark.asyncio
async def test_bulk_trash_respects_new_stars_and_only_moves_reviewed_pins(harness):
    root, _, client, *_ = harness
    base = "/sessions/x/media"
    keep, remove = [
        (await upload(client, number=i)).json()["media"]["id"] for i in (1, 2)
    ]
    before = (await client.get(base)).json()
    star = f"{base}/{keep}/star"
    for _ in range(2):
        assert (await client.put(star + "?starred=true")).status_code == 204
    await main.delivery_owners.pop(str(root.resolve())).close()
    changed = (await client.get(base, params={"revision": before["revision"]})).json()
    assert {p["id"] for p in changed["media"] if p["starred"]} == {keep}
    later = (await upload(client, number=3)).json()["media"]["id"]
    reviewed = {"ids": [p["id"] for p in before["media"]]}
    for _ in range(2):
        assert (
            await client.post(base + "/trash/unstarred", json=reviewed)
        ).status_code == 204
    shelf = (await client.get(base)).json()
    assert {p["id"] for p in shelf["media"]} == {keep, later}
    assert [p["id"] for p in shelf["trash"]] == [remove]
    assert (await client.delete(f"{base}/{keep}")).status_code == 204
    assert (await client.post(f"{base}/{keep}/restore")).status_code == 204
    assert (await client.get(f"{base}/{keep}")).json()["media"]["starred"]
    assert (await client.put(star + "?starred=false")).status_code == 204
    assert (await client.get(f"{base}/{keep}")).json()["media"]["starred"] is False


@pytest.mark.asyncio
async def test_only_emptying_trash_frees_shelf_quota(harness, monkeypatch):
    root, cfg, client, event, release = harness
    monkeypatch.setattr(media, "MAX_ITEMS", 1)
    monkeypatch.setattr(media, "MAX_SESSION_BYTES", len(PNG))
    item = (await upload(client)).json()["media"]
    assert (await upload(client, number=2)).status_code == 409
    assert (await client.delete("/sessions/x/media/" + item["id"])).status_code == 204
    assert (await upload(client, number=2)).status_code == 409
    assert (
        await client.post("/sessions/x/media/trash/empty", json={"ids": [item["id"]]})
    ).status_code == 204
    assert not (root / "x/.media" / (".removed-" + item["id"]) / "data").exists()
    assert (await upload(client, number=2)).status_code == 201


@pytest.mark.asyncio
async def test_open_stream_finishes_after_pin_is_purged(harness):
    root, cfg, client, event, release = harness
    item = (await upload(client)).json()["media"]
    scope = {
        "type": "http",
        "method": "GET",
        "headers": [],
        "asgi": {"spec_version": "2.4"},
    }
    response = main.get_media_store().content("x", item["id"], Request(scope))
    assert (await client.delete("/sessions/x/media/" + item["id"])).status_code == 204
    assert (
        await client.post("/sessions/x/media/trash/empty", json={"ids": [item["id"]]})
    ).status_code == 204
    body = []

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            body.append(message["body"])

    await response(scope, receive, send)
    assert b"".join(body) == PNG


@pytest.mark.asyncio
async def test_inflight_replay_cannot_resurrect_removed_pin(harness):
    root, cfg, client, event, release = harness
    item = (await upload(client)).json()["media"]
    ready, gate = asyncio.Event(), asyncio.Event()

    async def body():
        yield PNG[:20]
        ready.set()
        await gate.wait()
        yield PNG[20:]

    path = "/sessions/x/media/" + item["id"]
    pending = asyncio.create_task(
        client.put(path + "?filename=picture.png", content=body())
    )
    await ready.wait()
    assert (await client.delete(path)).status_code == 204
    assert (
        await client.post("/sessions/x/media/trash/empty", json={"ids": [item["id"]]})
    ).status_code == 204
    gate.set()
    assert (await pending).status_code == 410
    assert (await client.get("/sessions/x/media")).json()["media"] == []


@pytest.mark.asyncio
async def test_empty_only_clears_reviewed_trash(harness):
    _, _, client, _, _ = harness
    first = (await upload(client)).json()["media"]["id"]
    later = (await upload(client, number=2)).json()["media"]["id"]
    other = (await upload(client, sid="y")).json()["media"]["id"]
    base = "/sessions/x/media"
    await client.delete(f"{base}/{first}")
    reviewed = [item["id"] for item in (await client.get(base)).json()["trash"]]
    await client.delete(f"{base}/{later}")
    await client.delete(f"/sessions/y/media/{other}")
    # A pin restored by another browser cannot be purged from a stale view.
    await client.post(f"{base}/{first}/restore")
    assert (
        await client.post(base + "/trash/empty", json={"ids": reviewed})
    ).status_code == 409
    assert (await client.get(f"{base}/{first}")).status_code == 200
    await client.delete(f"{base}/{first}")
    assert (
        await client.post(base + "/trash/empty", json={"ids": reviewed})
    ).status_code == 204
    assert [item["id"] for item in (await client.get(base)).json()["trash"]] == [later]
    assert [
        item["id"] for item in (await client.get("/sessions/y/media")).json()["trash"]
    ] == [other]


@pytest.mark.asyncio
async def test_removal_refuses_symlinked_publication(harness, tmp_path):
    root, cfg, client, event, release = harness
    item = (await upload(client)).json()["media"]
    directory = root / "x/.media" / item["id"]
    saved = tmp_path / "saved"
    directory.rename(saved)
    directory.symlink_to(saved, target_is_directory=True)
    assert (await client.delete("/sessions/x/media/" + item["id"])).status_code == 409
    assert (saved / "data").read_bytes() == PNG
