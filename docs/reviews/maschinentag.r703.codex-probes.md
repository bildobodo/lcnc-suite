# R703 · Gegenproben zu Stufe 3a

17. Dezember 2026 · `980f9de1..9d01b4ea` · Produktstand `7c76a1ed`

## Ausführung und Grenzen

Temporäre Kopie des Zweigs, Python 3.13.5 und pytest 9.0.3.
Die Tests verwenden die vorhandene Fake-Bindung, echte Gateway-Handler,
Threads, Timer und temporäre Ladedateien. Der Rekorder belegt Aufrufe
an der Bindung. Alle Rückgabewerte der Bindung, Statusfolgen und
Blockaden der Veröffentlichung sind nachgestellt. Die Wartezeiten
betreffen nur den lokalen Testprozess. Sie messen weder die Platte
der Maschine noch eine Bewegung oder einen Bremsweg.

Die 13 Gateway-Proben aus [R701](maschinentag.r701.codex-probes.md)
bestanden nach Entfernen von `p.last_requested_gen` aus der Ausgabe.
Bei [R702](maschinentag.r702.codex-probes.md) bestanden 15 von 16.
Die einzige rote Zeile war die Erfolgserwartung von `test_window_record`.
Im gemeinsamen Lauf mit den betroffenen Gateway-Modulen und Nachbartests
ergab das 1199 bestanden, einen Fehler und 2166 bestandene Unterfälle.
Die Zahl enthält auch von der Testklasse geerbte Wiederholungen.

Die neue Auswahl umfasst zehn Fälle. Fünf rot, fünf grün. Für
`generation` wurde zusätzlich geprüft, dass der Scheduler frei war
und dieselbe Generation benutzte. Dieser Fall und die vorhandene
Kontrolle `test_the_schedule_binds_the_path_to_its_status_identity`
bestanden zusammen.

| Fall mit Präfix `test_703_` | Beobachtung |
|---|---|
| `restart` | Grün. Der alte Poll steht vor dem Austausch von A. Beim Eintritt der Rücknahme läuft der Poll noch und es ist kein Befehl gesendet. Nach Freigabe und Öffnen von B ist der Beleg ungeklärt. Neustart mit B ergibt kein geladenes Programm und B unbestätigt. Nach dem B-Takt des ursprünglichen Gateways übernimmt ein weiterer Neustart B. |
| `cancel_error` | Rot. Nach dem echten Aufruf von `_coord_completion(3, …)` wird der aktive Handler durch `_preempt_inflight` abgebrochen. `open_answered` bekommt `None`. Ein späterer Takt mit B bei beschäftigtem Interpreter und einer mit A im Leerlauf hinterlassen B mit eigener ID und Beleg. Der Neustart übernimmt B. |
| `error` | Grün. Dieselbe Antwort und dieselben Takte ohne Abbruch. `open_answered` bekommt `False`. Der Beleg ist vor dem Neustart ungeklärt, der Neustart übernimmt nichts. |
| `lease_load` | Rot. Nach dem Start sind `inpos=False` und `current_vel=5.0` gesetzt. Ohne Erneuerung läuft die 500-ms-Lease ab. Die Stoppaufgabe ist eingeplant. Beim Zeitablauf der Rücknahme steht nur der Start im Rekorder. Der Stopp kommt 1502,6 ms nach der Frist. |
| `lease_control` | Grün. Gleicher Start und Bewegungsstatus ohne Ladeauftrag. Der Stopp kommt 1,3 ms nach der Frist. |
| `default` | Rot. Zehn Threads im unveränderten Standardpool, zehn hintereinander abgelehnte Ladevorgänge mit je 2 s Frist, zehn eingetretene Rücknahmen. Vor dem Abort ist die Befehlssperre frei. Nach 400 ms hält der Abort sie, der Rekorder ist leer. Erst nach Freigabe der Datensatzsperre erscheint genau ein Abort. |
| `full`, `spare` | Zwei Rücknahmen mit je 80 ms Frist. Mit zwei Threads rot wie im Standardpool. Mit drei Threads grün, der Abort wird trotz weiter gehaltener Datensatzsperre gesendet. |
| `step_binding` | Rot. X ist gesendet, beim zweiten Schritt für Y wirft die Bindung eine Ausnahme. Die Antwort lautet nur `error: no channel`. |
| `generation` | Grün. Während der Abfrage vor dem Öffnen von B gilt `_own_load_unparsed()` für A. Die echte `schedule_refresh` lehnt die ID von A unter der Generation von B ab. Kein Aufruf des Starthelfers. |

