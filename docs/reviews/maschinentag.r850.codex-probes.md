# R850 · Programmtext, Werkzeug und Programmeinheit beim Start ab Zeile

Stand `9ae8ba7792c3bc473491f9f93a8661392cb1608c`. Die Prüfungen laufen im eigenen Export unter `lcnc-gateway/` mit Fake-Bindung und einer temporären Datei. Geprüft sind die Ausgabe der Befehle an die Bindung und der Startdatensatz. Welche Bytes ein realer Interpreter lesen oder ausführen würde, wurde nicht untersucht.

## MT-I368 · Ergebnis

`Text` geht über `handle_command` mit derselben Bestätigung `unchecked` wie die Seite. Einmal entfällt der Rückzug, einmal ist er gewählt und Z bereits oben. Der zweite Auftrag läuft deshalb über die Hintergrundsequenz ohne zusätzliche Z-Fahrt. Die Testumgebung stellt u. a. die Veröffentlichung und die Werkzeugsetzer-Synchronisation nach. Sie verwendet den echten `program_source`, `run_start_check`, die Startfreigaben und die Spindelrücknahme. Die Programm-ID bleibt gleich. In jedem Änderungsfall muss der Test sehen, dass der neue Inhalt nach der Änderung tatsächlich gelesen wurde.

| Eingriff | Fälle | Kopf | Diagnosekopie |
| --- | ---: | --- | --- |
| `same`, unveränderte Datei | 2 | Vorwärts, AUTO | ebenso |
| `sync`, während der Vorbereitung, vor dem zusätzlichen Vergleich | 2 | Abbruch ohne Spindel und AUTO | ebenso |
| `before`, vor der Lesung in `_start_before_spindle` | 2 | Vorwärts, AUTO | weder Vorwärts noch AUTO |
| `spin`, direkt nach dem Spindelstart | 2 | Vorwärts, AUTO | Vorwärts, AUS, Datensatz `unsent` |
| `mode`, beim Wechsel zu AUTO ohne Spindelvorgabe | 2 | AUTO | kein AUTO, Datensatz `unsent` |

In den sechs roten Fällen meldete `run_start_check` jeweils `the program text is not the published one`. Der Startdatensatz am Kopf trug `state=sent` und diese Begründung. Bei `before` sahen bereits die Prüfung vor dem Spindelstart und anschließend der Startdatensatz den Unterschied. Exemplarischer Ausschnitt aus `spin` im Direktweg, auf die entscheidenden Werte gekürzt, mit 1 für Vorwärts und 0 für AUS.

```text
Kopf       old old old old edit new   auto=written   [1, 'auto']   sent
Kontrolle  old old old old edit new   ok=False       [1, 0]        unsent
```

Die Variante `missing850.py` verschiebt stattdessen die Datei im temporären Ordner, so dass der gleiche Pfad nicht mehr gelesen werden kann. Sie ergab am Kopf bei den gleichen sechs Eingriffen AUTO, in der Kontrollkopie **10 von 10 grün**.

## MT-I366 und MT-I367 · Nachprüfung

- **98 von 99 grün** in der ursprünglichen Auswahl. Das sind 74 Fälle R844 bis R848, die 15 aus R849 und die Wiederholung ihrer zehn Handler-Fälle mit der originalen Vorschauprüfung. Einziger Unterschied war `named_mm`. Dort wechselt die Einheit schon **vor** der eigenen G21-Zeile. Es ging nur der Rückzug hinaus. Mit `self.trial("named_mm", "G21", 1, "refuse")` sind die 15 Fälle R849 grün.
- **8 von 8 grün** in `Combined` mit einem tatsächlich anderen G55, eigenem Nullpunkt und 90° Drehung. Eigene Wechsel nach G20 und G21 sowie die modalen Umrechnungen treffen die vorgegebenen Punkte. Ein fremder Wechsel vor der Zeile bricht vorher ab. Eine Änderung vor AUTO führt zum eigenen AUS.
- **347 Tests und 837 Untertests grün** mit `test_rfl_guard.py`, `test_rfl_spindle_gateway.py`, `test_start_coord.py`, `test_watchdog_compensation.py`, `test_wcs_records_gateway.py`, `test_no_stop_waits.py`, `test_start_ask_gateway.py` und `test_settings_reconcile.py`.
- Der zusätzliche Lauf `extra850.py` nimmt `spindle` in die überwachten Ausgaben der Stoppprüfung auf und ist am Kopf grün. In der Kontrollkopie bestanden diese Ergänzung, die ursprüngliche Direktweg-Stoppprüfung und `test_start_ask_gateway.py` zusammen mit 33 Tests und 19 Untertests. `git diff --check 882558bf..9ae8ba77` war sauber.

