# R753 · 3b-2 B nach R752 · Gegenproben vom 22. Dezember 2026

Geprüft wurde `32fb862c..5e6f365dccb5f85f02f9063aec7f51166758d46e`.
Die Eltern sind `17d843f3` und `b65c79e0`. Gegen den ersten Elternstand
ändern sich nur `test_stop_order.py` und zwei Dokumente. Der Vergleich
für Q753-2 verwendet den zweiten Elternstand als Kontrolle.

Alle Versuche liefen in temporären Git-Auszügen. Befehle gingen nur
an die Fake-Bindung. Die Messgrenze ist der Aufruf der Python-Methode.
Die Gateway-Tests liefen außerhalb der Sandbox, weil darin bereits
`asyncio.to_thread(lambda: 1)` im Timeout blieb. Kein Zugriff auf eine
Maschine oder LAN-Sim, keine nativen Läufe, kein Playwright oder Gate.

## MT-I217 · Inventar der INI-Lesungen

In je einem frischen Stand von `gateway.py` genau eine Zeile ergänzen.
Aus der Wurzel des Auszugs jeweils
`python3 -B -m pytest -p no:cacheprovider -q scripts/inventory/test_inventory.py --tb=short`
ausführen. Die Referenzdatei `atoms.py.json` bleibt unverändert.

| Änderung | Ergebnis |
|---|---|
| Ohne Änderung | 45 grün |
| In `_ini_open` vor `return kept.opened()` die Zeile `kept.opened().find("EXTRA", "KEPT")` ergänzen | **45 grün**, obwohl eine neue Abfrage vorliegt |
| Stattdessen in `_WriteIni._ask` vor `key = (how, *args)` die Zeile `self._ini.find("EXTRA", "KEPT")` ergänzen | 44 grün, `test_gateway_atoms_are_the_committed_file` rot |

Die kleinere Probe prüft die Adapterausgabe direkt. Sie kompiliert die
Varianten, ohne den Gateway zu starten. Die Spalten zeigen Variante, neue
EXTRA-Atome, Anzahl der ungelösten Stellen und Gleichheit der gesamten
Adapterantwort mit der Referenz. Die erste und letzte Zeile sind Kontrollen.

```text
opener ['ini:EXTRA/OPEN'] 0 unchanged False
method [] 0 unchanged True
factory [] 0 unchanged True
getattr [] 0 unchanged True
self [] 0 unchanged True
tuple [] 0 unchanged True
direct [] 1 unchanged False
```

```python
"""Run from the archive root. All variants live in memory only."""
from pathlib import Path
import sys
sys.path.insert(0, 'scripts/inventory')
from py_atoms import ini_adapter

source = Path('lcnc-gateway/gateway.py').read_text()
inis = {p.name:p.read_text() for p in Path('examples/sim_config').glob('*.ini')}
def inspect_variant(text):
    return ini_adapter({'gateway.py':text}, inis)

def before(needle, insert):
    assert source.count(needle) == 1
    return source.replace(needle, insert+'\n'+needle)

end = "    return kept.opened()"
ask = '        key = (how, *args)'
variants = {
    "opener": before('        # Machine linear unit for increment conversion', '        ini.find("EXTRA", "OPEN")'),
    "method": before(end, '    kept.opened().find("EXTRA", "KEPT")'),
    "factory": before(end, '    _WriteIni(path).opened().find("EXTRA", "NEW")'),
    "getattr": before(ask, '        getattr(self._ini, how)("EXTRA", "DYNAMIC")'),
    "self": before('        return self._ask("find", args)',
                   '        self._ask("find", ("EXTRA", "ASK"))'),
    "tuple": source + '\nfactory, option = (_WriteIni, None)\nfactory("x").opened().find("EXTRA", "TUPLE")\n',
    "direct": before(ask, '        self._ini.find("EXTRA", "DIRECT")'),
}
base = inspect_variant(source)
assert not base["unresolved"]
for case, text in variants.items():
    compile(text, 'gateway.py', 'exec')
    a = inspect_variant(text)
    new = [v['id'] for v in a['atoms'] if v['id'].startswith('ini:EXTRA/')]
    print(case, new, len(a['unresolved']), 'unchanged', a==base, flush=True)
```

## MT-I215 und MT-I216 · Wiederholung und zusätzliche Fälle

Aus `lcnc-gateway` mit der Testumgebung des Projekts und
`python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q`
ausgeführt. Die folgenden Dateien liefen in einem Prozess mit
**1.259 bestandenen Tests und 1.836 bestandenen Untertests**.

```text
test_admission_fields.py
test_cal_gateway.py
test_command_dispatch.py
test_feature_switches.py
test_jog_admission.py
test_link_ownership.py
test_start_coord.py
test_tool_guard_gateway.py
test_toolsetter_sync.py
test_tool_load_gateway.py
test_write_right.py
test_stop_order.py
test_trace_rotation.py
test_sl_gateway.py
test_jog_lease_gateway.py
test_payload_contract.py
test_button_gates_e.py
test_command_policy.py
```

Die Proben aus [R751](maschinentag.r751.codex-probes.md) und
[R752](maschinentag.r752.codex-probes.md) liefen unverändert am Merge
mit **45/45** grün. Dafür die vier Dateien im Auszug verwenden und die
obigen pytest-Optionen um diese Auswahl ergänzen.

```text
test_codex752_fix.py test_codex752_replay.py test_codex751_limits.py test_codex752_bounds.py -k "test_r751_ or test_r752_"
```

