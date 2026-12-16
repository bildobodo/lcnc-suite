# R694 · Stufe 2 · Kinematik und Moduswechsel beim Jog

16. Dezember 2026. Basis `f274ccf5`. Die zwölf Fälle liefen in einer
temporären Kopie von `lcnc-gateway` mit der Fake-Bindung aus
`test_sl_gateway._SL`. Gemessen sind die Aufrufe des Gateways. Die
Proben treffen keine Aussage über die Häufigkeit an einer Maschine.

**Sechs rote Erwartungen, sechs grüne Kontrollen** am unveränderten
Kopf. Rot bezeichnet die im Review verlangte Änderung. V2 ist ein Plan.

## Beobachtungen

`run_case` nutzt das X-Achsminimum −0,1 und setzt das Minimum von
Joint 0 auf −0,05. Die kommandierten Werte von X und Joint 0 stimmen
überein. Das Feedback folgt ihnen bis auf den ausdrücklich abweichenden
Fall. Die Deklaration der umschaltbaren Kinematik und die Reader-Werte
sind simuliert. Die veröffentlichte Joint-Liste folgt dabei schon den
aktuellen Istwerten. Es braucht keinen veralteten STAT-Stand für den
Unterschied. Zum Vergleich berechnet die Probe aus denselben Werten
auch den Identitätsbefund.

| Fall (ohne `test_`) | Beobachtung an `f274ccf5` | Erwartung |
|---|---|---|
| `stale_epsilon` | −0,0500001, beide Listen leer, Identitätsbefund X, TELEOP startet | rot, verweigern |
| `stale_feedback` | Soll −0,06, Ist −0,0499, beide Listen leer, Identitätsbefund X, TELEOP startet | rot, verweigern |
| `unsupported_trt` | TRT roh 2, semantisch 3, −0,06, kontinuierlicher FREE-Start | rot, verweigern |
| `trt_raw_change` | TRT roh 2 → 3 vor der Schreibung, semantisch 3 → 3, TELEOP startet | rot, verweigern |
| `limit_gone_before_manual` | Aus MDI noch `mode(1)` und `teleop_enable(0)`, dann Ablehnung ohne Jog | rot, kein Wechsel |
| `limit_gone_before_switch` | Aus MANUAL noch `teleop_enable(0)`, dann Ablehnung ohne Jog | rot, kein Wechsel |
| `stale_inside` | Unbekannt, beide Rechnungen innen, TELEOP | grün |
| `stale_outside` | Unbekannt, Istwert außerhalb, `KINS_UNREAD`, keine Schreibung | grün |
| `plain` | Fest deklarierte Identität ohne Reader, TELEOP | grün |
| `identity` | Bekannte Identität, −0,06, ein begrenztes Inkrement mit Geschwindigkeit 2 und Strecke 1,01 | grün |
| `tcp` | TRT roh 1 mit `identityfirst`, semantisch 1, FREE | grün |
| `tool` | TWP roh 2, semantisch 2, FREE | grün |

Die beiden `limit_gone`-Fälle nutzen die unveränderten Fenster der
Fixture. `at_the_write` setzt X von −0,5 auf 1,0 vor dem ersten
Schreibthread. Die Antwort ist jeweils „Limits or position changed —
hold again“. Auch die simulierten HAL-Werte folgen der Position.
`trt_raw_change` demonstriert die Mehrdeutigkeit des Vergleichs. Bei
Ablehnung schon in der Vorbereitung ist dafür im Bau ein direkter
Vergleichstest sinnvoll. `at_the_write` setzt eine eingereihte
Schreibung voraus.

## Wiederholung

Im Verzeichnis `lcnc-gateway` einer temporären Kopie den folgenden
Python-Block als `test_r694.py` ablegen und mit der Testumgebung des
Gateways ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r694.py
```

```python
from unittest.mock import patch

import test_sl_gateway as s
from command_policy import semantic_kins
from gateway_util import joints_beyond_limits

g = s.gateway


