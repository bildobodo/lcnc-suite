# R776 · Pause innerhalb eines Beobachtertakts

Geprüft an `3d1378146db963aad1142374279f3cf58303088b` in einem
eigenen Git-Auszug auf aarch64. Keine Steuerung oder LAN-Simulation.
Die zusätzlichen Fälle nutzen simulierte Prozessdaten. V und X führen
die echte Schleife `Observer.run` mit einer vorgegebenen Uhr aus.
W verwendet die Systemuhr, den echten Dateischreiber und eine echte
Wartezeit. X und Y lesen die Rahmen der vorhandenen Gateway-Fixture
über eine lokale nichtblockierende Pipe. Z nutzt den Aufbau aus R775.

## Wiederholungen

- 233 grüne Tests in `test_stall_logic.py`, `test_stall_truth.py`, `test_stall_observer.py`, `test_stallnote.py`, `test_stallnote_gateway.py`, `test_trace_bundle.py`, `test_trace_rotation.py`, darunter die 80 Standardfälle des neuen Zufallstests. Die Auswertung der Installationsprobe besteht ebenfalls.
- [R773](maschinentag.r773.codex-probes.md), [R774](maschinentag.r774.codex-probes.md)
  und [R775](maschinentag.r775.codex-probes.md) unverändert 30/30 grün.
  In R bleibt die Dauer von 850 ms erhalten. Ohne beurteilbare Quelle
  lautet der Ausgang `unresolved`. In S und U bleibt die Dauer bei
  verspäteten Schlägen auch dann offen, wenn die Quelle wieder steht.
  Ohne zwischenzeitliche Bewegung bleiben 3200 bzw. 6400 ms erhalten.
- Fall 17 mit `blocked773.py` zeigt den Sender in `pipe_write`.
  Beim Auslösen nach 386 ms ist der Stand 537 ms alt und `open=null`.
  Der Erzeuger lieferte 50 Schlagaufrufe.

## V · Position der Pause relativ zum Lesen

In allen Varianten steigt der Zähler bis 2500 ms, bleibt dann gleich
und steigt ab 3350 ms wieder. Die ungestörte Abtastung erfolgt alle
50 ms. Es geht um den Zählerwechsel, den der Beobachter nach einer
langen Pause zuerst sieht. Der Zeitpunkt dieses Wechsels ist für ihn
unbekannt. `stall.begin` kommt bei 3050 ms, `stall.end` bei 4350 ms.

| Lage der Pause | Letzte Bewegung laut Beginn in ms | `stood_ms` | Dauer der Ursache in ms |
|---|---:|---:|---:|
| Nach dem Takt bei 450, vor dem nächsten Takt bei 2500 | null | 550 | null |
| Taktbeginn 500, vor dem Lesen bis 2500 | 500 | 2550 | 2850 |
| Taktbeginn 500, in der Zählerabfrage bis 2500 | 500 | 2550 | 2850 |
| Nach dem Lesen bei 500 bis 2500 | null | 550 | null |

Die mittleren zwei Varianten haben beim Lesen dieselbe lange Lücke
wie die erste. In allen Fällen kommt die Lückenmeldung bei 2500 ms.
In den roten Fällen hat der vorige Aufruf von `tick` den neuen
Zählerstand schon der Zeit 500 zugeordnet. Das nächste Lesen bei
2500 findet denselben Wert und berichtigt die Zuordnung nicht.

## W · Echte Wartezeit vor der sechsten Zählerabfrage

Der Zähler steigt bei der sechsten Abfrage und bei der ersten Abfrage
mindestens 800 ms danach. Die Probe legt vor die sechste Abfrage
`time.sleep(0.8)`. Die Zahlen stammen aus zwei Läufen in Millisekunden.

| Lücke zwischen fünfter und sechster Abfrage | Abstand der beiden Änderungen | `stood_ms` bei Beginn | Dauer laut JSON |
|---:|---:|---:|---:|
| 852,7 | 806,8 | 1306 | 1609 |
| 862,4 | 819,8 | 1325 | 1630 |

Schon die angegebene Mindestdauer übersteigt die gesamte bekannte
Stillstandszeit der Testquelle. Die Prüfung fordert offene Zeiten für
`last_move_wall_ns` und `causes[0].ms`. Die konkreten Laufzeiten dürfen
schwanken.

## X · Die Bestätigungssekunde über die Pipe

Schläge bis 500 ms und wieder ab 1350 ms. Die letzte reguläre Lesung vor
der Pause erfolgt bei 2300 ms, also 950 ms nach der Rückkehr. Der Sender
liefert auch während der Pause Schläge und Stände. Kein Rahmenverlust.

