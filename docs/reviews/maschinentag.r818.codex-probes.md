# R818 · Gegenproben zur Statuswahrheit, Stufe 3 · 25. Dezember 2026

Geprüft an `3c3539305808933fb48db21f1c632d63906e1430` in einer isolierten Kopie. Für die Gegenkontrolle diente eine zweite Kopie desselben Stands. Alle Gateway-Proben verwenden die Fake-Bindung. Keine Verbindung zur Maschine oder zur LAN-Sim, kein eigener Browserlauf oder Gate-Lauf.

## Nachprüfung von R817

- Die sieben Gateway-Proben aus [R817](maschinentag.r817.codex-probes.md) liefen durch. Vor dem ersten Bild kamen `pong` und `status_stopped`. Bei belegtem Standardpool lief der Poller weiter. Bei blockierter Werkzeugdatei kam der erste Status nach 51 ms, auch die bereits verbundene Seite erhielt weiter Status. Während der Sperre gab es dort 74 neue Veröffentlichungen. G54 X und Beleg blieben auf 8, auch nach Rückkehr der älteren Lesung. Nach dem vorübergehenden INI-Fehler folgte auf derselben Seite auf `machine_unit_unread` wieder `active`.
- 372 Gateway-Tests und 450 Untertests bestanden. Ausgeführt mit `python3 -m pytest -q -o addopts= test_cycle_reads.py test_status_cycle.py test_status_age.py test_status_runtime.py test_session_policy.py test_side_read.py test_cal_gateway.py test_quiet_send.py test_program_identity.py test_var_file_cache.py test_console_guard.py` in `lcnc-gateway`.
- Vitest bestand alle 80 Fälle aus `src/ws/statusStore.test.ts` und `src/calibrationView.test.ts`. Der neue Browserfall in `e2e/status-truth.spec.ts` wurde gelesen. Die folgenden Zusatzproben prüfen die Bedienentscheidung auf derselben Seite und den vollständigen Einstellungsabruf.

## MT-I302 · Spät empfangen, vor dem Stillstand veröffentlicht

In `lcnc-webui` den folgenden Block an `src/ws/statusValid.test.ts` anhängen. Er nutzt dessen Uhr, sichtbare Epoche, frischen Worker-Empfang und echte Übernahme. Mit `node_modules/.bin/vitest run src/ws/statusValid.test.ts src/ws/statusStore.test.ts` bestanden 99 vorhandene Fälle. Alle drei neuen Fälle schlugen fehl.

Bei beiden Empfangsfolgen blieb die Meldung stehen. Obwohl die letzte Veröffentlichung bei 94 vor der Meldung bei 100 lag, fielen die Antworten wie folgt aus.

| Abfrage nach Übernahme und Blick der Wache | Kopf | Erwartet |
|---|---|---|
| `!!statusStopped.value` | true | true |
| `statusValidNow()` und `statusCurrent.value` | beide true | beide false |
| `pressResets()` | true | false |
| `pressPowersOff()` | false | true |
| `sendRefusal({cmd:"machine_on"})` | null | Ablehnungsgrund |
| `sendRefusal({cmd:"estop"})` | null | null |

Bei ausstehendem Zeichenframe blieb die Folge `statusRun()` ungebrochen. Die fünf Entscheidungen unmittelbar nach der Meldung, nach dem alten Zeichenframe, bei gleicher Zeit, ohne Zeit und nach einer jüngeren Veröffentlichung waren alle wahr. Nur die letzte darf wahr sein. Der Fall ohne Zeit prüft die Rückfallregel gesondert. Die beiden ersten Proben verwenden durchgehend numerische Veröffentlichungszeiten. Geprüft wurde die Richtungswahl und die Sperre der Seite, kein Schreiben auf dem Controller.

