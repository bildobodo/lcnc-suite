# R717 · Gegenproben am 19. Dezember 2026

## A · Replay am Kopf `5ea93cde`

Im unveränderten Worktree `/home/cnc/lcnc-suite-abort` mit dem Python
aus `/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/` ausgeführt.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short scripts/test_select/test_http_paths.py scripts/test_select/test_replay.py scripts/test_select/test_firefox.py
```

205 bestanden. Der erste Block läuft unter `scripts/test_select/`
mit `python3 -B -`. Er übernimmt den geprüften Python-Block aus dem
[R716-Beleg](maschinentag.r716.codex-probes.md) an `32b3b1a9`.
Die Spalten zeigen Fall, Replay-Urteil, Anzahl der über Marken und
über Schlusszeilen gedeckten Kontakte sowie die Request-Klassen.
Jeder Fall vergleicht die Befunde von `judge` und `replay.check`.

```python
from pathlib import Path
previous = Path("/home/cnc/lcnc-suite/docs/reviews/maschinentag.r716.codex-probes.md")
exec(previous.read_text().split("```python\n")[1].split("```")[0])

def via_fetch(second):
    r = Rec().pageclosing(1,[N1]).req("a",path,method="POST",qkeys=q,t=2)
    r.act("a","handler").act("a","fetch",op="op1").act("a","fulfill",status=200,response=True)
    contact(r,mark,"fetch:op1").end("a")
    return contact(r,second)

probe("fetch_same",via_fetch(mark))
probe("fetch_other",via_fetch(N1+".2"))
r = Rec().pageclosing(1,[N1]).req("a",path,method="POST",qkeys=q,t=2).act("a","catch-all")
contact(r,mark,"req:a").end("a")
r.req("b",path,method="POST",qkeys=q,t=3).act("b","catch-all")
probe("two_ids_same", contact(r,mark,"req:b").end("b"))
probe("closed_marked", contact(late(),mark,closed=True,status=None))
probe("font", Rec().closing(1).req("a","/font.woff",t=2).contact("/font.woff",None))
r = Rec().req("a",path,method="POST",qkeys=q).act("a","catch-all")
probe("routed_no_close_nonce", contact(r,mark,"req:a").end("a"))
```

```text
routed_and_idless FAIL 0 0 {'fallback': 1}
late_foreign FAIL 0 0 {'closing': 1}
late_zero FAIL 0 0 {'closing': 1}
late_get FAIL 0 0 {'closing': 1}
late_unmarked FAIL 0 0 {'closing': 1}
late_spare FAIL 1 0 {'closing': 1}
late_closed FAIL 0 0 {'closing': 1}
closed_no_value FAIL 0 0 {}
nonce_dashes FAIL 0 0 {}
mark_suffix FAIL 0 0 {}
no_nonce_or_request FAIL 0 0 {}
single PASS 1 0 {}
double FAIL 0 0 {}
fetch_same FAIL 0 0 {'fetch-fallback': 1}
fetch_other PASS 1 0 {'fetch-fallback': 1}
two_ids_same FAIL 0 0 {'fallback': 2}
closed_marked PASS 1 0 {'closing': 1}
font PASS 0 1 {'closing': 1}
routed_no_close_nonce PASS 0 0 {'fallback': 1}
```

Die ersten 13 Zeilen wiederholen R716. Die zwei zusätzlichen
Duplikate scheitern auch über eine Fetch-ID und bei zwei verschiedenen
Request-IDs. Die vier übrigen Kontrollen bestehen. `closed_marked`
verwendet die neue Protokollform des Mocks aus dem Zweig `close`.

Zusätzlich gelesen habe ich `~/gate-tmp/rg-beacon2.json` und die
Dateien `replay.json`, `firefox-replay.json` und `browser-full.log`
daneben in `rg-beacon2.logs/`. Beide Replays melden PASS ohne Befund.
Chromium deckt einen Kontakt über seine Marke und einen über einen
synthetischen Sprung. Beide Browser haben null Deckungen über
Schlusszeilen. Der Browserlauf hat 1365 bestandene Tests, einen
Fehlschlag und 11 ausgelassene Tests. Die getrennten Läufe unter
`~/claude-work/beacon/glide-20261219T100551` und
`~/claude-work/beacon/tail-20261219T100729` nennen denselben Kopf und
20 bzw. 11 bestandene Tests. In `r716/mut.log` stehen elf rote Mutanten.

## C und D · Zwei endliche Modelle der Planregeln

Der erste Teil zählt alle Gesamtordnungen zweier aufeinanderfolgender
Schreibungen und einer Lesung für drei Nutzfelder durch. Innerhalb
jedes Fadens steht die Reihenfolge fest. Die Werte der Nutzfelder
bezeichnen ihre Generation. Ohne Versionsumlauf gibt es drei gültige
Lesungen und keine angenommene Mischung. Das ist eine Kontrolle des
Arguments für einen kleinen Fall. Ein Test der späteren C-Implementierung
steht noch aus.

Der zweite Teil vergleicht die in v6 definierte Halbkreisregel für
32 Bit mit exakter Gleichheit. Beide Eingaben gelten hier als bekannt.
Für `follows` sind die übrigen Bedingungen im Beispiel erfüllt.

```python
from itertools import combinations

