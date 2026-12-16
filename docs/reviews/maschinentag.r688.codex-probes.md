# R688 · HAL-Ausgabe beim serverseitigen Ende der Verbindung

16. Dezember 2026, `fix/admission-fields` an `514be219`. Drei getrennte
Kopien des Git-Archivs. Der WebSocket-TestClient, die Fake-Bindung und
der Reader aus den Gateway-Tests laufen lokal. `_hal_write` protokolliert
lediglich die Nutzdaten. Keine VM und keine Maschine.

## Was die Probe misst

Der Worker verarbeitet einen Methodenwechsel. Das veröffentlichte Bild
sowie die Reader- und STAT-Daten lassen ihn zu. Nach dem positiven
Ergebnis der echten Klassenprüfung hält die Probe den Schreibthread an.
Die letzte Prüfung des Abbruchzeichens steht noch aus.

- Bei **1001** bekommt die laufende Endpoint-Task wie in
  `test_ws_lifecycle.py` ein Cancel. Der Endpoint sendet `server_shutdown`
  und ruft `close` auf.
- Bei **1011** ruft die Probe den echten Abschlusshelfer
  `_end_ws_connection` mit dem Grund eines ausgefallenen Statusversands
  auf. Ein Transportfehler wird hier vorausgesetzt. Der Helfer hat beim
  Aufruf von `close` bereits `client.ending` gesetzt.
- **Ein Befehl.** Der Wrapper gibt den Thread erst nach der Rückkehr der
  echten `WebSocket.close`-Methode frei. Er wartet begrenzt, bis der
  Thread die Prüfung und gegebenenfalls den Aufruf von `_hal_write`
  beendet hat. Das belegt die Reihenfolge im Gateway. Es sagt nichts
  darüber aus, wann der Client den Close-Frame empfangen hat.
- **Zwei Befehle.** Vor dem Abbruch liegt Methode 2 nachweislich in der
  Queue. Der Wrapper gibt den ersten Thread beim Eintritt in `close`
  frei und lässt den Eventloop bis zum Ende des zweiten Threadaufrufs
  oder für höchstens 100 ms weiterlaufen. So wird ein wartender
  Verbindungsabbau nachgebildet.

## Ergebnisse

Die Zahlen sind die Methoden in der Reihenfolge am HAL-Ausgang.
Bei allen vier Fällen soll er leer bleiben.

| Verbindungsende | `514be219` | Nur laufenden Befehl früh markieren | Auch neue Zeichen an das Ende binden |
| --- | --- | --- | --- |
| 1001 nach Close | 1 | leer | leer |
| 1011 nach Close | 1 | leer | leer |
| 1001 während Close, zwei Befehle | 1, 2 | 2 | leer |
| 1011 während Close, zwei Befehle | 1, 2 | 2 | leer |

Der Worker legt für jeden Auftrag ein eigenes Event an. Ein einmal
gesetztes Event des ersten Auftrags schützt den zweiten daher nicht.
Die Kontrollvarianten untersuchen nur die beiden Einstiegspunkte
und das neue Zeichen für den HAL-Pfad. Die Verteilung von Stopps,
das Verhalten anderer Befehlsklassen sowie die Dauer eines realen
Netzwerkabschlusses sind keine Aussage dieser vier Fälle.

## Wiederholen

Wie in den [R687-Proben](maschinentag.r687.codex-probes.md) mit
`git archive`, diesmal an `514be219`. Den folgenden Block als
`test_r688.py` in `lcnc-gateway` der Kopie ablegen und dort mit dem
Gateway-venv ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r688.py
```

```python
import asyncio
from concurrent import futures
from threading import Event
from unittest import TestCase
from unittest.mock import patch

import test_ws_command_worker as w
from test_command_dispatch import _payload
from test_button_gates import controller_reads
from reader_fixture import ReaderStandIn

g = w.gateway


def endpoint():
    for task in asyncio.all_tasks():
        co = task.get_coro()
        while co is not None:
            if getattr(co, "__name__", "") == "ws_endpoint":
                return task
            co = getattr(co, "cr_await", None)
    raise AssertionError("endpoint missing")


