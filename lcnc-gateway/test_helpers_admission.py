"""hal_watchdog.py / hal_reader.py as REAL subprocesses under a stub `hal`
(fake_hal.py), driven by the real HalBridge — the receiver side of session
binding end to end.

The "LinuxCNC instance" is a copy of /bin/sleep with a unique basename so the
helper's InstanceResolver (WEBUI_INSTANCE_COMM) finds exactly it. Pin writes
are read back from the fake_hal journal.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import hal_bridge
import session_bind as sb

HERE = os.path.dirname(os.path.abspath(__file__))
SLEEP = shutil.which("sleep")


def _noop(*_a, **_k):
    pass


@unittest.skipIf(SLEEP is None, "needs /bin/sleep")
class _HelperHarness(unittest.TestCase):
    script = ""          # helper file name
    sock_env = ""        # env var the helper reads its socket path from

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.tmp.name
        # The fake LinuxCNC instance: a sleep with a unique comm.
        comm = f"svr{os.getpid() % 100000}"
        exe = os.path.join(root, comm)
        shutil.copy(SLEEP, exe)
        os.chmod(exe, 0o755)
        self.svr = subprocess.Popen([exe, "120"])
        self.instance = sb.instance_for_pid(self.svr.pid)
        self.assertIsNotNone(self.instance)
        # Stub hal on PYTHONPATH.
        stub = os.path.join(root, "stub")
        os.makedirs(stub)
        with open(os.path.join(stub, "hal.py"), "w") as f:
            f.write("from fake_hal import *\n")
        self.journal = os.path.join(root, "hal.journal")
        self.sock = os.path.join(root, "helper.sock")
        env = dict(os.environ,
                   PYTHONPATH=f"{stub}:{HERE}",
                   FAKE_HAL_JOURNAL=self.journal,
                   WEBUI_INSTANCE_COMM=comm,
                   LCNC_LOG_DIR=os.path.join(root, "logs"))
        env[self.sock_env] = self.sock
        self.env = env
        self._start_helper()
        self.rejections = []

    def _start_helper(self):
        self.helper = subprocess.Popen(
            [sys.executable, os.path.join(HERE, self.script)],
            env=self.env, cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for _ in range(100):
            if os.path.exists(self.sock):
                break
            time.sleep(0.05)
        else:
            self.fail("helper never bound its socket:\n" + self._helper_output())
        time.sleep(0.2)

    def tearDown(self):
        if self.helper.poll() is None:
            self.helper.send_signal(signal.SIGTERM)
            try:
                self.helper.wait(3.0)
            except subprocess.TimeoutExpired:
                self.helper.kill()
                self.helper.wait()
        if self.svr.poll() is None:
            self.svr.kill()
            self.svr.wait()
        self.tmp.cleanup()

    def _helper_output(self) -> str:
        try:
            self.helper.kill()
            return self.helper.communicate(timeout=2)[0] or ""
        except Exception:
            return ""

    def _bridge(self, instance, **kw):
        args = dict(set_phase=_noop, on_reader_connect=_noop,
                    hello=lambda: sb.make_hello(instance),
                    on_rejected=lambda role, reason: self.rejections.append((role, reason)),
                    watchdog_path=self.sock, reader_path=self.sock,
                    reject_backoff_sec=0.3, helper_reply_sec=1.0)
        args.update(kw)
        return hal_bridge.HalBridge(**args)

    def _journal_lines(self):
        if not os.path.exists(self.journal):
            return []
        with open(self.journal) as f:
            return [json.loads(l) for l in f if l.strip()]

    def _raw_verdict(self, first_line: bytes) -> dict:
        """Connect like an arbitrary client, send one line, return the reply."""
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(3.0)
        s.connect(self.sock)
        s.sendall(first_line)
        data = s.recv(4096)
        s.close()
        return json.loads(data.decode().split("\n", 1)[0])


class TestWatchdogAdmission(_HelperHarness):
    script = "hal_watchdog.py"
    sock_env = "WEBUI_SAFETY_SOCK"

    def _pump(self, b, n=8, msg=None):
        for i in range(n):
            b.watchdog_send(msg or {"heartbeat": bool(i % 2), "connected": True})
            time.sleep(0.05)

    def test_admit_reject_replace_end(self):
        # 1. A bound gateway is admitted; its heartbeats reach the pins.
        a = self._bridge(self.instance)
        self._pump(a)
        self.assertTrue(a.watchdog_admitted, self._journal_lines())
        writes = self._journal_lines()
        names = [w["name"] for w in writes]
        self.assertIn("webui-safety.heartbeat", names)
        self.assertIn("webui-safety.connected", names)
        n_before = len(writes)

        # 2. An old-code gateway (heartbeat first) is cut off on its first line
        #    and the admitted gateway's pins are NOT touched.
        v = self._raw_verdict(b'{"heartbeat": true, "connected": true}\n')
        self.assertEqual(v, {"type": "rejected", "reason": "no_hello"})
        time.sleep(0.15)
        self.assertEqual(len(self._journal_lines()), n_before)
        self._pump(a, n=2)
        self.assertTrue(a.watchdog_admitted)

        # 3. A gateway bound to another instance is stale ...
        c = self._bridge((self.instance[0], self.instance[1] + 1))
        self._pump(c, n=4)
        self.assertFalse(c.watchdog_connected)
        self.assertEqual(c.watchdog_reject_reason, "stale_instance")
        # ... and a second bound gateway is a duplicate while A is attached.
        d = self._bridge(self.instance)
        self._pump(d, n=4)
        self.assertEqual(d.watchdog_reject_reason, "duplicate_gateway")
        self.assertIn(("watchdog", "stale_instance"), self.rejections)
        self.assertIn(("watchdog", "duplicate_gateway"), self.rejections)

        # 4. A goes away → EOF → pins LOW; after its backoff D is admitted.
        a.watchdog_disconnect()
        time.sleep(0.5)
        self._pump(d, n=10)
        self.assertTrue(d.watchdog_admitted, self.rejections)
        tail = [w for w in self._journal_lines()[n_before:] if w["name"] == "webui-safety.connected"]
        self.assertIn(False, [w["value"] for w in tail])   # forced LOW on A's EOF

        # 5. The instance ends → nothing else is ever admitted.
        d.watchdog_disconnect()
        self.svr.kill()
        self.svr.wait()
        e = self._bridge(self.instance)
        self._pump(e, n=6)
        self.assertEqual(e.watchdog_reject_reason, "instance_ended")

        # 6. Clean cooperative shutdown.
        self.helper.send_signal(signal.SIGTERM)
        self.assertEqual(self.helper.wait(3.0), 0)
        out = self.helper.stdout.read()
        self.assertIn("admitted", out)
        self.assertIn("REJECTED", out)


class TestWatchdogGapTelemetry(_HelperHarness):
    """The real watchdog writes the heartbeat-receipt gap into its
    `wd.tick_summary` records (Codex R567 Q567-C1; the rules in
    test_hal_hb_gap.py): one record per summary, seq 1, 2, … under one boot,
    the windows chained on CLOCK_MONOTONIC (the clock the trace's own
    `boot.t0_mono` + `t_mono_ms` give), true_n = the True heartbeat pin
    writes, the last stamp after the last True write, a gap across a
    gateway's reconnect counted whole (the admission resets the pins, never
    the tracker); a restarted watchdog is a new boot whose seq starts at 1
    and knows no True."""
    script = "hal_watchdog.py"
    sock_env = "WEBUI_SAFETY_SOCK"

    def _trace(self):
        path = os.path.join(self.tmp.name, "logs", "trace.ndjson")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def _summaries(self, pid, until, timeout=6.0):
        """This process' wd.tick_summary records once one satisfies `until`."""
        deadline = time.monotonic() + timeout
        while True:
            rows = [r for r in self._trace() if r.get("tag") == "wd.tick_summary" and r.get("pid") == pid]
            if any(until(r) for r in rows):
                return rows
            if time.monotonic() > deadline:
                self.fail(f"no summary of {pid} satisfied the condition: {rows[-3:]}")
            time.sleep(0.05)

    def _pump_to_marker(self, b, n, markers):
        """n alternating heartbeats, then an end marker: once its pin write
        is journaled, every heartbeat before it has been applied (one
        stream, in order)."""
        for i in range(n):
            b.watchdog_send({"heartbeat": bool(i % 2), "connected": True})
            time.sleep(0.05)
        b.watchdog_send({"tool_changed": True})
        for _ in range(100):
            if len([w for w in self._journal_lines()
                    if w["name"] == "webui-safety.tool-changed" and w["value"] is True]) >= markers:
                return
            time.sleep(0.02)
        self.fail("the end marker never reached the pin")

    def test_summaries_carry_the_gap_and_a_restart_is_a_new_boot(self):
        b = self._bridge(self.instance)
        self._pump_to_marker(b, 24, 1)
        last_a = [w for w in self._journal_lines() if w["name"] == "webui-safety.heartbeat" and w["value"] is True][-1]
        # A gateway reconnect: the gap across it is ONE gap — the admission
        # resets the pins, never the tracker.
        b.watchdog_disconnect()
        time.sleep(0.4)
        b2 = self._bridge(self.instance)
        self._pump_to_marker(b2, 10, 2)
        self.assertTrue(b2.watchdog_admitted, self.rejections)
        first_b = next(w for w in self._journal_lines()
                       if w["name"] == "webui-safety.heartbeat" and w["value"] is True and w["t"] > last_a["t"])
        mark = time.monotonic_ns()
        pid = self.helper.pid
        rows = self._summaries(pid, lambda r: (r.get("t0_ns") or 0) >= mark)
        self.assertTrue(all("seq" in r for r in rows), rows[:2])
        self.assertEqual([r["seq"] for r in rows], list(range(1, len(rows) + 1)))
        boot = rows[0]["boot"]
        self.assertEqual({r["boot"] for r in rows}, {boot})
        self.assertEqual(boot.split(":")[0], str(pid))
        self.assertEqual(rows[0]["t0_ns"], int(boot.split(":")[1]))
        for prev, nxt in zip(rows, rows[1:]):
            self.assertEqual(nxt["t0_ns"], prev["t1_ns"])
        # the window's end on the trace's own clock: t1 is read right before the emit
        anchor = next(r["t0_mono"] for r in self._trace() if r.get("tag") == "boot" and r.get("pid") == pid)
        for r in rows:
            emitted_ns = (anchor * 1000 + r["t_mono_ms"]) * 1e6
            self.assertLessEqual(r["t1_ns"], emitted_ns + 2_000)
            self.assertLess(emitted_ns - r["t1_ns"], 500e6)
        trues = [w for w in self._journal_lines() if w["name"] == "webui-safety.heartbeat" and w["value"] is True]
        self.assertGreaterEqual(len(trues), 10)
        self.assertEqual(sum(r["true_n"] for r in rows), len(trues))
        last = rows[-1]
        self.assertGreaterEqual(last["last_true_ns"], trues[-1]["t"] * 1e9 - 2_000)   # stamped after the write
        self.assertLessEqual(last["last_true_ns"], mark)
        self.assertGreaterEqual(last["open_gap_ms"], (last["t1_ns"] - last["last_true_ns"]) / 1e6)
        # The summary in which B's first True landed carries the whole gap
        # from A's last True. A journal time is read before the journal's
        # file write, the stamp after it: a few ms of margin for that.
        across = (first_b["t"] - last_a["t"]) * 1000
        self.assertGreater(across, 400)
        n_a = sum(1 for w in trues if w["t"] <= last_a["t"])
        counted = 0
        for landed in rows:
            counted += landed["true_n"]
            if counted > n_a:
                break
        self.assertGreater(counted, n_a)
        self.assertGreaterEqual(landed["gap_max_ms"], across - 5, "the gap across the reconnect was cut")
        ended = [r["gap_max_ms"] for r in rows if r["true_n"]]
        self.assertTrue(ended and all(isinstance(g, int) and g > 0 for g in ended), rows)
        self.assertTrue(all(r["gap_max_ms"] is None for r in rows if not r["true_n"]), rows)
        self.assertFalse([r for r in rows if "gap_err" in r])

        # A restart: the same socket, a new process.
        b2.watchdog_disconnect()
        self.helper.send_signal(signal.SIGTERM)
        self.assertEqual(self.helper.wait(3.0), 0)
        self._start_helper()
        pid2 = self.helper.pid
        rows2 = self._summaries(pid2, lambda r: True)
        first = rows2[0]
        self.assertNotEqual(first["boot"], boot)
        self.assertEqual(first["boot"].split(":")[0], str(pid2))
        self.assertEqual((first["seq"], first["true_n"], first["gap_max_ms"], first["last_true_ns"]),
                         (1, 0, None, None))
        self.assertEqual(first["t0_ns"], int(first["boot"].split(":")[1]))
        self.assertGreater(first["t0_ns"], last["t1_ns"])