class TestKins(s._SL):
    def run_case(self, raw, x, fb=None, *, twp=False, switch=True):
        self.jw[0] = (-0.05, 685.1)
        self.at(x, 1., -1.)
        self.warm()
        st = s.current().stat
        st.joint_actual_position = (x if fb is None else fb,) + st.joint_position[1:]
        outside = joints_beyond_limits(st.joint_actual_position[:3], self.jw)
        values = dict(kins_type=raw, reader_fresh=raw is not None,
                      joints_beyond_limit=["X"] if outside else [])
        g._shared_status = s._payload(inpos=True, current_vel=0., **values)
        def reader():
            return None if raw is None else dict(self._snap(), kins_type=raw)
        with patch.object(g, "_reader_fresh_snapshot", reader), \
             patch.object(g, "_kins_is_switchable", return_value=switch), \
             patch.object(g, "_identity_first", return_value=True), \
             patch.object(g, "_twp_capable", return_value=twp):
            now = g._controller_read(True)
            k = semantic_kins(now.state)
            states, _ = g._sl_status_now(now.state)
            ident = g._sl_states(lambda name: getattr(st, name), 0, True)
            msg = self.receive(dict(cmd="jog_cont", axis=0, vel=5., lease=1))
            r = self.send_as(msg, **values)
            print(self._testMethodName, k, outside, [p["letter"] for p in states],
                  [p["letter"] for p in ident], r, self.jog_writes())
            return r

    def refused(self, *args):
        r = self.run_case(*args)
        assert not r["ok"] and not self.jog_writes()
        assert not any(n in ("mode", "teleop_enable") for n, *_ in self.cmd.calls)

    def test_stale_epsilon(self):
        self.refused(None, -0.0500001)

    def test_stale_feedback(self):
        self.refused(None, -0.06, -0.0499)

    def test_unsupported_trt(self):
        self.refused(2, -0.06)

    def test_stale_inside(self):
        assert self.run_case(None, 1.)["ok"]
        assert self.starts() == [(s.JC, 0, 0, 5.)]

    def test_stale_outside(self):
        self.refused(None, -0.06)

    def test_identity(self):
        assert self.run_case(0, -0.06)["ok"]
        assert len(self.incr_writes()) == 1

    def test_plain(self):
        assert self.run_case(None, 1., switch=False)["ok"]
        assert self.starts() == [(s.JC, 0, 0, 5.)]

    def test_tcp(self):
        assert self.run_case(1, -0.06)["ok"]
        assert self.starts() == [(s.JC, 1, 0, 5.)]

    def test_tool(self):
        assert self.run_case(2, -0.06, twp=True)["ok"]
        assert self.starts() == [(s.JC, 1, 0, 5.)]

    def test_trt_raw_change(self):
        self.at(1., 1., -1.)
        st = s.current().stat
        st.joint_actual_position = st.joint_position
        raw = [2]
        def change():
            raw[0] = 3
        with patch.object(g, "_reader_fresh_snapshot", lambda: {"kins_type": raw[0]}), \
             patch.object(g, "_kins_is_switchable", return_value=True), \
             patch.object(g, "_identity_first", return_value=True), \
             patch.object(g, "_twp_capable", return_value=False):
            k1 = semantic_kins(g._controller_read(True).state)
            msg = self.receive(dict(cmd="jog_cont", axis=0, vel=5., lease=1))
            r = self.at_the_write(msg, change, snapshot=s._payload(
                kins_type=2, joints_beyond_limit=[], inpos=True, current_vel=0.))
            k2 = semantic_kins(g._controller_read(True).state)
            print(self._testMethodName, k1, k2, r, self.jog_writes())
            assert not r["ok"] and not self.jog_writes()

    def test_limit_gone_before_switch(self):
        self.lost(s.linuxcnc.MODE_MANUAL)

    def test_limit_gone_before_manual(self):
        self.lost(s.linuxcnc.MODE_MDI)

    def lost(self, mode):
        self.at(-0.5, 1., -1.)
        self.warm()
        st = s.current().stat
        st.joint_actual_position = st.joint_position
        st.task_mode = mode
        def inside():
            self.at(1., 1., -1.)
            st.task_mode = mode
            st.joint_actual_position = st.joint_position
        msg = self.receive(dict(cmd="jog_cont", axis=0, vel=5., lease=1))
        r = self.at_the_write(msg, inside, snapshot=s._payload(
            task_mode=mode, joints_beyond_limit=["X"], inpos=True, current_vel=0.))
        print(self._testMethodName, r, self.calls())
        assert not r["ok"] and not self.jog_writes()
        assert not any(n in ("mode", "teleop_enable") for n, *_ in self.cmd.calls)
```
