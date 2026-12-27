# R851 · MT-I369 · Start ohne Startdatensatz

Geprüft an `727c08cfc1ff7e29bd1086fec606cbcba042916a` im Export unter `lcnc-gateway/`. Die Aufzeichnungen enden an der Fake-Bindung. Sie zeigen die Befehle des Gateways. Eine Ausführung durch LinuxCNC oder eine Häufigkeit auf der Maschine ist damit nicht belegt.

## Start ab Zeile

`record851.py` geht mit der Bestätigung `unchecked` durch `handle_command`. Wie in R850 verwendet die Probe eine temporäre Datei, die echte Berechnung von `program_source` und den echten `run_start_check`. Die Testumgebung simuliert u. a. die Veröffentlichung und die Synchronisation der Werkzeugsetzerwerte. Für die Sequenz ist der Rückzug gewählt und Z bereits oben. Bei der Umschaltung nach AUTO bleibt der Text gleich, wird ersetzt oder unter dem bisherigen Pfad unerreichbar. Die Programm-ID bleibt gleich.

Die einzige Abweichung zwischen den beiden Statusfolgen ist die zweite Abfrage nach dem Modusbefehl. Die erste bestätigt den Modus, die zweite gehört zu `_begin_run_basis`. Die nächste Abfrage sieht wieder `IDLE`. Die Probe verändert weder den Rückgabewert von `_begin_run_basis` noch die Freigabe im Schreibthread.

| Datei | Bei der Erfassung | Ohne Spindelvorgabe | Mit Spindelvorgabe | Datensatz |
| --- | --- | --- | --- | --- |
| gleich | IDLE | AUTO | Vorwärts, AUTO | sent |
| geändert oder verschoben | IDLE | keine Ausgabe an Spindel oder AUTO | Vorwärts, AUS | unsent |
| gleich | READING | AUTO | Vorwärts, AUTO | fehlt |
| geändert oder verschoben | READING | AUTO | Vorwärts, AUTO | fehlt |

Beide Wege verhalten sich gleich. Von 24 Fällen sind 12 rot. Acht davon senden AUTO bei geändertem oder fehlendem Text. Vier weitere senden bei gleichem Text ohne Datensatz. Für die Probe soll ein neuer Start bei `READING` abgelehnt werden. Im Protokoll steht `1` für Vorwärts, `0` für AUS. Auszug der direkten Aufträge, gekürzt.

```text
edit  IDLE IDLE    new    ok=False  []          unsent
edit  IDLE READING IDLE   ok=True   ['auto']    None
move  IDLE IDLE    unread ok=False  [1, 0]      unsent
move  IDLE READING IDLE   ok=True   [1, 'auto'] None
```

Als `record851.py` speichern und mit `python3 -m pytest -qs -o addopts= record851.py` im Gateway-Testumfeld ausführen.

```python
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import test_rfl_spindle_gateway as m

CONTROLLER_RESTS = True
g, l = m.gateway, m.linuxcnc
guard, basis = g._start_guard, g._basis_admit
fingerprint, check = g.program_source, g._bulk.run_start_check

class Record(unittest.TestCase):
    def trial(self, seq, spindle, change, busy):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.st.position = (0.,)*9
        tmp = Path(self.enterContext(TemporaryDirectory())) / "r851.ngc"
        tmp.write_text("(original)\nM2\n")
        name = str(tmp)
        m.link_fixture.load_program(g._status_runtime.program, name)
        g._bulk.last_file, g._bulk.published_program = name, g._active_program_id()
        g._bulk.published_source = old = fingerprint(name)
        msg = t.start("rfl", file=name, source=old, program_id=g._bulk.published_program)
        if seq:
            msg["safe_z"] = True
        if spindle:
            msg.update(spindle_dir="forward", spindle_speed=1000)
        events = []
        def source(path):
            value = fingerprint(path)
            events.append("old" if value == old else "new" if value else "unread")
            return value
        self.enterContext(patch.multiple(g, _start_guard=guard, _basis_admit=basis, program_source=source))
        self.enterContext(patch.object(g._bulk, "run_start_check", check))
        msg.update(consent=dict(ask_id=t.send(msg)["ask"]["ask_id"], kind="unchecked"))
        g._run_basis = None
        events.clear()
        original_mode, original_poll = t.cmd.mode, t.st.poll
        n = 0
        def poll():
            nonlocal n
            original_poll()
            if "auto" in t.sent:
                return
            n += 1
            t.st.interp_state = l.INTERP_READING if busy and n == 2 else l.INTERP_IDLE
            events.append("READING" if busy and n == 2 else "IDLE")
        def switch(target):
            original_mode(target)
            if target == l.MODE_AUTO:
                if change == "edit":
                    tmp.write_text("(changed)\nM0\nM2\n")
                if change == "move":
                    tmp.rename(tmp.with_suffix(".moved"))
                events.append(change)
                t.st.poll = poll
        t.cmd.mode = switch
        async def go():
            r = await g.handle_command(msg, True, t.key)
            if g._rfl_task is not None:
                await g._rfl_task
                r = g._rfl_status
            await t.polls(.3)
            return r
        result = m.start._run(m.with_poller(t.ctl, go()))
        rb = g._run_basis or {}
        print("READ", seq, spindle, events[:12], result, t.sent, rb.get("state"), flush=True)
        self.assertIn(change, events)
        if busy:
            self.assertIn("READING", events)
        if change == "same" and not busy:
            self.assertEqual((result["ok"], t.sent), (True, ([m.FWD] if spindle else []) + ["auto"]))
        else:
            self.assertEqual((result["ok"], t.sent), (False, [m.FWD,m.OFF] if spindle else []))

for seq in (False, True):
    for spindle in (False, True):
        for change in ("same", "edit", "move"):
            for busy in (False, True):
                setattr(Record, f"test_{seq}_{spindle}_{change}_{busy}",
                        lambda self,s=seq,w=spindle,c=change,b=busy: self.trial(s,w,c,b))
```

