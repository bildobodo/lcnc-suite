# R757 · Gegenproben zu 3b-2 A · 22. Dezember 2026

Verglichen wurden `49dd6f0f53d802d8b992fb13f9d6d0a78a22e2ee` und
`6d56a2e72ea7eedc44324f1745fa2b1a78752219`. `git diff --check` ist sauber.
Die Backend-Proben liefen in temporären Git-Auszügen mit Fake-Bindung,
wegen der lokalen Test-Sockets und asynchronen Aufrufe außerhalb der Sandbox.
Sie zeigen die Aufrufe an die Bindung und die Antworten des Gateways.
Sie messen weder eine reale Spindel noch die Laufzeiten der LAN-Simulation.
Ich habe kein Gate und keinen nativen Lauf gestartet.

## Bestehende Prüfungen an 6d56a2e7

Im Verzeichnis `lcnc-gateway` bestanden **583 Tests und 601 Untertests**
in 47,85 s.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_rest_gateway.py test_controller_rest.py test_rfl_guard.py \
  test_admission_fields.py test_stop_order.py test_command_policy.py \
  test_coord_gateway.py test_status_runtime.py test_toolsetter_sync.py
```

## Zusätzliche Fälle an 6d56a2e7

Die sechs Testmethoden unten ergaben zehn rote Einzel- bzw. Unterfälle.
Die erfolgreiche Ausführung eines umgebenden Tests mit roten Unterfällen
zählt pytest separat. Die Tests nutzen die Klassen aus `test_rest_gateway`.

| Fall | Beobachtung mit dem unveränderten Gateway |
| --- | --- |
| MT-I218 · zwei Verbindungen | Während die Befehlssperre belegt ist, reiht sich der Stopp vor der MDI ein. Die Warteschlange zeigt `[True, False]`. Beide Antworten sind positiv. Die Bindung sieht `spindle(0)`, `mdi('#3116=0.000000')`, `wait_complete(0.05)`, `mdi('M3 S100')`. |
| MT-I219 · drei unlesbare Felder | Jeweils nur ein Feld fehlt nach der Absendung von `#3116=0`. In allen drei Fällen wird `_skip_flag_unknown=False` ohne Fehlerphase gebucht. |
| MT-I219 · vorübergehender Fehler | Auf der Uhr des Tests ab 0,65 s ERROR, ab 1,25 s DONE. Auch hier wird die Löschung positiv gebucht. Der Fehler liegt innerhalb der zweisekündigen Schonfrist nach der MDI. |
| MT-I220 · negativer Abschluss | Nur der Spindelaufruf erhält `RCS_ERROR` von `wait_complete`. Die folgende Statuslesung zeigt DONE. Direkt und als Sequenz folgen `mode` und `auto` mit positivem Ergebnis. |
| MT-I220 · offener Ausgang | Der Spindelaufruf hinterlässt EXEC. Die Wartefunktion verbraucht jedes Zeitstück und meldet −1. Nach der unveränderten Frist von 2 s enden beide Wege mit „Controller busy — try again“ und genau einem Spindelaufruf (vorwärts, 1000). |
| MT-I221 · FREE | Bei `homed=None` geht `mode(1)` mit positiver Antwort hinaus. Der instrumentierte Rückkehrtest wird nullmal aufgerufen. |

Der Zähler im Timeout-Fall macht nur das Fehlen einer zweiten Schreibung
sichtbar. Für die spätere Abnahme von C braucht es die differenzierten
Fälle aus v13 C.1–C.2 einschließlich der Bindung an den eigenen Auftrag.
Ein blindes Ausschalten wäre kein ausreichender Fix.

Im temporären Auszug den folgenden Block als `lcnc-gateway/test_codex757.py`
speichern und im selben Verzeichnis ausführen.

```sh
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_codex757.py -k test_757_ -s --tb=short
```

