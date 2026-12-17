# R706 · Fünf Gegenproben zum Plan für Stufe 3a

17. Dezember 2026 · Plan `272d98b3` · unveränderter Produktstand `437edd2b`

Alle fünf Proben des **Iststands** bestanden. Sie belegen die
Voraussetzungen für die Planprüfung. Es gibt noch keine Implementierung
der neuen Regeln. Die Aufrufe wurden lokal mit TestClient, Fake-Bindung
und temporärer Werkzeugtabelle aufgezeichnet. Keine Maschinenmessung.

## Zwei Warteschlangen

`TestReceipt` verwendet drei WebSockets. Nur der Halter `zz_file` ist
ein Testbefehl. Er verleiht die Sperre mit dem vorhandenen `lent()`.
Der zweite Client hat bereits `get_comp_grid` an der Sperre und
`jog_cont` in seiner eigenen FIFO. Der dritte Client stoppt erst nach
dem Nachweis beider Warteplätze.

| Beobachtung | `jog_stop` | `abort` als Kontrolle |
|---|---|---|
| Antwort auf den Stopp | erfolgreich | erfolgreich |
| Verbleibende Nachrichten in der FIFO des zweiten Clients bei der Antwort | 1 | 0 |
| Jog-Aufrufe bis dahin | keine | keine |
| Startantwort nach der Freigabe | erfolgreich | abgelehnt |
| Jog-Aufrufe danach | CONTINUOUS, Teleop X, +5 | keine |

Bei `jog_stop` meldet der Mitschnitt am Eingang von `handle_command`
für den Stopp eine offene Sperre mit einem Wartenden. Das ist der
Leseauftrag. Der Start tritt erst bei geschlossener Sperre ohne
Wartende ein. Eine Marke am Leseauftrag allein erreicht den
separaten Start nicht. Beim Abort räumt der bestehende Empfangspfad
die FIFO und kündigt den Leseauftrag.

Für die spätere Regression die Erfolgserwartung im Jog-Fall
umdrehen, falls die neue Regel den Eingang erfasst. Die Ablehnung
darf auch schon beim Stopp erfolgen. Zusätzlich einen wirklich
späteren Start als positive Kontrolle nehmen.

## Drei weitere Beobachtungen

- `test_706_off` zeigt, dass `machine_off` die gewöhnliche Zulassung
  durchläuft. `_only_stops` ist falsch, `_write_refusal` sieht
  `("require_armed",)` und `("state", STATE_OFF)`. Die Bindung
  erhält einmal `state(3)`. Die Ablehnung durch eine künftige
  pauschale Marke ist aus dem Plan abgeleitet.
- `test_706_pool` fragt dasselbe gültige Schreibrecht nacheinander
  über `asyncio.to_thread`, einen direkten Aufruf im eigenen Pool
  und einen Aufruf mit kopiertem Kontext ab. Ergebnis in Reihenfolge
  `None`, `Not sent — no permission for this write`, `None`.
- `test_706_load` betrifft die ausdrücklich beauftragte
  `tool_table_load`. Beim Nachlesen sieht die Probe gleichzeitig
  die gehaltene Befehlssperre, die gehaltene Sperre des Schreibstatus
  und den threadlokalen Schreibstatus. Die spätere Kontrolle sieht
  alle drei frei. Ein Ladeaufruf kommt an. Dieser ältere Pfad ist
  vom Reload nach einem Edit zu unterscheiden.

## Wiederholung

Den folgenden Block in einer temporären Kopie von `437edd2b` als
`lcnc-gateway/test_r706.py` ablegen. Im Gateway-Verzeichnis mit
der Testumgebung des Projekts ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short --show-capture=no -q -s test_r706.py -k test_706
```

```python
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from threading import Event
from unittest.mock import patch

import test_write_right as wr
import test_tool_load_gateway as tl
from test_write_right import gateway as g


class TestReceipt(wr._Wire):
    def pending(self, cmd):
        real = g.handle_command
        lent, release = Event(), Event()
        events = []

        async def handle(m, armed, conn_key=None):
            lock = g._get_cmd_lock()
            if m.get("cmd") == "zz_file":
                async with lock:
                    async with lock.lent():
                        lent.set()
                        while not release.is_set():
                            await asyncio.sleep(0.002)
                return {"ok": True}
            req = m.get("req_id")
            if req:
                events.append(("enter", req, lock._open, len(lock._line)))
            r = await real(m, armed, conn_key)
            if req:
                events.append(("leave", req, r["ok"]))
            return r

        def answer(ws, name):
            self.pump(ws, 2, until=lambda _: self.reply(name) is not None)
            reply = self.reply(name)
            assert reply is not None, name
            return reply["ok"]

        with patch.object(g, "handle_command", handle), self.http() as http, self.page(http) as start, \
                http.websocket_connect("/ws") as file, http.websocket_connect("/ws") as stop:
            file.send_json({"cmd": "hello", "session": "holder"})
            stop.send_json({"cmd": "hello", "session": "stopping"})
            file.send_json({"cmd": "zz_file"})
            try:
                assert lent.wait(2)
                c = self.client()
                start.send_json({"cmd": "get_comp_grid", "req_id": "read"})
                self.until(start, lambda: len(g._get_cmd_lock()._line) == 1)
                start.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "req_id": "start"})
                self.until(start, lambda: c.cmd_queue.qsize() == 1)
                stop.send_json({"cmd": cmd, "axis": 0, "req_id": "stop"})
                assert answer(stop, "stop")
                print("ACK", cmd, events, c.cmd_queue.qsize(), self.writes())
                assert c.cmd_queue.qsize() == int(cmd == "jog_stop")
                assert not self.writes()
            finally:
                release.set()
            ok = answer(start, "start")
            print("END", cmd, events, ok, self.writes())
            assert ok == (cmd == "jog_stop")
            assert self.writes() == ([(wr.JC, 0, 0, 5.0)] if ok else [])

    def test_706_targeted(self):
        self.pending("jog_stop")

    def test_706_abort(self):
        self.pending("abort")


class TestFacts(wr._Right):
    def test_706_pool(self):
        async def go():
            g._write_right.set(g._receipt_right(self.writer))
            with ThreadPoolExecutor(1) as pool:
                submit = asyncio.get_running_loop().run_in_executor
                a = await asyncio.to_thread(g._write_refusal)
                b = await submit(pool, g._write_refusal)
                c = await submit(pool, copy_context().run, g._write_refusal)
                print("CTX", a, b, c)
                assert (a, b, c) == (None, wr.arming.NO_RIGHT, None)
        asyncio.run(go())

    def test_706_off(self):
        seen, orig = [], g._write_refusal

        def watch(call=(), job=None):
            seen.append(call)
            return orig(call, job)

        msg = {"cmd": "machine_off"}
        with patch.object(g, "_write_refusal", watch):
            r = self.act(msg)
        print("OFF", r, g._only_stops(msg), seen, self.cmd.calls)
        assert r["ok"] and not g._only_stops(msg)


class TestFile(tl._Load):
    def test_706_load(self):
        self.hand_edit()
        msg = self.message()
        before = g._read_table_bytes
        samples = []

        def seen(path):
            samples.append((g._get_cmd_lock().locked(), self.link0.write_status_lock.locked(),
                            getattr(g._writing, "mine", None) is not None))
            return before(path)

        with patch.object(g, "_read_table_bytes", seen):
            r = self.send(msg)
        print("FILE", r["ok"], self.io.loads, samples)
        assert r["ok"] and (True, True, True) in samples
```
