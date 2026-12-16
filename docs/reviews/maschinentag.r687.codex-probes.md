# R687 · Gegenproben zu den Zulassungen der Stufe 1

16. Dezember 2026. Getrennte Archive von `65111281` und für den
XYZ-Vergleich `c6ecb81d`. Fake-LinuxCNC, lokaler WebSocket-TestClient,
HAL-Ausgang als Mitschrieb. Alle Angaben über Schreibungen beziehen
sich auf diese Mitschriebe. Kein Maschinenlauf. Die zeitlich gesetzten
Wechsel prüfen mögliche Abläufe, ihre Häufigkeit bleibt offen.

## Ergebnis an 65111281

| Fall in `test_r687.py` | Beobachtet | Erwartung |
| --- | --- | --- |
| `Reset.test_normal` | Kompensation aus, einmal `#3032=0.000000` | grün |
| `Reset.test_on`, `test_late` | Kompensation vor dem Befehl oder erst vor der MDI-Schreibung an. Beide Male derselbe MDI-Aufruf, gespeicherter Wert 0, `machine.outcome=taken` | rot, `probe` verweigert |
| `Reset.test_loss` | Neuer Reader ohne erstes Bild. Dieselbe Schreibung und Antwort | rot, `probe` meldet unbekannte Kompensation |
| `Zero.test_flip_same_angle` | Festes XYZ, MDI, G54 → G55 mit X-Versatz 25 beim zweiten Lesen. Einmal `O<go_to_zero> CALL [0.0000]` | rot, anderes aktives Fixture |
| `Record.test_step_poll` | Ein Fehler ausschließlich beim Poll des Laufdatensatzes. Nach der echten Rückfrage und Zustimmung `unchecked` kommt einmal `AUTO_STEP`, der Satz ist `sent` | rot, Leerlauf ohne Pause an dieser Stelle unbelegt |
| `Record.test_swap` | Version 11 und Pause nur beim Datensatz. „Machine state changed — press again“, kein AUTO | grün, Kontrolle zu R685 |
| `Drop.test_drop` | Erst nach `cmd_task.cancel()` endet die Zulassung. Der Aufruf von `_hal_write` mit `{"compensation_method": 1}` ist vor der Fortsetzung des Workers belegt | rot, Abbruch bereits angefordert |

Der Trennungstest führt den Methoden-Handler direkt unter dem
WebSocket-Worker aus. Er ersetzt seine Klassenprüfung durch eine
wartende positive Entscheidung. Die reguläre Abwicklung beim
Disconnect ruft `_drain_queue(cmd_queue)` synchron direkt nach dem
Cancel auf. Genau dort gibt die Probe den Thread frei und wartet
begrenzt auf dessen Ende. Damit bleibt die Reihenfolge reproduzierbar,
auch wenn der Eventloop im Normalfall schneller ist. Beide Prüfungen
des Abbruchzeichens und die Link-Prüfungen sind echt. Der Test
behauptet keine Rücknahme einer schon begonnenen HAL-Ausgabe.

## Wiederholen

Je ein leeres Verzeichnis pro Variante. Im Repo für den Bau z. B.

```sh
tmp=$(mktemp -d)
git archive 65111281 -- lcnc-gateway scripts/test_fixtures subroutines/probe_basic \
  examples/sim_config/twp/remap_subs examples/sim_config/remap_subs \
  lcnc-webui/src/permissions.ts | tar -xC "$tmp"
```

Den ersten Python-Block als `test_r687.py` im entpackten
`lcnc-gateway` ablegen. Dort mit dem Gateway-venv ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -o addopts= -s --tb=no test_r687.py
```

```python
import inspect
from unittest.mock import patch
import test_cal_gateway as cal
import test_admission_fields as af
import test_start_ask_gateway as ask

g, lc = af.gateway, af.linuxcnc


