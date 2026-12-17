# R704 · Gegenproben zu Stufe 3a

17. Dezember 2026 · `9d01b4ea..07002e36` · Produktstand `0d8f9e33`

## Stand und Reichweite

Temporäre Kopie aus `git archive 07002e36`, Python 3.13.5 und pytest
9.0.3. Die Proben verwenden die Fake-Bindung des Projekts. Der
Rekorder zeigt, mit welchen Argumenten die Bindung aufgerufen wurde.
Ein Fehler nach dem Eintrag im Rekorder bildet einen Aufruf mit
ungeklärtem Ausgang ab. Ob der Controller etwas übernommen hat oder
eine Bewegung stattfand, lässt sich daraus nicht ableiten.

Der gemeinsame Lauf der bisherigen Gateway-Proben und der betroffenen
Testmodule ergab 1309 bestanden, einen Fehler und 2204 bestandene
Unterfälle, einschließlich geerbter Wiederholungen. [R701](maschinentag.r701.codex-probes.md)
13/13 (wie zuletzt ohne die Ausgabe von `p.last_requested_gen`),
[R702](maschinentag.r702.codex-probes.md) 15/16 und
[R703](maschinentag.r703.codex-probes.md) 10/10. Der einzige Fehler
war die alte Erfolgserwartung in `test_window_record`. Die neue
Ablehnung bei laufender Rücknahme und der Neustart mit rechtzeitig
freigegebener Veröffentlichung sind abgedeckt.

Zusammen mit den drei alten Probendateien liefen diese Module in
`lcnc-gateway` mit `python3 -I -B -m pytest -p no:cacheprovider -o addopts= -v`.

```text
test_r703.py
test_r701.py
test_r702.py
test_write_right.py
test_status_runtime.py
test_calc_lifetime_wiring.py
test_jog_lease_gateway.py
test_program_reload_unload.py
test_program_identity.py
test_gateway_util.py
test_button_gates_e.py
test_start_ask_gateway.py
test_start_coord.py
test_admission_fields.py
test_rfl_guard.py
test_coord_gateway.py
test_toolsetter_basis.py
test_toolsetter_sync.py
test_command_dispatch.py
```

Die vorliegenden Berichte `rg-right-7.json` und
`jog-{main,jog-lease,sl}-20261217T…/report.json` nennen alle
`0d8f9e33` und PASS. Hauptlauf 86 PASS und 3 incomplete,
Lease 9 PASS, SL 15 PASS. Alle drei Rückgaben sind als vollständig
vermerkt. Eigene Läufe beschränkten sich auf lokale Tests.

## Neue Gegenproben

Zwei Läufe mit jeweils acht roten Proben und vier grünen Kontrollen.
Die Zeiten unten sind künstliche Beobachtungsfenster im Testprozess.
Sie messen keine reale Plattenlatenz.

| Probe `test_704_…` | An der Bindung beobachtet | Ergebnis |
|---|---|---|
| `drop_normal` | Nach der Kündigung des Handlers kehrt der Aufruf normal zurück. Genau ein Stopp für X | grün |
| `drop_leased`, `drop_unleased`, `drop_step` | Derselbe Ablauf mit Fehler nach dem Mitschnitt. Nur der Start, keine Buchung, einmal `jog.stop_for_client_noop` | 3 rot |
| `stays`, `replaced` | XYZ bleibt XYZ. Der zweite Aufruf nutzt Teleop Y (0, 1), der Handstopp Gelenk 1 (1, 1), auch bei unveränderter Verbindung | 2 rot |
| `target` | Nach XYZ → XZ nutzt der zweite Aufruf Z (0, 2), der Handstopp (0, 1) | rot |
| `target_control` | Wenn der zweite Aufruf normal zurückkehrt, nutzen Schritt und Stopp beide (0, 2) | grün |
| `table_abort` | Trotz eines von `_preempt_inflight` gekündigten Handlers nach 400 ms kein Abort. Nach Freigabe ein Reload und ein Abort | rot |
| `table_expiry` | 400 ms nach Ablauf ist der Stopp eingeplant. Bis zur Freigabe nur der Dauerjog, danach auch der Stopp | rot |
| `table_control` | Die zusätzliche Lesung beginnt bei gehaltener Sperre vor dem Reload. Nach Freigabe genau ein Reload | grün |
| `table_moving` | Bereits bei Zulassung gemeldete Bewegung verhindert die Lesung. Der Lease-Stopp geht hinaus | grün |

