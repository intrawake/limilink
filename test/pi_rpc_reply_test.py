from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from main import app
from test.pi_rpc_fixture import SETTLED, assistant, pi_process


NOTICE = {
    "type": "message_end",
    "message": {"role": "custom", "content": "PRIVATE child notice"},
}


def send(*events):
    with (
        patch("main.asyncio.create_subprocess_exec", return_value=pi_process(*events)),
        TestClient(app) as client,
    ):
        result = client.post("/chat", json={"session_id": "reply", "message": "Help"})
        history = client.get("/sessions/reply/history").json()["history"]
    return result, history


def test_final_reply_survives_child_notice_and_excludes_thinking():
    result, history = send(
        assistant(
            "Both children finished.\u2028Done.",
            blocks=[{"type": "thinking", "thinking": "PRIVATE thought"}],
        ),
        SETTLED,
        NOTICE,
    )
    assert result.status_code == 200
    assert result.json()["reply"] == "Both children finished.\u2028Done."
    assert [item["content"] for item in history] == ["Help", result.json()["reply"]]


@pytest.mark.parametrize(
    "error_message,status",
    [
        ("429 Rate limit exceeded", 429),
        ("Authentication failed", 401),
        ("Provider failed", 500),
    ],
)
def test_provider_error_preserves_rate_and_auth_classification(error_message, status):
    result, _ = send(assistant(reason="error", errorMessage=error_message), SETTLED)
    assert result.status_code == status
    assert error_message in result.json()["detail"]


def test_chat_does_not_claim_success_on_custom_output_alone():
    result, history = send(NOTICE, SETTLED)
    assert result.status_code == 500
    assert all("PRIVATE child" not in row["content"] for row in history)
