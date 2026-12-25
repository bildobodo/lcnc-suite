# R812 · Was der zweite Client unterbricht · 25. Dezember 2026

Basis `4d0072ec`, Kandidat `c001fc54447f5dc6236f83392af042282c9b55a0`. Temporärer Git-Auszug von `lcnc-gateway/`, bestehende Python-Umgebung, Fake-LinuxCNC und lokale Starlette-TestClients. Keine VM und keine Maschine.

## Kontrolle

- `~/gate-tmp/mg-st2.logs/backend/backend.log` meldet an der Basis 1,0004071900621057 s bei einer Grenze von 1,0 s. Laut `backend.log` des Gates fiel allein dieser Test aus, 4910 weitere bestanden.
- Am Kandidaten bestanden mit `python3 -m pytest -o addopts= -q test_estop_reset_outcome.py` 17 Tests und zwei Unterfälle in 10,72 s.
- Die folgenden Gegenproben liefen ebenfalls unter pytest mit den Fixtures aus `conftest.py`, insbesondere der Testquelle für den Meldungsleser. Ein direkter Aufruf über unittest allein ließ den Schreibversuch am fehlenden Leser scheitern und ist dafür ungeeignet.

## Versuchsaufbau

Ein Aufruf von `TestTheHandler()._reset(ESTOP)` aus der Basis lieferte ein echtes altes Statusobjekt über der Fake-Bindung. Vor jedem Folgetest stand dasselbe Objekt in `gateway._shared_status`. Ausgeführt wurde jeweils der Test `TestTheHandler("test_an_estop_from_another_client_displaces_the_wait")` mit einem eigenen `unittest.TestResult`. Zeitmarken per `time.monotonic()` vor den beiden `WebSocketTestSession.send_json` und beim Eintritt in `_estop_reset_outcome`. Die gemessene Dauer kommt aus dem Rückgabewert von `_reset`. Jede Variante lief dreimal im selben pytest-Prozess.

Der Beobachter um die echte Funktion war für alle vier Zeilen derselbe. Nur in den Mutanten fing er den Abbruch ab und wartete erneut auf das echte Ergebnis. Der Mutant ändert allein den Wartezweig nach der Schreibung.

```python
original = gateway._estop_reset_outcome

async def observe(*args, **kwargs):
    times["outcome"] = time.monotonic()
    try:
        return await original(*args, **kwargs)
    except asyncio.CancelledError:
        if not mutate:
            raise
        return await original(*args, **kwargs)
```

| Test | Mutant | Reset bis E-Stop in ms | Im Ergebniswarten vor E-Stop | Gemessene Zeit in ms | Urteil des Tests |
|---|---|---|---|---|---|
| Kandidat | aus | 0,32 / 0,31 / 0,31 | 0/3 | 0,48 / 1,02 / 0,60 | 3 grün |
| Kandidat | an | 0,32 / 0,55 / 0,26 | 0/3 | 0,62 / 0,81 / 0,54 | 3 grün |
| Variante | aus | 21,55 / 20,86 / 21,67 | 3/3 | 1,37 / 1,21 / 1,85 | 3 grün |
| Variante | an | 22,04 / 21,12 / 21,48 | 3/3 | 514,67 / 518,55 / 525,21 | 3 rot |

Alle zwölf Resets fanden einen frischen Status vor und der alte Wert war hinterher wiederhergestellt. Die drei roten Fälle lieferten `Reset not confirmed` statt `Preempted by estop`. Die inhaltliche Prüfung griff noch vor der Zeitgrenze. In einer separaten Kontrolle mit 1,1 s Verzögerung allein der Verdrängungsantwort über `call_later` fiel der Kandidat wie gewünscht bei 1,1024 s durch. In dieser Reihe begann der alte Test dreimal mit dem alten Status, blieb aber dreimal grün. Den exakten Gate-Ausfall konnte ich selbst nicht reproduzieren.

## Erprobte Änderung nur im temporären Test

Vor dem Öffnen des TestClients den Eintritt sichtbar machen. Das Ereignis wird im Thread des Tests abgewartet. Die Ereignisschleife führt die Originalfunktion aus.

```python
seen = threading.Event()
real = gateway._estop_reset_outcome

async def observed(*args, **kwargs):
    seen.set()
    return await real(*args, **kwargs)

with _Harness() as h, patch.multiple(
    gateway, _shared_status=None, _published=None, _status_event=None,
    _estop_reset_outcome=observed,
):
    # unveränderter Aufbau bis zum Reset
    ...
    if preempt:
        self.assertTrue(seen.wait(3), "no reset outcome wait")
        t0 = time.monotonic()
        b.send_json({"cmd": "estop"})
    # bisherige Antwortprüfung
```

Das ersetzt die Schleife über `cmd_inflight` und `_drain`. Das auf 3 s begrenzte Warten braucht kein neues Bild. Das Zurücksetzen von `_published` und `_status_event` beseitigte zusätzlich eine Störung aus dem vorherigen TestClient. Im Trace dieses Vergleichs meldeten Client 2 bis 13 bei der Kandidatenfolge insgesamt 14 Mal `status.loop_exception` mit `bound to a different event loop`, die Clients der Variante kein einziges Mal. Die Zuordnung folgt aus den Client-IDs in `trace.ndjson`. Der Fehlerzweig schläft jeweils 0,5 s (`gateway.py:21647–21655,22115–22126`). Das ist ein beobachteter möglicher Zeitverlust im Prüfaufbau, kein Nachweis seines Anteils am roten Merge-Gate.
