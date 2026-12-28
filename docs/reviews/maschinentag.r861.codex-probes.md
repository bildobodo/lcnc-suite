# R861 · Statusbild nach dem Lesen der Werkzeugdaten

Verglichen wurden `faf9065e` und `0c344ca4`. In zwei temporären Exporten lief dieselbe neue `test_ws_command_worker.py` mit der Fake-Bindung. In der Negativkontrolle wurde nur `gateway.py` durch die Datei aus `faf9065e` ersetzt.

## Arm und Disarm

`python -m pytest -q test_ws_command_worker.py::TestAFrameSaysTheArmAsItIs` aus `lcnc-gateway/`. Am neuen Kopf zusätzlich `test_ws_command_worker.py::TestSlowHandlerKeepsHeartbeats`.

| Prüfung | `faf9065e` | `0c344ca4` |
|---|---|---|
| Drei Bilder nach Arm | falsch, wahr, wahr | wahr, wahr, wahr |
| Drei Bilder nach Disarm | wahr, falsch, falsch | falsch, falsch, falsch |
| Warten zwischen Aufbau und Versand | Wächter findet `await _tm_read.read(...)` | Wächter grün |
| Langsamer Handler mit Herzschlägen | nicht erneut ausgeführt | grün |

Die drei Negativkontrollen schlugen erwartungsgemäß an. Am neuen Kopf bestanden alle vier Tests in 4,50 s.

## Q861-2 · Wechsel während des Lesens

Die Zusatzprobe setzt beim Verbindungsaufbau eine bekannte Sichtbarkeitsepoche. Beim ersten Werkzeuglesen simuliert sie den Wechsel von Epoche 17 auf 18 und ändert zwei markierte Buchungswerte. Sie benutzt die echte Versandschleife und liest am Test-WebSocket. Die beiden Ersatzfunktionen prüfen den Zeitpunkt der Übernahme ins Bild. Sie bilden keine fachlichen Buchungsvorgänge nach.

Jedes Tripel enthält den Werkzeugsetzer-Marker, den Antast-Marker und die empfangene Sichtbarkeitsepoche. `None` bedeutet, dass das Bild keine gültige Epoche mitgibt.

| Stand | Erstes Bild | Folgebild |
|---|---|---|
| `faf9065e` | `(1, 1, 17)` | `(2, 2, 18)` |
| `0c344ca4` | `(2, 2, None)` | `(2, 2, 18)` |

Zum Nachstellen in den beiden Exporten als `lcnc-gateway/test_r861.py` mit `python -m pytest -q -s test_r861.py` aus diesem Verzeichnis ausführen.

```python
import asyncio
from unittest.mock import patch
import test_ws_command_worker as w

g = w.gateway

def test_versions():
    state = {"v": 1}
    end, real = g._end_idle_rest, g._ToolMetaRead.read

    def wake():
        c = next(iter(g._clients.values()))
        c.vis_epoch, c.show_cycle = 17, -1
        end()

    async def change(self, *a, **kw):
        if state["v"] == 1:
            await asyncio.sleep(0)
            c = next(iter(g._clients.values()))
            c.vis_epoch, c.show_cycle = 18, g._poll_cycle
            state["v"] = 2
        return await real(self, *a, **kw)

    with w._Harness(), patch.object(g, "_end_idle_rest", wake), \
         patch.object(g._ToolMetaRead, "read", change), \
         patch.object(g, "_ts_booking_for", lambda c: {"v": state["v"]}), \
         patch.object(g, "_probe_state_for", lambda c: {"test_probe": state["v"]}), \
         w.TestClient(g.app) as client, client.websocket_connect("/ws") as ws:
        seen = []
        def collect(f):
            if f.get("type") in {"status", "status_delta"}:
                seen.append((f["toolsetter_booking"]["v"], f["test_probe"], f.get("vis_epoch")))
            return len(seen) >= 2
        w._drain(ws, 3, 0.5, stop=collect)
        print("R861", seen)
        assert seen[0] == (2, 2, None)
        assert seen[1][:2] == (2, 2)
```
