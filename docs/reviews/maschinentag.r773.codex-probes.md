# R773 · Gegenproben zum Stall-Beobachter

Stand `971ec022` aus einem eigenen Git-Auszug auf aarch64. Keine laufende
Steuerung, keine Übernahme der LAN-Simulation. Die Tests verwenden
Testprozesse und lokale Pipes. Die Bash-Probe protokolliert ausschließlich
die Argumente, die die Aufräumroutine zum Löschen übergeben würde.

## Ergebnisse am Kopf

Die 13 neuen pytest-Fälle werden alle rot. Das sind teils unterschiedliche
Nachweise für denselben Fehler. Die Buchstaben stehen auch in der Ausgabe
bei `pytest -s`.

| Fall | Beobachtung |
|---|---|
| A | `state reset` dauert 46 ms. Vor dem nächsten Versand beginnt `jog`. Der Stand kommt zuerst. `write.slow` hat `call=1, op=null, complete=true`. |
| B | Nach `mdi` (1, 2 ms, returned) geht der Beginn von `abort` (2) verloren. Vor dem nächsten Stand heißt die letzte Schreibung `mdi` (1), jetzt mit 43 ms und `raised` von 2. |
| C | Der Stand kennt das Ende von `abort` (46 ms). Dessen Ringpaket scheitert danach an der Pipe. Der nächste Stand liefert nur `write.unseen` und `stall.notes_lost`. |
| D | 128 Paare stehen im vollen Ring. Nach dem Stand gehen Beginn und Ende von Nr. 129 verloren. Vor dem nächsten Stand kommen alle 128 alten Enden an. Nr. 129 wird mit `complete=true, unseen=0` gemeldet, dazu `stall.notes_lost.writes=2`. |
| E | Zwei aufeinanderfolgende stehende `milltask`-Identitäten im selben Vorfall. Nur die zweite kommt zurück. `stall.end` sagt `recovered`, die erste fehlt. |
| F | Die simulierte Argumentliste für `/a/m.ini.bak` passt zu `/a/m.ini`. Die Argumentliste für `/a/Fräse.ini` passt nicht einmal zu sich selbst. |
| G | Scheitert beim optionalen zweiten FIFO nur `mktemp`, endet der Bash-Ausschnitt mit Status 1 vor der Marke `GATEWAY`. |
| H | Beim frühen Ausstieg erhält das ersetzte `rm` neben dem Log-FIFO auch `inherited-not-mine` aus der Umgebung. |
| I | Im vollen Ring liegt eine langsame Nr. 1. Nr. 129 geht beim Erzeugen verloren. Der Stand nennt zuerst Nr. 129 mit `unseen=129`, obwohl 128 noch folgen. Nach der Zustellung fehlt die langsame Nr. 1 dauerhaft. |
| J | Mit echten lokalen Argumentlisten der Test-Fixture ergeben exakter Pfad und Präfix unter `Mill` und dann unter `Fräse` die Trefferfolge `[True, True, False, False]`. Erwartet ist `[True, False, True, False]`. |
| K | Ein einziges nicht als UTF-8 lesbares `stalls/damaged.json` führt zu `UnicodeDecodeError`, Rückgabewert 1 und fehlendem `bundle.json`. |

**Unabhängige Kontrolle für A und D.** `test_sender` verwendet
`put_begin`, `put_end`, `send_ring`, `send_stand` und für A `round_once`
aus dem unveränderten C-Code. Die Aufrufreihenfolge und die Ereigniszeiten
sind vorgegeben. Für D wird der Sender zwischen Stand und Entnahme
angehalten, dann wird der Ring in vier Paketen geleert. Beide Befunde
erscheinen auch hier. In beiden Fällen verwirft der Decoder **0 Bytes**.
Die 44 und 46 ms sind Testwerte, keine Laufzeitmessungen.

## Wiederholung

Die drei Blöcke in einer Kopie von `lcnc-gateway/` am genannten Stand
ablegen. Benötigt werden die Projekt-Testumgebung, `cc`, die Nachbardateien
im Repository und für die Prozessprobe ein lesbares eigenes `/proc`.
G und H prüfen die konkreten Starter-Ausschnitte dieses Kopfes. Bei einer
geänderten Aufteilung des Starters die Initialisierung und die Zuweisung
des eigenen Pfads im Test mitziehen.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_review773.py
python3 -B blocked773.py
```

### `test_review773.py`

```python
import os
import io
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_stall_logic import Gateway, Reader, Watch, MS
import stall_observer as obs


