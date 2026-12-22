# R766 · Gegenproben zu D v14 und zur Reihenfolge · 22. Dezember 2026

Basis `587018e8`, temporärer Auszug, Fake-Bindung. Es gibt noch keinen Bau von v14 oder der neuen Reihenfolge. Die ersten beiden Versuche modellieren jeweils eine benannte Annahme. Der dritte fährt die heutigen Warteschlangen. Keine Maschine, keine LAN-Sim.

Die fünf Python-Blöcke als Dateien unter den genannten Namen im temporären `lcnc-gateway/` ablegen. Im Backend-venv aus diesem Verzeichnis ausführen.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_order766.py
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_rfl766.py test_gap766.py
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_rfl_green766.py test_gap_green766.py
```

Ergebnisse in dieser Reihenfolge **3 rot, 3 rot, 3 grün**. Rot ist hier die verletzte Soll-Aussage.

## 1 · Das fehlende Feld

`_Machine` beginnt bei G54 mit XYZ null und einem alten Stempel A30. Der Versuch stellt den Zustand nach dem gemeinsamen Clear auf dieselben XYZ mit ausgefallener Schlusszeile her. Merker 1 steht schon. Die Auswahl der gespeicherten Schlüssel und das Einlesen der Lücke als 0 sind modelliert nach `~/claude-work/lcnc-src-2.9.10/rs274ngc_pre-v2.9.10.cc:1945–1989,1855–1890`. Das Fixture schreibt sonst jeden vorhandenen Schlüssel. Der Gateway ergänzt die fehlende Zeile mit seiner echten Startfunktion. Danach schreibt die Fake-Synch alle jetzt vorhandenen Parameter unter neuem Inode. Ein kalter Leser und der echte → Zero-Pfad sehen den so entstandenen Stand.

```text
GAP {'kins': 0.0, 'a': 30.0, 'x': 0.0, 'y': 0.0, 'z': 0.0}
({'ok': True, 'lines': ['O<go_to_zero> CALL [30.0000]']}, ['O<go_to_zero> CALL [30.0000]'])
```

Kontrolle mit vorhandener #5232 ergibt kins −1, Ablehnung, keine MDI. Der alte Text nennt noch Plane. Das Modell prüft den Informationsverlust bei Beibehaltung der bisherigen Nullergänzung. Es prüft weder den nativen G10 noch das Verhalten eines künftigen geänderten Installers.

### `test_gap766.py`

```python
import test_wcs_records_gateway as h
import gateway as g
CONTROLLER_RESTS = True

class Gap(h._Machine):
    def test_gap(self):
        k = h.P1["kins"]
        self.params[k] = -1.0   # G10 at equal XYZ, stamp omitted
        disk = {n:v for n,v in self.params.items() if n != k}
        self.params = disk.copy()
        self._save()
        self.params[k] = 0.0    # missing slot after a controller restart
        self.gateway_starts()   # gateway adds the missing row
        self._synch()
        self.gateway_starts()
        print("GAP",g._prov_cache.get(1), self.zero(), flush=True)
        self.assertUnknown()
```

### `test_gap_green766.py`

```python
import test_wcs_records_gateway as h
import gateway as g
CONTROLLER_RESTS = True

class Gap(h._Machine):
    def test_gap(self):
        k = h.P1["kins"]
        self.params[k] = -1.0   # G10 at equal XYZ, stamp omitted
        disk = {n:v for n,v in self.params.items()}
        self.params = disk.copy()
        self._save()
        assert self.params[k] == -1.0
        self.gateway_starts()   # gateway adds the missing row
        self._synch()
        self.gateway_starts()
        print("GAP",g._prov_cache.get(1), self.zero(), flush=True)
        self.assertFalse(self.zero()[0]["ok"])
