# R682 · Gegenproben zur Zulassung am Schreibpunkt

Unveränderter Gateway aus `c6ecb81d`, temporäre Kopie, Fake-Bindung aus
`test_jog_lease_gateway.py`. Der Mitschrieb belegt die Aufrufe am Fake.
Er misst weder die Häufigkeit der Reihenfolgen noch eine Maschinenreaktion.
Kein Produkt-Patch, kein simulierter Dispatcher-Wartepfad aus R649.

Den Python-Block in einer Testkopie als `lcnc-gateway/test_r682.py` ablegen.
Mit dem Gateway-venv aus diesem Verzeichnis ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider --tb=short -s test_r682.py
```

## Beobachtung am 14. Dezember 2026

| Fall | Bedingung und beobachtete Folge |
| --- | --- |
| `test_flip` rot | Beide Gamepad-Frames derselben Lease bereits empfangen. Der erste antwortet „Homing in progress“, der zweite nach Ende des Referenzierens `ok:true`. Einziger Jog ist `(CONTINUOUS, 0, 0, -5.0)`. |
| `test_end` grün | Der Empfang des Lease-Endes vor der Änderung liefert für diese `expired:true`. Kein Jog. |
| `test_normal` grün | Beide zugelassen. Start +5, Stop, Start −5. |
| `test_old` rot | TRT ohne identityfirst, Typ 0, Istposition und Sollposition innerhalb der Grenzen. Nur das Bild meldet X außerhalb. Der Fake übernimmt `teleop_enable(0)`, danach `(CONTINUOUS, 1, 0, 5.0)`. |
| `test_control` grün | Dieselben aktuellen Werte, leere veröffentlichte Liste. Kein Wechsel, `(CONTINUOUS, 0, 0, 5.0)`. |
| `test_step` rot | MDI, idle, Homing verloren. `_program_start_refusal` gibt `None`, `run` meldet „Not homed“. Der RFL-Helfer schreibt `G53 G0 Z0`. Nur die Abschlusswartezeit nach der Schreibung ist ersetzt. |
| `test_g30` rot | Die simulierte Synch-Rückkehr liefert passende Basiswerte und wechselt STAT auf ON + AUTO, idle. `g30Write` schließt. Trotzdem `mode(MDI)`, dann `#5181=1.000000`. Der simulierte zweite Read-back meldet die alte Zahl, die Antwort ist negativ. |
| `test_unknown_fixture` rot | Aktives Fixture in Bild und STAT unbekannt. MDI-Wechsel und `O<go_to_zero> CALL [0.0000]`, Antwort positiv. |

Drei weitere Methoden sind Messpunkte ohne Soll-Assertion. Bei `test_m6`
liest der Fake das geplante Gate an beiden Zeilen mit. Nach dem ersten
Aufruf setzt er den Interpreter auf READING. Die heutige Folge schreibt
beide Blöcke, das mitgelesene `machineFrame` liefert zuerst `None`, dann
„Machine busy“. Bei `test_generation` hat Generation 2 noch kein Bild.
`_reader_current_now()` liefert `None`, `_reader_fresh_snapshot()` noch
`{"kins_type": 0}` der Generation 1. Bei `test_hal` ist der Pin
`_command_link.get()` im Executor leer. Der Test sendet nichts an HAL.

Die Lease-Proben nutzen den Empfangshelfer und zweimal den echten
`_execute_client_command` in FIFO-Reihenfolge. Die Ausgabe der Antworten
wird aufgezeichnet. Ein Socket, ein Browser und die Überlast der Queue
werden dafür nicht simuliert. Die Gate-Abfrage bei M6 ist eine Beobachtung
zum Plan. Ein Zeitverlauf auf der Maschine ist damit nicht nachgewiesen.