def test_a_stand_before_the_batch():
    g, r = Gateway(), Reader()
    r.read(g.flow(0))
    g.begin(MS, "state reset")
    r.read(g.send(1))
    g.end(47*MS)
    g.begin(48*MS, "jog")
    got = r.read(g.flow(50*MS)) + r.read(g.stand(100*MS))
    print("A", got, r.notes.write_view(101*MS))
    assert [(e["call"], e["op"]) for e in got if e["tag"] == "write.slow"] == [(1, "state reset")]


def test_dropped_begin():
    g, r = Gateway(), Reader()
    r.read(g.flow(0))
    g.begin(MS, "mdi")
    g.end(3*MS)
    r.read(g.send(1) + g.stand(50*MS))
    g.begin(51*MS, "abort")
    g.send(1, pipe_full=True)
    g.end(94*MS, outcome=2)
    r.read(g.send(1))
    v = r.notes.write_view(96*MS)
    print("B", v)
    assert v.get("last", {}).get("call") != 1 or v["last"].get("ms") == 2.0


def test_slow_end_seen_in_a_stand_then_pipe_full():
    g, r = Gateway(), Reader()
    r.read(g.flow(0))
    g.begin(MS, "abort")
    r.read(g.send(1))
    g.end(47*MS)
    got = r.read(g.stand(50*MS))
    g.send(1, pipe_full=True)
    got += r.read(g.stand(100*MS))
    print("C", got)
    assert any(e["tag"] == "write.slow" and e["op"] == "abort" for e in got)


def test_old_backlog_hides_a_new_overflow():
    g, r = Gateway(), Reader()
    r.read(g.flow(0))
    for i in range(128):
        g.begin((1+2*i)*100000, "jog")
        g.end((2+2*i)*100000)
    assert len(g.ring[1]) == 256
    r.read(g.stand(50*MS))
    g.begin(51*MS, "state reset", lose=True)
    g.end(95*MS, lose=True)
    got = r.read(g.send(1)) + r.read(g.stand(100*MS))
    print("D", got)
    assert not any(e.get("complete") is True for e in got)


def test_identity_does_not_disappear():
    w = Watch().run(500).run(800, task=False, beat=False)
    w.run(800, task=False, task_ident=2, beat=False)
    w.run(1200, task_ident=2)
    print("E", w.out)
    assert "identity_changed" in str(w.out)


def resolve(ini, actual):
    ob = obs.Observer(os.getpid(), ini, "", Path("."))
    raw = b"milltask\0-ini\0" + os.fsencode(actual) + b"\0"
    with patch.object(obs.session_bind, "find_pids_by_comm", return_value=[14]), \
         patch.object(obs.session_bind, "proc_start_ticks", return_value=21), \
         patch.object(obs._trace, "emit"), patch("builtins.open", return_value=io.BytesIO(raw)):
        ob.resolve(MS)
    ob.buf.close()
    print("F", ini, actual, ob.milltask)
    return ob.milltask


def test_exact():
    assert resolve("/a/m.ini", "/a/m.ini") == (14, 21)
    assert resolve("/a/m.ini", "/a/m.ini.bak") is None


def test_utf8():
    assert resolve("/a/Fräse.ini", "/a/Fräse.ini") == (14, 21)


def test_pipe_optional():
    src = Path("../lcnc-suite").read_text()
    fn = src[src.index("_prepare_stall_notes()"):src.index("_start_observer()")]
    script = """set -euo pipefail
GATEWAY_DIR=.
timeout() { echo build-ok; }
_log() { :; }
mktemp() { return 1; }
mkfifo() { return 1; }
""" + fn + "\n_prepare_stall_notes PROD\necho GATEWAY"
    rc = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    print("G", rc.returncode, rc.stdout, rc.stderr)
    assert "GATEWAY" in rc.stdout


