"""Macro files in the gateway (package 5, stage B; plan makros.plan.md
Fassung 3, Codex VP69-01..03): the start claims every MDI/AUTO start takes,
the write admission under _source_lock, the macro routes, the program-name
exclusion, the macro folder's state and the run_macro command.

Real gateway module under the fake linuxcnc (pytest only)."""
import asyncio
import json
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()   # MUST precede `import gateway`
import gateway  # noqa: E402
import gw_link  # noqa: E402
import gw_state  # noqa: E402
import gw_start  # noqa: E402
import gw_lane  # noqa: E402
import gw_sources  # noqa: E402
import gw_files  # noqa: E402
import gw_facts  # noqa: E402
import link_fixture  # noqa: E402
import gateway_source  # noqa: E402
from link_fixture import connect_fake, current, use  # noqa: E402
from tool_io_fixture import publish_reader  # noqa: E402
import macro_files  # noqa: E402

CONTROLLER_RESTS = True        # link_fixture: what a test does not say of the controller is at rest

FACE = """(MACRO Face top)
(UNITS mm)
(PARAM 1 depth "Depth" length 0.5 min=0 max=5)
(PARAM 2 feed "Feed" feed 600 min=1)
o<face_top> sub
  M73
  G21 G90 G94
  G1 Z[-#1] F#2
o<face_top> endsub
"""
PARK = "(FRAME machine)\no<park> sub\nG53 G0 Z0\no<park> endsub\n"
# the real binding's values (fake_linuxcnc carries the same)
RCS_DONE, RCS_EXEC, RCS_ERROR = 1, 2, 3
EXEC_ERROR, EXEC_DONE = 1, 2
REFUSALS = json.loads((Path(__file__).resolve().parents[1] / "scripts" / "test_fixtures"
                       / "macro_refusals.json").read_text())


def _run(coro):
    gw_link._cmd_lock = None
    gw_lane._source_lock = None
    return asyncio.run(coro)


def rev(text):
    return macro_files.revision_of(text.encode())


class _Cmd:
    """A CMD with the binding's method NAMES (mdi / auto / mode) — the start
    hook reads them; serials count up like the binding's."""
    def __init__(self):
        self.calls = []
        self.serial = 0
        self.fail_mdi = False
        self.on_mode = None

    def mdi(self, text):
        if self.fail_mdi:
            raise linuxcnc.error("NML write failed")
        self.serial += 1
        self.calls.append(("mdi", text))

    def auto(self, code, *a):
        self.serial += 1
        self.calls.append(("auto", code) + a)

    def mode(self, m):
        self.serial += 1
        self.calls.append(("mode", m))
        current().stat.task_mode = m
        if self.on_mode:
            self.on_mode()

    def wait_complete(self, *_a):
        return 1


class _Base(unittest.TestCase):
    def setUp(self):
        self.cmd = _Cmd()
        connect_fake(self, cmd=self.cmd)
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        current().stat.task_mode = linuxcnc.MODE_MDI
        current().stat.enabled = True
        current().stat.state = 1
        gw_start._source_claims.clear()
        self.addCleanup(gw_start._source_claims.clear)
        # every macro write names an armed writer (button gates BG-14)
        from writer_fixture import armed_writer
        self.conn_key = armed_writer(self, tool_change=None)


class StartClaims(_Base):
    def test_a_start_is_claimed_until_the_controller_is_through(self):
        _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=None))
        self.assertEqual([(c.what, c.state, c.serial) for c in gw_start._source_claims], [("mdi", "sent", 1)])
        S = current().stat
        for echo, state, interp in [(0, 1, linuxcnc.INTERP_IDLE),          # task has not seen it
                                    (1, RCS_EXEC, linuxcnc.INTERP_IDLE),   # still executing
                                    (1, 1, linuxcnc.INTERP_READING)]:      # done, interpreter busy
            S.echo_serial_number, S.state, S.interp_state = echo, state, interp
            gw_start._release_start_claims()
            self.assertEqual(len(gw_start._source_claims), 1, (echo, state, interp))
        S.echo_serial_number, S.state, S.interp_state = 1, 1, linuxcnc.INTERP_IDLE
        gw_start._release_start_claims()
        self.assertEqual(gw_start._source_claims, [])

    def test_only_reading_commands_are_starts(self):
        _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mode, linuxcnc.MODE_MDI), wait=None))
        _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, linuxcnc.AUTO_PAUSE), wait=None))
        self.assertEqual(gw_start._source_claims, [])
        for code in (linuxcnc.AUTO_RUN, linuxcnc.AUTO_STEP, linuxcnc.AUTO_RESUME):
            _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.auto, code), wait=None))
        self.assertEqual([c.what for c in gw_start._source_claims], ["auto"] * 3)

    def test_a_command_that_never_left_drops_its_claim(self):
        self.cmd.fail_mdi = True
        with self.assertRaises(linuxcnc.error):
            _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=None))
        self.assertEqual([c.state for c in gw_start._source_claims], ["unsent"])
        gw_start._release_start_claims()
        self.assertEqual(gw_start._source_claims, [])

    def test_a_cancelled_handler_keeps_its_claim(self):
        # the write went out; the handler waiting for it is cancelled (an
        # abort preempting it, a disconnect) — the claim stays until the
        # status poller proves the controller through
        release = threading.Event()

        class _Slow(_Cmd):
            def wait_complete(self, *_a):
                release.wait(2)
                return -1
        cmd = _Slow()
        use(self, cmd=cmd)

        async def go():
            t = asyncio.ensure_future(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G0 X1"), wait=5))
            await asyncio.sleep(0.05)
            t.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await t
        _run(go())
        self.assertEqual([(c.state, c.serial) for c in gw_start._source_claims], [("sent", 1)])

    def _poll(self, at=None, **values):
        for k, v in values.items():
            setattr(current().stat, k, v)
        gw_start._release_start_claims(at)
        return len(gw_start._source_claims)

    def test_only_a_positive_completion_releases_a_claim(self):
        # Codex R70 VP-I30: "not RCS_EXEC" proved nothing — task reports
        # RCS_ERROR for a LATER command it refused while the MDI still waits
        # in its queue. Release: RCS_DONE (task's DONE needs every queue
        # empty and the interpreter idle) at an echo >= the claim's serial;
        # every value known.
        _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "o<park> call"), wait=None))
        done = dict(echo_serial_number=1, state=RCS_DONE, interp_state=linuxcnc.INTERP_IDLE,
                    queued_mdi_commands=0, exec_state=EXEC_DONE)
        for over in [dict(state=RCS_ERROR, echo_serial_number=2, queued_mdi_commands=1),   # Codex's counterprobe
                     dict(state=RCS_ERROR, echo_serial_number=2),   # a later command's error is not this start's
                     dict(echo_serial_number=None), dict(state=None), dict(interp_state=None),
                     dict(state=RCS_EXEC), dict(echo_serial_number=0),
                     dict(interp_state=linuxcnc.INTERP_READING)]:
            for _ in range(3):
                self.assertEqual(self._poll(**{**done, **over}), 1, over)
            self.assertIsNotNone(gw_sources._write_admission_refusal(self.conn_key), over)
        self.assertEqual(self._poll(**done), 0)

    def test_a_refused_start_releases_only_on_its_own_proof(self):
        # The error path needs its own proof: the start's OWN error (the echo
        # IS its serial — task read nothing after it), nothing queued, task's
        # execution done, the interpreter idle, over two polls >= 20 ms
        # apart (task moves a queued line on within a cycle). Unknown keeps.
        _run(gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "G1 X1 F"), wait=None))
        err = dict(echo_serial_number=1, state=RCS_ERROR, interp_state=linuxcnc.INTERP_IDLE,
                   queued_mdi_commands=0, exec_state=EXEC_DONE)
        t = time.monotonic() + 1
        for over in [dict(queued_mdi_commands=1), dict(queued_mdi_commands=None), dict(exec_state=None),
                     dict(exec_state=EXEC_ERROR), dict(interp_state=linuxcnc.INTERP_WAITING),
                     dict(echo_serial_number=2), dict(echo_serial_number=None)]:
            for _ in range(3):
                t += 0.05
                self.assertEqual(self._poll(t, **{**err, **over}), 1, over)
        t += 0.05
        self.assertEqual(self._poll(t, **err), 1, "one poll is no proof")
        self.assertEqual(self._poll(t + 0.005, **err), 1, "nor two within 20 ms")
        self.assertEqual(self._poll(t + 0.03, **{**err, "queued_mdi_commands": 1}), 1)
        self.assertEqual(self._poll(t + 0.06, **err), 1, "a poll without the proof starts it again")
        self.assertEqual(self._poll(t + 0.09, **err), 0)

    def test_a_claim_without_its_serial_or_seen_before_its_send_stays(self):
        done = dict(echo_serial_number=5, state=RCS_DONE, interp_state=linuxcnc.INTERP_IDLE)
        c = gw_start._StartClaim("mdi")
        c.state, c.serial, c.sent_t = "sent", None, time.monotonic()
        gw_start._source_claims.append(c)
        self.assertEqual(self._poll(**done), 1, "no serial: no echo can be past it")
        c.serial = 1
        self.assertEqual(self._poll(c.sent_t - 0.01, **done), 1, "a status read before the send proves nothing")
        self.assertEqual(self._poll(**done), 0)

    def test_a_write_waits_for_every_claim_and_for_an_idle_interpreter(self):
        self.assertIsNone(gw_sources._write_admission_refusal(self.conn_key))
        gw_start._source_claims.append(gw_start._StartClaim("mdi"))
        self.assertIn("starting or running", gw_sources._write_admission_refusal(self.conn_key))
        gw_start._source_claims.clear()
        current().stat.interp_state = linuxcnc.INTERP_READING
        self.assertIn("runs", gw_sources._write_admission_refusal(self.conn_key))

    def test_no_command_reaches_the_controller_around_the_start_hook(self):
        src = gateway_source.text()
        self.assertEqual(re.findall(r"CMD\.(?:mdi|auto)\s*\(", src), [],
                         "every MDI/AUTO goes through _cmd_blocking, where the start is claimed")