**Ablauf.** `TestDrop` nutzt die WebSocket-Route mit dem TestClient.
Der erste Jog-Aufruf kehrt erst zurück, wenn die Route den laufenden
Handler gekündigt hat. Für den Schritt bekommt die echte Wegprüfung
eine X-Spanne von 100. `TestMoved` bildet die Modi und Achszuordnungen
über die vorhandenen Fixtures nach. Bei `stays` bleibt auch die
Scharfschaltung bestehen. Der alte Schritt hinterlässt eine Buchung
ohne Lease. Bei `TestTable` gehen alle anderen Dateizugriffe durch.
Nur der Vergleich im Kontext `tool_table_reload` wartet. Der
Ablauffall meldet bei Zulassung noch Stillstand und wechselt erst
während des Vergleichs auf Bewegung. Die Kontrolle `table_moving`
setzt die Bewegung bereits vor `add_tool`. Der Abort-Fall braucht
überhaupt keinen laufenden Jog.

## Wiederholung

Den folgenden Block in der temporären Kopie als
`lcnc-gateway/test_r704.py` ablegen. Im Gateway-Verzeichnis mit
der Testumgebung des Projekts ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= --tb=short --show-capture=no -q -s test_r704.py -k test_704
```

```python
import asyncio
from threading import Event
from unittest.mock import patch

import test_write_right as wr
from test_write_right import gateway as g


class TestDrop(wr._Wire):
    def drop(self, leased, throws, step=False):
        sent, cut, settled = Event(), Event(), Event()
        jog, emit, settle = self.cmd.jog, g._trace.emit, g._settle_disarm

        def write(*a):
            jog(*a)
            if a[0] != wr.JS:
                sent.set()
                assert cut.wait(4)
                if throws:
                    raise wr.linuxcnc.error("no channel")

        def trace(tag, *a, **kw):
            emit(tag, *a, **kw)
            if tag == "ws.command_cancelled_on_disconnect":
                cut.set()

        async def finish(*a, **kw):
            await settle(*a, **kw)
            settled.set()

        span = g.step_span_refusal

        def span_x(entries, joint, _rows):
            return span(entries, joint, [{"letter": "X", "axis_span": 100.0}])

        self.cmd.jog = write
        with patch.object(g._trace, "emit", trace), patch.object(g, "_settle_disarm", finish), \
                patch.object(g, "step_span_refusal", span_x), self.http() as http:
            with self.page(http) as ws:
                msg = {"cmd": "jog_incr" if step else "jog_cont", "axis": 0, "vel": 5.0, "req_id": "j"}
                if leased:
                    msg["lease"] = 7
                if step:
                    msg["distance"] = 1.0
                ws.send_json(msg)
                assert sent.wait(2)
            assert cut.wait(2) and settled.wait(3)
            print("disconnect", leased, throws, step, self.writes(), list(g._active_jogs),
                  "noop", len(self.tags("jog.stop_for_client_noop")))
            assert self.writes()[0][0] == (wr.JI if step else wr.JC)
            assert self.writes()[-1] == (wr.JS, 0, 0)

    def test_704_drop_normal(self):
        self.drop(True, False)

    def test_704_drop_leased(self):
        self.drop(True, True)

    def test_704_drop_unleased(self):
        self.drop(False, True)

    def test_704_drop_step(self):
        self.drop(False, True, True)


class TestTable(wr._Tools):
    def table_wait(self, stop):
        from time import monotonic
        reached, release = Event(), Event()
        real, observations = g._read_table_bytes, []
        self.writer.armed_link = g.link()
        self.io.jog = self.cmd.jog
        self.io.abort = self.cmd.abort
        self.io.wait_complete = lambda *_: wr.linuxcnc.RCS_DONE

        def read(path):
            if getattr(g._write_right.get(), "name", "") == "tool_table_reload":
                observations.append((g._get_cmd_lock().locked(), self.io.loads))
                reached.set()
                assert release.wait(4)
            return real(path)

        async def go():
            ck = self.writer.conn_key
            g._write_right.set(g._receipt_right(self.writer))
            if stop in ("expiry", "moving"):
                msg = {"cmd": "jog_cont", "axis": 0, "vel": 5.0, "lease": 1}
                g._receive_jog_lease(ck, msg)
                r = await g.handle_command(msg, True, ck)
                assert r["ok"], r
                lease = g._jog_leases.get((ck, 1))
                if stop == "moving":
                    wr.current().stat.current_vel = 5.0
                    wr.current().stat.inpos = False
            job = asyncio.create_task(g.handle_command(
                {"cmd": "add_tool", "tool_number": 8}, True, ck))
            self.writer.cmd_inflight_msg = {"cmd": "add_tool"}
            self.writer.cmd_inflight = "add_tool"
            self.writer.cmd_inflight_task = job
            try:
                if stop == "moving":
                    r = await job
                    print("moving", r, observations, self.io.loads)
                    assert "Machine moving" in r["error"] and observations == [] and self.io.loads == 0
                    await asyncio.sleep(max(0, lease.deadline - monotonic()) + 0.3)
                    await wr._settled()
                    assert self.cmd.calls[-1][1] == (wr.JS, 0, 0)
                    return
                if not await asyncio.to_thread(reached.wait, 1):
                    print("job", job.result() if job.done() else "waiting")
                    raise AssertionError("missed reload")
                assert observations == [(True, 0)]
                if stop == "abort":
                    assert g._preempt_inflight("abort", 7) == 1
                    task = asyncio.create_task(g.handle_command({"cmd": "abort"}, False, None))
                    await asyncio.wait({task}, timeout=0.4)
                elif stop == "expiry":
                    wr.current().stat.current_vel = 5.0
                    wr.current().stat.inpos = False
                    await asyncio.sleep(max(0, lease.deadline - monotonic()) + 0.4)
                    assert lease.stop_scheduled
                before = list(self.cmd.calls)
            finally:
                release.set()
            await asyncio.gather(job, return_exceptions=True)
            if stop == "abort":
                assert (await task)["ok"]
            else:
                assert job.result()["ok"], job.result()
            await wr._settled()
            print("table", stop, "before", before, "after", self.cmd.calls, "reloads", self.io.loads)
            assert self.io.loads == 1
            if stop is not None:
                assert self.cmd.calls[-1][0] == ("abort" if stop == "abort" else "jog")
                if stop == "expiry":
                    assert self.cmd.calls[-1][1] == (wr.JS, 0, 0)
                assert before == self.cmd.calls

        g._active_jogs.clear()
        with patch.object(g, "_read_table_bytes", read), patch.object(g, "_shutting_down", False), \
                patch.object(g, "_jog_leases", g._jog_lease_mod.LeaseTable()):
            asyncio.run(go())

    def test_704_table_abort(self):
        self.table_wait("abort")

    def test_704_table_expiry(self):
        self.table_wait("expiry")

    def test_704_table_control(self):
        self.table_wait(None)

    def test_704_table_moving(self):
        self.table_wait("moving")


