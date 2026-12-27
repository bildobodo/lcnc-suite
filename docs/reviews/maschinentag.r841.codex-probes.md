# R841 · Codex · Stopp und manuelle Spindel bei gesetztem Pausenflag

Untersucht am 27. Dezember 2026 in temporären Archiven. Basis `efd38874`, Kopf `7f113b2fe17f6b7d0e816def41cf47489865dcd1`. Kein Zugriff auf eine Maschine. Die Beobachtung endet bei den Aufrufen der Fake-Bindung.

## Wiederholung von R840

Die beiden [Proben aus R840](maschinentag.r840.codex-probes.md) liefen unverändert am neuen Kopf. Der gute Ein-Test-Lauf lieferte Exit 0. Nachträglicher Exit 17 und Zeitlimit des Sammlers sowie Exit 17 eines Testteils lieferten jeweils Exit 1. Leere und fremde Teil-XML lieferten Exit 1 ohne gemeinsame XML. Beim Gateway bestanden alle vier Tests mit 21 Unterfällen. Pause hatte genau zwei Polls. Bei Idle mit Pausenflag am ersten oder zweiten Poll kam kein `SPINDLE_OFF`.

Die reguläre Auswahl unter der gemeinsamen Lastsperre bestand ebenfalls. Das Archiv verwendete die Python-Umgebung des Gateways und das lokal vorhandene pyright 1.1.407.

```sh
python3 -m pytest -q scripts/test_backend_pool.py
cd lcnc-gateway
python3 -m pytest -q -o addopts= test_status_age.py test_stop_order.py test_link_ownership.py test_suite_runner.py test_command_dispatch.py test_jog_admission.py test_button_gates.py test_button_gates_d.py test_rfl_spindle_gateway.py test_stall_observer.py test_no_stop_waits.py test_coord_basis.py test_coord_basis_one_rule.py test_coord_gateway.py test_rfl_spindle.py test_admission_fields.py
```

41 Verteilertests, 973 Gateway-Tests und 1.474 Untertests. `git diff --check efd38874..7f113b2f` sauber.

## MT-I349 · Manuelle Spindel

Maschine in der Testumgebung an, referenziert, Interpreter `INTERP_IDLE`. In MANUAL gilt das Flag entweder schon beim publizierten Bild und allen Controller-Lesungen oder erstmals im Schreibthread. Im Fall AUTO setzt die Sonde es vor der Schreibentscheidung für den Wechsel nach MANUAL. Der Mode-Stub übernimmt den Zielmodus und lässt das Flag stehen. Aufrufe sind in Reihenfolge angegeben.

| Probe | `efd38874` | `7f113b2f` | Kontrollkopie |
| --- | --- | --- | --- |
| MANUAL, Flag aus, Fwd / Rev / + / − / Stopp einzeln | alle gesendet | alle gesendet | alle gesendet |
| MANUAL, Flag an, Fwd / Rev / + / − einzeln | alle gesendet | alle gesendet | alle verweigert |
| MANUAL, Flag an, Stopp | gesendet | verweigert | verweigert |
| Flag erst im Schreibthread, Fwd mit 1000, dann Stopp | Fwd, Off | **Fwd allein** | keine Schreibung |
| AUTO, Flag erst im Schreibthread, Fwd mit 1000 | MANUAL, Fwd | MANUAL, Fwd | keine Schreibung |

Die Kontrollkopie ändert ausschließlich `"spindleManual": _BASE + _IDLE + (_R_SPINDLE_FREE, _R_SPINDLE_HOMING,),` in `command_policy.py`. Damit prüft bereits der Moduswechsel dieselbe Bedingung. Die Ausnahme für das Aufräumen eines abgebrochenen Starts bleibt unverändert.

## Ab Zeile starten