| Ablauf | Lückenmeldung bei ms | Abschluss bei ms | Dauer der Ursache in ms |
|---|---:|---:|---:|
| Ohne Pause | keine | 2350 | 850 |
| Pause zwischen Takten, nächste Lesung 4350 | 4350 | 5350 | null |
| Takt beginnt bei 2350, Pause vor der Lesung bis 4350 | 4350 | 4350 | 850 |

In der letzten Zeile rechnet `new_beats` mit einem ältesten Schlag
von 2350 und `see_beat` mit einer angeblichen Lesezeit von ebenfalls
2350. Tatsächlich liegen 2000 ms dazwischen. Die Schleife schließt den
Vorfall beim Aufwachen ab und erkennt die Lücke erst im nächsten Takt.
Die neue Bestätigungssekunde muss wie in der mittleren Zeile ablaufen.

## Y und Z · Kontrollen

Y lässt bei zeitgerechten Beobachtertakten den ältesten neuen Schlag
149, 150 oder 151 ms alt werden. Bei 149 und 150 ms meldet der
Beobachter 900 ms Dauer. Bei 151 ms und bei einer fehlenden Nummer
meldet er `null`. Z bestätigt die unbekannte Dauer beim ersten
Prozesswert und den leeren Zähler im Vorlauf bei unlesbarem Prozess.

## Wiederholung

Die vier folgenden Dateien und `test_review775.py` aus den
[R775-Belegen](maschinentag.r775.codex-probes.md) in einer Projektkopie
unter `lcnc-gateway/` ablegen. Mit der Python-Testumgebung des Projekts
aus diesem Ordner starten. X braucht eine Pipe von mindestens 24 KiB
und überspringt den Test bei geringerer Kapazität.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_mid776.py test_real776.py test_pipe776.py test_bounds776.py
```

Am geprüften Kopf werden vier Fälle rot und neun grün.

### `test_mid776.py`

```python
from types import SimpleNamespace
import pytest
import stall_observer as obs
from test_stall_logic import MS


