# R852 · MT-I369 · Prüfung des Startdatensatzes

Geprüfter Kopf `aa05002dceddaf8c53ba2cba5b47cdea28f1d516`, Vergleich `727c08cf`. Die Prüfungen liefen im temporären Export unter `lcnc-gateway/` mit der Fake-Bindung.

## Wiederholung

Für die erste Auswahl die Dateien aus [R850](maschinentag.r850.codex-probes.md) und [R851](maschinentag.r851.codex-probes.md) übernehmen. Am Kopf bestanden 181 Tests und 170 Untertests.

```sh
python3 -m pytest -qs -o addopts= cycle851.py record851.py q850.py missing850.py extra850.py \
  test_start_ask_gateway.py \
  test_start_coord.py \
  test_no_stop_waits.py \
  test_admission_fields.py::TestStepAndResume \
  test_admission_fields.py::TestRunRecordIntent \
  test_admission_fields.py::TestStepStartRecord \
  test_rfl_spindle_gateway.py::TestTheMachineAtEachStep::test_an_interpreter_busy_at_the_record_starts_nothing \
  test_rfl_spindle_gateway.py::TestTheMachineAtEachStep::test_another_text_of_the_program_never_starts \
  test_rfl_spindle_gateway.py::TestTheMachineAtEachStep::test_a_new_preview_of_the_same_text_is_no_other_program
```

Von den 24 Fällen in `record851.py` trafen zwölf auf `READING`. Alle zwölf wurden abgelehnt. Bei den sechs mit Spindel folgte auf Vorwärts das eigene AUS. Bei den sechs ohne Spindel blieb die Liste der Spindel- und AUTO-Befehle leer. Die übrigen zwölf Fälle hatten bei der Erfassung `IDLE`. Alle vier mit gleichem Text starteten, acht mit geändertem oder nicht mehr lesbarem Text endeten mit `unsent`.

In einem zweiten Export nur `gateway.py` durch den Stand von `727c08cf` ersetzt. Die beiden neuen Tests mit dem Namen `test_an_interpreter_busy_at_the_record_starts_nothing` wurden in allen acht Unterfällen rot. Beim Start ab Zeile kam viermal AUTO. Bei Cycle Start fehlte in vier Antworten das erwartete Fehlerfeld. Die separate Wiederholung von `cycle851.py` zeigte den Befehl bei neuer Vorschau direkt.

| Cycle Start nach Vorschauwechsel 10 → 11 | 727c08cf | aa05002d |
| --- | --- | --- |
| Erfassung bei READING | `ok=True`, `AUTO_RUN, 0`, kein Datensatz | `Machine state changed — press again`, kein AUTO |
| Erfassung bei IDLE | Rückfrage `publication_changed`, kein AUTO | Rückfrage `publication_changed`, kein AUTO |

## Bereits vorhandener Datensatz und Diagnose

Als `saved852.py` speichern. Die Probe übernimmt die Testumgebung der Starttests, setzt einen früheren Startdatensatz und lässt nur die Erfassung des neuen Laufes einen anderen Zustand sehen. `unknown` steht für einen nicht gelesenen Interpreterzustand (`None`). Im Anschluss wird wieder `IDLE` gemeldet. Der Test prüft sowohl die Identität als auch den Inhalt des vorigen Datensatzes und zählt die Diagnose beim Aufruf von `emit`. Ob sie auf einer realen Maschine protokolliert wird, bleibt den nativen Läufen vorbehalten.

`python3 -m pytest -q -o addopts= saved852.py -k test_saved` ergab neun bestandene Fälle. Die Auswahl lässt die 23 geerbten Tests der Basisklasse aus.

```python
from unittest.mock import patch
import test_rfl_spindle_gateway as m
import test_start_ask_gateway as a

CONTROLLER_RESTS = True
g, l = m.gateway, m.linuxcnc

def record(t, st, state):
    saved = {"state": "sent", "start_line": 17, "run_id": 9852}
    g._run_basis = saved
    before = saved.copy()
    observed = []
    begin, emit = g._begin_run_basis, g._trace.emit
    async def once(*args, **kw):
        st.interp_state = state
        try:
            return await begin(*args, **kw)
        finally:
            st.interp_state = l.INTERP_IDLE
    def see(tag, *args, **kw):
        if tag == "run_basis.no_record":
            observed.append((kw["action"], kw["level"]))
        return emit(tag, *args, **kw)
    t.enterContext(patch.object(g, "_begin_run_basis", once))
    t.enterContext(patch.object(g._trace, "emit", see))
    def check(action):
        t.assertIs(g._run_basis, saved)
        t.assertEqual(before, saved)
        t.assertEqual(observed, [(action,"warn")])
    return check

class Line(m.TestTheMachineAtEachStep):
    def trial(self, way, state):
        self.st.position = (0.,)*9
        begin = self.prepare(way)
        check = record(self, self.st, state)
        with patch.object(self, "prepare", lambda w: begin):
            r = self.go(way, after=.3)
        self.assertFalse(r["ok"],r)
        self.assertIn(g._STEP_STATE_CHANGED, r["error"])
        self.assertEqual(self.sent,[m.FWD,m.OFF])
        check("rfl")

class Cycle(a.StartAskBase):
    def trial(self, state):
        check = record(self, a.current().stat, state)
        r = self.send(self.start(check={"calc":"ended","result":"full-clear","version":10}))
        self.assertEqual((r["ok"],r["error"],self.autos()), (False,g._STEP_STATE_CHANGED,[]))
        check("start")

for n in ("WAITING","PAUSED","unknown"):
    state = getattr(l,"INTERP_"+n,None)
    setattr(Cycle,"test_saved_"+n,lambda self,s=state:self.trial(s))
    for way in ("direct","retract"):
        setattr(Line,"test_saved_"+n+"_"+way,lambda self,s=state,w=way:self.trial(w,s))
```
