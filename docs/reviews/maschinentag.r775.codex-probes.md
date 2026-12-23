# R775 · Gegenproben zum Abschluss eines Stillstands

Stand `6aae94e157fe395e302ab54b102cb4e783715d50` im eigenen Git-Auszug
auf aarch64. Der Produktstand blieb unverändert. Keine laufende Steuerung,
keine LAN-Simulation. Alle Zeitangaben der neuen Fälle sind vorgegebene
Millisekunden.

## Wiederholungen

- 147 Tests aus `test_stall_logic.py`, `test_stall_observer.py`, `test_stallnote.py`, `test_stallnote_gateway.py`, `test_trace_bundle.py`, `test_trace_rotation.py` grün, zusätzlich die Auswertung der Installationsprobe.
- [R773](maschinentag.r773.codex-probes.md) und
  [R774](maschinentag.r774.codex-probes.md) zusammen 19/19 grün. L meldet
  zweimal 850 ms für das Gateway und 4650 ms für `milltask`. M bewahrt
  die 850 ms, N endet bei 4700 ms mit 3200 ms, O meldet bei zwei fremden
  Notizen `complete=null, unseen=null`. Q durchläuft 1000 Versandfolgen.
- In der separaten Probe `blocked773.py` schlief der Sender in
  `pipe_write`. Bei Auslösung nach 302 ms war der Stand 533 ms alt.
  `open` blieb unbekannt. Der Erzeuger lieferte 50 Schlagaufrufe.

## Neue Fälle

R, S und U speisen die Rahmen der vorhandenen `Gateway`-Fixture in eine
lokale nichtblockierende Pipe. `Observer.tick` liest und dekodiert sie,
bewertet die Quellen und schreibt die Vorfallsdatei. Ersetzt sind die
Systemdaten zu den Prozessen, die Statusausgabe und der Trace-Ausgang.
Für aufgezeichnete Vorfälle vergleicht die Probe das gesicherte JSON mit
der Meldung am Trace-Ausgang. Der zweite Vorfall im wachen Vergleich
steht wegen der 30-s-Grenze nur im Trace. T nutzt die mitgelieferte
50-ms-Uhr `Watch`.

### R · Keine Quelle mehr beurteilbar

`milltask` bewegt sich zuletzt bei 500 und erneut bei 1350. Bei 2350 ist
die Erholung bestätigt. Das Gateway schlägt gewollt nur von 1850 bis
2500 und hält dadurch den Vorfall noch offen. Ab 2550 ist es wieder aus.
Die gespeicherte Ursache für `milltask` bleibt in beiden Fällen richtig
bei `ended=runs, ms=850`.

| Zustand von `milltask` am Schluss | `not_counted` | `outcome` bei 2550 | Erwartet |
|---|---|---|---|
| läuft | Gateway aus | recovered | recovered |
| seit 2500 unlesbar | Gateway aus und milltask unbekannt | recovered | unresolved |

### S · Bewegung in einer Beobachterlücke

Letzter Schlag bei 500. Der Beobachter sieht den Stillstand ab 850.
Er liest bis 1300 und dann erst wieder bei 3300. Soweit angegeben,
kommen in der Pause Schläge ab 1350 im 50-ms-Takt. Ab 3700 treffen
in allen Fällen wieder regelmäßig Schläge ein. Keine verworfenen Bytes.

| Letzter Schlag vor dem Aufwachen | Zustand bei 3300 | Gemeldete Dauer des Gateway-Stillstands | Erwartet |
|---|---|---|---|
| 500, kein Schlag in der Pause | steht | 3200 | 3200 |
| 3000, Alter 300 | läuft | null | null |
| 2950, Alter 350 | steht | 3200 | null |
| 2800, Alter 500 | steht | 3200 | null |

Kontrolle mit demselben Datenstrom bis 2800 bei durchgehend wachem
Beobachter ergibt 850 und 900 ms in zwei Vorfällen. 30 zwischenzeitliche
Schläge sind in der Variante mit Pause ebenfalls in der Pipe. Der
Beobachter muss sie nicht rückwirkend einzeln auswerten. Für eine
einzige durchgehende Dauer fehlt die Grundlage.