## Wiederholung

Als `q850.py` speichern. `python3 -m pytest -qs -o addopts= q850.py` ergibt am Kopf **6 rot und 12 grün**, in der Diagnosekopie **18 grün**.

```python
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import test_rfl_spindle_gateway as m

CONTROLLER_RESTS = True
g = m.gateway
guard, basis = g._start_guard, g._basis_admit
fingerprint, check = g.program_source, g._bulk.run_start_check

class Text(unittest.TestCase):
    def trial(self, seq, when):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.st.position = (0.,)*9
        tmp = Path(self.enterContext(TemporaryDirectory())) / "r850.ngc"
        tmp.write_text("(original)\nM2\n")
        name = str(tmp)
        m.link_fixture.load_program(g._status_runtime.program, name)
        g._bulk.last_file, g._bulk.published_program = name, g._active_program_id()
        g._bulk.published_source = old = fingerprint(name)
        msg = t.start("rfl", file=name, source=old, program_id=g._bulk.published_program)
        if seq:
            msg["safe_z"] = True
        if when != "mode":
            msg.update(spindle_dir="forward", spindle_speed=1000)
        history = []
        def edit():
            tmp.write_text("(changed)\nM0\nM2\n")
            history.append("edit")
        def source(path):
            value = fingerprint(path)
            history.append("old" if value == old else "new" if value else "unread")
            return value
        def verdict(*a, **kw):
            result = check(*a, **kw)
            if "edit" in history:
                history.append(result[1])
            return result
        self.enterContext(patch.multiple(g, _start_guard=guard, _basis_admit=basis, program_source=source))
        self.enterContext(patch.object(g._bulk, "run_start_check", verdict))
        ask = t.send(msg)["ask"]
        msg.update(consent=dict(ask_id=ask["ask_id"], kind="unchecked"))
        history.clear()
        if when == "sync":
            t.sync_effect = lambda: (edit(), (None, None))[1]
        if when == "before":
            orig = g._start_before_spindle
            async def at_read(*a):
                edit()
                return await orig(*a)
            self.enterContext(patch.object(g, "_start_before_spindle", at_read))
        if when == "spin":
            t.at_spindle = edit
        if when == "mode":
            mode = t.cmd.mode
            def switch(target):
                mode(target)
                if target == m.linuxcnc.MODE_AUTO:
                    edit()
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
        print("TEXT", seq, when, history, result, t.sent, rb.get("state"), rb.get("why"), flush=True)
        if when == "same":
            self.assertEqual((result["ok"], t.sent), (True, [m.FWD, "auto"]))
        else:
            self.assertIn("new", history[history.index("edit")+1:])
            self.assertEqual((result["ok"], t.sent), (False, [m.FWD,m.OFF] if when == "spin" else []))

for seq in (False, True):
    for when in ("same", "sync", "before", "spin", "mode"):
        setattr(Text, f"test_{when}_{seq}", lambda self, s=seq, w=when: self.trial(s,w))

class Combined(unittest.TestCase):
    def trial(self, name, first, word, mu, change=None):
        t = m.TestTheMachineAtEachStep()
        self.addCleanup(t.doCleanups)
        setup = t.setUp
        def begin():
            setup()
            t.enterContext(patch.object(g, "_declared_linear_unit", lambda: mu))
        t.setUp = begin
        entry = dict(x=1., y=2., wcs="G55", units=word)
        t.prepare = lambda way: lambda: g._rfl_sequence(2,0,True,"forward",1000,entry)
        line = ((word+" ") if word else "")+"G55 G90 G0 X1.0000 Y2.0000"
        target = {"G20":1, "G21":2}.get(word,first)
        scale = {1:25.4, 2:1., 3:10.}[target] / (25.4 if mu == "in" else 1.)
        pos = (100.-2*scale, 1.+scale) + (0.,)*7
        arrival = dict(program_units=target, g5x_index=2, rotation_xy=90.,
                       g5x_offset=(100.,1.)+(0.,)*7, position=pos)
        write = line if change=="early" else "auto"
        stat = {} if not change else dict(program_units=3-(first if change=="early" else target))
        r = t.moved_before(write, first=dict(program_units=first), at_entry=arrival, stat=stat)
        print("UNITS", name, r, t.sent, flush=True)
        expected = ["G53 G0 Z0"]
        if change != "early":
            expected.extend([line, m.FWD, m.OFF if change else "auto"])
        self.assertEqual((r["ok"], t.sent), (not change, expected))

for name, params in {
    "named_mm_foreign":(2, "G21", "mm", "early"),
    "named_mm_own":(1, "G21", "mm"),
    "named_in_own":(2, "G20", "mm"),
    "modal_in":(1, None, "mm"),
    "modal_mm":(2, None, "in"),
    "modal_cm":(3, None, "in"),
    "after_in":(2, "G20", "mm", "late"),
    "after_mm":(1, "G21", "in", "late"),
}.items():
    setattr(Combined,"test_"+name,lambda self, n=name, p=params: self.trial(n,*p))
```

