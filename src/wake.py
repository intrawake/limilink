"""A bounded, in-memory reminder for one conversation. Never restore from history."""

import asyncio
from datetime import UTC, datetime, time
import math
import re


IDLE_SECONDS = 120
MAX_WAKES = 4
MAX_SNOOZE_SECONDS = 7200
USAGE = (
    "Use !wake [from <time>] until <time> [task], !wake snooze <seconds>, "
    "or !wake off. Example: !wake until 15:00PST"
)
WINDOW = re.compile(r"(?:from\s+(\S+)\s+)?until\s+(\S+)(?:\s+(.*))?", re.S)


def is_control(message):
    return message.split(maxsplit=1)[:1] == ["!wake"]


def wall_now():
    return datetime.now(UTC)


def clock_at(value, now):
    if value.endswith("PST"):
        value = value.removesuffix("PST") + "-08:00"
    clock = datetime.fromisoformat(value) if "T" in value else time.fromisoformat(value)
    if clock.tzinfo is None:
        raise ValueError("Expected time with an explicit UTC offset")
    if isinstance(clock, datetime):
        return clock
    return datetime.combine(now.astimezone(clock.tzinfo).date(), clock)


class Alarm:
    def __init__(self, task: str, starts: datetime | None, deadline: datetime):
        self.task = task
        self.starts = starts
        self.deadline = deadline
        self.not_before = 0.0
        self.remaining = MAX_WAKES
        self.timer: asyncio.TimerHandle | None = None

    def unschedule(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def control(self, data):
        # The RPC tool only affects the particular arm bound to its Pi process.
        if not isinstance(data, dict):
            return
        seconds = data.get("seconds")
        if data.get("action") == "done":
            self.remaining = 0
        elif (
            data.get("action") == "snooze"
            and type(seconds) is int
            and 1 <= seconds <= MAX_SNOOZE_SECONDS
        ):
            self.not_before = max(
                self.not_before, asyncio.get_running_loop().time() + seconds
            )
        else:
            return
        self.unschedule()

    def bounds(self, now):
        # Convert wall-clock bounds to the event loop's clock at each decision.
        wall = wall_now()
        opened = (
            now if self.starts is None else now + (self.starts - wall).total_seconds()
        )
        return max(opened, self.not_before), now + (
            self.deadline - wall
        ).total_seconds()

    def eligible(self, now):
        opened, deadline = self.bounds(now)
        return opened <= now < deadline

    def reminder(self):
        number = MAX_WAKES - self.remaining + 1
        task = f"\nTask: {self.task}" if self.task else ""
        return (
            f"[Automatic wake {number}/{MAX_WAKES}] Check current progress, "
            "including any work still running. Continue only the agreed task, within "
            "existing permissions and limits. Do not repeat completed work. Snooze "
            "while waiting, or disarm when finished, blocked on approval, or there's "
            f"no clear task to continue.{task}"
        )

    def status(self, now):
        opened, deadline = self.bounds(now)
        due = self.timer.when() if self.timer else max(opened, now + IDLE_SECONDS)
        window = f"Until {self.deadline.isoformat()}"
        if self.starts is not None:
            window = f"From {self.starts.isoformat()} · {window}"
        if due >= deadline:
            next_wake = "No further wake before expiry."
        elif self.timer is not None:
            next_wake = f"Next wake in {math.ceil(max(0, due - now))}s if still idle."
        else:
            next_wake = f"Wake after {IDLE_SECONDS}s idle, within the window."
        label = f"Wake alarm: {self.task}" if self.task else "Wake alarm: armed"
        return f"{label}\n{window} · {self.remaining} wakes remaining. {next_wake}"


def command(lane, message, now):
    parts = message.split(maxsplit=1)
    args = parts[1].strip() if len(parts) == 2 else ""
    wall = wall_now()
    if args == "off":
        lane.disarm_alarm()
    elif snooze := re.fullmatch(r"snooze\s+([0-9]{1,4})", args):
        seconds = int(snooze[1])
        if not 1 <= seconds <= MAX_SNOOZE_SECONDS:
            return f"Snooze for 1–{MAX_SNOOZE_SECONDS} seconds."
        if lane.alarm:
            lane.alarm.control({"action": "snooze", "seconds": seconds})
    elif args:
        match = WINDOW.fullmatch(args)
        if not match:
            return USAGE
        start_arg, deadline_arg, task = match.groups()
        task = (task or "").strip()
        if len(task) > 500:
            return "Use a task description of at most 500 characters."
        try:
            starts = clock_at(start_arg, wall) if start_arg else None
            deadline = clock_at(deadline_arg, wall)
        except (ValueError, OverflowError):
            return "Use a time like 15:00PST or 2026-12-12T16:00-08:00."
        if deadline <= wall:
            return "The deadline has passed. Give a future time or include a date."
        if starts is not None and starts >= deadline:
            return "The start must be before the deadline."
        lane.disarm_alarm()
        lane.alarm = Alarm(task, starts, deadline)
    if lane.alarm and (lane.alarm.deadline <= wall or not lane.alarm.remaining):
        lane.disarm_alarm()
    return lane.alarm.status(now) if lane.alarm else "Wake alarm: off."