class Reset(cal._Base):
    def trial(self, stage):
        self.stat.axis_mask = 7
        reader = af.ReaderStandIn(self, g, {"z_eoffset_enable": stage == "early"})
        if stage == "lost":
            reader.reconnect()
        orig = g._cmd_blocking
        async def before_write(conn, command, *args, **kw):
            if stage == "late" and command.name == "mdi":
                reader.snapshot(z_eoffset_enable=True)
            return await orig(conn, command, *args, **kw)
        with patch.object(g, "_cmd_blocking", before_write):
            r = self.send({"cmd": "cal_reset"})
        print(stage, g._controller_gate_refusal("probe", True), r,
              self.rec()["value"], self.cmd.mdis())
        if stage == "normal":
            assert r["ok"] and self.cmd.mdis() == ["#3032=0.000000"]
        else:
            assert not self.cmd.mdis()

    def test_normal(self):
        self.trial("normal")

    def test_on(self):
        self.trial("early")

    def test_loss(self):
        self.trial("lost")

    def test_late(self):
        self.trial("late")


class Zero(af._Base):
    def test_flip_same_angle(self):
        st = af.current().stat
        st.axis_mask = 7
        st.joints, st.homed = 3, (1, 1, 1) + (0,) * 6
        g._kins_is_switchable = lambda: False
        g._twp_capable = lambda: False
        st.task_mode, st.g5x_index, st.g5x_offset = lc.MODE_MDI, 1, (0.0,) * 9
        def switch():
            st.g5x_index, st.g5x_offset = 2, (25.0,) + (0.0,) * 8
        count = self._change_at_read(2, switch)
        r = self._send({"cmd": "go_to_zero"}, task_mode=lc.MODE_MDI)
        assert count[0] >= 2 and st.g5x_index == 2
        print("G54 -> G55", r, self._mdi_lines())
        assert not self._mdi_lines()


class Record(ask.StartAskBase):
    def test_step_poll(self):
        msg = self.start(cmd="auto_step", check={"calc": "none"})
        self.verdict = (False, "a parse runs or is pending")
        ask_id = self.send(msg)["ask"]["ask_id"]
        st = ask.current().stat
        orig = st.poll
        failures = []
        def once():
            if inspect.currentframe().f_back.f_code.co_name == "_begin_run_basis":
                failures.append(1)
                raise RuntimeError("record STAT unavailable")
            return orig()
        with patch.object(st, "poll", once):
            r = self.send({**msg, "consent": {"ask_id": ask_id, "kind": "unchecked"}})
        print("poll", len(failures), r, self.autos(), (g._run_basis or {}).get("state"))
        assert failures and not self.autos()

    def test_swap(self):
        st = ask.current().stat
        real = g._begin_run_basis

        async def pause(*a, **kw):
            self.publish(11)
            st.interp_state, st.paused = lc.INTERP_PAUSED, True
            try:
                return await real(*a, **kw)
            finally:
                st.interp_state, st.paused = lc.INTERP_IDLE, False

        msg = self.start(cmd="auto_step", check={"calc": "ended", "result": "full-clear", "version": 10})
        with patch.object(g, "_begin_run_basis", pause):
            r = self.send(msg)
        print("swap", r, self.autos())
        assert not r["ok"] and not self.autos()


class Drop(af.unittest.TestCase):
    def test_drop(self):
        wsmod = af.ws_worker
        inside, release, ended = [af.threading.Event() for _ in range(3)]
        observed, sent = [], []
        drain = g._drain_queue

        def admit(gate, armed):
            assert gate == "probe" and armed
            inside.set()
            return None if release.wait(5) else "timed out"

        async def handler(msg, armed, conn_key=None):
            return await g._cmds_files_and_probing(msg["cmd"], msg, armed, conn_key)

        def after_cancel(q):
            if inside.is_set() and not release.is_set() and not g._clients:
                release.set()
                observed.append(ended.wait(2))
            return drain(q)

        def observe(*a, **kw):
            try:
                return call(*a, **kw)
            finally:
                ended.set()

        call = g._admitted_hal_call
        with wsmod._Harness() as h, patch.object(g, "_drain_queue", after_cancel), \
                patch.object(g, "_controller_gate_refusal", admit), \
                patch.object(g, "_admitted_hal_call", observe), \
                patch.object(g, "_hal_write", lambda req: sent.append(req) or True):
            g.handle_command = handler
            with wsmod.TestClient(g.app) as client:
                with client.websocket_connect("/ws") as ws:
                    wsmod._arm(ws)
                    ws.send_json({"cmd": "set_compensation_method", "method": 1})
                    self.assertTrue(inside.wait(5))
                self.assertTrue(h.wait_tag("ws.disconnect", 5.0))
        print("drop", observed, sent)
        assert observed == [True] and not sent
