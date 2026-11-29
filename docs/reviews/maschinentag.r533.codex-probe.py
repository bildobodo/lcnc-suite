"""R533: integration probes; fake controller only, run with -p conftest."""
import unittest.mock as um

from test_start_coord import _StartCoord, cb, gateway


class TestIntegrationR533(_StartCoord):
    def check_fence_during_coordinate_booking(self, action):
        self.confirm()
        before = gateway._coord_ledger.snapshot().rev
        real = gateway._coord_book_begin
        observed = []

        def book(conn, command, job, own=None):
            if command.name == "auto":
                observed.append((gateway._calc_gen.fenced(),
                                 gateway._run_basis["coord"]["rev"],
                                 gateway._coord_ledger.snapshot().rev))
            return real(conn, command, job, own)

        with um.patch.object(gateway, "_coord_book_begin", book):
            result = self.send(self.start(action))
        self.assertTrue(result["ok"], result)
        self.assertEqual(observed, [(True, before, before)])
        self.assertGreater(gateway._coord_ledger.snapshot().rev, before)
        self.assertTrue(gateway._run_basis["verified"])
        self.assertEqual(gateway._run_basis["state"], "sent")
        self.assertFalse(gateway._calc_gen.fenced())

    def test_start_coordinate_booking_inside_fence_does_not_unverify_its_own_record(self):
        self.check_fence_during_coordinate_booking("start")

    def test_step_coordinate_booking_inside_fence_does_not_unverify_its_own_record(self):
        self.check_fence_during_coordinate_booking("step")

    def check_fence_on_coordinate_exception(self, action):
        self.confirm()
        real = gateway._coord_book_begin

        def book(conn, command, job, own=None):
            if command.name == "auto":
                self.assertTrue(gateway._calc_gen.fenced())
                raise RuntimeError("R533 coordinate booking failed")
            return real(conn, command, job, own)

        with um.patch.object(gateway, "_coord_book_begin", book):
            result = self.send(self.start(action))
        self.assertFalse(result["ok"], result)
        self.assertIn("R533 coordinate booking failed", result["error"])
        self.assertNotIn("auto", self.order)
        self.assertFalse(gateway._calc_gen.fenced())
        self.assertNotEqual(gateway._run_basis["state"], "sent")

    def test_start_releases_its_fence_when_the_integrated_booker_raises(self):
        self.check_fence_on_coordinate_exception("start")

    def test_step_releases_its_fence_when_the_integrated_booker_raises(self):
        self.check_fence_on_coordinate_exception("step")

    def check_failed_slot_consent(self, action):
        self.unconfirm()
        reads = []

        async def failed(*a, **k):
            reads.append(1)
            self.inst["cap"] = cb.CAP_FAILED
            return False, "Full coordinate read failed — no reply"

        with um.patch.object(gateway, "_coord_read_safe", failed):
            first = self.send(self.start(action))
            self.assertEqual(first["ask"]["at"], "record")
            self.assertEqual(self.order.count("auto"), 0)
            self.assertFalse(gateway._calc_gen.fenced())
            second = self.send(self.start(action, consent={
                "ask_id": first["ask"]["ask_id"], "kind": "unchecked"}))
        self.assertTrue(second["ok"], second)
        self.assertEqual(len(reads), 1, "a late unchecked consent must not repeat the failed read")
        self.assertEqual(self.order.count("auto"), 1)
        self.assertFalse(gateway._run_basis["verified"])
        self.assertEqual(gateway._run_basis["accepted"]["kind"], "unchecked")

    def test_start_failed_slot_then_consent_is_unverified_without_another_read(self):
        self.check_failed_slot_consent("start")

    def test_step_failed_slot_then_consent_is_unverified_without_another_read(self):
        self.check_failed_slot_consent("step")

    def check_second_attempt_after_record_question(self, action):
        self.unconfirm()
        real = gateway._start_at_record

        def ask_after_read(sctx, rb):
            sctx.claim = gateway._sa.parse_claim({"calc": "running", "version": 10})
            return real(sctx, rb)

        with um.patch.object(gateway, "_start_at_record", ask_after_read):
            first = self.send(self.start(action))
        self.assertEqual(first["ask"]["at"], "record")
        self.assertEqual(self.order.count("auto"), 0)
        reads = self.order.count("read")
        self.assertGreater(reads, 0)
        self.assertIsNone(gateway._coord_basis_unconfirmed())
        second = self.send(self.start(action, attempt=2))
        self.assertTrue(second["ok"], second)
        self.assertEqual(self.order.count("read"), reads)
        self.assertTrue(gateway._run_basis["verified"])

    def test_start_second_attempt_after_record_question_needs_no_second_read(self):
        self.check_second_attempt_after_record_question("start")

    def test_step_second_attempt_after_record_question_needs_no_second_read(self):
        self.check_second_attempt_after_record_question("step")
