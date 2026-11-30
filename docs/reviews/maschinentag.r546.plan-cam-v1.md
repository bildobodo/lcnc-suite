# Camera (CAM): a source that recovers, newest frame, pass-through — plan v1

**Status:** plan for Codex. Nothing built. Covers GitHub issue 44 (CAM-1: the view never recovers from a dead source) and issue 45 (CAM-2: cadence below `CAMERA_FPS`, `/camera/status` opens the source, every frame re-encoded) with ONE source layer.
**Base:** development `6a8c4b40`. The build starts on development AFTER the SL package has landed: `feat/sl` changes `gateway.py`, CLAUDE.md, `docs/decisions.md`, the inventory, `rules.py` and the mock. Building now would cost a rebase, a new gate and a re-agreement.
**Scope:** display only. The camera never touches machine control. But a camera fault must never take an executor worker, the event loop or a lock from machine work (§4).

## 0. The operator's setup is the test case

- The camera bridge runs on a separate small computer `<bridge-host>` on the shop LAN: GigE camera → JPEG → HTTP `multipart/x-mixed-replace; boundary=frame`.
  - Every part carries `Content-Type: image/jpeg` and a `Content-Length`.
  - It sends 8 fps; `CAMERA_FPS = 10`.
- **That computer loses power hard every day** when the machine's main switch goes off. A clean shutdown exists only for the "PC shut down first" path.
  - So "source dead, then back" is DAILY, not rare.
  - Today it freezes the suite's camera until a LinuxCNC restart, because of three defects named in issue 44.
- **The operator asked that the machine PC decode nothing.** Today every frame is decoded to BGR and re-encoded at q80, about 2–10 ms per frame on the N100 (issue 45 point 3).
- **Observed on the machine 2026-11-28:**
  - the kiosk Chromium kept a `/camera/stream` request alive after the view closed, and even after F5, in its network service;
  - so the broker never reached 0 viewers, and nothing released the dead source.

## 1. Defects (from the source at 6a8c4b40)

| # | Where | Defect |
|---|---|---|
| D1 | `camera_broker._produce` | a failing grab is logged once and then looped on forever; the device is released only by `_teardown` (0 viewers + 2 s grace) |
| D2 | `gateway._camera_init` | a failed first open keeps the unopened capture in `_camera`; every later call returns `isOpened()` False → never retried until the gateway restarts |
| D3 | `CameraPip.vue` | the `<img>` is removed by `v-if` without its `src` being cleared; Chromium keeps the multipart request (and seems to reuse it) → the broker never sees 0 viewers |
| D4 | `_produce` | `read()` + `sleep(1/fps)` → the rate stays below `CAMERA_FPS`; `cv2.VideoCapture.read()` on HTTP returns the NEXT frame, not the newest → a faster source piles up in the socket, latency grows |
| D5 | `/camera/status` | calls `_camera_init` → opens the source outside the broker, never released; also returns the raw source string (a URL may carry `user:pass@`) |
| D6 | `_camera_grab_jpeg` | decode + re-encode of every frame, even of an MJPEG source |
| D7 | `_camera_lock` | held across the blocking `read()`; `_camera_release` needs it → teardown, `end_epoch` and lifespan `aclose` wait behind a read that a dead source can block for its full FFmpeg timeout |
| D8 | `generate()` | a viewer that is connected but no longer READS blocks its `send` on back-pressure forever (Starlette 1.0.0 `StreamingResponse` only ends on `http.disconnect`); it stays counted |

## 2. Design: one source reader with its own lifecycle

### 2.1 A new module `camera_source.py`
It sits beside `camera_broker.py`, with no gateway, HAL or cv2-at-import dependency. `gateway.py` only wires it. Two readers share one lifecycle contract.