```

## 2 · Pause vor Start ab Zeile

Annahme für beide Wege von `_Spin` aus `test_rfl_spindle_gateway.py` ist ein älterer Start mit bereits wirksamer Pausenmarke. Das Fixture benutzt direkte Aufrufe und ersetzt Teile der Startprüfung. Die zusätzliche letzte Frage in `judge` simuliert nur die Zuordnung aus Plan v1, Bau 3. Der normale Ablehnungsgrund behält Vorrang. Es gibt hier keine neu eingefädelte Pause. Der Aufruf, der die Marke gesetzt hätte, ist schon vorbei.

| Weg | Vom Modell erreicht, ohne require_armed | An die Fake-Bindung | Antwort |
|---|---|---|---|
| direkt | spindle(1,1000), mode(2), auto(0,2) | [1, 0] | abgelehnt |
| Folge | spindle(1,1000), mode(2), auto(0,2) | [1, 0] | abgelehnt |
| beide, im RFL-Kontext auch spindle geprüft | spindle(1,1000) | [] | abgelehnt |

Die 0 ist der spätere Ausschaltauftrag aus C. Das Kriterium lautet **kein Start**. Die Kontrollvariante ist auf dieses Fixture begrenzt. Sie schlägt keine Sperre für jeden manuellen Spindelauftrag nach einer Pause vor.

### `test_rfl766.py`

```python
from unittest.mock import patch
import gateway as g
from test_rfl_spindle_gateway import _Spin
CONTROLLER_RESTS = True

class Plan(_Spin):
    def test_direct(self):
        self.model("direct")

    def test_sequence(self):
        self.model("sequence")

    def model(self,way):
        original = g._write_refusal
        seen = []
        def judge(call=(), job=None):
            result = original(call, job)
            right = g._write_right.get()
            if result or not call or isinstance(right,g._arming.FollowUp):
                return result
            seen.append(call)
            if g._start_kind(call[0],call[1:]) in ("mdi","auto"):
                return "A stop came first — press again"
            return None
        with patch.object(g,"_write_refusal",judge):
            r = self.go(way)
        print("RFL",way,seen,self.sent,r,flush=True)
        self.assertNotIn(g.linuxcnc.SPINDLE_FORWARD,self.sent)
```

### `test_rfl_green766.py`

```python
from unittest.mock import patch
import gateway as g
from test_rfl_spindle_gateway import _Spin
CONTROLLER_RESTS = True

class Plan(_Spin):
    def test_direct(self):
        self.model("direct")

    def test_sequence(self):
        self.model("sequence")

    def model(self,way):
        original = g._write_refusal
        seen = []
        def judge(call=(), job=None):
            result = original(call, job)
            right = g._write_right.get()
            if result or not call or isinstance(right,g._arming.FollowUp):
                return result
            seen.append(call)
            if call[0]=="spindle" or g._start_kind(call[0],call[1:]) in ("mdi","auto"):
                return "A stop came first — press again"
            return None
        with patch.object(g,"_write_refusal",judge):
            r = self.go(way)
        print("RFL",way,seen,self.sent,r,flush=True)
        self.assertFalse(r["ok"])
        self.assertEqual(self.sent, [])
```

## 3 · Zwei Seiten und eine belegte Sperre

`_Wire` bedient zwei echte Test-WebSockets. Der erste Fall stammt aus der R758-Gegenprobe. Die Sperre ist zunächst gehalten. Vor B ist A1 an der Sperre und A2 nachweislich in der Seitenschlange. Vor Freigabe steht B an zweiter Stelle an der Sperre. Im zweiten und dritten Fall bildet `follow` nach dem echten Schreibaufruf den neuen Controllerzustand im Fake ab und lässt den Statuspoller aufholen. So wird ein zulässiger Ablauf gezielt hergestellt. Über die Häufigkeit im Browser oder die native Laufzeit sagt der Versuch nichts.

```text
Spindel    G0 X1 → spindle(0) → M3 S100            Stopp und M3 ok
Pause      auto(2) → auto(1) → auto(2)           alle drei ok
Maschine   state(4) → state(3) → state(4)        alle drei ok
```

Die erste Spur enthält davor noch die Freigabe des Skip-Flags und wait_complete. Alle drei Tests verlangen, dass A2 unterbleibt bzw. abgelehnt wird.

### `test_order766.py`

```python
from test_write_right import _Wire
from link_fixture import current
import gateway as g
CONTROLLER_RESTS = True

