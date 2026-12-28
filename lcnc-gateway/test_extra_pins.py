"""Extra-pins configuration (live switchkins sampling, TCP phase-2 refinement).

Pins the gating rule for the `motion.switchkins-type` extra pin:

- switchable declared kins (marker policy 'twin' or 'unchecked') → the
  gateway asks the reader to sample it as snapshot field `kins_type`;
- trivkins / no [KINS] (policy 'ignore') → the pin is NOT requested — it
  doesn't exist on those configs and would sit in the reader's missing-pin
  reminder forever.

Same fake-binding pattern as test_ws_lifecycle: install fake_linuxcnc
BEFORE importing gateway, monkeypatch the seams (_parse_kins_decl, the
bridge's reader_connected, _reader_request), restore in finally.
"""
import asyncio
import unittest
import unittest.mock

import fake_linuxcnc

linuxcnc = fake_linuxcnc.install()  # MUST precede `import gateway`

import gateway  # noqa: E402
import gw_facts  # noqa: E402
import gw_state  # noqa: E402
import gw_instance  # noqa: E402
import gw_settings  # noqa: E402


class _StubBridge:
    reader_connected = True


class TestExtraPinsKinsGating(unittest.TestCase):
    def _configured_pins(self, kins_decl):
        """Run _reader_configure_extra_pins with `kins_decl` as the parsed
        declaration; return the pins dict it pushed to the reader."""
        pushed = {}

        async def fake_request(req, **kwargs):
            # every request by its kind: set_extra_pins, then SL's servo
            # witness bracket (set_servo_read, plan SL v5 §1.3)
            pushed[req] = kwargs
            return {"ok": True}

        orig = (gw_facts._parse_kins_decl, gw_state._hal_bridge,
                gw_state._reader_request, gw_settings.load_settings)
        gw_facts._parse_kins_decl = lambda: kins_decl
        gw_state._hal_bridge = _StubBridge()
        gw_state._reader_request = fake_request
        gw_settings.load_settings = lambda: {}
        try:
            asyncio.run(gateway._reader_configure_extra_pins())
        finally:
            (gw_facts._parse_kins_decl, gw_state._hal_bridge,
             gw_state._reader_request, gw_settings.load_settings) = orig
        self.assertIn("set_extra_pins", pushed)
        self.last_pushed = pushed
        return pushed["set_extra_pins"].get("pins") or {}

    def test_the_servo_witness_is_asked_for_every_joint(self):
        """SL (plan v5 §1.3): the reader brackets every joint's motion pins
        with the servo clock — the gateway asks for the joint count."""
        from link_fixture import connect_fake, current
        connect_fake(self)
        current().stat.joints = 3
        self._configured_pins(None)
        self.assertEqual(self.last_pushed.get("set_servo_read"), {"joints": 3})

    def test_switchable_kins_requests_the_pin(self):
        for decl in (
            {"module": "xyzac-trt-kins", "type": "xyzac-trt",
             "identity_first": True, "params": {}},          # twin
            {"module": "weird-kins", "type": "weird",
             "identity_first": False, "params": {}},         # unchecked
        ):
            pins = self._configured_pins(decl)
            self.assertEqual(pins.get("kins_type"), "motion.switchkins-type",
                             f"switchable decl must sample the pin: {decl}")

    def test_trivkins_and_undeclared_do_not_request_the_pin(self):
        for decl in (
            None,                                            # no [KINS] / no STAT
            {"module": "trivkins", "type": "trivkins",
             "identity_first": False, "params": {}},
        ):
            pins = self._configured_pins(decl)
            self.assertNotIn("kins_type", pins,
                             f"non-switchable decl must not sample the pin: {decl}")

    # ── TWP plane-frame pins (W8) ──────────────────────────────────────────
    # A machine parked in TWP entering sim needs the LIVE frame, not the
    # loaded program's first marker; these pins are how it gets one.

    def test_trsrn_requests_the_three_frame_pins_under_the_module_prefix(self):
        pins = self._configured_pins(
            {"module": "xyzacb_trsrn", "type": "xyzacb-trsrn",
             "identity_first": False, "params": {}})
        # "<module>_kins." — the comp prefixes its own name, unlike trt where
        # the prefix IS the module. parse_kins_config special-cases the same
        # quirk; deriving it here keeps a future module rename honest.
        self.assertEqual(pins.get("kins_pre_rot"), "xyzacb_trsrn_kins.pre-rot")
        self.assertEqual(pins.get("kins_primary_angle"),
                         "xyzacb_trsrn_kins.primary-angle")
        self.assertEqual(pins.get("kins_secondary_angle"),
                         "xyzacb_trsrn_kins.secondary-angle")
        # still switchable, so the type pin rides along
        self.assertEqual(pins.get("kins_type"), "motion.switchkins-type")

    def test_non_trsrn_configs_do_not_request_the_frame_pins(self):
        # Gated on the TYPE, not on "is it switchable": a trt machine is
        # switchable and has no such pins, so asking would park three entries
        # in the reader's missing-pin reminder for the life of the session.
        for decl in (
            None,
            {"module": "trivkins", "type": "trivkins",
             "identity_first": False, "params": {}},
            {"module": "xyzac-trt-kins", "type": "xyzac-trt",
             "identity_first": True, "params": {}},
            {"module": "weird-kins", "type": "weird",
             "identity_first": False, "params": {}},
        ):
            pins = self._configured_pins(decl)
            for f in ("kins_pre_rot", "kins_primary_angle", "kins_secondary_angle",
                      "twp_pose_a", "twp_pose_b", "twp_pose_c", "twp_datum_seq"):
                self.assertNotIn(f, pins, f"{f} must not be sampled for {decl}")

    def test_twp_capable_is_the_pin_gate_predicate(self):
        # TWP-08: the policy's twp_capable and the twp-helper pin
        # registration are ONE predicate — a config that samples the TWP
        # pins is exactly a config whose G59 rows are reserved and whose
        # Capture button exists. Pinned against every declaration shape.
        for decl in (
            None,
            {"module": "trivkins", "type": "trivkins",
             "identity_first": False, "params": {}},
            {"module": "xyzac-trt-kins", "type": "xyzac-trt",
             "identity_first": True, "params": {}},
            {"module": "weird-kins", "type": "weird",
             "identity_first": False, "params": {}},
            {"module": "xyzacb_trsrn", "type": "xyzacb-trsrn",
             "identity_first": False, "params": {}},
        ):
            pins = self._configured_pins(decl)
            orig = gw_facts._parse_kins_decl
            gw_facts._parse_kins_decl = lambda d=decl: d
            try:
                capable = gw_facts._twp_capable()
            finally:
                gw_facts._parse_kins_decl = orig
            self.assertEqual(capable, "twp_pose_a" in pins, decl)

    # ── Plane pose staleness (table-aware wave) ────────────────────────────

    def test_trsrn_requests_the_plane_pose_pin(self):
        # The machine-frame A the plane assumes; the UI compares it against
        # the live table pose to warn that the stored frame is stale.
        pins = self._configured_pins(
            {"module": "xyzacb_trsrn", "type": "xyzacb-trsrn",
             "identity_first": False, "params": {}})
        self.assertEqual(pins.get("twp_pose_a"), "twp-helper-comp.twp-pose-a")
        # TWP-04: the head solve depends on all three rotaries.
        self.assertEqual(pins.get("twp_pose_b"), "twp-helper-comp.twp-pose-b")
        self.assertEqual(pins.get("twp_pose_c"), "twp-helper-comp.twp-pose-c")

    def test_trsrn_registers_datum_seq_before_the_datum_pins(self):
        # The reader samples extra pins in insertion order; "seq changed ⇒
        # datum current" holds only if the seq is read BEFORE the datum
        # pins (the helper writes the datum first, the seq last).
        pins = self._configured_pins(
            {"module": "xyzacb_trsrn", "type": "xyzacb-trsrn",
             "identity_first": False, "params": {}})
        self.assertEqual(pins.get("twp_datum_seq"), "twp-helper-comp.twp-datum-seq")
        order = list(pins)
        for f in ("twp_ox", "twp_oy", "twp_oz"):
            self.assertLess(order.index("twp_datum_seq"), order.index(f), order)