class TestMoved(wr._Right):
    def changed(self, fault):
        msg = {"cmd": "jog_incr", "axis": 1, "vel": 5.0, "distance": 1.0}

        def step(mask, axes):
            rows = [{"axis_span": 100, "letter": l} for l in axes]
            wr.current().stat.axis_mask = mask
            with patch.object(g, "_axis_joint_map", return_value={"axes": rows}):
                return self.act(msg, axis_mask=mask)

        one = step(7, "XYZ")
        assert one["ok"], one
        assert g._active_jogs[1][:2] == (0, 1)
        cmd = wr._replace_link()
        assert g._arm(self.writer, g.link())
        jog = cmd.jog

        def raw(*a):
            jog(*a)
            if fault and a[0] == wr.JI:
                raise wr.linuxcnc.error("no channel")

        cmd.jog = raw
        two = step(5, "XZ")
        saved = g._active_jogs[1][:2]
        three = self.act({"cmd": "jog_stop", "axis": 1}, axis_mask=5)
        print("rebind", one, two, saved, three, cmd.calls)
        assert two["ok"] == (not fault) and three["ok"]
        assert [a for n, a, k in cmd.calls if n == "jog"] == [(wr.JI, 0, 2, 5.0, 1.0), (wr.JS, 0, 2)]

    def test_704_target(self):
        self.changed(True)

    def test_704_target_control(self):
        self.changed(False)

    def same_axes(self, replace):
        st = wr.current().stat
        st.axis_mask = 7
        msg = {"cmd": "jog_incr", "axis": 1, "vel": 5.0, "distance": 1.0}
        rows = [{"letter": l, "joint": j, "reason": None, "max_vel": 20.0, "joint_span": 100.0, "axis_span": 100.0}
                for j, l in enumerate("XYZ")]
        facts = {"enabled": True, "fraction": 1.0, "axes": rows, "reason": None}
        with patch.object(g, "_axis_joint_map", return_value={"axes": rows}), patch.object(g, "_joint_jog_facts", lambda: facts):
            st.homed, st.motion_mode = (0,) * 16, wr.linuxcnc.TRAJ_MODE_FREE
            one = self.act(msg)
            assert one["ok"], one
            assert g._active_jogs[1][:2] == (1, 1)
            cmd = wr._replace_link() if replace else self.cmd
            if replace:
                assert g._arm(self.writer, g.link())
            jog = cmd.jog

            def raw(*a):
                jog(*a)
                if a[0] == wr.JI:
                    raise wr.linuxcnc.error("no channel")

            cmd.jog = raw
            st.homed, st.motion_mode = (1,) * 16, wr.linuxcnc.TRAJ_MODE_TELEOP
            two = self.act(msg)
            saved = g._active_jogs[1][:2]
            three = self.act({"cmd": "jog_stop", "axis": 1})
            print("same axes", replace, one, two, saved, three, cmd.calls)
            assert not two["ok"] and "unclear" in two["error"]
            assert three["ok"]
            assert [a for n, a, k in cmd.calls if n == "jog"][-2:] == [(wr.JI, 0, 1, 5.0, 1.0), (wr.JS, 0, 1)]

    def test_704_stays(self):
        self.same_axes(False)

    def test_704_replaced(self):
        self.same_axes(True)
```
