# R774 · Gegenproben zum Stillstandsbeobachter

Getestet auf aarch64 in einem eigenen Auszug von
`79e6d5c92c2887198425652dd2ad23c3e6baaf7e`. Kein Zugriff auf eine
laufende Steuerung. Die Zeiten in L bis N sind Eingabewerte.

## Wiederholung von R773

Alle 13 [Gegenproben A–K](maschinentag.r773.codex-probes.md) bestehen
unverändert. A und D laufen auch mit dem C-Sender, beide ohne verworfene
Bytes. A liefert `state reset`, Aufruf 1, 46 ms. B lässt den Namen von
Aufruf 2 offen. C und D liefern jeweils `unseen=1, complete=false`.
I meldet 129 und dann 1 jeweils einmal. E hält den ersten `milltask` mit
`ended=identity_changed` neben dem zweiten fest. J liefert
`[True, False, True, False]`. K schreibt das Manifest.

Die separate Probe `blocked773.py` zu Fall 17 fand den Faden
`stallnote` in `pipe_write`. Beim Auslösen nach 305 ms war der Stand
536 ms alt und `open=null`. Der Testprozess lieferte 47 Schlagaufrufe.

Grün sind außerdem 138 Tests aus den sechs Dateien unten und die
Auswertung der Installationsprobe. Kein vollständiges Gate.

## Neue Proben

| Fall | Tatsächliches Ergebnis an diesem Kopf |
|---|---|
| L | Ein Vorfall mit nur zwei Ursachen. Für Gateway und `milltask` stehen je 4650 ms im Abschluss. Das Gateway stand von 500 bis 1350 und von 4300 bis 5150 ms. Zwischen den beiden Abschnitten kamen 60 Schläge im Raster von 50 ms. |
| M | Gleiche erste Erholung wie in L. Nach drei Sekunden mit Schlägen wird das Gateway gewollt still. Der Abschluss gibt für den ersten Stillstand `off, null` statt der beobachteten 850 ms aus. `not_counted.gateway=off` trifft für den Schlusszeitpunkt zu. |
| N | Ausgabe bei 1050 ms `stall.begin`, bei 3300 ms `stall.observer_gap` über 2000 ms, bei 4300 ms `stall.end` mit `recovered` und 2800 ms für `milltask`. Der Zähler blieb von 500 bis einschließlich 3650 ms gleich. Er bewegte sich erstmals bei 3700 ms. |
| O | Der C-Sender verzeichnet zwei abgewiesene Notizen auf einem anderen Schreibfaden. Für die empfangene langsame Schreibung meldet der Leser zugleich `complete=true, unseen=0`. Diese Zusatzprobe verletzt absichtlich die Annahme eines einzigen Schreibfadens. |
| P | Früher Ausstieg, Fehler von `mktemp`, Fehler von `mkfifo`, Erfolg. Nur bei Erfolg erhält die Aufräumroutine den eigenen Pipe-Namen. Bei beiden Fehlern läuft die Funktion mit leerem exportierten Namen weiter. Die Shell-Funktionen legen keine Pipe an und löschen nichts. |
| Q | 1000 Kombinationen grün. Je drei 44-ms-Schreibungen. Pro Schritt vor oder nach dem Stand senden, jeweils zustellen oder verlieren, oder im Ring lassen. Dazu jeweils geklärter oder ungeklärter Stand. Geprüft werden die genau einmal gemeldeten Aufrufnummern, die Namen und bei bekannter Vollständigkeit die Zahl der in der Pipe verlorenen Enden. Die Ablehnung am vollen Ring prüfen D und I getrennt. |

L und M benutzen die mitgelieferte 50-ms-Uhr. N geht durch
`Observer.tick`, `see_task`, `Source` und `Incidents`. Es gibt keinen
verbundenen Bildschirm. Prozessstart, Wechselzähler und Ausgabe werden
lokal ersetzt. O ruft die C-Funktionen nacheinander aus zwei Fäden auf.
Es gehen keine Befehle an LinuxCNC.

## Wiederholung

Die drei folgenden Quelldateien in einer Kopie von `lcnc-gateway/` am
genannten Stand ablegen. Der Launcher und die Skripte liegen wie im
Repository daneben. Mit der Testumgebung des Projekts ausführen.
L, M, N und die zusätzliche Gegenprobe O sind rot. P und Q sind grün.

```bash
cd lcnc-gateway
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_r774.py test_seq774.py
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_stall_logic.py test_stall_observer.py test_stallnote.py test_stallnote_gateway.py test_trace_bundle.py test_trace_rotation.py
cd ..
python3 -B -m pytest -p no:cacheprovider -o addopts='' -q scripts/test_install_probe.py::test_the_stall_observer_passes_only_when_it_watches_this_gateway
```

### `test_r774.py`

