# R695 · Zulassungen Stufe 2 · Gegenproben an 3f492364

16. Dezember 2026. Temporäre Kopie von `lcnc-gateway` aus
`git archive 3f492364 lcnc-gateway`, Testumgebung des Gateways, lokale
Fake-Bindung. Die 138 vorhandenen Tests aus `test_jog_admission.py`,
`test_sl_gateway.py` und `test_jog_lease_gateway.py` waren grün
(136 zusammen, die zwei Fälle aus `TestAStartTheFullQueueDropped`
separat). Die folgenden neun Gegenproben ergaben **vier rot und fünf
grün**. Sie prüfen die tatsächlich aufgezeichneten Aufrufe und Antworten.
Sie messen weder Bewegungen noch die Häufigkeit dieser Abläufe.

## MT-I145 · Zwei vollständige Bilder und die Mischung

`TestPoll` bereitet einen gewöhnlichen TELEOP-Start für Z bei freien
Fenstern vor. Ab Eintritt in den Schreibthread liefert das Fake-STAT
die folgenden Werte. Das X-Joint-Minimum und das Y-Achsminimum sind
jeweils −0,1. Der X-Sollwert ist −0,09998.

| Bild an der Schreibung | X-Ist am Joint | Y-Soll in Welt | TCP | Kinematik unbekannt |
|---|---:|---:|---|---|
| A allein | −0,10001 | −0,09999 | Moduswechsel erkannt, kein Start | Kinematik ungelesen, kein Start |
| B allein | −0,09999 | −0,10001 | Y außerhalb, kein Start | Kinematik ungelesen, kein Start |
| Welt aus A, Feedback aus B | −0,09999 | −0,09999 | Start | Start |

Im Mischfall liest der Schreibthread A. Vor der Auswertung des
Feedbacks führt ein zweiter Thread das echte `_poll_and_serialize`
mit B auf demselben Link aus. Die Sonde legt nur diese Reihenfolge
fest. Sie ersetzt keine Entscheidung und fälscht keinen Rückgabewert
der Grenzprüfung. Das Ergebnis ist jeweils `{'ok': True}` und
`[('jog', (1, 0, 2, 5.0))]`. Die dritte Abfrage im Mitschrieb ist
`_trace_jog` nach der Schreibung. Beim Übernehmen als Regressionstest
die Synchronisation an die Lösung anpassen, damit ein absichtlich
gesperrter Poller den Test nicht im Schreibthread festhält.

## MT-I146 · Der spätestens zur Frist fällige Stopp

`TestDebt` verwendet die Freigabetabelle, die Handler und den
Ablaufpfad des Gateways. `_Lease.expire` setzt die Frist in die
Vergangenheit und ruft den Ablaufpfad direkt auf. Die Probe prüft
dessen Buchung und Meldung, keine reale Zeitgrenze.

- `test_recovers` ist grün. X läuft, die zweite Achse wird wegen
  fehlender Scharfschaltung abgelehnt. Der Poll beim Aufräumen wirft.
  Die Ablehnung bleibt erhalten. Nach Erholung geht bei Ablauf genau
  ein Stopp hinaus, beim späten Ende keiner mehr.
- `test_failed_expiry_then_end` ist rot. Auch bei Ablauf wirft der
  Poll. Die Meldung nennt `stop_failed=[0]`, die Fehlermarkierung ist
  leer. Das späte Ende schreibt nach Erholung noch `(JOG_STOP, 0, 0)`.
  Der Test verlangt die bestehende Trennung von Gestenende und
  explizitem Bedienerstopp.
- `test_mixed` ist rot. X und Y gehören derselben Geste. Der Stopp von
  X wirft, ab dann scheitert STAT bis einschließlich Ablauf. Die Antwort
  nennt `[0]`, die Ablaufmeldung `[0, 1]`, das späte Ende noch einmal
  `[1]`. Erwartet sind `[0]`, dann nur `[1]`, dann kein weiterer
  Versuch und keine weitere Fehlermeldung dieser Geste.

## Wiederholung

Den Python-Block als `test_r695.py` in der temporären Kopie von
`lcnc-gateway` ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r695.py
```

```python
from unittest.mock import patch

