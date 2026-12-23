# R778 · Zeit der zweiten Ursache und der Fadenprobe

Git-Auszug von `b81d67a5887b8572d4cd250b3dc6a6dee6169b76` auf aarch64.
Die Rahmen der Gateway-Fixture gelangen über eine lokale Pipe in
`Observer.tick`. Uhr und Prozessdaten sind vorgegeben. Die Prüfung
vergleicht die an den Trace übergebenen Felder mit dem vom Beobachter
geschriebenen und nach `stall.end` wieder eingelesenen JSON.

## Wiederholungen

- 260 Tests aus `test_stall_logic.py`, `test_stall_truth.py`, `test_stall_observer.py`,
  `test_stallnote.py`, `test_stallnote_gateway.py`, `test_trace_bundle.py` und
  `test_trace_rotation.py` sowie der Einzeltest
  `scripts/test_install_probe.py::test_the_stall_observer_passes_only_when_it_watches_this_gateway` grün.
- 49 unveränderte pytest-Fälle aus [R773](maschinentag.r773.codex-probes.md),
  [R774](maschinentag.r774.codex-probes.md), [R775](maschinentag.r775.codex-probes.md),
  [R776](maschinentag.r776.codex-probes.md) und [R777](maschinentag.r777.codex-probes.md)
  grün. Die separate Probe `blocked773.py` mit der Signaturanpassung aus R777
  erreicht `pipe_write` bei 50 Schlagaufrufen. Nach 382 ms ist der Stand
  532 ms alt und `open=null`.
- **AA aus R777.** Bestätigung bei 1050 ms, Befehlsansicht bei 1130 ms.
  Der um 1090 ms begonnene Befehl ist 40 ms alt. Im Gegenfall ist der
  Beginn 170 ms her und der Befehl nach 110 ms beendet. Beide Stände
  sind 30 ms alt.
- **AB aus R777.** Bei einer Pause in der Ereignisausgabe oder der
  Prozesssuche zeigt die Probe bei 3050 ms jeweils `stand_age_ms=2000`
  und `open=null`. Der letzte Beginn liegt 2040 ms zurück.

## AC · Zwei Ursachen im selben Vorfall

Alle Zeiten in ms nach Abzug des festen Wandzeitversatzes. Bei 1050
beginnt der Vorfall wegen `milltask`. Bei 1300 kommt das Gateway hinzu,
350 ms nach dem letzten Schlag. Während des Lesens beginnt bei 1340 ein
`abort`, sein Stand stammt von 1350. In Trace und Datei steht für
`stall.cause_added` übereinstimmend die Bestätigung bei 1300 und die
Befehlsansicht bei 1380 mit `began_ms_ago=40`, `stand_age_ms=30` und
`open=true`.

Die zweite Probe variiert die Dauer der Prozesssuche, die Pause zwischen
den Uhren und die Abfrage der Fäden. Eine unterbrochene Uhrenablesung
wird wiederholt. Die letzte Spalte misst vom Leseende 1380 bis zum
nächsten Takt. Oberhalb 150 ms muss genau diese Lücke gemeldet werden.

| Sollalter | Pause im Uhrenpaar | `took_ms` | `stand_age_ms` | `open` | Abstand zum nächsten Takt |
|---:|---:|---:|---:|---|---:|
| 30 | 0 | 0 | 30 | true | 50 |
| 149 | 0 | 43 | 149 | true | 162 |
| 150 | 0 | 43 | 150 | true | 163 |
| 151 | 0 | 43 | 151 | null | 164 |
| 150 | 70 | 43 | 150 | true | 163 |
| 151 | 70 | 43 | 151 | null | 164 |
| 2000 | 400 | 71 | 2000 | null | 2041 |

## Wiederholen

Beide Blöcke mit dem jeweiligen Dateinamen in `lcnc-gateway/` eines
Auszugs ablegen. Im Python-Umfeld des Gateways aus diesem Ordner starten.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_review778.py
for m in cause sample gap scan pair age; do python3 -B mut778.py "$m"; done
```

Am Kopf bestehen alle sieben Fälle. Die sechs Varianten ändern nur das
geladene Modul im eigenen Prozess. In der Reihenfolge oben scheitern
7, 6, 6, 6, 3 und 2 Fälle an Assertions. Geprüft sind der falsche
Zeitbezug des Ereignisses und der Probe, das Überschreiben des Leseendes,
die mitgezählte Prozesssuche, das unterbrochene Uhrenpaar und die
ausgeschlossene 150-ms-Grenze.

### `test_review778.py`

```python
import json
import os
import time
from types import SimpleNamespace
import pytest
import stall_observer as so
from test_stall_logic import Gateway, MS

AHEAD = 20_000 * MS


@pytest.mark.parametrize("age,pair_ms,scan_ms", [
    (30, 0, 0), (149, 0, 43), (150, 0, 43), (151, 0, 43),
    (150, 70, 43), (151, 70, 43), (2000, 400, 71)])
