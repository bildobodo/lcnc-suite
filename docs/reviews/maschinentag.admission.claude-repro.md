# Zulassungen aus den entscheidenden Feldern · Reproduktion am unveränderten Kopf

Claude, 14. Dezember 2026. Kopf `c6ecb81d` (development), Gateway unverändert. Die Datei unten nach `lcnc-gateway/test_admission_repro.py` legen und mit dem Gateway-venv laufen lassen:

```sh
cd lcnc-gateway && .venv/bin/python3 -I -B -m pytest -q -p no:cacheprovider test_admission_repro.py -k Repro
```

Jeder Test verlangt das sichere Verhalten. Am Kopf sind alle fünf rot, die geerbten Fälle der Basisklasse grün:

| Test | Veröffentlicht | Aktuell | Am Kopf erreicht den Fake |
| --- | --- | --- | --- |
| `go_to_zero_plans_from_the_published_fixture` | G54, Stempel A 10° | STAT G55, Stempel A 20° | `O<go_to_zero> CALL [10.0000]` |
| `plane_frame_on_a_published_plane` | Ebene definiert und ausgerichtet | Reader: keine Ebene | `M430` |
| `tool_change_in_a_published_machine_frame` | trt, Rohtyp 1 (Identität) | Reader: Rohtyp 0 (TCP) | `T2 M6`, `G43 H2` |
| `compensation_on_with_a_published_parked_rotary` | `rotary_at_zero` wahr | STAT: A 5° | HAL `compensation_enable: True` |
| `method_change_on_a_published_compensation_off` | Eoffset aus | Reader: `z_eoffset_enable` an | HAL `compensation_method: 1` |

```python
"""Admission package: reproductions on the UNMODIFIED base (each test asserts
the safe behaviour, so each is RED on c6ecb81d where the gap exists).
Exploration file — not committed in this form."""
import unittest
from unittest import mock

import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import gateway  # noqa: E402
from link_fixture import current  # noqa: E402
from test_command_dispatch import TestGoToZeroAndJogStopDispatch, _run, _payload  # noqa: E402


class Repro(TestGoToZeroAndJogStopDispatch):
    def _hal_calls(self):
        calls = []
        def fake(req):
            calls.append(dict(req))
            return True
        p = mock.patch.object(gateway, "_hal_write", fake)
        p.start(); self.addCleanup(p.stop)
        return calls

    # MT647-01: the published fixture picks the stamp; STAT is on G55
    def test_go_to_zero_plans_from_the_published_fixture(self):
        gateway._kins_is_switchable = lambda: True
        gateway._twp_capable = lambda: True
        gateway._prov_cache[1] = {"kins": 0.0, "a": 10.0, "x": 0.0, "y": 0.0, "z": 0.0}
        gateway._prov_cache[2] = {"kins": 0.0, "a": 20.0, "x": 0.0, "y": 0.0, "z": 0.0}
        self._reader(kins_type=0)
        current().stat.g5x_index = 2
        current().stat.task_mode = linuxcnc.MODE_MDI
        r = self._send({"cmd": "go_to_zero"}, kins_type=0, twp_active=False, g5x_index=1,
                       task_mode=linuxcnc.MODE_MDI)
        self.assertNotIn("O<go_to_zero> CALL [10.0000]", self._mdi_lines(), r)

    # MT647-01 (set_kins_mode): the plane vanished since the snapshot
    def test_plane_frame_on_a_published_plane(self):
        self._kins_config(self.TWP_CMDS, twp=True)
        self._reader(kins_type=0, twp_defined=False)
        r = self._send({"cmd": "set_kins_mode", "mode": 2}, kins_type=0, g5x_index=1, **self.ALIGNED)
        self.assertEqual(self._mdi_lines(), [], r)

    # MT647-01 (tool change, gate machineFrame): TCP since the snapshot
    def test_tool_change_in_a_published_machine_frame(self):
        gateway._kins_is_switchable = lambda: True
        gateway._twp_capable = lambda: False
        # the trt family: raw 1 is identity, raw 0 the world kins (TCP)
        self._reader(kins_type=0)
        r = self._send({"cmd": "tool_change", "tool_number": 2}, kins_type=1, g5x_index=1)
        self.assertEqual(self._mdi_lines(), [], r)

    # MT647-02: tilted since the snapshot
    def test_compensation_on_with_a_published_parked_rotary(self):
        calls = self._hal_calls()
        st = current().stat
        st.axis_mask = 0b1111   # X Y Z A
        st.actual_position = (0.0, 0.0, 0.0, 5.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        r = self._send({"cmd": "set_compensation", "enable": True}, rotary_at_zero=True)
        self.assertEqual(calls, [], r)

    # MT647-02: compensation switched on since the snapshot
    def test_method_change_on_a_published_compensation_off(self):
        calls = self._hal_calls()
        self._reader(z_eoffset_enable=True)
        r = self._send({"cmd": "set_compensation_method", "method": 1}, eoffset_enabled=False)
        self.assertEqual(calls, [], r)


if __name__ == "__main__":
    unittest.main()

```
