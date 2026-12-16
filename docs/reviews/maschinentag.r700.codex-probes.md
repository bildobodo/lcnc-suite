# R700 · Reihenfolge von Widerruf, Scharfschalten und Jog

16. Dezember 2026 · Plan v5 `399d0622` · Gateway `ce04df38`

## Was die Probe prüft

Der lokale TestClient benutzt die Fake-Bindung und den Befehlsrekorder
aus `test_jog_lease_gateway.py`. Worker, Befehlsaufgaben, Arm-Zweig für
`true`, Sperre, Jog-Handler und Abbruchpfad stammen aus dem Ausgangsstand.
Die Probe bildet die Übergabe vom Reader nach. Sie prüft weder eine
Implementierung des neuen Readers noch die Widerrufszahl, den
Sitzungsspeicher oder einen Linkwechsel.

**TestOrder** startet einen Jog auf Achse 0. In einem Schleifenschritt
entwaffnet die Probe, startet die unabhängige Stoppaufgabe und reiht
`arm:true` und den nächsten Jog direkt in die echte FIFO ein. Bei
belegter Sperre bleibt sie gehalten, bis der neue Jog den Handler
erreicht hat. Zu diesem Zeitpunkt ist die Verbindung bereits scharf
und die Stoppaufgabe noch offen. Der verzögerte Fall wartet absichtlich
vor dem Anfordern der Sperre auf den Eintritt des neuen Handlers.

| Variante | asyncio und uvloop, je ein Fall | Buchung am Ende |
|---|---|---|
| Sperre frei | Jog 5 → Stopp → Jog 7 | Achse 0 |
| Sperre belegt | Jog 5 → Stopp → Jog 7 | Achse 0 |
| Sperre belegt, Stoppaufgabe wartet zuerst auf den Handler | Jog 5 → Jog 7 → Stopp | leer |

**TestAbort** setzt die Verbindung vor dem Versuch unscharf und
ruft `_stop_arrival` auf derselben Verbindung auf. Im mittleren Fall
wird der Abort direkt nach dem Wecken des Workers eingeplant. Beim
Eintreffen ist die FIFO leer, `cmd_inflight == "arm"` und `armed`
noch falsch. Für den letzten Fall plant die Probe den Abort erst beim
Rücksprung aus dem Handler ein. Der Abort selbst antwortet in allen
vier Fällen mit `ok=True`.

| Ort von `arm:true` beim Abort | Antwort auf `arm:true` | Danach scharf |
|---|---|---|
| In der FIFO | `Superseded by abort` | nein |
| Entnommen, Aufgabe noch nicht gestartet | `Preempted by abort` | nein |
| Wechsel vollzogen | `ok=True, armed=True` | ja |
| Entnommen, alte Ausnahme für `arm` beibehalten | `ok=True, armed=True` | ja |

Die Tests prüfen auch das fehlerhafte Verhalten der beiden Varianten
ausdrücklich. Damit sind die drei Fälle mit absichtlich falschem
Ergebnis in den zehn bestandenen Modellfällen enthalten. Die weiteren
Varianten aus §10, insbesondere fremder Bildschirm, E-Stop und
Verbindungsende, bleiben für die Bauprüfung.

## Wiederholung

Temporäre Kopie aus `git archive ce04df38 lcnc-gateway scripts examples/sim_config`.
Den Python-Block als `lcnc-gateway/test_r700.py` ablegen. Im Verzeichnis
`lcnc-gateway` mit dem Python der Gateway-venv ausführen. Hier liefen
Python 3.13.5 und uvloop 0.22.1. Der erste TestClient-Versuch in der
Sandbox lief ins Zeitlimit. Außerhalb der Sandbox bestanden die sechs
Reihenfolgefälle in 3,49 s und die vier Abort-Fälle in 2,46 s.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no test_r700.py::TestOrder -s
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short --show-capture=no test_r700.py::TestAbort -s
```

```python
import asyncio
import time
from unittest.mock import patch

from test_jog_lease_gateway import _Ws, TestClient, JC, JS, gateway as g


def put(c, **msg):
    c.cmd_queue.put_nowait((msg, time.monotonic(), None))


