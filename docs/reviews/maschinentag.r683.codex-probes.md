# R683 · Gegenproben zur Einteilung E, F und N

14. Dezember 2026, Gateway aus `c6ecb81d` in einer temporären Kopie.
Der Python-Block lief als `lcnc-gateway/test_r683.py` mit dem Gateway-venv
und der Fake-Bindung des Repos. Die Auswahl lässt die geerbten Fälle der
WCS-Fixture aus. Die Gegenproben zeigen mögliche Reihenfolgen an der
Schreibgrenze. Sie liefern keine Häufigkeiten oder nativen Zeitmessungen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -s test_r683.py -k 'TestStages or first_row or interim_order' --tb=no
```

## Ergebnisse

Neun rote Soll-Assertions, eine grüne Kontrolle mit zwei Befehlen und
eine Beobachtung der Aufrufreihenfolge. Die Fehler sind am Ausgangskopf
reproduziert. Für Plan v2 gibt es noch keinen Produktcode.

| Fall | Beobachtung |
| --- | --- |
| `test_confirm` | Beim Eintritt ins Kommando fordert die Nummer 41 Werkzeug 7 an. Im Executor meldet derselbe Reader bereits `tool_change=False` bei gleicher Werkzeugnummer. Beim HAL-Fake kommt `tool_changed=True` an und die Antwort ist positiv. |
| `test_heal` | G59, TWP-fähig, Generation 2 ohne Bild, Generation 1 hatte `twp_active=False`. `_reader_current_now()` gibt `None`. Die Zulassung der Fixture-Heilung lässt durch. Hier wird nur die Zulassung aufgerufen. |
| `test_step` und `test_step_back` | In AUTO wechselt STAT vor der Ausführung im Schreibthread von idle nach paused bzw. umgekehrt. In beiden Fällen landet `AUTO_STEP` beim Fake. Für den Start aus idle ist die Startfrage wie in `test_button_gates_d.py` neutralisiert. Die Klassenprüfung bleibt aktiv. |
| `test_spindle` | Zwischen Eintritt und Schreibthread wird AUTO von idle zu READING. Der Fake erhält `SPINDLE_OFF` und die Antwort ist positiv. |
| `test_controls` | Unverändert idle gehen sowohl Step als auch der manuelle Spindelstopp hinaus. |
| `test_err` und `test_latch` | Nach zugelassenem Start +5 wird jeweils nur der bezeichnete Ablehnungsgrund erzwungen. Ein normaler Start schließt. Der Wechsel derselben ursprünglichen Lease schreibt Stopp **und** −5. Die zweite Probe isoliert den Transport am erzwungenen Rückgabewert der SL-Sperre. Sie belegt keinen vollständigen realen SL-Ablauf. |
| `test_synch` | Beim ersten simulierten Dateizugriff wird MDI busy. `parameterRead` schließt. `read_g30` schreibt `task_plan_synch` und meldet bei simuliertem DONE und Inode-Wechsel sogar `confirmed:true`. Die Aussage über den Gateway betrifft das Absenden, die Antwort von task ist vorgegeben. |
| `test_first_row` | Die reale Schleife und der Rücklesepfad der Test-Fixture nehmen G54 X=0 aus der neuen Datei an. Nur der Abschluss von G55 wird einmalig auf ERROR gesetzt. Trotz berichteten Teilfehlers bleibt G54 im Stempelcache bei X=3 und A=30°. Der folgende → Zero schreibt `O<go_to_zero> CALL [30.0000]`. |
| `test_interim_order` | Auf dem DETECTOR-Interimspfad kommt zuerst `set_mode` ohne Aufruferprüfung, danach liefert `_coord_touchoff_admission` das Tripel `(None, None, False)`. Der Ablauf schreibt Modus, G10 und Stempel. Die Wrapper zeichnen nur auf. |

## Lokale Quellen für die M6-Frage

Im lokalen Auszug `~/claude-work/bg/upstream-2.9.4/` sind an
`src/emc/usr_intf/axis/extensions/emcmodule.cc:211–251,323–325,980–994`
die Fälle für Echo, Zustand und Rückgabe getrennt. Der MDI-Aufruf gibt
den Fehlerwert von `emcSendCommand` nicht weiter. Bei
`emctaskmain.cc:1422–1438,3539–3566` kann task eine weitere MDI-Zeile
einreihen und das Echo auch bei Fehlerzustand setzen. Daher sind
„gesendet“, „passendes Echo“ und „erfolgreich abgeschlossen“ verschiedene
Aussagen. Das ist ein Quellbefund am lokalen Auszug. Die native Prüfung
der Werkzeugwechselfolge bleibt offen.

## Ausgeführter Block

```python
from unittest.mock import patch
import test_jog_lease_gateway as j
import test_coord_gateway as c
import start_ask_fixture
g, lc = j.gateway, j.linuxcnc

