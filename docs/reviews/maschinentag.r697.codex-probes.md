# R697 · Gegenproben zu Stufe 3a v2

16. Dezember 2026 · Plan `db3f5baa` · Code `ce04df38`

Planprüfung mit TestClient, Fake-Bindung und temporären Dateien. Es
gibt noch keinen Bau von 3a. Die roten Prüfungen zeigen, wo die
angegebene Einzeländerung oder der heutige Ablauf die verlangte
Eigenschaft verfehlt. Die Fälle mit künstlich verweigerter Schreibung
sind Modelle für die Planung. Beim Bau die Entwaffnung an der
jeweiligen Stelle auslösen und die wirkliche Zulassung entscheiden lassen.

## Ergebnis

**5 rot, 7 grün, 4 Untertests grün.**

| Fall | Eingriff | Beobachtung |
|---|---|---|
| `TestClose` | Unterstützter `jog_cont` ohne Lease, Worker belegt, Entwaffnen eingereiht, sofortiger WS-Schluss. In der Variante sind nur Arm-Bit und Lease-Ende zum Empfang vorgezogen. | Kontrolle mit heutiger Übergabe an den Disconnect sendet genau einen Stopp. Die Variante sendet keinen, Achse 0 bleibt gebucht. Kein Timer für diese Buchung. |
| `TestResume` | Echte Entwaffnung, danach Vorschubbefehl bei unscharfer Verbindung hinter einem wartenden Worker. Ein zweites `hello` auf demselben Socket überholt die FIFO. | Ohne Resume bleibt die Verbindung unscharf und der Auftrag wird abgelehnt. Mit Resume wird der wartende Auftrag mit `ok=True` und einem `feedrate(0.8)` ausgeführt. Kein Widerruf zwischen Empfang und Schreibung. |
| `TestReload` | Entwaffnung nach dem Ersetzen der Datei mit T1 Z49. Im zweiten Fall schreibt ein anderer Schreiber vor der Rückkehr aus dem Schreibhelfer T1 Z77 an denselben Pfad. | Gleicher Link und Pfad. Beide Male genau ein Load. Einmal Z49 und `confirmed`, einmal Z77 und erst danach `unconfirmed`. Die grüne Linkwechsel-Kontrolle sendet keinen Load. |
| `TestG30` | Nur den zweiten Synch nach übernommener MDI-Zeile mit `_WriteRefused("NOT_ARMED")` ablehnen. | Interpreter 120, Datei 100, Antwort nur `ok=False, error=NOT_ARMED`. Kontrolle mit beiden Synchs bestätigt die Werte. |
| `TestReset` | Widerruf unmittelbar nach Aufzeichnung des Reset-Impulses und vor der simulierten letzten NML-Prüfung. | Beide Male nur `trip_reset=True` und `NOT_ARMED`. Das vorhandene `_estop_hold` bleibt jeweils wie vorher. Der Plan behauptet einen gesetzten Hold auch ohne gesetzten Anfangswert. Die Probe sagt nichts über eine physische Kette aus. |

## Wiederholung

Temporäre Kopie aus `git archive ce04df38 lcnc-gateway scripts examples/sim_config`.
Den Python-Block als `lcnc-gateway/test_r697.py` ablegen. Im Verzeichnis
`lcnc-gateway` mit dem Python der Gateway-venv ausführen. Der erste
Versuch in der Sandbox erreichte das Zeitlimit im TestClient. Der
ausgewertete lokale Lauf dauerte 2,66 s.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no \
  test_r697.py::TestClose test_r697.py::TestReload test_r697.py::TestG30 \
  test_g30.py::TestG30Write::test_a_confirmed_write_synchs_writes_synchs_and_reads_back \
  test_tool_proof_gateway.py::TestThePostWriteWait::test_no_reload_sent_ends_the_job_at_once \
  test_tool_proof_gateway.py::TestMTI35TheAdmissionAfterTheCheck::test_a_disarm_while_the_check_reads \
  test_r697.py::TestResume test_r697.py::TestReset
```

```python
import asyncio
import threading
from unittest.mock import patch

from test_jog_lease_gateway import _Ws, _Lease, _run, _payload, TestClient, JC, JS, gateway as g
from test_tool_proof_gateway import _Tools, TABLE
from test_g30 import _G30Case


class TestClose(_Ws):
    def run_case(self, early):
        blocked, queued, closed = (threading.Event() for _ in range(3))

        async def handle(msg, armed, conn_key=None):
            if msg["cmd"] == "zz_hold":
                blocked.set()
                await asyncio.Event().wait()
            return await self.real_handle(msg, armed, conn_key)

        with patch.object(g, "handle_command", handle), \
                patch.object(g, "_start_disconnect_grace", closed.set), \
                patch.object(g, "_armed_resume_holds", {}), TestClient(g.app) as tc:
            with tc.websocket_connect("/ws") as ws:
                self.arm(ws)
                ws.send_json({"cmd": "jog_cont", "axis": 0, "vel": 5., "req_id": "start"})
                self.pump(ws, 2, until=lambda f: f.get("req_id") == "start")
                self.assertTrue(self.reply("start")["ok"])
                self.assertEqual(self.writes(), [(JC, 0, 0, 5.)])
                ws.send_json({"cmd": "zz_hold"})
                self.assertTrue(blocked.wait(2))
                c, = g._clients.values()
                put = c.cmd_queue.put_nowait

                def receive(item):
                    if early:
                        c.armed = False
                        g._end_client_leases(c.conn_key, why="disarm")
                    put(item)
                    queued.set()

                with patch.object(c.cmd_queue, "put_nowait", receive):
                    ws.send_json({"cmd": "arm", "armed": False})
                    self.assertTrue(queued.wait(2))
                    self.assertEqual((c.armed, c.cmd_queue.qsize()), (not early, 1))
                ws.close()
                self.assertTrue(closed.wait(3))
            print("close", early, self.writes(), "booked", list(g._active_jogs))
            self.assertEqual(self.writes()[1:], [(JS, 0, 0)])

    def test_before(self):
        self.run_case(False)

    def test_early(self):
        self.run_case(True)