```python
from unittest.mock import patch, AsyncMock
import test_jog_lease_gateway as j
g, lc = j.gateway, j.linuxcnc

class TestR682(j._Lease):
    def flip(self, end=False, deny=True):
        a = self.receive(dict(cmd="jog_cont", axis=0, vel=5., lease=1, via="gamepad"))
        b = self.receive(dict(cmd="jog_change", stop=[0], axes=[dict(axis=0, vel=-5.)],
                              lease=1, via="gamepad"))
        g._shared_status = j._payload(inpos=True, current_vel=0.)
        replies = []
        async def run():
            self.controller(homing=deny, motion_mode=lc.TRAJ_MODE_TELEOP)
            await g._execute_client_command(921, self.writer, None, a)
            if end:
                self.receive(dict(cmd="jog_lease_end", lease=1))
            self.controller(motion_mode=lc.TRAJ_MODE_TELEOP)
            await g._execute_client_command(921, self.writer, None, b)
        with patch.object(g, "_client_reply", lambda client, frame: replies.append(frame)):
            j._run(run())
        print("flip", end, deny, replies, self.writes())
        if deny:
            assert "Homing in progress" in replies[0]["error"]
            assert self.writes() == []
            assert not replies[1]["ok"]
        else:
            assert all(r["ok"] for r in replies)
            assert self.writes() == [(j.JC, 0, 0, 5.), (j.JS, 0, 0), (j.JC, 0, 0, -5.)]

    def test_flip(self): self.flip()
    def test_end(self): self.flip(end=True)
    def test_normal(self): self.flip(deny=False)

    def limit(self, old):
        self.controller(motion_mode=lc.TRAJ_MODE_TELEOP, joint_actual_position=(0.,)*16)
        def take_mode(value):
            self.cmd.calls.append(("teleop_enable", (value,), {}))
            j.current().stat.motion_mode = lc.TRAJ_MODE_TELEOP if value else lc.TRAJ_MODE_FREE
        self.cmd.teleop_enable = take_mode
        state = ({"kins_type": 0}, j.time.monotonic())
        with patch.object(g, "_reader_current_now", return_value=state), \
             patch.object(g, "_reader_state_now", return_value=state), \
             patch.object(g, "_kins_is_switchable", return_value=True), \
             patch.object(g, "_twp_capable", return_value=False), \
             patch.object(g, "_identity_first", return_value=False):
            r = self.send_as(dict(cmd="jog_cont",axis=0,vel=5.),
                             kins_type=0, joints_beyond_limit=old)
            print("limit", old, r, self.cmd.calls)
            assert "teleop_enable" not in self.cmd.names()
            assert self.writes() == [(j.JC, 0, 0, 5.)]

    def test_old(self): self.limit(["X"])
    def test_control(self): self.limit([])

    def test_step(self):
        g._shared_status = j._payload(inpos=True, current_vel=0.)
        self.controller(homed=False, task_mode=lc.MODE_MDI)
        g._cmd_lock = None
        with patch.object(g, "_kins_is_switchable", return_value=False), \
             patch.object(g, "_rfl_wait_interp_idle", AsyncMock(return_value=(True,""))):
            print("start", g._program_start_refusal(True), g._controller_gate_refusal("run", True))
            print("step", j._run(g._rfl_mdi_step("G53 G0 Z0", 1)), self.cmd.calls)
            assert "mdi" not in self.cmd.names()

    def test_m6(self):
        gates = []
        def observe(line):
            gates.append((line, g._controller_gate_refusal("machineFrame", True)))
            j.current().stat.interp_state = lc.INTERP_READING
        self.cmd.mdi = observe
        print("M6", self.send_as(dict(cmd="tool_change", tool_number=2)), gates)

    def test_hal(self):
        pins = []
        def observe(data):
            pins.append((data, g._command_link.get() is not None))
            return True
        with patch.object(g, "_hal_write", observe):
            print("HAL", self.send_as(dict(cmd="set_compensation", enable=True)), pins)

    def test_g30(self):
        self.controller(axis_mask=7)
        async def stored(path, keys):
            self.controller(axis_mask=7, task_mode=lc.MODE_AUTO, task_state=lc.STATE_ON)
            print("after synch", g._controller_gate_refusal("g30Write", True))
            return dict.fromkeys(keys, 0.)
        with patch.object(g, "_resolve_var_file_path", return_value="unused"), \
             patch.object(g, "_g30_limits", return_value={}), \
             patch.object(g, "_g30_synch_read", stored):
            r = self.send_as(dict(cmd="set_g30", values=dict(X=1.), based_on=dict(X=0.)))
            print("g30", r, self.cmd.calls)
            assert self.cmd.calls == []

    def test_generation(self):
        b = g._hal_bridge
        state = ({"kins_type": 0}, j.time.monotonic())
        with patch.object(b, "_reader_state", state), \
             patch.object(b, "_reader_current", (1, state)), \
             patch.object(b, "_reader_gen", 2), \
             patch.object(b, "_reader_writer", object()):
            print("generation", g._reader_current_now(), g._reader_fresh_snapshot())

    def test_unknown_fixture(self):
        self.controller(g5x_index=None)
        r = self.send_as(dict(cmd="go_to_zero"), g5x_index=None)
        print("fixture", r, self.cmd.calls)
        assert self.cmd.calls == []
```
