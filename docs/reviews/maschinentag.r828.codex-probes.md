# R828 · Surface Map · Gegenproben am zweiten Halt · 26. Dezember 2026

Kandidat `7193b409724215a11f214ecd80b1e6a380864943`, separate Kopie. Die Proben benutzen die Fake-Bindung und den Code des Kandidaten. BURST verwendet den echten Empfangsweg ab `HalBridge._reader_dispatch`, WORD die vorhandene Auswertung der NGC-Blöcke. Es gab keine Maschinenbewegung.

## Befunde

| Fall | Eingabe | Ergebnis |
|---|---|---|
| BURST, Kontrolle | Letzte drei Werte −0,40 / −0,40 / −0,40 bei 0,3464 / 0,4118 / 0,4118 s | Freigabewort und Resume wie erwartet |
| BURST, Bewegung | −0,40 / −0,45 / −0,40 bei 0,3483 / 0,4428 / 0,4428 s | Resume sofort trotz Abweichung um 0,05 |
| BURST, unbekannt | −0,40 / fehlender Z-Wert / −0,40 bei 0,3490 / 0,4196 / 0,4196 s | Resume sofort trotz unterbrochener Messfolge |
| MIXED | Im Schreibthread kommt beim Prüfen des Belegs Z = −0,40 und beim Prüfen des Worts Z = −0,45. Das Wort bleibt gleich. | Zwei Zugriffe, `ok=True`, Resume. Die zweite Messung wird nur auf das Wort geprüft. |
| WORD | Nach geschriebenem Wort wechselt Z von −0,40 auf −0,45 und bleibt dort. | Gateway verweigert mit `Compensation not steady just now — try again`. Es sendet kein Resume. Das ungerade Wort bleibt gesetzt. Mit diesen Pins lässt Block 556 ein fremdes Weiter durch, Protokoll `['halt', 'halt']` ohne Abbruch. |

Die Zeiten sind Ankunftszeiten relativ zum ersten Bild, auf vier Nachkommastellen gerundet. Die beiden letzten Bilder laufen wie zwei bereits gepufferte Zeilen im selben Durchgang der Ereignisschleife durch den Dispatcher. Ihr Abstand zum vorherigen Bild bleibt unter 0,15 s. Ein deutlicher Ausschlag oder ein ungelesenes Z muss gleichwohl die 0,3 s Ruhe neu beginnen lassen. Die Proben erzwingen die Reihenfolge. Sie messen keine Häufigkeit auf der VM.

## Wiederholung

Den Python-Block in der separaten Kopie als `lcnc-gateway/test_r828.py` ablegen. Für die Wiederholung der alten Fälle den Python-Block aus [R827](maschinentag.r827.codex-probes.md) als `test_r827.py` daneben ablegen. Nur in `TestIni.test_r827_nofile` die Zeile `calls = self._hal_calls()` durch diese drei Zeilen ersetzen, wie im neuen `test_admission_fields.py` für den echten INI-Pfad.

```python
            cached_lookup = g._hal_pin_vars
            calls = self._hal_calls()
            self.enterContext(patch.object(g, "_hal_pin_vars", cached_lookup))
```

Der neue Helfer `_hal_calls` setzt selbst die INI-Zusage auf wahr. Ohne diese Anpassung sah die alte Probe im ersten Durchgang die Zusage des Testhelfers. Mit der echten Abfrage verweigert der Kandidat korrekt. Die alte DRAIN-Probe betraf den inzwischen berichtigten Bericht. Für die alte Lücke von 0,24 s ist jetzt der unveränderte Kandidatentest `test_a_hole_in_what_is_seen_after_the_proof_goes_nowhere` maßgeblich. Er hält die Ankunftszeit fest, während der Beobachter weiterläuft.

```sh
cd lcnc-gateway
python3 -m pytest -s -q -o addopts= test_r828.py test_r827.py -k 'test_r828_ or (test_r827_ and not test_r827_end and not test_r827_gap)'
```

Einschließlich Kontrollen und Wiederholungen waren vier Proben rot und acht grün. Die vier roten Fälle sind BURST mit Ausschlag, BURST mit ungelesenem Wert, MIXED und WORD.