def test_sender():
    subprocess.run(["cc", "-std=gnu11", "-O2", "-pthread", "review773.c", "-o", "sender773"], check=True)
    observed = []
    for case in ("A", "D"):
        raw = subprocess.check_output(["./sender773", case])
        r = Reader()
        got = r.read(raw)
        print("native", case, "dropped", r.frames.dropped, got)
        assert r.frames.dropped == 0
        slow, = [e for e in got if e["tag"] == "write.slow"]
        observed.append((slow["op"], slow["complete"]))
    assert observed[0] == ("state reset", True) and observed[1][1] is not True


def test_cleanup_only_own_pipe():
    trap = next(line for line in Path("../lcnc-suite").read_text().splitlines()
                if line.startswith("trap ") and "_EXIT_RC" in line)
    # No real rm. Only print what the launcher's exit trap would remove.
    script = """set -euo pipefail
LCNC_FIFO=my-log
rm() { printf 'would remove %s\\n' "$@"; }
_reap_children() { :; }
_log() { :; }
""" + trap + "\nexit 1\n"
    env = {**os.environ, "LCNC_STALL_PIPE": "inherited-not-mine"}
    rc = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
    print("H", rc.stdout)
    assert "inherited-not-mine" not in rc.stdout


def test_prior_slow_still_in_ring():
    g, r = Gateway(), Reader()
    r.read(g.flow(0))
    g.begin(MS, "mdi")
    g.end(45*MS)
    for i in range(127):
        g.begin(46*MS + 100000*i, "jog")
        g.end(46*MS + 100000*i + 50000)
    assert len(g.ring[1]) == 256
    g.begin(60*MS, "abort", lose=True)
    g.end(104*MS, lose=True)
    got = r.read(g.flow(105*MS)) + r.read(g.stand(155*MS))
    print("I", got)
    assert [e["call"] for e in got if e["tag"] == "write.slow"].count(1) == 1


def test_local_milltask(tmp_path):
    from test_stall_observer import Stage
    seen = []
    for suffix in ("Mill", "Fräse"):
        root = tmp_path / suffix
        root.mkdir()
        stage = Stage(root)
        try:
            for ini in (str(stage.ini), str(stage.ini)[:-1]):
                ob = obs.Observer(stage.gw.pid, ini, "", root)
                with patch.object(obs._trace, "emit"):
                    ob.resolve(MS)
                seen.append(ob.milltask is not None and ob.milltask[0] == stage.mill.pid)
                ob.buf.close()
        finally:
            stage.close()
    print("J", seen)
    assert seen == [True, False, True, False]


def test_bundle_with_unreadable_text(tmp_path):
    import sys
    folder = tmp_path / "stalls"
    folder.mkdir()
    (folder / "damaged.json").write_bytes(b"\xff")
    out = tmp_path / "out"
    rc = subprocess.run([sys.executable, "../scripts/trace-bundle.py",
                         "--log-dir", str(tmp_path), "--out", str(out)],
                        capture_output=True, text=True, timeout=5)
    print("K", rc.returncode, rc.stderr.splitlines()[-1], (out/"bundle.json").exists())
    assert (out / "bundle.json").is_file()
```

### `review773.c`

```c
#include "native/stallnote.c"
#include <stdlib.h>

/* Real producer, snapshot, sender and CRC. Pipe output read by the test.
 * Use fixed event times, without a racing background thread. */
static shared_t sh;
static sender_t s = {.fd = STDOUT_FILENO};
static producer_t *p = &sh.p[P_WRITE];
static const uint64_t ms = 1000000;

static void start(const char *kind, uint64_t t) {
    uint64_t k[2] = {0};
    memcpy(k, kind, strlen(kind));
    put_begin(p, t, k[0], k[1]);
}

static void stand(void) {
    if (!send_stand(&s, &sh)) abort();
}