class _Folder(_Base):
    """A macro folder, a program folder and a config folder in a temp dir;
    macro_dir_state patched to describe them."""
    def setUp(self):
        super().setUp()
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        root = Path(t.name)
        self.mdir, self.nc, self.cfg = root / "macros", root / "nc", root / "cfg"
        for d in (self.mdir, self.nc, self.cfg):
            d.mkdir()
        (self.mdir / "face_top.ngc").write_text(FACE)
        (self.mdir / "park.ngc").write_text(PARK)
        self.state = {"dir": str(self.mdir), "problems": [], "prefix": str(self.nc),
                      "subroutine_dirs": [str(self.mdir)], "cwd": str(self.cfg)}
        p = patch.object(gw_files, "macro_dir_state", lambda: {**self.state, "problems": list(self.state["problems"])})
        p.start()
        self.addCleanup(p.stop)
        p2 = patch.object(gw_files, "get_nc_files_dir", lambda: str(self.nc))
        p2.start()
        self.addCleanup(p2.stop)


class Routes(_Folder):
    def setUp(self):
        super().setUp()
        p = patch.object(gateway, "WEBUI_TOKEN", "t")
        p.start()
        self.addCleanup(p.stop)

    def call(self, method, url, auth=True, **kw):
        async def go():
            gw_lane._source_lock = None
            transport = httpx.ASGITransport(app=gateway.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                return await c.request(method, url, headers={"X-Auth-Token": "t", "X-Conn-Key": self.conn_key}
                                       if auth else {}, **kw)
        return asyncio.run(go())

    def test_every_route_needs_the_token(self):
        for m, u in [("GET", "/macros"), ("GET", "/macro?name=park"), ("PUT", "/macro?name=x&base=new"),
                     ("DELETE", f"/macro?name=park&base={rev(PARK)}"), ("POST", "/macro-upload")]:
            self.assertEqual(self.call(m, u, auth=False).status_code, 401, u)

    def test_the_list_says_what_runs_and_why_not(self):
        (self.mdir / "broken.ngc").write_text("(PARM)\no<broken> sub\no<broken> endsub\n")
        (self.nc / "park.ngc").write_text("G0 X0\n")   # a program shadowing park
        body = self.call("GET", "/macros").json()
        by = {m["name"]: m for m in body["macros"]}
        self.assertTrue(by["face_top"]["runnable"])
        self.assertEqual(by["face_top"]["revision"], rev(FACE))
        self.assertEqual([p["key"] for p in by["face_top"]["params"]], ["depth", "feed"])
        self.assertIn("Shadowed by", by["park"]["reason"])
        self.assertIn("Header error", by["broken"]["reason"])
        r = self.call("GET", "/macro?name=face_top")
        self.assertEqual((r.text, r.headers["X-Macro-Revision"]), (FACE, rev(FACE)))

    def test_save_is_bound_to_its_base(self):
        r = self.call("PUT", "/macro?name=new_one&base=new", content=b"o<new_one> sub\no<new_one> endsub\n")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.call("PUT", "/macro?name=new_one&base=new", content=b"x").status_code, 409)
        r = self.call("PUT", f"/macro?name=face_top&base={rev('old')}", content=b"x")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Changed on disk", r.json()["detail"]["reason"])
        self.assertEqual((self.mdir / "face_top.ngc").read_text(), FACE)
        r = self.call("PUT", f"/macro?name=face_top&base={rev(FACE)}", content=FACE.replace("600", "700").encode())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["macro"]["revision"], rev(FACE.replace("600", "700")))

    def test_no_write_while_a_start_is_open(self):
        gw_start._source_claims.append(gw_start._StartClaim("mdi"))
        r = self.call("PUT", f"/macro?name=face_top&base={rev(FACE)}", content=b"changed")
        self.assertEqual(r.status_code, 409)
        self.assertIn("starting or running", r.json()["detail"]["reason"])
        self.assertEqual((self.mdir / "face_top.ngc").read_text(), FACE)

    def test_a_program_name_is_no_macro_name_and_back(self):
        (self.nc / "taken.ngc").write_text("G0 X0\n")
        r = self.call("PUT", "/macro?name=taken&base=new", content=b"o<taken> sub\no<taken> endsub\n")
        self.assertEqual(r.status_code, 409)
        self.assertIn("Name taken by a program", r.json()["detail"]["reason"])
        r = self.call("POST", "/upload", files={"file": ("face_top.ngc", b"G0 X1\n")})
        self.assertEqual(r.status_code, 409)
        self.assertIn("Name taken by a macro", r.json()["detail"]["reason"])
        self.assertFalse((self.nc / "face_top.ngc").exists())
        self.assertEqual(self.call("POST", "/upload", files={"file": ("other.ngc", b"G0 X1\n")}).status_code, 200)
        # only the exact name the interpreter opens shadows
        self.assertEqual(self.call("POST", "/upload", files={"file": ("Face_top.ngc", b"G0 X1\n")}).status_code, 200)

    def test_a_replacing_import_is_bound_to_the_confirmed_revision(self):
        r = self.call("POST", "/macro-upload", files={"file": ("face_top.ngc", FACE.encode())})
        self.assertEqual(r.status_code, 409)
        r1 = r.json()["detail"]["revision"]
        self.assertEqual(r1, rev(FACE))
        # client B saves r2 meanwhile; A's confirmation still names r1
        r2 = FACE.replace("600", "650")
        self.assertEqual(self.call("PUT", f"/macro?name=face_top&base={r1}", content=r2.encode()).status_code, 200)
        r = self.call("POST", f"/macro-upload?replace={r1}", files={"file": ("face_top.ngc", b"A's import")})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["revision"], rev(r2))
        self.assertEqual((self.mdir / "face_top.ngc").read_text(), r2, "B's save survives")
        r = self.call("POST", f"/macro-upload?replace={rev(r2)}", files={"file": ("face_top.ngc", FACE.encode())})
        self.assertEqual(r.status_code, 200, r.text)

    def test_delete_is_bound_to_its_base(self):
        self.assertEqual(self.call("DELETE", f"/macro?name=park&base={rev('x')}").status_code, 409)
        self.assertTrue((self.mdir / "park.ngc").exists())
        self.assertEqual(self.call("DELETE", f"/macro?name=park&base={rev(PARK)}").status_code, 200)
        self.assertFalse((self.mdir / "park.ngc").exists())

    def test_a_rename_is_one_step_bound_to_the_old_revision(self):
        # the editor dialog's file name (operator 2026-10-03): the text under
        # the new name, the old file gone — only while the old file is still
        # the revision the editor read, and only to a free name
        moved = FACE.replace("o<face_top>", "o<face_flat>")
        url = "/macro?name=face_flat&base=new&rename_from=face_top&rename_base="
        r = self.call("PUT", url + rev("someone else's"), content=moved.encode())
        self.assertEqual(r.status_code, 409)
        self.assertIn("Changed on disk", r.json()["detail"]["reason"])
        self.assertEqual((self.mdir / "face_top.ngc").read_text(), FACE)
        self.assertFalse((self.mdir / "face_flat.ngc").exists())
        r = self.call("PUT", "/macro?name=park&base=new&rename_from=face_top&rename_base=" + rev(FACE), content=b"x")
        self.assertEqual(r.status_code, 409, "the new name is taken")
        self.assertEqual(((self.mdir / "park.ngc").read_text(), (self.mdir / "face_top.ngc").read_text()), (PARK, FACE))
        gw_start._source_claims.append(gw_start._StartClaim("mdi"))
        r = self.call("PUT", url + rev(FACE), content=moved.encode())
        self.assertEqual(r.status_code, 409, "no rename while a start is open")
        gw_start._source_claims.clear()
        self.assertTrue((self.mdir / "face_top.ngc").exists())
        r = self.call("PUT", url + rev(FACE), content=moved.encode())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["macro"]["name"], "face_flat")
        self.assertEqual((self.mdir / "face_flat.ngc").read_text(), moved)
        self.assertFalse((self.mdir / "face_top.ngc").exists())
        for bad in ["/macro?name=x2&base=" + rev(PARK) + "&rename_from=park&rename_base=" + rev(PARK),
                    "/macro?name=x2&base=new&rename_from=park&rename_base=nope",
                    "/macro?name=park&base=new&rename_from=park&rename_base=" + rev(PARK)]:
            self.assertEqual(self.call("PUT", bad, content=b"x").status_code, 400, bad)

    def test_a_rename_whose_old_name_cannot_leave_renames_nothing(self):
        def refuse(path):
            raise PermissionError(13, "Permission denied", path)
        moved = PARK.replace("o<park>", "o<park2>")
        with patch.object(gw_files, "_unlink_renamed", refuse):
            r = self.call("PUT", "/macro?name=park2&base=new&rename_from=park&rename_base=" + rev(PARK),
                          content=moved.encode())
        self.assertEqual(r.status_code, 500)
        self.assertIn("Not renamed", r.json()["detail"])
        self.assertEqual((self.mdir / "park.ngc").read_text(), PARK)
        self.assertFalse((self.mdir / "park2.ngc").exists(), "the new name left again")

    def test_the_tool_table_downloads_as_linuxcnc_reads_it(self):
        table = self.cfg / "tool.tbl"
        table.write_bytes(b"T1 P1 Z12.5 D6 ;end mill\nT2 P2 Z-3 D10 ;\xc3\xa4\n")
        with patch.object(gw_sources, "get_tool_tbl_path", lambda: str(table)):
            self.assertEqual(self.call("GET", "/tool-table", auth=False).status_code, 401)
            r = self.call("GET", "/tool-table")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.content, table.read_bytes())
            self.assertEqual(r.headers["X-File-Name"], "tool.tbl")
            table.unlink()
            self.assertEqual(self.call("GET", "/tool-table").status_code, 404)
        with patch.object(gw_sources, "get_tool_tbl_path", lambda: None):
            self.assertEqual(self.call("GET", "/tool-table").status_code, 404)

    def test_names_outside_the_rule_are_refused(self):
        for n in ["Park", "../x", "a-b", ""]:
            self.assertIn(self.call("GET", f"/macro?name={n}").status_code, (400, 422), n)