Diese Befehle erzeugen und starten die zweite Dateiprobe und den erweiterten Stopptest im Export.

```sh
python3 - <<'PY'
from pathlib import Path
p = Path('q850.py').read_text().split('class Combined')[0]
p = p.replace('tmp.write_text("(changed)\\nM0\\nM2\\n")','tmp.rename(tmp.with_suffix(".moved"))')
p = p.replace('self.assertIn("new",', 'self.assertIn("unread",')
Path("missing850.py").write_text(p)
PY
cat > extra850.py <<'PY'
import unittest
from unittest.mock import patch
import test_no_stop_waits as stops

CONTROLLER_RESTS = True

class Extra(unittest.TestCase):
    def test_spindle(self):
        with patch.object(stops, "STARTS", stops.STARTS | {"spindle"}):
            stops.TestAStopAtEveryDoor().test_a_run_from_line_the_direct_way()
PY
python3 -m pytest -qs -o addopts= missing850.py extra850.py
```

## Diagnostische Änderung

Nur an `gateway.py` einer separaten Kopie angewandt. Die bereits gelesenen Inhalte werden an zwei Stellen mit dem bestätigten Text verglichen. Der Versuch führt keine weitere Dateilesung ein. Er dient dem Nachweis der Ursache und behandelt nur die geprüften Zeitpunkte mit vorhandenem Startdatensatz.

```diff
@@ -7450,0 +7451 @@
+    rfl_source: Optional[str] = None
@@ -7466,0 +7468 @@
+                     rfl_source=job.get("source") if action == "rfl" and job else None,
@@ -7712,0 +7715,2 @@
+    if sctx.rfl_source is not None and files[0] != sctx.rfl_source:
+        raise _WriteRefused("Program changed before spindle")
@@ -7724,0 +7729,4 @@
+    if sctx.rfl_source is not None and rb.get("source") != sctx.rfl_source:
+        rb["state"] = "unsent"
+        rb["refused"] = "source"
+        raise _WriteRefused("Program changed at AUTO")
```