class TestReaderAdmission(_HelperHarness):
    script = "hal_reader.py"
    sock_env = "WEBUI_READER_SOCK"

    def test_admit_rpc_and_reject(self):
        import asyncio

        async def run():
            b = self._bridge(self.instance, reader_stale_sec=0.5)
            task = asyncio.create_task(b.reader_recv_loop())
            try:
                for _ in range(100):
                    if b.reader_connected and not b.reader_is_stale():
                        break
                    await asyncio.sleep(0.02)
                self.assertTrue(b.reader_connected)
                self.assertFalse(b.reader_is_stale())     # snapshots flowing
                self.assertIsNone(b.reader_get("trip_latched"))  # stub has no pins → absent, honest
                await b.reader_request("set_p", pin="compensation.reload-req", value="1")
                writes = [w for w in self._journal_lines() if w["kind"] == "set_p"]
                self.assertEqual(writes[-1]["name"], "compensation.reload-req")
                n_setp = len(writes)

                # A pending (never admitted) client cannot issue RPC: its first
                # line is parsed only as a hello.
                v = await asyncio.to_thread(
                    self._raw_verdict, b'{"id": 1, "req": "set_p", "pin": "x", "value": "1"}\n')
                self.assertEqual(v["reason"], "no_hello")
                await asyncio.sleep(0.2)
                self.assertEqual(len([w for w in self._journal_lines() if w["kind"] == "set_p"]), n_setp)

                # Duplicate while the first is attached.
                d = self._bridge(self.instance)
                task_d = asyncio.create_task(d.reader_recv_loop())
                for _ in range(50):
                    if d.reader_reject_reason:
                        break
                    await asyncio.sleep(0.02)
                self.assertEqual(d.reader_reject_reason, "duplicate_gateway")
                task_d.cancel()
                # The first one still works.
                await b.reader_request("halshow_dump")
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