class TestStages(j._Lease):
    def change_with(self, guard, value):
        self.controller(motion_mode=lc.TRAJ_MODE_TELEOP)
        assert self.jog(1)["ok"]
        with patch.object(g, guard, return_value=value):
            try:
                normal = self.jog(2, axis=1)
            except g._WriteRefused as x:
                normal = str(x)
            flip = self.change(1, [0], [{"axis": 0, "vel": -5.}])
        print(guard, normal, flip, self.writes())
        assert self.writes() == [(j.JC, 0, 0, 5.), (j.JS, 0, 0)]

    def test_err(self):
        self.change_with("_err_admission", "reader not ready")

    def test_latch(self):
        self.change_with("_sl_latch_holds", True)

    def test_step(self):
        self.controller(task_mode=lc.MODE_AUTO)
        def paused():
            self.controller(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=True)
        with start_ask_fixture.neutral():
            r = self.at_the_write({"cmd":"auto_step"}, paused, snapshot=j._payload(task_mode=lc.MODE_AUTO))
        print("idle to pause", r, self.cmd.calls)
        assert "auto" not in self.cmd.names()

    def test_controls(self):
        self.controller(task_mode=lc.MODE_AUTO)
        with start_ask_fixture.neutral():
            r = self.at_the_write({"cmd":"auto_step"}, lambda: None, snapshot=j._payload(task_mode=lc.MODE_AUTO))
        assert r["ok"] and "auto" in self.cmd.names()
        self.cmd.calls.clear()
        r = self.at_the_write({"cmd":"spindle_stop"}, lambda: None, snapshot=j._payload(task_mode=lc.MODE_AUTO))
        assert r["ok"] and "spindle" in self.cmd.names()

    def test_step_back(self):
        self.controller(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=True)
        r = self.at_the_write({"cmd":"auto_step"}, lambda: self.controller(task_mode=lc.MODE_AUTO),
                              snapshot=j._payload(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=True))
        print("pause to idle", r, self.cmd.calls)
        assert "auto" not in self.cmd.names()

    def test_spindle(self):
        self.controller(task_mode=lc.MODE_AUTO)
        def busy():
            self.controller(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_READING)
        r = self.at_the_write({"cmd":"spindle_stop"}, busy, snapshot=j._payload(task_mode=lc.MODE_AUTO))
        print("spindle", r, self.cmd.calls)
        assert "spindle" not in self.cmd.names()

    def test_synch(self):
        self.controller(axis_mask=7, task_mode=lc.MODE_MDI)
        async def snapshot(fn, path, keys):
            self.controller(axis_mask=7, task_mode=lc.MODE_MDI, interp_state=lc.INTERP_READING)
            return (len(self.cmd.calls)+1, dict.fromkeys(keys, 0.))
        self.cmd.wait_complete = lambda t: lc.RCS_DONE
        with patch.object(g, "_resolve_var_file_path", return_value="unused"), \
             patch.object(g, "_var_file_thread", snapshot):
            r = self.send_as(dict(cmd="read_g30"), task_mode=lc.MODE_MDI)
            print("synch", g._controller_gate_refusal("parameterRead", True), r, self.cmd.calls)
            assert "task_plan_synch" not in self.cmd.names()

    def test_heal(self):
        self.controller(g5x_index=6)
        g._shared_status = j._payload(g5x_index=6)
        b = g._hal_bridge
        state = ({"twp_active": False}, j.time.monotonic())
        with patch.object(b, "_reader_state", state), \
             patch.object(b, "_reader_current", (1, state)), \
             patch.object(b, "_reader_gen", 2), \
             patch.object(b, "_reader_writer", object()), \
             patch.object(g, "_twp_capability", return_value=True):
            assert g._reader_current_now() is None
            print("heal", g._reserved_heal_check())
            assert g._reserved_heal_admit() is not None

    def test_confirm(self):
        rt, b, writes = g._status_runtime, g._hal_bridge, []
        first = ({"tool_change": True, "tool_prep_number":7}, j.time.monotonic())
        def change():
            second = ({"tool_change": False, "tool_prep_number":7}, j.time.monotonic())
            b._reader_state, b._reader_current = second, (1, second)
        with patch.object(rt, "tool_change_seq", 41), patch.object(rt, "tool_change_tool", 7), \
             patch.object(g, "_tool_change_confirmed", 0), \
             patch.object(b, "_reader_state", first), patch.object(b, "_reader_current", (1, first)), \
             patch.object(b, "_reader_gen", 1), patch.object(b, "_reader_writer", object()), \
             patch.object(g, "_hal_write", lambda msg: writes.append(msg) or True):
            r = self.at_the_write(dict(cmd="confirm_tool_change", request=41), change,
                                  snapshot=j._payload(tool_change_requested=True, tool_change_tool=7,
                                                      tool_change_seq=41, interp_state=lc.INTERP_WAITING))
            print("confirm", r, g._reader_current_now()[0], writes)
            assert not writes

