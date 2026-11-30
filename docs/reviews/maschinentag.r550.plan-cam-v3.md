# Camera (CAM) — plan v3: DELTA on v2 after Codex R548

**Status:** delta for Codex. Nothing built. **Base:** development `6a8c4b40`; built after SL lands, with the anchors re-checked.
**Binding together with:** v1, v2 (`maschinentag.r546/r548.plan-cam-v*.md`) and Codex R546 + R548.

**Accepted by R548 and NOT reopened:**
- MT546-02 (raw `recv` with monotonic total deadlines, the parser bounds, HTTP/1.0 refusing a transfer coding) and MT546-04 (`(gen, seq)`, both buffers cleared, the hidden old frame on reconnect);
- the reader table, byte-identical pass-through, the frame-age measurement;
- the first `load` as this PiP's opening condition (Chromium 148: one `load`; Firefox 160: one per frame — repeated events are never relied on);
- the one-thread model with a visible `stuck` for cv2, without a process owner;
- the ASGI response as the booking's owner.

## 0. Change list

| R548 rest | Closed by | § |
|---|---|---|
| MT546-01: a bounded thread must not hold the process exit | The reader is a DAEMON thread. ONE camera slot owns at most one live reader across epoch ends, HTTP→cv2 choice and source replacement; a new `CameraSource` never drops its predecessor from the count. A stop that arrives during DNS/open/TLS is seen before the next blocking step | 1 |
| MT546-03: release only what this response acquired | `subscribe` returns a `Subscription` token (or a refusal); only that token is released, exactly once. The hand-over is atomic (no `await` between booking and return), and a cancel there is rolled back by `subscribe` itself. The token is bound to the request and its epoch, never to the client's `viewer_id`. Disconnect and epoch end also end the waits for a frame and the header send | 2 |
| MT546-05: `null` / an ended request is no fresh send | The per-open status has three explicit states: `none_yet` / `active` (with `send_age_s`) / `gone`. `gone` after `showing` → cover + reopen with back-off, even without an `<img>` error. `openId` = page nonce + open counter; duplicates are refused, never merged. §3.2's claim about every orphaned reader is withdrawn | 3 |

---

## 1. MT546-01 rest — daemon reader, one slot owner, the stop before the socket exists

- **Daemon thread.** Every reader thread is `daemon=True`. The gateway's exit never waits for a blocked read, open or release.
  - On a REGULAR stop the reader still cleans up itself: socket shutdown + close, or `cap.release()`.
  - On `stuck` a clean cv2 release is NOT claimed. The thread's reference and its resource booking stay until its real end, and the process exit leaves it to the OS.
  - Guard: a blocked reader (fake capture / a server that never answers) + the gateway's lifespan shutdown → the process exits within its normal bound. The control is a non-daemon thread in a child process, which does not exit (Codex's R548 probe, kept as the counter-case).
- **One slot owner.** The camera SLOT, held by the broker, owns the reader, not a `CameraSource` instance.
  - The slot keeps `owner_thread` until `is_alive()` is False, across epoch end, the HTTP→cv2 hand-over (the probe connection is closed by the SAME thread, which then becomes the cv2 reader, or ends first) and source replacement.
  - A new start while `owner_thread` lives starts nothing and shows `stuck` once the predecessor is past its 2 s.
  - Guard: repeated epoch / source / backend changes with a blocked predecessor → live reader threads ≤ 1, device handles ≤ 1.
- **The stop before the socket is published.** The reader checks its stop `Event` immediately before EVERY blocking step: DNS, connect, TLS handshake, request write, each `recv`, open, read and release.
  - A socket created while a stop arrived is shut down by the reader itself, never entered.
  - DNS may outlive the stop. It keeps neither the loop nor the process exit (daemon), and no second owner follows (the slot rule).
  - The 5 s head deadline also covers the TLS handshake and the request write. A single 0.25 s `recv` timeout before the total deadline is no frame-deadline expiry.
  - Guard: a stop during each of DNS (a fake resolver that blocks), connect, TLS and the request write → no step after it, the thread ends, the slot is free.

## 2. MT546-03 rest — release only an acquired subscription