@pytest.mark.parametrize("where", ["between", "before_read", "in_read", "after_read"])
def test_pause_at_count(monkeypatch, tmp_path, where):
    n = 0
    events, reads = [], []
    def sleep(seconds):
        nonlocal n
        if where == "between" and n == 450 * MS:
            n = 2500 * MS
        else:
            n += round(seconds * 1e9)
    def pause(at):
        nonlocal n
        if where == at and n == 500 * MS:
            n += 2000 * MS
    def count(pid):
        pause("in_read")
        t = n // MS
        # Last counter advance at 2500, then silence until 3350.
        value = min(t, 2500) if t < 3350 else t
        if 450 <= t <= 2500:
            reads.append((t, value))
        return value
    def capture(tag, **row):
        if tag in ("stall.observer_gap", "stall.begin", "stall.end"):
            events.append((n // MS, tag, row))
    monkeypatch.setattr(obs, "time", SimpleNamespace(
        monotonic_ns=lambda: n, time_ns=lambda: n, sleep=sleep))
    monkeypatch.setattr(obs._trace, "emit", capture)
    monkeypatch.setattr(obs.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(obs, "switches", count)
    o = obs.Observer(2, "test.ini", "", tmp_path)
    o.milltask = (7, 1)
    o.gateway_lives = lambda: n <= 4400 * MS
    o.drain = lambda: pause("before_read") or []
    o.status = lambda now: pause("after_read")
    o.keep = lambda *a: None
    try:
        o.run()
    finally:
        o.buf.close()
    print(where, reads, [(t, tag) for t, tag, _ in events])
    gap, begin, end = [row for _, _, row in events]
    result = (begin["last_move_wall_ns"], begin["stood_ms"], end["causes"][0]["ms"])
    print("result", result)
    assert gap["ms"] >= 2000
    assert result == (None, 550, None)
```

### `test_real776.py`

```python
import time
import json
from test_stall_logic import MS
import stall_observer as obs


def test_real_pause(monkeypatch, tmp_path):
    monkeypatch.setattr(obs.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(obs.session_bind, "find_pids_by_comm", lambda name: [])
    monkeypatch.setattr(obs, "threads", lambda pid: {})
    monkeypatch.setattr(obs._trace, "emit", lambda *a, **kw: None)
    o = obs.Observer(2, "test.ini", "", tmp_path)
    o.milltask = (7, 1)
    calls = []
    def drain():
        if len(calls) == 5:
            time.sleep(0.8)
        return []
    def counter(pid):
        now = time.monotonic_ns()
        calls.append(now)
        if len(calls) <= 6:
            return len(calls)
        return 6 if now - calls[5] < 800 * MS else len(calls)
    monkeypatch.setattr(obs, "switches", counter)
    o.drain = drain
    o.status = lambda now: None
    started = time.monotonic_ns()
    o.gateway_lives = lambda: time.monotonic_ns() - started < 3200 * MS
    try:
        o.run()
        events = json.loads(o.path.read_text())["events"]
    finally:
        o.buf.close()
    b = next(r for r in events if r["tag"] == "stall.begin")
    e = next(r for r in events if r["tag"] == "stall.end")
    back = next(t for t in calls[6:] if t - calls[5] >= 800 * MS)
    print("W", round((calls[5] - calls[4])/MS, 1), round((back - calls[5])/MS, 1),
          b["stood_ms"], b["last_move_wall_ns"], e["causes"][0]["ms"])
    assert b["last_move_wall_ns"] is None and e["causes"][0]["ms"] is None
```

### `test_pipe776.py`

```python
import fcntl
import os
from types import SimpleNamespace
import pytest
import stall_observer as obs
from test_stall_logic import MS, Gateway


@pytest.mark.parametrize("where", ["between", "before_read", "none"])
def test_pause_at_confirmation(where, monkeypatch, tmp_path):
    now, sent = 0, 0
    ends, gaps = [], []
    def sleep(seconds):
        nonlocal now
        if where == "between" and now == 2300 * MS:
            now = 4350 * MS
        else:
            now += round(seconds * 1e9)
    def capture(tag, **row):
        if tag == "stall.observer_gap":
            gaps.append((now // MS, row["ms"]))
        if tag == "stall.end":
            ends.append((now // MS, row["causes"][0]["ms"]))
    monkeypatch.setattr(obs, "time", SimpleNamespace(
        monotonic_ns=lambda: now, time_ns=lambda: now, sleep=sleep))
    monkeypatch.setattr(obs._trace, "emit", capture)
    monkeypatch.setattr(obs.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(obs.session_bind, "find_pids_by_comm", lambda name: [])
    o = obs.Observer(2, "test.ini", "", tmp_path)
    o.fd, fd = os.pipe2(os.O_NONBLOCK)
    g, drain = Gateway(), o.drain
    def receive():
        nonlocal now, sent
        if where == "before_read" and now == 2350 * MS:
            now += 2000 * MS
        while sent + 50 * MS <= now:
            sent += 50 * MS
            if sent <= 500 * MS or sent >= 1350 * MS:
                g.beat(sent)
            frame = g.flow(sent)
            assert os.write(fd, frame) == len(frame)
        return drain()
    o.drain = receive
    o.gateway_lives = lambda: now <= 5400 * MS
    o.keep = lambda *a: None
    o.status = lambda now: None
    try:
        if fcntl.fcntl(fd, fcntl.F_GETPIPE_SZ) < 24576:
            pytest.skip("short pipe")
        o.run()
    finally:
        os.close(o.fd)
        os.close(fd)
        o.buf.close()
    print("X", where, gaps, ends, o.frames.dropped)
    assert not o.frames.dropped
    if where == "none":
        assert ends == [(2350, 850)]
    else:
        assert len(ends) == 1 and ends[0][0] >= 5350 and ends[0][1] is None
```

### `test_bounds776.py`

```python
import os
import pytest
import stall_observer as obs
from test_stall_logic import Gateway, MS
from test_review775 import clock


@pytest.mark.parametrize("age,missing,want", [
    (149, False, 900), (150, False, 900), (151, False, None), (149, True, None)])
def test_late_or_missing_beat(age, missing, want, monkeypatch, tmp_path):
    g, ends = Gateway(), []
    def capture(tag, **row):
        if tag == "stall.end":
            ends.append(row["causes"][0]["ms"])
    monkeypatch.setattr(obs._trace, "emit", capture)
    monkeypatch.setattr(obs.session_bind, "find_pids_by_comm", lambda name: [])
    monkeypatch.setattr(obs.session_bind, "proc_start_ticks", lambda pid: 1)
    o = obs.Observer(2, "test.ini", "", tmp_path)
    o.keep = lambda *a: None
    o.status = lambda now: None
    o.fd, fd = os.pipe2(os.O_NONBLOCK)
    try:
        for t in range(50, 2451, 50):
            if t == 1400:
                g.beat((t - age)*MS, lose=missing)
                for d in (120, 90, 60, 30):
                    g.beat((t - d)*MS)
            if t <= 500 or t >= 1400:
                g.beat(t*MS)
            if not 1200 <= t < 1400:
                frame = g.flow(t*MS)
                assert os.write(fd, frame) == len(frame)
            o.tick(t*MS, 50*MS)
    finally:
        os.close(o.fd)
        os.close(fd)
        o.buf.close()
    print("Y", age, missing, ends)
    assert ends == [want]


def test_lead_and_first_read(clock):
    step, ends, o = clock
    for t in range(50, 1801, 50):
        step(t, 7 if t <= 650 else t, True)
    assert ends[0][1]["causes"][0]["ms"] is None
    step(1850, None, True)
    assert o.lead[-1][1] is None
    print("Z", ends[0][1]["causes"], o.lead[-1][1])
```
