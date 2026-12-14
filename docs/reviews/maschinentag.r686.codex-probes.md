# R686 · Pausierter Step ohne lokalen Laufdatensatz

14. Dezember 2026. Isolierte Kopie von `lcnc-gateway` aus `c6ecb81d`,
Gateway-venv, Fake-Bindung und `StartAskBase` aus `test_start_ask_gateway.py`.
Die Probe gibt dem veröffentlichten Bild und STAT denselben Zustand
(AUTO, `INTERP_PAUSED`, Pause-Flag gesetzt). Der Gateway hat seit
seinem Start keinen Lauf aufgezeichnet. Die Testdaten sagen nichts
darüber aus, wie die Pause entstanden ist.

Die Soll-Assertion ist die beibehaltene Zulassung bei bestehender
Resume-Klasse. Die erste Zeile zeigt das Verhalten am Ausgangskopf.
Die übrigen Zeilen bilden die jeweilige Entscheidung im Testprozess
nach. Der Handler, die Ausführung im Schreibthread und die Aufzeichnung
der CMD-Aufrufe bleiben erhalten.

| Fall | Antwort | CMD | `_run_basis`, `_run_seq` |
| --- | --- | --- | --- |
| `test_base` | ok | einmal AUTO_STEP | None, 0 |
| `test_plan` mit der zusätzlichen Pflicht aus v3.2 | abgelehnt, einzige rote Assertion | keine | None, 0 |
| `test_preserve_none` mit der Resume-Klasse | ok | einmal AUTO_STEP | None, 0 |
| `test_power_lost` mit derselben Klasse und vor der Schreibung entfallenem `enabled` | Machine off | keine | None, 0 |

Den Python-Block als `lcnc-gateway/test_r686.py` in der Kopie ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -s test_r686.py --tb=short
```

```python
from unittest.mock import patch
import test_start_ask_gateway as f

g, lc = f.gateway, f.linuxcnc


class Continuation(f.StartAskBase):
    def check_continuation(self, model, enabled=True):
        st = f.current().stat
        st.interp_state, st.paused = lc.INTERP_PAUSED, True
        g._shared_status = f._payload(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=True)
        g._run_basis, g._run_seq = None, 0
        real_cmd = g._cmd_blocking

        async def dispatch(conn, command, *a, **kw):
            assert command.name == "auto" and command.args[0] == lc.AUTO_STEP
            if model != "base":
                kw["admit"] = g._gate_admit("resume", True)
            return await real_cmd(conn, command, *a, **kw)

        async def continuation(*a, **kw):
            assert kw["step"]
            if model == "require_record" and g._run_basis is None:
                raise g._WriteRefused("missing run record (model)")
            st.enabled = enabled
            return None

        with patch.object(g, "_cmd_blocking", dispatch), \
             patch.object(g, "_begin_run_basis", g._begin_run_basis if model == "base" else continuation):
            r = f._run(g.handle_command({"cmd": "auto_step"}, True, self.key))
        print(model, enabled, r, self.writes(), g._run_basis, g._run_seq)
        assert g._run_basis is None and g._run_seq == 0
        assert r["ok"] == enabled
        assert self.autos() == ([(lc.AUTO_STEP,)] if enabled else [])

    def test_base(self):
        self.check_continuation("base")

    def test_plan(self):
        self.check_continuation("require_record")

    def test_preserve_none(self):
        self.check_continuation("preserve")

    def test_power_lost(self):
        self.check_continuation("preserve", enabled=False)
```

Außerdem grün am Ausgangskopf waren die drei vorhandenen Fälle
`test_a_step_in_a_paused_program_clears_nothing`,
`test_a_step_from_idle_asks_a_paused_step_never` und
`test_a_step_in_a_paused_run_from_line_keeps_its_line` sowie alle
sechs Fälle der [R685-Kontrolle](maschinentag.r685.codex-probes.md)
(`test_bound_*`). Die R685-Kontrolle beginnt in jedem Fall mit einem
vorhandenen Datensatz.