- **`MjpegHttpReader`** (the operator's path).
  - A stdlib `http.client` connection with a socket timeout on EVERY read.
  - Parses the multipart stream itself (the boundary from the response's Content-Type) and keeps the NEWEST complete JPEG's bytes **unchanged** (pass-through: no decode, no re-encode). That removes D6 and the decode load for this path.
- **`Cv2Reader`** (USB index, RTSP, anything else).
  - The same lifecycle: non-sticky open, reopen with back-off, deadline pacing.
  - It encodes only the frame that is published, not every frame read.
  - V4L2 buffer tuning (`CAP_PROP_BUFFERSIZE`, `CAP_PROP_FPS`) stays OUT: it is unmeasured (issue 45 says so) and the VM has no device. It is named as a remainder.
- **The choice of reader:** an `http(s)://` source is opened as HTTP first. If the response is `multipart/x-mixed-replace` (any boundary), `MjpegHttpReader` serves it; otherwise the source goes to `Cv2Reader`. The choice is traced (`camera.reader`, kind and reason, with the URL's userinfo stripped).

### 2.2 The reader's states and recovery (closes D1, D2)
- **States:** `connecting` → `streaming` → on a failure `reconnecting` (back-off) → `connecting` …; and `stopped`.
- **Failures** that each lead to `reconnecting`:
  - the connection is refused;
  - an HTTP status other than 200, or a wrong content type;
  - EOF or RST mid-stream (a bridge restart);
  - **no complete part within `FRAME_TIMEOUT_S`** (a black hole: the bridge's computer lost power and sent no FIN; only a read timeout sees it);
  - a malformed part (§2.4).
- **Back-off:** 0.5 s doubling to 5 s, reset after the first good frame. It waits on a stop `Event`, never `time.sleep`.
- **Recovery never waits for 0 viewers:** the reader reconnects while viewers stay subscribed. When frames return, every waiting `/camera/stream` continues without any viewer action. That is the operator's daily case: the bridge's computer comes back up.
- **A failed FIRST open is not sticky:** `subscribe()` succeeds whenever a camera is CONFIGURED. The reader keeps trying in the background, and the viewer's stream waits for frames.
  - 503 "No camera configured" stays only for: no `CAMERA_SOURCE`, or cv2 missing for a source that needs it.
  - This makes a frameless 200 possible, which §3 makes visible.

### 2.3 Newest frame, deadline pacing (closes D4)
- The reader thread pulls parts as fast as the source sends them and REBINDS one tuple `(jpeg, seq, t_mono)`. That is atomic in CPython; no lock is held while reading.
- The broker's producer (on the event loop) publishes on its OWN deadline timer: at most `CAMERA_FPS` per second, the newest tuple only when its `seq` is new. Sleep is `max(0, period − elapsed)`.
- So `CAMERA_FPS` becomes a cap. The latency stays about one source frame, and the source's rate can change at the source alone, without an INI change.
- There is no event-loop wake-up per source frame.

### 2.4 Bounds on the pass-through
- **Per part:**
  - the headers are at most 8 KiB;
  - the part's `Content-Type` must be `image/jpeg`;
  - the body ends at `Content-Length` when it is present; otherwise at the next boundary, scanned with a bound (the gateway's own `/camera/stream` sends parts without a length);
  - the body is at most 8 MiB;
  - it starts with SOI `FF D8` and ends with EOI `FF D9`.
- A part that breaks a bound is dropped and counted (`camera.part_dropped`, edge-traced). A stream that only produces bad parts counts as a failure → `reconnecting`.
- The gateway's outgoing framing is unchanged.

### 2.5 Threads and bounded stops (closes D7)
- **Own thread.** Each reader runs in its OWN thread, never on the default executor.
  - `asyncio.to_thread` uses the default executor, which `_cmd_blocking` and many handlers share. A retry loop or a blocked read there would take workers from command writes.
  - The broker's remaining `to_thread` calls (open/close bookkeeping) become non-blocking signals to the reader thread.
- **Stop.** It sets the `Event`, closes the socket (this unblocks a read), and joins with a bound (2 s).
  - A reader that does not end in time is abandoned with a trace (`camera.reader_stuck`). It is never waited on under the broker lock.
  - A late frame of an abandoned reader carries an old generation and is ignored.
- **`_camera_lock`** no longer spans a read: the reader owns its connection exclusively. The lock disappears or guards only the reader handle.
- **The R343/R344 epoch rules stay as they are:** `end_epoch` ends every stream of the old epoch at once, frames or not; a late unsubscribe of an old epoch never counts against a newer one.

### 2.6 A viewer that stops reading (D8)
- **Decision for Codex:** a `/camera/stream` whose frame cannot be handed to the transport within `VIEWER_STALL_S` (5 s) is ENDED, and its subscription released.
- **Mechanism, to be confirmed in the build against the installed Starlette 1.0.0 / uvicorn 0.47.0 source:**
  - a small ASGI response that wraps `send` of each body chunk in `asyncio.wait_for`;
  - plus Starlette's own `http.disconnect` listener, kept.
- This bounds the kiosk case from the server side, whatever the browser does.
- If the build finds no clean way to do it, it is named as a remainder, not hidden.

### 2.7 `/camera/status` without side effects (closes D5)
- It reports the broker's and the reader's state; it never opens anything:
  `{configured, state: "off"|"idle"|"connecting"|"streaming"|"reconnecting", viewers, frame_age_s|null, reader: "mjpeg"|"cv2"|null, fps_cap}`
- `source` is dropped from the response. If kept for diagnosis, only scheme + host + path, never userinfo; the same rule applies to every trace.

## 3. The WebUI: closing ends the request, and a dead source is visible

### 3.1 The request ends with the view (closes D3)
- On EVERY path that removes or hides the feed, `removeAttribute("src")` on the `<img>` runs BEFORE the element goes:
  - close;
  - minimize (below);
  - unmount;
  - `@error`;
  - `pagehide`.
- `v-if` alone removes the element without patching `src`, so this is a pre-flush step. Each open uses a fresh query (`/camera/stream?v=<n>`), so a browser can never reuse an old request.
- **Minimized:** today the `<img>` stays mounted under `v-show` and keeps streaming. Proposed: minimized ENDS the stream too (nobody watches a minimized PiP); expanding opens a fresh one.
- **After an `@error`:** a bounded retry with back-off (1 s doubling to 10 s, while visible). The placeholder says so (§3.2). Today an error leaves "No stream" until close/reopen.

### 3.2 Showing a frameless stream
- **Problem.** The fix makes "configured but down" a 200 that waits. The PiP would then show an empty box or a frozen last frame. A frozen frame that looks live is exactly a silent fallback.
- **State source.** The gateway, not `<img>` events: per-frame `load` on multipart is not dependable across Chromium and Firefox, and is not to be relied on unless verified per browser.
  - While the PiP is VISIBLE and not minimized, it polls `/camera/status` every 2 s.
  - Nothing joins the status loop or the WebSocket wire.
- **Display.**
  - `state != streaming`, or `frame_age_s` > 3 s → the existing `.pipPlaceholder` covers the feed with ONE line: "Camera not answering — reconnecting".
  - It is cleared on the first fresh frame.
- **No message-center entry, no banner** (operator principle: fewer messages). The state is shown where it is looked at.

## 4. What must never happen
- A dead or black-holed source blocks the event loop, a default-executor worker, `_cmd_lock` or a shutdown.
- A dropped or late frame of an old reader generation reaches a viewer.
- `end_epoch` (camera switched off) waits for a source read.
- A source URL's userinfo appears in a response or a trace.

## 5. Tests and proofs

**Unit (pure, with a fake clock / fake socket):**
- the multipart parser: with and without `Content-Length`, split reads, oversized header/part, a non-JPEG part, a missing SOI/EOI, a boundary inside a body;
- the back-off schedule;
- newest-wins with a source faster than the cap;
- the generation token.

**Reader against a REAL local multipart server** (stdlib `http.server` in the test, waiting on signals, never on fixed sleeps):
- refused at first open, then the server starts → frames;
- EOF mid-stream → reconnect → frames;
- RST mid-stream → reconnect;
- black hole (accept, then never send) → `FRAME_TIMEOUT_S` → reconnect;
- the source at 3× the cap → published rate ≤ cap and latency ≤ about one source period;
- stop while blocked in a read → ends within its bound.

**Broker / gateway pytest (`fake_linuxcnc`):**
- viewers stay subscribed through a source outage and receive frames again;
- `end_epoch` during `reconnecting` returns at once;
- a stalled viewer is ended after `VIEWER_STALL_S` and released;
- `/camera/status` opens nothing (the source's connection count stays 0);
- no userinfo leaks.

**e2e (mock):**
- The mock has no camera routes today. It gets `/camera/stream` (a tiny multipart generator) and `/camera/status`, with a connection LEDGER.
- In Chromium AND Firefox:
  - close → the server sees that request END;
  - reopen → a NEW GET;
  - minimize → ends;
  - expand → a new GET;
  - a source outage (the mock's status says `reconnecting`, frames stop) → the placeholder line;
  - frames again → the line clears;
  - `@error` → a bounded retry.

**Owed on the machine (before main, with the operator):**
- kiosk F5 with the camera open;
- a power cycle of `<bridge-host>` while LinuxCNC runs → the picture comes back without any action;
- gateway CPU with pass-through against the 2026-11-29 baseline (gateway process about 5.7 % at 8 fps).

## 6. Defaults for Codex to challenge
- **D-CAM-1:** `FRAME_TIMEOUT_S` = max(2 s, 4 × the source period seen); back-off 0.5 → 5 s.
- **D-CAM-2:** a stalled viewer is ended after 5 s (§2.6).
- **D-CAM-3:** minimized ends the stream (§3.1).
- **D-CAM-4:** the PiP polls `/camera/status` every 2 s while visible; one placeholder line, no message (§3.2).
- **D-CAM-5:** `source` is dropped from `/camera/status`.

## 7. Change list beyond the code
- **Docs:**
  - CLAUDE.md: the `CameraPip.vue` line, and the `CAMERA_FPS` row as a cap;
  - `docs/architecture/frontend-modules.md`;
  - `docs/decisions.md` entry.
- **Code bookkeeping:**
  - `scripts/test_select/rules.py` for `camera_source.py`;
  - `READ_SITES` for any new test read;
  - the function inventory (the status route's shape; the new mock routes).
- **Stdlib only** (`http.client`, `socket`, `threading`). No new requirement, so no `pip install -r` on the machine.
- **Nothing changes in the machine's INI or HAL.** `CAMERA_FPS` keeps its meaning as the maximum rate. The bridge's rate can later be raised at the bridge alone.
