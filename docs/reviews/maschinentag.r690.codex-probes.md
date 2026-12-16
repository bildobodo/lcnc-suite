# R690 · Verbindungsende während der letzten Jog-Prüfung

Am 16. Dezember 2026 in einer temporären Kopie von `259f473d` geprüft.
Die Tests nutzen die Fake-Bindung und den aufzeichnenden Controller des Repos.
Die Unterbrechungen stellen eine bestimmte Reihenfolge her. Sie messen weder
die Häufigkeit dieser Reihenfolge noch eine Bewegung der Maschine.

## MT-I143 · Rest bei laufender Zulassung

Beide Proben lassen die echte Zulassung inklusive ihrer eigenen Lesung
zu Ende laufen. Beim Entschluss zum Verbindungsende ist noch keine neue
Jog-Schreibung begonnen.

| Stand | Wechsel X nach Y | Gehaltenes Wegfahren am Softlimit |
|---|---|---|
| `259f473d` | rot, Start Y nach Ende | rot, neuer Schritt nach Ende |
| Erneute Prüfung nach `gate()` und Homing (`post`) | grün, nur Stopp X | rot, neuer Schritt nach Ende |
| Dazu erneute Prüfung nach `_sl_witness` (`post` und `slctrl.py`) | grün | grün, ohne Reservierung |

Die beiden ersten Blöcke in `lcnc-gateway` unter den angegebenen Namen
ablegen. Mit der Python-Umgebung des Gateways dort ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q -s --tb=short test_r690.py test_r690_sl.py
```

### A · `test_r690.py`

Das ContextVar markiert ausschließlich den Aufruf für Start Y. Der
Schreibthread wartet in der Reader-Lesung dieses Aufrufs auf den Eintritt
in Close 1011. Beim Eintritt sieht die Probe
`('terminal', 'jog_change', 'ended', [(1, 1, 0, 5.0), (0, 1, 0)])`.
Damit sind Start X und Stopp X erfolgt. Schon vor Rückkehr aus dem Close
steht zusätzlich `(1, 1, 1, 5.0)` im Mitschrieb, der Handler meldet
`ok=True`. Erst beim Abbau folgt Stopp Y. Mit der ersten Kontrolle
lautet die Antwort `expired=True` und der Mitschrieb bleibt bei den
ersten beiden Aufrufen.

```python
import asyncio
import contextvars
import threading
from unittest.mock import patch

import test_jog_lease_gateway as j
from test_admission_fields import ws_endpoint_task

g = j.gateway


class LastRead(j._Ws):
    def test_close_inside_start_admission(self):
        reading, closing, handled = (threading.Event() for _ in range(3))
        at, replies = [], []
        y = contextvars.ContextVar("y", default=False)
        blocking, snapshot, close = g._cmd_blocking, g._reader_fresh_snapshot, g.WebSocket.close

        async def tagged(conn, cmd, *args, **kw):
            mark = y.set(cmd.name == "jog" and cmd.args[:3] == (j.JC, 1, 1))
            try:
                return await blocking(conn, cmd, *args, **kw)
            finally:
                y.reset(mark)

        def pause():
            if y.get():
                reading.set()
                assert closing.wait(2)
            return snapshot()

        async def handle(msg, armed, conn_key=None):
            r = await self.real_handle(msg, armed, conn_key)
            if msg["cmd"] == "jog_change":
                replies.append(r)
                handled.set()
            return r

        async def observe(ws, code=1000, **kw):
            if code == 1011:
                c, = g._clients.values()
                lease = g._jog_leases.get((c.conn_key, 8))
                at.append((c.ending, c.cmd_inflight, lease.state, self.writes()))
                closing.set()
                if await asyncio.to_thread(handled.wait, .25):
                    at.append(self.writes())
            await close(ws, code=code, **kw)

        async def end():
            (cid, c), = g._clients.items()
            await g._end_ws_connection(c.ws, c, cid, ws_endpoint_task(), "terminal")

        g.handle_command = handle
        with patch.object(g, "_cmd_blocking", tagged), patch.object(g, "_reader_fresh_snapshot", pause), \
                patch.object(g.WebSocket, "close", observe), j.TestClient(g.app) as client:
            with client.websocket_connect("/ws") as ws:
                self.arm(ws)
                ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 8, "req_id": "x"})
                self.pump(ws, 2, until=lambda f: f.get("req_id") == "x", renew=[8])
                self.assertTrue(self.reply("x")["ok"])
                ws.send_json({"cmd": "jog_change", "lease": 8, "stop": [0],
                              "axes": [{"axis": 1, "vel": 5.0}]})
                self.assertTrue(reading.wait(2))
                client.portal.call(end)

        print("at close / after handler", at, "handler", replies, "final", self.writes())
        want = [(j.JC, 1, 0, 5.0), (j.JS, 1, 0)]
        self.assertEqual(at[0], ("terminal", "jog_change", "ended", want))
        self.assertEqual(at[1], want)
        self.assertEqual(self.writes(), want)
        self.assertTrue(replies[0].get("expired"))
