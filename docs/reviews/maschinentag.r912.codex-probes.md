# R912 · Beobachtete Änderungen vor dem ersten Ebenenwechsel

Geprüft an `273c3695ac55f1728713b8de179fd430bbc4fa20` gegen `c2cf7e37`, 31. Dezember 2026. Die Tests verwenden die vorhandenen Fake-Bindungen und den regulären Dispatcher. Der erste G54-Lesevorgang steht für die Zeit, in der das Gateway auf die Parameterdatei und die Synchronisation wartet (`gw_plane.py:419–432`). Der Test ruft in dieser Zeit zweimal den jeweiligen Beobachter des Statuspollers auf. Die Pins sind vor der nächsten Schreibprüfung wieder auf ihrem Ausgangswert. Beide Änderungen sind dem Gateway zugegangen.

## MT-I443

| Zwei Statusbilder | Vor dem Auftrag | Beim G54-Lesen vor dem ersten Ebenenwechsel |
|---|---|---|
| Lokal, Posenstempel `twp_pose_b` von 29 auf 30 und zurück auf 29 | Messsatz ungültig, keine MDI-Zeile | `ok=true`, `applied=true`, G69, G68.2 und M530 |
| Fläche, Drehpunkt `twp_table_y` von 35 auf 36 und zurück auf 35 | Sammlung ungültig, keine MDI-Zeile | `ok=true`, `applied=true`, G68.2 |
| Zwei unveränderte Bilder beim Lesen | – | Beide Aufträge gelingen wie erwartet |

Die zwei roten Tests verlangen, dass auch während der Vorbereitung ein beobachteter Verlust der Grundlage erhalten bleibt. Das jeweilige `assert not run.plane_change_started` grenzt die Probe auf die Zeit vor jeder eigenen Änderung der Ebene ein. Die Kontrollen `test_check_before` und `test_check_same` benutzen dieselben Beobachter, Pins und Sammlungen.

## Q912-2

In zwei weiteren Kontrollen wechselt beim Rücklesen nach G69 einmal der Reader und einmal der Link. In beiden Fällen bleibt G69 die letzte MDI-Zeile. Die Fehlerantwort enthält noch `old_definition.command` und eine ID. Der anschließende Restore mit dieser ID und `expected_state=none` scheitert mit `Measurement basis changed`, ohne eine Zeile zu schreiben. Der Positivfall ohne Wechsel ist im Paket unter `test_failure_after_clear_keeps_full_old_definition_for_one_restore` enthalten.

## Reproduktion

```bash
py="$PWD/lcnc-gateway/.venv/bin/python"
reviews="$PWD/docs/reviews"
scratch=$(mktemp -d)
git archive 273c3695 lcnc-gateway examples/sim_config subroutines scripts install.sh .github/workflows/ci.yml | tar -x -C "$scratch"
cd "$scratch/lcnc-gateway"
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r911.codex-probes.md" | sed '1d;$d' > test_extra_probes.py
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r912.codex-probes.md" | sed '1d;$d' > test_extra_delta.py
"$py" -B -m pytest -o addopts= -qs test_extra_probes.py -k test_r911_
"$py" -B -m pytest -o addopts= -q test_plane*.py test_face_gateway.py test_local_gateway.py test_sim_twp_contact.py test_probe_book.py
"$py" -B -m pytest -o addopts= -qs test_extra_delta.py -k test_check_
TWP_FINE_FIXTURE=1 "$py" -B -m pytest -o addopts= -q test_plane_gateway.py test_face_gateway.py test_local_gateway.py test_extra_delta.py
```

R911 unverändert **7 bestanden**. Gezielte Pakettests **195 bestanden, 63 Untertests bestanden**. Zusatzproben **2 rot, 6 grün**. Im Präzisionslauf einschließlich geerbter Fälle **dieselben 2 rot, 200 grün, 54 Untertests bestanden**.

## Zusatzproben

