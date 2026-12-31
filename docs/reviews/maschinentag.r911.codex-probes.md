# R911 · Gegenproben zur geführten Einrichtung

**Stand** `342417741185c090ce6a5db06675beb78cfeb764` gegen `c2cf7e37`, 31. Dezember 2026. Die Proben laufen mit den Fake-Bindungen des Pakets. Sie belegen Aufrufe am Gateway und die Antworten. Über den tatsächlichen Fahrweg an der Maschine sagen sie nichts aus.

## Reproduktion

Von der Wurzel des Live-Baums aus. Der Auszug braucht auch die Installationsdatei und die CI-Konfiguration für den Vertragstest der Simulationskomponente. Im Testverzeichnis das vorhandene `conftest.py` mitladen. Der erste Testlauf benötigt den lokalen Socket von asyncio.

```bash
py="$PWD/lcnc-gateway/.venv/bin/python"
proof="$PWD/docs/reviews/maschinentag.r911.codex-probes.md"
scratch=$(mktemp -d)
git archive 34241774 lcnc-gateway examples/sim_config subroutines scripts install.sh .github/workflows/ci.yml | tar -x -C "$scratch"
cd "$scratch/lcnc-gateway"
sed -n '/^```python$/,/^```$/p' "$proof" | sed '1d;$d' > test_extra_probes.py
"$py" -B -m pytest -o addopts= -q test_plane*.py test_face_gateway.py test_local_gateway.py test_sim_twp_contact.py
TWP_FINE_FIXTURE=1 "$py" -B -m pytest -o addopts= -q test_plane_gateway.py test_local_gateway.py test_face_gateway.py
"$py" -B -m pytest -o addopts= -qs test_extra_probes.py -k test_r911_ --tb=line
```

## Beobachtungen

Die ersten beiden Läufe bestanden mit 155 Tests und 53 Untertests sowie 99 Tests und 23 Untertests. Der letzte Lauf meldete **7 failed, 98 deselected**. Die Assertions verlangen das erwartete Verhalten nach der Korrektur. Die nicht ausgewählten Fälle sind geerbte Tests.

| Befund | Test hinter `test_r911_` | Beobachtung an diesem Kopf |
|---|---|---|
| MT-I437 | `pending_stop` | Der Status meldet einen anderen Durchmesser, während der erste Hub auf sein Ende wartet. Nach insgesamt 10 Warteabschnitten war der Stopp noch eingereiht. Die Bindung sah nur zweimal `mdi`. Erst nach Freigabe des Endes kommt die Antwort mit `motion_stop=not_needed`. |
| MT-I438 | `kin` | `M428`, `M68 E2 Q1` und `G53 G0 Z0` bei Kinematik 0. `G53 G0 B42.941402865 C-15.542268223` und `M530 P0 Q2` bei Kinematik 1. Antwort `ok=true`. |
| MT-I439 | `z`, `xy` | Fläche, Z vor dem dritten Hub von −94 auf −84 verschoben. Die Bindung erhält Hub 3 von −84 bis zum simulierten Kontakt −96. Lokal, X um 5 verschoben. Der dritte Z-Hub geht von 4 bis 2. Beide Antworten verwerfen den Wert erst hinterher. |
| MT-I440 | `stamp` | Nur `twp_pose_b` vor G69 um 1° geändert. G69, G68.2 und M530 geschrieben. Erst das Lesen hinter M530 meldet den Fehler. |
| MT-I441 | `g54` | G54 X im Dateileser um 1 mm verändert. Ablehnung mit `Measurement basis changed`, weiterhin `valid=true`, Revision 2. Nach Rückkehr desselben G54 nimmt der identische Auftrag die Messung an und schreibt alle drei Zeilen. |
| MT-I442 | `restore` | Ablehnung unmittelbar vor G69, keine MDI-Zeile. Nach Reset und neuer Messung wird die alte Restore-ID akzeptiert. G69, G68.2 mit altem Ursprung (2, 3, 4) und M530 werden geschrieben. Beim neuen Satz wechselt `applied` von false auf true. |

`before_write` reicht den Aufruf an das echte `_cmd_blocking` einschließlich der Prüfung im Schreibthread weiter. Nur `restore` simuliert dort eine Ablehnung vor Beginn. Bei `pending_stop` startet die Probe den Stopp wie der Statuspoller als eigenen Task. Die 350 ms sind ein Beobachtungsfenster über mehrere kurze Warteabschnitte. Der entscheidende Befund ist die Abhängigkeit der Sperre vom Ende des Hubs. Der Test setzt dessen Ende eigens frei, damit der Lauf terminieren kann.

Die vorhandenen `report.json` unter `~/claude-work/status-truth/native/runs/` enthalten in `31T210828` 24 PASS an `34241774` und in `31T210503` 7 PASS an `1edcb20e`. Die dortigen expliziten Abbrüche prüfen einen anderen Weg als die vom Statuspoller selbst gemeldete verlorene Grundlage.

## Testdatei

