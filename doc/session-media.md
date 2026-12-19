# Session pins and uploads

In **Pins**, choose **Upload** to add a file to the conversation. Uploading leaves your draft unchanged. **Delete** moves a pin to **Trash** without a prompt. **Restore** brings it back with the same path. **Empty Trash** permanently deletes the reviewed copies after one confirmation.

An assistant can publish a **copy** of a completed local image/audio file to the current session. Pins show previews, native audio controls and original-file download links, newest first. They survive source-file cleanup, browser reloads and service process restarts.

```sh
./tool/share_media.py /path/to/picture.png
./tool/share_media.py /path/to/voice.mp3
# Explicit session / deliberate identity reuse:
./tool/share_media.py /path/to/voice.wav --session session_example \
  --publication-id 0123456789abcdef0123456789abcdef
```

The helper discovers the current session from `LIMILINK_SESSION`/session location and the local port from Limilink configuration. `--server` can select a different **loopback** API port for a local preview. It prints and flushes the publication ID and exact observation path **before transport**, streams the opened regular file once with its bounded Content-Length, and returns JSON with stable relative browser URLs. It never retries automatically. Publish a finished file, not one still being generated.

If a response is lost, inspect `GET /sessions/{sid}/media/{id}`. Same ID plus matching normalized name, detected type, size and SHA-256 observes the original pin; conflicting reuse rejects. A missing observation is not final while an earlier upload may still be committing. Do not silently select a new ID or resend automatically.

## Scope and privacy

- Publishing and uploading do not call an agent, alter prompts or history, or notify Discord. They work during an active turn. Read a referenced upload via its session content URL. The local `.media/<id>/data` path exists only for locally stored pins. Limilink does not execute or extract uploads. Upload/stream leases count as broad session liveness without blocking Send.
- Media is outside the static tree. **The routes have the same access perimeter as Limilink, not separate authentication or secret-link security.** Random IDs do not make links private. Fleet's intended deployment restricts its Tailscale forwarding to the configured laptop and phone; verify the actual perimeter before activation. Do not expose these unauthenticated routes publicly.
- Each session owns its shelf and pin Trash. Trashed pins cannot be opened through their old links until restored. Removing a pin never touches the original source file. Trashing a whole session blocks new uploads and reads until Undo; existing transfers keep their leases. Physical whole-session deletion reclaims pins, trash and stages.
- No Google Drive, external upload API, media generation, transcoding or provider calls are involved. URLs are relative to the existing Limilink origin, not the CLI's loopback hostname.

## Limits and formats

- 64 MiB per nonempty file, 512 MiB and 128 items per session, including Trash until it is emptied.
- Two simultaneous uploads per root owner, fail-fast when full; body streaming deadline 120 seconds. Streamed bytes are counted independently of declared length. Encoded bodies are rejected.
- PNG, JPEG, GIF, WebP, MP3, WAV, Ogg audio, M4A/M4B and FLAC are recognized by signature for previews. Other files, including HTML and SVG, are served only as `application/octet-stream` attachments. The assistant's `share_media.py` still accepts only recognized images and audio.
- Header recognition is **not full decoding, malware scanning or a codec guarantee**. Invalid/unsupported previews still offer original downloads. Browser/device codec support varies. Audio never autoplays, uses `preload="none"`, retains its existing node/time across shelf polls/appended pins, and stops when navigating away from its session.

## Storage and HTTP

By default, uploads live in the session’s private `.media` directory. To put new payloads on another filesystem, create a dedicated private directory outside the sessions root and static tree (mode 0700), then configure the web service and restart it:

```sxpb
(pin_dirpath "/private/limilink-pins")
```

Relative paths are based on the configuration directory. Keep this path stable and ensure the directory exists only on the intended mount. Limilink never creates the configured root or falls back to local writes when it is missing. It does not watch directories, import loose files or move existing pins. The browser and `share_media.py` use the same upload route.

With `pin_dirpath`, each upload streams to `<pin_dirpath>/<session_id>/<pin_id>/<unique_object_id>` without a local payload copy. Publication, metadata, Trash and quota accounting stay in the session. Listing never reads the mount; a listing confirms registration, not that the mount is healthy. Content requests open the registered object and check its size. Back up both locations together. Do not edit objects or repoint the directory: references are bound to the configured path.

Empty Trash and final session deletion queue the exact objects for removal in local `.pin-discard-*` records. Open downloads can finish. One cleanup task retries pending removals after a restart or storage outage; it does not scan the mount. Failed or duplicate uploads discard only their own unique objects. Older local pins retain their original URLs and lifecycle.

Raw `PUT /sessions/{sid}/media/{32hexid}?filename={display_name}` stages a private upload and checks its size and type. The browser adds `allow_file=true` to accept download-only files. Filesystem names are fixed/generated, never derived from the display filename. Data and metadata are flushed before one short lifecycle/quota/identity-checked local directory rename publishes the immutable pin. File/directory fsyncs are attempted before reporting success; this is not a promise of hardware/power-loss durability. An error after rename leaves the published pin intact and requires exact observation.

- `GET /sessions/{sid}/media`: `{revision, media, trash}`; pass the previous `revision` to receive `{revision, unchanged:true}` when unchanged.
- `GET /sessions/{sid}/media/{id}`: `{media}` exact observation of an active pin.
- `DELETE /sessions/{sid}/media/{id}` moves a pin to Trash; `POST /sessions/{sid}/media/{id}/restore` moves it back. New reads of trashed pins return 404. Already-open transfers can finish.
- `POST /sessions/{sid}/media/trash/empty` takes `{"ids":[...]}` and purges those trashed copies only. It refuses if a selected pin is active. Tombstones prevent old uploads from resurrecting permanently deleted IDs (PUT returns 410).
- `GET`/`HEAD /sessions/{sid}/media/{id}/content`: controlled MIME and disposition, exact length, SHA-256 ETag and single byte ranges. Add `?download=1` to force an attachment for a previewable file.
- GET handles `start-end`, `start-`, `-suffix` ranges, clamps end and returns 416 for unsatisfiable ranges. Malformed/multiple/overlong range headers are ignored with full 200; HEAD ignores Range. Matching If-None-Match yields 304; If-Range requires the exact strong ETag.
- API/content responses use private no-store and nosniff. No absolute storage paths, client-provided content URLs or secret environment values are returned.

Safe directory/file descriptors are opened component-by-component without symlink following. Already-open regular content FDs, the session lease and a duplicate of the current root-owner lock stay owned through the entire ASGI response, including setup/no-body/send-failure/disconnect paths. The API never overwrites a published pin. This is not a sandbox against a hostile process with the same filesystem UID.

Only complete active and trashed directories count against quota. On the first upload for a session under a new root owner, abandoned stages and any bytes left behind by a committed purge are cleaned before new staging begins. Corrupt published metadata/data refuses service and new quota decisions rather than disappearing.
