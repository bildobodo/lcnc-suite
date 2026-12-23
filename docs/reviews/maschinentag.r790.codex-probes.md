# R790 · Einstellungen 5b · Gegenproben am 24. Dezember 2026

Stand `b17bca3a19144c5093dff2d509651726200b987c`. Alle Proben liefen
offline. Für den Verbindungswechsel geben zwei getrennte Testbindungen
die Reihenfolge vor.

## MT-I278 · Verspäteter Status

[Probe C aus R789](maschinentag.r789.codex-probes.md) läuft direkt am
Kopf. Für die Gegenkontrolle ersetze ich nur im Testprozess
`_probe_turn_decide` durch die Funktion aus `ae8ef322`. Dazu in Probe C
nach der Definition von `main` den bisherigen Vergleich ab `import inspect`
durch den folgenden Block ersetzen.

```python
asyncio.run(main())
import subprocess
old=subprocess.check_output(["git","show","ae8ef322:lcnc-gateway/gateway.py"],text=True)
code=old[old.index("def _probe_turn_decide("):old.index("def _trace_ended_actions(")]
print("previous decision (control)")
with patch.object(g,"_probe_turn_decide"):
    exec(code,vars(g))
    asyncio.run(main())
```

```text
before retained True notices 1
same retained True notices 1
late retained True notices 1
previous decision (control)
before retained True notices 1
same retained True notices 1
late retained False notices 0
```

Die folgende Funktionsprobe setzt den Beginn auch direkt auf den
Zeitstempel der Schreibung und die beiden benachbarten darstellbaren
Zeitwerte. Der Fall mit abweichendem Link und späterem Beginn prüft
die Verwerfungsregel synthetisch. Zum Schluss veröffentlicht die
Probe einen tatsächlich neueren Link.

```sh
cd lcnc-gateway
export HOME="$(mktemp -d)"
timeout 18s /home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -B - <<'PY'
import asyncio,json,time
from pathlib import Path
import test_cal_gateway as tc, conftest, link_fixture
from calc_lifetime import ActionLedger
g=tc.gateway
lc=tc.linuxcnc
conftest.pytest_runtest_setup(None)
g._nml_connectable=lambda:False
g._message_source=link_fixture.source()
link_fixture.RESTS=True
jobs=json.loads(Path("../scripts/test_fixtures/probe_panel_jobs.json").read_text())

import threading
from unittest.mock import patch
from contextlib import ExitStack, suppress

from math import nextafter,inf
c=tc.TestAStoppedAngleProbe()
c.setUp()
try:
    old=g.link()
    new=link_fixture.publish(c.stat,c.cmd,link_fixture.source(c.err))
    checks=0
    for label in ("writing","earlier","equal","later"):
        for source in (old,new):
            g._err_notices.clear()
            c.stat.rotation_xy=17.
            g._probe_turn_begins(new,False)
            p=g._probe_turn
            if label!="writing":g._probe_turn_written(new)
            c.stat.rotation_xy=0.
            start=p.sent_t or time.monotonic()
            if label=="earlier":start=nextafter(start,-inf)
            if label=="later":start=nextafter(start,inf)
            g._probe_turn_tick(source,start)
            assert (g._probe_turn is p)==(label!="later")
            assert len(g._err_notices)==int(label=="later" and source is new)
            checks+=1
    g._err_notices.clear()
    c.stat.rotation_xy=17.
    g._probe_turn_begins(new,False)
    g._probe_turn_written(new)
    later=link_fixture.publish(lc.stat(),tc._Cmd(),link_fixture.source())
    g._probe_turn_tick(later,time.monotonic())
    assert g._probe_turn is None and not g._err_notices
    print("time guards",checks,"newer link clears silently")
finally:c.doCleanups()
PY
```

```text
time guards 8 newer link clears silently
```

## MT-I279 · Beide Meldungsanfänge

Die vier Negativfälle aus [Probe D](maschinentag.r789.codex-probes.md)
ergeben jetzt alle das erwartete FAIL. Die zusätzliche Prüfung bildet
für beide Ausgänge alle Folgen von null bis drei Meldungen aus fünf
Texten. Bei Werkzeugablehnung kommt die geforderte Ablehnung hinzu.

```sh
cd scripts && /home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -B - <<'PY'
from itertools import product
from test_support import native_cases as nc
a=nc.PROBE_TURNED
b=a.replace("Probe stopped","After the probe")
t="Specified probe tool 98 not in spindle, aborting"
n=0
for stopped in (True,False):
    r=0.0 if stopped else 3.0
    gz=0.0 if stopped else 1.0
    read={5221:3.,5222:-4.,5223:2.,5230:r,5210:gz}
    want={"X":3.,"Y":-4.,"Z":2.,"R":r}
    for size in range(4):
        for words in product((a,b,"Probe stopped: x","After the probe: x","unrelated"),repeat=size):
            said=list(words)+([] if stopped else [t])
            expected=([x for x in words if x!="unrelated"]==([a] if stopped else []))
            status=nc.eval_angle_stopped("case",read,want,gz,said,stopped)["status"]
            assert status==("PASS" if expected else "FAIL"),(stopped,said,status)
            n+=1
print("checked",n)
PY
```

Alle 312 Urteile stimmen. Außerdem wiederholt wurden die zehn Abläufe
aus R787, die sechs Paare mit und ohne Zwischenpoll aus R788 und beide
Reihenfolgen der Ausgabe aus R789. Die Ergebnisse sind gegenüber
[R789 A und B](maschinentag.r789.codex-probes.md) unverändert.
