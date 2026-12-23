# R777 · Zeitbezug der Befehlsdaten in der Vorfallsdatei

Stand `89f4810a8f18d3e377133435981de0e8bf211b78`, eigener Git-Auszug
auf aarch64. Die neuen Fälle speisen die Rahmen der mitgelieferten
Gateway-Fixture in eine lokale Pipe. Sie verwenden eine vorgegebene Uhr
in Millisekunden, einen simulierten Prozesszähler und den Dateischreiber
des Beobachters. Die Urteile beruhen auf dem wieder eingelesenen JSON.
Es gingen keine Befehle an eine Steuerung.

## Wiederholungen am Kopf

- 253 Tests aus `test_stall_logic.py`, `test_stall_truth.py`, `test_stall_observer.py`, `test_stallnote.py`, `test_stallnote_gateway.py`, `test_trace_bundle.py`, `test_trace_rotation.py` sowie die Auswertung der Installationsprobe grün.
- Die 43 pytest-Fälle aus [R773](maschinentag.r773.codex-probes.md),
  [R774](maschinentag.r774.codex-probes.md), [R775](maschinentag.r775.codex-probes.md)
  und [R776](maschinentag.r776.codex-probes.md) bestehen unverändert.
  In V ergeben alle vier Pausenlagen `(null, 550, null)`. W mit echter
  Wartezeit ergibt bei 850,3 ms zwischen den Abfragen eine Untergrenze
  von 503 ms und eine offene Dauer. In X endet der Vorfall bei Pause vor
  der Lesung erst bei 5350 ms, die Dauer bleibt offen.
- Die separate Probe `blocked773.py` zu Fall 17 benötigt jetzt zwei
  Zeitargumente. Im Auszug wurde der Zeitpunkt für den ersten Aufruf
  einmal als `now = time.monotonic_ns()` gelesen und an beiden Stellen
  `obs.see_beat(now, now)` verwendet. Ergebnis mit blockiertem Sender
  in `pipe_write` und 50 Schlagaufrufen des Erzeugers. Beim Auslösen nach
  382 ms ist der Stand 534 ms alt und `open=null`.

## AA · Beginn des Vorfalls und Zeit des Befehlsstands

Der Zähler von `milltask` steigt bis 500. Bei 1050 beginnt die erste
Lesung jenseits der 500-ms-Schwelle. Die vorige Lesung endete bei 1000.
In den beiden Gegenproben vergeht vor dem Lesen der Pipe eine Pause von
80 ms. Damit liegen zwischen den Leseenden 130 ms. Die Behandlung als
normaler Takt ist richtig.

| Ablauf | `begin_wall_ns` abzüglich Uhrversatz, in ms | `events[0].write` | Erste Probe bei Leseende |
|---|---:|---|---|
| Kontrolle, Beginn 1010 | 1050 | offen, vor 40 ms begonnen | 1050, offen, vor 40 ms begonnen |
| Beginn 1090, Stand 1100 | 1050 | offen, vor **−40 ms** begonnen | 1130, offen, vor 40 ms begonnen |
| Beginn 960, Ende 1070, Stand 1100 | 1050 | beendet, vor 90 ms begonnen, **110 ms** gedauert | 1130, beendet, vor 170 ms begonnen |

Der jüngste Stand ist in beiden Gegenproben 30 ms vor dem Leseende
entstanden. Das Ereignis nennt sein Alter mit 0 ms. Beim letzten Fall
war der Befehl zur Zeit 1050 noch offen. Eine eigene Zeit für die
Befehlsansicht würde beide Zeitangaben verständlich machen.

## AB · Alter des Stands in einer späteren Fadenprobe

`abort` beginnt bei 1010. Der letzte Stand stammt von 1050. Die erste
Probe hat ohne Pause `wall_ns` entsprechend 1050, `stand_age_ms=0`,
`open=true`, `began_ms_ago=40`. Die beiden Varianten halten jeweils
nur den Beobachter zwei Sekunden auf, einmal bei der Ausgabe von
`stall.begin` und einmal bei der Prozesssuche in `sample()`.

Beide Proben tragen nun die Zeit 3050. Sie behalten die drei Werte
0, true und 40. Für eine Ansicht bei 3050 sind 2000, null und 2040
zu erwarten. Der letzte bekannte Befehl kann als Historie stehenbleiben.
Auch hier akzeptiert der Test eine ausdrücklich gesondert datierte
Befehlsansicht.

## Wiederholung

Die beiden Blöcke im Git-Auszug unter `lcnc-gateway/` ablegen.
Für die sechs neuen Fälle genügt der erste Befehl. Für den Vergleich
zusätzlich die Testdateien und die zugehörigen C-Quellen aus R773 bis
R776 dort ablegen. Die Projekt-Testumgebung und `cc` verwenden.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_review777.py
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_stall_logic.py test_stall_truth.py test_review773.py test_r774.py test_seq774.py test_review775.py test_mid776.py test_real776.py test_pipe776.py test_bounds776.py test_review777.py
python3 -B try777.py test_review773.py test_r774.py test_seq774.py test_review775.py test_mid776.py test_real776.py test_pipe776.py test_bounds776.py test_review777.py
```

Die zwei Kontrollen sind grün, die vier Gegenproben rot. Im Vergleich
bestehen 224 von 228 Fällen am Kopf. Die Variante im Speicher besteht
228/228. Sie belässt die Bestätigung bei `known`, versieht den
Befehlsstand mit einer eigenen Zeit und berechnet bei der Fadenprobe
Alter und Wandzeit aus derselben Ablesung. Dies ist eine Eingrenzung
der Ursache. Produktdateien und Gate bleiben unberührt.

### `test_review777.py`

```python
import json
import os
import time
from types import SimpleNamespace
import pytest
import stall_observer as so
from test_stall_logic import Gateway, MS