```

### B · `test_r690_sl.py`

Die zweite Probe verwendet die vorhandene Softlimit-Fixture und entscheidet
das Verbindungsende im Eventloop, während der Schreibthread den letzten
Servonachweis einholt. Zu diesem Zeitpunkt ist die Freigabe beendet, die
Liste der Jog-Aufrufe leer und `_move_off` noch frei. Danach erhält der
Fake-Controller `(2, 1, 0, 2.0, 1.4)` und die Antwort ist `ok=True`.
Die zweite Kontrolle verhindert schon die Reservierung.

```python
import asyncio
import threading
from unittest.mock import patch

import test_sl_gateway as sl

g = sl.gateway


class LastWitness(sl._SL):
    def test_close_inside_move_off_admission(self):
        self.at(-0.5, 0.0, -1.0)
        self.warm()
        msg = self.receive({"cmd": "jog_change", "lease": 8, "stop": [],
                            "axes": [{"axis": 0, "vel": 5.0}]})
        self.writer.cmd_inflight_msg = msg
        g._cmd_lock = None
        at = []

        async def run():
            loop = asyncio.get_running_loop()
            main = threading.get_ident()
            decided = threading.Event()
            real = g._sl_witness

            def end():
                g._connection_ends(self.writer, "terminal")
                at.append((self.lease(8).state, self.jog_writes(), g._move_off is None))
                decided.set()

            def witness(joint):
                if threading.get_ident() != main:
                    loop.call_soon_threadsafe(end)
                    assert decided.wait(2)
                return real(joint)

            with patch.object(g, "_sl_witness", witness):
                return await g.handle_command(msg, True, self.ck)

        r = asyncio.run(run())
        print("at end", at, "reply", r, "writes", self.jog_writes())
        self.assertEqual(at, [("ended", [], True)])
        self.assertEqual(self.jog_writes(), [])
        self.assertIsNone(g._move_off)
        self.assertFalse(r["ok"])
```

### Kontrollen in getrennten Kopien

Die Hilfsskripte verändern Dateien im aktuellen Verzeichnis. Nur in
Wegwerfkopien von `lcnc-gateway` ausführen. Für A zuerst `python3 ctrl.py post`,
für B darauf zusätzlich `python3 slctrl.py`. Die Änderungen grenzen den
Fehler ein. Für die Umsetzung die Freigabe möglichst am Ende der gesamten
Zulassung jeder durch sie gedeckten Schreibung prüfen.

`ctrl.py` enthält auch die unabhängige Testmutation `drop` für MT-I144.

```python
from pathlib import Path
import sys
p = Path("gateway.py")
s = p.read_text()
if sys.argv[1] == "post":
    a = "        return JOG_HOMING_CHANGED if (_homed_now() is not True) != before_homing else None"
    b = """        if (_homed_now() is not True) != before_homing:
            return JOG_HOMING_CHANGED
        return _lease_write_refusal(lease_key) if lease_key is not None else None"""