```

## Vergleich auf festem XYZ

Für die Basis nur die beiden Testdateien `reader_fixture.py` und
`test_admission_fields.py` aus dem Bau ins Basisarchiv dazulegen.
Diesen Block als `test_xyz687.py` in beiden Archiven mit dem obigen
pytest-Aufruf für diese Datei ausführen. Die vier geerbten Fälle
bestehen auf beiden Köpfen. Beim Zusatzfall ist das veröffentlichte
Bild noch günstig. Die Basis liefert `{"compensation_method": 1}`,
der Bau verweigert mit „Surface compensation state unknown — HAL
reader stale“ ohne Aufruf. Das entspricht der Regel zur Verbindung.

```python
import test_admission_fields as af


class Method(af.TestNoNewRefusalOnThreeAxes):
    def test_reconnected(self):
        calls = self._hal_calls()
        self.reader.reconnect()
        r = self._send({"cmd": "set_compensation_method", "method": 1})
        print("reconnect", r, calls)
        assert not calls
```

## Mutante und Gegenkontrolle in getrennten Kopien

1. Nur in `gateway.py:12545` das Argument `run_intent="start"` weglassen.
   `test_admission_fields.py test_start_ask_gateway.py test_command_dispatch.py`
   bleiben grün (231 Tests und 60 Untertests). Zusätzlich läuft
   `test_r687.py::Record::test_swap` rot mit `ok=True` und einem
   `AUTO_STEP`. Der unveränderte Kopf verweigert in diesem Fall.
2. Auf einer frischen Kopie den folgenden Block in `lcnc-gateway`
   ausführen. Er variiert nur die vier benannten Stellen. Danach
   bestehen `test_r687.py test_admission_fields.py test_cal_gateway.py`
   zusammen (169 Tests, davon alle acht Gegenproben, und 29 Untertests).
   Die Kontrolle lässt die Speicherung bei Reset unverändert. Sie
   prüft, ob das nachfolgende MDI unterbleibt.

```python
from pathlib import Path
p = Path("gateway.py")
s = p.read_text()
def swap(a, b):
    global s
    assert s.count(a) == 1, a
    s = s.replace(a, b)
swap('_controller_gate_refusal("ready", True) or _probe_unit_refusal()',
     '_controller_gate_refusal("probe" if job == "cal_reset" else "ready", True) or _probe_unit_refusal()')
swap('        _trace.emit_exc("run_basis.poll_failed", e)',
     '        _trace.emit_exc("run_basis.poll_failed", e)\n        if intent == "start":\n            raise _WriteRefused(_STEP_STATE_CHANGED) from e')
swap('            now, why_now = zero_plan(_controller_read(armed))',
     '            read1 = _controller_read(armed)\n            now, why_now = zero_plan(read1)')
swap('return None if now == lines else _ZERO_BASIS_CHANGED',
     'return None if now == lines and read1.state.g5x_index == read0.state.g5x_index else _ZERO_BASIS_CHANGED')
swap('        _finally_t0 = time.monotonic()\n        _set_phase(f"ws_endpoint.finally.entry client#{client_id}")',
     '        if client.cmd_abort_sign is not None and not _finished_at_disconnect(client.cmd_inflight_msg):\n            client.cmd_abort_sign.set()\n        _finally_t0 = time.monotonic()\n        _set_phase(f"ws_endpoint.finally.entry client#{client_id}")')
p.write_text(s)
```