class End(TestCase):
    def check_end(self, mode, queued):
        entered, release, ended = Event(), Event(), Event()
        second = Event()
        sent, seen = [], []
        call, close = g._admitted_hal_call, g.WebSocket.close

        gate_check, dispatch = g._controller_gate_refusal, g.handle_command

        def held(gate, armed):
            assert gate == "probe" and armed
            result = gate_check(gate, armed)
            assert result is None, result
            entered.set()
            return result if release.wait(6) else "timed out"

        def observe(*args, **kw):
            try:
                return call(*args, **kw)
            finally:
                ended.set()
                if args[1]["compensation_method"] == 2:
                    second.set()

        async def handler(msg, armed, conn_key=None):
            with patch.object(g, "_shared_status", _payload(axis_mask=7)):
                return await dispatch(msg, armed, conn_key)

        async def at_close(ws, code=1000, **kw):
            if not queued:
                await close(ws, code=code, **kw)
            if code == mode and not release.is_set():
                c, = g._clients.values()
                seen.append((code, c.cmd_abort_sign.is_set()))
                release.set()
                seen.append(ended.wait(2))
                if queued:
                    await asyncio.to_thread(second.wait, 0.1)
            if queued:
                await close(ws, code=code, **kw)

        async def start_end():
            task = endpoint()
            for _ in range(200):
                c, = g._clients.values()
                if c.cmd_queue.qsize() == int(queued):
                    break
                await asyncio.sleep(.001)
            self.assertEqual(c.cmd_queue.qsize(), int(queued))
            if mode == 1001:
                task.cancel()
            else:
                (cid, c), = g._clients.items()
                await g._end_ws_connection(c.ws, c, cid, task, "status send delivered nothing")

        with w._Harness() as h, patch.object(g.WebSocket, "close", at_close), \
                patch.object(g, "_admitted_hal_call", observe), \
                patch.object(g, "_controller_gate_refusal", held), \
                patch.object(g, "_hal_write", lambda req: sent.append(req) or True):
            controller_reads(g.current_link().stat, axis_mask=7)
            ReaderStandIn(self, g, {"z_eoffset_enable": False})
            g.handle_command = handler
            with w.TestClient(g.app) as client:
                try:
                    with client.websocket_connect("/ws") as ws:
                        w._arm(ws)
                        ws.send_json({"cmd": "set_compensation_method", "method": 1})
                        self.assertTrue(entered.wait(4))
                        if queued:
                            ws.send_json({"cmd": "set_compensation_method", "method": 2})
                        client.portal.call(start_end)
                        self.assertTrue(h.wait_tag("ws.disconnect", 4.0))
                except (asyncio.CancelledError, futures.CancelledError):
                    pass
            print("queued", queued, "close, sign, ended", seen, "HAL", sent)
            self.assertTrue(h.tags("ws.disconnect"))
            self.assertEqual(len(seen), 2)
            self.assertTrue(seen[-1])
            self.assertEqual(sent, [])

    def test_shutdown(self):
        self.check_end(1001, False)

    def test_terminal(self):
        self.check_end(1011, False)

    def test_shutdown_queue(self):
        self.check_end(1001, True)

    def test_terminal_queue(self):
        self.check_end(1011, True)
```

## Kontrollen

Jeweils in einer frischen Testkopie den folgenden Block als
`ctrl.py` mit `python3 ctrl.py early` bzw. `python3 ctrl.py both` im
Gateway-Verzeichnis ausführen und die Proben wiederholen. Das sind
lokale Kontrolländerungen zur Eingrenzung des Befunds.

```python
from pathlib import Path
import sys
p = Path("gateway.py")
s = p.read_text()
def before(line, prefix):
    global s
    assert s.count(line) == 1
    s = s.replace(line, prefix + "\n" + line)
before('    if client.ending is None:\n        client.ending = why',
       '    if not _finished_at_disconnect(client.cmd_inflight_msg):\n        _sign_abort(client)')
before('            _set_phase(f"ws_endpoint.cancelled client#{client_id}")',
       '            client.ending = "shutdown"\n            if not _finished_at_disconnect(client.cmd_inflight_msg):\n                _sign_abort(client)')
if sys.argv[1] == "both":
    before('                _wctx.run(_cmd_abort_sign.set, _wsign)',
           '                if client.ending is not None or _shutting_down:\n                    _wsign.set()')
p.write_text(s)
```
