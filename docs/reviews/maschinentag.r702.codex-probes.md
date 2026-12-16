# R702 · Zusätzliche Gegenproben zu Stufe 3a

17. Dezember 2026 · `980f9de1` auf `ce04df38` · Produktstand `b8d9b8f8`

## Ergebnis und Grenzen

Die [15 Fälle aus R701](maschinentag.r701.codex-probes.md) sind
unverändert grün. Das neue Modul `test_r702.py` ergab **9 rot und
7 grün**. Die vier geerbten Tests von `TestALoadRefusedBeforeItsOpen`
liefen im regulären Satz. Die Auswahl unten lässt sie aus.
Die Kalibrierprobe vergleicht separat zwei Testfassungen.

Alle Fälle verwenden eine temporäre Kopie, die Fake-Bindung und den
Befehlsrekorder des Zweigs. Die Eingaben für `program_tick`, der
Controller-Rückgabewert, die zusätzlichen Zeitfenster und die HAL-Werte
sind nachgestellt. Die Ladedateien und der atomare Austausch des
Ladedatensatzes sind echte Dateien im temporären Verzeichnis. Die
Jog-Fälle zeigen Befehle, Buchungen und Antworten. Sie messen keine
Bewegung. Die Zeitgrenze der Hilfsaufgabe in der Warteprobe ist frei
gewählt und sagt nichts über die Latenz einer bestimmten Maschine aus.

| Fall, jeweils `test_window_…` | Beobachtung |
|---|---|
| `early` | B schon vor dem Auftrag sichtbar, Fehler vom Öffnen. Kein geladenes Programm, Datensatz ungeklärt. |
| `late` | B erscheint zwischen Aufnahme des alten Dateinamens und Öffnen. Ohne weiteren Poll vor der Fehlerantwort bleibt der Datensatz ungeklärt. |
| `overlap` | Derselbe Wechsel, während `wait_complete` ein weiterer Poll mit demselben B. Trotz RCS_ERROR bleibt B als eigene Ladung stehen und steht nach dem nächsten Poll mit A auch auf Platte. |
| `record` | Die ältere Veröffentlichung von A wartet unmittelbar vor `os.replace`. B wird angefordert, das Öffnen bestätigt. Dann verdrängt A die zurückgezogene Bestätigung. Die neue Statusinstanz übernimmt A beim ersten Poll mit B. |
| `serial` | Die Veröffentlichung von A läuft vor dem zweiten Auftrag zu Ende. Der Datensatz bleibt ungeklärt. Beim Neustart ist B unbestätigt. |
| `wait` | Ein Poll hält in der Pfadauflösung. Ein mit `call_soon` vor der Rückkehr aus dem Öffnen eingereihter Callback soll ihn freigeben. Der Hilfstimer muss nach 400 ms von außerhalb der Schleife eingreifen. |
| `free` | Ohne angehaltene Pfadauflösung greift der Hilfstimer nicht ein. |
| `continuous` | Ohne Lease ein Start auf A, kein Stopp, B leer, Buchung 0 bleibt. Die Antwort enthält nur die Aufforderung zum Wiederholen. |
| `continuous_lease` | Bei derselben Folge mit Lease nennt die Antwort `stop_failed: [0]`. |
| `repeat` | Zwei Einträge für X. Nach dem ersten entwaffnet. Die tatsächlich gesendete Schrittweite ist 1. Die Restliste ist leer. |
| `mdi_same`, `plane_same` | Auf dem eigenen Link wie erwartet Erfolg und X = 7 bzw. 8. |
| `mdi_other` | Linkwechsel im Poll. Trotz Fehlermeldung steht X = 7 im Cache. |
| `mdi_other_fixture`, `mdi_short` | Linkwechsel im Poll mit anderem aktivem System bzw. zu kurzem Offset. Die Antwort meldet Erfolg. |
| `plane_other` | Nach dem Wechsel werden X = 8 und der zugehörige Stempel gespeichert. Die Antwort verneint das Rücklesen. |

