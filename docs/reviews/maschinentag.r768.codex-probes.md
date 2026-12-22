# R768 · Eine Änderung nach der Synch · 22. Dezember 2026

Stand `a5be9e8a1889cb6c348cc3711ce58a13a1b1bd37`. Die beiden
Dateien im temporären Auszug neben `test_wcs_records_gateway.py` in
`lcnc-gateway/` ablegen. Mit dem Backend-venv aus diesem Verzeichnis
ausführen.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_review768.py::Later test_review768.py::Plane::test_after \
  test_review768.py::Plane::test_before test_active768.py
```

**5 rot, 5 grün.** Das sind zwei Befunde. Die Proben ändern im Fake
den nicht angeforderten X-Wert von 0 auf 7, ohne den alten Stempel
zu erneuern. Zum Zeitpunkt der Synch stimmte der Stempel. Der
Eingriff modelliert einen unabhängigen Schreiber, wie
`test_the_offset_changes_after_the_file_was_saved` am geprüften Kopf.
Der Zeitpunkt ist gezielt gesetzt. Daraus folgt keine Aussage über
die Häufigkeit im nativen Betrieb. Zwei über dieselbe Befehlssperre
laufende Webaufträge sind dafür kein Beispiel.

| Probe | Beobachtung mit Änderung | Kontrolle |
|---|---|---|
| Z-Touch-off G54 bei A30 | X7 im neu gestempelten Satz, danach → Zero auf 30° | ohne Änderung X0, 30° |
| Z-Eintrag G54 bei A0 | X7 neu gestempelt, danach → Zero auf 0° | ohne Änderung X0, 0° |
| Z-Eintrag im inaktiven G55 | X7 neu gestempelt, nach Wechsel zu G55 → Zero auf 0° | ohne Änderung X0, 0° |
| Z durch die Plane | #5232 = −1, kein Hinweis, Anzeige (0.0, False). Erst → Zero verweigert | X7 schon vor der Synch ergibt #5232 = −1, „G54: record not confirmed“, (None, True) |
| Z mit aktivem Python-Koordinatenpfad | Zwei vollständige Lesungen um den G10, anschließend #5234=7 und #5232=0 | dieselben Lesungen, #5234=0 und #5232=0 |

Für die ersten drei Fälle ist die Soll-Aussage, dass nach der
Teiländerung keine Fahrt auf Grundlage des widersprüchlichen Satzes
hinausgeht. Für die Ebene wird die Anzeige vor dem folgenden → Zero
festgehalten. Diese vier Paare benutzen das Fixture `_Machine` bzw.
`TestPlane` mit `DETECTOR` und `interim`.

## test_review768.py

```python
from unittest.mock import patch
import test_wcs_records_gateway as h

CONTROLLER_RESTS = True


class Later(h._Machine):
    def test_touch(self):
        self.part(False, 1, True)

    def test_typed(self):
        self.part(True, 1, True)

    def test_inactive(self):
        self.part(True, 2, True)

    def test_touch_control(self):
        self.part(False, 1, False)

    def test_typed_control(self):
        self.part(True, 1, False)

    def test_inactive_control(self):
        self.part(True, 2, False)

    def part(self, typed, p, changed):
        angle = 0.0 if typed else 30.0
        self.stamp(p, dict(h.AT30, a=angle))
        self.table(angle)
        self._show()
        base = 5221 + 20 * (p - 1)
        kins = h.gateway.wcs_prov_params(p)["kins"]
        sync = self.cmd.task_plan_synch
        observed = []

        def save():
            rc = sync()
            if not observed:
                if changed:
                    self.params[base] = 7.0
                    self._show()
                observed.append(self.params[base])
            return rc

        msg = {"cmd":"set_wcs", "target":"G54" if p == 1 else "G55", "z":1.0} if typed else h.Z_ALONE
        with patch.object(self.cmd, "task_plan_synch", save):
            r = self._send(msg)
        h.current().stat.g5x_index = p
        self._show()
        z, lines = self.zero()
        print("CASE", typed, p, changed, observed, self.params[base], self.params[kins],
              r.get("ok"), r.get("record"), z, lines, flush=True)
        self.assertEqual(observed, [7.0 if changed else 0.0])
        self.assertEqual(self.params[base], observed[0])
        if changed:
            self.assertFalse(lines)
        else:
            self.assertEqual(lines, [f"O<go_to_zero> CALL [{angle:.4f}]"])


class Plane(h.TestPlane):
    def test_after(self):
        self.plane_case(True)

    def test_before(self):
        self.plane_case(False)

    def plane_case(self, after):
        if not after:
            self.params[5221] = 7.0
            self._show()
        sync = self.cmd.task_plan_synch

        def save():
            rc = sync()
            self.params[5221] = 7.0
            self._show()
            return rc

        with patch.object(self.cmd, "task_plan_synch", save):
            r = self._touch_off(Z=0.0)
        shown = self.shown()
        print("CASE plane", after, r.get("ok"), r.get("record"), self.params[5232], shown, self.zero())
        self.assertEqual(self.params[5232], -1.0)
        self.assertEqual((r.get("record"), shown), ("G54: record not confirmed", (None, True)))
