# R705 · Gegenproben zu Stufe 3a

17. Dezember 2026 · `07002e36..437edd2b` · Basis `ce04df38`

## Reproduktion und Grenzen

Temporäre Kopien der beiden Git-Stände, Python 3.13.5 und pytest 9.0.3,
Fake-Bindung aus dem Projekt. Die Tabelle liegt beim Test im temporären
Verzeichnis. Der Rekorder zeigt die Reihenfolge der Aufrufe an der
Bindung. Die Tests messen keine Bewegung, keine Maschinenlatenz und
keinen Bremsweg. Alle Zeitfenster sind im Testprozess vorgegeben.

Zwei Durchläufe des unten stehenden Codes an `437edd2b` ergaben dieselben
acht roten und sechs grünen Fälle. Die 16 abgewählten Fälle sind geerbte
Tests, die im Hauptlauf enthalten sind.

| Probe `test_705_…` | Beobachtung | Ergebnis |
|---|---|---|
| `jog` | X wartet bereits. Stopp meldet Erfolg ohne Aufruf, nach der Lesung kommt der Dauerjog | rot |
| `change` | Der Startteil des älteren Wechsels schreibt X nach dem erfolgreichen Handstopp | rot |
| `spindle` | Der Stopp schreibt OFF. Nach der Lesung schreibt der wartende Auftrag FORWARD 200 | rot |
| `new_jog`, `new_spindle` | Erst nach dem bestätigten Stopp aufgegeben, starten die neuen Befehle regulär | 2 grün |
| `wire_lent` | Beide Handler warten bereits. Beim Verleihen kommt der Stopp vor dem Start hinein. Bei seiner Antwort ist der Rekorder leer, am Ende ist X aktiv gebucht | rot |
| `wire_fifo` | Gleicher Aufbau ohne Verleihen. Start, Stopp, keine Buchung | grün |
| `wire_change_fifo` | Ohne Verleihen läuft der Handstopp zwischen den beiden Teilen des Wechsels leer. Letzter Aufruf ist der Gegenlauf | rot |
| `abort_one`, `expiry_one` | Nur ein Thread. Der Stopp ist in der Sperre, sein Aufruf fehlt bis zur Freigabe | 2 rot |
| `abort_two`, `expiry_two` | Zwei Threads. Abort bzw. Jog-Stopp erreichen die Bindung vor Freigabe | 2 grün |
| `default_last` | Standardpool mit 10 Threads, 9 belegt. Der Tabellenvergleich belegt den letzten. Abort wartet | rot |
| `default_two_left` | Derselbe Standardpool, 8 belegt. Abort kommt vor Freigabe an | grün |

## Was jeweils belegt ist

**TestOrder** nutzt `TestATableThatHangs.hanging` und damit den echten
`add_tool`-Pfad einschließlich Datei, Vergleich und Reload. Die
Lesung wartet ausschließlich beim zweiten Blick auf die Tabelle.
Die drei Verbindungen für Edit, Start und Stopp haben verschiedene
Schlüssel und eigene Rechte. Vor dem Stopp ist der ältere Start bereits
in der Warteschlange der Sperre. Für die Kontrollen wird er erst nach
der Stoppantwort aufgegeben. Bei `change` ist eine Lease beteiligt,
bei `jog` der unterstützte Dauerjog ohne Lease.

**TestWireOrder** verwendet drei WebSockets am TestClient, die echten
Leser, Befehlswarteschlangen, Handler und die echte Sperre. Nur
`zz_holder` ist ein Testbefehl. Er hält die Sperre, bis beide
anderen Befehle eingereiht sind. Bei `wire_lent` verleiht er sie
bis zur Stoppantwort, sonst gibt er sie direkt frei.
`jog.stop_without_jog` erscheint genau einmal in den beiden roten
Fällen. Die Buchung wird vor dem Schließen der Sockets geprüft.

Der Vergleich des Richtungswechsels verwendet ausschließlich die
geschlossene Sperre. Die Folge am Rekorder für X mit Lease 33 war

