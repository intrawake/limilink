"""A destination survives replacement. Delivery identities do not cross it."""

import asyncio
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import main
import session_layout as layout
from test.pi_rpc_fixture import pi_reply


@pytest.fixture
def inbox(tmp_path, test_sessions_dir, monkeypatch):
    config = tmp_path / "config.sxpb"
    config.write_text(
        "(agent_by_alias () (other (harness pi)) (reader (harness pi) (model test-model)))\n"
        '(session_by_name () (inbox (agent reader) (title "For review") '
        '(instruction "Review incoming requests.")))\n'
    )
    monkeypatch.setenv("LIMILINK_CONFIG", str(config))
    return Path(test_sessions_dir)


def resolve(client):
    response = client.get("/named-sessions/inbox")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["name"] == "inbox"
    return response.json()["session_id"]


def test_destination_survives_restart_rename_and_undo_then_gets_fresh_context(inbox):
    with TestClient(main.app) as client:
        sid = resolve(client)
        assert client.get("/named-sessions/unknown").status_code == 404
        assert client.get("/session-sidebar").json()["sessions"] == [
            {"id": sid, "name": "inbox", "title": "For review"}
        ]
        assert client.patch(
            f"/sessions/{sid}/title", json={"title": "Changed"}
        ).is_success
        (inbox / sid / "chat_history.json").write_text(
            '[{"role":"user","content":"old"}]'
        )
        pin = f"/sessions/{sid}/media/{'a' * 32}"
        assert client.put(
            f"{pin}?filename=note.txt&allow_file=true", content=b"old pin"
        ).is_success
        assert client.post(f"/sessions/{sid}/trash").is_success
        assert client.get("/named-sessions/inbox").status_code == 409
    with TestClient(main.app) as client:
        assert client.portal is not None
        assert client.get("/sessions").json()["sessions"] == [sid]
        assert client.delete(f"/sessions/{sid}/trash").is_success
        assert resolve(client) == sid
        assert client.get(f"{pin}/content").content == b"old pin"
        assert (
            client.get("/session-sidebar").json()["sessions"][0]["title"] == "Changed"
        )
        with main.session_admission(inbox, sid):
            layout.queue_session_trash(inbox, sid, now=1)
            client.portal.call(main.maintain_sessions)
            assert client.get("/named-sessions/inbox").status_code == 409
        client.portal.call(main.maintain_sessions)
        fresh = resolve(client)
        assert fresh != sid and not (inbox / sid).exists()
        assert client.get("/sessions").json()["sessions"] == [fresh]
        assert (inbox / fresh / ".agent_type").read_text() == "reader"
        assert (inbox / fresh / ".model").read_text() == "test-model"
        assert not (inbox / fresh / "chat_history.json").exists()
        assert client.get(f"{pin}/content").status_code == 404
        shelf = client.get(f"/sessions/{fresh}/media").json()
        assert not shelf["media"] and not shelf["trash"]
        assert (
            client.post(
                "/chat", json={"session_id": sid, "message": "stale"}
            ).status_code
            == 409
        )
        with patch(
            "main.asyncio.create_subprocess_exec", return_value=pi_reply("ok")
        ) as start:
            response = client.post(
                "/chat", json={"session_id": fresh, "message": "new"}
            )
            assert response.json()["reply"] == "ok"
            assert not any(
                "Review incoming requests." in arg for arg in start.call_args.args
            )
            prompt = json.loads(start.return_value.stdin.write.call_args.args[0])
            assert prompt["message"] == "new"
        assert client.delete(f"/sessions/{fresh}").is_success
        client.portal.call(main.maintain_sessions)
        assert resolve(client) not in {sid, fresh}


@pytest.mark.asyncio
async def test_racing_provisioners_and_unpublished_binding_do_not_duplicate(inbox):
    reserved = "session_abc01234"
    (inbox / ".session-layout.json").write_text(
        json.dumps({"titles": {}, "order": [], "names": {"inbox": reserved}})
    )
    await asyncio.gather(main.maintain_sessions(), main.maintain_sessions())
    sid = layout.session_bindings(inbox)["inbox"]
    assert sid != reserved
    assert [path.name for path in inbox.iterdir() if path.is_dir()] == [sid]
    assert (inbox / sid / ".initialized").is_file()


def test_ambiguous_bindings_do_not_create_or_route_a_session(inbox):
    path = inbox / ".session-layout.json"
    names = {"inbox": "session_abc01234", "other": "session_abc01234"}
    original = json.dumps({"titles": {}, "order": [], "names": names})
    path.write_text(original)
    with TestClient(main.app) as client:
        assert client.get("/named-sessions/inbox").status_code == 503
        assert client.get("/sessions").json()["sessions"] == []
    assert path.read_text() == original


def test_unconfigured_name_stops_resolving_without_deleting_chat(inbox):
    with TestClient(main.app) as client:
        sid = resolve(client)
        assert client.portal is not None
        with patch("main.load_config", return_value=({}, "")):
            assert client.get("/named-sessions/inbox").status_code == 404
            assert client.get("/session-sidebar").json()["sessions"] == [
                {"id": sid, "title": sid}
            ]
            assert client.delete(f"/sessions/{sid}").is_success
            client.portal.call(main.maintain_sessions)
            assert not layout.list_session_details(inbox)