### T · Die 17. Ursache zählt für das Ergebnis

Die ersten 16 Ursachen enden laufend. Die 17. wird gewollt still.
`causes_more=1` und `outcome=partly_unresolved` sind richtig. Die
Begrenzung der Liste im Abschluss verfälscht die Gesamtwertung hier nicht.

### U · Die Bewegung wird erst beim zweiten Lesen sichtbar

Wie S mit Pause von 1300 bis 6500. Die ersten 64 Stände füllen den
Lesepuffer von 32 768 Bytes. Beim Aufwachen ist der letzte gelesene
Schlag noch der bei 500. Erst bei 6550 wird der restliche Inhalt
gelesen. Ab 6900 läuft das Gateway regelmäßig. Keine verworfenen Bytes.

| Schläge während der Pause | Dauer bei Abschluss 7900 | Erwartet |
|---|---|---|
| keine | 6400 | 6400 |
| 4550 bis 6000 | 6400 | null |
| 4550 bis 6450 | 6400 | null |

Die zweite Lesung kann eine bereits wieder stehende oder eine noch
laufende Quelle zeigen. Das Merkmal `s.gap` ist dann in beiden Fällen
schon zurückgesetzt.

## Wiederholung

Die zwei folgenden Dateien in einem Git-Auszug unter `lcnc-gateway/`
ablegen. Für den Vergleich mit 90 Tests zusätzlich `test_r774.py`,
`other774.c` und `test_seq774.py` aus R774 übernehmen. Mit der
Python-Testumgebung des Projekts aus diesem Ordner ausführen. Die lokale
Pipe fasste 65 536 Bytes. Bei kleinerer Kapazität überspringt die Probe
die jeweils zu großen Eingaben.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_review775.py
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_stall_logic.py test_r774.py test_seq774.py test_review775.py
python3 -B try775.py
```

Am Kopf sind fünf der elf neuen Fälle rot. Im Vergleichssatz sind
85 grün, fünf rot. Die **nur im Speicher** geladene Variante in
`try775.py` verlangt für `recovered` eine noch beurteilbare Quelle und
behält für eine offene Ursache die letzte beobachtete Bewegung sowie
das Ende der Lücke. Damit bestehen 90/90. Der Vergleich dient zur
Eingrenzung der Fehler. Er ersetzt weder Produktänderung noch Gate.

### `test_review775.py`

```python
import fcntl
import json
import os
import pytest
from test_stall_logic import Gateway, MS, Watch
import stall_observer as obs


