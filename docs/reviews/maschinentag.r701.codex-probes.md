# R701 · Gegenproben zur Zulassung und zum Merge

16. Dezember 2026 · `ce04df38..3a7ed56d` · Plan v5 `399d0622`

Die Proben liefen in einer temporären Kopie von `3a7ed56d`. Die ersten
13 Fälle verwenden die Fake-Bindung aus den Gateway-Tests. Das zweite
Modul nutzt die lokale Git-Fixture des Zweigs mit einem temporären
Bare-Repository und einem Ersatz für `gh`. Alle Schreibungen gingen an
Rekorder oder in die temporären Verzeichnisse. Die Assertions beschreiben
das gewünschte Verhalten.

## Beobachtet

| Fall | Änderung in der Probe | Ergebnis an `3a7ed56d` |
|---|---|---|
| MT-I147 | Wiederaufnahme auf demselben Link | `armed=True`, Befehl angenommen |
| MT-I147 | Wechsel vor der Prüfung | `armed=False`, abgelehnt, B leer |
| MT-I147 | Wechsel durch zweiten Thread nach positivem `peek` | `armed=True`, `armed_link` ist B, B erhält `feedrate` |
| MT-I148 | Direktaufruf mit `None` bzw. auf `task_plan_synch` beschränktem Recht | Je ein `trip_reset` vor der NML-Ablehnung und ein bestätigter Shutdown-Auftrag |
| MT-I148 | Kontrolle `machine_on` ohne Recht | kein Aufruf, `write.no_right` |
| MT-I149 | Wechsel nach M6, nach G68.3 bzw. nach dem Puls | A hat `T5 M6` bzw. `G69` und `G68.3` erhalten bzw. HAL den Puls. B bleibt leer. Dreimal nur `Connection to LinuxCNC changed — try again` |
| MT-I150 | A geladen, Dateifolge B beschäftigt → A idle | A bleibt geladen und verzeichnet |
| MT-I150 | Vor derselben Folge Entwaffnen im Schreibthread beim Laden von B | `Not armed — press Arm`, keine Schreibung, kein Beginn, danach B geladen und verzeichnet, Programm-ID wie zuvor für A |
| MT-I151 | Basis A, Kandidat C. Während des CI-Abrufs A → B vorgezogen | Zwischenstand B im Bare-Repository nachgelesen, Skript schiebt danach C, Exit 0 |
| MT-I152 | Gleiche SHA und `createdAt`, zwei verschiedene Läufe | Grün zuerst gibt Exit 0, Rot zuerst Exit 1 |

MT-I147 benutzt den echten WebSocket-Handler im TestClient. Der
Zwischenschritt ändert allein den veröffentlichten Link, das Ergebnis
von `peek` bleibt unverändert. MT-I148 prüft die innere Schranke
mit einem absichtlich fehlenden oder sachfremden Kontext. Über den
normalen Reader erhält der Befehl sein eigenes Recht. Bei MT-I150
liefert die Probe die zwei Statuswerte an `program_tick`. Sie zeigt
die Übernahme und den erneuten Ladedatensatz. Ein Programmstart wurde
weder angefordert noch nachgewiesen.

## Wiederholung

Die beiden Blöcke unter ihrem jeweiligen Dateinamen in eine Wegwerfkopie
des Zweigs legen. Mit der Testumgebung des Gateways ab der Wurzel der
Kopie ausführen. Der erste Aufruf ergab **9 rot und 4 grün**, der zweite
**2 rot und 24 grün**, davon alle 24 vorhandenen Skripttests grün.

```sh
(cd lcnc-gateway && python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short -q -s test_r701.py)
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short -q -s scripts/test_merge_development.py scripts/test_r701_merge.py
```

### `lcnc-gateway/test_r701.py`