class DelayedWrite(_Folder):
    def test_a_slow_write_meets_a_start_and_publishes_nothing(self):
        path = str(self.mdir / "face_top.ngc")

        async def chunks():
            yield b"part one "
            # a start arrives while the body still streams in
            gw_start._source_claims.append(gw_start._StartClaim("mdi"))
            yield b"part two"

        async def go():
            with self.assertRaises(gateway.HTTPException) as e:
                await gw_files._atomic_stream_write(chunks(), path, 1000, replace=True,
                                                   gate=gw_files._macro_write_gate(self.state, path, rev(FACE), self.conn_key))
            return e.exception
        e = _run(go())
        self.assertEqual(e.status_code, 409)
        self.assertEqual(Path(path).read_text(), FACE)
        self.assertEqual([p for p in os.listdir(self.mdir) if p.endswith(".part")], [], "no temp left")


def _body(text):
    """A request whose body streams `text` (what put_macro reads)."""
    async def chunks():
        yield text.encode()
    return SimpleNamespace(stream=chunks)


async def _until(fn, what):
    for _ in range(500):
        if fn():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out: {what}")


def _held(match):
    """A blocking replacement for a file operation: calls on `match` wait
    for `release` (and say so on `entered`); the rest pass through."""
    entered, release = threading.Event(), threading.Event()

    def wrap(real):
        def op(*a, **k):
            if str(a[-1] if len(a) > 1 else a[0]) == str(match):
                entered.set()
                if not release.wait(8):
                    raise RuntimeError("never released")
            return real(*a, **k)
        return op
    return entered, release, wrap


