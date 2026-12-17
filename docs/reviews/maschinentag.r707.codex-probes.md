# R707 · Empfangsreihenfolge bei zwei Client-FIFOs

17. Dezember 2026 · Basis `ce04df38` · R705 `437edd2b` · geprüft `2f741f10`

Lokale Archivkopien, Python 3.13.5 und pytest 9.0.3. Die Standardeinrichtung
der Tests verwendet die Fake-Bindung. Zwei WebSockets am TestClient benutzen
die echten Leser, Warteschlangen, Handler und den aufzeichnenden Befehlskanal.
Ein lokaler Halter steuert die Dauer und das Verleihen der Sperre.
Für den verzögerten Stopp hält der Testbefehl `zz_slow` den Worker
seines Clients ohne Sperre auf.
Die Reihenfolge ergibt sich aus den belegten Warteplätzen. Die kurzen
Pausen geben den anderen Tasks Rechenzeit.

## Ergebnisse

X und Y stehen für die beobachteten `JOG_CONTINUOUS`-Aufrufe in Teleop
mit +5. Beides sind Ziele desselben `jog_stop_multi`. X kommt vor,
Y nach dem Empfang dieses Stopps. Bei „mit Lease“ trägt X die Lease 7.
Y ist ein eigener Auftrag.

| Test in `test_r707.py` | `437edd2b` | `2f741f10` |
|---|---|---|
| Erst beide an der Sperre, dann verleihen | X, Y | nur Y |
| Dasselbe mit Lease | X, Y | nur Y |
| Stopp selbst in der FIFO, Y vor dessen Sperrenantritt empfangen | X, Y | nur Y |
| Durchgehend geschlossen | X, Y | X, Y |
| Durchgehend geschlossen mit Lease | X, Y | X, Y |

Bei den drei Änderungen antwortet der neue Stand auf X mit
„A stop came first — release, then start again“. In allen Fällen
antworten der Stopp und Y mit Erfolg. Die beiden geschlossenen Fälle
halten das bekannte Verhalten als Vergleich fest. Ihr Bestehen belegt
die Reproduktion, keine Behebung.

Die zusätzliche Probe `test_r707_base.py` protokolliert die Rückkehr aus
`_handle_command_impl` unter der Sperre. Sie benutzt einen einzelnen
`jog_stop` und eine geleaste X-Achse. Der Mitschnitt ist auf **allen drei
Ständen** gleich. Die dritte Spalte zählt die Jog-Aufrufe bis zur Rückkehr.

```text
read   True  0
stop   True  0
start  True  1
[(1, 0, 0, 5.0)]
```

Damit ist die Reihenfolge auch unabhängig von der Zustellung der beiden
Antworten belegt. Für die Korrektur in 3b muss X hier ausbleiben.
Bei der Mehrfachprobe soll Y weiterhin hinausgehen.

## Wiederholung und Nachbarfälle

Die beiden untenstehenden Dateien in einer temporären Kopie ins Verzeichnis
`lcnc-gateway` legen und dort einzeln aufrufen. Nur die zweite Datei
verwendet auch die Testhilfen, die schon an `ce04df38` vorhanden sind.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short --show-capture=no -s -q test_r707.py
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short --show-capture=no -s -q test_r707_base.py
```

Die erste Datei ergab an R705 dreimal rot und zweimal grün, am neuen
Kopf fünfmal grün. Die zweite ergab je einmal grün.

Separater Sammellauf am neuen Kopf mit den Proben aus den Belegen R701–R706
und den folgenden Tests. Bei R701 entfällt die Ausgabe von
`last_requested_gen`. Bei R705 wartet `change` auf die sofortige
Wechselantwort. Bei R706 erwartet `test_706_targeted` die Ablehnung
und `test_706_off` lässt den Aufruf der entfallenen Funktion
`_only_stops` weg.

```text
test_r705.py test_r706.py test_stop_order.py test_stop_lane.py test_link_ownership.py
test_button_gates.py test_ws_command_worker.py test_r704.py test_command_lock.py
test_cal_gateway.py test_tool_refresh.py test_sl_gateway.py test_r703.py test_r701.py
test_r702.py test_write_right.py test_status_runtime.py test_calc_lifetime_wiring.py
test_jog_lease_gateway.py test_program_reload_unload.py test_program_identity.py
test_gateway_util.py test_button_gates_e.py test_start_ask_gateway.py
test_start_coord.py test_admission_fields.py test_rfl_guard.py test_coord_gateway.py
test_toolsetter_basis.py test_toolsetter_sync.py test_command_dispatch.py
```

1.762 bestanden, 2.525 Untertests bestanden, ein Fehler in 181,93 s.
Die Zählung enthält auch geerbte Tests. Von den ursprünglichen Proben
bestanden R701 13/13, R702 15/16, R703 10/10, R704 12/12, R705 14/14
und R706 5/5. Einzig `TestLoadWindow.test_window_record` verlangt noch
ein erfolgreiches Laden trotz blockierter Veröffentlichung des alten
Satzes. Die Antwort lautete „Load record not writable — nothing loaded“.
Die Kontrollen `test_window_serial` und `test_703_restart` bestanden.

## test_r707.py

```python
import asyncio
from threading import Event
from contextlib import nullcontext
from test_write_right import _Wire, gateway as g
from test_jog_lease_gateway import JC


