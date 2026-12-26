# Wake alarm

Use the alarm for an agreed task that should continue even if Pi ends a turn early.

- `!wake until 15:00PST` arms this conversation until 3 p.m. PST today.
- `!wake from 15:00PST until 2026-12-12T16:00PST` sets a start and an end. A short task description after the deadline is optional; otherwise Pi uses the task already agreed in the conversation.
- `!wake` shows the window and when the next wake is due. `!wake snooze 15` defers the next wake by at least 15 seconds without extending the window.
- `!wake off` disarms without stopping the current turn. `!stop` disarms and stops the current turn.

Each time is an ISO time or date-time with an explicit offset (such as `-08:00` or `Z` for UTC). `PST` is shorthand for the fixed offset `-08:00`. Without a date, the time means today at the written offset. Past deadlines are rejected; write the date to schedule tomorrow.

After two idle minutes, Limilink starts a new Pi turn with a labelled reminder. Each wake uses a model turn. There is no count limit: the alarm can repeat after each idle interval until the deadline or until disarmed. Work already in progress and queued messages take priority. The reminder adds no permissions and does not resend past messages. Pi can use its `wake` tool to snooze or mark the task done.

Closing the tab or ending a Pi turn leaves the alarm armed. A service restart, execution failure, session trash, or delivery uncertainty disarms it. Undoing trash or recovering a paused session does not re-arm it. Expiry prevents new wakes; it does not interrupt work already running. Missed wakes are not replayed.

## Rendezqueue wakes

Install the `rendezqueue` extra and list the exact relay URLs in the service config:

```sxpb
(rendezqueue_api_url_allowlist (()) wss://relay.example/plyswap)
```

A Pi extension can ask Limilink to wake the conversation when a job finishes:

```js
pi.appendEntry("limilink.rendezqueue", {
  slot: "build", url: "wss://relay.example/plyswap", room: job.room,
  message: "Check the build log.", seconds: 1800
})
```

Limilink offers `?` in the room.
The job replies with `1`.
Pi gets the extension's message when idle, in the order alerts arrived.

Use a separate slot and room per job (up to 16 per conversation).
Repeat a request to reset its timeout (default 30 minutes), or cancel it with `pi.appendEntry("limilink.rendezqueue", {slot: "build", action: "off"})`.
`!stop` cancels all waits.
