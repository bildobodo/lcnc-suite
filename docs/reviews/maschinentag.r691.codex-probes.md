# R691 · Scharfschaltung beim Schreiben nach dem Heartbeat-Timeout

16. Dezember 2026. Lokale Gegenproben mit den TestClients und der
Fake-Bindung des jeweiligen Stands. Die Ausgänge protokollieren nur
die Aufrufe von `_hal_write` und `cmd.feedrate`. Keine Maschine und
keine LAN-Sim beteiligt.

## MT691-01 · Befund für Stufe 3

Der Test schaltet eine Verbindung scharf und lässt den echten Worker
den Auftrag übernehmen. Die Seite sendet dann keine Heartbeats mehr,
der simulierte HAL-Reader bleibt aktuell. Die Probe verändert weder die
3-s-Frist noch die letzte Heartbeat-Zeit noch `client.armed`. Erst wenn
die Statusschleife die Scharfschaltung aufgehoben hat, sendet die Seite
wieder einen Heartbeat. Das hält die Verbindung offen und schaltet sie
nicht erneut scharf.

- `lock` hält die Befehlssperre, bis der Auftrag mit `armed=True` an
  `handle_command` übergeben wurde und die Statusschleife entwaffnet hat.
- `inside` hält den Auftrag nach dem Erwerb der Sperre unmittelbar vor
  dem Aufruf von `_admitted_hal_write` bzw. `_cmd_blocking` an. Anschließend
  laufen die echten Prüfungen und der Schreibthread. Diesen Versuch gibt
  es nur am Prüfkopf. Auf der Basis fehlt `_admitted_hal_write`.
- `control` gibt die Sperre bei bestehender Scharfschaltung frei. Beide
  Kontrollen schreiben auf beiden Ständen jeweils genau einmal.

| Stand | Kanal und Fall | Beobachtetes Alter des letzten Heartbeats beim Erkennen der Entwaffnung | Aufruf mit `armed=False`, `ending=None` |
|---|---|---:|---|
| `c6ecb81d` | HAL lock | 3,020 s | `compensation_method=1` |
| `c6ecb81d` | NML lock | 3,022 s | `feedrate(0.8)` |
| `3cb54128` | HAL lock | 3,025 s | `compensation_method=1` |
| `3cb54128` | NML lock | 3,030 s | `feedrate(0.8)` |
| `3cb54128` | HAL inside | 3,024 s | `compensation_method=1` |
| `3cb54128` | NML inside | 3,037 s | `feedrate(0.8)` |

In allen sechs Zeilen meldet der Handler `ok=True`. Der Test verlangt
als künftiges Verhalten eine Ablehnung ohne Schreibung und ist deshalb
rot. Das Warten auf die Sperre reproduziert den älteren Fehler. Die
beiden weiteren Fälle zeigen, warum die Prüfung allein beim Eintritt
in die Sperre zu früh wäre. Die Sekundenwerte belegen die Reihenfolge
und dienen keiner Leistungsmessung.

## Wiederholung

Den Block in einer temporären Kopie des jeweiligen Stands unter
`lcnc-gateway/test_r691_real.py` ablegen. Aus `lcnc-gateway` mit der
Python-Umgebung des Gateways ausführen.

```sh
# c6ecb81d
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r691_real.py -k 'not inside'
# 3cb54128
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r691_real.py
```

