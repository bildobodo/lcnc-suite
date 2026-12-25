# R819 · Gegenproben zur Statuswahrheit, Stufe 3 · 25. Dezember 2026

Stand `ea0093f541cfba2be5606e543001eaf5f6f3a743`, in einer eigenen Kopie mit Fake-LinuxCNC und temporärer Einstellungsdatei. Kein eigener Browser-, VM- oder Gate-Lauf.

## Nachprüfung von R818

- Die drei [R818-Fälle zur Bedienung](maschinentag.r818.codex-probes.md) liefen mit den Hilfen der aktuellen `statusValid.test.ts` erneut grün. Zusammen mit `ws/statusValid`, `ws/statusStore`, `codeGlide`, `settingsMigration`, `commandDirection` und `machineState` bestanden 133 Vitest-Fälle.
- Die beiden unveränderten R818-Proben aus `test_r818_page.py` und die Module `test_cycle_reads`, `test_settings_reconcile`, `test_settings_store`, `test_status_cycle`, `test_status_age` bestanden mit 132 Tests und 407 Untertests.
- Bei belegtem Standardpool antwortete `GET /settings` nach 1 ms. In 2,2 s kamen 51 Statusbilder, die Antwort mit `conn_key` und `settings_init`. Bei erneut belegtem Pool und geänderter Version kamen die ersten Bilder nach 36, 68 und 102 ms. In 2,5 s wurden 72 neue Statusbilder veröffentlicht.
- Der neue Pooltest im Paket belegt auch die abgelehnten Speicherversuche. Vor dem Mount fehlt die für `features` nötige freigeschaltete Verbindung. Die Kamera-Nacharbeit nach einer erfolgreichen Änderung der Funktionsschalter ist ein anderer Fall.

## MT-I304 · Zwei Speicherungen und die Kalibrierungslesung

In `lcnc-gateway` als `test_r819_writes.py` ablegen und mit `python3 -m pytest -q -s -o addopts= test_r819_writes.py` starten. Beide PUTs laufen über die HTTP-Routen für ein gespeichertes Gerät. Nach einer Veröffentlichung folgen sie im Abstand von rund einer Millisekunde. Nur der zweite Aufruf von `atomic_write_bytes` für die temporäre Datei wartet 2,5 s. Die Probe setzt weder die Store-Version noch die Sperre von Hand. Der Standardpool ist frei. Ein separater Thread fragt nach 450 ms den Event-Loop nach einem Callback und schickt einen Heartbeat.

| Beobachtung | Kopf | Kontrolle mit konstantem Kalibrierungsdatensatz |
|---|---:|---:|
| Beide PUTs | 200, 200 | 200, 200 |
| Store-Version am ersten und zweiten Dateizugriff | 2, 3 | 2, 3 |
| Neue Veröffentlichungen während des zweiten Dateizugriffs | 0 | 72 |
| Wartezeit des Callbacks | 2,049 s | unter 1 ms |
| Zeitpunkt von `pong` ab Beginn des zweiten Dateizugriffs | 2,505 s | 0,451 s |
| Empfangene Statusbilder von 0,25 bis 2,25 s | 0 | 0 |
| Testurteil | rot | grün |

Der Aufrufstapel im Event-Loop während der Sperre war `_status_poller` (3327) → `_cal_decide` (14073) → `_cal_base_rev` (13904) → `_cal_record` (13890) → Testinstrumentierung `link_fixture.noted` → `SettingsStore.calibration` (611, `with self._lock`). Die erste Speicherung ändert die Version und damit den Schlüssel von `_cal_record_read`. Die zweite hält die Sperre beim Schreiben.

Nur in der Kontrolle liefert `store.calibration` direkt den zu Beginn gelesenen Datensatz. Die beiden Geräteabschnitte verändern ihn nicht. Diese Kontrolle trennt den Stillstand des Event-Loops vom Warten des einzelnen Statusversands. Sie ist kein Vorschlag, eine alte Kalibrierung nach einer tatsächlichen Kalibrieränderung weiterzuverwenden.