| Stand | Aufrufe in Reihenfolge | X nach beiden Antworten |
|---|---|---|
| `07002e36` | CONTINUOUS +5, STOP, CONTINUOUS −5, STOP | frei |
| `437edd2b` | CONTINUOUS +5, STOP, CONTINUOUS −5 | gebucht |

Beide Antworten sind in beiden Läufen erfolgreich. Der spätere
Handstopp ist ein eigener `jog_stop` eines anderen Clients. Weder
eine Lease-Erneuerung noch ein späterer automatischer Stopp ersetzt
diesen Test des Handstopps.

**TestPool** verzögert ausschließlich `_read_table_bytes` in
`tool_table_reload`. Die Probe wartet in der Ereignisschleife auf
das Erreichen der Lesung, ohne dafür einen weiteren Thread zu belegen.
Im Abort-Fall hat `_preempt_inflight` genau einen Handler gekündigt.
Nach 400 ms fehlen die Aufrufe in den roten Fällen. Im Lease-Fall
wird 400 ms nach Ablauf geprüft, dass der Timer den Stopp eingeplant
hat. In allen drei roten Fällen ist `_guest` dann wahr. Nach der
Freigabe gehen die Befehle hinaus. Die Vorbelegung im Standardpool
ist künstlich. Der Versuch zeigt die Abhängigkeit, keine Häufigkeit
im Betrieb.

## Bisherige Prüfungen

Die kombinierten Tests am Kopf ergaben 1492 bestanden, einen Fehler
und 2400 bestandene Unterfälle einschließlich geerbter Wiederholungen.
Im ersten Lauf fehlten zwei Fusion-Dateien in der Kopie. Nach
Ergänzung von `test-fixtures` aus demselben Commit war nur noch
die bekannte Erfolgserwartung von `test_window_record` rot.
[R701](maschinentag.r701.codex-probes.md) 13/13 wie zuletzt ohne
die Ausgabe von `p.last_requested_gen`, [R702](maschinentag.r702.codex-probes.md)
15/16, [R703](maschinentag.r703.codex-probes.md) 10/10,
[R704](maschinentag.r704.codex-probes.md) 12/12. Alle zehn Tests
in `test_command_lock.py` bestanden.

Im Hauptlauf mit `python3 -I -B -m pytest -p no:cacheprovider -o addopts= -v`
waren diese Dateien enthalten.

```text
test_r704.py
test_command_lock.py
test_cal_gateway.py
test_tool_refresh.py
test_sl_gateway.py
test_r703.py
test_r701.py
test_r702.py
test_write_right.py
test_status_runtime.py
test_calc_lifetime_wiring.py
test_jog_lease_gateway.py
test_program_reload_unload.py
test_program_identity.py
test_gateway_util.py
test_button_gates_e.py
test_start_ask_gateway.py
test_start_coord.py
test_admission_fields.py
test_rfl_guard.py
test_coord_gateway.py
test_toolsetter_basis.py
test_toolsetter_sync.py
test_command_dispatch.py
```

Die vorhandenen Berichte `rg-right-8.json`,
`jog-main-20261217T064400/report.json`,
`jog-jog-lease-20261217T070134/report.json` und
`jog-sl-20261217T070302/report.json` nennen alle `437edd2b` und
PASS. Hauptlauf 86 PASS und 3 incomplete, Lease 9 PASS und SL 15 PASS.
Alle drei Rückgaben sind als vollständig vermerkt. Keine eigenen
nativen Läufe und kein eigenes Merge-Gate.

## Wiederholung

Den Code als `lcnc-gateway/test_r705.py` in die Kopie von `437edd2b`
legen und im Gateway-Verzeichnis mit der Testumgebung des Projekts
ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short --show-capture=no -q -s test_r705.py -k test_705
```

Für den Vergleich an `07002e36` nur die Importe und die Klasse
`TestWireOrder` als `test_705fifo.py` übernehmen. Dort gibt es
weder `TestATableThatHangs` noch `lent()`.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q -s test_705fifo.py -k 'test_705_wire_fifo or test_705_wire_change_fifo'
```