```python
import asyncio
import threading
import time
from unittest.mock import patch
import test_jog_lease_gateway as j

g = j.gateway


class ArmAtWrite(j._Ws):
    def fresh_reader(self):
        super().fresh_reader()
        self.bridge._reader_state[0].update(z_eoffset_enable=False, emc_enable_in=True)

    def trial(self, channel, when):
        sent, dispatch, results = [], [], []
        arrived, go, finished = (threading.Event() for _ in range(3))
        msg = ({"cmd": "set_feed_override", "scale": .8} if channel == "NML"
               else {"cmd": "set_compensation_method", "method": 1})
        real = self.real_handle
        original = getattr(g, "_admitted_hal_write", None) if channel == "HAL" else g._cmd_blocking

        def client():
            c, = g._clients.values()
            return c

        def record(value):
            c = client()
            sent.append((value, c.armed, c.ending, c.cmd_inflight))
            return True

        async def dispatching(m, armed, conn_key=None):
            if m["cmd"] != msg["cmd"]:
                return await real(m, armed, conn_key)
            dispatch.append(armed)
            if when != "inside":
                arrived.set()
            res = await real(m, armed, conn_key)
            results.append(res)
            finished.set()
            return res

        async def delayed(*a, **kw):
            arrived.set()
            assert await asyncio.to_thread(go.wait, 9)
            return await original(*a, **kw)

        async def age():
            c = client()
            self.assertTrue(c.armed)
            self.assertEqual(c.cmd_inflight, msg["cmd"])
            self.assertTrue(g._get_cmd_lock().locked())
            self.assertEqual(g._HB_STALL_SEC, 3.0)
            for _ in range(600):
                self.fresh_reader()
                if not c.armed:
                    self.assertIsNone(c.ending)
                    self.assertFalse(sent)
                    print("disarm", round(time.monotonic() - c.last_hb_mono, 3), "s")
                    return
                await asyncio.sleep(.01)
            self.fail("no disarm")

        self.cmd.feedrate = record
        g.handle_command = dispatching
        self.enterContext(patch.object(g, "_hal_write", record))
        self.enterContext(patch.object(g._hal_bridge, "reader_current", lambda: self.bridge._reader_state))
        if when == "inside":
            self.enterContext(patch.object(g, "_admitted_hal_write" if channel == "HAL" else "_cmd_blocking", delayed))
        with j.TestClient(g.app) as app:
            with app.websocket_connect("/ws") as ws:
                self.arm(ws)
                lock = app.portal.call(g._get_cmd_lock)
                if when != "inside":
                    app.portal.call(lock.acquire)
                try:
                    ws.send_json(msg)
                    self.assertTrue(arrived.wait(2), results)
                    if when != "control":
                        app.portal.call(age)
                        ws.send_json({"cmd": "heartbeat"})
                finally:
                    if when != "inside":
                        app.portal.call(lock.release)
                    go.set()
                self.assertTrue(finished.wait(3))
        print(channel, when, "dispatch", dispatch, "at write", sent, "result", results)
        self.assertEqual(dispatch, [True])
        if when == "control":
            self.assertTrue(results[0]["ok"])
            self.assertEqual(len(sent), 1)
            self.assertTrue(sent[0][1])
        else:
            self.assertEqual(sent, [])
            self.assertFalse(results[0]["ok"])

    def test_hal_control(self):
        self.trial("HAL", "control")

    def test_nml_control(self):
        self.trial("NML", "control")

    def test_hal_lock(self):
        self.trial("HAL", "lock")

    def test_nml_lock(self):
        self.trial("NML", "lock")

    def test_hal_inside(self):
        self.trial("HAL", "inside")

    def test_nml_inside(self):
        self.trial("NML", "inside")
```

## Nachprüfung der Änderungen aus R690

Die Auswahl am unveränderten Produktcode von `3cb54128` ergibt
273 bestandene Tests und 22 bestandene Untertests. Die ersten sechs
Dateien stammen aus den Belegen zu R687 bis R690.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= --tb=short \
  test_r687.py test_xyz687.py test_r688.py test_r689.py test_r690.py test_r690_sl.py \
  test_admission_fields.py test_ws_lifecycle.py test_ws_command_worker.py \
  test_jog_lease_gateway.py test_sl_gateway.py test_device_profiles.py
```

In einer separaten Kopie mit der [Mutation `drop` aus R690](maschinentag.r690.codex-probes.md)
scheitern beide eingereihten Wechsel, der spät eintreffende Wechsel und
das Loslassen jeweils am fehlenden Handlernachweis. Der reine
Verlängerungsfall bleibt grün. Bei 1011 sind die Stopps durch den
Timer weiterhin zu sehen, können aber die fehlende Ausführung des
Auftrags nicht mehr verdecken.
