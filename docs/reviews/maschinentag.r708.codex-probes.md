# R708 · Werkzeugtexte und letzter Bildschirm · Gegenproben

17. Dezember 2026 · Archivkopien · Python 3.13.5 · pytest 9.0.3

## A · Import und Metadaten

Am Kopf `64c856b7` bestanden 57 Tests und 425 Untertests aus
`test_tool_text_repair.py`, `test_tool_refresh.py`, `test_fusion_import.py`,
`test_freecad_import.py` und `test_example_tool_library.py`. Die folgenden
Gegenproben ergänzen sie. Die Eingaben sind konstruiert. Die Originaldatei
der Maschine lag nicht vor.

### Vergleich der Kennungen

Die Probe benutzt die FreeCAD-Vorschau, die Revision der Vorschau und bei
angebotenem Update den echten Refresh-Handler mit einer temporären Bibliothek.
T1, D6, gespeicherte Länge 40 mm, neue Länge 60 mm. Für den Versuch steht A für
`Volumen 5 Å³`, B für `Volumen 5 ų` und A³ für die dreimal als Latin-1
fehlgelesene Kennung A. Bei allen vier Paaren blieb die Werkzeugtabelle
einschließlich der gemessenen Werte bytegleich.

| Gespeichert | Eingelesen | `3e33223c` | `64c856b7` |
|---|---|---|---|
| A | A | Neu, 60 | Neu, 60 |
| A | B | Abgelehnt, 40 | Abgelehnt, 40 |
| A³ | A | Abgelehnt, 40 | Abgelehnt, 40 |
| A³ | B | Abgelehnt, 40 | **Neu, 60** |

Das letzte Paar belegt die Änderung am dritten Commit. Das vorletzte Paar
zeigt, dass die neue Vergleichsregel in diesem Fall den sauberen Reexport
weiterhin abweist. Der letzte mögliche Rückschritt ist mehrdeutig.
Die Bytes für `Å³` als Latin-1 sind `c5 b3`. Als UTF-8 ergeben sie `ų`.
Wie viele Runden tatsächlich stattfanden, steht in keiner der Kennungen.

### Namen

Je Name zwei Codecs, eine oder drei Runden, je einmal im Thread und im
Unterprozess. Die Größenwahl verwendet gültigen JSON-Leerraum hinter dem
Objekt (`bulk_pipeline.py:52,1943–1949`). Alle acht Varianten je Zeile
lieferten denselben Befund.

| Ausgangstext | Ergebnis | Vorschaukennzeichen |
|---|---|---|
| Fräser 5° | Fräser 5° | ja |
| Volumen 5 Å³ | Volumen 5 ų | ja |
| Ä°C 20 | İC 20 | ja |
| Fresa 30° ad alta velocità | nach einer Runde `Fresa 30Â° ad alta velocitÃ`, nach drei Runden ebenfalls beschädigt | fehlt |

Am Kopf sind damit 26 von 36 zusätzlichen Untertests rot, davon zwei beim
Vergleich und 24 bei den Namen. Die beiden äußeren Testmethoden enthalten
die Untertests. Der alte Stand lief nur für den Vergleich.

### test_r708_a.py

In `lcnc-gateway` ausführen. Für den Vergleich allein `-k test_708_match` wählen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short -s -q test_r708_a.py -k test_708
```

```python
import json
from test_tool_text_repair import damaged, library
from test_tool_refresh import TestMetadataRefreshRoutes, gateway as g


def bit(identity, name, length):
    return {"version": 2, "id": identity, "name": name, "shape": "endmill.fcstd",
            "parameter": {"Diameter": "6 mm", "Length": f"{length} mm",
                          "CuttingEdgeHeight": "25 mm", "ShankDiameter": "6 mm"}}


class TestNames(TestMetadataRefreshRoutes):
    async def test_708_rounds(self):
        for codec in ("latin-1", "cp1252"):
            for n in (1, 3):
                for name in ("Volumen 5 Å³", "Ä°C 20", "Fräser 5°", "Fresa 30° ad alta velocità"):
                    for size in (0, 1 << 20):
                        raw = json.dumps(library(damaged(name, n, codec))).encode() + b" " * size
                        tool = (await g._bulk.decode_tool_offloaded(raw, "mm"))[0][0]
                        print("NAME", codec, n, size, name, repr(tool["description"]), tool.get("text_repaired"))
                        with self.subTest(codec=codec, n=n, size=size, name=name):
                            self.assertEqual(tool["description"], name)
                            self.assertTrue(tool.get("text_repaired"))

    async def test_708_match(self):
        original = "Volumen 5 Å³"
        for incoming in (original, "Volumen 5 ų"):
            for old_id in (original, damaged(original, 3)):
                old = bit(old_id, "Alt", 40)
                parsed = (await g._bulk.decode_tool_offloaded(json.dumps(old).encode(), "mm"))[0][0]
                self.store.save({"1": parsed})
                self.raw = json.dumps(bit(incoming, "Neu", 60)).encode()
                plan = await self.preview()
                if plan["updated"]:
                    await g.refresh_tool_library_metadata(self.upload(), plan["revision"], x_conn_key=self.conn_key)
                meta = self.store.load()["1"]
                print("MATCH", repr(old_id), incoming, plan["updated"], plan["rows"][0]["reason"],
                      meta["description"], meta["oal"])
                with self.subTest(stored=old_id, incoming=incoming):
                    self.assertEqual(self.table.read_bytes(), self.table_bytes)
                    self.assertEqual(plan["updated"], [1] if incoming == original else [])
