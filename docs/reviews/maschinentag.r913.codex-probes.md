# R913 · MT-I443 am Beginn der ersten Ebenenzeile

Geprüft an `a57960b3b7986b9c942c0ce2acbd12371cd292bc` gegen `c2cf7e37`, 31. Dezember 2026. Neu seit R912 ist der Commit auf `273c3695`.

## Gegenprobe

Die beiden früheren Fälle beim G54-Lesen bestehen. Für die neue Probe hält der Test den Schreibthread nach `admit()` bei der Rechteprüfung in `gw_lane.py:795` an. Auf der Ereignisschleife liefert die mitgelieferte Funktion `status_pictures` zwei Bilder an den jeweiligen Statusbeobachter. Das zweite Bild hat bereits wieder den ursprünglichen Wert. Erst nachdem beide Aufrufe zurückgekehrt sind, zeichnet die Probe das Startflag, die Revision und den Ungültigkeitsgrund auf. Dann läuft die originale Rechteprüfung weiter. Der Test verändert weder Revision noch Zulassungsentscheidung.

| Auftrag und Bilder | Vor dem Beginn der Zeile | MDI der Fake-Bindung | Antwort |
|---|---|---|---|
| Lokal, `twp_pose_b` 29 → 30 → 29° | `plane_change_started=False`, Revision 2 → 3, `Measurement basis changed — start new results` | G69 | `ok=false`, `plane_state=none`, Restore-ID vorhanden |
| Lokal, zweimal 29° | Startflag aus, Revision 2, kein Fehler | G69, G68.2, M530 | `ok=true`, `plane_state=active` |
| Fläche, `twp_table_y` 35 → 36 → 35 mm | `plane_change_started=False`, Revision 6 → 7, `Measurement basis changed — start a new collection` | G68.2 | `ok=false`, `plane_state=defined`, keine Restore-ID |
| Fläche, zweimal 35 mm | Startflag aus, Revision 6, kein Fehler | G68.2 | `ok=true`, `plane_state=defined` |

Beide Änderungsfälle scheitern an `assert not case._mdi_lines()`. Die Fehlerantwort enthält den richtigen Grund, aber die erste Zeile hat die Ebene schon geändert. Die Probe erzwingt eine Reihenfolge und misst keine Häufigkeit. Der Fall unterscheidet sich vom angefangenen Bild, dessen Auswertung erst nach Beginn der Zeile endet. Hier hat der Beobachter die Ungültigkeit schon vollständig verbucht.

## Reproduktion

Aus dem Stamm des Review-Arbeitsbaums mit der vorhandenen Gateway-Umgebung und der Fake-Bindung aus `conftest.py` ausführen.

```bash
py="$PWD/lcnc-gateway/.venv/bin/python"
reviews="$PWD/docs/reviews"
scratch=$(mktemp -d)
git archive a57960b3 lcnc-gateway examples/sim_config subroutines scripts install.sh .github/workflows/ci.yml | tar -x -C "$scratch"
cd "$scratch/lcnc-gateway"
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r911.codex-probes.md" | sed '1d;$d' > test_extra_probes.py
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r912.codex-probes.md" | sed '1d;$d' > test_extra_delta.py
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r913.codex-probes.md" | sed '1d;$d' > test_extra_begin.py
"$py" -B -m pytest -o addopts= -q test_plane*.py test_face_gateway.py test_local_gateway.py test_sim_twp_contact.py test_probe_book.py
"$py" -B -m pytest -o addopts= -q test_extra_probes.py -k test_r911_
"$py" -B -m pytest -o addopts= -q test_extra_delta.py -k test_check_
"$py" -B -m pytest -o addopts= -qs --tb=short test_extra_begin.py -k "test_late_change or test_late_same"
```

200 Pakettests und 65 Untertests grün. R911 7/7, R912 8/8. Die letzte Auswahl ergibt 2 rote Fälle und 2 grüne Kontrollen.

```python
import asyncio
import contextvars
import threading
from unittest.mock import patch
import test_local_gateway as local
import test_face_gateway as face
import gw_state, gw_local, gw_plane, gw_points
from plane_write_fixture import status_pictures
CONTROLLER_RESTS = True

def run_in_gap(case, msg, row, step, field, delta):
    original = gw_plane._PlaneRun.mdi
    check = gw_state._write_refusal
    rev = row.revision
    seen = []
    async def mdi(run, line, *args, **kw):
        if seen or not line.startswith(('G69','G68.2')):
            return await original(run, line, *args, **kw)
        loop = asyncio.get_running_loop()
        done = threading.Event()
        def observe():
            status_pictures(case, step, field, delta)
            seen.append((run.plane_change_started, row.revision, row.invalid_reason))
            done.set()
        def last(call=(), job=None):
            if call == ('mdi', line) and not done.is_set():
                loop.call_soon_threadsafe(observe, context=contextvars.Context())
                assert done.wait(2)
            return check(call, job)
        with patch.object(gw_state, '_write_refusal', last):
            return await original(run, line, *args, **kw)
    case.cmd.calls.clear()
    with patch.object(gw_plane._PlaneRun, 'mdi', mdi):
        answer = case._send(msg)
    print('rev', rev, 'before begin', seen, 'lines', case._mdi_lines(),
          'ok', answer['ok'], 'state',answer.get('plane_state'), 'reason', answer.get('error'), 'restore', bool(answer.get('restore_id')))
    assert len(seen)==1 and seen[0][0] is False
    if delta:
        assert seen[0][1] > rev and seen[0][2]
        assert not case._mdi_lines()
        assert not answer['ok'] and not answer.get('restore_id')
    else:
        assert seen[0][1]==rev and answer['ok']

class Local(local.LocalGatewayTests):
    def check_gap(self,delta):
        assert self._send(self.message())['ok']
        run_in_gap(self,self.commit_message(),gw_local._local_book.results,
                   gw_local._local_step,'twp_pose_b',delta)
    def test_late_change(self):
        self.check_gap(1.)
    def test_late_same(self):
        self.check_gap(0.)

class Face(face.FaceGatewayTests):
    def check_gap(self,delta):
        self.three_points()
        row = gw_points._points
        msg = dict(cmd='twp_define_points',collection_id=row.ident,expected_revision=row.revision)
        run_in_gap(self,msg,row,gw_points._points_step,'twp_table_y',delta)
    def test_late_change(self):
        self.check_gap(1.)
    def test_late_same(self):
        self.check_gap(0.)
```