class TestR707(_Wire):
    def run_order(self, door, leased):
        ready, open_now, drop = Event(), Event(), Event()

        async def holder():
            lock = g._get_cmd_lock()
            async with lock:
                ready.set()
                while not open_now.is_set() and not drop.is_set():
                    await asyncio.sleep(.001)
                async with lock.lent() if door else nullcontext():
                    while not drop.is_set():
                        await asyncio.sleep(.001)

        with self.http() as http, self.page(http) as b, http.websocket_connect("/ws") as c:
            c.send_json({"cmd": "hello", "session": "stopper"})
            task = http.portal.start_task_soon(holder)
            try:
                assert ready.wait(2)
                queue = self.client().cmd_queue
                lock = g._get_cmd_lock()
                b.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                self.until(b, lambda: len(lock._line) == 1)
                jog = {"cmd": "jog_cont", "axis": 0, "vel": 5.0}
                b.send_json({**jog, "req_id": "early", **({"lease": 7} if leased else {})})
                self.until(b, lambda: queue.qsize() == 1)
                c.send_json({"cmd": "jog_stop_multi", "axes": [0, 1], "req_id": "stop"})
                self.until(c, lambda: len(lock._line) == 2)
                assert queue.qsize() == 1
                if door:
                    open_now.set()
                    assert self.answer(c, "stop")[0]["ok"]
                    assert queue.qsize() == 1 and not self.writes()
                b.send_json({**jog, "axis": 1, "req_id": "late"})
                self.until(b, lambda: queue.qsize() == 2)
            finally:
                drop.set()
            task.result(2)
            assert self.answer(c, "stop")[0]["ok"]
            early, late = self.answer(b, "early", "late")
            print("ORDER", door, leased, early.get("error", early["ok"]), late["ok"], self.writes())
            assert late["ok"]
            if door:
                assert not early["ok"] and early["error"].startswith("A stop came first")
                assert self.writes() == [(JC, 0, 1, 5.0)]
            else:
                assert early["ok"] and self.writes() == [(JC, 0, 0, 5.0), (JC, 0, 1, 5.0)]

    def test_shut(self):
        self.run_order(False, False)

    def test_lent(self):
        self.run_order(True, False)

    def test_shut_leased(self):
        self.run_order(False, True)

    def test_lent_leased(self):
        self.run_order(True, True)

    def test_delayed_stop(self):
        ready, drop = Event(), Event()

        async def holder():
            lock = g._get_cmd_lock()
            async with lock, lock.lent():
                ready.set()
                while not drop.is_set():
                    await asyncio.sleep(.001)

        with self.http() as http, self.page(http) as b, http.websocket_connect("/ws") as c:
            c.send_json({"cmd": "hello", "session": "stopper"})
            self.slow(c)
            task = http.portal.start_task_soon(holder)
            try:
                assert ready.wait(2)
                jog = {"cmd": "jog_cont", "vel": 5.0}
                b.send_json({**jog, "axis": 0, "req_id": "early"})
                self.until(b, lambda: len(g._get_cmd_lock()._line) == 1)
                c.send_json({"cmd": "jog_stop_multi", "axes": [0, 1], "req_id": "stop"})
                self.until(c, lambda: self.client("stopper").cmd_queue.qsize() == 1)
                b.send_json({**jog, "axis": 1, "req_id": "late"})
                self.until(b, lambda: self.client().cmd_queue.qsize() == 1)
                self.let.set()
                assert self.answer(c, "stop")[0]["ok"]
                assert not self.writes()
            finally:
                self.let.set()
                drop.set()
            task.result(2)
            early, late = self.answer(b, "early", "late")
            print("ORDER delayed", early.get("error"), late["ok"], self.writes())
            assert not early["ok"] and late["ok"]
            assert self.writes() == [(JC, 0, 1, 5.0)]
```

## test_r707_base.py

```python
import asyncio
from threading import Event
from unittest.mock import patch
from test_jog_lease_gateway import _Ws, TestClient, JC, gateway as g


class TestBase(_Ws):
    def test_fifo(self):
        ready, free = Event(), Event()
        actual, order = g._handle_command_impl, []

        async def record(msg, *a, **kw):
            result = await actual(msg, *a, **kw)
            if msg.get("req_id"):
                order.append((msg["req_id"], result["ok"], len(self.writes())))
            return result

        async def hold():
            async with g._get_cmd_lock():
                ready.set()
                while not free.is_set():
                    await asyncio.sleep(.001)

        def wait(ws, cond):
            self.pump(ws, 2, until=lambda _: cond())
            assert cond()

        with patch.object(g, "_handle_command_impl", record), TestClient(g.app) as http, \
                http.websocket_connect("/ws") as b, http.websocket_connect("/ws") as c:
            self.arm(b)
            c.send_json({"cmd": "hello", "session": "stopper"})
            task = http.portal.start_task_soon(hold)
            try:
                assert ready.wait(2)
                lock = g._get_cmd_lock()

                def n():
                    return len(lock._line if hasattr(lock, "_line") else lock._waiters or ())

                queue = next(x.cmd_queue for x in g._clients.values() if x.session_id == "jog-lease")
                b.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                wait(b, lambda: n() == 1)
                b.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5., "lease": 7, "req_id": "start"})
                wait(b, lambda: queue.qsize() == 1)
                c.send_json({"cmd": "jog_stop", "axis": 0, "req_id": "stop"})
                wait(c, lambda: n() == 2)
                assert queue.qsize() == 1
            finally:
                free.set()
            task.result(2)
            wait(c, lambda: self.reply("stop"))
            wait(b, lambda: self.reply("start"))
            print("HANDLERS", order, self.writes())
            assert [r[0] for r in order] == ["read", "stop", "start"]
            assert order[1:] == [("stop", True, 0), ("start", True, 1)]
            assert self.writes() == [(JC, 0, 0, 5.)]
```
