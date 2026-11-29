"""The gateway's connection to the message reader (err_client.ReaderSource
and ErrLink) against the REAL err_reader.py process — HAL and NML faked as
in test_err_reader — through the session admission, the wire and the
status cycle's read / settle (F-FLOOD v3 §3, v4 §4):

- the hand-over to `ready`, the admission open only then;
- a stopped reader (SIGSTOP) refuses writes within T_live; SIGCONT and
  fresh pings alone do not reopen them — only the completed CUT hand-over;
- a killed reader (SIGKILL) is dead: degraded for good, fresh pings of a new
  reader never reopen it (no reconnect in this process).
"""
import asyncio
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

import err_client as ec
import session_bind as sb
from test_err_reader import _BOOT, HERE


class _Reader:
    def __init__(self, tmp: str, comm_pid: int, rate: str = "200") -> None:
        self.sock = os.path.join(tmp, "gw.sock")
        boot = os.path.join(tmp, "boot.py")
        with open(boot, "w") as f:
            f.write(_BOOT)
        log = os.path.join(tmp, "log")
        os.makedirs(log, exist_ok=True)
        env = dict(os.environ, PYTHONPATH=HERE, LCNC_LOG_DIR=log, WEBUI_ERRREADER_SOCK=self.sock,
                   WEBUI_ERRREADER_OBS_SOCK=os.path.join(tmp, "obs.sock"), WEBUI_ERRREADER_LOCK_DIR=tmp,
                   WEBUI_INSTANCE_COMM=f"errsvr{comm_pid % 100000}", FAKE_NML_PER_S=rate)
        self.proc = subprocess.Popen([sys.executable, boot], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10
        while not os.path.exists(self.sock) and time.monotonic() < deadline:
            time.sleep(0.02)

    def kill(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(5)


class TestReaderSourceLive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="errlk")
        comm = f"errsvr{os.getpid() % 100000}"
        svr = os.path.join(self.tmp.name, comm)
        os.symlink("/bin/sleep", svr)
        self.svr = subprocess.Popen([svr, "60"])
        self.addCleanup(lambda: (self.svr.kill(), self.svr.wait(5)))
        self.instance = None
        deadline = time.monotonic() + 5
        while self.instance is None and time.monotonic() < deadline:
            self.instance = sb.instance_for_pid(self.svr.pid)
        self.reader = _Reader(self.tmp.name, os.getpid())
        self.addCleanup(self.reader.kill)
        self.losses = []
        self.source = ec.ReaderSource(hello=lambda: sb.make_hello(self.instance), on_loss=self.losses.append,
                                      path=self.reader.sock)

    def tearDown(self):
        self.tmp.cleanup()

    async def cycles(self, seconds: float, until=None):
        """The status cycle's read / settle at ~30 Hz, with a drain every few."""
        end = time.monotonic() + seconds
        n = 0
        while time.monotonic() < end:
            n += 1
            batch = await self.source.read(drain=n % 5 == 0)
            self.source.settle(batch)
            if until is not None and until():
                return True
            await asyncio.sleep(0.03)
        return until is None

    def run_case(self, body):
        async def main():
            task = asyncio.ensure_future(self.source.link.run())
            try:
                await body()
            finally:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        asyncio.run(main())

    def test_ready_after_the_handover_then_stall_and_recovery(self):
        src = self.source.src

        async def body():
            self.assertTrue(await self.cycles(5, until=lambda: src.state() == "ready"), src.wire())
            self.assertIsNone(self.source.admission())
            self.assertIsNone(self.source.banner())
            os.kill(self.reader.proc.pid, signal.SIGSTOP)
            try:
                await asyncio.sleep(0.45)
                self.assertEqual(self.source.admission(), ec.WRITES_PAUSED)   # stale within T_live
                self.assertEqual(src.state(), "degraded")
            finally:
                os.kill(self.reader.proc.pid, signal.SIGCONT)
            # fresh pings arrive; the hand-over needs the consumers' processing
            await asyncio.sleep(0.3)
            self.assertEqual(self.source.admission(), ec.WRITES_PAUSED, "fresh pings alone never unlock")
            self.assertTrue(await self.cycles(5, until=lambda: src.state() == "ready"), src.wire())
            self.assertIsNone(self.source.admission())
            self.assertEqual(self.losses, [])
        self.run_case(body)

    def test_a_killed_reader_is_dead_for_good(self):
        src = self.source.src

        async def body():
            self.assertTrue(await self.cycles(5, until=lambda: src.state() == "ready"), src.wire())
            self.reader.kill()
            await self.cycles(1.0)
            self.assertIsNotNone(src.dead)
            self.assertEqual(self.source.admission(), ec.WRITES_PAUSED)
            self.assertEqual(self.source.banner(), ec.BANNER)
            self.assertTrue(self.losses, "the dead reader's unknown loss acted at once")
            # a new reader for the same instance: this process never reconnects
            self.reader = _Reader(self.tmp.name, os.getpid())
            await self.cycles(1.5)
            self.assertEqual(src.state(), "degraded")
            self.assertEqual(self.source.admission(), ec.WRITES_PAUSED)
        self.run_case(body)

    def test_a_new_gateway_connection_while_the_reader_lives(self):
        """v3 §2 / v4 §1, the named harness of v3 §4 ("gateway new, reader
        lives, same epoch"): gateway A reaches ready and leaves; the reader
        lives on (its messages meanwhile discarded); gateway B's STREAM_START
        carries the LITERAL cut (c = the highest seq assigned, > A's last) in
        the SAME epoch, the unknown loss ≤ c is booked once, B reaches ready
        and a new drain proves EMPTY."""
        a_src = self.source.src

        async def body():
            a_task = asyncio.ensure_future(self.source.link.run())
            ok = await self.cycles(5, until=lambda: a_src.state() == "ready")
            self.assertTrue(ok, a_src.wire())
            epoch_a, last_a = a_src.epoch, a_src.last_seq
            a_task.cancel()                               # gateway A ends: its socket closes
            try:
                await a_task
            except asyncio.CancelledError:
                pass
            await asyncio.sleep(0.5)                      # the reader lives; messages go unread
            b_losses = []
            b = ec.ReaderSource(hello=lambda: sb.make_hello(self.instance), on_loss=b_losses.append,
                                path=self.reader.sock)
            self.source = b
            b_task = asyncio.ensure_future(b.link.run())
            try:
                ok = await self.cycles(5, until=lambda: b.src.state() == "ready")
                self.assertTrue(ok, b.src.wire())
                self.assertEqual(b.src.epoch, epoch_a)            # the same reader, the same epoch
                cut = b.src.boundary if b.src.loss is None else None
                self.assertIsNotNone(cut)
                self.assertGreater(b.src.floor, last_a)           # the literal cut: past A's last seq
                self.assertEqual(len(b_losses), 1)
                self.assertTrue(b_losses[0].startswith("Messages before the connection unknown (≤ "), b_losses)
                rid = b.src.barrier()
                await b.link.wait_answer(rid, 2.0)
                await self.cycles(0.3)
                batch = await b.read(drain=True)
                self.assertIsNone(b.settle(batch))                # a new operation proves EMPTY
                self.assertIsNone(b.admission())
            finally:
                b_task.cancel()
                try:
                    await b_task
                except asyncio.CancelledError:
                    pass
        asyncio.run(body())

    def test_no_reader_is_starting_and_refuses(self):
        self.reader.kill()
        os.unlink(self.reader.sock) if os.path.exists(self.reader.sock) else None

        async def body():
            await self.cycles(0.6)
            self.assertEqual(self.source.src.state(), "starting")
            self.assertEqual(self.source.admission(), ec.WRITES_PAUSED)
            self.assertEqual(self.source.banner(), ec.BANNER)
            batch = await self.source.read(drain=True)
            self.assertIsNotNone(self.source.settle(batch))     # never a proof
        self.run_case(body)

    def test_a_wrong_instance_is_not_admitted(self):
        self.source = ec.ReaderSource(hello=lambda: sb.make_hello((1, 1)), on_loss=self.losses.append,
                                      path=self.reader.sock)

        async def body():
            await self.cycles(1.0)
            self.assertFalse(self.source.link.admitted)
            self.assertEqual(self.source.src.state(), "starting")
        self.run_case(body)


class TestSocketBackpressure(unittest.TestCase):
    def test_full_queue_stops_reading(self):
        """QUEUE_MAX: past it the link stops reading — the reader's ring (and
        its named loss) takes the flood, never the gateway's memory."""
        src = ec.ErrSource()
        link = ec.ErrLink(src, hello=lambda: {})
        src.frame("S", {"i": [1, 2], "e": 1, "c": 0, "L": None, "d": 0})   # a started stream: a bad frame would kill it
        src.queue.extend((i, 11, "x") for i in range(1, ec.QUEUE_MAX + 1))

        async def body():
            a, b = socket.socketpair()
            reader, writer = await asyncio.open_connection(sock=a)
            task = asyncio.ensure_future(link._stream(reader, writer))
            await asyncio.sleep(0.1)
            b.sendall(b"\xff" * 64)                     # would be a stream error if it were read
            await asyncio.sleep(0.1)
            self.assertIsNone(src.dead, "nothing was read while the queue was full")
            task.cancel()
            b.close()
        asyncio.run(body())


if __name__ == "__main__":
    unittest.main()


class TestObserver(unittest.TestCase):
    """The native drivers' copy (MT528-05): scripts/test_support/err_observer
    against the real reader — its poll() ends only once everything issued
    before the call is there; a loss of its own is never a clean record."""

    def setUp(self):
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
        from test_support import err_observer
        self.obs_mod = err_observer
        self.tmp = tempfile.TemporaryDirectory(prefix="errob")
        comm = f"errsvr{os.getpid() % 100000}"
        svr = os.path.join(self.tmp.name, comm)
        os.symlink("/bin/sleep", svr)
        self.svr = subprocess.Popen([svr, "60"])
        self.addCleanup(lambda: (self.svr.kill(), self.svr.wait(5)))

    def tearDown(self):
        self.tmp.cleanup()

    def start(self, rate):
        self.reader = _Reader(self.tmp.name, os.getpid(), rate=rate)
        self.addCleanup(self.reader.kill)
        return self.obs_mod.connect(os.path.join(self.tmp.name, "obs.sock"))

    def test_poll_reads_to_a_sync_point(self):
        obs = self.start("100")
        time.sleep(0.3)
        got, t_end = [], time.monotonic()
        while (e := obs.poll()) is not None:
            got.append(e)
        nums = [int(t.split()[-1]) for _k, t in got]
        self.assertTrue(nums)
        self.assertEqual(nums, list(range(nums[0], nums[0] + len(nums))))   # in order, none missing
        self.assertGreaterEqual(float(obs.ping["z"]), t_end)                 # an empty poll begun after the call
        obs.close()

    def test_a_loss_of_its_own_is_never_a_clean_record(self):
        obs = self.start("4000")
        time.sleep(2.0)                                 # never read: past its bounds
        with self.assertRaises(self.obs_mod.ObserverLost):
            while obs.poll() is not None:
                pass
        obs.close()

    def test_no_reader_says_what_is_missing(self):
        with self.assertRaises(self.obs_mod.ObserverLost) as e:
            self.obs_mod.connect(os.path.join(self.tmp.name, "nothing.sock"), timeout=0.5)
        self.assertIn("webui-errreader", str(e.exception))