class CancelledWrites(_Folder):
    """Codex R70 VP-I29: a thread cannot be cancelled. A writer whose task is
    cancelled holds _source_lock until its publish — a rename's removal and a
    rollback too — has ENDED, through a second cancel as well. Each case
    holds the file operation, cancels the request twice and checks that no
    start and no second writer gets in between, and that nothing a second
    writer was told is saved is removed afterwards."""

    async def _cancel_twice(self, task, entered):
        await _until(entered.is_set, "the file operation began")
        task.cancel()
        await asyncio.sleep(0.02)
        task.cancel()
        await asyncio.sleep(0.1)
        self.assertTrue(gw_lane._get_source_lock().locked(), "the cancelled writer still holds the lock")

    def _start_after(self, target):
        """A start (MDI through _cmd_blocking) that records the macro file
        as the interpreter would read it at that moment."""
        seen, cmd = [], self.cmd

        class _Reading:
            """the installed channel, its mdi recording the file first"""
            def __getattr__(self, name):
                return getattr(cmd, name)

            def mdi(self, text):
                seen.append(Path(target).read_text() if Path(target).exists() else None)
                cmd.mdi(text)
        use(self, cmd=_Reading())

        async def start():
            async with gw_link._get_cmd_lock():
                await gw_lane._cmd_blocking(gw_link.link(), gw_link.op(linuxcnc.command.mdi, "o<park> call"),
                                            wait=None)
        return seen, start

    def test_a_cancelled_publish_keeps_a_start_out_until_it_ended(self):
        target = self.mdir / "park.ngc"
        newer = PARK + "; saved by the cancelled request\n"
        entered, release, wrap = _held(target)
        seen, start = self._start_after(target)

        async def go():
            first = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(newer), name="park", base=rev(PARK),
                                                            rename_from=None, rename_base=None))
            try:
                await self._cancel_twice(first, entered)
                second = asyncio.ensure_future(start())
                await asyncio.sleep(0.1)
                self.assertEqual(seen, [], "no start while the publish runs")
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
            await second
        with patch.object(gateway.os, "replace", wrap(os.replace)):
            _run(go())
        self.assertEqual(seen, [newer], "the start read the file after the publish had ended")

    def test_a_cancelled_create_keeps_a_start_out_until_its_link_ended(self):
        target = self.mdir / "fresh.ngc"
        text = "o<fresh> sub\no<fresh> endsub\n"
        entered, release, wrap = _held(target)
        seen, start = self._start_after(target)

        async def go():
            first = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(text), name="fresh", base="new",
                                                            rename_from=None, rename_base=None))
            try:
                await self._cancel_twice(first, entered)
                second = asyncio.ensure_future(start())
                await asyncio.sleep(0.1)
                self.assertEqual(seen, [], "no start while the publish runs")
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
            await second
        with patch.object(gateway.os, "link", wrap(os.link)):
            _run(go())
        self.assertEqual(seen, [text])

    def test_a_cancelled_rename_keeps_a_second_writer_out_until_it_ended(self):
        # Codex's counterprobe: the second client's save under the old name
        # was acknowledged and then removed by the released first worker
        moved = PARK.replace("o<park>", "o<park2>")
        newer = PARK + "; the second client's save\n"
        entered, release, wrap = _held(self.mdir / "park.ngc")

        async def go():
            first = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(moved), name="park2", base="new",
                                                            rename_from="park", rename_base=rev(PARK)))
            try:
                await self._cancel_twice(first, entered)
                second = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(newer), name="park", base=rev(PARK),
                                                                 rename_from=None, rename_base=None))
                await asyncio.sleep(0.1)
                self.assertFalse(second.done(), "the second writer waits for the rename's end")
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
            with self.assertRaises(gateway.HTTPException) as e:
                await second
            return e.exception
        with patch.object(gw_files, "_unlink_renamed", wrap(gw_files._unlink_renamed)):
            e = _run(go())
        self.assertEqual(e.status_code, 409)
        self.assertEqual((e.detail["kind"], e.detail["revision"]), ("conflict", None),
                         "the second save is told the file is gone — never acknowledged and then removed")
        self.assertEqual((self.mdir / "park2.ngc").read_text(), moved)
        self.assertFalse((self.mdir / "park.ngc").exists())

    def test_a_cancelled_rollback_keeps_a_second_writer_out_until_it_ended(self):
        # the old name cannot leave, so the new file leaves again — a save
        # of the new name in between would be removed by that rollback
        moved = PARK.replace("o<park>", "o<park2>")
        other = "o<park2> sub\n; the second client's macro\no<park2> endsub\n"
        entered, release, wrap = _held(self.mdir / "park2.ngc")

        def refuse(path):
            raise PermissionError(13, "Permission denied", path)

        async def go():
            first = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(moved), name="park2", base="new",
                                                            rename_from="park", rename_base=rev(PARK)))
            try:
                await self._cancel_twice(first, entered)
                second = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(other), name="park2", base="new",
                                                                 rename_from=None, rename_base=None))
                await asyncio.sleep(0.1)
                self.assertFalse(second.done(), "the second writer waits for the rollback's end")
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
            return await second
        with patch.object(gw_files, "_unlink_renamed", refuse), \
                patch.object(gw_files, "_safe_unlink", wrap(gw_files._safe_unlink)):
            r = _run(go())
        self.assertTrue(r["ok"])
        self.assertEqual((self.mdir / "park2.ngc").read_text(), other, "the acknowledged save survives")
        self.assertEqual((self.mdir / "park.ngc").read_text(), PARK)

    def test_a_cancelled_delete_keeps_a_second_writer_out_until_it_ended(self):
        target = self.mdir / "park.ngc"
        entered, release, wrap = _held(target)

        async def go():
            first = asyncio.ensure_future(gateway.delete_macro(x_conn_key=self.conn_key, name="park", base=rev(PARK)))
            try:
                await self._cancel_twice(first, entered)
                second = asyncio.ensure_future(gateway.put_macro(x_conn_key=self.conn_key, request=_body(PARK), name="park", base="new",
                                                                 rename_from=None, rename_base=None))
                await asyncio.sleep(0.1)
                self.assertFalse(second.done(), "the second writer waits for the removal's end")
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await first
            return await second
        with patch.object(gateway.os, "unlink", wrap(os.unlink)):
            r = _run(go())
        self.assertTrue(r["ok"], "the delete ended first; the create then found the name free")
        self.assertEqual(target.read_text(), PARK)


