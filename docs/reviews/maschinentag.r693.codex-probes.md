# R693 · Stufe 2 · Gegenproben zum Jog-Plan

16. Dezember 2026. Basis `f274ccf5` (`origin/development`). Nur kleine
lokale Proben in einer temporären Kopie mit Fake-Bindung. Geprüft sind
Entscheidungen, Aufrufe und Buchungen im Gateway. Die Tests simulieren
weder die Mechanik noch die zeitliche Häufigkeit der Fälle. Die roten
Erwartungen gelten für die geplante Änderung. Stufe 2 ist noch nicht gebaut.

## Bisherige Proben

Aus [R682](maschinentag.r682.codex-probes.md) und
[R683](maschinentag.r683.codex-probes.md) jeweils den Python-Block
bis unmittelbar vor `def test_step` als `test_pre682.py` und
`test_pre683.py` übernommen. Mit demselben pytest-Aufruf wie unten
vier rot und drei grün.

- `test_err`, `test_latch` schreiben in der Umkehr trotz Sperre
  Stopp und Gegenrichtung. Der Kontrollstart wird jeweils verweigert.
- `test_flip` schreibt die Gegenrichtung nach verweigerter erster
  Richtung. `test_end` und `test_normal` bestehen.
- `test_old` schaltet aufgrund des alten Bildes auf FREE.
  `test_control` bleibt in TELEOP.

## Neue Proben

Der folgende Block ergab **12 rot, 3 grün**. `at_the_write` verändert
die Eingaben vor dem gewählten Schreibthread. Die Tests verwenden die
drei Achsen und die Grenzfenster von `test_sl_gateway._SL`. Für die
umschaltbaren Fälle sind die Deklaration und der Reader simuliert.
`facts` protokolliert den semantischen Modus, die reduzierte SL-Klasse,
die Joint-Indizes außerhalb des Fensters, die Buchstaben aus
`limit_state` und den tatsächlichen Bewegungsmodus. Die zusätzliche
Beobachtungslesung ändert die festen STAT-Werte des Fakes nicht.

| Fall | Beobachtung an der Basis |
|---|---|
| `stable_teleop`, `stable_free`, `clear` | Grün. Beide Achsen werden mit dem vorbereiteten Flag geschrieben, auch wenn X nach dem ersten FREE-Start wieder innen liegt. |
| `axis_gap_before_first`, `axis_gap` | X bleibt außerhalb seines Joint-Fensters. Y verletzt neu das Achsfenster, vor der ersten bzw. zweiten Schreibung. Beide Starts gehen hinaus. |
| `new_joint` | Vor der zweiten Schreibung wechselt der Befund von Joint 0 auf 1. FREE und der Wahrheitswert der Liste bleiben gleich. Y startet. |
| `teleop_to_joint_limit`, `identity_axis_only` | Zuvor innen, dann ein neuer Joint-Befund bzw. bei Identität nur ein Achsbefund Y. Beide TELEOP-Starts gehen hinaus. |
| `kinematics` | TCP → TOOL. Die SL-Klasse bleibt 1, beide Starts gehen hinaus. |
| `mode_drift`, `mode_not_restored` | Trotz FREE geht das zweite TELEOP-Kommando hinaus. Im zweiten Fall bleibt ein angeforderter TELEOP-Wechsel aus, anschließend geht ein Joint-Jog mit Erfolgsmeldung hinaus. |
| `unknown_axis`, `unknown_joint` | Je ein NaN führt zu leeren Befunden und einem Start. |
| `reverse` | Der erste Stopp wirft. Die Antwort nennt nur „Release first, then jog again“. Die Lease ist live, Achse 0 gebucht, die Fehlermarkierung leer. Das nachfolgende Ende versucht den Stopp erneut und meldet Erfolg. |
| `two_failed_stops` | X und Y gehören derselben Lease. Die Änderung meldet nur X, erst das separate Ende meldet Y. Für B müssen beide Fehler in der ersten Antwort sichtbar werden. |

## Wiederholung

In einer temporären Kopie unter `lcnc-gateway/test_r693.py` ablegen,
aus diesem Verzeichnis mit der Python-Umgebung des Gateways starten.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r693.py
```

```python
from unittest.mock import patch
import test_jog_lease_gateway as j
import test_sl_gateway as s
from command_policy import semantic_kins
from gateway_util import joints_beyond_limits

g, lc = j.gateway, j.linuxcnc