int main(int argc, char **argv) {
    if (argc != 2) return 1;
    crc_init();
    stand();
    uint64_t t = now_ns();
    if (argv[1][0] == 'A') {
        start("state reset", t);
        send_ring(&s, p);
        usleep(50000);
        put_end(p, t + 46*ms, 0, 46*ms);
        start("jog", t + 47*ms);
        uint64_t due = 0;
        round_once(&s, &sh, now_ns(), &due);
    } else {
        for (int i = 0; i < 128; i++) {
            start("jog", t);
            put_end(p, t + 50000, 0, 50000);
            t += 100000;
        }
        usleep(50000);
        stand();
        t = now_ns();
        start("state reset", t);
        usleep(45000);
        put_end(p, t + 44*ms, 0, 44*ms);
        for (int j = 0; j < 4; j++) send_ring(&s, p);
    }
    usleep(50000);
    stand();
    return 0;
}
```

## Fall 17 · Blockierter Sender

`blocked773.py` startet den nativen Sender in einem eigenen Kindprozess
über `stallnote_start_fd`. Für diesen Versuch blockiert die Schreibseite
einer 4096-Byte-Pipe. Nach einem gültigen Stand und Schlag bleibt der
Leser offen und entnimmt nichts mehr. Die Elternseite wertet die zuletzt
empfangenen Daten weiter aus. Das ist eine gezielte Probe der Trennung
von Erzeuger, Sender und Auswertung. Im regulären Start öffnet die
Bibliothek den FIFO mit `O_NONBLOCK`.

Beobachtet wurden `stall.begin` nach 303 ms, `silent=True`, `open=None`,
Standalter 535 ms und der Faden `stallnote` im Zustand `S` mit
`wchan=pipe_write`. Der Erzeuger rief innerhalb einer Sekunde 49-mal
die Schlagfunktion auf. Der Versuch belegt weder einen Fehlerkanalstau
im historischen LinuxCNC-Code noch eine Latenzobergrenze.

### `blocked773.py`

```python
import ctypes
import fcntl
import os
import sys
import subprocess
import time
from pathlib import Path
import stallnote
from stall_logic import MS
from stall_observer import Observer, threads


def send(fd):
    lib = ctypes.PyDLL(str(stallnote.library()))
    assert lib.stallnote_start_fd(fd) == 0
    lib.stallnote_beat(1, 7, 8)
    print("ready", flush=True)
    input()
    ticks = 0
    for i in range(512):
        lib.stallnote_begin(b"mdi")
        lib.stallnote_end(0)
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        lib.stallnote_beat(1, 7, 8)
        ticks += 1
        time.sleep(.020)
    print(ticks, flush=True)


def check():
    assert stallnote.build()["ok"]
    rd, wr = os.pipe()
    os.set_blocking(rd, False)
    fcntl.fcntl(wr, fcntl.F_SETPIPE_SZ, 4096)
    with subprocess.Popen([sys.executable, __file__, str(wr)], pass_fds=(wr,),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as sub:
        os.close(wr)
        obs = Observer(sub.pid, "", "", Path("."))
        obs.fd = rd
        assert sub.stdout.readline().strip() == "ready"
        time.sleep(.08)
        obs.drain()
        assert obs.notes.beat and obs.notes.stand
        obs.see_beat(time.monotonic_ns())
        sub.stdin.write("start\n")
        sub.stdin.flush()
        rows = []
        # Keep the read end open, stop draining, continue evaluating the last data.
        for i in range(10):
            time.sleep(.05)
            now = time.monotonic_ns()
            obs.see_beat(now)
            rows += obs.incidents.tick(now)
        w = obs.notes.write_view(now)
        sender = [info for info in threads(sub.pid).values() if info[0] == "stallnote"]
        count = int(sub.stdout.readline())
        print(rows, obs.notes.silent(now), w, sender, count)
        assert rows[0]["source"] == "gateway" and obs.notes.silent(now)
        assert w["open"] is None and count > 15
        assert sender and "pipe_write" in sender[0][2]
        os.close(rd)
        obs.buf.close()


if __name__ == "__main__":
    check() if len(sys.argv) == 1 else send(int(sys.argv[1]))
```

## Bestehende Tests

123 Tests der sechs Dateien grün, einschließlich der C-Prüfungen und
der Prozessproben. Dazu ein grüner Test der Installationsauswertung.
Der erste Lauf in der eingeschränkten Sandbox blieb stecken und wurde
beendet. Gezählt ist der vollständige, separat gestartete Wiederholungslauf.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_stall_logic.py test_stall_observer.py test_stallnote.py \
  test_stallnote_gateway.py test_trace_bundle.py test_trace_rotation.py
cd ..
python3 -B -m pytest -p no:cacheprovider -o addopts='' -q --tb=short \
  scripts/test_install_probe.py::test_the_stall_observer_passes_only_when_it_watches_this_gateway
```