Die Tests halten den Zeitpunkt über vorhandene Testhilfen oder
Ereignisse fest. `TestReadback` setzt die vorausgehenden fachlichen
Prüfungen wie `test_a_written_touch_off_is_said_as_written` auf
zugelassen. Das Rücklesen, der Cache und das Stempeln laufen durch
die Produktfunktionen. Die Wechsel veröffentlichen jeweils einen
neuen Link über demselben Fake-Status. Bei der Ebenenprobe wird
außerdem die Sequenznummer des nachgestellten Datums erhöht.

## Wiederholung

In einer Wegwerfkopie von `980f9de1` beide Blöcke unter den genannten
Dateinamen speichern. Die ältere Testfassung aus `b8d9b8f8` heißt in
dieser Kopie `lcnc-gateway/cal_old702.py`. In der Testumgebung des
Gateways liefen diese Aufrufe ab `lcnc-gateway/`.

```sh
python3 -I -B -m pytest -q -s -p no:cacheprovider -o addopts= --tb=short test_r702.py -k test_window_
python3 -I -B -m pytest -q -s -p no:cacheprovider -o addopts= --tb=short test_r702_cal.py -k test_return_late
```

Die Barrieren zeigen die Reihenfolge an diesem Stand. Bei einer
künftigen Serialisierung muss der Test `record` auch zulassen, dass
der zweite Auftrag erst nach Freigabe der ersten Veröffentlichung
beginnt. Entscheidend ist, was der Neustart übernehmen kann.

### `lcnc-gateway/test_r702.py`