## Dieselbe Abzweigung bei Cycle Start

`cycle851.py` variiert den vorhandenen Test `test_v10_verified_at_the_entry_v11_at_the_record_asks_at_the_record`. Er verwendet dessen simuliertes positives Prüfergebnis. Das Programm bleibt dasselbe. Die Seite hat Version 10 geprüft, dann veröffentlicht das Gateway Version 11. Bei `IDLE` kommt die Rückfrage `publication_changed`, ohne AUTO. Sieht nur die Erfassung `READING`, kommt `ok=True` mit `AUTO_RUN, 0` ohne Rückfrage und ohne Datensatz. Hier geht es um die Rückfrage zur Vorschau. Die vorgeschlagene Regel lässt den Text bei Cycle Start weiterhin ungebunden.

```python
from unittest.mock import patch
import test_start_ask_gateway as t

CONTROLLER_RESTS = True
g, l = t.gateway, t.linuxcnc

class Cycle(t.StartAskBase):
    def trial(self, busy):
        st = t.current().stat
        g._run_basis = None
        orig = g._begin_run_basis
        async def before_capture(*args, **kw):
            self.publish(11)
            st.interp_state = l.INTERP_READING if busy else l.INTERP_IDLE
            try:
                return await orig(*args, **kw)
            finally:
                st.interp_state = l.INTERP_IDLE
        with patch.object(g, "_begin_run_basis", before_capture):
            r = self.send(self.start(check={"calc":"ended","result":"full-clear","version":10}))
        print("CYCLE", busy, r, self.autos(), (g._run_basis or {}).get("state"))
        self.assertEqual(self.autos(), [])
        self.assertFalse(r["ok"])
        if not busy:
            self.assertEqual(r["ask"]["reason"], "publication_changed")
    def test_busy(self):
        self.trial(True)
    def test_idle(self):
        self.trial(False)
```

## Prüfumfang am Kopf

Die 29 Gegenproben aus R850 bestanden. Weitere 348 Backend-Tests und 855 Untertests bestanden mit der folgenden Auswahl.

```sh
python3 -m pytest -q -o addopts= test_rfl_guard.py test_rfl_spindle_gateway.py test_start_coord.py test_watchdog_compensation.py test_wcs_records_gateway.py test_no_stop_waits.py test_start_ask_gateway.py test_settings_reconcile.py
```

## Kontrolländerungen

1. Nur am AUTO-Aufruf in `_rfl_start_run` in einer Kopie `run_intent="start"` ergänzt. Die 24 Fälle von `record851.py` und die 29 aus [R850](maschinentag.r850.codex-probes.md) bestanden. Diese Änderung erfasst Cycle Start nicht.
2. In einer zweiten Kopie vom unveränderten Kopf nur den folgenden gemeinsamen Abbruch in `gateway.py` ergänzt. Der Fortsetzungsschritt in einer Pause hat keinen `start_ctx` und behält seinen bisherigen Datensatz.

```diff
@@ -8104,2 +8104,4 @@
                                            intent=run_intent)
+        if run_basis is None and start_ctx is not None:
+            raise _WriteRefused(_STEP_STATE_CHANGED)
         if run_basis is not None and start_ctx is not None:
```

Mit der zweiten Änderung bestanden 157 Tests und 140 Untertests. Weitere 20 Tests für Schritt, Fortsetzung und Startdatensatz bestanden ebenfalls. Wiederholung nach Übernahme der drei Prüfdateien aus R850 und der beiden oben genannten Dateien in die Kopie.

```sh
python3 -m pytest -q -o addopts= cycle851.py record851.py q850.py missing850.py extra850.py test_start_ask_gateway.py test_start_coord.py test_no_stop_waits.py
python3 -m pytest -q -o addopts= test_admission_fields.py::TestStepAndResume test_admission_fields.py::TestRunRecordIntent test_admission_fields.py::TestStepStartRecord
```