```ts
import { handleStatusStopped, statusStopped } from "./statusStore";
import { pressResets, pressPowersOff } from "../machineState";
import { sendRefusal } from "../commandDirection";

it.each(["before", "after"])("R818: a withheld old publication delivered %s the warning stays invalid", order => {
  shown({trip_basis:{t_pub:91}});
  vi.advanceTimersByTime(6000);
  lookAtStatus();
  expect(statusValidNow()).toBe(false);
  const old = () => shown({data:{is_estop:true,is_enabled:false}, trip_basis:{t_pub:94}});
  if (order==="before") old();
  handleStatusStopped({part:"poll_and_serialize",why:"no answer",at:100});
  if (order==="after") old();
  lookAtStatus();
  const result = [!!statusStopped.value, statusValidNow(), statusCurrent.value,
      pressResets(), pressPowersOff(), sendRefusal({cmd:"machine_on"}), sendRefusal({cmd:"estop"})];
  console.log("R818", order, result);
  expect(result).toEqual([true,false,false,false,true,expect.any(String),null]);
  shown({trip_basis:{t_pub:101}});
  expect(statusStopped.value).toBeNull();
  expect(statusValidNow()).toBe(true);
});

it("R818: pending old rAF, equal and absent publication cannot restore a decision", () => {
  shown({trip_basis:{t_pub:94}});
  const n = statusRun();
  got({trip_basis:{t_pub:95}});
  handleStatusStopped({part:"poll_and_serialize",why:"no answer",at:100});
  const decisions=[statusValidNow()];
  const broken=statusRun()!==n;
  frame();
  decisions.push(statusValidNow());
  shown({trip_basis:{t_pub:100}});
  decisions.push(statusValidNow());
  shown();
  decisions.push(statusValidNow());
  shown({trip_basis:{t_pub:101}});
  decisions.push(statusValidNow());
  console.log("R818 pending", broken, decisions);
  expect([broken, ...decisions]).toEqual([true, false, false, false, false, true]);
});
```

In der Kontrollkopie wurden bei `handleStatusStopped` die Folge unterbrochen und `statusCurrent` zurückgenommen. `statusValidNow` und `statusShownCurrent` lieferten bei gesetztem `statusStopped` sofort false. Für Meldungen mit `at` musste `_publishedAfter` eine numerische, strikt jüngere Zeit sehen. Damit bestanden 102/102 Fälle. Für eine Meldung ohne `at` blieb das bisherige Verhalten erhalten.

## MT-I303 · Einstellungsabruf bei belegtem Standardpool

Als `lcnc-gateway/test_r818_page.py` ablegen und dort mit `python3 -m pytest -q -s -o addopts= test_r818_page.py` ausführen. Beide Tests wurden einzeln ausgeführt. Ein fremder Auftrag belegt den einzigen Arbeiter des Standardpools. Er wartet auf ein Ereignis und hält keine Anwendungssperre. Der Socket-Test öffnet die Verbindung direkt, damit der vorgeschaltete HTTP-Abruf die beiden nachfolgenden Fälle nicht verdeckt. Der Zähler für Veröffentlichungen ist `_published.gen`, die Zeiten der empfangenen Bilder stammen aus `ws_worker._drain`.

| Schritt | Kopf | Kontrollkopie |
|---|---|---|
| `GET /settings` vor `app.mount`, Freigabe nach 2,5 s | HTTP 200 nach 2,502 s, erst nach Freigabe | HTTP 200 nach 0,006 s bei belegtem Pool |
| `hello` mit Token und `tab_visibility`, 2,2 s belegt | 51 Statusbilder, weder Schlüssel noch Initialansicht. Antwort mit `conn_key` bei 2,218 s und `settings_init` bei 2,219 s | 51 Statusbilder, Schlüssel und Initialansicht bereits während der Belegung |
| Nach Initialansicht Pool erneut belegt, nur `version += 1`, Freigabe nach 2,5 s | 71 Veröffentlichungen bis zur Freigabe, erstes Bild bei 2,501 s, drei `pong` im 3,1-s-Messfenster | 70 Veröffentlichungen, erste Bilder bei 0,033 / 0,068 / 0,102 s, fortlaufend auch im Prüfintervall |