class RefusalShape(Routes):
    """Codex R70 VP-I31: a 409 says what kind of refusal it is, and a disk
    conflict carries the revision on disk, read under the same lock — the
    editor's Keep editing rebases on exactly it. The body per kind is
    scripts/test_fixtures/macro_refusals.json, which the browser mock reads."""

    def detail(self, r, kind):
        self.assertEqual(r.status_code, 409, r.text)
        d = r.json()["detail"]
        spec = REFUSALS[kind]
        self.assertEqual(sorted(d), sorted(spec["keys"]), kind)
        self.assertEqual((d["error"], d["kind"]), ("refused", spec["kind"]), kind)
        if "reason" in spec:
            self.assertEqual(d["reason"], spec["reason"], kind)
        return d

    def test_every_refusal_has_its_shape(self):
        d = self.detail(self.call("PUT", f"/macro?name=face_top&base={rev('old')}", content=b"x"), "conflict")
        self.assertEqual((d["name"], d["revision"]), ("face_top", rev(FACE)))
        d = self.detail(self.call("DELETE", f"/macro?name=face_top&base={rev('old')}"), "conflict")
        self.assertEqual(d["revision"], rev(FACE))
        d = self.detail(self.call("PUT", "/macro?name=park&base=new", content=b"x"), "exists")
        self.assertEqual((d["name"], d["revision"]), ("park", rev(PARK)))
        # a rename whose OLD file moved on: the conflict names the old file
        d = self.detail(self.call("PUT", f"/macro?name=face2&base=new&rename_from=face_top&rename_base={rev('old')}",
                                  content=b"x"), "conflict")
        self.assertEqual((d["name"], d["revision"]), ("face_top", rev(FACE)))
        d = self.detail(self.call("POST", f"/macro-upload?replace={rev('old')}",
                                  files={"file": ("face_top.ngc", b"x")}), "conflict")
        self.assertEqual(d["revision"], rev(FACE))
        (self.nc / "taken.ngc").write_text("G0 X0\n")
        self.detail(self.call("PUT", "/macro?name=taken&base=new", content=b"x"), "taken")
        gw_start._source_claims.append(gw_start._StartClaim("mdi"))
        self.detail(self.call("PUT", f"/macro?name=face_top&base={rev(FACE)}", content=b"x"), "busy")
        gw_start._source_claims.clear()
        current().stat.interp_state = linuxcnc.INTERP_READING
        self.detail(self.call("PUT", f"/macro?name=face_top&base={rev(FACE)}", content=b"x"), "busy")
        current().stat.interp_state = linuxcnc.INTERP_IDLE
        (self.mdir / "park.ngc").unlink()
        d = self.detail(self.call("PUT", f"/macro?name=park&base={rev(PARK)}", content=b"x"), "deleted")
        self.assertIsNone(d["revision"])
        self.assertEqual((self.mdir / "face_top.ngc").read_text(), FACE, "nothing refused was written")


class FolderAdmission(Routes):
    """Codex R70 VP-I33: a macro is the FILE its name resolves to, a regular
    file inside the macro folder — one admission for the list, a read, a
    write and a start. A link inside the folder is followed; a link leading
    out of it (or to nothing) is no macro anywhere."""

    def setUp(self):
        super().setUp()
        self.outside = self.cfg / "outside.ngc"
        self.outside.write_text("o<escape> sub\n(private text outside the macro folder)\no<escape> endsub\n")
        (self.mdir / "escape.ngc").symlink_to(self.outside)
        (self.mdir / "alias.ngc").symlink_to(self.mdir / "park.ngc")
        (self.mdir / "nowhere.ngc").symlink_to(self.mdir / "gone.ngc")

    def test_one_admission_for_the_list_a_read_and_a_write(self):
        names = [m["name"] for m in self.call("GET", "/macros").json()["macros"]]
        self.assertEqual(names, ["alias", "face_top", "park"])
        r = self.call("GET", "/macro?name=alias")
        self.assertEqual((r.status_code, r.text), (200, PARK), "a link inside the folder is followed")
        outside = rev(self.outside.read_text())
        for n, says in (("escape", "leads out of the macro folder"), ("nowhere", "leads to no file")):
            for method, url, kw in [("GET", f"/macro?name={n}", {}),
                                    ("PUT", f"/macro?name={n}&base=new", {"content": b"x"}),
                                    ("PUT", f"/macro?name={n}&base={outside}", {"content": b"x"}),
                                    ("PUT", f"/macro?name=moved&base=new&rename_from={n}&rename_base={outside}",
                                     {"content": b"x"}),
                                    ("DELETE", f"/macro?name={n}&base={outside}", {}),
                                    ("POST", "/macro-upload", {"files": {"file": (f"{n}.ngc", b"x")}}),
                                    ("POST", f"/macro-upload?replace={outside}", {"files": {"file": (f"{n}.ngc", b"x")}})]:
                r = self.call(method, url, **kw)
                self.assertEqual(r.status_code, 403, (method, url, r.text))
                self.assertIn(f"{n}.ngc {says}", r.text)
        self.assertIn("private text", self.outside.read_text())
        self.assertTrue((self.mdir / "escape.ngc").is_symlink())
        self.assertFalse((self.mdir / "moved.ngc").exists())

    def test_a_pipe_or_a_directory_is_refused_at_once(self):
        """Codex R71 VP-I33 rest: the admission opened before it checked the
        type — a named pipe waited in open() for a writer (the list, a read,
        a start's gate under the lock), a directory raised from fdopen (500).
        Both are refused AT ONCE, by the descriptor's type."""
        import concurrent.futures
        os.mkfifo(self.mdir / "pipe.ngc")
        (self.mdir / "dir.ngc").mkdir()
        state = gw_files.macro_dir_state()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            for n in ("pipe", "dir"):
                job = ex.submit(gw_files._macro_bytes, state, str(self.mdir / f"{n}.ngc"))
                try:
                    exc = job.exception(timeout=1.0)
                except concurrent.futures.TimeoutError:
                    os.close(os.open(self.mdir / "pipe.ngc", os.O_WRONLY | os.O_NONBLOCK))   # free our own reader
                    job.exception(timeout=1.0)
                    self.fail(f"{n}.ngc: the admission waited in open()")
                self.assertIsInstance(exc, gw_files._MacroOutside, n)
                self.assertEqual(str(exc), f"{n}.ngc leads to no file")
        names = [m["name"] for m in self.call("GET", "/macros").json()["macros"]]
        self.assertEqual(names, ["alias", "face_top", "park"])
        for n in ("pipe", "dir"):
            for method, url, kw in [("GET", f"/macro?name={n}", {}),
                                    ("PUT", f"/macro?name={n}&base=new", {"content": b"x"}),
                                    ("DELETE", f"/macro?name={n}&base={'0' * 64}", {})]:
                r = self.call(method, url, **kw)
                self.assertEqual(r.status_code, 403, (method, url, r.text))
                self.assertIn(f"{n}.ngc leads to no file", r.text)
        self.assertTrue((self.mdir / "dir.ngc").is_dir())