```python
import threading
from unittest.mock import patch

import test_write_right as wr
from test_write_right import _Wire, _replace_link, gateway as g


class TestResumeLink(_Wire):
    def case(self, when):
        with self.http() as http:
            with self.page(http):
                pass
            wr.TestAResume.wait_gone(self)
            self.assertEqual(wr.TestAResume.left(self), "granted")
            old = g.link()
            real = g._resume_holds.peek
            published = []

            def replace():
                published.append(_replace_link())

            def peek(*args, **kw):
                result = real(*args, **kw)
                if result == "granted" and when == "between":
                    thread = threading.Thread(target=replace)
                    thread.start()
                    thread.join(2)
                    assert published
                return result

            if when == "before":
                replace()
            with http.websocket_connect("/ws") as ws, patch.object(g._resume_holds, "peek", peek):
                self.frames = []
                hello = wr.TestAResume.hello(self, ws)
                c = self.client()
                ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "try"})
                reply, = self.answer(ws, "try")
                print(when, "hello", hello["armed"], "new_link", c.armed_link is not old and c.armed_link is g.link(),
                      "reply", reply["ok"], "B", [cmd.names() for cmd in published])
                self.assertEqual(hello["armed"], when == "same")
                self.assertEqual(reply["ok"], when == "same")
                self.assertFalse(any("feedrate" in cmd.names() for cmd in published))

    def test_same(self):
        self.case("same")

    def test_before(self):
        self.case("before")

    def test_between(self):
        self.case("between")



import asyncio


class TestDirect(wr._Right):
    def check(self, cmd, right):
        g._shared_status = wr._payload(inpos=True, current_vel=0.0)
        g._cmd_lock = None
        events = []
        real = g._trace.emit

        async def go():
            g._write_right.set(right)
            return await g.handle_command({"cmd": cmd}, True, self.ck)

        with patch.object(g, "_estop_hold", True), \
                patch.object(g, "_request_process_shutdown", lambda why: self.hal.append({"shutdown": why})), \
                patch.object(g._trace, "emit", lambda tag, *a, **kw: (events.append(tag), real(tag, *a, **kw))[1]):
            r = asyncio.run(go())
        print(cmd, right is None, r, self.hal, self.cmd.names(), "write.no_right" in events)
        self.assertFalse(self.cmd.calls)
        self.assertEqual(self.hal, [])
        self.assertFalse(r["ok"])

    def test_no_reset(self):
        self.check("estop_reset", None)

    def test_no_shutdown(self):
        self.check("shutdown", None)

    def test_no_machine_on(self):
        self.check("machine_on", None)

    def test_wrong_reset(self):
        self.check("estop_reset", wr.arming.FollowUp("g30_confirm", g.link(), frozenset({g._CALL_SYNCH})))

    def test_wrong_shutdown(self):
        self.check("shutdown", wr.arming.FollowUp("g30_confirm", g.link(), frozenset({g._CALL_SYNCH})))


class TestBetween(wr._Right):
    def test_after_m6(self):
        real = g._cmd_blocking
        replacements = []

        async def run(conn, command, *a, **kw):
            r = await real(conn, command, *a, **kw)
            if command.name == "mdi" and command.args[0] == "T5 M6":
                replacements.append(_replace_link())
            return r
        with patch.object(g, "_cmd_blocking", run):
            reply = self.act({"cmd": "tool_change", "tool_number": 5})
        print("tool", reply, self.lines(), replacements[0].calls)
        self.assertEqual((self.lines(), replacements[0].calls), (["T5 M6"], []))
        self.assertEqual(reply["error"], "T5 sent, length offset not set — connection changed")


class TestCuts(wr._Right):
    def test_reset(self):
        sent = []
        def pulse(p):
            self.hal.append(dict(p))
            if p.get('trip_reset'):
                sent.append(_replace_link())
            return True
        with patch.object(g, "_hal_send", pulse), patch.object(g, "_estop_hold", True):
            reply = self.act({"cmd": "estop_reset"})
        print("reset", reply, self.hal, self.cmd.names(), sent[0].names())
        self.assertIn("NML reset not sent", reply["error"])

    def test_capture(self):
        st = wr.current().stat
        st.g5x_index, st.rotation_xy = 1, 0.0
        st.g92_offset = st.g5x_offset = st.tool_offset = st.actual_position = (0.0,) * 9
        fields = {"twp_defined": 1, "kins_type": 2, "twp_datum_seq": 4}
        pstate = wr.types.SimpleNamespace(twp_defined=False, g5x_index=1, kins_type=0,
                                         rotary_offsets_clean=True, g92_xyz_clean=True)
        real = g._cmd_blocking
        sent = []

        async def step(conn, command, *a, **kw):
            rc = await real(conn, command, *a, **kw)
            if command.name == 'mdi' and command.args[0].startswith('G68.3'):
                sent.append(_replace_link())
            return rc

        with patch.object(g, "twp_capture_check", lambda s: None), \
                patch.object(g, "_live_policy_state", lambda a: pstate), \
                patch.object(g, "_reader_get", fields.get), \
                patch.object(g, "require_no_eoffset", lambda: None), \
                patch.object(g, "check_command", lambda *a, **k: None), \
                patch.object(g, "_cmd_blocking", step):
            reply = self.act({"cmd": "twp_capture"})
        print("capture", reply, self.lines(), sent[0].names())
        self.assertIn("Capture stopped after G68.3", reply["error"])


class TestLoad(wr._Right):
    def case(self, refused):
        import tempfile
        import time
        from pathlib import Path
        rt, mod = g._status_runtime, g._status_runtime_mod
        p = mod.LoadedProgram()
        p.gen_now = lambda: g._calc_gen.snapshot()[0]
        with tempfile.TemporaryDirectory() as nc:
            record = str(Path(nc) / "load.json")
            inst = (999, 42)
            self.enterContext(patch.object(g, "get_nc_files_dir", return_value=nc))
            for name, value in (("program", p), ("_load_record_path", record),
                                ("_get_instance", lambda: inst), ("_record_read", False), ("_recorded", None)):
                self.enterContext(patch.object(rt, name, value))
            a, b = (Path(nc) / name for name in ("previous.ngc", "sub.ngc"))
            for file in (a, b):
                file.write_text("M2\n")
            st = wr.current().stat
            st.file = str(a)
            st.interp_state = wr.linuxcnc.INTERP_IDLE
            mod.write_load_record(record, inst, str(a))
            self.assertEqual(rt.program_tick(st.file, True, time.monotonic()), str(a))
            old_id = g._active_program_id()
            if refused:
                r = self.act({"cmd": "load_file", "path": str(b)},
                             at=lambda n, args: n == "program_open", in_the_thread=True)
                print("load", r, self.cmd.names(), p.change_pending, p.last_requested_gen)
                self.assertFalse(r["ok"])
                self.assertNotIn("program_open", self.cmd.names())
            rt.program_tick(str(b), False, time.monotonic())
            rt.program_tick(str(a), True, time.monotonic())
            record_after = mod.read_load_record(record, inst)
            print("after flip", refused, p.loaded, p.change_pending, old_id, g._active_program_id(), record_after)
            self.assertNotEqual(record_after, (str(b),))
            self.assertNotEqual(p.loaded, str(b))

    def test_not_begun(self):
        self.case(True)

    def test_no_request(self):
        self.case(False)
```

