"""The command lock (command_lock.py; admission package stage 3a, Codex R704
MT-I162): one command at a time, in order — and stops in while its holder has
the door open. Pure asyncio: who is in, in which order, after which cancel."""
import asyncio
import unittest

from command_lock import CommandLock


class _Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lock, self.log, self.let = CommandLock(), [], {}

    def job(self, name, stop=False):
        """A task that logs `name` once in, stays until let[name] and leaves."""
        self.let[name] = asyncio.Event()

        async def run():
            async with self.lock.stop() if stop else self.lock:
                self.log.append(name)
                await self.let[name].wait()
            self.log.append(f"-{name}")
        return asyncio.create_task(run())

    def holder(self):
        """Takes the lock, opens the door, closes it at let["back"], leaves at let["end"]."""
        self.let["back"], self.let["end"] = asyncio.Event(), asyncio.Event()

        async def run():
            async with self.lock:
                try:
                    async with self.lock.lent():
                        self.log.append("lent")
                        await self.let["back"].wait()
                finally:
                    self.log.append("back")
                await self.let["end"].wait()
            self.log.append("end")
        return asyncio.create_task(run())

    async def steps(self, n=6):
        for _ in range(n):
            await asyncio.sleep(0)

    def free(self, *names):
        for n in names:
            self.let[n].set()


class TestInOrder(_Case):
    async def test_with_the_door_shut_a_stop_waits_its_turn(self):
        a, b, s, c = (self.job(n, n == "s") for n in "absc")
        await self.steps()
        self.assertEqual((self.log, self.lock.locked()), (["a"], True))
        self.free(*"absc")
        await asyncio.gather(a, b, s, c)
        self.assertEqual(self.log, ["a", "-a", "b", "-b", "s", "-s", "c", "-c"])
        self.assertFalse(self.lock.locked())

    async def test_the_holder_sees_a_stop_in_line_and_only_a_stop(self):
        a, b = self.job("a"), self.job("b")
        await self.steps()
        self.assertFalse(self.lock.stop_waits(), "a command waits, no stop")
        s = self.job("s", stop=True)
        await self.steps()
        self.assertTrue(self.lock.stop_waits())
        self.free("a", "b")
        await self.steps(12)
        self.assertEqual((self.log[-1], self.lock.stop_waits()), ("s", False), "it is in")
        self.free("s")
        await asyncio.gather(a, b, s)

    async def test_the_gateways_own_errand_goes_in_as_a_stop_and_counts_as_none(self):
        """Its place is a stop's — in line, and in at once while the door is
        open — but nobody asked for it: the holder's start does not end."""
        async def errand():
            async with self.lock.stop(errand=True) as guest:
                self.log.append(f"errand {guest}")
        async with self.lock:
            e = asyncio.ensure_future(errand())
            await self.steps()
            self.assertEqual((self.lock.stop_waits(), self.log), (False, []))
            async with self.lock.lent():
                await self.steps()
            self.assertEqual(self.log, ["errand True"])
            await e

    async def test_who_is_cancelled_while_waiting_holds_up_nobody(self):
        jobs = [self.job(n) for n in "abc"]
        await self.steps()
        jobs[1].cancel()
        self.free(*"abc")
        await asyncio.gather(*jobs, return_exceptions=True)
        self.assertEqual((self.log, self.lock.locked()), (["a", "-a", "c", "-c"], False))

    async def test_cancelled_in_the_step_the_holder_leaves(self):
        async with self.lock:
            b, c = self.job("b"), self.job("c")
            await self.steps()
            b.cancel()             # still in the line: its task has not run since
        await self.steps()
        self.assertEqual((b.cancelled(), self.log), (True, ["c"]))
        self.free("c")
        await c
        self.assertFalse(self.lock.locked())

    async def test_let_in_and_cancelled_in_the_same_step(self):
        async with self.lock:
            b, c = self.job("b"), self.job("c")
            await self.steps()
        b.cancel()                 # it has its turn and did not run yet
        await self.steps()
        self.assertEqual((b.cancelled(), self.log), (True, ["c"]))
        self.free("c")
        await c
        self.assertFalse(self.lock.locked())