class RunMacro(_Folder):
    def setUp(self):
        super().setUp()
        # on, homed and idle on the controller's own read (the macro's class
        # is judged there at the switch and the write, 3b-2 B); in MDI
        from test_button_gates import controller_reads
        controller_reads(current().stat, task_mode=linuxcnc.MODE_MDI)
        gw_start._skip_flag_unknown = False
        gw_start._rfl_task = gw_start._rfl_flag_task = None
        self.jog = False
        self.comp = False
        self.kins = None
        # the reader: fresh on the live connection, its jog pin the test's
        # `self.jog` at each read (None: unread), the compensation `self.comp`,
        # the kinematics `self.kins` (None: no pin — a fixed machine)
        case = self

        class Pins(dict):
            def get(self, field, default=None):
                return {"jog_active": case.jog, "z_eoffset_enable": case.comp, "z_eoffset": 0.0,
                        "kins_type": case.kins}.get(field, default)
        publish_reader(self, gateway, Pins())
        p = patch.object(gateway, "permission_reasons", lambda s: {})
        p.start()
        self.addCleanup(p.stop)

        async def cycles(n, timeout=1.0):
            return True
        p = patch.object(gateway, "_status_cycles", cycles)
        p.start()
        self.addCleanup(p.stop)

    def send(self, **over):
        from types import SimpleNamespace
        gw_state._shared_status = SimpleNamespace(estop=False, enabled=True, emc_enable_in=True, homed=True,
                                                 interp_state=linuxcnc.INTERP_IDLE, paused=False,
                                                 eoffset_enabled=False, eoffset_z=0.0, rotary_at_zero=True,
                                                 reader_fresh=True)
        msg = {"cmd": "run_macro", "name": "face_top", "args": [1.5, 400], "revision": rev(FACE)}
        msg.update(over)
        return _run(gateway.handle_command(msg, True))

    def mdis(self):
        return [c[1] for c in self.cmd.calls if c[0] == "mdi"]

    def test_the_built_line_runs_after_a_forced_mode_switch(self):
        self.assertEqual(current().stat.task_mode, linuxcnc.MODE_MDI, "already in MDI")
        r = self.send()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.cmd.calls, [("mode", linuxcnc.MODE_MDI), ("mdi", "o<face_top> call [1.5] [400]")],
                         "the switch is sent although task is in MDI: it empties the subroutine cache")
        self.assertEqual([(c.what, c.state) for c in gw_start._source_claims], [("run_macro", "sent")])

    def test_no_stop_waits_for_the_writer_a_macro_waits_for(self):
        async def go():
            source, turn = gw_lane._get_source_lock(), gw_link._get_cmd_lock()
            await source.acquire()
            macro = asyncio.ensure_future(gateway.handle_command(
                {"cmd": "run_macro", "name": "face_top", "args": [1.5, 400], "revision": rev(FACE)}, True))
            try:
                for _ in range(200):
                    if turn._open:
                        break
                    await asyncio.sleep(0.005)

                async def stop():
                    async with turn.stop() as guest:
                        return guest
                self.assertTrue(await asyncio.wait_for(stop(), 1))
                self.assertEqual(self.cmd.calls, [])
            finally:
                source.release()
            return await asyncio.wait_for(macro, 5)
        self.send(name="nothing")              # (the published state of `send`)
        self.cmd.calls.clear()
        r = _run(go())
        self.assertTrue(r["ok"], r)

    def test_the_compensation_on_since_the_snapshot_runs_nothing(self):
        # 3b-2 B: the macro's class (`probe`) on a current read — the
        # published snapshot said off; nothing is switched or sent
        from test_button_gates import closing_at_thread_read
        self.comp = True
        count, patch = closing_at_thread_read(0, lambda: None)
        with patch:
            r = self.send()
        self.assertEqual(count[0], 0, "refused before any write thread")
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertIsNotNone(r["error"])
        self.assertEqual(self.cmd.calls, [])
        self.assertEqual(gw_start._source_claims, [], "no start claim either")

    def test_the_class_reason_comes_before_the_jog_state(self):
        # the class is read first: refused there, the operator reads the
        # class's reason, not a jog pin unread at the same moment (the
        # switch's own admit would refuse too — with the jog's reason first)
        self.comp = True
        self.jog = None
        r = self.send()
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self.cmd.calls, [])

    def test_the_compensation_on_under_the_source_lock_takes_no_claim(self):
        # the class once more under the source lock, before the start claim:
        # the compensation turns on while the jog pin is read (after the
        # handler's first read) — no claim, no switch, no call
        case = self
        real_get = gw_state._reader_fresh_get

        def get(field):
            v = real_get(field)
            if field == "jog_active":
                case.comp = True
            return v
        p = patch.object(gw_state, "_reader_fresh_get", get)
        p.start()
        self.addCleanup(p.stop)
        r = self.send()
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self.cmd.calls, [])
        self.assertEqual(gw_start._source_claims, [], "no start claim")

    def _comp_on(self):
        self.comp = True

    def test_the_compensation_on_at_the_switchs_own_admit(self):
        # 3b-2 B: the forced switch to MDI is admitted in its own thread
        from test_button_gates import closing_at_thread_read
        count, patch = closing_at_thread_read(1, self._comp_on)
        with patch:
            r = self.send()
        self.assertEqual(count[0], 1)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self.cmd.calls, [], "no switch, no call")

    def test_the_compensation_on_at_the_calls_own_admit(self):
        from test_button_gates import closing_at_thread_read
        count, patch = closing_at_thread_read(2, self._comp_on)
        with patch:
            r = self.send()
        self.assertEqual(count[0], 2)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self.cmd.calls, [("mode", linuxcnc.MODE_MDI)], "the switch went out, no call")
        gw_start._release_start_claims()
        self.assertEqual(gw_start._source_claims, [], "the claim of the call that never went is dropped")

    # --- MT-I203 (Codex R747): with #3116 unknown the clear is the FIRST
    # write — the macro's class (with its FRAME) goes with it --------------
    def _flag_unknown_in_manual(self):
        gw_start._skip_flag_unknown = True          # the boot value
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        p = patch.object(gw_state, "_resolve_var_file_path", lambda: None)   # no parameter file touched
        p.start()
        self.addCleanup(p.stop)

    CLEAR = ("mdi", "#3116=0.000000")

    def test_flag_unknown_the_compensation_on_since_the_snapshot_writes_nothing(self):
        from test_button_gates import closing_at_thread_read
        self._flag_unknown_in_manual()
        self.comp = True
        count, patch_ = closing_at_thread_read(0, lambda: None)
        with patch_:
            r = self.send()
        self.assertEqual(count[0], 0, "refused before any write thread")
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self.cmd.calls, [], "neither the switch nor the flag line")
        self.assertTrue(gw_start._skip_flag_unknown, "the flag stays unknown")

    def test_flag_unknown_the_compensation_on_at_the_guards_switch(self):
        from test_button_gates import closing_at_thread_read
        self._flag_unknown_in_manual()
        count, patch_ = closing_at_thread_read(1, self._comp_on)
        with patch_:
            r = self.send()
        self.assertEqual(count[0], 1)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)})
        self.assertEqual(self.cmd.calls, [], "the guard's switch is refused in its own thread")
        self.assertTrue(gw_start._skip_flag_unknown)

    def test_flag_unknown_the_compensation_on_at_the_flag_line(self):
        from test_button_gates import closing_at_thread_read
        self._flag_unknown_in_manual()
        count, patch_ = closing_at_thread_read(2, self._comp_on)
        with patch_:
            r = self.send()
        self.assertEqual(count[0], 2)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("probe", True)},
                         "the class's reason, not 'not cleared'")
        self.assertEqual(self.cmd.calls, [("mode", linuxcnc.MODE_MDI)], "the switch went out, the flag line did not")
        self.assertTrue(gw_start._skip_flag_unknown, "the flag stays unknown")

    def test_flag_unknown_a_frame_machine_macro_in_tcp_at_the_flag_line(self):
        from test_button_gates import closing_at_thread_read
        self._switchable()
        self._flag_unknown_in_manual()
        count, patch_ = closing_at_thread_read(2, self._tcp_now)
        with patch_:
            r = self.send(name="park", args=[], revision=rev(PARK))
        self.assertEqual(count[0], 2)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("machineFrame", True)})
        self.assertEqual(self.cmd.calls, [("mode", linuxcnc.MODE_MDI)])
        self.assertTrue(gw_start._skip_flag_unknown)

    def test_flag_unknown_unchanged_clears_then_calls(self):
        self._flag_unknown_in_manual()
        r = self.send()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.cmd.calls, [("mode", linuxcnc.MODE_MDI), self.CLEAR, ("mode", linuxcnc.MODE_MDI),
                                          ("mdi", "o<face_top> call [1.5] [400]")])
        self.assertFalse(gw_start._skip_flag_unknown, "cleared")

    def _switchable(self):
        # a switchable machine whose raw 0 is the machine frame (XYZAC's TCP
        # config with identity first); the reader says which mode is in
        for name, value in (("_kins_is_switchable", lambda: True), ("_twp_capable", lambda: False),
                            ("_identity_first", lambda: True)):
            p = patch.object(link_fixture.home(name), name, value)
            p.start()
            self.addCleanup(p.stop)
        self.kins = 0

    def _tcp_now(self):
        self.kins = 1

    def test_a_frame_machine_macro_in_another_frame_since_the_snapshot(self):
        # the machineFrame half of the macro's admit (_gates_admit): the
        # snapshot said the machine frame, the controller is in TCP now
        self._switchable()
        r = self.send(name="park", args=[], revision=rev(PARK))
        self.assertTrue(r["ok"], r)
        self.cmd.calls.clear()
        gw_start._release_start_claims()
        self._tcp_now()
        from test_button_gates import closing_at_thread_read
        count, patch = closing_at_thread_read(0, lambda: None)
        with patch:
            r = self.send(name="park", args=[], revision=rev(PARK))
        self.assertEqual(count[0], 0, "refused before any write thread")
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("machineFrame", True)})
        self.assertIsNotNone(r["error"])
        self.assertEqual(self.cmd.calls, [])

    def test_a_frame_machine_macro_in_another_frame_at_the_switch(self):
        from test_button_gates import closing_at_thread_read
        self._switchable()
        count, patch = closing_at_thread_read(1, self._tcp_now)
        with patch:
            r = self.send(name="park", args=[], revision=rev(PARK))
        self.assertEqual(count[0], 1)
        self.assertEqual(r, {"ok": False, "error": gw_state._controller_gate_refusal("machineFrame", True)})
        self.assertEqual(self.cmd.calls, [])

    def test_another_revision_runs_nothing(self):
        r = self.send(revision=rev("what the operator saw"))
        self.assertFalse(r["ok"])
        self.assertIn("Macro changed — hold again", r["error"])
        self.assertEqual(self.cmd.calls, [])

    def test_a_jog_or_an_unknown_jog_state_runs_nothing(self):
        self.jog = True
        self.assertIn("A jog is active", self.send()["error"])
        self.jog = None
        self.assertIn("Jog state unknown", self.send()["error"])
        self.assertEqual(self.cmd.calls, [])

    def test_an_ignored_mode_switch_runs_nothing(self):
        self.cmd.on_mode = gateway._note_mode_ignored   # the error channel said so
        r = self.send()
        self.assertFalse(r["ok"])
        self.assertIn("ignored the mode switch", r["error"])
        self.assertEqual(self.mdis(), [])
        gw_start._release_start_claims()
        self.assertEqual(gw_start._source_claims, [], "the claim of the call that never went is dropped")

    def test_frame_machine_needs_the_machine_frame(self):
        with patch.object(gateway, "permission_reasons", lambda s: {"machineFrame": "Machine frame and Plane only"}):
            r = self.send(name="park", args=[], revision=rev(PARK))
        # the policy's reason verbatim — never "Machine frame only — Machine frame only"
        self.assertEqual(r["error"], "Machine frame and Plane only")
        self.assertEqual(self.cmd.calls, [])
        r = self.send(name="park", args=[], revision=rev(PARK))
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.mdis(), ["o<park> call"])

    def test_a_link_out_of_the_folder_runs_nothing(self):
        # Codex R70 VP-I33: the start reads the file through the same
        # admission as the list
        outside = self.cfg / "outside.ngc"
        outside.write_text("o<escape> sub\no<escape> endsub\n")
        (self.mdir / "escape.ngc").symlink_to(outside)
        r = self.send(name="escape", args=[], revision=rev(outside.read_text()))
        self.assertFalse(r["ok"])
        self.assertIn("leads out of the macro folder", r["error"])
        self.assertEqual(self.cmd.calls, [])

    def test_values_are_checked_against_the_header(self):
        self.assertIn("at most 5", self.send(args=[9, 400])["error"])
        self.assertIn("takes 2 values", self.send(args=[1])["error"])
        self.assertEqual(self.cmd.calls, [])

    def test_a_shadowed_macro_or_a_folder_problem_runs_nothing(self):
        (self.nc / "face_top.ngc").write_text("G0 X0\n")
        self.assertIn("Shadowed by", self.send()["error"])
        (self.nc / "face_top.ngc").unlink()
        self.state["problems"] = ["Macro folder not on [RS274NGC] SUBROUTINE_PATH"]
        self.assertIn("not on [RS274NGC] SUBROUTINE_PATH", self.send()["error"])
        self.assertEqual(self.cmd.calls, [])