```python
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import test_write_right as wr
from test_write_right import gateway as g


class TestOrder(wr.TestATableThatHangs):
    def pair(self, name, later=False):
        self.io.spindle = self.cmd.spindle
        other = g.ClientState(ip="stop", ws=None, armed=False)
        operator = g.ClientState(ip="start", ws=None, armed=True)
        operator.armed_link = g.link()
        g._clients[902], g._clients[903] = other, operator
        if name == "spindle":
            start = {"cmd": "spindle_forward", "speed": 200}
            end = {"cmd": "spindle_stop"}
        else:
            start = {"cmd": "jog_cont", "axis": 0, "vel": 5.0}
            end = {"cmd": "jog_stop", "axis": 0}
            if name == "change":
                start = {"cmd": "jog_change", "lease": 3, "stop": [1],
                         "axes": [{"axis": 0, "vel": 5.0}]}
        timeline = []

        async def stop():
            g._write_right.set(g._receipt_right(other))
            r = await g.handle_command(end, False, other.conn_key)
            timeline.append(("stop", r, list(self.cmd.calls)))
            return r

        async def launch():
            g._write_right.set(g._receipt_right(operator))
            if name == "change":
                g._receive_jog_lease(operator.conn_key, start)
            r = await g.handle_command(start, True, operator.conn_key)
            timeline.append(("start", r, list(self.cmd.calls)))
            return r

        async def before():
            pass

        async def during(_edit):
            if not later:
                self.first = asyncio.create_task(launch())
                for _ in range(10):
                    await asyncio.sleep(0)
                assert not self.first.done() and not self.cmd.calls
                assert len(g._get_cmd_lock()._line) == 1
            reply = await asyncio.wait_for(asyncio.create_task(stop()), 1)
            assert reply["ok"], reply
            if later:
                self.first = asyncio.create_task(launch())

        edit = self.hanging(before, during)
        assert edit["ok"], edit
        print(name, "later", later, timeline, "active", list(g._active_jogs))
        assert self.first.done()
        assert bool(self.first.result()["ok"]) == later
        assert self.cmd.names() == (["spindle"] if name == "spindle" else []) + (
            ["spindle" if name == "spindle" else "jog"] if later else [])

    def test_705_jog(self):
        self.pair("jog")

    def test_705_change(self):
        self.pair("change")

    def test_705_spindle(self):
        self.pair("spindle")

    def test_705_new_spindle(self):
        self.pair("spindle", True)

    def test_705_new_jog(self):
        self.pair("jog", True)


class TestPool(wr.TestATableThatHangs):
    def run_stop(self, size, lease=False, leave=1):
        reached, release = Event(), Event()
        read = g._read_table_bytes

        def hangs(path):
            if getattr(g._write_right.get(), "name", "") == "tool_table_reload":
                reached.set()
                assert release.wait(4)
            return read(path)

        async def go():
            loop = asyncio.get_running_loop()
            if size:
                loop.set_default_executor(ThreadPoolExecutor(size))
            else:
                await asyncio.to_thread(lambda: None)
                n = loop._default_executor._max_workers
                print("default", n, "leave", leave)
                for _ in range(n - leave):
                    loop.run_in_executor(None, release.wait, 6)
            g._write_right.set(g._receipt_right(self.writer))
            if lease:
                await self.jogging()
                lz = g._jog_leases.get((self.writer.conn_key, 1))
            edit = self.command({"cmd": "add_tool", "tool_number": 8})
            try:
                for _ in range(200):
                    if reached.is_set():
                        break
                    await asyncio.sleep(.005)
                assert reached.is_set() and self.io.loads == 0
                if lease:
                    await asyncio.sleep(max(0, lz.deadline - wr.time.monotonic()) + 0.4)
                    assert lz.stop_scheduled
                else:
                    self.writer.cmd_inflight = "add_tool"
                    self.writer.cmd_inflight_msg = {"cmd": "add_tool"}
                    self.writer.cmd_inflight_task = edit
                    assert g._preempt_inflight("abort", 7) == 1
                    ab = asyncio.create_task(g.handle_command({"cmd": "abort"}, False, None))
                    await asyncio.wait({ab}, timeout=.4)
                before = list(self.cmd.calls)
                borrowed = g._get_cmd_lock()._guest
            finally:
                release.set()
            result = await edit
            assert result["ok"], result
            if not lease:
                assert (await ab)["ok"]
            await wr._settled()
            print("pool", size, "lease", lease, "borrowed", borrowed, "before", before, "after", self.cmd.calls)
            assert self.io.loads == 1
            assert self.jogs()[-1] == (wr.JS, 0, 0) if lease else self.cmd.names() == ["abort"]
            assert before == self.cmd.calls

        g._cmd_lock = None
        with patch.object(g, "_read_table_bytes", hangs), patch.object(g, "TOOL_RELOAD_WAIT_S", .1):
            asyncio.run(go())

    def test_705_default_last(self):
        self.run_stop(None)

    def test_705_default_two_left(self):
        self.run_stop(None, leave=2)

    def test_705_abort_one(self):
        self.run_stop(1)

    def test_705_abort_two(self):
        self.run_stop(2)

    def test_705_expiry_one(self):
        self.run_stop(1, True)

    def test_705_expiry_two(self):
        self.run_stop(2, True)


class TestWireOrder(wr._Wire):
    def queued(self, lent, change=False):
        real = g.handle_command
        door = Event()
        entered = Event()

        async def handle(msg, armed, conn_key=None):
            if msg.get("cmd") == "zz_holder":
                lock = g._get_cmd_lock()
                async with lock:
                    self.began.set()
                    while not door.is_set():
                        await asyncio.sleep(.002)
                    if lent:
                        async with lock.lent():
                            while not self.let.is_set():
                                await asyncio.sleep(.002)
                    return {"ok": True}
            if msg.get("req_id") == "first":
                entered.set()
            return await real(msg, armed, conn_key)

        def reply(ws, key):
            self.pump(ws, 2, until=lambda f: self.reply(key) is not None)
            r = self.reply(key)
            assert r is not None, key
            return r["ok"]

        with patch.object(g, "handle_command", handle), self.http() as http, self.page(http) as start, \
                http.websocket_connect("/ws") as holder, http.websocket_connect("/ws") as stop:
            holder.send_json({"cmd": "hello", "session": "file"})
            stop.send_json({"cmd": "hello", "session": "stop"})
            if change:
                start.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 33, "req_id": "held"})
                assert reply(start, "held")
            holder.send_json({"cmd": "zz_holder"})
            assert self.began.wait(2)
            try:
                if change:
                    start.send_json({"cmd": "jog_change", "stop": [0], "lease": 33,
                                     "axes": [{"axis": 0, "vel": -5.0}], "req_id": "first"})
                else:
                    start.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "req_id": "first"})
                assert entered.wait(2)
                stop.send_json({"cmd": "jog_stop", "axis": 0, "req_id": "last"})
                lock = g._get_cmd_lock()
                self.until(start, lambda: len(getattr(lock, "_line", None) or getattr(lock, "_waiters", None) or []) == 2)
                door.set()
                assert reply(stop, "last")
                at_ack = list(self.writes())
            finally:
                door.set()
                self.let.set()
            ok = reply(start, "first")
            print("WIRE", lent, change, ok, at_ack, self.writes(), list(g._active_jogs),
                  "no-op", len(self.tags("jog.stop_without_jog")))
            if not lent and not change:
                assert ok and self.writes() == [(wr.JC, 0, 0, 5.0), (wr.JS, 0, 0)]
            assert not g._active_jogs and self.writes() == at_ack

    def test_705_wire_lent(self):
        self.queued(True)

    def test_705_wire_change_fifo(self):
        self.queued(False, change=True)

    def test_705_wire_fifo(self):
        self.queued(False)
```