Die 400 ms trennen hier die beiden Reihenfolgen. Sie sind keine
zusätzliche Vorgabe an das Produkt. In `cancel_error` wird die
Unterbrechung des Handlers ausgelöst. Den Versand eines Abort-Befehls
prüfen getrennt davon `default`, `full` und `spare`. Die letzten drei
verwenden eine gehaltene Datensatzsperre, damit der Test keine
bestimmte Dateisystemlatenz voraussetzt.

Zusätzlich wurde in einer zweiten Kopie in `status_runtime.py:1502`
nur das Argument `_stat_t0` durch `time.monotonic()` ersetzt.
`TestPollStatus.test_a_status_asked_for_before_a_loads_open_proves_nothing_of_it`
findet dann in Zeile 195 verfrüht `/b.ngc`. Mit dem Original ist der
Fall grün.

## Wiederholung

Den folgenden Block in der Wegwerfkopie als
`lcnc-gateway/test_r703.py` speichern und dort mit der Testumgebung
des Gateways ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short -s -q test_r703.py -k test_703
```

```python
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import test_status_runtime as rt_tests
import test_write_right as wr
from test_write_right import gateway as g


class TestInterleave(wr.TestALoadRefusedBeforeItsOpen):
    def ready(self):
        g._cmd_lock = None
        g._shared_status = wr._payload(inpos=True, current_vel=0.0)
        g._write_right.set(g._receipt_right(self.writer))

    def load(self):
        return g.handle_command({"cmd": "load_file", "path": self.b}, True, self.ck)

    def restart(self):
        other = rt_tests.TestLoadRecord().runtime(self.record, (9, 42))
        return other.program_tick(self.b, True, 0.0), other.program.unconfirmed

    def test_703_restart(self):
        release, job = self.held_publication()
        started = Event()
        real = self.rt.withdraw_load_proof
        def withdraw():
            started.set()
            return real()
        async def go():
            self.ready()
            task = asyncio.create_task(self.load())
            try:
                assert await asyncio.to_thread(started.wait, 2)
                assert not task.done() and not job.done() and not self.cmd.names()
            finally:
                release.set()
            return await task
        with patch.object(self.rt, "withdraw_load_proof", withdraw):
            r = asyncio.run(go())
        job.result(2)
        assert r["ok"] and self.cmd.names() == ["program_open"]
        assert self.recorded() == "unsettled"
        assert self.restart() == (None, self.b)
        assert self.tick(self.b) == self.b
        assert self.recorded() == (self.b,)
        assert self.restart() == (self.b, None)

    def refused(self, cut):
        self.cmd.wait_complete = lambda *_: wr.linuxcnc.RCS_ERROR
        completed = g._coord_completion
        seen, answered = [], []
        async def go():
            self.ready()
            loop = asyncio.get_running_loop()
            back = Event()
            def cancel():
                assert g._preempt_inflight('abort', 700) == 1
                back.set()
            def done(rc, op):
                completed(rc, op)
                if op.name == "program_open":
                    seen.append(rc)
                    if cut:
                        loop.call_soon_threadsafe(cancel)
                        assert back.wait(2)
            p = self.rt.program
            with patch.object(g, "_coord_completion", done), patch.object(
                    p, "open_answered", wraps=p.open_answered) as result:
                task = asyncio.create_task(self.load())
                self.writer.cmd_inflight_task = task
                self.writer.cmd_inflight = "load_file"
                await asyncio.wait({task}, timeout=3)
                assert task.done() and task.cancelled() == cut
                if not cut:
                    assert task.result()["ok"] is False
                answered.extend(c.args[1] for c in result.call_args_list)
        asyncio.run(go())
        assert self.cmd.names() == ["program_open"] and seen == [wr.linuxcnc.RCS_ERROR]
        self.tick(self.b, idle=False)
        self.tick(self.a)
        disk = self.recorded()
        restored = self.restart()
        print("cancel", cut, "rc", seen, "answer", answered, "B", self.rt.program.loaded == self.b,
              "id", g._active_program_id(), "disk", disk, "restart", restored)
        assert disk == "unsettled" and self.rt.program.loaded is None and restored[0] is None

    def test_703_cancel_error(self):
        self.refused(True)

    def test_703_error(self):
        self.refused(False)

    def pool(self, size):
        release = Event()
        worker = self.enterContext(ThreadPoolExecutor(1))
        locked = Event()
        def blocking():
            with self.rt._record_lock:
                locked.set()
                assert release.wait(90)
        job = worker.submit(blocking)
        self.addCleanup(release.set)
        assert locked.wait(2)
        real = self.rt.withdraw_load_proof
        entered = []
        def withdraw():
            entered.append(1)
            return real()
        async def go():
            self.ready()
            loop = asyncio.get_running_loop()
            if size:
                loop.set_default_executor(ThreadPoolExecutor(size))
            await asyncio.to_thread(lambda: None)
            count = 2 if size else loop._default_executor._max_workers
            print("waiters", count)
            try:
                with patch.object(g, "LOAD_RECORD_WAIT_S", 0.08 if size else g.LOAD_RECORD_WAIT_S), patch.object(
                        self.rt, "withdraw_load_proof", withdraw):
                    for _ in range(count):
                        assert not (await self.load())["ok"]
                    print("withdrawals entered", len(entered))
                    assert not self.cmd.names()
                assert not g._get_cmd_lock().locked()
                stop = asyncio.create_task(g.handle_command({"cmd": "abort"}, False, self.ck))
                await asyncio.wait({stop}, timeout=0.4)
                before = self.cmd.names().copy()
                print("pool", size, "before release", before, "lock", g._get_cmd_lock().locked())
            finally:
                release.set()
            assert (await stop)["ok"] and self.cmd.names() == ["abort"]
            return before
        before = asyncio.run(go())
        job.result(2)
        self.tick(self.a)
        self.still_a()
        assert before == ["abort"]

    def test_703_full(self):
        self.pool(2)

    def test_703_spare(self):
        self.pool(3)

    def test_703_default(self):
        self.pool(None)

    def test_703_generation(self):
        assert self.act({"cmd": "load_file", "path": self.a})["ok"]
        assert self.tick(self.a) == self.a
        old = g._active_program_id()
        real = g._open_file_at_the_write
        observed, started = [], []
        def between():
            p = self.rt.program.view
            new = g._bulk.program_id_of(g._calc_gen.snapshot())
            assert old != new and g._own_load_unparsed()
            assert not g._bulk.refresh_running and g._bulk.generation is g._calc_gen
            assert p.loaded == self.a and p.program_id(g._TRIP_EPOCH) == old
            observed.append(g._bulk.schedule_refresh(
                p.loaded, "file", started.append, program_id=p.program_id(g._TRIP_EPOCH)))
            return real()
        with patch.object(g._bulk, "spawned_program_gen", None), patch.object(
                g, "_open_file_at_the_write", between):
            assert self.act({"cmd": "load_file", "path": self.b})["ok"]
        assert observed == [False] and not started
        assert self.tick(self.b) == self.b


