# R758 · Prüfbelege zu 3b-2 A und C · 22. Dezember 2026

Basis `49dd6f0f53d802d8b992fb13f9d6d0a78a22e2ee`, gemeinsamer Kopf
`ff58eaa0c0ac1494bc5962efdc5f2df1c382c1db`. Für die Nachprüfung von A
zusätzlich das Delta ab `6d56a2e7`. `git diff --check` ist sauber.
Die eigenen Backend-Läufe verwenden temporäre Git-Auszüge und die
Fake-Bindung. Die Tests mit lokalen Sockets und Threads liefen außerhalb
der Sandbox. Die Beobachtungen gelten für Nachrichten und Schreibaufrufe
des Gateways. Einen realen Spindelzustand habe ich damit nicht gemessen.

## Grüne Kontrollen

Im Auszug des Kopfes aus `lcnc-gateway` liefen 15 Dateien mit **898
bestandenen Tests und 822 bestandenen Untertests** in 83,88 s.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_rest_gateway.py test_controller_rest.py test_rfl_guard.py \
  test_admission_fields.py test_stop_order.py test_command_policy.py \
  test_coord_gateway.py test_status_runtime.py test_toolsetter_sync.py \
  test_command_lock.py test_rfl_spindle.py test_rfl_spindle_gateway.py \
  test_write_right.py test_ws_fanout.py test_link_ownership.py
```

Aus [R757](maschinentag.r757.codex-probes.md) denselben ersten Python-Block
als `test_codex757.py` und denselben Node-Block in `lcnc-webui` wiederholt.

```sh
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_codex757.py -k 'test_757_ and not test_757_pending' -s
```

- 5 Tests und 5 Untertests bestanden. Der Stopp allein ging hinaus.
  Fehlende Abschlussfelder und ein kurzes ERROR ließen das Flag unbekannt.
  Beim Spindel-ERROR folgte auf beiden Wegen kein AUTO. Bei FREE ohne
  Referenz wurde keine Umschaltung geschrieben.
- Die alte Timeout-Probe verlangte pauschal zwei Spindelaufrufe. Diese
  Erwartung wäre bei ungeklärtem Besitz falsch. Dafür lief die getrennte
  Prüfung mit und ohne beobachtete Richtung aus
  `test_rfl_spindle_gateway.py::TestTheStartsOwnAnswer` einschließlich
  `test_no_answer_in_time_starts_no_program`.
- Der Hinweis am Ende der Frist nannte bei `true` den fortbestehenden
  Fehler. Bei `false` und `null` erschien „Not confirmed yet“.

Ich habe außerdem die vier vorhandenen `report.json` unter
`~/claude-work/live-tier/a757-<Variante>-20261222T<Zeit>/` gelesen.
`rfl-spindle/083953`, `rest/084111`, `right/084229` und `sl/084622`
nennen jeweils den vollständigen Kopf, PASS und `restore.outcome=complete`.
Die drei Spindelfälle belegen Rückgabe bei Ablehnung, eine schon laufende
Spindel und reguläre Übergabe. Keiner stellt einen Stopp während
`mode(AUTO)` an. Kein eigenes Gate, Browser- oder VM-Lauf.

## Zehn zusätzliche Fälle zu C

Als `test_codex758.py` im temporären `lcnc-gateway` des Kopfes ausführen.
Die Assertions beschreiben die im Review empfohlenen Ergebnisse. Die
Fälle prüfen acht Abläufe einschließlich der reinen Buchtests, zusätzlich
die Wirkung auf einen fremden Auftrag und eine defensive Eingabeprüfung.

```sh
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_codex758.py -k test_758_ -s --tb=short
```

Alle zehn Assertions waren am unveränderten Kopf rot. Die Spindelwerte
`1` und `0` im Protokoll bezeichnen die Aufrufe EIN vorwärts und AUS.

| Fall | Tatsächliches Ergebnis |
| --- | --- |
| `direct`, `sequence` | Beide Male `[1, 'auto']`, erfolgreicher Start, der bereits wartende Stopp erhält „Program owns the spindle — use Pause or Abort“. |
| `at_record` | Derselbe Befund beim Anstellen erst während `_begin_run_basis`. Die Sperre ist belegt und der Stopp steht nachweislich in ihrer Reihe, bevor die Probe fortsetzt. |
| `error_old_off` | Erst `failed, seen off`, dann EIN. Keine Warnung mehr, kein offener Eintrag. Der Test modelliert ein altes AUS-Feld, er misst keine Häufigkeit. |
| `later_auto` | Eigene 43 ohne Programm, danach neue Übernahme 44 mit Programm. Der **alte** Eintrag endet als `program`. |
| `late_seen`, `late` | Nach 1,6 s ohne Zwischentick bei 1,5 s Frist sendet das Gateway `[1, 0]`. Auch nach fünf Sekunden auf der Testuhr übergibt `due()` noch einen Auftrag. |
| `slow_source` | Während der gezielt angehaltenen zusätzlichen Dateilesung wartet der Stopp noch nach 120 ms, null AUS. Erst nach Freigabe kommt AUS. Die Probe misst die Abhängigkeit von der Lesung, keine übliche Dateilatenz. |
| `other_waiter` | Der interne Auftrag sendet AUS und setzt nebenbei `passed_by` für eine fremde Verbindung. Deren `_begins` ergibt `False` trotz erfolgreich abgeschlossener Einstellungen. |
| `null` | `enabled=None, direction=0` ergibt `off=True`. Defensive Gegenprobe, kein Nachweis dieses Eingabetyps an der nativen Bindung. |

```python
import asyncio
import threading
from unittest.mock import patch
from types import SimpleNamespace