class TestBasis(s._SL):
    def setUp(self):
        super().setUp()
        self.k = 1
        for name, fn in (("_kins_is_switchable", lambda: True),
                         ("_twp_capable", lambda: True),
                         ("_reader_fresh_snapshot", lambda: {"kins_type": self.k})):
            p = patch.object(g, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.at(1., 1., -1.)
        self.st = j.current().stat
        self.st.joint_actual_position = self.st.joint_position

    def facts(self):
        state = g._controller_read(True).state
        limits = [(d["min_position_limit"], d["max_position_limit"]) for d in self.st.joint[:3]]
        return (semantic_kins(state), g._sl_kins_class(state),
                joints_beyond_limits(self.st.joint_actual_position[:3], limits),
                [e["letter"] for e in g._sl_status_now(state)[0]], self.st.motion_mode)

    def multi(self, change, at=2, beyond=False, allow=False):
        if beyond:
            self.st.motion_mode = lc.TRAJ_MODE_FREE
            self.st.joint_actual_position = (-0.2,) + self.st.joint_actual_position[1:]
        snap = j._payload(kins_type=self.k, inpos=True, current_vel=0.,
                          joints_beyond_limit=["X"] if beyond else [])
        seen = []
        def drift():
            change()
            seen.append(self.facts())
        msg = self.receive(dict(cmd="jog_cont_multi", lease=1,
                                axes=[dict(axis=0, vel=1.), dict(axis=1, vel=1.)]))
        before = self.facts()
        r = self.at_the_write(msg, drift, at=at, snapshot=snap)
        print(self._testMethodName, before, seen, r, self.writes())
        assert len(seen) == 1
        assert r["ok"] == allow and len(self.starts()) == (2 if allow else at-1)
        if allow:
            assert [a[1:3] for a in self.starts()] == [(int(beyond), 0), (int(beyond), 1)]
        elif at == 2:
            assert self.stops() == [(j.JS, int(beyond), 0)]

    def test_stable_teleop(self):
        self.multi(lambda: None, allow=True)

    def test_stable_free(self):
        self.multi(lambda: None, beyond=True, allow=True)

    def test_clear(self):
        self.multi(lambda: setattr(self.st, "joint_actual_position", self.st.joint_position),
                   beyond=True, allow=True)

    def test_axis_gap(self):
        self.multi(lambda: setattr(self.st, "position", (1., -0.2) + self.st.position[2:]),
                   beyond=True)

    def test_axis_gap_before_first(self):
        self.multi(lambda: setattr(self.st, "position", (1., -0.2) + self.st.position[2:]),
                   beyond=True, at=1)

    def test_mode_drift(self):
        self.multi(lambda: setattr(self.st, "motion_mode", lc.TRAJ_MODE_FREE))

    def test_new_joint(self):
        self.multi(lambda: setattr(self.st, "joint_actual_position",
                                   (1., -0.7) + self.st.joint_actual_position[2:]), beyond=True)

    def test_teleop_to_joint_limit(self):
        self.multi(lambda: setattr(self.st, "joint_actual_position",
                                   (-0.2,) + self.st.joint_actual_position[1:]))

    def test_identity_axis_only(self):
        self.k = 0
        def gap():
            self.st.position = (1., -0.3) + self.st.position[2:]
            self.st.joint_position = (1., -0.3) + self.st.joint_position[2:]
            self.st.joint_actual_position = self.st.joint_position
        self.multi(gap)

    def test_kinematics(self):
        self.multi(lambda: setattr(self, "k", 2))

    def test_mode_not_restored(self):
        self.st.motion_mode = lc.TRAJ_MODE_FREE
        self.cmd.teleop_enable = lambda en: self.cmd.calls.append(("teleop_enable", (en,), {}))
        msg = self.receive(dict(cmd="jog_cont", axis=0, vel=1., lease=1))
        r = self.send_as(msg, kins_type=1, joints_beyond_limit=[])
        print(self._testMethodName, r, self.calls())
        assert not r["ok"] and not self.starts()

    def test_unknown_axis(self):
        self.st.position = (1., float("nan")) + self.st.position[2:]
        msg = self.receive(dict(cmd="jog_cont", axis=1, vel=1., lease=1))
        r = self.send_as(msg, kins_type=1, joints_beyond_limit=[])
        print(self._testMethodName, self.facts(), r, self.writes())
        assert not r["ok"] and not self.starts()

    def test_unknown_joint(self):
        self.st.joint_actual_position = (float("nan"),) + self.st.joint_actual_position[1:]
        msg = self.receive(dict(cmd="jog_cont", axis=0, vel=1., lease=1))
        r = self.send_as(msg, kins_type=1, joints_beyond_limit=[])
        print(self._testMethodName, self.facts(), r, self.writes())
        assert not r["ok"] and not self.starts()


class TestStop(s._SL):
    def test_reverse(self):
        self.at(-0.5, 0., -1.)
        self.warm()
        assert self.jog(1)["ok"]
        attempts = []
        real = self.cmd.jog
        def fail_once(*args):
            if args[0] == j.JS:
                attempts.append(args)
                if len(attempts) == 1:
                    raise RuntimeError("first stop failed")
            return real(*args)
        self.cmd.jog = fail_once
        r = self.jog(1, vel=-5.)
        info = (r, list(attempts), self.lease(1).state if self.lease(1) else None,
                list(g._active_jogs), list(g._jog_stop_failed))
        end = self.end(1)
        print(self._testMethodName, info, end, attempts, list(g._active_jogs))
        assert r.get("stop_failed") == [0] and len(attempts) == 1
        assert self.owner(0) == (self.ck, 1)

    def test_two_failed_stops(self):
        self.at(1., 1., -1.)
        assert self.jog(1, axis=0)["ok"] and self.jog(1, axis=1)["ok"]
        attempts = []
        def fail(*args):
            assert args[0] == j.JS
            attempts.append(args[2])
            raise RuntimeError("stop failed")
        self.cmd.jog = fail
        r = self.change(1, [0], [{"axis": 0, "vel": -5.}])
        first = list(attempts)
        end = self.end(1)
        print(self._testMethodName, r, first, end, attempts)
        assert sorted(r["stop_failed"]) == [0, 1] and sorted(first) == [0, 1]
        assert sorted(attempts) == [0, 1] and end["ok"]
```
