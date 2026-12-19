# Limilink Tool Collection

These executable helpers support Limilink sessions, notifications, service management, and local pi-agent session inspection.
Examples below run from the repository root.

## `share_media.py`

Copy a completed local image, audio, video or HTML file into the current session's **Pins** sidebar, without Drive, chat execution or Discord outbox consumption:

```sh
./tool/share_media.py /path/to/picture.png
./tool/share_media.py /path/to/voice.mp3 --session session_example
```

For chat, use `./tool/share_media.py --chat FILE`. After `Pinned.`, use the short target printed on stderr, e.g. `[Play](#p098765432109876543)`. It encodes the exact ID in the sending session. For full metadata or a link to copy into another conversation, omit `--chat` and use `url` (or `demo_url` for HTML). HTML opens only in the script-enabled demo viewer; share trusted files only. Keep the file self-contained and within the normal 64 MiB pin limit. The `download_url` saves the original. It follows the session's Trash/Undo/deletion lifetime. The helper prints the publication identity before transport, streams once and never retries automatically; observe the exact ID after response loss. Use `--publication-id` for deliberate reuse and `--server http://127.0.0.1:PORT` for a disposable local preview. Sharing inherits Limilink's existing network perimeter, not separate link authentication. See [session media](../doc/session-media.md) for formats, quotas, endpoints and safety limits.

## `limilink_continue_after.py`

Run a command, wait briefly for an immediate result, and notify the current Limilink session when it eventually finishes.
If the command is still running after the delay, the monitor continues in the background.

```sh
./tool/limilink_continue_after.py --delay 5 --stdout build.log -- \
  pdm run build
```

Options:

- `--delay SECONDS`: foreground wait before backgrounding; defaults to 5.
- `--stdin PATH`: input file; defaults to `/dev/null`.
- `--stdout PATH`: append command output to this file; defaults to `/dev/null`.
- `--stderr PATH`: append errors separately; defaults to the stdout target.

The notification includes the command and whether it succeeded.
This helper uses `notifyme.py`, so it must run from a Limilink session or with `LIMILINK_SESSION` set.

## `notifyme.py`

Send a notification to the current Limilink session through the local server.
The script finds the session from `LIMILINK_SESSION` or by walking upward for a `.initialized` marker.

```sh
./tool/notifyme.py "The build finished."
printf 'The build finished.\n' | ./tool/notifyme.py
```

It reads the Limilink port from the configured `config.sxpb`, defaulting to port 8000.
A running local Limilink server is required.

## `relocate_state.py`

Explicit session-root migration or rollback after both services and all writers stop. Dry-run is the default; `--apply --workers-finished` moves the whole root, forks the current Pi journals using the stock SDK, and archives original journals/Activity without rewriting them. Requires `--pi-package DIR`; same-filesystem moves only. Pending operations block startup rather than silently starting empty contexts. Exact commands and interruption handling: [state directory](../doc/state-directory.md).

## `openrc_limilink_restart.sh`

Schedule detached OpenRC restarts of `limilink` and `limilink-discord`. The
default two-minute delay lets the command return before restarting the service
that launched it.

```shell
./tool/openrc_limilink_restart.sh
./tool/openrc_limilink_restart.sh --delay 30 --server-only
./tool/openrc_limilink_restart.sh --bot-only
```

This is a deployment utility for hosts where the caller can use `doas` to restart OpenRC services.
Use `--server-only` or `--bot-only` to restart just one service.

## `pi_session_stat.py`

Summarize a pi-agent session: model, context-window usage, message and tool-call counts, cumulative tokens, and estimated cost.
Limilink uses this script for `!stat`.

```shell
./tool/pi_session_stat.py path/to/session.jsonl
PI_CODING_AGENT_DIR=path/to/.pi/agent ./tool/pi_session_stat.py
```

When no path is supplied, it first checks `PI_CODING_AGENT_DIR`, then pi's normal home session directory.
Context-window lookup calls `pi-agent --list-models`; the rest is read directly from JSONL.

## `pi_session_trace.py`

Inspect events in local pi-agent session JSONL. The current `tool` selector
shows recent tool calls, paired with their results:

```shell
./tool/pi_session_trace.py tool       # Last 10 calls
./tool/pi_session_trace.py tool 5     # Last 5 calls
./tool/pi_session_trace.py tool 5 -v  # Full arguments/results as JSONL
```

Use `--session PATH_OR_ID` to select a JSONL file or Limilink session ID; otherwise the script finds the current or newest local session. Session-ID discovery follows the server's environment/config/XDG state-root selection, not the checkout's `session/` directory.
Compact status markers are `.` for success, `E` for error, and `?` when no result has been recorded yet.

Inside Limilink, `!trace tool 5` shows the last five tool calls for the current pi session.