@pytest.fixture
def clock(monkeypatch, tmp_path):
    monkeypatch.setattr(obs.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(obs.session_bind, "find_pids_by_comm", lambda name: [])
    monkeypatch.setattr(obs, "threads", lambda pid: {})
    monkeypatch.setattr(obs, "switches", lambda pid: count)
    def capture(tag, **kwargs):
        if tag == "stall.end":
            ends.append((now, {"tag": tag, **kwargs}))
    monkeypatch.setattr(obs._trace, "emit", capture)
    o = obs.Observer(2, "test.ini", "", tmp_path)
    o.milltask = (7, 1)
    o.status = lambda now: None
    g = Gateway()
    o.fd, write_fd = os.pipe2(os.O_NONBLOCK)
    prev, count, now, ends = 0, 0, 0, []

    def step(t, switches, beat, awake=True):
        nonlocal prev, count, now
        count, now = switches, t
        if beat is not None:
            g.beat(t * MS, on=int(beat))
        frame = g.flow(t * MS)
        assert os.write(write_fd, frame) == len(frame)
        if awake:
            was_open = o.record is not None
            o.tick(t * MS, (t - prev) * MS)
            prev = t
            if was_open and o.record is None:
                events = json.loads(o.path.read_text())["events"]
                assert events[-1]["tag"] == "stall.end"
                saved = events[-1]
                assert ends[-1][0] == t
                for k in ("outcome", "causes", "causes_more", "not_counted"):
                    assert json.loads(json.dumps(ends[-1][1][k])) == saved[k]
    try:
        yield step, ends, o
    finally:
        os.close(o.fd)
        os.close(write_fd)
        o.buf.close()


@pytest.mark.parametrize("vanish", [False, True])
def test_at_end(clock, vanish):
    step, ends, o = clock
    for t in range(50, 2551, 50):
        count = 500 if 500 < t <= 1300 else t
        if vanish and t >= 2500:
            count = None
        step(t, count, 1850 <= t <= 2500)
    print("R", vanish, ends)
    assert len(ends) == 1
    t, row = ends[0]
    assert t == 2550
    assert [(c["ended"], c["ms"]) for c in row["causes"]] == [("runs", 850)]
    assert row["not_counted"] == ({"gateway": "off", "milltask": "unknown"}
                                  if vanish else {"gateway": "off"})
    assert row["outcome"] == ("unresolved" if vanish else "recovered")


@pytest.mark.parametrize("pause,last", [(False, 2800), (True, 0), (True, 3000), (True, 2950), (True, 2800)])
def test_in_gap(clock, pause, last):
    step, ends, o = clock
    if fcntl.fcntl(o.fd, fcntl.F_GETPIPE_SZ) < 24576:
        pytest.skip("short pipe")
    for t in range(50, 4701, 50):
        beat = True if t <= 500 or 1350 <= t <= last or t >= 3700 else None
        step(t, t, beat, awake=not (pause and 1300 < t < 3300))
        if t == 3300:
            print("S wake", o.beat.state, o.notes.beat.t // MS, o.frames.dropped)
    got = [(t, c["ms"]) for t, row in ends for c in row["causes"]]
    print("S", pause, last, got)
    if not pause:
        assert got == [(2350, 850), (4700, 900)]
    elif last == 0:
        assert got == [(4700, 3200)]
    else:
        assert got == [(4700, None)] or got == [(2350, 850), (4700, 3700-last)]


def test_beyond_sixteen():
    w = Watch().run(500).run(600, task=False)
    for _ in range(15):
        w.run(400, task=False, beat=False).run(1200, task=False)
    w.run(400, task=False, beat=False).run(1200, beat_wanted=False)
    end = w.out[-1]
    print("T", end["outcome"], len(end["causes"]), end["causes_more"])
    assert all(c["ended"] == "runs" for c in end["causes"])
    assert (len(end["causes"]), end["causes_more"]) == (16, 1)
    assert end["outcome"] == "partly_unresolved"


@pytest.mark.parametrize("last", [0, 6000, 6450])
def test_next_drain(clock, last):
    step, ends, o = clock
    if fcntl.fcntl(o.fd, fcntl.F_GETPIPE_SZ) < 65536:
        pytest.skip("short pipe")
    for t in range(50, 7901, 50):
        beat = True if t <= 500 or 4550 <= t <= last or t >= 6900 else None
        step(t, t, beat, awake=not (1300 < t < 6500))
        if t == 6500:
            assert o.behind and o.notes.beat.t == 500 * MS
        if t == 6550:
            assert not o.behind and o.notes.beat.t == (last or 500) * MS
    got = [(t, c["ms"]) for t, row in ends for c in row["causes"]]
    print("U", last, got, o.frames.dropped)
    if last == 0:
        assert got == [(7900, 6400)]
    else:
        assert got == [(7900, None)] or got == [(5550, 4050), (7900, 6900-last)]
```

### `try775.py`

```python
import sys
import types
from pathlib import Path
import pytest

source = Path("stall_logic.py").read_text()
source = source.replace('"recovered" if clear else', '"recovered" if in_it and clear else')
source = source.replace('        if s.state != RUNS:\n            cause.pop', '''        if s.gap:
            cause["gap_until"] = now
        if cause.get("last_observed", cause["since"]) < s.moved <= cause.get("gap_until", -1):
            cause["unwatched"] = True
        cause["last_observed"] = s.moved
        if s.state != RUNS:
            cause.pop''')
variant = types.ModuleType("stall_logic")
sys.modules["stall_logic"] = variant
exec(compile(source, "stall_logic_in_memory.py", "exec"), variant.__dict__)
raise SystemExit(pytest.main(["-p", "conftest", "-p", "no:cacheprovider", "-o", "addopts=", "-q",
                             "--tb=short", "test_stall_logic.py", "test_r774.py", "test_seq774.py", "test_review775.py"]))
```