class TestTheBridgeKnowsWhoItIsFor(unittest.IsolatedAsyncioTestCase):
    """The HAL bridge stands below the gateway, which tells it once, while it
    is imported, who says hello and hears of a connection or a refusal."""

    async def test_the_gateway_made_itself_known(self):
        bridge, asked, heard = gw_state._hal_bridge, asyncio.Event(), []

        async def pins():
            asked.set()
        with unittest.mock.patch.object(gw_instance, "_bound_instance", (4711, 12)), \
                unittest.mock.patch.object(gateway, "_reader_configure_extra_pins", pins), \
                unittest.mock.patch.object(gw_instance, "_request_process_shutdown", heard.append), \
                unittest.mock.patch.object(gw_instance, "_arm_shutdown_deadline"), \
                unittest.mock.patch.object(gw_instance, "_bind_once_enabled", lambda: True):
            self.assertEqual(bridge._hello()["instance"], {"pid": 4711, "start": 12})
            bridge._on_reader_connect()
            await asyncio.wait_for(asked.wait(), 5)
            bridge._on_rejected("reader", "stale_instance")
        self.assertEqual(heard, ["HAL reader rejected this gateway as stale"])


class TestHealthArmedClients(unittest.TestCase):
    """`/health` reports armed client COUNT so a harness can check, before it
    starts, whether anyone can answer an M6 (this config has no HAL loopback
    for the tool-change half, so an unattended run would just block).

    The regression it pins: `_clients` is Dict[int, ClientState], and a first
    cut iterated the dict — yielding int KEYS — with
    `getattr(c, "armed", False)`, which silently reported zero armed clients
    forever. A silent fallback inside the feature built to remove one."""

    def _health(self, states):
        orig = dict(gw_state._clients)
        gw_state._clients.clear()
        gw_state._clients.update(states)
        try:
            return gateway.health()
        finally:
            gw_state._clients.clear()
            gw_state._clients.update(orig)

    def test_counts_armed_client_values_not_dict_keys(self):
        class _C:
            def __init__(self, armed): self.armed = armed
        h = self._health({1: _C(True), 2: _C(False), 3: _C(True)})
        self.assertEqual((h["clients"], h["armed_clients"]), (3, 2))

    def test_no_clients_reports_zero(self):
        h = self._health({})
        self.assertEqual((h["clients"], h["armed_clients"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