Mit `START_ADMISSION` aus `test_rfl_spindle_gateway.py` (beide echten Zulassungsfunktionen wieder eingesetzt) und allein `paused=True` nach dem Spindelstart kamen in direktem Weg und Sequenz jeweils `[1, "auto"]`. Das ist an allen drei Ständen gleich. `refuse_auto()` stellt zusätzlich eine Ablehnung von `set_mode(AUTO)` her. Dieser Unterschied ist für die Begründung des Aufräumens wichtig. Bei solcher Ablehnung, gesetztem Flag und einer weiteren Spindelübernahme in gleicher Richtung verweigerte der Aufräumauftrag auf beiden Wegen das Abschalten mit `another command may own the spindle`.

## Wiederholen

Den Block als `lcnc-gateway/r841b.py` in einem Archiv mit Testdaten ablegen und aus `lcnc-gateway` mit `python3 -u -m pytest -qs -o addopts= r841b.py` starten. `MANUAL`, `SWITCH`, `LATE` und `RFL` protokollieren den Vergleich. `LATER` prüft die Übernahme zusätzlich mit einer Assertion. Die Tabelle wertet die protokollierten Antworten und Aufrufe aus.

```python
from unittest.mock import patch
import test_status_age as age
import test_rfl_spindle_gateway as rfl
import test_button_gates as gates

CONTROLLER_RESTS = True
g, lc = age.gateway, age.linuxcnc

class Manual(age._Aged):
    def test_pairs(self):
        for flag in [False, True]:
            for cmd in ['spindle_forward', 'spindle_reverse', 'spindle_increase', 'spindle_decrease', 'spindle_stop']:
                self.cmd.calls.clear()
                self.published(paused=flag)
                age.controller_reads(age.current().stat, paused=flag)
                msg = {'cmd': cmd}
                if cmd in ('spindle_forward', 'spindle_reverse'):
                    msg['speed'] = 1000
                reply = age._run(g.handle_command(msg, True))
                print('MANUAL',flag,cmd,reply,self.cmd.calls)
    def test_before_manual_switch(self):
        self.published(task_mode=lc.MODE_AUTO)
        st = age.current().stat
        age.controller_reads(st,task_mode=lc.MODE_AUTO,state=lc.RCS_DONE,echo_serial_number=0,queued_mdi_commands=0)
        change = self.cmd.mode
        def switch(mode):
            change(mode)
            st.task_mode=mode
        self.cmd.mode = switch
        count, late = gates.closing_at_thread_read(1, lambda: setattr(st,'paused',True))
        with late:
            result = age._run(g.handle_command({'cmd':'spindle_forward','speed':1000}, True))
        print('SWITCH',count,result,self.cmd.calls)
    def test_at_write(self):
        self.published()
        st = age.current().stat
        age.controller_reads(st)
        count, late = gates.closing_at_thread_read(1, lambda: setattr(st,'paused',True))
        with late:
            result = age._run(g.handle_command({'cmd':'spindle_forward','speed':1000}, True))
        stop = age._run(g.handle_command({'cmd':'spindle_stop'}, False))
        print('LATE',count,result,stop,self.cmd.calls)

class Starts(rfl._Spin):
    def test_flag_alone(self):
        for way in self.each():
            def flag():
                self.st.paused=True
            self.at_spindle=flag
            with patch.multiple(g, **rfl.START_ADMISSION):
                result = self.go(way)
            print('RFL',way,result,self.sent)
    def test_takeover(self):
        for way in self.each():
            self.refuse_auto()
            real = g._rfl_spindle_off
            async def later(rec):
                async with g._get_cmd_lock():
                    await g._cmd_blocking(g.link(),g.op(lc.command.spindle,rfl.FWD,1000),wait=None)
                assert self.st.paused
                answer = await real(rec)
                print("LATER",way,answer,self.sent)
                return answer
            with patch.object(g, "_rfl_spindle_off", later):
                self.go(way, after=2*self.GRACE)
            self.assertEqual(self.sent,[rfl.FWD,rfl.FWD])
```
