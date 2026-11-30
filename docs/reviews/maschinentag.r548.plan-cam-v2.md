# Camera (CAM) — plan v2: DELTA on v1 after Codex R546

**Status:** delta for Codex. Nothing built. **Base:** development `6a8c4b40`; the build starts on development after SL has landed, and re-checks every anchor against that head.
**Binding together with:** v1 (`maschinentag.r546.plan-cam-v1.md`) and Codex R546.

**Accepted by R546 and NOT reopened:**
- the one source layer and MJPEG pass-through;
- reconnecting while viewers stay subscribed;
- the read-only status endpoint;
- D-CAM-3 (minimize ends the stream) and D-CAM-5 (no source in the status);
- D-CAM-4 (a 2 s source poll, one local line, no WS field, no message);
- own monotonic publication deadlines without a catch-up burst.

## 0. Change list

| R546 | Closed by | § |
|---|---|---|
| MT546-01 stop path: `socket.close()` does not end an `http.client` read; generation tokens free no thread or device | The HTTP reader owns a RAW socket (no `http.client`, no `makefile`); `shutdown(SHUT_RDWR)` ends every blocked `recv`. Bounded thread model: at most ONE live reader thread per source, ever; a predecessor still alive blocks a new start and shows a visible `stuck` state. Nothing blocking runs on the loop or under a shared lock | 1 |
| MT546-02 a socket timeout is no frame deadline; parser bounds | `recv` on our own buffer with a per-call timeout ≤ 0.25 s and MONOTONIC total deadlines checked between calls: connect + response head, and progress to the next VALID complete JPEG. Partial bytes and dropped parts never reset it. Full bounds on preamble, delimiter, header block and lengths; lost framing → reconnect, no resync | 2 |
| MT546-03 the ASGI response must own the viewer booking | A `CameraStream` ASGI response subscribes INSIDE its own `__call__` and releases exactly once in its `finally`. It closes the iterator explicitly and cancels its own tasks. Send stall and epoch end both interrupt a blocked `send`. D-CAM-2 is restated as transport back-pressure only | 3 |
| MT546-04 the generation covers buffered frames and state | Every frame and state report carries `(gen, seq)`. Epoch end and reader replacement clear BOTH the reader's and the broker's buffers. A reconnect hides the old frame; only a new valid frame sets `streaming` | 4 |
| MT546-05 source status ≠ what this PiP shows | Local request states take precedence. The status is per viewer: `/camera/status?viewer=<id>` adds that request's last-send age at the server. A stale or failed status counts as unknown. Polls and retries are bound to the current open; pagehide/pageshow are handled; "off / not configured / no OpenCV" are final states, not "reconnecting" | 5 |
| reader choice, cv2 ownership, measurement wording | One table (§6); the cv2 reader encodes in its own thread; latency is measured as the newest frame's age at publication; pass-through means BYTE-identical | 6 |

---

## 1. MT546-01 — the stop path and a bounded thread model