Im dritten Schritt bleibt der Inhalt der Einstellungen gleich. Schon die Versionsprüfung erzwingt die erneute Lesung. Ein `settings_changed` wird bei gleichem Inhalt nicht erwartet. Die Prüfung fordert ein Statusbild im Inneren des blockierten Zeitraums, um ein anfangs bereits unterwegs gewesenes Bild auszuschließen.

```python
from concurrent.futures import ThreadPoolExecutor
import asyncio,threading,time
from test_cycle_reads import gateway as g,a_loaded_machine,ws_worker
from unittest.mock import patch

def test_page():
    gate=threading.Event()
    busy=threading.Event()
    def occupy():
        busy.set()
        gate.wait(16)
    def fill():
        loop=asyncio.get_running_loop()
        pool=ThreadPoolExecutor(1)
        loop.set_default_executor(pool)
        pool.submit(occupy)
    def check(f):
        return f.get("type") in ("status","status_delta")
    with a_loaded_machine(), ws_worker.TestClient(g.app) as app, patch.object(g._settings_store,'version',g._settings_store.version):
        app.portal.call(fill)
        assert busy.wait(1)
        with app.websocket_connect('/ws') as ws:
            try:
                def hello():
                    ws.send_json({"cmd":"hello","session":"r818","device_token":"e"*32,"resume_armed":False})
                    ws.send_json({"cmd":"tab_visibility","hidden":False,"epoch":1})
                hello()
                start=time.monotonic()
                a=ws_worker._drain(ws,2.2)
                print('R818 open',len([f for _,f in a if check(f)]),'status',set(f.get('type') for _,f in a), [bool(f.get('conn_key')) for _,f in a if f.get('type')=='reply'])
                gate.set()
                b=ws_worker._drain(ws,1)
                print('R818 free',[(round(t-start,3),f.get('type'),bool(f.get('conn_key'))) for t,f in b if f.get('type') in ('reply','settings_init')])
                assert any(f.get('type')=='settings_init' for t,f in b+a)
                gate.clear()
                busy.clear()
                app.portal.call(fill)
                assert busy.wait(1)
                before=g._published.gen
                start=time.monotonic()
                g._settings_store.version+=1
                step=[]
                def release():
                    step.append(g._published.gen-before)
                    gate.set()
                threading.Timer(2.5,release).start()
                c=ws_worker._drain(ws,3.1)
                times=[round(t-start,3) for t,f in c if check(f)]
                print('R818 reconcile',step,'frames at',times[:8],'heartbeat replies',sum(f.get('type')=='pong' for _,f in c))
                assert any(.4<t<2.3 for t in times)
            finally:
                gate.set()

def test_before_mount():
    gate=threading.Event()
    busy=threading.Event()
    def occupy():
        busy.set()
        gate.wait(8)
    def fill():
        loop=asyncio.get_running_loop()
        pool=ThreadPoolExecutor(1)
        loop.set_default_executor(pool)
        pool.submit(occupy)
    with a_loaded_machine(), ws_worker.TestClient(g.app) as app:
        app.portal.call(fill)
        assert busy.wait(1)
        timer=threading.Timer(2.5,gate.set)
        timer.start()
        try:
            start=time.monotonic()
            r=app.get('/settings',headers={'X-Device-Token':'e'*32})
            print('R818 fetchSettings',r.status_code,round(time.monotonic()-start,3),'gate open',gate.is_set())
            assert r.status_code == 200 and not gate.is_set()
        finally:
            timer.cancel()
            gate.set()
```

In der Kontrollkopie liefen ausschließlich die vier Aufrufe in `gateway.py:11293,11310,11896,23199` über `asyncio.get_running_loop().run_in_executor(_page_pool, …)` anstelle von `asyncio.to_thread(…)`. Beide Proben bestanden. Das isoliert die Abhängigkeit vom Standardpool. Es belegt weder die Dauer eines echten Dateizugriffs noch das Verhalten bei gehaltener Store-Sperre. Die optionale Migration lokaler Einstellungen ist in diesen Proben nicht enthalten.