class Order(_Wire):
    def test_758_line(self):
        with self.http() as http, self.page(http) as a, http.websocket_connect("/ws") as b:
            page = next(iter(g._clients.values()))
            st = current().stat
            st.task_mode = g.linuxcnc.MODE_MDI
            self.cmd.calls.clear()
            lock = g._get_cmd_lock()
            http.portal.call(lock.acquire)
            try:
                a.send_json({"cmd":"mdi","text":"G0 X1","req_id":"x"})
                self.until(a,lambda:len(lock._line)==1)
                a.send_json({"cmd":"mdi","text":"M3 S100","req_id":"m"})
                self.until(a,lambda:page.cmd_queue.qsize()==1)
                b.send_json({"cmd":"spindle_stop","req_id":"s"})
                self.until(a,lambda:len(lock._line)==2)
            finally:
                http.portal.call(lock.release)
            stop = self.answer(b,"s")[0]
            start = self.answer(a,"m")[0]
            print("OBS line",stop.get("ok"),start.get("ok"),self.cmd.calls)
            self.assertTrue(stop["ok"])
            self.assertNotIn("M3 S100",[a[0] for n,a,k in self.cmd.calls if n=="mdi"])

    def test_pause(self):
        self.triple("cycle_resume", "cycle_pause")

    def test_power(self):
        self.triple("machine_on", "machine_off")

    def triple(self, start, stop):
        import asyncio
        from unittest.mock import patch
        lc = g.linuxcnc
        with self.http() as http, self.page(http) as a, http.websocket_connect("/ws") as b:
            page = self.client()
            b.send_json({"cmd":"hello","session":"second","resume_armed":False})
            b.send_json({"cmd":"arm","armed":True,"req_id":"ba"})
            self.assertTrue(self.answer(b,"ba")[0]["armed"])
            st = current().stat
            pause = stop == "cycle_pause"
            if pause:
                st.task_mode = lc.MODE_AUTO
                st.interp_state, st.paused = lc.INTERP_PAUSED, True
            else:
                st.enabled, st.task_state = False, lc.STATE_OFF
            def adopted():
                if pause:
                    pol = g._live_policy_state(True)
                    return pol.is_paused if st.paused else pol.is_running
                return g._shared_status.enabled == st.enabled
            self.until(a,adopted)
            self.cmd.calls.clear()
            original = g._cmd_blocking
            async def follow(conn, op, *args, **kw):
                ret = await original(conn, op, *args, **kw)
                if pause and op.name == "auto":
                    st.paused = op.args[0] == lc.AUTO_PAUSE
                    st.interp_state = lc.INTERP_PAUSED if st.paused else lc.INTERP_READING
                elif not pause and op.name == "state":
                    st.task_state = op.args[0]
                    st.enabled = st.task_state == lc.STATE_ON
                else:
                    return ret
                async with asyncio.timeout(1):
                    while not adopted():
                        await asyncio.sleep(0.002)
                return ret
            lock = g._get_cmd_lock()
            with patch.object(g, "_cmd_blocking", follow):
                http.portal.call(lock.acquire)
                try:
                    a.send_json({"cmd":start,"req_id":"x"})
                    self.until(a,lambda:len(lock._line)==1)
                    a.send_json({"cmd":start,"req_id":"m"})
                    self.until(a,lambda:page.cmd_queue.qsize()==1)
                    b.send_json({"cmd":stop,"req_id":"s"})
                    self.until(a,lambda:len(lock._line)==2)
                finally:
                    http.portal.call(lock.release)
                stopped = self.answer(b,"s")[0]
                first, last = self.answer(a,"x","m")
                print("PROBE",start,first,stopped,last,self.cmd.calls,flush=True)
                self.assertTrue(first["ok"] and stopped["ok"])
                self.assertFalse(last["ok"])
```