```python
from pathlib import Path
import os
import subprocess
import stall_observer as obs
from test_stall_logic import Watch, Reader, MS


def test_two_stops_while_the_other_source_is_down():
    w = Watch().run(500).run(800, task=False, beat=False)
    w.run(3000, task=False).run(800, task=False, beat=False).run(1200)
    end = w.out[-1]
    print("L", w.tags, end)
    assert end["no"] == 1 and end["tag"] == "stall.end"
    assert [c["ms"] for c in end["causes"] if c["source"] == "gateway"] == [850, 850]


def test_later_off_does_not_rewrite_a_measured_return():
    w = Watch().run(500).run(800, task=False, beat=False)
    w.run(3000, task=False).run(300, task=False, beat_wanted=False).run(1200, beat_wanted=False)
    end = w.out[-1]
    print("M", end)
    assert end["not_counted"]["gateway"] == "off"
    assert [c["ms"] for c in end["causes"] if c["source"] == "gateway"] == [850]


def test_sleep_during_an_existing_stall(monkeypatch, tmp_path):
    monkeypatch.setattr(obs.session_bind, "proc_start_ticks", lambda pid: 1)
    monkeypatch.setattr(obs, "switches", lambda pid: min(t, 500) if t < 3700 else t)
    o = obs.Observer(2, "test.ini", "", tmp_path)
    o.milltask = (7, 1)
    rows = []
    o.say = lambda now, row: rows.append((now // MS, row))
    o.status = lambda now: None
    prev = 0
    for t in [*range(50, 1301, 50), *range(3300, 4801, 50)]:
        o.tick(t * MS, (t - prev) * MS)
        prev = t
    print("N", rows)
    at, end = rows[-1]
    assert end["tag"] == "stall.end"
    assert (at >= 4700, end["causes"][0]["ms"] in (None, 3200)) == (True, True)


def test_other_thread(tmp_path):
    exe = tmp_path / "other"
    subprocess.run(["cc", "-std=gnu11", "-pthread", "-O2", "other774.c", "-o", exe], check=True)
    r = Reader()
    rows = r.read(subprocess.check_output([exe], timeout=3))
    print("O", rows)
    assert any(e["tag"] == "stall.foreign_note" and e["writer"] == 2 for e in rows)
    assert not any(e.get("complete") is True for e in rows)


def test_launcher():
    src = Path("../lcnc-suite").read_text()
    init = src[src.index('_OWN_STALL_PIPE=""'):src.index("\n", src.index("trap '_EXIT_RC="))]
    fn = src[src.index("_prepare_stall_notes()"):src.index("_start_observer()")]
    fake = """set -euo pipefail
LCNC_FIFO=my-log
GATEWAY_DIR=/unused
timeout(){ echo ok; }
_log(){ :; }
_reap_children(){ :; }
rm(){ echo "cleanup $*"; }
mktemp(){ if [[ $SCENARIO == tmp ]]; then return 1; fi; echo owned; }
mkfifo(){ [[ $SCENARIO != fifo ]]; }
"""
    for mode in ["early", "tmp", "fifo", "ok"]:
        script = fake + init + "\n" + fn + """
if [[ $SCENARIO == early ]]; then exit 0; fi
_prepare_stall_notes PROD
printf 'pipe=%s\\n' "$LCNC_STALL_PIPE"
"""
        env = dict(os.environ, SCENARIO=mode, LCNC_STALL_PIPE="inherited", _OWN_STALL_PIPE="also-inherited")
        got = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, check=True)
        print("P", mode, got.stdout.splitlines())
        assert got.stdout.splitlines()[-1] == "cleanup -f my-log" + (" owned" if mode == "ok" else "")
        if mode != "early":
            assert got.stdout.splitlines()[-2] == ("pipe=owned" if mode == "ok" else "pipe=")
```

### `other774.c`

```c
#include "native/stallnote.c"
#include <assert.h>
static shared_t sh;
static sender_t sender = {.fd = STDOUT_FILENO};

static void *other(void *arg) {
    stallnote_begin("abort");
    usleep(55000);
    stallnote_end(0);
    return arg;
}

int main(void) {
    pthread_t thread;
    crc_init();
    atomic_store(&g_sh, &sh);
    assert(send_stand(&sender, &sh));
    stallnote_begin("mdi");
    usleep(55000);
    stallnote_end(0);
    assert(!pthread_create(&thread, NULL, other, NULL));
    assert(!pthread_join(thread, NULL));
    send_ring(&sender, &sh.p[P_WRITE]);
    assert(send_stand(&sender, &sh));
    return 0;
}
```

### `test_seq774.py`

```python
from itertools import product
from test_stall_logic import Gateway, Reader, MS

def test_sequences():
    options = list(product(("before", "after"), (False, True), (0, 1)))
    options += [("later", False, v) for v in (0, 1)]
    total = 0
    for steps in product(options, repeat=3):
        g, r = Gateway(), Reader()
        r.read(g.stand(0))
        expected, got, pending = set(), [], set()
        missing = 0
        def send(drop):
            nonlocal missing
            if drop:
                missing += len(pending)
            else:
                expected.update(pending)
            pending.clear()
            assert r.read(g.send(1, pipe_full=drop)) == []
        def snap(t, valid):
            nonlocal missing
            g.clear[1] = valid
            rows = r.read(g.stand(t * MS))
            for row in rows:
                if row["tag"] == "write.slow":
                    if row["complete"] is not None:
                        assert row["unseen"] == missing
                        assert row["complete"] == (missing == 0)
                    assert row["op"] == "op" + str(row["call"])
                    got.append(row["call"])
            missing = 0
        for i, (when, drop, valid) in enumerate(steps, 1):
            g.begin((50*i-49)*MS, "op"+str(i))
            g.end((50*i-5)*MS)
            pending.add(i)
            if when == "before":
                send(drop)
            if valid:
                expected.add(i)
            snap(50*i, valid)
            if when == "after":
                send(drop)
        send(False)
        expected.add(3)
        snap(200, 1)
        snap(250, 1)
        assert sorted(got) == sorted(expected), (steps, got, expected)
        total += 1
    print("Q", total)
```