import test_jog_admission as a
from test_jog_lease_gateway import _Lease, JS

g = a.gateway


class TestDebt(_Lease):
    def setUp(self):
        super().setUp()
        self.controller(motion_mode=a.linuxcnc.TRAJ_MODE_TELEOP)
        assert self.jog(1, axis=0)["ok"]

    def lose_stat(self):
        return patch.object(a.current().stat, "poll",
                            side_effect=a.linuxcnc.error("no status"))

    def refuse(self):
        with self.lose_stat():
            result = self.jog(1, axis=1, armed=False)
        assert result == {"ok": False, "error": a.NOT_ARMED}, result
        assert self.lease(1).ended_by == "refused" and self.stops() == []

    def test_recovers(self):
        self.refuse()
        self.expire(1)
        assert self.stops() == [(JS, 0, 0)]
        assert self.notes[-1][1]["stop_failed"] == []
        assert self.end(1)["ok"] and len(self.stops()) == 1

    def test_failed_expiry_then_end(self):
        self.refuse()
        with self.lose_stat():
            self.expire(1)
        assert self.notes[-1][1]["stop_failed"] == [0]
        assert self.lease(1) is None and self.owner(0) == (self.ck, 1)
        marked = dict(g._jog_stop_failed)
        end = self.end(1)
        print("late end", self.notes[-1][1], marked, end, self.stops())
        assert self.stops() == [] and self.owner(0) == (self.ck, 1)
        assert self.send_as(dict(cmd="jog_stop", axis=0))["ok"]
        assert self.stops() == [(JS, 0, 0)]

    def test_mixed(self):
        assert self.jog(1, axis=1)["ok"]
        real = self.cmd.jog
        attempts = []

        def broken(*args):
            if args[0] == JS:
                attempts.append(args[2])
                raise a.linuxcnc.error("stop failed")
            return real(*args)

        self.cmd.jog = broken
        orig = a.current().stat.poll

        def poll():
            if attempts:
                raise a.linuxcnc.error("no status")
            return orig()

        with patch.object(a.current().stat, "poll", poll):
            first = self.change(1, [0], [{"axis": 0, "vel": -5.}])
            assert first["stop_failed"] == [0] and attempts == [0], first
            self.expire(1)
        after = self.notes[-1][1]
        end = self.end(1)
        print("mixed", first, after, end, attempts)
        assert after["stop_failed"] == [1] and end["ok"] and attempts == [0]

from concurrent.futures import ThreadPoolExecutor


class TestPoll(a._Switchable):
    def probe(self, mode, kins):
        self.kins_raw = kins
        st = a.current().stat
        armed, calls = [], []
        def frame(x_fb, y):
            self.world(-0.09998, y, -1.)
            st.joint_position = st.position[:3] + (0.,) * 13
            self.feedback(x_fb, y, -1.)
            st.actual_position = st.joint_actual_position[:9]
        def poll():
            if armed:
                calls.append(1)
                if mode == "B" or (mode == "mixed" and len(calls) > 1):
                    frame(-0.09999, -0.10001)
                else:
                    frame(-0.10001, -0.09999)
        original = g._joints_beyond_now
        other = []
        with ThreadPoolExecutor(1) as pool:
            def before_feedback(read):
                if armed and mode == "mixed" and not other:
                    other.append("poll")
                    pool.submit(g._poll_and_serialize).result(timeout=3)
                return original(read)
            with patch.object(st, "poll", poll), patch.object(g, "_joints_beyond_now", before_feedback):
                m = self.receive(dict(cmd="jog_cont", lease=1, axis=2, vel=5.))
                result = self.at_the_write(m, lambda: armed.append(True),
                                           snapshot=self.published())
        print(mode, kins, len(calls), other, result, self.calls())
        assert not result["ok"] and self.calls() == [], result

    def test_a(self):
        self.probe("A", 1.)

    def test_b(self):
        self.probe("B", 1.)

    def test_mixed(self):
        self.probe("mixed", 1.)

    def test_a_stale(self):
        self.probe("A", None)

    def test_b_stale(self):
        self.probe("B", None)

    def test_mixed_stale(self):
        self.probe("mixed", None)
```