class TestReload(_Tools):
    def run_case(self, swapped):
        write = g.write_tool_table

        def committed(*a):
            data = write(*a)
            self.writer.armed = False
            if swapped:
                self.table.write_text(TABLE.replace("Z50", "Z77"))
            return data

        with patch.object(g, "write_tool_table", committed), patch.object(g, "TOOL_RELOAD_WAIT_S", .1):
            r = self.send({"cmd": "save_tool", "tool_number": 1, "z_offset": 49.,
                           "expected": self.expect(1)})
        print("reload", swapped, self.writer.armed, self.io.loads,
              self.io.stat.tool_table[1].zoffset, r.get("reload"))
        self.assertEqual((r["ok"], self.writer.armed, self.io.loads), (True, False, 0 if swapped else 1))

    def test_after_file(self):
        self.run_case(False)

    def test_swapped(self):
        self.run_case(True)


class TestG30(_G30Case):
    def test_after_mdi(self):
        real = g._cmd_blocking

        async def gated(conn, command, *a, **kw):
            if self.task.names() == ["synch", "mdi"] and command.name == "task_plan_synch":
                raise g._WriteRefused("NOT_ARMED")
            return await real(conn, command, *a, **kw)

        with patch.object(g, "_cmd_blocking", gated):
            r = self.send({"cmd": "set_g30", "values": {"x": 120.}, "based_on": self.stored()})
        print("g30", self.task.calls, self.task.params[5181], self.file(5181), r)
        self.assertTrue(r.get("confirmed"), r)


class TestResume(_Ws):
    def run_case(self, resume):
        entered, release = threading.Event(), threading.Event()

        async def handle(msg, armed, conn_key=None):
            if msg["cmd"] == "zz_hold":
                entered.set()
                for _ in range(500):
                    if release.is_set():
                        break
                    await asyncio.sleep(.01)
                return {"ok": True}
            return await self.real_handle(msg, armed, conn_key)

        with patch.object(g, "handle_command", handle), patch.object(g, "_armed_resume_holds", {}), \
                TestClient(g.app) as tc, tc.websocket_connect("/ws") as ws:
            self.arm(ws)
            c, = g._clients.values()
            ws.send_json({"cmd": "arm", "armed": False, "req_id": "off"})
            self.pump(ws, 2, until=lambda f: f.get("req_id") == "off")
            self.assertFalse(self.reply("off")["armed"])
            ws.send_json({"cmd": "zz_hold"})
            self.assertTrue(entered.wait(2))
            try:
                ws.send_json({"cmd": "set_feed_override", "scale": .8, "req_id": "old"})
                self.pump(ws, 1, until=lambda f: c.cmd_queue.qsize() == 1)
                self.assertEqual((c.armed, c.cmd_queue.qsize()), (False, 1))
                ws.send_json({"cmd": "hello", "session": "jog-lease", "resume_armed": resume})
                self.pump(ws, 2, until=lambda f: "conn_key" in f)
                print("hello", resume, "armed now", c.armed, "queued", c.cmd_queue.qsize())
            finally:
                release.set()
            self.pump(ws, 2, until=lambda f: f.get("req_id") == "old")
            print("reply", self.reply("old"), self.cmd.calls)
            self.assertFalse(self.reply("old")["ok"])
            self.assertNotIn("feedrate", self.cmd.names())

    def test_hello(self):
        self.run_case(True)

    def test_plain(self):
        self.run_case(False)


class TestReset(_Lease):
    def run_case(self, held):
        sent = []

        def record(payload):
            sent.append(payload)
            if payload.get("trip_reset"):
                self.writer.armed = False
            return True

        async def last_check(*a, **kw):
            if not self.writer.armed:
                raise g._WriteRefused("NOT_ARMED")
            self.fail("unexpected NML")

        with patch.object(g, "_estop_hold", held), patch.object(g, "_hal_send", record), \
                patch.object(g, "_cmd_blocking", last_check), patch.object(g, "_shared_status", _payload()):
            r = _run(g.handle_command({"cmd": "estop_reset"}, True, self.writer.conn_key))
            print("reset", held, sent, r, "hold after", g._estop_hold)
            self.assertEqual(r, {"ok": False, "error": "NOT_ARMED"})
            self.assertEqual(sent, [{"trip_reset": True}])
            self.assertTrue(g._estop_hold)

    def test_held(self):
        self.run_case(True)

    def test_initial(self):
        self.run_case(False)
```