import test_rfl_spindle_gateway as w
import test_rfl_spindle as b
g, l, rs = w.gateway, w.linuxcnc, w.rfl_spindle
CONTROLLER_RESTS = True

class Edge(w._Spin):
    def test_758_direct(self):
        self.stop_in_mode("direct")

    def test_758_sequence(self):
        self.stop_in_mode("sequence")

    def stop_in_mode(self,way):
        here, free = threading.Event(), threading.Event()
        real, reply = self.cmd.mode, {}
        def switch(m):
            real(m)
            if m == l.MODE_AUTO:
                here.set()
                assert free.wait(3)
        async def other(task):
            async with asyncio.timeout(2):
                while not here.is_set():
                    await asyncio.sleep(.001)
                stop = asyncio.create_task(g.handle_command({"cmd":"spindle_stop"},True,self.key))
                while not g._get_cmd_lock().stop_waits():
                    await asyncio.sleep(.001)
                free.set()
                reply.update(await stop)
        with patch.object(self.cmd, "mode", switch):
            result = self.go(way, then=other)
        print('OBS mode',way,self.sent, result, reply,flush=True)
        self.assertNotIn("auto", self.sent)

    def test_758_other_waiter(self):
        page = w.ws_fanout.ClientState(ip="a",ws=None)
        self.refuse_auto()
        result = []
        async def waiter(task):
            saved = asyncio.get_running_loop().create_future()
            page.settings_work[g._arrivals.next()] = saved
            tok = g._write_right.set(g._receipt_right(page))
            try:
                earlier = asyncio.create_task(g._begins(page, {"cmd":"mdi","text":"G0 X1"}))
                await asyncio.sleep(0)
                assert page in g._settling.values()
                await task
                await self.polls(.1)
                saved.set_result(None)
                result.append(await earlier)
            finally:
                g._write_right.reset(tok)
        self.go("direct",then=waiter)
        print("OBS unrelated", self.sent, page.passed_by, result)
        self.assertEqual(result, [True])

    def test_758_late_seen(self):
        self.obeys = False
        self.refuse_auto()
        async def late(task):
            await task
            await asyncio.sleep(self.GRACE+.1)
            self.st.spindle = w.RUNS
        self.GRACE = 1.5
        with patch.object(rs,"GRACE_S",1.5):
            r = self.go("direct",then=late,after=.2)
        print("OBS late",self.sent,r, self.book.shown())
        self.assertEqual(self.offs(),0)

    def test_758_at_record(self):
        real, reply = g._begin_run_basis, {}
        reached, go = asyncio.Event(), asyncio.Event()
        async def record(*a,**k):
            reached.set()
            await asyncio.wait_for(go.wait(),2)
            return await real(*a,**k)
        async def other(task):
            async with asyncio.timeout(2):
                await reached.wait()
                stop = asyncio.create_task(g.handle_command({"cmd":"spindle_stop"},True,self.key))
                while not g._get_cmd_lock().stop_waits():
                    await asyncio.sleep(.001)
                go.set()
                reply.update(await stop)
        with patch.object(g,"_begin_run_basis",record):
            result = self.go("direct",then=other)
        print("OBS record",self.sent,result,reply)
        self.assertNotIn("auto",self.sent)

    def test_758_slow_source(self):
        here, free = threading.Event(), threading.Event()
        real = g._start_before_spindle
        reply = {}
        async def prep(ctx):
            read = g.program_source
            def slow(path):
                here.set()
                assert free.wait(3)
                return read(path)
            with patch.object(g,"program_source",slow):
                return await real(ctx)
        async def other(task):
            async with asyncio.timeout(2):
                while not here.is_set():
                    await asyncio.sleep(.001)
                stop = asyncio.create_task(g.handle_command({"cmd":"spindle_stop"},True,self.key))
                try:
                    await asyncio.sleep(.12)
                    reply["line"] = g._get_cmd_lock().stop_waits()
                    reply["wrote"] = self.offs()
                finally:
                    free.set()
                reply.update(await stop)
        with patch.object(g,"_start_before_spindle",prep):
            result = self.go("direct",then=other)
        print('OBS file',reply,self.sent,result,flush=True)
        self.assertEqual(reply["wrote"],1)