- **The token.** `broker.subscribe(epoch, request)` returns either a refusal (`None` / `False`, nothing booked) or a `Subscription(epoch, n)` token, `n` unique per booking. `broker.release(token)` releases exactly that booking, once; a second call is a no-op.
- **`CameraStream.__call__`:**
  ```
  token = None
  try:
      token = await broker.subscribe(epoch, self)   # booking + return without an await between
      ...
  finally:
      if token is not None: broker.release(token)
  ```
  - A call that was refused, or cancelled while waiting for the broker's admission lock, has `token is None` and releases nothing. That is Codex's 2 → 1 counter-case; with the token it stays 2.
- **Cancel after booking, before the hand-over.** `subscribe` books and returns in ONE synchronous step after its last `await` (opening the reader is a signal to the slot, not awaited inside the booking). If a `CancelledError` can still arrive between the booking and the caller's assignment, `subscribe` catches it, rolls its own booking back and re-raises. So no booking is ever lost or orphaned.
  - Guard: cancel at each `await` of `subscribe`, and right after the booking → the count is unchanged or rolled back.
- **Bound to the request.** The token belongs to THIS ASGI call and its epoch. The client's `viewer` value is only a label for the status (§3), never the key of a booking.
- **Ends at every wait.** Disconnect and epoch end end the response while it waits for the first or next frame, while it sends the header, and while a body `send` blocks. All helper tasks (send, disconnect listener) are cancelled and reaped within the 0.5 s bound. A released viewer leaves no sender behind.
  - Guard: epoch end and disconnect during the header send and during the frame wait; the helper tasks gone afterwards.
- The real back-pressure probe (a client that never reads) stays as planned.

## 3. MT546-05 rest — an ended request is not fresh

- **Per-open status, three explicit states.** `/camera/status?viewer=<openId>` returns `viewer: {state: "none_yet"|"active"|"gone", send_age_s: number|null}`.
  - `none_yet`: this open is booked but nothing was sent yet.
  - `active`: booked, with the age of its last COMPLETED send.
  - `gone`: unknown, never booked, or ended.
- **The PiP's rule, in addition to v2 §5.1:**
  - `opening` + `none_yet` → the bounded first-frame path (v2 rule 5).
  - `showing` + `gone` → cover ("Camera stream lost — retrying") and reopen with back-off, EVEN WITHOUT an `<img>` error. Both browsers keep the last picture and fire no error when the server ends the stream (Codex's four-frames-then-end probe).
  - `showing` + `active` with `send_age_s` > 3 s while the source is fresh → reopen (v2).
  - A missing, failed or expired status (older than 5 s) never keeps an old positive state: "Camera status unknown".
- **`openId` is unique across pages and clients.** It is a page nonce (`crypto.getRandomValues`, with the existing non-secure-context fallback) plus the open counter. The gateway refuses a duplicate `viewer` label for a second live booking: the second request gets 409 and the PiP reopens with a new id. Labels are never merged onto one booking.
  - An old booking's late end or late send result never touches a newer booking's state or `send_age_s`: they are keyed by the token, and the label maps to the CURRENT token only.
- **Withdrawn:** v2 §3.2's sentence that §5.2 also catches every orphaned request that still reads. It does not: such a request's sends stay fresh, a closed page asks no status, and a returned uvicorn `send` is a hand-over to the transport (`h11_impl.py:459–464`).
  - The promise is limited to observed send progress of THIS open plus the tested close / minimize / pagehide paths.
  - If the machine still shows living requests after a correct `src` removal, a server-side lifetime of its own is a follow-up. The status number alone does not solve that case.
- **Guards, in Chromium and Firefox:**
  - the four-frames-then-end stream, with no `error` → covered and reopened;
  - two clients with the same local counter → distinct ids, no shared booking;
  - an old end after a reopen → the new booking untouched;
  - a duplicate label → 409, reopened.

## 4. Unchanged
Everything else in v1 and v2, including the machine acceptance owed before main: kiosk F5, a power cycle of `<bridge-host>` while LinuxCNC runs, gateway CPU against the 2026-11-29 baseline.