class TestJog(wr._Right):
    def test_703_step_binding(self):
        real = self.cmd.jog
        def jog(*a):
            if a[0] == wr.JI and a[2] == 1:
                raise wr.linuxcnc.error("no channel")
            return real(*a)
        self.cmd.jog = jog
        wr.current().stat.axis_mask = 7
        msg = {"cmd": "jog_incr_multi",
               "axes": [{"axis": a, "vel": 5.0, "distance": 1.0} for a in (0, 1)]}
        rows = [{"axis_span": 100, "letter": l} for l in "XYZ"]
        with patch.object(g, "_axis_joint_map", return_value={"axes": rows}):
            r = self.act(msg)
        print("step", r, self.writes())
        assert self.writes() == [(wr.JI, 0, 0, 5.0, 1.0)]
        assert "X" in r["error"] and "no channel" in r["error"]


class TestLeaseWait(wr.TestALoadRefusedBeforeItsOpen):
    def expires(self, slow):
        import time
        t = {}
        real = self.cmd.jog
        def jog(*args):
            if args[0] == wr.JS:
                t["stop"] = time.monotonic()
            return real(*args)
        self.cmd.jog = jog
        async def go():
            g._cmd_lock = None
            g._shared_status = wr._payload(inpos=True, current_vel=0.0)
            g._write_right.set(g._receipt_right(self.writer))
            msg = self.receive({"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1})
            reply = await g.handle_command(msg, True, self.ck)
            assert reply["ok"], reply
            lz = self.lease(1)
            t["deadline"] = lz.deadline
            t["began"] = lz.began
            assert self.starts() and not self.stops()
            st = wr.current().stat
            st.inpos, st.current_vel = False, 5.0
            g._shared_status = wr._payload(inpos=False, current_vel=5.0)
            if slow:
                self.rt._record_lock.acquire()
                try:
                    r = await g.handle_command({"cmd": "load_file", "path": self.b}, True, self.ck)
                    print("load", r, "scheduled", lz.stop_scheduled, "writes", self.writes())
                    assert not r["ok"] and "program_open" not in self.cmd.names()
                finally:
                    self.rt._record_lock.release()
            for _ in range(160):
                if self.notes:
                    break
                await asyncio.sleep(0.01)
            assert self.stops() == [(wr.JS, 0, 0)]
        asyncio.run(go())
        print("slow", slow, "ttl", t["deadline"] - t["began"], "late", t["stop"] - t["deadline"])
        assert t["stop"] - t["deadline"] < 0.4

    def test_703_lease_load(self):
        self.expires(True)

    def test_703_lease_control(self):
        self.expires(False)
```
