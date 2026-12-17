# R712 · Gegenproben am gemeinsamen Kopf

17. Dezember 2026 · Produkt `d45fc0b2` · Bericht `f8be9a46`

## Befehle am Gateway

In einer Archivkopie des Kopfes die folgende Datei unter
`lcnc-gateway/test_r712.py` ablegen. Die Tests nutzen die vorhandene
Fake-Bindung. `_Wire` startet den ASGI-Testclient mit Reader, Worker,
Sperre und Schreibfaden. Nur die Erzeugung der Einstellungsansicht von
Verbindung A wartet auf ein Ereignis. B kann währenddessen antworten.
`test_end` hält zusätzlich den Worker mit dem vorhandenen Testbefehl
`zz_slow` an und stellt das Verbindungsende direkt an der ASGI-Grenze zu.
Die beiden letzten Fälle verwenden den Seriennummern-Rekorder aus den
Softlimit-Tests. Seine Liste zählt **Aufrufversuche**. Die Seriennummer
zählt die erfolgreichen Kanalschreibungen.

```sh
cd lcnc-gateway
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_r712.py
```

Sieben Fälle rot, die Kontrolle grün. Die Jog-Tupel nennen die Argumente
an der Bindung. Keine Messung der Bewegung einer Maschine.

| Fall | Beobachtung an d45fc0b2 | Erwartung |
|---|---|---|
| `test_change_abort` | A hat Start und Richtungswechsel derselben Lease 3 abgelegt. B bestätigt Abort. Start verworfen, Wechsel erfolgreich, Jog `(1, 0, 0, -5.0)` | Der Wechsel darf noch stoppen. Sein Startteil bleibt gesperrt. |
| `test_control` | Alleiniger Start bei gleichem Abort verworfen, keine Schreibung | So beibehalten |
| `test_stop` | B bestätigt den X-Handstopp. A startet danach den älteren Jog `(1, 0, 0, 5.0)` | `STOP_CAME_FIRST`, keine Schreibung |
| `test_expired` | Nach 700 ms Wartezeit, Heartbeats ohne Renewal, startet A mit 5.0 | Die 500 ms sind abgelaufen. |
| `test_off_abort` | B verwirft mit Abort auch As Disarm. Antwort auf Disarm `Superseded by abort from another client`, A weiter armed | Sofort entziehen, Stopp und Antwort erhalten |
| `test_end` | Nach gelesenem 1001 und freigegebenem Worker noch `ending=None`, armed und Jog mit 5.0 | Vor dem nächsten Warten entziehen, kein Start |
| `TestUnsent.test_abort` | Abort ohne neue Seriennummer meldet Erfolg. X weg. Handstopp meldet ebenfalls Erfolg. Nur Aufruf `abort`, Serial 40 | X behalten, Fehler sagen, Handstopp erreicht X |
| `TestUnsent.test_home` | Fehlgeschlagener Jog-Stopp, dennoch `home`. Die einzige Erhöhung auf 41 stammt vom Home. X weg | Home zurückhalten, X behalten |

`test_stop` und `test_change_abort` warten auf die Antwort an B, bevor
der Einstellungsauftrag von A enden darf. Die Reihenfolge hängt damit
nicht von einer geschätzten Wartezeit ab. Bei einer anderen Struktur
von `kept` den Beobachtungspunkt im Test entsprechend mitziehen.

### test_r712.py

