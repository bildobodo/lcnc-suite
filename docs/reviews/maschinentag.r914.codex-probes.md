# R914 · Schreibbeginn der Ebene und Anfahrt im nativen Treiber

Geprüft am 31. Dezember 2026 an `22c8c682ccb00d7a10c073eb2447b427356a4103` gegen `c2cf7e37`. Seit R913 ändert `8d8ee368` den Schreibbeginn. `22c8c682` ändert ausschließlich `scripts/twp_local_native.py`.

## MT-I443 · Ergebnis der Gegenproben

Die [Befehlsproben aus R913](maschinentag.r913.codex-probes.md) laufen unverändert im Auszug von `22c8c682`. Die Ereignisschleife verbucht beide Statusbilder zwischen Zulassung und Beginn der ersten Ebenenzeile. In allen vier Fällen war das Startflag bei der Beobachtung noch aus.

| Fall | Revision | MDI-Zeilen | Antwort |
|---|---|---|---|
| Lokal, B 29° → 30° → 29° | 2 → 3 | keine | `ok=false`, `active`, Satzgrund, keine Restore-ID |
| Lokal, B zweimal 29° | 2 | G69, G68.2, M530 | `ok=true`, `active` |
| Fläche, Y 35 → 36 → 35 mm | 6 → 7 | keine | `ok=false`, `none`, Satzgrund |
| Fläche, Y zweimal 35 mm | 6 | G68.2 | `ok=true`, `defined` |

Zwei weitere Kontrollen ersetzen dort anstelle der Statusbilder den Satz durch eine tiefe Kopie mit derselben ID und Revision. Der Callback ruft lokal `gw_local._local_book.select(deepcopy(row))` und bei der Fläche `gw_points._points_replace(deepcopy(row))` auf. Beide Ablehnungen vor dem Schreiben lassen die Ebene unverändert. Damit greift auch der Identitätsvergleich bei gleicher Fassung.

Mit der Testauswahl aus R913 bestehen 205 Pakettests und 67 Untertests, dazu die unveränderten Gegenproben aus R911 (7), R912 (8) und R913 (4). In der Gegenrichtung decken die beiden Pakettests `test_r913_a_picture_computed_while_the_change_begins_lapses` das Verwerfen der noch laufenden Auswertung ab.

## MT-I444 · Zwei verschiedene Statusbilder genügen dem Testtreiber

Die Offline-Probe verwendet die Funktionen `approach` und `_wait` aus dem geprüften Stand. `go` protokolliert nur die Anforderungen. Das erste Bild meldet Kinematik 2, G59 und eine definierte aktive Ebene. Alle drei Posenstempel stehen auf −1e9. Beim ersten Warten ändert sich der Status. Die simulierten Gelenkwinkel bleiben gleich.

| Zweites Bild | Erwartete Aufrufe von `go` | Beobachtet |
|---|---:|---:|
| Aktive Ebene in G59, Stempel passen | 4 | 4 |
| Identity, G54, Stempel passen | 0 | 4 |
| Kinematik 2, G59.3, Stempel passen | 0 | 4 |
| Aktive Ebene in G59, A-Stempel bleibt ungültig | 0 | 0 |

Bei beiden Rahmenwechseln erhält `go` die Folge `G21 G90 G94 F100`, `G0 Z50`, `G0 X-35.000000000 Y40.000000000`, `G0 Z8.000000000`. Das vorige `approach` an `8d8ee368` lehnte schon das erste Bild ab, auch im gewünschten positiven Fall. Die Änderung soll die verspäteten Stempel im weiter gültigen Rahmen zulassen.

Der Wechsel zu Identity/G54 lässt sich im Simulationsprofil getrennt von den Stempeln darstellen. `examples/sim_config/twp/remap_subs/428remap.ngc:24–28,39–45` wechselt die Kinematik und das Koordinatensystem, ohne die drei Stempel zu löschen. Die Probe gibt den Statuswechsel vor. Sie belegt keinen solchen Wechsel im tatsächlichen Lauf.

### Reproduktion aus dem Review-Arbeitsbaum

```bash
reviews="$PWD/docs/reviews"
scratch=$(mktemp -d)
git archive 22c8c682 scripts/native_run.py scripts/twp_local_native.py | tar -x -C "$scratch"
cd "$scratch"
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r914.codex-probes.md" | sed '1d;$d' | python3 -B -
```

```python
import ast
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

def extract(path, name, env):
    tree = ast.parse(Path(path).read_text())
    fn, = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    exec(compile(ast.Module(body=[fn], type_ignores=[]), path, "exec"), env)
    return env[name]

class Clock:
    now = 0.
    def monotonic(self):
        return self.now
    def sleep(self, seconds):
        self.now += seconds
        if self.now >= .005:
            c.status.update(second)

unexpected = []
for label, changes in [
    ("active", {}),
    ("identity", dict(kins_type=0, g5x_index=1)),
    ("other fixture", dict(g5x_index=9)),
    ("unstamped", dict(twp_pose_a=-1e9)),
]:
    clock = Clock()
    c = SimpleNamespace(error=None, record_lock=Lock(), status=dict(
        kins_type=2, g5x_index=6, twp_defined=True, twp_active=True,
        twp_pose_a=-1e9, twp_pose_b=-1e9, twp_pose_c=-1e9))
    second = dict(twp_pose_a=0., twp_pose_b=-28.431706, twp_pose_c=100.155889)
    second.update(changes)
    stat = SimpleNamespace(joint_position=(0., 0., 0., 0., -28.431706, 100.155889),
                           poll=lambda: None)
    wait = extract("scripts/native_run.py", "_wait", dict(time=clock))
    lines = []
    env = dict(time=clock, c=c, nr=SimpleNamespace(_wait=wait), stat=stat,
               go=lines.append, events=[], local=lambda p: p)
    approach = extract("scripts/twp_local_native.py", "approach", env)
    try:
        approach((-35., 40., 8.))
    except RuntimeError as exc:
        print(label, str(exc).split(";")[0])
    print(label, lines)
    if label == "active":
        assert len(lines) == 4
    elif lines:
        unexpected.append(label)
assert not unexpected, unexpected
```

### Vorliegende native Berichte

`31T232159` enthält 7 PASS an `8d8ee368`. `31T232338` am selben Stand enthält 17 PASS und `LOCAL_ERROR` mit „Head alignment unconfirmed“. `31T233505` an `22c8c682` enthält 28 PASS. In `local-events.json` steht ein abweichender Blick mit drei Stempeln von −1e9. `frames=len(odd)` zählt die erfolglosen Abfragen des Treibers. Dieselbe Statusnachricht kann bei 5 ms Abstand mehrfach gelesen werden. Die Zahl allein belegt daher keine Anzahl verschiedener empfangener Bilder.