class TestOrder(_Ws):
    def check(self, held, delay, uv=False):
        with patch.object(g, "_armed_resume_holds", {}), patch.object(g, "_unacked_trip", None), \
                TestClient(g.app, backend_options={"use_uvloop": uv}) as tc, tc.websocket_connect("/ws") as ws:
            self.arm(ws)
            ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5., "req_id": "old"})
            self.pump(ws, 2, until=lambda f: self.reply("old"))
            self.assertTrue(self.reply("old")["ok"])
            c, = g._clients.values()
            order = []
            entered = asyncio.Event()

            async def debt():
                if delay:
                    await entered.wait()
                order.append("stop")
                async with g._get_cmd_lock():
                    await g._jog_stop_for_client()

            async def handle(msg, armed, conn_key=None):
                if msg.get("req_id") == "new":
                    order.append("new")
                    entered.set()
                return await self.real_handle(msg, armed, conn_key)

            async def burst():
                lock = g._get_cmd_lock()
                if held:
                    await lock.acquire()
                try:
                    c.armed = False
                    g._end_client_leases(c.conn_key, why="disarm")
                    t = g.register_bg_task(asyncio.create_task(debt()))
                    put(c, cmd="arm", armed=True, req_id="on")
                    put(c, cmd="jog_cont", axis=0, vel=7., req_id="new")
                    await asyncio.wait_for(entered.wait(), 2)
                    assert c.armed
                    if held:
                        assert not t.done()
                finally:
                    if held:
                        lock.release()
                await asyncio.wait_for(asyncio.shield(t), 2)
                return type(asyncio.get_running_loop()).__module__

            with patch.object(g, "handle_command", handle):
                loop = tc.portal.call(burst)
                self.pump(ws, 2, until=lambda f: self.reply("new"))
                self.assertTrue(self.reply("on")["ok"])
                self.assertTrue(self.reply("new")["ok"])
                print(loop, "held", held, "delay", delay, order, self.writes(), "booked", list(g._active_jogs))
                old, stop, new = (JC, 0, 0, 5.), (JS, 0, 0), (JC, 0, 0, 7.)
                self.assertEqual(self.writes(), [old, new, stop] if delay else [old, stop, new])
                self.assertEqual(list(g._active_jogs), [] if delay else [0])

    def test_free(self):
        self.check(False, False)

    def test_held(self):
        self.check(True, False)

    def test_mutant(self):
        self.check(True, True)

    def test_uv_free(self):
        self.check(False, False, True)

    def test_uv_held(self):
        self.check(True, False, True)

    def test_uv_mutant(self):
        self.check(True, True, True)


class TestAbort(_Ws):
    def check(self, stage, protect=False):
        exempt = g._WS_NO_PREEMPT if protect else g._WS_STOP_CMDS
        with patch.object(g, "_armed_resume_holds", {}), patch.object(g, "_unacked_trip", None), \
                patch.object(g, "_WS_NO_PREEMPT", exempt), TestClient(g.app) as tc, tc.websocket_connect("/ws") as ws:
            self.arm(ws)
            cid, = g._clients
            c = g._clients[cid]
            seen = []
            real = g._execute_client_command

            def abort():
                seen.append((c.cmd_queue.qsize(), c.cmd_inflight, c.armed))
                g._stop_arrival("abort", cid, c, {"cmd": "abort", "req_id": "ab"})

            async def execute(*args):
                await real(*args)
                if stage == "done" and args[3].get("req_id") == "on":
                    asyncio.get_running_loop().call_soon(abort)

            async def burst():
                while c.cmd_inflight is not None:
                    await asyncio.sleep(0)
                c.armed = False
                put(c, cmd="arm", armed=True, req_id="on")
                if stage == "queued":
                    abort()
                elif stage == "taken":
                    asyncio.get_running_loop().call_soon(abort)

            with patch.object(g, "_execute_client_command", execute):
                tc.portal.call(burst)
                self.pump(ws, 2, until=lambda f: self.reply("on") and self.reply("ab"))
            r = self.reply("on")
            print(stage, "protect", protect, seen, r, "armed", c.armed)
            self.assertTrue(self.reply("ab")["ok"])
            if stage == "taken":
                self.assertEqual(seen, [(0, "arm", False)])
            elif stage == "queued":
                self.assertEqual(seen, [(1, None, False)])
            else:
                self.assertTrue(seen[0][2])
            self.assertEqual(r["ok"], stage == "done" or protect)
            self.assertEqual(c.armed, r["ok"])
            if not r["ok"]:
                self.assertEqual(r["error"], ("Superseded" if stage == "queued" else "Preempted") + " by abort")

    def test_queue(self):
        self.check("queued")

    def test_taken(self):
        self.check("taken")

    def test_done(self):
        self.check("done")

    def test_mutant(self):
        self.check("taken", True)
```
