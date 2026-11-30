"""R543: run with pytest -p conftest from the isolated gateway copy.

Fake controller only; native binding and host discovery are disabled by
the repository's conftest/fake_linuxcnc. No live endpoint.
"""
import test_coord_gateway as fixture

gw, cb = fixture.gateway, fixture.cb
RETRY = "Full coordinate read failed — read again in Offsets"
RESTART = "Full coordinate read unavailable — restart LinuxCNC"


class TestRecovery(fixture._Base):
    def setUp(self):
        super().setUp()
        fixture._publish(self)

    def touch(self):
        return fixture._run(gw._coord_touchoff_admission(
            self.link, "mdi", 1, {"X": 0.0}, None, None))[0]

    def test_job_error_all_reason_paths_then_deliberate_recovery(self):
        self.ctl.fail_py = "error"
        self.assertEqual(self.read(), (False, RETRY))
        self.assertEqual(gw._coord_basis_unconfirmed(), RETRY)
        self.assertEqual(gw._coord_basis_status()["reason"], RETRY)
        n = len(self.ctl.calls)
        self.assertEqual(self.touch(), RETRY)
        self.assertEqual(self.read(), (False, RETRY))
        self.assertEqual(len(self.ctl.calls), n)
        self.ctl.fail_py = None
        self.assertEqual(self.read(deliberate=True), (True, None))
        self.assertEqual(gw._coord_instance()["cap"], cb.CAP_OK)
        self.assertIsNone(gw._coord_basis_unconfirmed())
        self.assertIsNone(gw._coord_basis_status()["reason"])

    def test_plugin_unavailable_all_reason_paths_no_retry(self):
        self.ctl.fail_py = "uninit"
        self.assertEqual(self.read(), (False, RESTART))
        self.assertEqual(gw._coord_basis_unconfirmed(), RESTART)
        self.assertEqual(gw._coord_basis_status()["reason"], RESTART)
        n = len(self.ctl.calls)
        self.ctl.fail_py = None
        self.assertEqual(self.read(deliberate=True), (False, RESTART))
        self.assertEqual(self.touch(), RESTART)
        self.assertEqual(len(self.ctl.calls), n)

    def test_unknown_path_never_suggests_a_hidden_retry(self):
        self.inst["latched"] = True
        self.inst["cap"] = cb.CAP_ERROR
        self.assertEqual(self.touch(), RESTART)
        self.assertEqual(self.read(deliberate=True),
                         (False, "Coordinate read unknown — restart LinuxCNC"))
        self.assertNotIn("read again", gw._coord_basis_unconfirmed())
        self.assertEqual(self.ctl.calls, [])
