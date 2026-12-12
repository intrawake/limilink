# Wake alarm

Use the alarm for an agreed task that should continue even if Pi ends a turn early.

- `!wake until 15:00PST` arms this conversation until 3 p.m. PST today.
- `!wake from 15:00PST until 2026-12-12T16:00PST` sets a start and an end. A short task description after the deadline is optional; otherwise Pi uses the task already agreed in the conversation.
- `!wake` shows the window and remaining wakes. `!wake snooze 15` defers the next wake by at least 15 seconds without extending the window.
- `!wake off` disarms without stopping the current turn. `!stop` disarms and stops the current turn.

Each time is an ISO time or date-time with an explicit offset (such as `-08:00` or `Z` for UTC). `PST` is shorthand for the fixed offset `-08:00`. Without a date, the time means today at the written offset. Past deadlines are rejected; write the date to schedule tomorrow.

After two idle minutes, Limilink starts a new Pi turn with a labelled reminder. Each wake uses a model turn, with at most four per arm. Work already in progress and queued messages take priority. The reminder adds no permissions and does not resend past messages. Pi can use its `wake` tool to snooze or mark the task done.

Closing the tab or ending a Pi turn leaves the alarm armed. A service restart, execution failure, session trash, or delivery uncertainty disarms it. Undoing trash or recovering a paused session does not re-arm it. Expiry prevents new wakes; it does not interrupt work already running. Missed wakes are not replayed.