```python
import threading, time
from unittest import mock
from test_stop_order import _Wire, gateway as g, LEASED, STOP, CHANGE

class TestR712(_Wire):
    def run_case(self, kind):
        with self.http() as http, self.page(http) as ws, http.websocket_connect("/ws") as other:
            c = self.client()
            other.send_json({"cmd": "hello", "session": "other"})
            self.until(other, lambda: any(x.session_id=="other" for x in g._clients.values()))
            release = threading.Event()
            real = g.connection_settings_view
            def slow(x):
                if x is c:
                    release.wait(5)
                return real(x)
            with mock.patch.object(g,"connection_settings_view",slow):
                try:
                    ws.send_json({"cmd":"get_settings"})
                    frame = CHANGE if kind=="change_abort" else LEASED
                    if kind=="change_abort":
                        ws.send_json({**LEASED, "req_id":"initial"})
                    ws.send_json({**frame, "req_id":"early"})
                    self.until(ws, lambda: len(c.kept)==(2 if kind=="change_abort" else 1))
                    at = time.monotonic()
                    if kind in {"control","stop","change_abort","off_abort"}:
                        if kind=="off_abort":
                            ws.send_json({"cmd":"arm","armed":False,"req_id":"dis"})
                            self.until(ws, lambda: len(c.kept)==2 or not c.armed)
                        other.send_json({**(STOP if kind=="stop" else {"cmd":"abort"}), "req_id":"off"})
                        self.assertTrue(self.answer(other,"off")[0]["ok"])
                    if kind=="expired":
                        self.pump(ws,0.68)
                        assert time.monotonic()-at>g._jog_leases.ttl
                    delay = time.monotonic()-at
                finally:
                    release.set()
                if kind=="change_abort":
                    initial, early = self.answer(ws,"initial","early")
                    self.assertFalse(initial["ok"])
                    print("CASE initial",initial, flush=True)
                else:
                    early = self.answer(ws,"early")[0]
                print("CASE",kind, round(delay,3), early, self.writes(), flush=True)
                if kind=="off_abort":
                    print("CASE off_abort armed",c.armed,"disarm reply",self.answer(ws,"dis"),flush=True)
                    self.assertFalse(c.armed)
                self.assertFalse(early["ok"])
    def test_stop(self):
        self.run_case("stop")
    def test_expired(self):
        self.run_case("expired")
    def test_control(self):
        self.run_case("control")

    def test_change_abort(self):
        self.run_case("change_abort")
    def test_off_abort(self):
        self.run_case("off_abort")
    def test_end(self):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            release, left = threading.Event(), threading.Event()
            real = g.connection_settings_view
            leave = g._screen_left
            def seen(client, code):
                leave(client,code)
                left.set()
            with mock.patch.object(g,"connection_settings_view",lambda x: release.wait(5) and real(x)), mock.patch.object(g,"_screen_left",seen):
                try:
                    self.slow(ws)
                    ws.send_json({**LEASED, "req_id":"waiting"})
                    self.until(ws,lambda: c.cmd_queue.qsize()==1)
                    ws.send_json({"cmd":"get_settings"})
                    ws.send({"type":"websocket.disconnect","code":1001})
                    self.assertTrue(left.wait(2))
                    self.let.set()
                    time.sleep(0.12)
                    print("CASE end",c.ending,c.armed,self.writes(),flush=True)
                    self.assertEqual((c.armed,self.writes()),(False,[]))
                finally:
                    self.let.set()
                    release.set()

from test_button_gates_e import _Stops, linuxcnc
from test_sl_gateway import _SerialCmd

class TestUnsent(_Stops):
    def setUp(self):
        super().setUp()
        self.cmd.__class__ = _SerialCmd
        self.cmd.serial, self.cmd.broken = 40, set()
        self.jogs(a0=(1, 0))

    def test_abort(self):
        self.cmd.broken.add("abort")
        reply = self.send({"cmd":"abort"})
        retained = sorted(g._active_jogs)
        retry = self.send(STOP)
        print("CASE abort silent",reply,retained,retry,self.cmd.names(),self.cmd.serial,flush=True)
        self.assertEqual((reply["ok"],retained,len(self.stops())),(False,[0],1))

    def test_home(self):
        self.cmd.broken.add("jog")
        reply = self.send({"cmd":"home_all"},controller={"homed":False,"motion_mode":linuxcnc.TRAJ_MODE_FREE}, homed=False)
        print("CASE home silent",reply,sorted(g._active_jogs),self.cmd.names(),self.cmd.serial,flush=True)
        self.assertEqual((reply["ok"],sorted(g._active_jogs),"home" in self.cmd.names()),(False,[0],False))
```

## Einzeltests des Kopfes

Gleiche Archivkopie und Python-Umgebung. Für die Skripte auch
`subroutines/` und `lcnc-webui/e2e/http-paths.spec.ts` mitnehmen.
Die Befehle starten im Wurzelverzeichnis der Kopie.

```sh
(cd lcnc-gateway && python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_stop_order.py test_button_gates_e.py test_last_screen.py::TestTheRule test_last_screen.py::TestTheReceipt::test_a_stop_waits_for_no_settings)
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short scripts/test_select/test_http_paths.py
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short scripts/test_native_stage.py -k 'last_screen or heartbeat_to_be_back or a_muted_client or a_screen_back_right or a_reload_within_the_term or a_trace_event_after_the_mark'
```

Gateway 79 bestanden und 226 Unterfälle bestanden, HTTP 42 bestanden,
Prüfprogramm 35 bestanden und 742 abgewählt. Kein Browserlauf,
kein Gate, kein natives LinuxCNC und kein Zugriff auf die Maschine.

## M9 · Zwei gleiche Randnummern

Ein zulässiger Ablauf mit absichtlich getrennten Kopierschritten.
Der Beobachter sieht neue Nummer und neuen Beginn, dann noch die alte
Rückkehr. Vor dem Lesen der letzten Nummer beendet der Schreiber seine
Änderung. Das Beispiel prüft den Plan, es gibt noch keinen Produktcode.

```python
import mmap, struct
s = struct.Struct('=4Q')
p = mmap.mmap(-1,s.size)
s.pack_into(p,0,7,11,12,7)
struct.pack_into('=2Q',p,0,8,21)
left = p[:24]
struct.pack_into('=2Q',p,16,22,8)
print(s.unpack(left+p[24:]))
```

Ausgabe `(8, 21, 12, 8)`. Die Randnummern stimmen überein. Keiner der
beiden vollständigen Datensätze hatte diese Werte.