```

## test_active768.py

Zusätzliche Gegenprobe mit `PATH_PYTHON`, `DELIVERY_ACTIVE`,
`FakeController.foreign()` und dem Koordinatenpoller. Nach der zweiten
Dateilesung der G54-Felder, also nach dem Inodewechsel, erfolgt der
Eingriff vor der Koordinatenlesung. Parameter, STAT und die simulierten
Interpreterantworten stimmen jetzt auf X7 überein. Maschinen-X bleibt
10 und Werkstück-X ist 3. Die Probe überprüft, dass Python-Lesezeilen
vor und nach G10 hinausgingen. Hier die zwei übrigen MDI-Zeilen aus dem
Lauf mit Änderung.

```text
G10 L20 P1 Z0.000000 #5231=1.000000 #5232=-1.000000
#5232=0.000000 #5233=0.000000 #5234=7.000000 #5235=0.000000 #5236=0.000000 #5231=1.000000
```

```python
import test_wcs_records_gateway as h
import gateway as g
import coord_fixture as cf
from unittest.mock import patch

CONTROLLER_RESTS = True


class Active(h._Machine):
    def test_active(self):
        self.check(True)

    def test_control(self):
        self.check(False)

    def check(self, changed):
        cf.path(self, g._cb.PATH_PYTHON)
        cf.delivery(self, g._cb.DELIVERY_ACTIVE)
        # _RecordingCmd._sent counts calls, it is not a notification hook.
        count = self.cmd._sent
        ctl = cf.FakeController(self, h.current())
        self.cmd._sent = count
        self.stamp(1,dict(h.AT30,a=0.0))
        st = h.current().stat
        st.axis_mask = 15
        st.tool_offset = (0.0,)*9
        st.position = (10.0,20.0)+(0.0,)*7
        st.actual_position = st.position
        ctl.interp[g._cb._PY_TLO[2]] = 0.0
        self.reader.snapshot(kins_type=0,z_eoffset=0.0,z_eoffset_enable=False,eoffset_applied=False)
        synch = self.cmd.task_plan_synch
        def task_sync():
            r = synch()
            st.echo_serial_number = self.cmd.serial
            return r
        self.cmd.task_plan_synch = task_sync
        snapshot = g.read_var_snapshot
        seen = []

        def read(path, keys):
            result = snapshot(path,keys)
            if "5231" not in result[1] or "5221" not in result[1]:
                return result
            seen.append(result[0])
            if len(seen)==2 and changed:
                ctl.foreign()
                self.params[5221] = 7.0
                self._show()
                ctl.interp.update({"params[5221]":7.0, g._cb._PY_ORIGIN[0]:7.0, g._cb._PY_CURRENT[0]:3.0})
            return result

        g._shared_status = h._payload(g5x_index=1,kins_type=0,task_mode=h.linuxcnc.MODE_MDI)
        with patch.object(g,"read_var_snapshot",read):
            r = h._run(cf.with_poller(ctl,g.handle_command({"cmd":"touchoff","axes":{"Z":0.0}},True)))
        mdis = self._mdi_lines()
        print("ACTIVE", changed, r.get("ok"),r.get("error"),r.get("record"),self.params[5221],
              self.params[5232],len(seen),len(mdis),[l for l in mdis if not l.startswith(";py,")][:4])
        self.assertNotEqual(seen[0],seen[1])
        self.assertEqual(len(seen),2)
        self.assertTrue(any(l.startswith(";py,") for l in mdis))
        if r.get("ok"):
            i = next(i for i,l in enumerate(mdis) if l.startswith("G10"))
            self.assertTrue(any(l.startswith(";py,") for l in mdis[:i]))
            self.assertTrue(any(l.startswith(";py,") for l in mdis[i+1:]))
        if changed:
            self.assertFalse(r.get("ok") and self.params[5232]==0.)
        else:
            self.assertTrue(r.get("ok") and self.params[5232]==0.)
```

## Wiederholte Prüfungen

- [R767](maschinentag.r767.codex-probes.md) unverändert, alle 13 grün.
- Backend, 1122 Tests und 2412 Untertests grün. `test_toolsetter_basis.py` folgte unmittelbar auf `test_g30.py`.
- Vier Vitest-Dateien, 144 Tests grün. Keine neue VM- oder Maschinenmessung.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_wcs_records_gateway.py test_twp_prov.py test_twp_settle.py test_admission_fields.py \
  test_gateway_util.py test_coord_basis.py test_coord_gateway.py test_rfl_spindle_gateway.py \
  test_write_right.py test_g30.py test_toolsetter_basis.py test_console_guard.py
cd ../lcnc-webui
node node_modules/vitest/vitest.mjs run --maxWorkers=1 --no-cache \
  src/twpPose.test.ts src/viewer/programZero.test.ts src/ws/statusStore.test.ts src/lcncWs.exports.test.ts
```