```python
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Timer, get_ident
import asyncio
import json
import os
from pathlib import Path
from unittest.mock import patch

import gateway_util as util
import test_status_runtime as rt_tests
import test_write_right as wr
from test_write_right import gateway as g


class TestLoadWindow(wr.TestALoadRefusedBeforeItsOpen):
    def before_or_during(self, before_dispatch, during_wait):
        st = wr.current().stat
        if before_dispatch:
            st.file = self.b

        def other_file():
            st.file = self.b
            self.tick(st.file, idle=False)

        def refused(*_):
            if during_wait:
                with ThreadPoolExecutor(1) as pool:
                    pool.submit(self.tick, st.file, False).result(2)
            return wr.linuxcnc.RCS_ERROR

        self.cmd.wait_complete = refused
        r = self.act({"cmd": "load_file", "path": self.b},
                     at=lambda name, _: name == "program_open",
                     change=other_file, in_the_thread=True)
        self.assertEqual(self.cmd.names(), ["program_open"])
        self.assertEqual(r, {"ok": False, "error": "LinuxCNC did not open the program"})
        self.tick(self.a)
        print("open", before_dispatch, during_wait, r, self.rt.program.loaded,
              self.rt.program.loaded_own, g._active_program_id(), self.recorded())
        self.assertNotEqual(self.recorded(), (self.b,))
        self.assertNotEqual(self.rt.program.loaded, self.b)

    def test_window_early(self):
        self.before_or_during(True, True)

    def test_window_late(self):
        self.before_or_during(False, False)

    def test_window_overlap(self):
        self.before_or_during(False, True)

    def record_case(self, overlap):
        load = {"cmd": "load_file", "path": self.b}
        r = self.act(load, at=lambda n, _: n == "program_open", in_the_thread=True)
        self.assertFalse(r["ok"])
        self.assertEqual(self.cmd.names(), [])
        self.assertEqual(self.recorded(), "unsettled")
        self.assertTrue(g._arm(self.writer, g.link()))
        entered, release = Event(), Event()
        real = os.replace

        def delayed(src, dest, **kw):
            if dest == self.record and json.loads(Path(src).read_text()).get("loaded") == self.a:
                entered.set()
                assert release.wait(4)
            return real(src, dest, **kw)

        with patch.object(os, "replace", delayed), ThreadPoolExecutor(1) as pool:
            prior = pool.submit(self.tick, self.a)
            try:
                assert entered.wait(2)
                if not overlap:
                    release.set()
                    prior.result(2)
                sent = self.act(load)
                self.assertTrue(sent["ok"], sent)
                self.assertEqual(self.cmd.names(), ["program_open"])
                self.assertEqual(self.recorded(), "unsettled")
            finally:
                release.set()
            prior.result(2)
        self.assertTrue(self.rt.program.change_pending)
        disk = self.recorded()
        restart = rt_tests.TestLoadRecord().runtime(self.record, (9, 42))
        restored = restart.program_tick(self.b, True, 0.0)
        print("record", overlap, disk, "restart", restored, "unconfirmed", restart.program.unconfirmed)
        self.assertEqual((disk, restored, restart.program.unconfirmed), ("unsettled", None, self.b))

    def test_window_record(self):
        self.record_case(True)

    def test_window_serial(self):
        self.record_case(False)

    def latency(self, slow):
        # Separate poller holds at the path lookup, the loop alone can release it.
        entered, release, fallback = Event(), Event(), Event()
        real_path, real_cmd = util.canonical_path, g._cmd_blocking
        poller, tasks = [], []

        def path(name):
            if slow and get_ident() in poller and not entered.is_set():
                entered.set()
                assert release.wait(2)
            return real_path(name)

        def tick():
            poller.append(get_ident())
            return self.tick(self.a)

        def rescue():
            fallback.set()
            release.set()

        async def after_send(conn, op, *a, **kw):
            rc = await real_cmd(conn, op, *a, **kw)
            if op.name == "program_open":
                tasks.append(pool.submit(tick))
                if slow:
                    assert await asyncio.to_thread(entered.wait, 2)
                else:
                    await asyncio.wrap_future(tasks[-1])
                timer.start()
                asyncio.get_running_loop().call_soon(release.set)
            return rc

        timer = Timer(0.4, rescue)
        with patch.object(util, "canonical_path", path), patch.object(g, "_cmd_blocking", after_send), \
                ThreadPoolExecutor(1) as pool:
            try:
                reply = self.act({"cmd": "load_file", "path": self.b})
            finally:
                timer.cancel()
                release.set()
            tasks[0].result(2)
        print("poll slow", slow, reply["ok"], "needed external release", fallback.is_set())
        self.assertTrue(reply["ok"])
        self.assertFalse(fallback.is_set())

    def test_window_wait(self):
        self.latency(True)

    def test_window_free(self):
        self.latency(False)


class TestAxes(wr._Right):
    def continuous(self, leased):
        msg = {"cmd": "jog_cont_multi", "axes": [{"axis": a, "vel": 5.0} for a in (0, 1)]}
        if leased:
            msg["lease"] = 1
        self.receive(msg)
        new = []
        r = self.act(msg, after=lambda n, a: n == "jog" and a[0] == wr.JC,
                     change=lambda: new.append(wr._replace_link()))
        print("cont", leased, r, self.writes(), new[0].calls, sorted(g._active_jogs))
        self.assertEqual(self.writes(), [(wr.JC, 0, 0, 5.0)])
        self.assertEqual(new[0].calls, [])
        self.assertEqual(r.get("stop_failed"), [0])

    def test_window_continuous(self):
        self.continuous(False)

    def test_window_continuous_lease(self):
        self.continuous(True)

    def test_window_repeat(self):
        msg = {"cmd": "jog_incr_multi",
               "axes": [{"axis": 0, "vel": 5.0, "distance": d} for d in (1, 2)]}
        wr.current().stat.axis_mask = 7
        rows = [{"axis_span": 100, "letter": l} for l in "XYZ"]
        with patch.object(g, "_axis_joint_map", return_value={"axes": rows}):
            r = self.act(msg, after=lambda n, a: n == "jog" and a[0] == wr.JI)
        print("repeat", r, self.writes())
        self.assertNotIn(",  not", r["error"])

class TestReadback(wr._Right):
    def case(self, route, mode):
        st = wr.current().stat
        st.g5x_index, st.axis_mask, st.g5x_offset = 1, 7, (0.0,) * 9
        fstate = wr.types.SimpleNamespace(kins_type=0, g5x_index=1)
        pins = {"twp_datum_seq": 1, "twp_ox": 1., "twp_oy": 2., "twp_oz": 3.}
        wcs = [{"x": 0., "y": 0., "z": 0.} for _ in range(9)]
        prov, other = {}, []

        async def admit(*args):
            return None, None, False

        def change():
            st.g5x_offset = (7., 0., 0.) + (0.,) * 6
            if mode != "same":
                with ThreadPoolExecutor(1) as pool:
                    other.append(pool.submit(wr._replace_link).result(2))
            pins.update(twp_datum_seq=2, twp_ox=8.)
            if mode == "short":
                st.g5x_offset = ()
            if mode == "fixture":
                st.g5x_index = 2

        def after():
            if route == "mdi":
                poll = st.poll
                def replace_during_poll():
                    st.poll = poll
                    poll()
                    change()
                self.enterContext(patch.object(st, "poll", replace_during_poll))
            else:
                change()

        for name, value in (
            ("check_command", lambda *a, **kw: None), ("require_no_eoffset", lambda: None),
            ("touchoff_route", lambda *a: (route, None)), ("touchoff_expect_check", lambda *a: None),
            ("_live_policy_state", lambda a: fstate), ("_controller_touchoff_state", lambda s: fstate),
            ("_coord_touchoff_admission", admit),
            ("_wcs_cache", wcs), ("_prov_cache", prov), ("_reader_get", pins.get)):
            self.enterContext(patch.object(g, name, value))
        r = self.act({"cmd": "touchoff", "axes": {"x": 1.0}},
                     after=wr._line("G10 L20", "o<twp_touchoff>"), change=after)
        print("touch", route, mode, r.get("ok"), r.get("error"), wcs[0]["x"], prov)
        self.assertEqual(len(self.lines()), 1)
        if mode == "same":
            self.assertTrue(r["ok"])
            if route == "plane":
                self.assertEqual(prov[1]["x"], 8.)
            else:
                self.assertEqual(wcs[0]["x"], 7.)
        else:
            self.assertEqual(other[0].names(), [])
            self.assertEqual((r["ok"], r.get("error")), (False, g.WCS_TXT_LINK_CHANGED))
            self.assertEqual((wcs[0]["x"], prov), (0., {}))

    def test_window_mdi_same(self):
        self.case("mdi", "same")

    def test_window_mdi_other_fixture(self):
        self.case("mdi", "fixture")

    def test_window_mdi_short(self):
        self.case("mdi", "short")

    def test_window_mdi_other(self):
        self.case("mdi", "other")

    def test_window_plane_other(self):
        self.case("plane", "other")

    def test_window_plane_same(self):
        self.case("plane", "same")
```

### `lcnc-gateway/test_r702_cal.py`

Die Rückkehr des Auftrags wird 40 ms aufgeschoben. Mit dem **gleichen**
Produktcode meldet die Testfassung von `b8d9b8f8` „the run did not
start“. An `980f9de1` sieht der Test den Abbruch und besteht. Diese
Probe prüft die Aussage des Tests über den simulierten Interpreter.

```python
import asyncio
from unittest.mock import patch

import cal_old702 as old
import test_cal_gateway as new


class Delay:
    def test_return_late(self):
        handle = new.gateway.handle_command

        async def late(msg, *a, **kw):
            result = await handle(msg, *a, **kw)
            if msg["cmd"] == "probe_run":
                await asyncio.sleep(0.04)
            return result

        with patch.object(new.gateway, "handle_command", late):
            self.test_abort_in_the_retract_gives_no_candidate()


class TestOld(Delay, old.TestTheRunInTheGateway):
    pass


class TestNew(Delay, new.TestTheRunInTheGateway):
    pass
```