def test_second_cause(age, pair_ms, scan_ms, monkeypatch, tmp_path):
    now, capture, during_pair = 0, [], False
    def wall():
        nonlocal now, during_pair
        seen = now + AHEAD
        if during_pair:
            now += pair_ms * MS
            during_pair = False
        return seen
    def find(name):
        nonlocal now, during_pair
        if name == "io" and now == 1380 * MS:
            now += (age - 30 - pair_ms) * MS
            during_pair = True
        return []
    def threads(pid):
        nonlocal now
        if now == (1350 + age) * MS:
            now += scan_ms * MS
        return {}
    monkeypatch.setattr(so, "time", SimpleNamespace(
        monotonic_ns=lambda: now, time_ns=wall,
        strftime=time.strftime, gmtime=time.gmtime))
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm", find)
    monkeypatch.setattr(so, "threads", threads)
    monkeypatch.setattr(so._trace, "emit", lambda tag, level=None, **row: capture.append((tag, row)))
    monkeypatch.setattr(so, "switches", lambda pid: min(now // MS, 500))
    o = so.Observer(2, "test.ini", "", tmp_path)
    o.milltask = (7, 1)
    o.status = lambda t: None
    o.fd, fd = os.pipe2(os.O_NONBLOCK)
    g, drain = Gateway(), o.drain
    def send(t):
        frame = g.flow(t * MS)
        assert os.write(fd, frame) == len(frame)
    def read():
        nonlocal now
        if now == 1300 * MS:
            now += 80 * MS
            g.begin(1340 * MS, "abort")
            send(1350)
        return drain()
    o.drain = read
    try:
        for t in range(50, 1301, 50):
            now = t * MS
            if t <= 950:
                g.beat(now)
            send(t)
            o.tick(now, now - o.looked, so.time.monotonic_ns)
        assert o.looked == 1380 * MS
        assert not o.frames.dropped
        now = max(now, 1430 * MS)
        expected_gap = (now - o.looked) // MS
        o.tick(now, now - o.looked, so.time.monotonic_ns)
        assert [r["ms"] for tag, r in capture if tag == "stall.observer_gap"] == (
            [expected_gap] if expected_gap > 150 else [])
        monkeypatch.setattr(so, "switches", lambda pid: now // MS)
        for t in range(now // MS + 50, now // MS + 1201, 50):
            now = t * MS
            g.beat(now)
            send(t)
            o.tick(now, now - o.looked, so.time.monotonic_ns)
        rec = json.loads(o.path.read_text())
    finally:
        os.close(o.fd)
        os.close(fd)
        o.buf.close()
    first, second = rec["events"][:2]
    assert rec["events"][-1]["tag"] == "stall.end"
    assert first["source"] == "milltask" and second["source"] == "gateway"
    assert first["wall_ns"] == rec["begin_wall_ns"] == AHEAD + 1050 * MS
    assert second["tag"] == "stall.cause_added" and second["stood_ms"] == 350
    said, = [r for tag, r in capture if tag == "stall.cause_added"]
    assert second == {"tag": "stall.cause_added", **said}
    assert second["wall_ns"] == AHEAD + 1300 * MS
    assert second["write_wall_ns"] == AHEAD + 1380 * MS
    assert second["write"]["last"]["began_ms_ago"] == 40
    assert second["write"]["stand_age_ms"] == 30 and second["write"]["open"] is True
    sample = rec["samples"][1]
    view = sample["write"]
    print(age, pair_ms, sample["took_ms"], view["stand_age_ms"], view["open"], expected_gap)
    assert sample["wall_ns"] == AHEAD + (1350 + age) * MS
    assert sample["took_ms"] == scan_ms
    assert view["stand_age_ms"] == age and view["last"]["began_ms_ago"] == age + 10
    assert view["open"] is (True if age <= 150 else None)
```

### `mut778.py`

```python
from pathlib import Path
import sys
import types
import pytest

changes = {
    "cause": ('self.notes.write_view(self.looked)', 'self.notes.write_view(now)'),
    "sample": ('self.notes.write_view(at)', 'self.notes.write_view(now)'),
    "gap": ('at, ahead = self.look_up()', 'at, ahead = self.look_up()\n        self.looked = at'),
    "scan": ('(self.clock() - at) / MS', '(self.clock() - now) / MS'),
    "pair": ('if now - before <= MS:', 'if True:'),
    "age": ('age <= FRESH_NS', 'age < FRESH_NS'),
}
case = sys.argv[1]
name = "stall_logic" if case == "age" else "stall_observer"
source = Path(name + ".py").read_text()
a, b = changes[case]
assert source.count(a) == 1
m = types.ModuleType(name)
m.__file__ = str(Path(name + ".py").resolve())
sys.modules[name] = m
exec(compile(source.replace(a, b), m.__file__, "exec"), m.__dict__)
raise SystemExit(pytest.main(["-p", "conftest", "-p", "no:cacheprovider", "-o", "addopts=",
                             "-q", "--tb=short", "test_review778.py"]))
```