class WhatIsReadBeforeAWrite(_Folder):
    """The rules around a macro's file, each asked by itself: the same words
    come again under the source lock, so a run alone does not show them."""
    def test_the_values_are_refused_before_any_write(self):
        def asked(name="face_top", revision=None, values=(0.5, 600)):
            return gw_files._macro_call_precheck(gw_files.macro_dir_state(), name, revision or rev(FACE), list(values))
        self.assertEqual(asked(), (None, None))
        self.assertEqual(asked("park", rev(PARK), ())[1], "machine")
        self.assertEqual(asked("gone"), ("Macro not found — reload the macros", None))
        self.assertEqual(asked(revision=rev("old")), ("Macro changed — hold again", None))
        self.state["problems"] = ["LinuxCNC not running"]
        self.assertEqual(asked(), ("LinuxCNC not running", None))

    def test_only_a_program_file_beside_the_programs_shadows(self):
        name = "face_top.ngc"
        self.assertIn("Name taken by a macro", gw_files._program_name_refusal(str(self.nc / name)) or "")
        (self.nc / "sub").mkdir()
        self.assertIsNone(gw_files._program_name_refusal(str(self.nc / "sub" / name)))
        for key in ("dir", "prefix"):
            with self.subTest(without=key), patch.dict(self.state, {key: None}):
                self.assertIsNone(gw_files._program_name_refusal(str(self.nc / name)))

    def test_a_hidden_file_and_another_kind_are_no_macros(self):
        for name in (".face_top.ngc", "notes.txt", "face.ngc.part"):
            (self.mdir / name).write_text(FACE)
        self.assertEqual([m["name"] for m in gw_files._list_macros()["macros"]], ["face_top", "park"])

    def test_no_folder_is_named(self):
        self.state.update(dir=None, problems=["WEBUI_MACRO_DIR is not set"])
        with self.assertRaises(gateway.HTTPException) as e:
            gw_files._macro_path("face_top")
        self.assertEqual((e.exception.status_code, e.exception.detail), (409, "WEBUI_MACRO_DIR is not set"))

    def test_which_parse_a_published_file_reaches(self):
        booked = []
        for name in ("_file_effect", "_file_effect_if_another_parse"):
            self.enterContext(patch.object(gw_sources, name, lambda what, name=name: booked.append((name, what))))
        program = str(self.nc / "part.ngc")
        self.enterContext(patch.object(gw_files, "_macro_folder_path", lambda: str(self.mdir)))
        self.enterContext(patch.object(gw_sources, "_parse_file_names", lambda: (program, None)))
        for path in (str(self.mdir / "face_top.ngc"), program, str(self.nc / "other.ngc")):
            gw_files._file_publish_effect(path)
        self.assertEqual(booked, [("_file_effect", "macro_file"), ("_file_effect", "program_file"),
                                  ("_file_effect_if_another_parse", (program, None))])

    def test_the_folders_path_is_asked_once_per_ini(self):
        asked = []

        class Ini:
            def __init__(self, path):
                asked.append(path)

            def find(self, *_a):
                return "../macros"
        self.enterContext(link_fixture.replaced(_macro_dir_cache=(None, None)))
        self.enterContext(patch.object(gateway.linuxcnc, "ini", Ini))
        for ini in ("a.ini", "a.ini", "b.ini"):
            with patch.dict(os.environ, {"LCNC_INI_FILE": str(self.cfg / ini)}):
                self.assertEqual(os.path.realpath(gw_files._macro_folder_path() or ""), os.path.realpath(self.mdir))
        self.assertEqual(asked, [str(self.cfg / "a.ini"), str(self.cfg / "b.ini")])

    def test_without_a_folder_nothing_is_watched(self):
        self.enterContext(link_fixture.replaced(_macro_dir_cache=(None, None)))
        with patch.dict(os.environ):
            os.environ.pop("LCNC_INI_FILE", None)
            self.assertIsNone(gw_files._macro_folder_sig(), "never the folder the gateway runs in")


