# R761 · Prüfbelege zu 3b-2 A und C · 22. Dezember 2026

Kopf `76c70938e531beca19e3aa19b34a99ac2191b98c`, Delta ab `72663b60`,
Basis `49dd6f0f`. `git diff --check` über das Gesamtpaket ist sauber.
Meine Läufe verwenden einen temporären Git-Auszug und die Fake-Bindung.
Die Socket- und Threadtests liefen außerhalb der Sandbox. Sie belegen
die Aufrufe und deren Reihenfolge. Sie erlauben keine Aussage zu
mechanischer Bewegung, Häufigkeit oder Laufzeit auf der Maschine.

## Wiederholungen am unveränderten Kopf

Die 15 Dateien und die 16 Proben aus [R760](maschinentag.r760.codex-probes.md)
liefen mit den dort genannten Befehlen. Alle 16 Proben aus R758 und R759
bestanden. Im ersten Durchgang der 15 Dateien scheiterte ein Untertest
in `test_write_right.py:2376` (`TestAJogWhoseWriteMayHaveGoneOut`,
`jog_incr`, `raises=True`). Die vorgelagerte Prüfung der Schreibfolge
war durchlaufen. Die folgende gemeinsame Assertion betrifft die Anzahl
von `jog.write_failed` und `_active_jogs`. Im Einzeltest waren alle
sechs Untertests grün. Bei der vollständigen Wiederholung bestanden
**907 Tests und 852 Untertests** in 90,38 s. Die Ursache des ersten
Fehlschlags bleibt ungeklärt.

Für die sechs Bildwechsel und die positive Kontrolle aus R760 den
Python-Block dort als `test_codex760.py` verwenden. Zwei Anpassungen
an die neue Schnittstelle genügen.

```diff
-    link = g.Link(st, None, None, None, None, 7)
+    class Watch(Shared):
+        def poll(self):
+            vars(self).update(vars(st))
+    link = g.Link(st, None, Watch(), None, None, None, 7)
@@
-            g._status_runtime.on_poll(st, monotonic())
+            g._status_runtime.on_poll(st)
```

Der Watch-Poll übernimmt das gerade aktuelle Dictionary und die beiden
Ereignisse der Threads. Ein anschließender Poll des Hauptthreads ersetzt
nur den Verweis von `st`. Mit `R760_VIEW=shared` (ohne die damalige
Kontrolländerung) blieben getrennt und verschränkt alle sechs Einträge
offen. Das gilt an beiden Haltepunkten für Freigabe/Echo 0/42, 0/43
und 1/43. Bei echter gemeinsamer Flanke kam weiterhin `power off`.

Das vorliegende Offline-Gate `~/gate-tmp/bk-c761a/report.json` nennt
den vollständigen Kopf und `status=pass`. Die beiden vorhandenen
`report.json` unter `~/claude-work/live-tier/` nennen diesen Kopf,
PASS und vollständige Rückgabe für `a757-rfl-spindle-20261222T102825`
(7 Zeilen) und `a757-rest-20261222T102953` (8 Zeilen).
Kein eigener VM-, Browser- oder Gate-Lauf.

## MT-I231 · Abbruch am letzten Bildschirm

Die erste Probe verwendet den WebSocket-Endpunkt, den Worker, den
Statuspoller, den Schreibfaden und die Stoppspur des Gateways.
`handle_command` kürzt den Einstieg bis zum letzten Schritt
`_rfl_start_run` ab. Der Fake meldet die eigene Richtung erst nach dem
Abbruch. Die zweite Probe nimmt den direkten Handler der vorhandenen
RFL-Fixture, stellt die Schließschritte von Hand nach und meldet die
Richtung bereits beim Schreiben.