AHEAD = 10_000 * MS


def observe(where, monkeypatch, folder):
    now = 0
    def pause(stage):
        nonlocal now
        if stage == where and now == 1050 * MS:
            now += (80 if stage in ("before_read", "end_during_read") else 2000) * MS
    def find(name):
        if name == "io":
            pause("pids")
        return []
    def emit(tag, **row):
        if tag == "stall.begin":
            pause("emit")
    monkeypatch.setattr(so, "time", SimpleNamespace(
        monotonic_ns=lambda: now, time_ns=lambda: now+AHEAD,
        strftime=time.strftime, gmtime=time.gmtime))
    monkeypatch.setattr(so._trace, "emit", emit)
    monkeypatch.setattr(so.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(so.session_bind, "find_pids_by_comm", find)
    monkeypatch.setattr(so, "threads", lambda pid: {})
    monkeypatch.setattr(so, "switches", lambda pid: min(now // MS, 500))
    o = so.Observer(2, "test.ini", "", folder)
    o.milltask = (7, 1)
    o.status = lambda t: None
    o.fd, fd = os.pipe2(os.O_NONBLOCK)
    g, drain = Gateway(), o.drain
    def send(t):
        data = g.flow(t * MS)
        assert os.write(fd, data) == len(data)
    def read():
        if now == 1050 * MS:
            pause("before_read")
            pause("end_during_read")
            if where == "before_read":
                g.begin(1090 * MS, "abort")
                send(1100)
            elif where == "end_during_read":
                g.end(1070 * MS)
                send(1100)
        return drain()
    o.drain = read
    try:
        for t in range(50, 1051, 50):
            now = t * MS
            if t == 1000 and where == "end_during_read":
                g.begin(960 * MS, "abort")
            if t == 1050 and where in ("plain", "emit", "pids"):
                g.begin(1010 * MS, "abort")
            send(t)
            o.tick(now, now - o.looked, so.time.monotonic_ns)
        assert o.frames.dropped == 0
        rec = json.loads(o.path.read_text())
    finally:
        os.close(o.fd)
        os.close(fd)
        o.buf.close()
    event, sample = rec["events"][0], rec["samples"][0]
    assert event["tag"] == "stall.begin" and event["source"] == "milltask"
    at = (event.get("write_wall_ns", rec["begin_wall_ns"]) - AHEAD) // MS
    sampled = (sample.get("write_wall_ns", sample["wall_ns"]) - AHEAD) // MS
    print(where, at, event["write"], sampled, sample["write"])
    return at, event["write"], sampled, sample["write"]


@pytest.mark.parametrize("where", ["plain", "before_read", "end_during_read"])
def test_start(where, monkeypatch, tmp_path):
    at, w, _, _ = observe(where, monkeypatch, tmp_path)
    if where == "plain":
        assert w["open"] is True and w["last"]["began_ms_ago"] == 40
    elif where == "before_read":
        if w["open"] is True:
            assert at >= 1090 and w["last"]["began_ms_ago"] == at - 1090
    elif w["open"] is False:
        assert at >= 1070


@pytest.mark.parametrize("where", ["plain", "emit", "pids"])
def test_sample(where, monkeypatch, tmp_path):
    _, _, at, w = observe(where, monkeypatch, tmp_path)
    assert w["open"] is (True if at - 1050 <= 150 else None)
    assert w["stand_age_ms"] == at - 1050
    assert w["last"]["began_ms_ago"] == at - 1010
```

### `try777.py`

```python
from pathlib import Path
import sys
import types
import pytest

src = Path("stall_observer.py").read_text()
src = src.replace('            row["write"] = self.notes.write_view(now)',
                  '''            row["write_wall_ns"] = self.looked + self.wall_ahead
            row["write"] = self.notes.write_view(self.looked)''')
src = src.replace("self.notes.silent(now)", "self.notes.silent(self.looked)")
src = src.replace('        self.record["samples"].append({"wall_ns": time.time_ns(), "write": self.notes.write_view(now),',
                  '''        sampled = time.monotonic_ns()
        self.record["samples"].append({"wall_ns": sampled + self.wall_ahead, "write": self.notes.write_view(sampled),''')
module = types.ModuleType("stall_observer")
module.__file__ = str(Path("stall_observer.py").resolve())
sys.modules["stall_observer"] = module
exec(compile(src, "stall_observer_in_memory.py", "exec"), module.__dict__)
raise SystemExit(pytest.main(["-p", "conftest", "-p", "no:cacheprovider", "-o", "addopts=", "-q", "--tb=short",
                             "test_stall_logic.py", "test_stall_truth.py", *sys.argv[1:]]))
```