```python
from unittest.mock import patch
import test_plane_gateway as plane
import test_local_gateway as local
import test_face_gateway as face
import gw_lane, gw_local
from link_fixture import current
CONTROLLER_RESTS = True

def before_write(f):
    real = gw_lane._cmd_blocking
    async def around(conn, op, *args, **kw):
        if op.name == 'mdi':
            f(op.args[0])
        return await real(conn, op, *args, **kw)
    return patch.object(gw_lane, '_cmd_blocking', around)

def change_place(axis, dist):
    st = current().stat
    for attr in ('position','actual_position','joint_position','joint_actual_position'):
        a = list(getattr(st, attr))
        a[axis] += dist
        setattr(st, attr, tuple(a))

class Orient(plane.TestPlaneGateway):
    def test_r911_kin(self):
        def switch(line):
            if line.startswith('G53 G0 B'):
                self.pins['kins_type'] = 1
                self.publish()
        written = []
        self.on_line = lambda l: written.append((l, self.pins['kins_type']))
        with before_write(switch):
            a = self._send(self.orient_msg())
        print('kin',a['ok'],a.get('error'),written)
        assert not any(l.startswith('G53 G0 B') for l, _ in written)

class Local(local.LocalGatewayTests):
    def test_r911_xy(self):
        def move(line):
            if line.startswith('O<plane_local') and len(self.moves) == 2:
                change_place(0, 5.)
                self.publish()
        with before_write(move):
            a = self._send(self.message())
        print('local X',a['ok'],a['valid'],a['value'],a.get('error'),self.moves)
        assert len(self.moves) == 2

    def test_r911_g54(self):
        assert self._send(self.message())['ok']
        original = self.g54_values
        msg = self.commit_message()
        self.g54_values = (original[0]+1., *original[1:])
        a = self._send(msg)
        self.g54_values = original
        self.cmd.calls.clear()
        b = self._send(msg)
        print('G54',msg['expected_revision'],a['ok'],a.get('error'),
              a['results']['revision'],a['results']['valid'],b['ok'],self._mdi_lines())
        assert not b['ok'] and not a['results']['valid']

    def test_r911_stamp(self):
        assert self._send(self.message())['ok']
        def alter(line):
            if line == 'G69':
                self.pins['twp_pose_b'] += 1.
                self.publish()
        self.cmd.calls.clear()
        with before_write(alter):
            a=self._send(self.commit_message())
        print('pose',a['ok'],a.get('error'),self._mdi_lines())
        assert 'G69' not in self._mdi_lines()

    def test_r911_restore(self):
        a = self._send(self.message())
        assert a['ok']
        def refuse(line):
            if line == 'G69':
                raise ValueError('refusal before begin')
        self.cmd.calls.clear()
        with before_write(refuse):
            refused = self._send(self.commit_message())
        assert not refused['ok'] and not self._mdi_lines()
        if not refused.get('restore_id'):
            return
        r = refused['results']
        assert self._send(dict(cmd='twp_results_reset',result_id=r['result_id'],
                               expected_revision=r['revision']))['ok']
        new = self._send(self.message())
        assert new['ok'] and new['results']['result_id'] != r['result_id']
        self.cmd.calls.clear()
        result = self._send(dict(cmd='twp_restore_plane',restore_id=refused['restore_id'],
                                 expected_state='active',expected_plane=self.message()['expected_plane']))
        print('restore', bool(refused['restore_id']),result['ok'],self._mdi_lines(),
              result['results']['result_id']==new['results']['result_id'],
              new['results']['applied'], result['results']['applied'])
        assert not result['ok'] and not gw_local._local_book.results.applied

class Face(face.FaceGatewayTests):
    def test_r911_z(self):
        def move(line):
            if line.startswith('O<plane_face') and len(self.moves) == 2:
                change_place(2, 10.)
                self.publish()
        with before_write(move):
            a = self._send(face.POINT)
        print('face Z',a['ok'],a.get('error'),self.moves)
        assert len(self.moves) == 2

    def test_r911_pending_stop(self):
        import asyncio, threading
        import gw_link, gw_points, gateway, gw_state
        from test_command_dispatch import _payload
        release = threading.Event()
        slices = []
        def wait(*args):
            if self.strokes and not release.wait(.03):
                slices.append(1)
                return -1
            return face.linuxcnc.RCS_DONE
        self.cmd.wait_complete = wait
        async def scenario():
            gw_link._cmd_lock = None
            gw_state._shared_status = _payload(kins_type=0, twp_defined=False, twp_active=False,
                                                inpos=True, current_vel=0.)
            task = asyncio.create_task(gateway.handle_command(dict(face.POINT), True))
            try:
                while not slices and not task.done():
                    await asyncio.sleep(.005)
                assert slices
                run = gw_points._point_run
                assert run.flight.pending and run.flight.serial is not None
                current().stat.inpos = False
                assert gw_points._points_step(gw_link.link(), tool_geometry=(99,80.,5.))
                stop = asyncio.create_task(gateway._point_basis_stop(run.flight))
                await asyncio.sleep(.35)
                stopped = "abort" in self._names()
                print('pending',run.stop_requested,run.flight.pending,
                      'waiting',gw_link._get_cmd_lock().stop_waits(),len(slices),
                      stop.done(),self._names())
            finally:
                self.publish()
                current().stat.inpos = True
                release.set()
            answer = await asyncio.wait_for(task,2)
            await asyncio.wait_for(stop,2)
            print('ended',answer['ok'],answer['motion_stop'],self._names())
            assert stopped
        asyncio.run(asyncio.wait_for(scenario(), 5))
```