```python
import asyncio, sys, threading, time, traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest
from unittest.mock import patch
import settings_store as ss
from test_cycle_reads import gateway as g, a_loaded_machine, ws_worker


@pytest.mark.parametrize("snap", [False, True])
def test_writes(tmp_path, snap):
    token = "e" * 32
    path = tmp_path / "r819.json"
    store = ss.SettingsStore(path, g._current_ini_path)
    with a_loaded_machine(), patch.object(g, "_settings_store", store), ws_worker.TestClient(g.app) as app:
        device = store.save_device(ss.token_hash(token), "test", None)
        with app.websocket_connect("/ws") as ws:
            ws.send_json({"cmd": "hello", "session": "r819", "device_token": token, "resume_armed": False})
            ws.send_json({"cmd": "tab_visibility", "hidden": False, "epoch": 1})
            a = ws_worker._drain(ws, 1.0)
            init = next(f for _, f in a if f.get("type") == "settings_init")
            assert init["device"]["id"] == device
            loop = app.portal.call(asyncio.get_running_loop)
            if snap:
                # Only device sections change in this experiment.
                record = store.calibration()
                store.calibration = lambda ini=None: record
            real = ss.atomic_write_bytes
            stamps, late, counts = [], [], []

            def disk(filename, data):
                if str(filename) == str(path):
                    stamps.append((time.monotonic(), store.version))
                    if len(stamps) == 2:
                        seq = g._published.gen

                        def look():
                            for frame in sys._current_frames().values():
                                stack = traceback.extract_stack(frame)
                                if any(f.name == "run_forever" for f in stack):
                                    print(
                                        "R819 stack",
                                        [(Path(f.filename).name, f.lineno, f.name) for f in stack[-9:]],
                                        flush=True,
                                    )
                            asked = time.monotonic()
                            loop.call_soon_threadsafe(
                                lambda: late.append(round(time.monotonic() - asked, 3))
                            )
                            ws.send_json({"cmd": "heartbeat"})

                        threading.Timer(0.45, look).start()
                        time.sleep(2.5)
                        counts.append(g._published.gen - seq)
                return real(filename, data)

            def put(section):
                return app.put(
                    "/settings/" + section,
                    headers={"X-Device-Token": token},
                    json={"data": {}, "base_rev": init["revs"].get(section, 0)},
                )

            with patch.object(ss, "atomic_write_bytes", disk):
                with ThreadPoolExecutor(1) as th:

                    def save_pair():
                        gen = g._published.gen
                        until = time.monotonic() + 1
                        while gen == g._published.gen and time.monotonic() < until:
                            time.sleep(0.0005)
                        return put("viewer"), put("display")

                    sent = th.submit(save_pair)
                    c = ws_worker._drain(ws, 3.0, hb_every=0)
                    a, b = sent.result()
                mid = [f.get("type") for t, f in c if 0.25 < t - stamps[1][0] < 2.25]
                pong = [round(t - stamps[1][0], 3) for t, f in c if f.get("type") == "pong"]
                print(
                    "R819 snap",
                    snap,
                    "pong at",
                    pong,
                    "status",
                    sum(k in ("status", "status_delta") for k in mid),
                )
                print("R819 puts", a.status_code, b.status_code, a.text, b.text)
                print(
                    "R819 times",
                    [(round(t - stamps[0][0], 4), v) for t, v in stamps],
                    "gen during write",
                    counts,
                    "loop delay",
                    late,
                )
                assert a.status_code == b.status_code == 200
                assert len(stamps) == 2 and stamps[1][1] == stamps[0][1] + 1
                assert late and late[0] < 0.4 and counts[0] > 5
```

## MT-I305 · Auswertung des Gleit-Tests

Als `judge.cjs` in `lcnc-webui` mit `node judge.cjs` ausführen. Der Ausschnitt aus der Spec läuft mit synthetischen Messreihen. Es geht um die Aussagekraft der Prüfung. Ein Sprung in der tatsächlichen Oberfläche wurde hier nicht beobachtet.

Bei 25,5 px Zeilenhöhe wird ein Sprung um 26 px in 16 ms rot. Bei einer Lücke von 50 ms bleiben sowohl 26 als auch 78 px grün. Ausgerechnet das einzige Paar mit Bewegung wird übersprungen. Die 83 gezählten Paare danach zeigen ausschließlich das ruhende Bild. Die alte Prüfung erfasste auch den 78-px-Fehler. Der Fall ohne jede Bewegung war schon vorher grün.

```js
const ts = require("typescript"), fs = require("fs"), assert = require("node:assert/strict");
const src = fs.readFileSync("e2e/sim-panel.viewer.spec.ts","utf8");
const start = src.indexOf("  const at = frames.findIndex(f => f.moved);", src.indexOf('test("a moved window keeps'));
const body = src.slice(start,src.indexOf("\n});",start));
assert.ok(start > 0 && body.includes("judged"));
const check = new Function("frames","y0","rowH","GLIDE","expect",
  ts.transpile(body+"\nreturn judged;",{target:ts.ScriptTarget.ES2022}));
const expect = v => ({toBeGreaterThan:x=>assert(v>x),toBeLessThan:x=>assert(v<x)});
for (const [dt,dy] of [[16,26],[50,26],[50,78],[50,0]]) {
  const f=Array.from({length:90},(_,i)=>({moved:i>=5,t:i*16+(i>5?dt-16:0),y:i>5?140-dy:140}));
  try {console.log(dt,dy,'count',check(f,140,25.5,{stepMs:60},expect))} catch(e){console.log(dt,dy,"RED",e.message)}
}
```