### 1.1 The HTTP reader owns a raw socket
- `MjpegHttpReader` does not use `http.client`. It opens its own `socket` (and `ssl` for `https`) and writes one `GET <path> HTTP/1.0` request. It adds `Host`, an `Authorization: Basic …` header when the URL carries userinfo (today's sources keep working), and `Connection: close`.
- HTTP/1.0 means the server sends no `Transfer-Encoding: chunked`. A response that sends chunked anyway is refused (`framing`), and the reader reconnects.
- It reads with `recv()` into its own bounded buffer. There is no `makefile` and no buffered reader, so there is no hidden blocking read.
- **Stop:** the loop sets the reader's stop `Event` and calls `sock.shutdown(SHUT_RDWR)`. This is the positive control in Codex's probe: shutdown before close ends a blocked `recv`. The READER thread itself then closes the socket and exits. Neither the loop nor any shared lock ever calls `close()`, `join()` or `release()`.
- **The remaining unbounded steps are named:**
  - DNS (`getaddrinfo`) is bounded by the resolver's own timeouts, not by us. A numeric host has none. The operator's source is a numeric address.
  - `connect` uses a socket timeout under the connect deadline (§2).

### 1.2 At most ONE live reader thread per source
- **One owner.** `CameraSource` owns at most one reader thread, ever, counted from start to the thread's actual end (`thread.is_alive()`), not from a request to stop.
- **Stop.** The broker's teardown and `end_epoch` only SIGNAL a stop (non-blocking) and return. A watcher on the loop checks `is_alive()` every 0.1 s, never blocking.
  - The thread ends within 2 s → `stopped`.
  - Still alive after 2 s → state `stuck` ("Camera source stuck — restart LinuxCNC"), traced `camera.reader_stuck`.
- **A new start while the predecessor lives** (a new subscribe, epoch, reconnect cycle) starts NO second thread. It waits; if the predecessor is `stuck`, it shows `stuck`. So repeated on/off can never grow threads, sockets or device handles.
- **Reconnect** inside one reader happens in the SAME thread: close the socket, back off on the `Event`, open again. No new thread per reconnect.
- **`Cv2Reader`** has no socket we control: a blocked `read()` or `release()` cannot be interrupted. The same one-thread rule applies: it may become `stuck`, never duplicated. No subprocess owner is built. cv2 is not the operator's path, and the VM has no device to measure on. `stuck` is the visible bounded outcome.
- **No camera I/O on the default executor.** The broker's `asyncio.to_thread(self._init / self._release / self._grab)` calls all disappear. Every blocking call lives in the reader thread.

### 1.3 Guards
- **HTTP, against a real local server:**
  - blocked in connect (a listener that never accepts: backlog full, or a black-hole address on the VM's own loopback alias);
  - blocked in head, blocked in body, and blocked in close;
  - stop during each → the thread ends within 2 s, and the loop's tick stays below 50 ms.
- **cv2, with a fake capture whose `read`/`release` block:**
  - the thread is never duplicated, `stuck` shows, and the loop keeps making progress;
  - after the fake unblocks, the thread ends and a new start works.
- **Repeated on/off and epoch changes with viewers coming and going:**
  - max live reader threads ≤ 1 per source;
  - open sockets ≤ 1;
  - zero default-executor camera jobs (counted by a test wrapper around the executor).

## 2. MT546-02 — total deadlines and parser bounds

### 2.1 Two monotonic total deadlines
- **`HEAD_DEADLINE_S`** = 5 s, from the connect start to the end of the response head (status line + headers).
- **`FRAME_DEADLINE`**: the next VALID complete JPEG must arrive by this time. It is measured from the previous valid frame, or from the end of the head for the first.
- Each `recv` uses `settimeout(min(0.25, remaining))`, and the deadline is checked after every `recv`. So a trickle of one byte every 40 ms ends at the deadline, unlike Codex's probe of `read(8)`.
- Partial bytes, dropped parts and headers never move `FRAME_DEADLINE`.
- On any deadline: that connection is dropped (shutdown + close in the thread) → `reconnecting`.

### 2.2 `FRAME_TIMEOUT_S`, and an upper budget
- The start value is 2 s (D-CAM-1).
- Afterwards it is `clamp(4 × median of the last 16 GOOD intervals, 2 s, 10 s)`. An interval counts only between two valid frames of the SAME connection, so reconnect gaps never enlarge it.
- The hard upper budget is 10 s.
- Back-off stays 0.5 s doubling to 5 s, reset after the first valid frame.

### 2.3 Parser bounds; lost framing reconnects
- **Response head:** at most 16 KiB in all, at most 100 header lines, a status line `HTTP/1.x 200`. Its `Content-Type` must be `multipart/x-mixed-replace` with a boundary of 1–70 characters per RFC 2046 (§6 for other types).
- **Preamble before the first delimiter:** at most 64 KiB.
- **Delimiter:** only a FULL MIME delimiter counts: `CRLF? "--" boundary` followed by optional whitespace and `CRLF`, or `"--"` for the close. A boundary token inside JPEG data is not a delimiter. This holds across `recv` chunk edges: the scanner keeps a bounded overlap.
- **Part header block:** at most 8 KiB including lines without CRLF; at most 32 lines. Exactly one `Content-Type: image/jpeg` (case-insensitive, parameters allowed).
- **`Content-Length`:**
  - at most one; digits only, no sign;
  - at most `MAX_PART` = 8 MiB, checked BEFORE any body buffer grows;
  - duplicate or contradictory → framing lost.
- **Without `Content-Length`:** the body ends at the next full delimiter, scanned with the same bound.
- **Body check:** starts `FF D8`, ends `FF D9` (structural only, no decode).
- **On any violation:** framing is lost → reconnect. There is no resynchronisation.
- **A stream of only invalid parts** cannot loop: no valid frame arrives, so `FRAME_DEADLINE` ends it → reconnect.

### 2.4 Guards
Each against a real local server:
- trickle the status line, the headers, or the body just inside the 0.25 s recv timeout → ends at the deadline;
- endless invalid parts;
- a 1 MiB preamble;
- an oversized or negative `Content-Length`;
- a boundary token inside the JPEG, split across chunks;
- a deadline hit during a body read → then a real return of frames.

## 3. MT546-03 — the response owns the viewer booking

### 3.1 `CameraStream`, a small ASGI response
- The endpoint does only NON-booking checks: the feature switch, configured, and the epoch read before the switch (the R343 order kept). It returns `CameraStream(epoch, viewer_id)`.
- `CameraStream.__call__` subscribes FIRST, inside its own `try`, with a `released = False` token.
  - A refusal of an ended epoch → it sends the 403 itself.
  - Otherwise `http.response.start`, then the frame loop.
- **`finally`:** `if not released: broker.unsubscribe(epoch, viewer_id); released = True`. It also closes the frame iterator explicitly (`aclose()`) and cancels and awaits its own helper tasks. This covers a header send failure, a cancel before the first frame, a send stall, a disconnect, and an epoch end.
- **Each body `send`** runs as a task. The loop waits on `{send_task, epoch_ended, disconnect}` with `VIEWER_STALL_S` (5 s).
  - On a stall or an epoch end, the send task is cancelled and NOT awaited without bound (a bounded 0.5 s reap).
  - No closing chunk is sent after a stall; the response returns.
  - The resulting "returned without completing response" path of uvicorn 0.47.0 is the expected close; it is shown in the real-HTTP probe and traced as `camera.viewer_stalled`.
- **Disconnect** is read from `receive()` in the response's own listener, because uvicorn 0.47.0 speaks ASGI 2.3 on both HTTP protocols. The build verifies the listener on the actual uvicorn path; it is not inferred from the version.

### 3.2 D-CAM-2 restated
`VIEWER_STALL_S` is a TRANSPORT back-pressure guard: the 5 s start when a `send` actually blocks.
- It catches a client that stopped reading once the buffers are full.
- It does NOT catch an orphaned request that still reads. That one is caught only by the client's own close (D3, §5) and, per viewer, by §5.2.
- It is not a general viewer timeout.

### 3.3 Guards
- **Starlette 1.0.0 fakes (Codex's own counter-case):**
  - a send timeout on the first body chunk → the booking released exactly once;
  - a cancel before the first iteration → released;
  - a source with no frames + disconnect → released;
  - an epoch end during a blocked send → the send cancelled, released;
  - an old response finishing after a NEW subscribe → the newer booking untouched.
- **A real small HTTP probe** (uvicorn on a loopback port in the test) with a client that connects and never reads → the server reaches real back-pressure → after 5 s the stream ends and the broker's count drops. This part is a stated plan property, so it is proven, not dropped as a remainder.

## 4. MT546-04 — generations cover buffered frames and state

- **Tagging.** Every frame and every state report carries `(gen, seq)`. `gen` increments at each reader start and each epoch end. `seq` restarts per `gen`; a comparison always uses both.
- **Epoch end or reader replacement:** the reader's newest-frame slot AND the broker's `_latest` / `_seq` are cleared, and the state is set to `connecting` under the NEW `gen`. A new viewer never receives a frame of an ended source.
- **Reconnect inside one reader `gen`:** the old frame stays HIDDEN.
  - It is never republished as new.
  - The state is `reconnecting` until the first NEW valid frame (a frame received on the new connection) sets `streaming`.
  - A slow viewer still mid-send of an old frame finishes that one send, then waits for a newer `(gen, seq)`.
- **Late results.** An old `gen`'s late frame or late error/stop report is ignored, both for the frame slot and for the state.
- **Guards:**
  - an end after ≥ 1 frame, then a new start with no frame yet → no old frame delivered;
  - a late old frame and a late old error;
  - the same `seq` in two `gen`s;
  - a slow viewer in `send` across the switch.
- The existing R343/R344 epoch tests stay.

## 5. MT546-05 — this PiP's own state first

### 5.1 Local states and precedence
- Per open, the PiP has `openId` (the request's fresh `v=` value) and a local state:
  - `opening`: no `load` yet for this request;
  - `showing`;
  - `error`;
  - `retrying`;
  - `ended`.
- **Precedence of the one placeholder line, highest first:**
  1. final source states: "Camera off", "No camera configured", "Camera needs OpenCV", "Camera source stuck — restart LinuxCNC". These are not retried endlessly.
  2. local `error` / `retrying`: "Camera stream lost — retrying".
  3. status unknown: the last status is older than 5 s or the poll failed → "Camera status unknown".
  4. source `connecting` / `reconnecting`: "Camera not answering — reconnecting".
  5. local `opening` longer than 3 s while the source is `streaming` → the request is restarted with a fresh `openId`; the cover stays.
  6. otherwise: no cover.
- The cover clears only when THIS request has had its first `load` AND the source is `streaming`. Repeated multipart `load` events are not relied on.

### 5.2 Per-viewer evidence from the server
- The PiP's request carries `viewer=<openId>`. The broker books per viewer the monotonic time of its last COMPLETED `send`.
- `/camera/status?viewer=<openId>` returns the source state plus `viewer_send_age_s` for that viewer, or `null` when unknown or ended.
- **While `showing`:** `viewer_send_age_s` > 3 s while the source is `streaming` with a fresh frame → THIS request is stuck (a dead request, a browser that stopped reading) → restart with a fresh `openId`, bounded by the retry back-off.
- **Wording of the promise:** "the server delivered recently to this request", not "the operator sees it". End-to-end display freshness is not claimed.

### 5.3 Polls and timers are bound to the open
- At most ONE status poll in flight per visible PiP, with a 1.5 s timeout (`AbortController`).
- Every answer and every retry timer is checked against the CURRENT `openId` and dropped otherwise. Close, minimize and unmount abort the poll and clear the timers.
- A late answer after close and reopen never clears a cover.
- `pagehide`: end the request (`removeAttribute("src")`), abort the poll. `pageshow` with `persisted` and the PiP still visible → a fresh open (the bfcache case).

### 5.4 Guards
e2e (mock with per-viewer control), in Chromium AND Firefox:
- viewer A keeps receiving while only B's stream is held → B restarts, A untouched;
- only the status route hangs → "Camera status unknown";
- a late status answer after close/reopen → ignored;
- the source recovered while the local `<img>` is still in `error` → the local retry wins, then clears;
- pagehide/pageshow;
- off / not configured → a final line, no retry loop.

The mock gets per-viewer stream control and a per-route hang switch, so these faults stay separate.

## 6. Reader choice, cv2 ownership, measurement

### 6.1 One table

| Source | Response | Reader |
|---|---|---|
| `http://` / `https://` | 200 + `multipart/x-mixed-replace` | MJPEG pass-through |
| `http://` / `https://` | 200 + another `image/*` or `video/*` type | the probe request is closed; the URL goes to `Cv2Reader` (if cv2 is missing → the final state "Camera needs OpenCV") |
| `http://` / `https://` | not 200, 401/403, transport error, deadline | `reconnecting` under the SAME reader; no backend switch; the reason is traced |
| an integer, `rtsp://`, anything else | — | `Cv2Reader` (no cv2 → "Camera needs OpenCV") |

Traces and the status carry only the reader kind and a sanitised `scheme://host:port`. Never the userinfo, the path's query, or an exception's full URL: messages are sanitised before tracing.

### 6.2 The cv2 path's frame ownership
- `Cv2Reader`'s own thread `grab()`s continuously. When at least one cap period has passed since its last encode, it `retrieve()`s and `imencode()`s that one frame and rebinds the `(gen, seq, jpeg, t)` tuple.
- The BGR array never leaves the thread, and the loop never encodes.

### 6.3 Measurement, worded as Codex asked
- **Pass-through:** proven as BYTE-identical (the published JPEG equals the source part). Tests use a small, really decodable JPEG, so the browsers render it.
- **Latency:** the newest frame's AGE at the publication instant, not a promise of visible end-to-end latency.
  - The 3× test records the local server's frame ids and send times, the reception, the chosen id and the publication time.
  - It proves the cap, that old ids are skipped, and that the buffer stays bounded.

## 7. Unchanged from v1
§0, §1 (D1–D8, with Codex's precisions), §2.3 pacing, §2.7, §3.1 (with §5 here), §4, §6 (D-CAM-1/-2 as precised here), §7. Owed on the machine before main: kiosk F5 with the camera open, a power cycle of `<bridge-host>` while LinuxCNC runs, and gateway CPU against the 2026-11-29 baseline.