### `scripts/test_r701_merge.py`

```python
from test_merge_development import repo


def test_new_base_after_fetch(repo):
    middle = repo.head
    repo.head = repo.commit("next")
    repo.gate()
    repo.ci([repo.run_row()])
    gh = repo.tmp / "bin" / "gh"
    gh.write_text(gh.read_text().replace("; sys.exit(0)", ""))
    with gh.open("a") as f:
        f.write("import subprocess\n")
        f.write(f"subprocess.run(['git','push','-q','origin','{middle}:refs/heads/development'], check=True)\n")
        f.write(f"open({str(repo.tmp / 'mid')!r}, 'w').write(subprocess.check_output(['git','--git-dir',{str(repo.origin)!r},'rev-parse','development'],text=True).strip())\n")
    r = repo.merge("--push")
    assert (repo.tmp / 'mid').read_text() == middle
    print("after fetch", r.returncode, repo.development() == repo.head, r.stdout)
    assert r.returncode == 1 and repo.development() == middle


def test_ci_tie(repo):
    rows = [repo.run_row(), repo.run_row(conclusion="failure", url="https://example.invalid/second")]
    answers = []
    for order in (rows, rows[::-1]):
        repo.ci(order)
        answers.append(repo.merge().returncode)
    print("same timestamp", answers)
    assert answers == [1, 1]
```