class ProbeRoutines(unittest.TestCase):
    def test_each_probe_routine_once_by_its_name(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            for folder, names in ((one, ("probe_b.ngc", "probe_a.ngc", "tool_probe.ngc", "probe_a.txt")),
                                  (two, ("probe_a.ngc", "probe_c.ngc"))):
                for name in names:
                    Path(folder, name).write_text("")
            with patch.object(gw_facts, "get_ini_config", lambda: {"subroutine_paths": [one, "/not/there", two]}):
                self.assertEqual(gw_files.get_probe_macros(), ["probe_a", "probe_b", "probe_c"])


class TheTaskOfThisIni(unittest.TestCase):
    """_milltask_cwd reads /proc: the ONE milltask that runs this INI."""
    def asked(self, *procs):
        with tempfile.TemporaryDirectory() as t:
            root = Path(os.path.realpath(t))
            (root / "cfg").mkdir()
            (root / "other").mkdir()
            (root / "proc").mkdir()
            for pid, (comm, ini, cwd) in enumerate(procs, 100):
                d = root / "proc" / str(pid)
                d.mkdir()
                (d / "comm").write_text(comm + "\n")
                (d / "cmdline").write_bytes(b"\0".join([comm.encode(), b"-ini", ini.encode(), b""]))
                (d / "cwd").symlink_to(root / cwd)
            listdir, real_open, readlink = os.listdir, open, os.readlink

            def at(path):
                return str(root) + path if isinstance(path, str) and path.startswith("/proc") else path
            with patch.object(gw_files.os, "listdir", lambda p: listdir(at(p))), \
                    patch.object(gw_files.os, "readlink", lambda p, **k: readlink(at(p), **k)), \
                    patch("builtins.open", lambda p, *a, **k: real_open(at(p), *a, **k)):
                got = gw_files._milltask_cwd(str(root / "cfg" / "m.ini"))
            return got and os.path.relpath(got, root)

    def test_the_one_with_this_ini(self):
        self.assertEqual(self.asked(("milltask", "m.ini", "cfg")), "cfg")
        self.assertEqual(self.asked(("milltask", "m.ini", "other"), ("milltask", "m.ini", "cfg")), "cfg")
        self.assertEqual(self.asked(("linuxcncsvr", "m.ini", "cfg"), ("milltask", "m.ini", "cfg")), "cfg")
        self.assertIsNone(self.asked(("linuxcncsvr", "m.ini", "cfg")))
        self.assertIsNone(self.asked(("milltask", "m.ini", "other")))
        self.assertIsNone(self.asked(("milltask", "m.ini", "cfg"), ("milltask", "m.ini", "cfg")), "two are no answer")


class FolderState(unittest.TestCase):
    """macro_dir_state reads the INI through LinuxCNC's reader (stubbed)."""
    def state(self, values, cwd="CFG"):
        class _Ini:
            def __init__(self, *_a):
                pass

            def find(self, section, key):
                return values.get((section, key))
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            for d in ("cfg", "macros", "nc"):
                (root / d).mkdir()
            ini = root / "cfg" / "machine.ini"
            ini.write_text("")
            fill = lambda v: v.replace("ROOT", t) if isinstance(v, str) else v
            values = {k: fill(v) for k, v in values.items()}
            with patch.dict(os.environ, {"LCNC_INI_FILE": str(ini)}), \
                 patch.object(gateway.linuxcnc, "ini", _Ini), \
                 patch.object(gw_files, "_milltask_cwd", lambda _p: None if cwd is None else
                              (str(root / "cfg") if cwd == "CFG" else cwd)):
                return gw_files.macro_dir_state()

    def test_each_problem_is_named(self):
        ok = {("DISPLAY", "WEBUI_MACRO_DIR"): "../macros", ("DISPLAY", "PROGRAM_PREFIX"): "ROOT/nc",
              ("RS274NGC", "SUBROUTINE_PATH"): "../macros"}
        self.assertEqual(self.state(ok)["problems"], [])
        self.assertIn("WEBUI_MACRO_DIR", self.state({**ok, ("DISPLAY", "WEBUI_MACRO_DIR"): None})["problems"][0])
        self.assertIn("does not exist", self.state({**ok, ("DISPLAY", "WEBUI_MACRO_DIR"): "../nope"})["problems"][0])
        self.assertIn("overlap", self.state({**ok, ("DISPLAY", "PROGRAM_PREFIX"): "ROOT/macros"})["problems"][0])
        self.assertIn("SUBROUTINE_PATH", self.state({**ok, ("RS274NGC", "SUBROUTINE_PATH"): "../nc"})["problems"][0])
        # the interpreter takes the first ten entries: an eleventh never counts
        many = ":".join(["../nc"] * 10 + ["../macros"])
        self.assertIn("SUBROUTINE_PATH", self.state({**ok, ("RS274NGC", "SUBROUTINE_PATH"): many})["problems"][0])
        with patch.dict(os.environ), patch.object(gw_facts, "_ini_open", side_effect=AssertionError("asked without a name")):
            os.environ.pop("LCNC_INI_FILE", None)
            self.assertEqual(gw_files.macro_dir_state()["problems"], ["No machine configuration (LCNC_INI_FILE)"])
        self.assertIn("LinuxCNC not running", self.state(ok, cwd=None)["problems"][0])
        self.assertIn("outside the configuration folder", self.state(ok, cwd="/tmp")["problems"][0])


if __name__ == "__main__":
    unittest.main()