Jeweils aus `lcnc-gateway` ausführen. Die Frist beträgt 1,5 s. Die
Kontrolle `extra=True` fragt nach 100 ms einmal zusätzlich den
Beobachtungskanal ab und ruft die reguläre Übergabe auf.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_wire761.py -s
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_lastpage761.py -s
```

| Aufruf | Vor Rückkehr | Nach Rückkehr |
| --- | --- | --- |
| WebSocket, unverändert | `[1] wanted False` | `[1] declined True`, „the spindle was seen running too late“ |
| WebSocket, Kontrolle | `[1, 0] done True` | `[1, 0] done True` |
| Handler, unverändert | `[1] wanted` | `[1] declined`, dieselbe Ablehnung |
| Handler, Kontrolle | `[1, 0] done` | `[1, 0] done` |

Die Zahlen stehen für EIN und AUS. Das Boolean bezeichnet die
beobachtete eigene Richtung. Die WebSocket-Probe stellt tatsächlich
eine zweite Verbindung her. Im Handlerfall steht ein einzelner
Statusdurchlauf für die Rückkehr. Die WebSocket-Fixture protokolliert
AUS, die gemeldete Richtung bleibt dort absichtlich unverändert. Das
Banner bleibt in diesem Fall auch nach der Schreibung sichtbar.

### test_wire761.py

```python
import time, threading, asyncio
from unittest.mock import patch
import test_write_right as wire
import link_fixture
g = wire.gateway
CONTROLLER_RESTS = True

class WireLast(wire._Wire):
    def scenario(self, extra):
        waiting, released = threading.Event(), threading.Event()
        book, lk = g.SpindleBook(), g.link()
        st = link_fixture.current().stat
        st.task_mode = g.linuxcnc.MODE_MANUAL
        st.spindle = (dict(enabled=False,direction=0,speed=0.),)
        def wait(*a):
            waiting.set()
            assert released.wait(3)
            return -1
        self.cmd.wait_complete = wait
        async def start(msg, armed, key):
            assert armed
            async with g._get_cmd_lock():
                await g._rfl_start_run(2, "forward", 1000, lambda: None, None, in_its_worker=True)
            return {"ok":True}
        def writes():
            return [args[0] for name,args,_ in self.cmd.calls if name=="spindle"]
        async def pulse():
            await asyncio.to_thread(g._status_runtime.on_poll,lk.status)
            g._rfl_spindle_tick()
        with patch.object(g,"_rfl_spindles",book),patch.object(g,"handle_command",start),self.http() as http:
            with self.page(http) as ws:
                ws.send_json({"cmd":"auto_run","line":2,"spindle_dir":"forward","spindle_speed":1000})
                assert waiting.wait(2), self.cmd.calls
            for _ in range(200):
                if self.tags("ws.command_cancelled_on_disconnect"): break
                time.sleep(.005)
            assert self.tags("ws.command_cancelled_on_disconnect") and not g._clients
            assert writes()==[1]
            released.set()
            for _ in range(200):
                if book.stopping(): break
                time.sleep(.005)
            assert book.stopping()
            rec, = book._s.records
            assert rec.stood and rec.state == 'sent' and rec.serial==self.cmd.serial
            st.echo_serial_number = rec.serial
            st.spindle = (dict(enabled=True,direction=1,speed=1000.),)
            time.sleep(.1)
            if extra: http.portal.call(pulse)
            time.sleep(1.5)
            assert not g._clients and g.link() is lk and not g._status_poller_task.done()
            assert 1.5 < time.monotonic() - rec.left_at < 2.5
            print("OBS before return",extra,writes(),rec.job,rec.seen,rec.job_why,flush=True)
            with self.page(http) as again:
                self.until(again, lambda: rec.job in ("done","declined"))
                print("OBS on reconnect",extra,writes(),rec.job,rec.seen,rec.job_why,book.shown(),flush=True)
            assert "auto" not in self.cmd.names()
            assert writes()==[1,0]

    def test_last(self):
        self.scenario(False)

    def test_control(self):
        self.scenario(True)
```

### test_lastpage761.py

```python
import asyncio
import threading
from unittest.mock import patch
import test_rfl_spindle_gateway as w

g = w.gateway
CONTROLLER_RESTS = True

