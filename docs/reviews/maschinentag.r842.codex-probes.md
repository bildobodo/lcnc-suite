# R842 · Gegenproben am Stand f279ca6e

Archiv aus `git archive f279ca6e5e8eabf2b545e625ec3ae1819bdf6975`. Kein Checkout im Live-Baum. Getrennte Tests mit Fake-Bindung und HAL-Stand-in, unter der gemeinsamen Lastsperre. Geprüft sind die vom Gateway geschriebenen Befehle. Keine Aussage über eine ausgeführte Maschinenbewegung.

## Ergebnisse

- [Sonde aus R841](maschinentag.r841.codex-probes.md) wiederholt. 5 Tests und 4 Untertests grün. Bei spätem Pausenflag beide Ablehnungen, leere Aufrufliste. Bei Übernahme vor dem Aufräumen weiterhin kein fremder Spindelstopp.
- 983 Backend-Tests und 919 Untertests grün, eine Warnung beim Einlesen absichtlich leerer Daten. Auswahl in `lcnc-gateway` mit `python3 -m pytest -q -o addopts=` und den Dateien `test_admission_fields.py test_button_gates.py test_button_gates_d.py test_command_policy.py test_comp_ask.py test_compensation.py test_compensation_component.py test_g30.py test_ngc_fixtures.py test_rfl_spindle_gateway.py test_sl_gateway.py test_status_runtime.py test_surface_gateway.py test_surface_map.py test_jog_admission.py test_status_age.py test_watchdog_compensation.py`.
- 86 Tests grün mit `vitest run --maxWorkers=1 --no-cache src/jointJog.test.ts src/permissions.test.ts src/surfaceGuide.test.ts` in `lcnc-webui`.

## Grenzen der Freigabe

Die Seite zeigt XYZAC, Enable aus und Z = 0. Die aktuelle Abfrage erhält die unten genannten Daten. Für MDI meldet die Fake-Bindung mit `CONTROLLER_RESTS = True` einen ruhenden Controller. Ohne diese Angabe verweigert schon die unabhängige Ruheprüfung das MDI. Fortsetzen und A-Jog erreichten auch dann die Bindung. In einer ersten Probe mit identischem Z auf Seite und Reader gingen bei −0,4 mm ebenfalls alle drei Schreibungen hinaus.

| Aktuelle Daten | Angefordert | f279ca6e | Kontrolle im Testprozess |
|---|---|---|---|
| XYZAC, trivkins, Enable aus, Map 0, Z −0,4 mm oder unbekannt | MDI, Fortsetzen, A-Jog | 6 von 6 geschrieben | 0 |
| Achsmaske 0, Enable und Z unbekannt | dieselben drei | 3 von 3 geschrieben | 0 |
| XYZAC, fremdes EIN, Deklaration ungelesen, Kinematikpin 0, 1 oder unbekannt | X-, Z-Jog | 6 von 6 geschrieben | 0 |
| XYZAC, trivkins oder gelesene Identität, fremdes EIN | X-, Z-Jog | erlaubt | erlaubt |
| XYZAC, gelesene TCP-Kinematik, fremdes EIN | X-, Z-, A-Jog | abgelehnt | abgelehnt |
| XYZAC, ungelesene Deklaration, fremdes EIN | Ausschalten | `compensation_enable=False` | ebenso |
| XYZAC, trivkins, Enable aus, Z 0 | MDI, Fortsetzen, A-Jog | alle drei geschrieben | ebenso |

Alle 52 Fälle pro Variante mit frischem Zustand. Genau 15 Wechsel, jeweils von geschrieben zu abgelehnt. Die Kontrollvariante ersetzt **nur im Testprozess** die drei strittigen Eingaben durch eine strengere Bewertung. Sie gilt nur für diese mm-Fixture. Sie ersetzt weder die Einheitenprüfung noch eine Produktkorrektur. `mask0` mit tatsächlich gelesenem AUS und Z 0 ist eine Vergleichsmessung zur Isolation des fehlenden Pins, keine Sollvorgabe für Achsadressierung.