# Ein Schreibfaden veröffentlicht zweimal je drei Felder.
# Der Leser liest Version, Felder und Version in dieser Reihenfolge.
writes = [(i, k) for k in (1,2) for i in (0,1,2,3,0)]
reads = [0,1,2,3,0]
accepted = rejected = 0
for slots in combinations(range(len(writes)+len(reads)), len(reads)):
    w, sample, state = iter(writes), [], [0,0,0,0]
    for pos in range(len(writes)+len(reads)):
        if pos in slots:
            sample.append(state[reads[len(sample)]])
        else:
            i, k = next(w)
            state[i] = state[0]+1 if i == 0 else k
    if sample[0] == sample[4] and sample[0] % 2 == 0:
        assert sample[1:4] == [sample[0]//2]*3
        accepted += 1
    else:
        rejected += 1
print("accepted",accepted,"rejected",rejected)

for serial,echo in [(41,41),(41,42),(2**31-1,-2**31),(-2**31+3,2**31-5)]:
    reached = ((echo-serial) & 0xffffffff) < 2**31
    print("serial",serial,"echo",echo,"reached",reached,"equal",echo==serial)
```

```text
accepted 3 rejected 3000
serial 41 echo 41 reached True equal True
serial 41 echo 42 reached True equal False
serial 2147483647 echo -2147483648 reached True equal False
serial -2147483645 echo 2147483643 reached False equal False
```

## D · Spindelstatus bei fehlerhafter Motion-Lesung

Isolierter C++-Auszug aus den lokalen Quellen von LinuxCNC 2.9.4.
Er verwendet `determineState`, den Zustandswechsel in `emcTaskUpdate`,
`emcSpindleUpdate`, `emcSpindleAbort`, die frühe Rückkehr in
`emcMotionUpdate`, den E-Stop-Zweig und das Setzen des Echos der
Task-Schleife. Der Block liest diese Teile an den angegebenen
Zeilen ein und baut nur ein temporäres Programm.

**Fehlereingaben.** Der Test gibt die Task-Nummern und den I/O-E-Stop
vor. Er lässt das Lesen von Motion dreimal und jeden Aufruf von
`emcSpindleOff` scheitern. Die Abschaltung der Trajektoriensteuerung
gelingt. Die übrigen Befehle sind Attrappen. Die vereinfachte
Berechnung von `traj.enabled` übernimmt bei der erfolgreichen Lesung
das vorgegebene Bit. Die letzte Zeile stellt als Kontrolle den
gemeldeten AUS-Zustand her. `off_failed` zählt die aufgerufenen
fehlgeschlagenen Abschaltungen, `input_dir` ist die vorgegebene
Richtung in den simulierten Motion-Daten.

Der Versuch prüft, was sich aus diesen Feldern bei solchen Fehlern
ableiten lässt. Er misst weder deren Häufigkeit noch die Wirkung einer
realen Abschaltkette. Kein LinuxCNC-Prozess, keine Verbindung zur Maschine.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import run

src = Path.home()/"claude-work/softlimit/upstream-2.9.4"
task = Path.home()/"claude-work/bg/upstream-2.9.4/src/emc/task/emctask.cc"
def part(file, first, last):
    return "\n".join((src/file).read_text().splitlines()[first-1:last]) + "\n"

code = """
#include <cstdio>
enum EMC_TASK_STATE_ENUM { EMC_TASK_STATE_ESTOP, EMC_TASK_STATE_ESTOP_RESET, EMC_TASK_STATE_ON,
       EMCMOT_MOTION_COORD_BIT=2, SS_ENABLED=1 };
struct EMC_SPINDLE_STAT {
    int enabled, direction, speed, spindle_override_enabled, brake, orient_state,
        orient_fault, spindle_scale, scale;
};
struct Motion {
    struct { int enabled, spindles; } traj;
    EMC_SPINDLE_STAT spindle[1];
};
struct Status {
    Motion motion;
    struct { struct { int estop; } aux; struct { int mist, flood; } coolant;
             struct { int on; } lube; } io;
    struct { EMC_TASK_STATE_ENUM state; } task;
    int echo_serial_number;
} status, *emcStatus=&status;
struct { int serial_number; } command, *emcCommand=&command;
struct MotionData {
    int motionFlag, enables_queued, enables_new;
    EMC_SPINDLE_STAT spindle_status[1];
} actual, emcmotStatus;
int read_error;
int usrmotReadEmcmotStatus(MotionData *dst) {
    if (read_error) return -1;
    *dst = actual;
    return 0;
}
""" + part(task,418,429) + part("taskintf.cc",1977,1996) + """
int emcMotionUpdate(Motion *stat) {
""" + part("taskintf.cc",2007,2009) + """
    stat->traj.enabled = actual.motionFlag & 1;
    int r4;
""" + part("taskintf.cc",2041,2041) + """
    return r4;
}
enum { EMC_ABORT_AUX_ESTOP, EMC_ABORT_TASK_STATE_NOT_ON };
void emcTaskAbort(){} void emcIoAbort(int){} void emcJointUnhome(int){}
void mdi_execute_abort(){} void emcAbortCleanup(int){} void emcTaskPlanSynch(){}
void emcCoolantMistOff(){} void emcCoolantFloodOff(){} void emcLubeOff(){}
void emcTrajDisable(){ actual.motionFlag=0; }
int attempts=0;
int emcSpindleOff(int){ ++attempts; return -1; }
""" + part("taskintf.cc",1899,1902) + """
void frame(int echo, int estop, int fail) {
    command.serial_number = echo;
    status.io.aux.estop = estop;
    read_error = fail;
""" + part("emctaskmain.cc",3411,3438) + """
    auto *stat=&status.task;
""" + part(task,692,700) + part("emctaskmain.cc",3544,3544) + """
    const char *labels[] = {"ESTOP","ESTOP_RESET","ON"};
    std::printf("echo=%d task=%s traj=%d spindle=%d dir=%d input_dir=%d read_error=%d off_failed=%d\\n",
        status.echo_serial_number,labels[status.task.state],status.motion.traj.enabled,
        status.motion.spindle[0].enabled,status.motion.spindle[0].direction,
        actual.spindle_status[0].direction,read_error,attempts);
}
int main() {
    status.motion.traj.spindles=1;
    actual.motionFlag=1;
    frame(40,0,0);
    actual.spindle_status[0].speed=1200;
    actual.spindle_status[0].direction=1;
    frame(41,0,1);
    frame(42,1,1);
    frame(42,1,1);
    frame(42,1,0);
    frame(42,0,0);
    actual.spindle_status[0].speed=actual.spindle_status[0].direction=0;
    frame(43,0,0);
}
"""
with TemporaryDirectory() as tmp:
    exe = Path(tmp)/"probe"
    run(["g++","-std=c++17","-x","c++","-","-o",exe],input=code,text=True,check=True)
    run([exe],check=True)
```

```text
echo=40 task=ON traj=1 spindle=0 dir=0 input_dir=0 read_error=0 off_failed=0
echo=41 task=ON traj=1 spindle=0 dir=0 input_dir=1 read_error=1 off_failed=0
echo=42 task=ESTOP traj=1 spindle=0 dir=0 input_dir=1 read_error=1 off_failed=2
echo=42 task=ESTOP traj=1 spindle=0 dir=0 input_dir=1 read_error=1 off_failed=3
echo=42 task=ESTOP traj=0 spindle=1 dir=1 input_dir=1 read_error=0 off_failed=4
echo=42 task=ESTOP_RESET traj=0 spindle=1 dir=1 input_dir=1 read_error=0 off_failed=4
echo=43 task=ESTOP_RESET traj=0 spindle=0 dir=0 input_dir=0 read_error=0 off_failed=4
```

Die beiden Zeilen mit `ESTOP` und `traj=1` stammen aus unterschiedlichen
Schleifendurchläufen. Beide zeigen AUS, obwohl die simulierte Richtung
weiter +1 ist. Die erste erfolgreiche Lesung zeigt gleichzeitig
`traj=0` und `spindle=1`. Auch nach Rücknahme des I/O-E-Stop bleibt
diese Kombination im Modell sichtbar. Erst in der letzten Zeile
meldet die erfolgreiche Lesung beide Felder der Spindel als null.
