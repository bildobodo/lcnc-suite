# R689 · Jog-Wechsel nach entschiedenem Verbindungsende

Stand `b1badb25` auf `fix/admission-fields`, 16. Dezember 2026. Lokale Tests mit
dem aufzeichnenden Fake-Controller aus `test_jog_lease_gateway._Ws`. Gemessen
werden Aufrufe des Controllers. Es gab keinen Kontakt zu einer Maschine.

## MT-I143 · Drei Fälle

In den ersten beiden Fällen läuft X bereits. Ein Testbefehl hält den Worker
an, bis genau ein Wechsel in seiner Queue steht und der Endpoint oder der
Sendepfad in `close()` eingetreten ist. Erst dort wird der Worker freigegeben.
Der Mitschrieb vor der Bereinigung trennt die Wirkung des Wechsels vom
späteren Stopp beim Abbau. Im dritten Fall kommt der Wechsel mit neuer ID erst
im offenen Zeitfenster von 1011 an. Er ist die erste Jog-Nachricht.

| Fall | Beobachtung beim Eintritt in Close | Aufrufe am Kopf in Reihenfolge |
| --- | --- | --- |
| Endpoint-Cancel 1001 | `ending="shutdown"`, Queue 1 | Start X, Stopp X, Start Y, beim Abbau Stopp Y |
| Endgültiger Sendefehler 1011 | `ending="status send delivered nothing"`, Queue 1 | Start X, Stopp X, Start Y, beim Abbau Stopp Y |
| Neue ID während 1011 | `ending="terminal"`, Reader aktiv | Start Y, beim Abbau Stopp Y |

Der echte Handler gab für alle drei Wechsel `ok=True` zurück. Die Probe
verlangt in den ersten beiden Fällen genau den vorausgegangenen Start X und
einen Stopp X, im dritten keine Schreibung. Die Wartefenster im Close sind
auf 180 bzw. 250 ms begrenzt. Die reguläre Freigabe läuft 500 ms.

## Wiederholung

In einer frischen Kopie von `b1badb25` den folgenden Block als
`lcnc-gateway/test_r689.py` ablegen. Aus `lcnc-gateway` mit der Python-Umgebung
des Gateways in einem eigenen Prozess ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q -s --tb=short test_r689.py
```

```python
import asyncio
import threading
from concurrent import futures
from unittest.mock import patch

import test_jog_lease_gateway as j
from test_admission_fields import ws_endpoint_task

g = j.gateway


class Mixed(j._Ws):
    def check_change(self, mode):
        entered, at_close, ran = threading.Event(), threading.Event(), threading.Event()
        seen, before_cleanup = [], []
        close_done = threading.Event()
        close = g.WebSocket.close

        async def handle(msg, armed, conn_key=None):
            if msg["cmd"] == "zz_hold":
                entered.set()
                assert await asyncio.to_thread(at_close.wait, 3)
                return {"ok": True}
            r = await self.real_handle(msg, armed, conn_key)
            if msg["cmd"] == "jog_change":
                seen.append(r)
                ran.set()
            return r

        async def closing(ws, code=1000, **kw):
            if code == mode and not at_close.is_set():
                c, = g._clients.values()
                seen.append((code, c.ending, c.cmd_queue.qsize()))
                at_close.set()
                if await asyncio.to_thread(ran.wait, 0.18):
                    before_cleanup.extend(self.writes())
            await close(ws, code=code, **kw)
            close_done.set()

        async def end():
            (cid, c), = g._clients.items()
            for _ in range(100):
                if c.cmd_queue.qsize() == 1:
                    break
                await asyncio.sleep(.001)
            self.assertEqual(c.cmd_queue.qsize(), 1)
            task = ws_endpoint_task()
            if mode == 1001:
                task.cancel()
            else:
                await g._end_ws_connection(c.ws, c, cid, task, "status send delivered nothing")

        g.handle_command = handle
        with patch.object(g.WebSocket, "close", closing), j.TestClient(g.app) as client:
            try:
                with client.websocket_connect("/ws") as ws:
                    self.arm(ws)
                    ws.send_json({"cmd": "jog_cont", "lease": 8, "axis": 0, "vel": 5.0, "req_id": "a"})
                    self.pump(ws, 2, until=lambda f: f.get("req_id") == "a", renew=[8])
                    self.assertTrue(self.reply("a")["ok"])
                    ws.send_json({"cmd": "zz_hold"})
                    self.assertTrue(entered.wait(2))
                    ws.send_json({"cmd": "jog_change", "lease": 8, "stop": [0],
                                  "axes": [{"axis": 1, "vel": 5.0}], "req_id": "b"})
                    client.portal.call(end)
                    self.assertTrue(ran.wait(2))
                    self.assertTrue(close_done.wait(2))
            except (asyncio.CancelledError, futures.CancelledError):
                pass
        print("close, reply", seen, "before cleanup", before_cleanup, "all", self.writes())
        self.assertTrue(seen[0][1])
        self.assertEqual(before_cleanup, [(j.JC, 1, 0, 5.0), (j.JS, 1, 0)])
        self.assertEqual(self.writes(), before_cleanup)

    def test_change_1001(self):
        self.check_change(1001)

    def test_change_1011(self):
        self.check_change(1011)

    def test_arrival_during_1011(self):
        at_close, ran = threading.Event(), threading.Event()
        seen = []
        close = g.WebSocket.close

        async def handle(msg, armed, conn_key=None):
            r = await self.real_handle(msg, armed, conn_key)
            if msg["cmd"] == "jog_change":
                seen.append(r)
                ran.set()
            return r

        async def closing(ws, code=1000, **kw):
            if code == 1011 and not at_close.is_set():
                c, = g._clients.values()
                seen.append((c.ending, c.reader_live))
                at_close.set()
                await asyncio.to_thread(ran.wait, .25)
            await close(ws, code=code, **kw)

        async def end():
            (cid, c), = g._clients.items()
            await g._end_ws_connection(c.ws, c, cid, ws_endpoint_task(), "terminal")

        g.handle_command = handle
        with patch.object(g.WebSocket, "close", closing), j.TestClient(g.app) as client:
            with client.websocket_connect("/ws") as ws:
                self.arm(ws)
                future = client.portal.start_task_soon(end)
                self.assertTrue(at_close.wait(2))
                ws.send_json({"cmd": "jog_change", "lease": 9, "stop": [],
                              "axes": [{"axis": 1, "vel": 5.0}]})
                future.result(timeout=2)
        print("arrival", seen, "all", self.writes())
        self.assertEqual(seen[0], ("terminal", True))
        self.assertEqual(self.writes(), [])
