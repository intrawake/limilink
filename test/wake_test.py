"""Session alarms start fresh turns; they are never queued steering messages."""

import asyncio
from datetime import UTC, datetime, timedelta
import json
import os

import pytest

import wake as wake_alarm
import main
from delivery import lock_file
from test.delivery_test import harness as harness, submit
from test.pi_rpc_fixture import SETTLED, assistant, pi_process


pytestmark = pytest.mark.asyncio
END = (datetime.now(UTC) + timedelta(minutes=30)).isoformat(timespec="seconds")
ARM = f"!wake until {END} Check the local report"


def timer_for(lane):
    assert lane.alarm is not None and lane.alarm.timer is not None
    return lane.alarm.timer


async def worker(lane):
    async with asyncio.timeout(10):
        await asyncio.shield(lane.task)


async def test_automatic_turns_wait_for_idle_and_stop_at_deadline(harness, monkeypatch):
    root, _, client, event, release = harness
    await submit(client, "write the report", 1)
    held = await event()
    lane = main.get_delivery_owner().lane("x")
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 0)
    arm = await submit(client, ARM, 2)
    assert arm["state"] == "succeeded"
    assert lane.alarm is not None and lane.alarm.timer is None
    await submit(client, "!model revised", 3)
    await submit(client, "my followup", 4)
    release(held)
    followup = await event()
    assert followup["message"] == "my followup"
    assert lane.alarm.timer is None
    release(followup)
    for number in range(1, 6):
        wake = await event()
        assert wake["session"] == "x" and wake["model"] == "revised"
        assert wake["message"].startswith(f"[Automatic wake {number}]")
        assert wake["message"].endswith("Task: Check the local report")
        assert lane.alarm.timer is None
        if number == 5:
            # Expiry prevents another turn without interrupting this one.
            monkeypatch.setattr(
                wake_alarm, "wall_now", lambda: datetime.fromisoformat(END)
            )
        release(wake)
    await worker(lane)
    assert lane.alarm is None
    records = (await client.get("/sessions/x/operations")).json()["operations"]
    assert len(records) == 9 and all(op["state"] == "succeeded" for op in records)
    history = json.loads((root / "x/chat_history.json").read_text())
    # Immediate controls can precede an older prompt's RPC acknowledgement.
    # Every admitted message still appears under its own ID, exactly once.
    assert sorted(
        (item["request_id"], item["content"])
        for item in history
        if item["role"] == "user"
    ) == sorted((op["id"], op["message"]) for op in records)
    assert not (root / "y/starts").exists()


async def test_wall_window_uses_today_in_the_written_timezone(harness, monkeypatch):
    root, _, client, _, _ = harness
    # It is already Sunday in UTC but still Saturday on the Pacific clock.
    wall = datetime(2026, 12, 13, 0, 30, tzinfo=UTC)
    monkeypatch.setattr(wake_alarm, "wall_now", lambda: wall)
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 0)
    lane = main.get_delivery_owner().lane("x")
    past = await submit(client, "!wake until 15:00-08:00", 1)
    assert "deadline has passed" in past["outcome"]["body"]["reply"]
    assert lane.alarm is None

    arm = await submit(client, "!wake from 17:00PST until 2026-12-12T18:00PST", 2)
    assert "From 2026-12-12T17:00:00-08:00" in arm["outcome"]["body"]["reply"]
    assert "Until 2026-12-12T18:00:00-08:00" in arm["outcome"]["body"]["reply"]
    wait = timer_for(lane).when() - asyncio.get_running_loop().time()
    assert 29 * 60 < wait <= 30 * 60
    assert not (root / "x/starts").exists()


async def test_status_snooze_off_replay_and_no_resume_after_restart(harness):
    root, _, client, _, _ = harness
    arm = await submit(client, ARM, 1)
    owner = main.get_delivery_owner()
    lane = owner.lane("x")
    original = timer_for(lane)
    assert lane.alarm is not None
    deadline = lane.alarm.deadline
    status = await submit(client, "!wake", 2)
    reply = status["outcome"]["body"]["reply"]
    assert f"Until {END}" in reply and "Next wake in" in reply
    assert "wakes remaining" not in reply
    assert lane.alarm.timer is original
    clock = asyncio.get_running_loop().time
    before = clock()
    await submit(client, "!wake snooze 15", 3)
    assert original.cancelled()
    assert before + 15 <= lane.alarm.not_before <= clock() + 15
    assert lane.alarm.deadline == deadline
    await submit(client, "!wake off", 4)
    replay = await client.post(
        "/sessions/x/operations", json={"request_id": arm["id"], "message": ARM}
    )
    assert replay.status_code == 200 and lane.alarm is None
    await main.run_notifyme_task("x", ARM)
    assert lane.alarm is None
    await submit(client, ARM, 5)
    timer = timer_for(lane)
    await owner.close()
    assert timer.cancelled()
    status = await submit(client, "!wake", 6)
    assert status["outcome"]["body"]["reply"] == "Wake alarm: off."
    assert not (root / "x/starts").exists()