```python
from time import sleep
from unittest.mock import patch
import test_rest_gateway as t
g, l = t.gateway, t.linuxcnc
CONTROLLER_RESTS = True

class Stop(t.TestRightBehindAnother):
    def test_757_foreign_before_lock(self):
        with self.one(state=t.EXEC) as (ws, c, st), self.ws_http.websocket_connect("/ws") as other:
            portal = self.ws_http.portal
            lock = g._get_cmd_lock()
            portal.call(lock.acquire)
            try:
                ws.send_json({**self.MDI, "text":"M3 S100"})
                self.until(ws, lambda: len(g._settling)==1)
                other.send_json({"cmd":"spindle_stop","req_id":"s"})
                self.until(ws, lambda: any(stop for _,stop in lock._line))
                st.state = t.DONE
                self.until(ws, lambda: not g._settling)
                print("OBS line", [x for _,x in lock._line])
            finally:
                portal.call(lock.release)
            b, = self.answer(other, "s")
            a, = self.answer(ws, "m")
            print("OBS foreign", a, b, self.cmd.calls, flush=True)
            self.assertEqual(self.went(), ["spindle"])

class Clear(t.TestTheSkipFlagsClear):
    def test_757_unread(self):
        for name in ("state","queued_mdi_commands","echo_serial_number"):
            with self.subTest(name):
                g._skip_flag_unknown = True
                self.cmd.calls.clear()
                self.clear((0.65,lambda: setattr(self.st,name,None)))
                print("OBS clear",name, self.lines(),g._skip_flag_unknown,self.phases,flush=True)
                delattr(self.st,name)
                self.assertTrue(g._skip_flag_unknown)

    def test_757_transient_error(self):
        self.clear((0.65,lambda: setattr(self.st,"state",t.ERROR)),
                   (1.25,lambda: setattr(self.st,"state",t.DONE)))
        print("OBS transient",self.lines(),g._skip_flag_unknown,self.phases,flush=True)
        self.assertTrue(g._skip_flag_unknown)

class Rfl(t.TestRunFromLinesSpindle):
    def test_757_error(self):
        for method in (self.direct,self.sequence):
            with self.subTest(method.__name__):
                self.st.task_mode, self.st.state = t.MANUAL, t.DONE
                cmd = self.ctl.conn.cmd
                original = cmd.wait_complete
                def finish(*a):
                    if self.sent and self.sent[-1]=="spindle":
                        return t.ERROR
                    return original(*a)
                with patch.object(cmd,"wait_complete",finish):
                    r = method()
                print("OBS spindle",method.__name__,r,self.sent,flush=True)
                self.assertNotIn("auto",self.sent)

    def test_757_pending(self):
        for method in (self.direct,self.sequence):
            with self.subTest(method.__name__):
                self.st.task_mode, self.st.state = t.MANUAL, t.DONE
                cmd = self.ctl.conn.cmd
                original = cmd.spindle
                calls = []
                def pending(*a):
                    calls.append(a)
                    original(*a)
                    self.st.state = t.EXEC
                wait = cmd.wait_complete
                def timeout(seconds):
                    if self.sent and self.sent[-1]=="spindle":
                        sleep(seconds)
                        return -1
                    return wait(seconds)
                with patch.object(cmd,"spindle",pending), patch.object(cmd,"wait_complete",timeout):
                    r = method()
                print("OBS pending",method.__name__,r,self.sent,calls,flush=True)
                self.assertFalse(r["ok"])
                self.assertNotIn("auto", self.sent)
                self.assertEqual(len(calls), 2, "no spindle-off after refusal")

class Manual(t.TestReselect):
    def test_757_homed_missing(self):
        self.st.motion_mode, self.st.homed = l.TRAJ_MODE_FREE, None
        with patch.object(g,"_teleop_return_refusal",return_value="blocked") as check:
            r = self.reselect()
        print("OBS manual",r,self.sent(),check.call_count,flush=True)
        self.assertFalse(r["ok"])
```

### Isolierte Kontrolländerungen

Nur in der temporären Kopie habe ich vier Änderungen zusammen erprobt.

- In `_stop_turn` die bestehende Entfernung der älteren Plätze zusätzlich
  direkt vor dem Eintritt in `_get_cmd_lock().stop()` ausführen.
- In `_rfl_wait_interp_idle` nach jedem Poll `_due_refusal` auswerten.
  Bei einem anderen Grund als BUSY sofort scheitern. Erfolg nur mit
  `rest is None` und erfüllter bisheriger Start- oder Zeitbedingung.
- An beiden RFL-Wegen den Spindel-Rückgabewert mit `_cmd_rc_failed` prüfen
  und den Ablauf im Versuch bei Misserfolg per Ausnahme beenden.
- Bei FREE und `homed is None` die Wiederwahl verweigern.

Mit `-k "test_757_ and not test_757_pending"` bestanden 5 Tests und 5
Untertests. MT-I218 ergab nur `spindle(0)` und für MDI „Not done — a stop
came after it“. Bei MT-I219 blieb das Flag unbekannt, bei MT-I220 folgte
kein AUTO und bei MT-I221 ging keine Schreibung hinaus. Der Versuch
untersucht die Ursachen. Die Behandlung des offenen Spindelauftrags
bleibt ausgenommen. Der Produkt-Worktree blieb unverändert.

## Vergleich der beiden Stände für Q757-1 und Q757-2

Dieselbe Datei `test_ab757.py` lief in beiden Auszügen mit obigem
pytest-Aufruf ohne `-k`. Die gemeinsamen Methoden stammen aus
`TestRunFromLinesSpindle` am neuen Kopf. Die Fixture `_StartCoord` isoliert
u. a. den Werkzeugsetzer-Abgleich und die Startprüfung. Der Vergleich
gilt für den angebotenen Schreibweg bei sonst erlaubtem Start.