class Records(b._Book):
    def test_758_later_auto(self):
        old = self.start()
        self.see(True)
        self.book.takeover(b.LINK)
        self.book.auto_begin(old)
        self.book.auto_sent(old,43)
        self.see(True,echo=43,runs=False)
        self.now += rs.GRACE_S
        self.assertIsNotNone(self.book.shown())
        self.book.takeover(b.LINK)
        ended = self.see(True, echo=44,runs=True)
        print("OBS later",ended,old.ended,self.book.shown())
        self.assertIsNone(old.ended)

    def test_758_error_old_off(self):
        rec = self.start()
        self.book.failed(rec)
        self.book.leave(rec, "error")
        self.now += rs.GRACE_S
        first = self.see(False)
        self.see(True)
        print("OBS stale",first,self.book.shown(),self.book.due())
        self.assertIsNone(rec.ended)

    def test_758_null(self):
        st=SimpleNamespace(spindle=({"enabled":None,"direction":0},))
        img=rs.image_of(st,b.LINK,0,2,1)
        print("OBS null",img.off)
        self.assertFalse(img.off)

    def test_758_late(self):
        rec = self.start()
        self.book.leave(rec,"refused")
        self.now += 5
        self.see(True)
        jobs, declined = self.book.due()
        print("OBS late pure",len(jobs),rec.job)
        self.assertFalse(jobs)
```

### Kontrolle der Ursachen

Nur im temporären Auszug habe ich die folgenden Änderungen versuchsweise
kombiniert. Damit bestanden die zehn Fälle in 2,95 s.

- Die letzte AUTO-Zulassung bei einem wartenden Stopp verweigern.
  Dann erhielten beide Startwege und die Probe am Run-Record `[1, 0]`,
  der Stopp war erfolgreich.
- Die zusätzliche Dateilesung für Stopps öffnen und den überholten
  Start nach der Lesung beenden. Im Versuch diente der geänderte
  Überholungszähler als Zeuge. AUS war vor Freigabe der Lesung geschrieben.
- Im internen Auftrag nur die Stoppreihenfolge der Sperre benutzen.
  Der fremde Auftrag blieb zugelassen.
- Das Ende allein aufgrund von ERROR und Frist aussetzen. Bei der
  AUTO-Übergabe im Versuch die eigene Nummer exakt verlangen. Die
  verspätete automatische Übergabe bei Ablauf der Frist verweigern.
  Ein explizites `None` beim Spindelfeld als ungelesen behandeln.

Das sind Kontrollen der Ursachen. Die vorhandenen Tests, die das bisherige
ERROR-Ende ausdrücklich verlangen, müssten mit der Entscheidung geändert
werden. Keine dieser Änderungen wurde in einen Produkt-Worktree übernommen.

### Quellen zur Aussagekraft des ERROR

Im lokalen LinuxCNC-Auszug `~/claude-work/lcnc-src-2.9.10` unterscheidet
`libnml/emcmodule.cc:212–229` das Ergebnis zum Echo. Der Task bildet
das ERROR aber aus mehreren Quellen (`emctaskmain.cc:3540–3551`).
`emcMotionUpdate` kann vor dem Kopieren des Spindelfeldes abbrechen
(`taskintf.cc:1998–2044`). Der Aufruf im Task bei
`emctaskmain.cc:3408–3412` prüft diesen Rückgabewert nicht.
`taskintf.cc:1924–1934` übergibt EIN an `usrmotWriteEmcmotCommand`.
Ergänzend zeigt der vorhandene Auszug **2.9.4** unter
`~/claude-work/softlimit/upstream-2.9.4/usrmotintf.cc:74–117` die Kopie
des Auftrags vor der Bestätigungsfrist und einen möglichen Timeout danach.
Die 1,5 s im Gateway liefern keinen Zeugen für eine neue Motion-Kopie.

## Q758-3 · Der bekannte Fall an der bereits belegten Befehlssperre

Dieselbe Datei `test_order758.py` im temporären `lcnc-gateway` beider
Stände mit obigem Python und `-q test_order758.py -s` ausführen.
Die erste Zeile steht schon an der Befehlssperre. Der zweite Auftrag
ist nachweislich von A empfangen, bevor B den Stopp sendet.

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
```

An **beiden** Köpfen wurden der Stopp und das ältere M3 positiv quittiert.
Beide Protokolle zeigten dieselbe Reihenfolge.

```text
mdi('#3116=0.000000')
wait_complete(0.05)
mdi('G0 X1')
spindle(0)
mdi('M3 S100')
```

Der Fall ist vom jetzt grünen R757-Fall zu unterscheiden. Dort befand
sich der erste Auftrag in der neu eingeführten Wartezeit vor der Sperre.