class TestRows(c.TestR521RealStamp):
    def test_first_row(self):
        c.TestR518NamedRows._detector_file(self, "fresh", 0.)
        wait = self.ctl.conn.cmd.wait_complete
        failed = False
        def fail_second(t=5.0):
            nonlocal failed
            last = self.ctl.calls[-1]
            if not failed and last[0] == "mdi" and last[1][0].startswith("G10 L2 P2 "):
                failed = True
                return lc.RCS_ERROR
            return wait(t)
        self.ctl.conn.cmd.wait_complete = fail_second
        r = c.TestR518NamedRows._send(self, {"cmd":"clear_wcs", "target":"all"})
        print("partial", r.get("error"), g._wcs_cache[0]["x"], g._prov_cache.get(1))
        z = c.TestR518NamedRows._send(self, {"cmd":"go_to_zero"})
        print("zero", z)
        assert not r["ok"] and g._wcs_cache[0]["x"] == 0.
        assert not z["ok"] or z["lines"] != ["O<go_to_zero> CALL [30.0000]"]

    def test_interim_order(self):
        self.inst["start_path"] = c.cb.PATH_DETECTOR
        c.coord_fixture.interim(self)
        self.ctl.conn.stat.task_mode = lc.MODE_MANUAL
        events = []
        cadmit, mode = g._coord_touchoff_admission, g.set_mode
        async def read(*a, **kw):
            result = await cadmit(*a, **kw)
            events.append(("coord", result))
            return result
        async def switch(*a, **kw):
            events.append(("switch", kw.get("admit")))
            return await mode(*a, **kw)
        with patch.object(g, "_coord_touchoff_admission", read), patch.object(g, "set_mode", switch):
            r = c.TestR518NamedRows._send(self, {"cmd":"touchoff", "axes":{"Z":0.}})
            print("interim", r["ok"], events, self.ctl.calls)
```