```python
from unittest.mock import patch
import test_local_gateway as local
import test_face_gateway as face
import gw_plane, gw_local, gw_points, gw_state, gw_link
from link_fixture import use
CONTROLLER_RESTS = True

def poll_pair(case, step, field, delta):
    original = case.pins[field]
    for v in (original + delta, original):
        case.pins[field] = v
        case.publish()
        step(gw_link.link(), tool_geometry=(99,80.,4.))

def observing(case, step, field, delta=1.):
    read = gw_plane._PlaneRun.read_g54
    changes = []
    async def wrapped(run):
        if not changes:
            assert not run.plane_change_started
            poll_pair(case, step, field, delta)
            changes.append(True)
        return await read()
    return patch.object(gw_plane._PlaneRun,'read_g54',wrapped)

class Local(local.LocalGatewayTests):
    def test_check_held(self):
        assert self._send(self.message())['ok']
        self.cmd.calls.clear()
        with observing(self, gw_local._local_step, 'twp_pose_b'):
            a = self._send(self.commit_message())
        print('commit',a['ok'],a.get('error'),a['results']['applied'],self._mdi_lines())
        assert not a['ok'] and not self._mdi_lines() and not a['results']['valid']

    def test_check_before(self):
        assert self._send(self.message())['ok']
        msg = self.commit_message()
        self.cmd.calls.clear()
        poll_pair(self, gw_local._local_step, 'twp_pose_b', 1.)
        a = self._send(msg)
        assert not a['ok'] and not self._mdi_lines() and not a['results']['valid']

    def test_check_same(self):
        assert self._send(self.message())['ok']
        with observing(self, gw_local._local_step, 'twp_pose_b', 0.):
            assert self._send(self.commit_message())['ok']

    def check_replace(self, kind):
        assert self._send(self.message())['ok']
        bridge = gw_state._hal_bridge
        self.enterContext(patch.object(bridge,'_reader_gen',bridge._reader_gen))
        real = self.rpc
        async def switched(*a,**kw):
            if self._mdi_lines()[-1:] == ['G69']:
                if kind == 'reader':
                    bridge._reader_gen += 1
                else:
                    use(self,cmd=self.cmd)
            return await real(*a,**kw)
        self.cmd.calls.clear()
        with patch.object(gw_state,'_reader_request',switched):
            failed = self._send(self.commit_message())
        print(kind,failed.get('error'),self._mdi_lines(),bool(failed.get('restore_id')))
        assert not failed['ok'] and self._mdi_lines()==['G69']
        assert failed['old_definition']['command'].startswith('G68.2')
        self.cmd.calls.clear()
        self.publish()
        a = self._send(dict(cmd='twp_restore_plane',restore_id=failed['restore_id'],expected_state='none'))
        print(kind,'restore',a['ok'],a.get('error'),self._mdi_lines())
        assert not a['ok'] and not self._mdi_lines()
    def test_check_reader(self):
        self.check_replace('reader')
    def test_check_link(self):
        self.check_replace('link')

class Face(face.FaceGatewayTests):
    def test_check_held(self):
        self.three_points()
        row = gw_points._points
        self.cmd.calls.clear()
        with observing(self, gw_points._points_step, 'twp_table_y'):
            a = self._send(dict(cmd='twp_define_points', collection_id=row.ident,expected_revision=row.revision))
        print('define',a['ok'],a.get('error'),row.applied,self._mdi_lines())
        assert not a['ok'] and not self._mdi_lines() and row.invalid_reason

    def test_check_before(self):
        self.three_points()
        row = gw_points._points
        msg = dict(cmd='twp_define_points', collection_id=row.ident,expected_revision=row.revision)
        self.cmd.calls.clear()
        poll_pair(self, gw_points._points_step, 'twp_table_y', 1.)
        a = self._send(msg)
        assert not a['ok'] and not self._mdi_lines() and row.invalid_reason

    def test_check_same(self):
        self.three_points()
        row = gw_points._points
        msg = dict(cmd='twp_define_points',collection_id=row.ident,expected_revision=row.revision)
        with observing(self, gw_points._points_step, 'twp_table_y', 0.):
            assert self._send(msg)['ok']
```