```

## B · Die Schleife tickt, der Reader wartet

Der Gateway-Code von `2f741f10` ist in `64c856b7` unverändert. Die Probe
misst den Iststand mit TestClient und Fake-Bindung. Sie hält beim Abruf
von `get_settings` nur die Berechnung der Ansicht in einem Arbeitsfaden an.
Der Client übergibt nach dem letzten gelesenen Herzschlag weitere Nachrichten
bei etwa 0,85, 1,85 und 2,85 s. Die Probe protokolliert die Aufrufe anstelle
von HAL. Sie testet weder einen neuen Abschaltalgorithmus noch die Maschine.

```text
READER 0 [3.014, 3.048, 3.082, 3.116, 3.15] heartbeat timeout False
AFTER 0 0.0 heartbeat timeout
```

Die erste Null ist die Zahl der zusätzlich vom Gateway gelesenen Rahmen.
Es folgten fünf Takte jenseits von 3 s. Die Statusaufgabe hatte bereits
entwaffnet und das Verbindungsende entschieden. Auch 100 ms nach Freigabe
der Ansicht war kein weiterer Herzschlag gebucht. Der Test ist grün, wenn
er die fehlende Lesegarantie zeigt. `hb_seq` wäre als Zeuge ungeeignet,
weil die Statusausgabe es wieder löscht (`gateway.py:19982–19983`).

### test_r708_b.py

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short -s -q test_r708_b.py
```

```python
from threading import Event
from time import monotonic, sleep
from unittest.mock import patch
from test_write_right import _Wire, gateway as g


class TestReader(_Wire):
    def test_reader_wait(self):
        entered, free = Event(), Event()
        ticks = []
        view = g.connection_settings_view

        def slow(client):
            entered.set()
            assert free.wait(7)
            return view(client)

        def send(msg):
            if "heartbeat" in msg:
                ticks.append(monotonic())
            return True

        with patch.object(g, "_hal_send", send), self.http() as http, self.page(http) as ws:
            client = self.client()
            with patch.object(g, "connection_settings_view", slow):
                ws.send_json({"cmd": "heartbeat", "seq": 700})
                ws.send_json({"cmd": "get_settings"})
                try:
                    assert entered.wait(2) and client.hb_ring
                    rx = client.frames_rx
                    t0 = client.last_hb_mono
                    for i in (1, 2, 3):
                        sleep(max(0, t0 + i - .15 - monotonic()))
                        ws.send_json({"cmd": "heartbeat", "seq": 700 + i})
                    sleep(max(0, t0 + 3.16 - monotonic()))
                    late = [round(t - t0, 3) for t in ticks if t - t0 > 3]
                    print("READER", client.frames_rx - rx, late, client.ending, client.armed)
                    assert client.last_hb_mono == t0 and client.frames_rx == rx
                    assert len(late) >= 2
                finally:
                    free.set()
                sleep(.1)
                print("AFTER", client.frames_rx - rx, round(client.last_hb_mono - t0, 3), client.ending)
```

## B · Rückkehr kurz nach bestätigter Stille

Rechenbeispiel zur Verdrahtung in `examples/sim_config/hallib/lcnc_webui.hal:33–39,95–106`.
Der [oneshot](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html)
kann hier mit beiden Flanken neu starten. Sein Ausgang geht auf
`webui-hb-latch.ok-in`. Der separate Pin `connected` wirkt über das UND
auf die Freigabe. Der [estop_latch](https://linuxcnc.org/docs/2.9/html/man/man9/estop_latch.9.html)
sieht diesen Pin an seinem Eingang nicht.

Angenommen, die letzte reguläre Flanke kommt bei 3,03 s. Bei 3,06 s
kommt der Abschaltrahmen an. Je nach vorherigem Pegel erzeugt
`heartbeat=False` noch eine Flanke. Bei der Rückkehr zählt die erste
neue Flanke. Die Rechnung setzt rechtzeitig übertragene Pegel und eine
zuvor freie Verriegelung voraus. Nur die Bannerentscheidung im Beispiel
ruft Produktcode auf.

```python
from gateway_util import evaluate_trip_latch

# Modell der Flanken am 0,5-s-oneshot. Latch vorher frei, kein Reset.
for last in (False, True):
    for resume in (3.2, 3.7):
        deadline = 3.03 + .5
        pin = last
        if pin:
            pin, deadline = False, 3.06 + .5
        latched = resume > deadline
        print(last, resume, deadline, latched,
              evaluate_trip_latch(latched, False, True)["tripped"])
```

| Vorheriger Pegel | Neue Flanke bei | Ablauf ohne Rückkehr | Verriegelt und neuer Banner |
|---|---|---|---|
| FALSE | 3,20 s | 3,53 s | nein |
| TRUE | 3,20 s | 3,56 s | nein |
| FALSE | 3,70 s | 3,53 s | ja |
| TRUE | 3,70 s | 3,56 s | ja |

Das Beispiel belegt, dass die Verriegelung aus der geplanten Senderegel
allein nicht folgt. Wann LinuxCNC den E-Stop meldet, muss die native Probe
gesondert messen.