class LastPage(w._Spin):
    GRACE = 1.5
    def scenario(self, way, extra):
        begin = self.prepare(way)
        self.sent.clear()
        g._shared_status = w._payload(task_mode=w.linuxcnc.MODE_MANUAL)
        reached, resume = threading.Event(), threading.Event()
        real_wait = self.cmd.wait_complete
        def waiting(*args):
            if self.sent == [w.FWD] and not reached.is_set():
                reached.set()
                assert resume.wait(3)
                return -1
            return real_wait(*args)
        self.cmd.wait_complete = waiting
        async def exercise():
            task = asyncio.create_task(begin())
            assert await asyncio.to_thread(reached.wait, 3)
            assert self.sent == [w.FWD] and self.st.spindle == w.RUNS
            assert set(g._clients) == {913}
            g._connection_ends(self.writer, "disconnect")
            g._clients.pop(913)
            task.cancel()
            resume.set()
            await asyncio.gather(task, return_exceptions=True)
            rec, = self.book._s.records
            print("after cancel",way,self.sent,rec.state,rec.seen,rec.job, self.st.echo_serial_number,rec.serial)
            assert rec.job == "wanted" and rec.seen is False
            poller = asyncio.create_task(g._status_poller())
            try:
                await asyncio.sleep(.1)
                if extra:
                    await asyncio.to_thread(g._status_runtime.on_poll,self.link.status)
                    g._rfl_spindle_tick()
                await asyncio.sleep(self.GRACE)
                assert not g._clients and g.link() is self.link
                print("without client",way,extra,self.sent,rec.job,self.st.spindle)
                self.poll()  # a first status cycle on return
                await asyncio.sleep(.05)
                print("after return",way,extra,self.sent,rec.job,rec.job_why,self.book.shown())
                self.assertEqual(self.sent,[w.FWD,w.OFF])
            finally:
                poller.cancel()
                await asyncio.gather(poller,return_exceptions=True)
        w.start._run(w.with_poller(self.ctl, exercise()))

    def test_no_client(self):
        self.scenario("direct",False)
    def test_watch(self):
        self.scenario("direct",True)
```

## Ursachenkontrolle im temporären Auszug

Nur für den Kontrolllauf im Auszug wurde im selben Statuspoller bei
ausstehendem Auftrag während des Leerlaufs gelesen. Die normale Frist,
die Schreibprüfung und die Stoppspur bleiben bestehen. Der Block dient
der Fehlereingrenzung. Für eine Produktänderung auch Lesefehler,
Linkwechsel und die Begrenzung auf die noch wartenden Aufträge prüfen.

```python
from pathlib import Path
p=Path("gateway.py")
s=p.read_text()
key="            if not _clients:\n"
assert s.count(key)==1
s=s.replace(key,key+"                await _watch_without_page()\n")
key="async def _status_poller():"
assert s.count(key)==1
s=s.replace(key,"""async def _watch_without_page():
    if not _rfl_spindles.stopping():
        return
    owner = current_link()
    if owner is not None:
        await asyncio.get_running_loop().run_in_executor(None, _rfl_spindle_seen, owner.status)
    _rfl_spindle_tick()


"""+key)
p.write_text(s)
```

Ein erster, direkt in den Leerlaufzweig eingefügter Aufruf ließ beide
neuen Fälle bestehen, verletzte aber die Textprüfung in
`test_rfl_spindle_gateway.py:671`. Diese sucht im gesamten Poller
nach dem ersten `_rfl_spindle_tick()` und verlangt davor `_note_poll`.
Mit dem getrennten Helfer oben bleibt die übliche Reihenfolge für
Clients unverändert. Keine Änderung an den bestehenden Tests.

```sh
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_wire761.py test_lastpage761.py test_rfl_spindle_gateway.py test_rfl_spindle.py \
  test_codex760.py test_codex759.py test_codex758.py
```

**90 Tests und 109 Untertests bestanden** in 35,69 s. Der geprüfte
Produkt-Worktree blieb unverändert.