class TestLent(_Case):
    async def test_the_stops_come_in_one_at_a_time_and_nobody_else(self):
        h = self.holder()
        await self.steps()
        rest = [self.job("b"), self.job("s1", True), self.job("s2", True)]
        await self.steps()
        self.assertEqual((self.log, self.lock.locked()), (["lent", "s1"], True))
        self.free("s1")
        await self.steps()
        self.assertEqual(self.log[2:], ["-s1", "s2"])
        self.free("s2")
        await self.steps()
        self.assertEqual(self.log[4:], ["-s2"], "b waits for the holder's end")
        self.free("back", "end", "b")
        await asyncio.gather(h, *rest)
        self.assertEqual(self.log[5:], ["back", "end", "b", "-b"])

    async def test_a_stop_already_in_line_comes_in_when_the_door_opens(self):
        self.let["go"] = asyncio.Event()

        async def holder():
            async with self.lock:
                await self.let["go"].wait()
                async with self.lock.lent():
                    await self.steps()
                self.log.append("back")
        h = asyncio.create_task(holder())
        await self.steps()
        rest = [self.job("b"), self.job("s", True)]
        await self.steps()
        self.assertEqual(self.log, [])
        self.free("go", "s", "b")
        await asyncio.gather(h, *rest)
        self.assertEqual(self.log, ["s", "-s", "back", "b", "-b"])

    async def test_the_holder_goes_on_only_once_the_stop_has_left(self):
        for cancels in (0, 1, 3):
            with self.subTest(cancels=cancels):
                self.setUp()
                h, s = self.holder(), self.job("s", True)
                await self.steps()
                late = self.job("late", True)
                self.free("back", "end")
                for _ in range(cancels):
                    await self.steps()
                    h.cancel()
                await self.steps()
                self.assertEqual(self.log, ["lent", "s"], "not back beside the stop; the door is shut behind it")
                self.free("s", "late")
                await asyncio.gather(h, s, late, return_exceptions=True)
                self.assertEqual(self.log, ["lent", "s", "-s", "back", *([] if cancels else ["end"]), "late", "-late"])
                self.assertEqual((h.cancelled(), self.lock.locked()), (cancels > 0, False))

    async def test_a_stop_cancelled_inside_leaves(self):
        h, s = self.holder(), self.job("s", True)
        await self.steps()
        s.cancel()
        await self.steps()
        t = self.job("t", True)
        await self.steps()
        self.assertEqual(self.log, ["lent", "s", "t"])
        self.free("t", "back", "end")
        await asyncio.gather(h, s, t, return_exceptions=True)
        self.assertFalse(self.lock.locked())

    async def test_a_fault_in_the_holders_work_takes_the_channel_back_too(self):
        with self.assertRaises(OSError):
            async with self.lock:
                async with self.lock.lent():
                    s = self.job("s", True)
                    await self.steps()
                    self.free("s")
                    raise OSError("disk")
        await s
        self.assertEqual((self.log, self.lock.locked()), (["s", "-s"], False))

    async def test_only_a_holder_lends_and_once(self):
        async def lend():
            async with self.lock.lent():
                pass
        with self.assertRaises(RuntimeError):
            await lend()
        async with self.lock:
            async with self.lock.lent():
                with self.assertRaises(RuntimeError):
                    await lend()
            await lend()          # taken back: it may lend again
        self.assertFalse(self.lock.locked())


class TestTheDoorIsTheHoldersOwn(_Case):
    """`aside` and `by`: file work opens the door only for the task that has
    the turn — bound to the task, not to its context, which every child
    inherits (Codex R827 on 3b-3)."""

    async def beside(self, during=None):
        async with self.lock.aside():
            if during is not None:
                await during()

    async def test_the_holder_lets_a_stop_in_and_no_other_command(self):
        s, c = None, None

        async def during():
            nonlocal s, c
            s, c = self.job("s", True), self.job("c")
            self.free("s", "c")
            await self.steps()
            self.log.append("work done")
        async with self.lock:
            await self.beside(during)
            self.log.append("goes on")
        await asyncio.gather(s, c)
        self.assertEqual(self.log, ["s", "-s", "work done", "goes on", "c", "-c"])

    async def test_its_child_opens_nothing(self):
        async def child():
            self.assertFalse(self.lock.mine())
            await self.beside(self.steps)
        async with self.lock:
            self.assertTrue(self.lock.mine())
            s = self.job("s", True)
            self.free("s")
            await asyncio.create_task(child())
            self.assertEqual(self.log, [], "a job of its own lets nobody in")
        await s

    async def test_a_child_left_over_opens_not_the_next_ones_door(self):
        go = asyncio.Event()

        async def child():
            await go.wait()
            await self.beside(self.steps)
        async with self.lock:
            left = asyncio.create_task(child())
        async with self.lock:
            s = self.job("s", True)
            self.free("s")
            go.set()
            await left
            self.assertEqual(self.log, [])
        await s

    async def test_the_step_it_waits_for_works_in_its_place(self):
        async def step():
            self.assertTrue(self.lock.mine())
            await self.beside(self.steps)
        async with self.lock:
            self.job("s", True)
            self.free("s")
            task = asyncio.create_task(step())
            with self.lock.by(task):
                self.assertFalse(self.lock.mine())
                await task
            self.assertTrue(self.lock.mine(), "it has the turn again")
            self.assertEqual(self.log, ["s", "-s"])
        self.assertFalse(self.lock.mine())

    async def test_whoever_has_no_turn_hands_none_on(self):
        async def step():
            self.assertFalse(self.lock.mine())
        a = self.job("a")
        await self.steps()
        task = asyncio.create_task(step())
        with self.lock.by(task):
            await task
        self.free("a")
        await a

    async def test_a_stop_that_is_in_opens_nothing_further(self):
        async def stop():
            async with self.lock.stop() as guest:
                self.assertEqual((guest, self.lock.mine()), (True, False))
                t = self.job("t", True)
                self.free("t")
                await self.beside(self.steps)
                self.assertEqual(self.log, [], "one stop at a time")
                return t
        async with self.lock:
            async with self.lock.aside():
                t = await asyncio.create_task(stop())
                await self.beside(self.steps)       # its own door stands open already
        await t
        self.assertEqual(self.log, ["t", "-t"])


class TestAStopKnowsHowItCameIn(_Case):
    """`as guest`: before its turn, so it has passed whoever came before it
    (Codex R705 MT-I163, R706)."""

    def job(self, name, stop=False):
        async def run():
            async with self.lock.stop() if stop else self.lock as guest:
                self.log.append((name, guest))
                await asyncio.sleep(0)
        return asyncio.create_task(run())

    async def test_at_the_open_door_and_at_the_shut_one(self):
        async with self.lock:
            early = self.job("early", True)
            await self.steps()
            async with self.lock.lent():
                during = self.job("during", True)
                await self.steps()
                last = self.job("last", True)     # in before the door shuts, out after it
                await asyncio.sleep(0)
            late = self.job("late", True)
            await self.steps()
            self.assertEqual(self.log, [("early", True), ("during", True), ("last", True)])
        await asyncio.gather(early, during, last, late, self.job("free", True))
        self.assertEqual(self.log[3:], [("late", False), ("free", False)])


if __name__ == "__main__":
    unittest.main()