| Eingabe | 49dd6f0f | 6d56a2e7 |
| --- | --- | --- |
| AUTO schon gewählt, ERROR, bestätigte Koordinaten, Cycle Start | `auto`, ok | `auto`, ok |
| EXEC ab Spindel, kein Abschluss, direkt | `spindle, mode, auto`, ok | `spindle`, busy |
| Dasselbe in der Sequenz | `spindle, mode, auto`, ok | `spindle`, busy |

Die Ablehnung bei EXEC ist erwünscht. Der Vergleich zeigt, wo A einen
zusätzlichen Ausgang nach dem Spindelbefehl erzeugt. Er sagt nichts
darüber aus, ob ein echter Antrieb die Drehzahl erreicht hätte.

```python
import test_start_coord as start
from unittest.mock import patch
from time import sleep
from types import SimpleNamespace
gateway = start.gateway
t = SimpleNamespace(MANUAL=1, DONE=1, EXEC=2)
CONTROLLER_RESTS = True

class TestRunFromLinesSpindle(start._StartCoord):
    """R749 MT749-01: the spindle start is the first effect of a run from line
    in MANUAL — it cleared an error its switch to AUTO was to find."""

    def setUp(self):
        super().setUp()
        self.st = self.conn.stat
        cmd = self.ctl.conn.cmd
        self.sent = []
        for name in ("spindle", "auto", "mode"):
            real = getattr(cmd, name)
            setattr(cmd, name, lambda *a, _n=name, _r=real: (self.sent.append(_n), _r(*a))[1])
        self.after_mode = lambda m: None
        mode = cmd.mode
        cmd.mode = lambda m: (mode(m), self.after_mode(m))[0]

    def direct(self):
        msg = self.start("rfl", spindle_dir="forward", spindle_speed=1000)
        ask = self.send(msg)["ask"]
        self.sent.clear()
        return self.send({**msg, "consent": {"ask_id": ask["ask_id"], "kind": "unchecked"}})

    def sequence(self):
        async def go():
            await gateway._rfl_sequence(2, 0, False, "forward", 1000)
            return dict(gateway._rfl_status)
        saved = gateway._rfl_status
        self.addCleanup(setattr, gateway, "_rfl_status", saved)
        self.sent.clear()
        st = start._run(go())
        return {"ok": st["ok"], "error": st["error"]}

    def test_757_auto_boundary(self):
        self.confirm()
        self.st.task_mode, self.st.state = 2, 3
        self.sent.clear()
        result = self.send(self.start('start'))
        print('OBS AUTO error', result,self.sent,flush=True)
        self.assertIn("auto", self.sent)

    def test_757_pending(self):
        for method in (self.direct,self.sequence):
            with self.subTest(method.__name__):
                self.st.task_mode, self.st.state = t.MANUAL, t.DONE
                cmd = self.ctl.conn.cmd
                original = cmd.spindle
                calls = []
                def pending(*a):
                    calls.append(a)
                    original(*a)
                    self.st.state = t.EXEC
                wait = cmd.wait_complete
                def timeout(seconds):
                    if self.sent and self.sent[-1]=="spindle":
                        sleep(seconds)
                        return -1
                    return wait(seconds)
                with patch.object(cmd,"spindle",pending), patch.object(cmd,"wait_complete",timeout):
                    r = method()
                print("OBS pending",method.__name__,r,self.sent,calls,flush=True)
```

## MT-I222 · Hinweis nach Ablauf der Bestätigungsfrist

Im Verzeichnis `lcnc-webui` von `6d56a2e7` den Block mit Node ausführen.
Die Probe transpiliert nur den Methodenblock aus `ChoiceGroup.vue`.
Der Reply bleibt offen, die Statusoption ändert sich, danach ruft die
Probe den gespeicherten Timer auf. Es ist ein isolierter Funktionstest
ohne Browser. Für `true`, `false` und `null` war die Ausgabe jeweils
„Not confirmed — the error still stands“.

```js
const fs = require('fs'), ts = require('typescript'), vm = require('vm');
const src = fs.readFileSync('src/ChoiceGroup.vue','utf8');
const body = src.slice(src.indexOf('function clearPending('),src.indexOf('watch(() => [props.modelValue'));
for (const state of [true, false, null]) {
  const o = {value:1, label:'Manual', again:true};
  const box = {props:{activation:'manual',modelValue:1,options:[o],act:()=>'m'},
    pending:{value:null}, answered:false, repeated:false, pendingTimer:null, pendingReq:null,
    setTimeout:f=>{ box.fire=f; return 1 }, clearTimeout:()=>{}, PENDING_MS:2000,
    awaitReply:()=>new Promise(()=>{}), showBtnHint:(_,m)=>console.log(state,m)};
  vm.runInNewContext(ts.transpile(body,{target:ts.ScriptTarget.ES2022}), box);
  box.choose(o, {});
  o.again=state;
  box.settlePending();
  if (box.pending.value!==null) box.fire();
}
```