Die elf Änderungen aus `MUTANTS_NEW` in
`~/claude-work/admission/g_mutants.py` habe ich einzeln auf Kopien
angewandt. Die ersten zehn fallen in
`test_stop_order.py::TestEveryStopHasItsThread::test_a_speed_bound_the_ini_does_not_answer_with_a_usable_number`
auf, die elfte in
`test_command_policy.py::TestPayloadSchema::test_contradictory_bounds_refuse_and_never_clamp`.

### Weitere Befehle und Kontrolle zu Q753-2

Im Auszug als `lcnc-gateway/test_codex753.py` mit
`-k test_r753_ -s` ausgeführt. Am Merge sind die drei Fälle für Jog,
Spindel und Overrides grün. Der Sollvergleich für `maxvel` wird an
**beiden** geprüften Köpfen rot.
Auf `b65c79e0` wurde nur `-k test_r753_max` ausgewählt.

| Kopf | TRAJ / DISPLAY | Anfrage | Antwort des Gateways | Aufruf der Fake-Bindung |
|---|---|---|---|---|
| `b65c79e0` und `5e6f365d` | 7 / 5 | 3 | `ok=True, velocity=3.0` | `maxvel(3.0)` |
| `b65c79e0` und `5e6f365d` | 7 / 5 | 50 | `ok=True, velocity=50.0` | `maxvel(50.0)`, erwartet 7 |

```python
import asyncio
from unittest.mock import patch
import test_stop_order as t
g, l = t.gateway, t.linuxcnc


class Check(t._Right):
    def command(self, values, msg):
        raw = t.link_fixture.raw_status(t.current().stat)
        class Ini:
            def __init__(self, path):
                pass
            def find(self, section, key):
                return values.get((section,key))
            def findall(self, *args):
                return []
        with patch.object(raw, "ini_filename", "/x/machine.ini", create=True), \
                patch.multiple(g, _machine_limits=None, _ini_config=None), patch.object(l, "ini", Ini):
            self.cmd.calls.clear()
            g._cmd_lock = None
            result = asyncio.run(g.handle_command(msg, True, self.ck))
            print(msg, values, result, self.cmd.calls, flush=True)
            return result

    def test_r753_max(self):
        values = {("TRAJ","MAX_LINEAR_VELOCITY"):"7", ("DISPLAY","MAX_LINEAR_VELOCITY"):"5"}
        for v in (3.0, 50.0):
            r = self.command(values, {"cmd":"set_max_velocity", "velocity":v})
            self.assertTrue(r["ok"])
            self.assertEqual(self.cmd.args_of("maxvel"), (min(v, 7.0),))

    def test_r753_overrides(self):
        for kind, op in (("feed","feedrate"), ("spindle","spindleoverride")):
            for key, expected in (("bad",2.0), ("0",2.0), ("NaN",2.0), ("1.25",1.25)):
                r = self.command({("DISPLAY","MAX_" + kind.upper() + "_OVERRIDE"):key},
                                 {"cmd":"set_" + kind + "_override","scale":3.0})
                self.assertTrue(r["ok"])
                self.assertEqual(self.cmd.args_of(op), (expected,))

    def test_r753_reverse(self):
        for val in (None, "7", "-7", "0", "7 # rpm", "bad", "inf"):
            r = self.command({("SPINDLE_0", "MAX_FORWARD_VELOCITY"): val},
                             {"cmd":"spindle_reverse", "speed":50.0})
            expected = {None:50.0, "7":7.0}.get(val)
            self.assertEqual(r["ok"], expected is not None)
            self.assertEqual(self.cmd.args_of("spindle"),
                             None if expected is None else (l.SPINDLE_REVERSE, expected))

    def test_r753_both_limits(self):
        for val, expected in (("420",7.0), ("7",7.0), ("0",None), ("100 # mm/s",None)):
            r = self.command({("DISPLAY","MAX_LINEAR_VELOCITY"):val, ("TRAJ","MAX_LINEAR_VELOCITY"):"7"},
                             {"cmd":"jog_cont_multi","axes":[{"axis":0,"vel":50.0},{"axis":1,"vel":-50.0}]})
            self.assertEqual(r["ok"], expected is not None)
            self.assertEqual([args[3] for n,args,_ in self.cmd.calls if n=="jog"],
                             [] if expected is None else [expected,-expected])
```

### Was der installierte INI-Parser sieht

Mit `/usr/bin/python3 -B` und einer temporären Datei. Die erste Spalte
ist die Vorgabe (None lässt die Zeile ganz weg), danach folgen
`find` und `findall`.

```text
None None []
'' None []
'  ' None []
'100 # mm/s' '100 # mm/s' ['100 # mm/s']
'100 ; mm/s' '100 ; mm/s' ['100 ; mm/s']
'-7' '-7' ['-7']
'0' '0' ['0']
'7' '7' ['7']
```

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import linuxcnc
with TemporaryDirectory() as d:
    for v in (None, "", "  ", "100 # mm/s", "100 ; mm/s", "-7", "0", "7"):
        path = Path(d) / "sample.ini"
        key = "MAX_LINEAR_VELOCITY"
        path.write_text("[TRAJ]\n" + ("" if v is None else f"{key} = {v}\n"))
        ini = linuxcnc.ini(str(path))
        print(repr(v), repr(ini.find("TRAJ", key)), ini.findall("TRAJ", key))
```