```

## Zwei Kontrollen

Je eine separate Kopie desselben Stands mit der Probe verwenden. Den folgenden
Block als `ctrl.py` in das jeweilige `lcnc-gateway` legen. Dort einmal
`python3 ctrl.py early` bzw. in der zweiten Kopie `python3 ctrl.py both`
ausführen und jeweils denselben Testlauf wiederholen. Das Skript ändert
`gateway.py` in der Kopie.

```python
from pathlib import Path
import sys
p = Path("gateway.py")
s = p.read_text()
a = "        client.ending = why\n"
b = "                if _rcmd in _JOG_LEASE_FRAMES:\n"
assert s.count(a) == s.count(b) == 1
s = s.replace(a, a + '        _end_client_leases(client.conn_key, why="disconnect")\n')
if sys.argv[1] == 'both':
    s = s.replace(b, '                if _rcmd in _JOG_LEASE_FRAMES and (client.ending is None or _rcmd == "jog_lease_end"):\n')
p.write_text(s)
```

| Stand | 1001 eingereiht | 1011 eingereiht | 1011 neue ID |
| --- | --- | --- | --- |
| `b1badb25` | rot | rot | rot |
| `early` | grün | grün | rot |
| `both` | grün | grün | grün |

Mit `early` führt der Wechsel den Stopp aus und meldet bei der Prüfung des
Startteils `expired=True`. Erst `both` verhindert zusätzlich die neue
Freigabe. Bei `both` liefen auch die drei Proben zusammen mit
`TestTheClientsLeasesEnd`, den 17 Proben aus R687/R688 einschließlich XYZ,
`test_admission_fields.py`, `test_ws_lifecycle.py` und
`test_ws_command_worker.py` in dieser Reihenfolge grün (152 Tests,
10 Untertests). Die beiden Änderungen dienen dem Ursachenvergleich.

## Getrennter Reihenfolgeeffekt in der Testumgebung

In umgekehrter Reihenfolge kann der Jog-Test einen alten E-Stop-Status
übernehmen. Die kleine Auswahl reproduziert das schon an `c6ecb81d` und
ebenso an `b1badb25`.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short \
  test_ws_command_worker.py::TestSlowHandlerKeepsHeartbeats \
  test_jog_lease_gateway.py::TestTheClientsLeasesEnd
```

Jeweils drei rot, zwei grün. Der Trace meldet dreimal
`ws.command_denied` für das einleitende `jog_cont` mit
`E-Stop active — reset E-Stop first`. Die Wartebedingung in `_Ws.arm`
akzeptiert jeden schon vorhandenen Status. In einer weiteren Kopie von
`b1badb25` genügte als einzige Änderung diese erste Zeile in `_Ws.setUp`
für fünf grüne Tests in derselben Reihenfolge.

```python
self.enterContext(mock.patch.object(gateway, "_shared_status", None))
```

Die drei MT-I143-Proben liefen separat und ohne diese Änderung. Die
eingereihten Fälle verlangen vor dem Wechsel ausdrücklich ein angenommenes
`jog_cont`.