elif sys.argv[1] == "drop":
    a = "if client.ending is not None and not _finished_at_disconnect(_wmsg):"
    b = ('if client.ending is not None and (_wmsg.get("cmd") in '
         '("jog_change", "jog_lease_end") or not _finished_at_disconnect(_wmsg)):')
else:
    raise SystemExit(2)
assert s.count(a) == 1
p.write_text(s.replace(a, b))
```

`slctrl.py`

```python
from pathlib import Path
p = Path("gateway.py")
s = p.read_text()
a = """        if not (wit_now.at_rest() and wit_now.pos == p_now):
            return _sl.WAIT_STANDSTILL
        return None"""
b = a.replace("return None", "return _lease_write_refusal(lease_key) if held and lease_key is not None else None")
assert s.count(a) == 1
p.write_text(s.replace(a, b))
```

Mit beiden Kontrollen sind 187 Tests grün. Die Auswahl umfasst
`test_r690.py test_r690_sl.py test_r689.py test_jog_lease_gateway.py test_sl_gateway.py test_admission_fields.py`.
Die drei früheren Proben stehen in [R689](maschinentag.r689.codex-probes.md).

## MT-I144 · Ein Stopp durch den Timer genügt dem Test

In einer frischen Kopie von `259f473d` mit `python3 ctrl.py drop` verwirft
der Worker nach `client.ending` jeden `jog_change` und jedes `jog_lease_end`.
Im Lauf von `TestADecidedEndStartsNoJog` bleibt nur der 1001-Fall rot.
Insbesondere sind die drei unten ausgewählten Fälle trotz verworfenem
Auftrag grün. In zwei davon stoppt die eigene Frist von 500 ms den Jog
innerhalb der 1,5 s Wartezeit. Im Fall mit neuer ID gibt es keine Schreibung.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short \
  test_jog_lease_gateway.py::TestADecidedEndStartsNoJog \
  -k 'terminal_send_outcome or read_during or release_during'
```

Mit der folgenden zusätzlichen Testprüfung werden alle drei am Mutanten
rot. `done` enthält der Reihe nach nur `['jog_cont']`, `[]` und
`['jog_cont']`. Mit unverändertem Produktcode bestehen alle fünf Fälle
der Klasse auch mit der Zusatzprüfung. Für den dauerhaften Test den
Erfolg der Bedingung bereits im Close festhalten und außerhalb des
abbrechbaren Handlers verlangen.

```python
from pathlib import Path
p=Path("test_jog_lease_gateway.py")
s=p.read_text()
a="        self.assertTrue(closed.is_set())"
assert s.count(a)==1
p.write_text(s.replace(a, a+'\n        self.assertTrue(until(done), (code, done, at))'))
```

## Abgleich der D2-Grenze

Aus den vier Zeitfenstern von
`~/claude-work/live-checks/runs-s1/ab-20261216T105906/report.json`
und `~/lcnc-suite-twpm/runlogs/trace.ndjson` für die jeweilige
`action.ended` mit `what=touchoff` und `twp.datum_settled` im Intervall.

| Block | Kopf | `held_ms` in Laufreihenfolge | `twp.datum_settled.ms` |
|---|---|---|---|
| 1 | `c6ecb81d` | 996, 1011 | 52, 53 |
| 2 | `af7b2efa` | 1016, 979 | 52, 50 |
| 3 | `af7b2efa` | 930, 1052 | 52, 53 |
| 4 | `c6ecb81d` | 1018, 1055 | 0, 51 |

Jedes dieser acht Intervalle enthält zwei Koordinatenlesungen. Die
Antwortzeit im Prüfskript umfasst auch den Transport (Maximum dort 1056 ms).
Der erste rote TWP-Lauf mit 1009 ms und 103 ms Wartezeit liegt außerhalb
der acht Vergleichswerte. Im vorhandenen Nachlauf
`20261216T102202Z-live-twp/twp_capture_check.log` an `259f473d`
stehen 991 ms, Zähler 4 → 5 und genau ein `twp.datum_settled`
mit `changed=false` und 52 ms.