async def test_status_does_not_delay_a_due_wake(harness, monkeypatch):
    _, _, client, event, release = harness
    owner = main.get_delivery_owner()
    run = owner.work
    reserved, proceed = asyncio.Event(), asyncio.Event()

    async def hold_due_wake(sid, lane, wake=None):
        if wake is not None:
            reserved.set()
            await proceed.wait()
        await run(sid, lane, wake)

    monkeypatch.setattr(owner, "work", hold_due_wake)
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 0)
    await submit(client, ARM, 1)
    await asyncio.wait_for(reserved.wait(), 5)
    # If a status query incorrectly restarts the idle delay, the reserved wake is lost.
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 120)
    await submit(client, "!wake", 2)
    proceed.set()
    started = await event()
    assert started["message"].startswith("[Automatic wake 1]")
    await submit(client, "!wake off", 3)
    release(started)
    await worker(owner.lane("x"))


async def test_stop_and_session_trash_disarm_even_if_undone(harness):
    root, _, client, _, _ = harness
    await submit(client, ARM, 1)
    lane = main.get_delivery_owner().lane("x")
    timer = timer_for(lane)
    await submit(client, "!stop", 2)
    assert timer.cancelled() and lane.alarm is None
    await submit(client, ARM, 3)
    timer = timer_for(lane)
    assert (await client.post("/sessions/x/trash")).status_code == 200
    assert (await client.delete("/sessions/x/trash")).status_code == 200
    assert timer.cancelled() and lane.alarm is None
    assert not (root / "x/starts").exists()


async def test_pi_can_delay_or_finish_but_not_extend_an_arm(harness, monkeypatch):
    _, _, client, _, _ = harness
    await submit(client, ARM, 1)
    lane = main.get_delivery_owner().lane("x")
    assert lane.alarm is not None
    deadline = lane.alarm.deadline
    actions = iter([{"action": "snooze", "seconds": 900}, {"action": "done"}])

    async def pi(*args, **kwargs):
        assert any(arg.endswith("/wake.mjs") for arg in args)
        return pi_process(
            {
                "type": "entry_appended",
                "entry": {
                    "type": "custom",
                    "customType": "limilink.wake",
                    "data": next(actions),
                },
            },
            assistant("Checked"),
            SETTLED,
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", pi)
    before = asyncio.get_running_loop().time()
    await submit(client, "look at the job", 2)
    await worker(lane)
    assert lane.alarm.deadline == deadline
    assert timer_for(lane).when() == lane.alarm.not_before
    assert lane.alarm.not_before >= before + 900
    await submit(client, "is it complete?", 3)
    await worker(lane)
    assert lane.alarm is None


async def test_wake_refuses_unowned_fence_without_waiting(harness, monkeypatch):
    root, _, client, _, _ = harness
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 0)
    owner = main.get_delivery_owner()
    arm, _ = await main.admit_chat_operation("x", "a" * 32, ARM)
    assert arm["state"] == "succeeded"
    lane = owner.lane("x")
    fence = lock_file(root / ".execution-x")
    assert fence is not None
    try:
        async with asyncio.timeout(5):
            while lane.alarm is not None:
                await asyncio.sleep(0.5)
        assert not (root / "x/starts").exists() and not lane.queue
        assert (
            len((await client.get("/sessions/x/operations")).json()["operations"]) == 1
        )
    finally:
        os.close(fence)


async def test_loss_of_pi_does_not_schedule_a_retry(harness):
    _, _, client, event, release = harness
    await submit(client, ARM, 1)
    lane = main.get_delivery_owner().lane("x")
    await submit(client, "fail", 2)
    release(await event())
    await worker(lane)
    assert lane.paused and lane.alarm is None


@pytest.mark.parametrize("interruption", ["expired", "off", "human"])
async def test_last_check_before_prompting_pi(harness, monkeypatch, interruption):
    root, _, client, event, release = harness
    launching = asyncio.Event()
    proceed = asyncio.Event()
    spawn = asyncio.create_subprocess_exec

    async def delayed(*args, **kwargs):
        launching.set()
        await proceed.wait()
        return await spawn(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed)
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 0)
    await submit(client, ARM, 1)
    await asyncio.wait_for(launching.wait(), 10)
    lane = main.get_delivery_owner().lane("x")
    monkeypatch.setattr(wake_alarm, "IDLE_SECONDS", 120)
    assert lane.alarm is not None
    if interruption == "expired":
        lane.alarm.deadline = datetime.now(UTC)
    elif interruption == "off":
        await submit(client, "!wake off", 2)
    else:
        await submit(client, "human", 2)
    proceed.set()
    if interruption == "human":
        first = await event()
        assert first["message"] == "human"
        release(first)
    await worker(lane)
    if interruption == "human":
        assert lane.alarm.wake_count == 0 and lane.alarm.timer is not None
    else:
        assert lane.alarm is None and not (root / "x/starts").exists()
