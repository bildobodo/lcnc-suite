# R756 · Prüfbelege zu 3b-2 B · 22. Dezember 2026

`cb09a48c82055f39a9ff20d8815790e2d03dd50d` →
`49dd6f0f53d802d8b992fb13f9d6d0a78a22e2ee`. Nur
`lcnc-gateway/gateway.py` hat sich geändert. `git diff --check`
ist auch gegen die Basis `b65c79e0` sauber. Die lokale Referenz
`origin/development` stand bei der Prüfung auf diesem Vorfahren.

## Eigene Prüfungen

Im Worktree `/home/cnc/lcnc-suite-3b2` mit dem Python-Interpreter des
Backend-Berichts. Der erste Pyright-Lauf in der Sandbox konnte unter
anderem `msgspec` und `starlette` nicht auflösen. Der Interpreter konnte
beide importieren. Die Wiederholung mit demselben Interpreter außerhalb
der Sandbox und dem Skript des Gates ergab **0 Fehler, 0 Warnungen**.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m ruff check --no-cache lcnc-gateway/gateway.py
"$PY" scripts/run_pyright.py
```

Ruff war sauber. Im temporären Git-Auszug von `49dd6f0f` mit Fake-Bindung
bestanden **112 Tests und 257 Untertests**. Der Lauf fand wegen der
Einschränkungen für asynchrone Tests außerhalb der Sandbox statt.

```sh
cd lcnc-gateway
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_admission_fields.py::TestAdmittedHalCall \
  test_admission_fields.py::TestClassAtTheFirstWrite \
  test_command_dispatch.py::TestHandlerExecution::test_a_held_window_reads_one_image \
  test_command_dispatch.py::TestGoToZeroAndJogStopDispatch \
  test_coord_gateway.py::TestTouchoff \
  test_coord_gateway.py::TestF1OwnParamWrites \
  test_coord_gateway.py::TestR518NamedRows \
  test_stop_order.py::TestEveryStopHasItsThread
```

## Vergleich der Rückgabe von `get_nc_files_dir`

Die Probe extrahiert die Funktion aus beiden Commits. Sie prüft relativen
PROGRAM_PREFIX, Cache-Treffer, Ersatzpfad und erneutes Lesen. Vor dem
letzten `return` setzt sie gezielt das Verzeichnis auf `None`, wie bei
der Invalidierung in `_clear_session_caches` (`gateway.py:1101`). Das
isoliert die Wirkung dieser Zuweisung. Die Probe misst keine Häufigkeit
im Betrieb. Der frühe Rückweg bei einem Cache-Treffer ist unverändert.

```text
cb09a48c cache, fallback, reread OK; invalidated return: None
49dd6f0f cache, fallback, reread OK; invalidated return: resolved
```

```python
import ast
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

with tempfile.TemporaryDirectory() as base, patch.dict(os.environ, HOME=base):
    for rev in ("cb09a48c", "49dd6f0f"):
        source = subprocess.check_output(
            ["git", "show", rev + ":lcnc-gateway/gateway.py"], text=True)
        d = next(n for n in ast.parse(source).body
                 if isinstance(n, ast.FunctionDef) and n.name == "get_nc_files_dir")
        last = d.body[-1]
        assert isinstance(last, ast.Return)
        path = Path(base, "programs")
        path.mkdir(exist_ok=True)
        expected = str(path.resolve())
        reads = []
        def find(section, key):
            reads.append((section,key))
            return "programs"
        env = dict(os=os, _nc_files_dir=None, _nc_files_ini=None,
                   _ini_open=lambda p: SimpleNamespace(find=find))
        exec(compile(ast.Module(body=[d], type_ignores=[]), rev, "exec"), env)
        resolve = env["get_nc_files_dir"]
        os.environ["LCNC_INI_FILE"] = str(path.parent / "abc.ini")
        assert resolve() == resolve() == expected
        assert reads == [("DISPLAY","PROGRAM_PREFIX")]
        del os.environ["LCNC_INI_FILE"]
        assert resolve() == str(Path(base,"linuxcnc","nc_files"))
        os.environ["LCNC_INI_FILE"] = str(path.parent / "abc.ini")
        def clear(frame, event, arg):
            if (event == "line" and frame.f_code is resolve.__code__
                    and frame.f_lineno == last.lineno):
                env["_nc_files_dir"] = None
            return clear
        sys.settrace(clear)
        try:
            result = resolve()
        finally:
            sys.settrace(None)
        assert result == (None if rev == "cb09a48c" else expected)
        assert env["_nc_files_dir"] is None
        assert resolve() == expected and len(reads) == 3
        print(rev, "cache, fallback, reread OK; invalidated return:",
              "resolved" if result == expected else result)
```

## Geprüfte vorhandene Berichte

- `~/gate-tmp/mg-3b2b.json` an `cb09a48c` ist rot. Im Backend brach
  Pyright mit den sechs Fehlern aus
  `mg-3b2b.logs/backend/pyright.log` ab. Für die Abdeckung fehlte
  `backend.junit.xml`. Die übrigen Schritte bestanden.
- `~/gate-tmp/bk-b756b/report.json` nennt `49dd6f0f` und 16 bestandene
  Teile. `backend.log` meldet 4.375 bestandene Tests, 6.857 bestandene
  Untertests und 48 Warnungen. `inventory.log` meldet 139 bestandene Tests.
  Das ist der gesonderte Backend-Lauf.
- Alle fünf Berichte unter `~/claude-work/live-tier/b755-*/report.json`
  nennen `cb09a48c` und `3axis_xyz`. Jeweils `restore.outcome=complete`,
  `isolation=[]`, keine Abstürze.

| Verzeichnis | PASS-Zeilen | Unvollständige Zusatzmessungen |
|---|---:|---:|
| `b755-main-20261222T020913` | 85 | 4 |
| `b755-abort-20261222T022702` | 11 | 0 |
| `b755-right-20261222T023045` | 7 | 0 |
| `b755-jog-lease-20261222T023439` | 9 | 0 |
| `b755-sl-20261222T023607` | 15 | 0 |

Bei `jog-x-`, `jog-y+`, `jog-z+` und `jog-z-` reichen die Statusbilder
für die Bremswegmessung nicht aus. Alle vier sind `informational`.
Sämtliche sechs `.servo`-Zeilen bestanden. Das Gesamturteil PASS passt
zur Auswertung in `scripts/native_run.py:386–401`.

Der TWP-Teillauf
`~/lcnc-suite-twpm/runlogs/test-suite/20261222T013736Z-live-twp/report.json`
nennt ebenfalls `cb09a48c`. `twp_buttons_check` und `twp_capture_check`
bestanden. Die Berichte behalten ihre ursprüngliche Commit-Zuordnung.
Ich habe weder das Merge-Gate noch einen nativen Lauf gestartet.
