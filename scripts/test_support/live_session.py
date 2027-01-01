"""Armed browser stand-in, used only after the live runner's simulator checks.

Keeps heartbeats flowing independently of blocking NML/gate subprocesses and
confirms simulated M6 requests. No reconnect, automatic trip acknowledgement,
or automatic re-arming: losing the session must fail the run.
"""
import json
import queue
import threading
import time
from urllib.parse import urlencode


class Refused(RuntimeError):
    """The gateway ANSWERED ok: false — a known refusal."""


class NoReply(RuntimeError):
    """No reply within the time — nothing is known of the command's fate."""


class TransportLost(RuntimeError):
    """The connection failed or closed while sending or waiting (R296 FI-I31:
    the library's ConnectionClosed is no RuntimeError — typed here, at the
    boundary; a programming error is none of these and stays itself)."""


#: commands the gateway answers with a reply carrying no `cmd` (gateway.py:
#: the reader's hello and safety_trip_ack, the legacy arm)
UNNAMED_REPLIES = ("hello", "arm", "safety_trip_ack")


#: the calibration state a status envelope carries on a change (P5)
PROBE_STATE = ("probe_calibration", "cal_candidate", "probe_booking")


class SimulatorClient:
    def __init__(self, token, session="test-suite-live-twp", auto_confirm=True, on_status=None, keep=None):
        self.token = token
        # live-twp confirms every simulated M6 itself; the native stage never
        # does (plan Codex R282–R284): its cases confirm the one request they
        # expect, by its sequence and tool
        self.auto_confirm = auto_confirm
        # each status frame, as it arrives: on_status(monotonic seconds, merged status)
        self.on_status = on_status
        # hello's session id keys the gateway's armed-resume hold: a second
        # client must never share the main one's
        self.session = session
        self.ws = None
        self.stop = threading.Event()
        self.replies = queue.Queue()
        self.status = {}
        self.error = None
        self.threads = []
        # the envelope beside `data` (native stage step 2): the error channel
        # rides ONE status tick and is gone after it, so every frame's errors
        # are kept with their receipt time; the run-from-line progress, the
        # published program's origin and the probe widgets' values as last sent
        self.errors: list = []            # (monotonic s, kind, text)
        self.rfl_status = None
        self.rfl_history: list = []       # (monotonic s, rfl_status) on each change
        self.run_basis = None             # the status's run record (start message)
        self.coord_basis = None           # same published picture as status; UI datum proof
        self.plane_envelope = {}          # absent stays unknown, explicit null stays absent
        self.status_number = 0           # publication boundary after a correlated reply
        self.run_basis_history: list = []  # (monotonic s, run_basis) on each change
        self.voided_asks: list = []       # (monotonic s, start_ask_voided) — S3
        self.start_attempt = 0            # the start protocol's attempt counter (start_program)
        self.start_asks: list = []        # every ask a start_program answered
        self.preview_origin = None
        # the envelope's parse in flight and the drift decision (P2b): the
        # LAST frame's — absent in a frame is none (the gateway sends them
        # with every frame while they exist)
        self.preview_refresh = None
        self.surface_map = None
        self.comp_ask = None              # the compensation's open question (stage 2)
        self.drift_decision = None
        self.rfl_spindle_open = None
        self.probe_results: dict = {}
        # the gateway's toolsetter booking (P2): sent on a connection's first
        # frame and on each change — what the form's machine line projects
        self.toolsetter_booking = None
        self.booking_history: list = []   # (monotonic s, booking) on each arrival
        # the calibration record, its candidate and the probe booking (P5):
        # on a connection's first frame and on each change — null is a value
        self.probe_state: dict = {}
        self.probe_history: list = []     # (monotonic s, the whole state) on each arrival
        # the unacknowledged trip rides every status frame's envelope while
        # it waits (sparse: absent = none) — kept per frame (step 3)
        self.safety_trip = None
        self.trip_history: list = []      # (monotonic s, safety_trip or None) per status frame
        # (receipt, trip_basis or None, safety_trip or None) per status frame —
        # the latch-sticky contract's record (package 3b, Codex R375–R377): the
        # receipt is taken when this thread takes the frame, never before its
        # arrival (an upper bound of it)
        self.basis_history: list = []
        # the receipt stamp and the record of a status frame are ONE step under
        # this lock, and so is a section's end mark (`mark`): a frame stamped
        # before the mark is in the record before it (Codex R378 VM-I19)
        self.record_lock = threading.Lock()
        # each settings section's revision as the gateway last sent it
        # (settings_init after every hello, settings_changed on a change):
        # a save names the revision it was made on (settings split), as the
        # page does — None until the first view arrived
        self.settings_revs = None
        # and the sections themselves (the machine's and the device's), as the
        # gateway last sent them: a step that switches a function off reads
        # the `features` section back from here and restores it (plan R381)
        self.settings = None
        # every status frame RECEIVED, in receipt order: (monotonic s, the
        # `keep` fields of the merged status) — a case reads frames, never
        # re-reads of `status` (R292 FI-I24: a cache read is no observation)
        self.keep = tuple(keep) if keep else None
        self.frames: list = []
        # the envelope's own safety keys, per status frame (SL sl-noclock):
        # build_status_envelope sets `reader_stale` / `safety_chain_incomplete`
        # only while they stand — absent is "not stale" / "no banner"
        self.envelope_history: list = []
        # the gateway's jog lease notices (P1b): (monotonic s, the frame) as
        # received — an expiry or a late renewal's answer; stamped in take's
        # one locked region like a status frame
        self.lease_events: list = []
        self.mute = threading.Event()
        self.last_beat = None

    def shown(self):
        """The number of the newest status this client received — what a held
        jog names, as the page names the status it shows (S4b)."""
        # without the record lock: `request` sends while it holds it (`mark`)
        last = self.basis_history[-1:]
        return (last[0][1] or {}).get("gen") if last else None

    def send(self, command):
        """A leased jog and its renewal name the newest status received, unless
        the case names one itself."""
        from websockets.exceptions import ConnectionClosed
        if (command.get("cmd") == "jog_renew" or "lease" in command and command.get("cmd") != "jog_lease_end") \
                and "shown" not in command and (shown := self.shown()) is not None:
            command = {**command, "shown": shown}
        try:
            self.ws.send(json.dumps(command))
        except (ConnectionClosed, OSError) as e:
            raise TransportLost(f"the connection closed while sending: {e!r}") from e

    def start(self, arm=True, resume=False):
        """Connect, hello, arm. `arm=False`: a client that only watches (step
        3's load clients, a helper that arms on its own command); `resume`: the
        hello asks for an armed resume (`resume_armed`) — with a fresh session
        the gateway traces session.resume_denied_no_match with this
        connection's client_id, the one binding of a session to a client id
        (plan Codex R314–R315). The hello's reply is kept."""
        from websockets.sync.client import connect
        self.ws = connect("ws://127.0.0.1:8000/ws?" + urlencode({"token": self.token}),
                          max_size=None, close_timeout=2)
        self.threads = [threading.Thread(target=self.receive, daemon=True),
                        threading.Thread(target=self.heartbeat, daemon=True)]
        for thread in self.threads:
            thread.start()
        self.hello_reply = self.request("hello", session=self.session, **({"resume_armed": True} if resume else {}))
        if arm:
            self.request("arm", armed=True)

    def drop(self):
        """End the connection WITHOUT abort or disarm — a client that goes
        away (step 3's disconnect case), unlike close()."""
        self.stop.set()
        if self.ws:
            self.ws.close()
        for thread in self.threads:
            thread.join(timeout=3)

    def receive(self):
        import msgspec
        confirmed = None
        try:
            for raw in self.ws:
                msg = msgspec.msgpack.decode(raw) if isinstance(raw, bytes) else json.loads(raw)
                confirmed = self.take(msg, confirmed)
            if not self.stop.is_set():
                self.error = "Simulator WebSocket closed during the gate"
        except Exception as exc:
            if not self.stop.is_set():
                self.error = str(exc)

    def take(self, msg, confirmed=None):
        """One message: a STATUS frame (full or delta — never a reply that
        carries data, R286 FI-I23) updates the status and is reported with
        its arrival time; a reply goes to the queue. Returns the request seq
        last confirmed."""
        if msg.get("type") in ("settings_init", "settings_changed") and isinstance(msg.get("revs"), dict):
            self.settings_revs = dict(msg["revs"])
            if isinstance(msg.get("settings"), dict):
                self.settings = dict(msg["settings"])
        lease_notice = msg.get("type") == "jog_lease_expired"
        # the start question's void at an Abort / E-Stop arrival (S3: the
        # owner's outbox) — kept for the cases, with its arrival time
        ask_voided = msg.get("type") == "start_ask_voided"
        status_frame = msg.get("type") in ("status", "status_delta") and isinstance(msg.get("data"), dict)
        if status_frame or lease_notice or ask_voided:
            with self.record_lock:
                now = time.monotonic()
                if lease_notice:
                    self.lease_events.append((now, dict(msg)))
                elif ask_voided:
                    self.voided_asks.append((now, dict(msg)))
                else:
                    self.status.update(msg["data"])
                    self.status_number += 1
                    for key in ('plane_points', 'plane_results'):
                        if key in msg:
                            self.plane_envelope[key] = msg[key]
                    if "coord_basis" in msg:
                        self.coord_basis = msg["coord_basis"]
                    for kind, text in msg.get("errors") or []:
                        self.errors.append((now, kind, text))
                    if "rfl_status" in msg and msg["rfl_status"] != self.rfl_status:
                        self.rfl_status = msg["rfl_status"]
                        self.rfl_history.append((now, msg["rfl_status"]))
                    if "preview_origin" in msg:
                        self.preview_origin = msg["preview_origin"]
                    if "run_basis" in msg and msg["run_basis"] != self.run_basis:
                        self.run_basis = msg["run_basis"]
                        self.run_basis_history.append((now, msg["run_basis"]))
                    self.preview_refresh = msg.get("preview_refresh")
                    self.surface_map = msg.get("surface_map")
                    self.comp_ask = msg.get("comp_ask")
                    self.drift_decision = msg.get("drift_decision")
                    self.rfl_spindle_open = msg.get("rfl_spindle_open")
                    self.safety_trip = msg.get("safety_trip")
                    self.trip_history.append((now, self.safety_trip))
                    self.envelope_history.append((now, msg.get("reader_stale") is True,
                                                  msg.get("safety_chain_incomplete")))
                    self.basis_history.append((now, msg.get("trip_basis"), self.safety_trip))
                    # stamped AND appended in one region: a send's mark taken
                    # under this lock sees every frame stamped before it at an
                    # index before its cursor (Codex R382 VM-I24)
                    if self.keep is not None:
                        self.frames.append((now, {k: self.status.get(k) for k in self.keep}))
        if status_frame:
            if isinstance(msg.get("toolsetter_booking"), dict):
                self.toolsetter_booking = msg["toolsetter_booking"]
                self.booking_history.append((now, msg["toolsetter_booking"]))
            if any(k in msg for k in PROBE_STATE):
                self.probe_state = {**self.probe_state, **{k: msg[k] for k in PROBE_STATE if k in msg}}
                self.probe_history.append((now, self.probe_state))
            if isinstance(msg.get("probe_results"), dict):
                self.probe_results.update(msg["probe_results"])
            if self.on_status:
                self.on_status(now, dict(self.status))
            requested = self.status.get("tool_change_requested", False)
            seq = self.status.get("tool_change_seq")
            if self.auto_confirm and requested and seq != confirmed:
                # once per request, naming the request it answers
                # (button gates BG-17)
                self.send({"cmd": "confirm_tool_change", "request": seq})
                confirmed = seq
        if "ok" in msg:
            self.replies.put(msg)
        return confirmed

    def heartbeat(self):
        """Every 0.5 s — not while `mute` is set (a page that stands still with
        its connection open, admission stage 3a); `last_beat`: the last one sent."""
        try:
            while not self.stop.wait(0.5):
                if self.mute.is_set():
                    continue
                self.last_beat = time.monotonic()
                self.send({"cmd": "heartbeat"})
        except Exception as exc:
            if not self.stop.is_set():
                self.error = str(exc)

    def mark(self):
        """A section's end: (t, n) under the record lock — every status frame
        stamped before t is in basis_history[:n], every one stamped after it
        is not (Codex R378 VM-I19)."""
        with self.record_lock:
            return time.monotonic(), len(self.basis_history)

    def request(self, cmd, *, mark=None, **kwargs):
        """`mark`: called with the section's end (t, n) and the command sent in
        ONE region under the record lock — no frame is stamped between the mark
        and the send (the latch-sticky section ends at the acknowledgement's
        send, Codex R378 VM-I19; a probe start's cursor, R382 VM-I24); a
        request refused before the send takes no mark, and a mark that raises
        sends nothing. `take` sends nothing under the lock, so the send cannot
        wait on the receiver."""
        if self.error:
            raise TransportLost(self.error)
        if mark is None:
            self.send({"cmd": cmd, **kwargs})
        else:
            with self.record_lock:
                mark((time.monotonic(), len(self.basis_history)))
                self.send({"cmd": cmd, **kwargs})
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.error:
                raise TransportLost(self.error)
            try:
                reply = self.replies.get(timeout=0.5)
            except queue.Empty:
                continue
            # hello, arm and safety_trip_ack are answered without a cmd field
            # (the reader's own frames — step 3 found the acknowledgement's);
            # the client sends one at a time, so their replies cannot shift.
            if reply.get("cmd") == cmd or (cmd in UNNAMED_REPLIES and "cmd" not in reply):
                if not reply["ok"]:
                    raise Refused(f"{cmd} refused: {reply.get('error')}")
                return reply
        raise NoReply(f"No gateway reply to {cmd}")

    # ── A start from idle in the start-question protocol (start message, the
    # joint head with the central Abort and F-G5X). An old client's raw start
    # gets "Reload the page to confirm this start". This client runs no
    # collision check of its own: it CLAIMS a finished check of the shown
    # publication (`check` ended / full-clear at the origin's version — none
    # without one), so a verified start stays verified and F-G5X's read slot
    # still reads; when the gateway ASKS, it answers that ask's consent
    # (`unchecked` where offered: the run unverified, no coordinate read) with
    # the identical job, once. Every ask is kept (`start_asks`) for the cases.
    START_CMDS = ("cycle_start", "auto_step", "auto_run")

    def _raw_reply(self, cmd, payload):
        """ONE command and its reply, ok or not (a start's ask is a not-ok reply)."""
        if self.error:
            raise TransportLost(self.error)
        self.send({"cmd": cmd, **payload})
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if self.error:
                raise TransportLost(self.error)
            try:
                reply = self.replies.get(timeout=0.5)
            except queue.Empty:
                continue
            if reply.get("cmd") == cmd:
                return reply
        raise NoReply(f"No gateway reply to {cmd}")

    def start_program(self, cmd, *, consent_kind="unchecked", **kwargs):
        """`cmd` from idle with its question answered; the final reply, or
        Refused like `request`."""
        if cmd not in self.START_CMDS:
            raise ValueError(f"{cmd} is no start")
        self.start_attempt += 1
        origin = self.preview_origin or {}
        base = {**kwargs, "attempt": self.start_attempt}
        if "program_id" not in base and self.status.get("program_id") is not None:
            base["program_id"] = self.status["program_id"]
        if "check" not in base:
            base["check"] = ({"calc": "ended", "result": "full-clear", "version": origin["version"]}
                             if isinstance(origin.get("version"), int) else {"calc": "none"})
        reply = self._raw_reply(cmd, base)
        ask = reply.get("ask")
        if not reply.get("ok") and isinstance(ask, dict):
            self.start_asks.append(ask)
            offers = ask.get("offers") or []
            if consent_kind not in offers:
                # `unchecked` is offered by every ask (start_ask.offers_for):
                # an ask without the kind asked for is a finding, never a pick
                raise Refused(f"{cmd} asked without offering {consent_kind}: {offers}")
            reply = self._raw_reply(cmd, {**base, "consent": {"ask_id": ask["ask_id"], "kind": consent_kind}})
        if not reply.get("ok"):
            raise Refused(f"{cmd} refused: {reply.get('error')}")
        return reply

    def prepare(self, joint_count=6):
        import linuxcnc
        stat = linuxcnc.stat()

        def wait_state(state, label):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.error:
                    raise RuntimeError(self.error)
                stat.poll()
                # Commands acknowledge submission; both controller and
                # broadcast/policy snapshot must have observed the transition.
                ready = self.status.get("is_estop") is False
                if state == linuxcnc.STATE_ON:
                    ready = ready and self.status.get("is_enabled") is True
                if stat.task_state == state and ready:
                    return
                time.sleep(0.05)
            raise RuntimeError(f"Simulator did not reach {label}")

        # Give the connected/heartbeat HAL pins one update before power-on.
        time.sleep(1)
        stat.poll()
        if stat.task_state == linuxcnc.STATE_ESTOP:
            self.request("estop_reset")
            wait_state(linuxcnc.STATE_ESTOP_RESET, "E-stop reset")
        stat.poll()
        if stat.task_state != linuxcnc.STATE_ON:
            self.request("machine_on")
            wait_state(linuxcnc.STATE_ON, "machine ON")
        self.request("home_all")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            stat.poll()
            if all(stat.homed[:joint_count]) and stat.inpos:
                return
            time.sleep(0.1)
        raise RuntimeError("Simulator homing did not complete")

    def close(self, strict=False):
        """Abort and disarm, then close. `strict` (the native stage) raises a
        failed abort / disarm — its own ending must not be silent (R287)."""
        failure = None
        if self.ws:
            try:
                self.request("abort")
                self.request("arm", armed=False)
            except Exception as e:
                failure = e  # socket loss itself triggers the gateway's stop path
            self.stop.set()
            self.ws.close()
        for thread in self.threads:
            thread.join(timeout=3)
        if strict and failure is not None:
            raise RuntimeError(f"the client's ending failed: {failure}")


def gateway_load(path, token):
    """Load `path` the way the operator does: the gateway's own load_file —
    the only load it takes as the LOADED program (review R15 B2: a bare
    program_open is a STAT.file flip it ignores, and the preview never
    follows it). load_file needs an armed client: a short one of its own,
    which disarms before it closes — an armed client's disconnect would
    abort the machine. Returns the reply; raises on a refusal."""
    client = SimulatorClient(token, session="test-suite-live-load")
    client.start()
    try:
        return client.request("load_file", path=str(path))
    finally:
        try:
            client.request("arm", armed=False)
        finally:
            client.stop.set()
            client.ws.close()
            for thread in client.threads:
                thread.join(timeout=3)