`Change` prüft gesondert die Bestätigung 41 für T7. Der Status meldet ein laufendes Programm mit offener Anfrage. Mit fremdem EIN auf XYZAC, auch erst beim Lesen im Schreibthread, kamen jeweils `ok=True`, `[{'tool_changed': True}]` und die Buchung 41. Gleiches Ergebnis bei AUS auf XYZAC und bei EIN auf XYZ. Die letzte Messung ist eine Kontrolle der Maschinenklasse. Die Korrektur der drei Eingaben greift hier nicht in den Bestätigungspfad ein.

## Reproduktion

Den abgelegten Block erneut ausgeführt. 56 Beobachtungen und 52 Kontrollfälle bestätigt. Mit den unten beschriebenen Sperren als Sollwert wurden 17 Fälle rot und 39 blieben grün. Davon entfielen sechs Fehlfreigaben auf den Z-Wert, sechs auf die ungelesene Kinematik, drei auf die Nullmaske und zwei auf die M6-Bestätigung.

Den Python-Block im temporären Archiv als `lcnc-gateway/r842_probe.py` speichern. Aus diesem Verzeichnis mit der Gateway-Testumgebung unter der gemeinsamen Lastsperre ausführen. Die Assertions dokumentieren das **beobachtete** Verhalten einschließlich der Fehlfreigaben. Für eine Rotprobe der 15 Fälle die Zuweisung `expected = True  # observed ...` durch `pass` ersetzen und ohne Kontrollvariable starten. Für die beiden fehlerhaften Bestätigungen müssen im korrigierten Zustand HAL-Liste und Buchung leer bleiben.

```sh
python3 -m pytest -qs -o addopts= r842_probe.py
R842_CONTROL=1 python3 -m pytest -qs -o addopts= r842_probe.py::Boundary
```