```python
from unittest.mock import patch
import asyncio
import time
import threading
import test_comp_ask as a
import gateway as g
import comp_proof as pr

CONTROLLER_RESTS = True

class TestReview(a.TestTheAnswer):
    def _burst(self, change):
        self.halt(a.HALT2)
        bridge = g._hal_bridge
        plain = g._cmd_blocking
        writer = g._admitted_hal_write
        sent = []
        def send(z):
            snap = dict(self.hal, type="snapshot", z_eoffset=z)
            bridge._reader_dispatch(snap)
            sent.append((z, bridge._reader_current[1][1]))
        async def feed():
            while True:
                send(self.hal["z_eoffset"])
                await asyncio.sleep(1/30)
        async def start(msg, *args, **kw):
            r = await writer(msg, *args, **kw)
            if msg.get("compensation_enable"):
                self.feeder = asyncio.create_task(feed())
            return r
        async def late(*args, **kw):
            self.feeder.cancel()
            # Two buffered reader lines in the same event-loop turn.
            await asyncio.sleep(.065)
            send(change)
            send(-.4)
            return await plain(*args, **kw)
        with patch.object(g, "_cmd_blocking", late), patch.object(g, "_admitted_hal_write", start), \
             patch.object(g, "_reader_current_now", bridge.reader_current), patch.object(pr, "QUIET_S", .3), \
             patch.object(g, "_COMP_PROOF_S", 1.), patch.object(bridge, "_reader_current", None), patch.object(bridge, "_reader_writer", object()), patch.object(bridge, "_reader_state", None):
            result = self.say("on")
        log = [(z, round(at-sent[0][1], 4)) for z, at in sent[-3:]]
        print("BURST", change, log, result, self.out)
        assert (self.RESUME in self.out) == (change == -.4)

    def test_r828_control(self):
        self._burst(-.4)

    def test_r828_burst(self):
        self._burst(-.45)

    def test_r828_unread(self):
        self._burst(None)

    def test_r828_mixed(self):
        self.halt(a.HALT2)
        plain = g._cmd_blocking
        calls = []
        def frame():
            snap = dict(self.hal)
            if threading.current_thread() != threading.main_thread():
                if calls:
                    snap["z_eoffset"] = -.45
                calls.append((snap["z_eoffset"], bool(snap["comp_go"])))
            return snap, time.monotonic()
        async def late(*args, **kw):
            with patch.object(g, "_reader_current_now", frame):
                return await plain(*args, **kw)
        with patch.object(g, "_cmd_blocking", late), patch.object(pr, "QUIET_S", .3), patch.object(g, "_COMP_PROOF_S", 1.):
            result = self.say("on")
        print("MIXED", calls, result, self.out)
        assert len(calls) <= 1 or self.RESUME not in self.out

    def test_r828_word(self):
        import test_tool_touch_off_paths as routes
        self.halt(a.HALT2)
        plain = g._cmd_blocking
        async def changed(*args, **kw):
            self.hal["z_eoffset"] = -.45
            return await plain(*args, **kw)
        with patch.object(g, "_cmd_blocking", changed), patch.object(pr, "QUIET_S", .3), patch.object(g, "_COMP_PROOF_S", 1.):
            result = self.say("on")
        assert not result["ok"] and self.RESUME not in self.out
        # Apply the result to the same two NGC blocks as the path test.
        r = routes._Routine(routes._pins(**dict(routes.ON_NOW, map=7)),
                            at_m0=lambda pins: (pins.clear(), pins.update(routes._pins())))
        assert r.block("550")
        h = self.hal
        after = routes._pins(en=int(h["z_eoffset_enable"]), z=h["z_eoffset"], map=h["comp_map_on"],
                             number=h["comp_on_done"], done=h["comp_on_done"], go=h["comp_go"])
        r.at_m0 = lambda pins: (pins.clear(), pins.update(after))
        goes = r.block("556")
        print("WORD", result, self.out, h["comp_go"], goes, r.said)
        assert not goes
```

## Unveränderte Nachbartests

`pytest -q -o addopts=` über `test_surface_map.py test_surface_gateway.py test_compensation.py test_compensation_component.py test_comp_ask.py test_watchdog_compensation.py test_tool_touch_off_paths.py test_command_policy.py test_admission_fields.py` ergab 509 bestandene Tests, 77 bestandene Untertests und eine Warnung. `git diff --check 6025623f 7193b409` war sauber.