```python
from unittest.mock import patch
import test_admission_fields as af
import test_button_gates as buttons
import os

g, lc = af.gateway, af.linuxcnc

CONTROLLER_RESTS = True
MASK = 0b101111

class Boundary(af._Base):
    def setUp(self):
        super().setUp()
        self.st = af.current().stat
        buttons.controller_reads(self.st)
        self.st.joints, self.st.homed = 5, (1,) * 5 + (0,) * 11
        self.st.linear_units = 1.
        self.enterContext(patch.object(g, "_active_jogs", {}))
        self._mode_follows()
        if os.environ.get("R842_CONTROL"):
            runtime = g._status_runtime_mod
            fields, build = runtime.policy_reader_fields, g._policy_state_from_payload

            def pins(hal):
                return dict(fields(hal), eoffset_z=hal.get('z_eoffset') if hal else None)

            def strict(p, *args, **kw):
                s = build(p, *args, **kw)
                if not s.can_tilt:
                    return s
                if not kw.get('kins_read'):
                    s = g._dc_replace(s, kins_switchable=True, kins_type=None)
                mask = getattr(p, 'axis_mask', None)
                if not mask and getattr(p, 'eoffset_enabled', None) is None:
                    return g._dc_replace(s, eoffset_enabled=None)
                z = getattr(p, 'eoffset_z', None)
                if s.eoffset_enabled is False and (not mask or mask & 4):
                    if z is None or abs(z) > 0.001:
                        return g._dc_replace(s, eoffset_enabled=None if z is None else True)
                return s

            self.enterContext(patch.object(runtime, "policy_reader_fields", pins))
            self.enterContext(patch.object(g, "_policy_state_from_payload", strict))

    def case(self, label, decl, mask, enable, z, command, k=0):
        self.st.axis_mask = mask
        self.st.task_mode = lc.MODE_MDI if command == 'mdi' else lc.MODE_MANUAL
        self.st.paused = command == 'resume'
        self.st.interp_state = lc.INTERP_PAUSED if self.st.paused else lc.INTERP_IDLE
        if self.st.paused:
            self.st.task_mode = lc.MODE_AUTO
        self.reader.snapshot(kins_type=k, z_eoffset_enable=enable, z_eoffset=z, comp_map_on=0)
        self.cmd.calls.clear()
        if command == 'mdi':
            msg = dict(cmd='mdi', text='G0 A1')
        elif command == 'resume':
            msg = dict(cmd='cycle_resume')
        elif command == 'off':
            msg = dict(cmd='set_compensation', enable=False)
        else:
            msg = dict(cmd='jog_cont', axis=command, vel=1.)
        with (patch.object(g, "_kins_are_read", af.KINS_ARE_READ),
              patch.object(g, "_kins_decl_cache", decl),
              patch.object(g, "_link_const", lambda *_a: None)):
            read = g._decl_facts()
            result = self._send(msg, axis_mask=MASK, kins_type=k, task_mode=self.st.task_mode,
                                paused=self.st.paused, interp_state=self.st.interp_state,
                                eoffset_enabled=False, eoffset_z=0.)
        print("CASE", label, command, read["kins_read"], read["kins_switchable"], result, self.cmd.calls, flush=True)
        risk = label in ('residue', 'Zmissing', 'bothMissing') or (
            label.startswith("unread") and command in (0, 2))
        expected = label in ("off", "mask0", "off-unread") or (
            (label.startswith("fixed") or label == "switch0") and command in (0, 2))
        if risk and not os.environ.get("R842_CONTROL"):
            expected = True  # observed at f279ca6e, not desired
        self.assertIs(result["ok"], expected)
        if command != "off":
            self.assertEqual(self._names(), [{"mdi":"mdi", "resume":"auto"}.get(command, "jog")] if expected else [])
        g._active_jogs.clear()

    def test_off(self):
        calls = self._hal_calls()
        self.case("off-unread",None,MASK,True,-0.4,'off')
        print('HAL',calls)
        self.assertEqual([c.get("compensation_enable") for c in calls],[False])


def make_case(label, decl, mask, en, z, command, k=0):
    def check(self):
        self.case(label, decl, mask, en, z, command, k)
    return check

for name, decl in (("unread", None), ("fixed", dict(type="trivkins")),
                   ("switch", dict(type="xyzac-trt", identity_first=True))):
    for k in (1, 0, None):
        for axis in (0, 2, 3):
            setattr(Boundary, f"test_{name}{k}_{axis}", make_case(name+str(k), decl, MASK, True, -0.4, axis, k))

for name, mask, en, z in (("off", MASK, False, 0.), ("on", MASK, True, -0.4),
                          ("residue", MASK, False, -0.4), ("Zmissing", MASK, False, None),
                          ("pinMissing", MASK, None, None), ("bothMissing", 0, None, None),
                          ("mask0", 0, False, 0.), ("bothNone", None, None, None)):
    for cmd in ("mdi", "resume", 3):
        setattr(Boundary, f"test_{name}_{cmd}", make_case(name, dict(type="trivkins"), mask, en, z, cmd))


class Change(af._Base):
    def run_case(self, mask, active, late):
        self.st = af.current().stat
        buttons.controller_reads(self.st)
        self.st.axis_mask = mask
        self.st.joints = mask.bit_count()
        self.st.homed = (1,) * self.st.joints + (0,) * (16 - self.st.joints)
        self.st.task_mode, self.st.interp_state = lc.MODE_AUTO, lc.INTERP_READING
        rt = g._status_runtime
        self.enterContext(patch.object(rt, "tool_change_seq", 41))
        self.enterContext(patch.object(rt, "tool_change_tool", 7))
        self.enterContext(patch.object(g, "_tool_change_confirmed", None))
        self.enterContext(patch.object(g, "_kins_are_read", af.KINS_ARE_READ))
        self.enterContext(patch.object(g, "_kins_decl_cache", dict(type="trivkins")))
        calls = self._hal_calls()

        def frame(on):
            self.reader.snapshot(tool_change=True, tool_prep_number=7,
                                 z_eoffset_enable=on, z_eoffset=-0.4 if on else 0., comp_map_on=0)
        frame(active and not late)
        if late:
            count, guard = buttons.closing_at_thread_read(1, lambda: frame(active))
            self.enterContext(guard)
        reply = self._send(dict(cmd="confirm_tool_change", request=41), axis_mask=mask,
                           task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_READING,
                           tool_change_requested=True, eoffset_enabled=active and not late,
                           eoffset_z=-0.4 if active and not late else 0.)
        print("CHANGE", mask, active, late, reply, calls, g._tool_change_confirmed)
        if late:
            self.assertEqual(count[0], 1)
        self.assertEqual(calls, [{"tool_changed": True}])
        self.assertEqual(g._tool_change_confirmed, 41)

    def test_on(self):
        self.run_case(MASK, True, False)

    def test_thread(self):
        self.run_case(MASK, True, True)

    def test_off(self):
        self.run_case(MASK, False, False)

    def test_xyz(self):
        self.run_case(7, True, False)
```
