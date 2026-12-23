# R787 · Einstellungen 5b · Gegenproben am 23. Dezember 2026

Stand `d5dc307f889b76380719bedb86c172f213de5db8`, Basis `0db91e7f`.
Alle eigenen Proben liefen offline. Die unten eingespielten Statusfolgen
prüfen die Reaktion des Gateways. Aus ihnen folgt keine Häufigkeit an
einer realen Steuerung.

## Abbruch nach dem Löschen der Rotation

Der Test ruft `gateway.handle_command` mit dem vollständigen
`angle_measure` aus der Panel-Fixture auf. Die beiden Parameterblöcke
bekommen die Seriennummern 1 und 2, der CALL die 3, ein etwaiger
Stopp die 4. Die Testbindung bestätigt die Parameter über `wait_complete`.
Ein Durchlauf des Statuslesers zwischen Parameterblöcken und CALL ist
davon unabhängig. Nur `error-seen` fügt diesen Durchlauf ein.

Ich setze die Rotation während `INTERP_READING` von 17° auf 0°.
Die Kontrolle `clean` benutzt `angle` mit beiden Schaltern und einem
regulären Ende. Bei `-early` stellt der Befehlsfaden nach dem Fortschreiben
des Echos einen Statusdurchlauf vor die Fortsetzung des wartenden Handlers.
Die Reihenfolge der drei Funktionen in `poll` entspricht
`lcnc-gateway/gateway.py:2441–2443`. Bei `error-timeout` springt nur die
Uhr des ActionLedger am Schluss um 301 s vor. Gezählt werden Einträge
in `_err_notices` vor der Auslieferung an die Seite.

### Nachstellen im Kandidaten mit der lokalen Testumgebung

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

async def case(how):
    c=tc.TestTheOneWriterOf3032()
    c.setUp()
    try:
        job=jobs["angle" if how=="clean" else "angle_measure"]["job"]
        c.macros.append(job["routine"])
        c.var.write_text("".join(f"{k}\t0.0\n" for k in range(3014,3117)))
        g._actions=ActionLedger()
        g._probe_turn=None
        g._err_notices.clear()
        g._shared_status=tc.td._payload()
        st=c.stat
        st.rotation_xy=17.0
        st.task_state=lc.STATE_ON
        loop=asyncio.get_running_loop()
        def poll(state=lc.RCS_DONE,interp=lc.INTERP_IDLE):
            stamp=time.monotonic()
            st.state,st.interp_state=state,interp
            g._release_after_poll(stamp,g.link())
            g._note_poll(stamp,g.link())
            g._probe_turn_tick(stamp,g.link())
        original=g._probe_turn_begins
        def begin(conn):
            if how=="error-seen":poll()
            original(conn)
        g._probe_turn_begins=begin
        c.addCleanup(setattr,g,"_probe_turn_begins",original)
        a=g._actions.hold("probe_run")
        token=g._current_action.set(a)
        r=await g.handle_command(job,True,c.key)
        g._current_action.reset(token)
        assert r["ok"] and g._probe_turn is not None,r
        g._release_action(a,"ok")
        st.rotation_xy=0.0
        poll(lc.RCS_EXEC,lc.INTERP_READING)
        def receive(*args):
            c.cmd._sent("state" if args else "abort",*args)
            if args:
                st.task_state=args[0]
                st.enabled=False
            if how.endswith("-early"):loop.call_soon_threadsafe(poll)
        c.cmd.abort=c.cmd.state=receive
        if not how.startswith("error") and how!="clean":
            r=await g.handle_command({"cmd":how.split("-")[0]},True,c.key)
            assert r["ok"],r
        state=lc.RCS_ERROR if "error" in how else lc.RCS_DONE
        poll(state)
        await asyncio.sleep(.03)
        for _ in range(4):poll(state)
        if how=="error-timeout":
            from unittest.mock import patch
            with patch.object(g._actions,"_clock",lambda:time.monotonic()+301):
                poll(state)
                poll(state)
        print(how,[(o.serial,o.outcome) for o in a.observers if o.serial],a.outcome,len(g._err_notices))
    finally:c.doCleanups()

async def main():
    for h in ("clean","abort","abort-early","estop","estop-early","machine_off","machine_off-error","error","error-seen","error-timeout"):
        await case(h)
asyncio.run(main())
PY
```

### Ergebnis

Je Fall folgen die Paare aus Seriennummer und Beobachterergebnis,
das Ergebnis der gesamten Aktion und die Meldungszahl. `None` heißt
noch offen. Start- und GC-Ausgaben sind ausgeblendet.

```text
clean [(1, 'done'), (2, 'done'), (3, 'done')] done 0
abort [(1, 'aborted'), (2, 'aborted'), (3, 'aborted')] aborted 1
abort-early [(1, 'done'), (2, 'done'), (3, 'done')] done 0
estop [(1, 'aborted'), (2, 'aborted'), (3, 'aborted')] aborted 1
estop-early [(1, 'done'), (2, 'done'), (3, 'done')] done 0
machine_off [(1, 'done'), (2, 'done'), (3, 'done')] done 0
machine_off-error [(1, None), (2, None), (3, None)] None 0
error [(1, None), (2, None), (3, 'error')] None 0
error-seen [(1, 'done'), (2, 'done'), (3, 'error')] error 1
error-timeout [(1, 'unknown'), (2, 'unknown'), (3, 'error')] unknown 1
```

- `machine_off` endet bei späterem DONE still. Auch ein stehendes
  ERROR zur 4 bringt die Meldung nicht.
- Bei Abort und E-Stop ändert allein die Reihenfolge zwischen Poll und
  Handler die Meldungszahl von eins auf null.
- Bei ERROR zur 3 ist der Fehler des CALL bereits bewiesen. Mit Status
  vor dem CALL kommt die Meldung zeitnah, ohne ihn erst beim simulierten
  Ablauf des Zeitlimits, sofern kein anderes Ereignis dazwischenkommt.

Zum Bezug der Statuswerte siehe die [Python-Schnittstelle von LinuxCNC](https://linuxcnc.org/docs/2.9/html/config/python-interface.html)
und den lokal gegengeprüften Stand 2.9.4.
[STATE_OFF](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L314-L327)
ruft [emcTaskAbort](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L225-L249)
auf. Das setzt den Interpreter auf IDLE und verwirft die ausstehende Arbeit.
[emctaskmain.cc](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3538-L3561)
kann beim Echo des späteren Befehls mit leeren Warteschlangen DONE melden.

## Nachprüfung der Fälle aus R786

Die [Proben A, C, D und E aus R786](maschinentag.r786.codex-probes.md)
liefen am neuen Stand mit folgenden Anpassungen und Ergebnissen.

- A ergänzt `entryFell`, `alsoEnded`, `movedBy`, `registerShown`, `localShown`
  und `onShown` sowie einen leeren `onBeforeUnmount` für den Skriptausschnitt.
  Alle drei X-Konflikte enden mit Hinweis auf X=120 und leerer Sendeliste.
  Ändert sich nur Y, geht X=120 auf Basis X=100 hinaus.
- C vergleicht direkt `fa63aecd` mit dem neuen Kopf. Bei falschem Werkzeug
  bleiben jetzt 8/8 bei 17°, vorher endeten 8/8 auf 0°.
- D ergibt mit vorgegebenen Messwerten dieselben 48 regulären Ergebnisse
  für G54 und G59.3 wie in R786.
- E importiert zusätzlich `changesJob`. Mit einem ausgeschalteten Schalter
  und `#3031=1` steht dort „the next probe writes it“, mit unbekanntem
  Wert „machine value unknown“. Bei beiden Schaltern an zählen die acht
  drehenden Zellen. Ein Entwurf für `scanX0` in Outside oder `edgeWidth`
  in Surface ändert die Zeile nicht.

Der zusätzliche Vergleich ergibt **42** geänderte Dateien einschließlich
vier Kalibrierroutinen und des Scans. Der Prüfblock selbst und alle
übrigen Anweisungen stimmen nach Herausziehen des Blocks überein.

```sh
python3 - <<'PY'
from subprocess import check_output as run
import re
def git(*args): return run(['git',*args],text=True)
paths=git('diff','--name-only','fa63aecd..d5dc307f','--','subroutines').splitlines()
def parts(rev, path):
    lines=[s.strip() for s in git('show',rev+':'+path).splitlines() if s.strip() and not re.search('probe tool safety check',s,re.I) and not s.strip().startswith('; ====')]
    a=next(i for i,s in enumerate(lines) if '#5400 NE #<probe_tool_number>' in s)
    b=lines.index(lines[a].split()[0]+' endif',a)+1
    if rev=='d5dc307f':
        assert not any(re.match(r'(G92\.1|M50 P0|M64 P0)',s) for s in lines[:a]),path
    return lines[a:b],lines[:a]+lines[b:]
for p in paths:
    assert parts('fa63aecd',p)==parts('d5dc307f',p),p
print(len(paths))
PY
```

## Testauswahl

Die Auswahl aus R786 mit `confirmedSaves.test.ts`,
`test_calc_lifetime_gateway.py` und `the_stopped_angle_probes_judge` als
Ergänzungen bestand vollständig. Das sind 176 Vitest-Fälle in 15 Dateien,
165 Gateway-Tests mit 70 Subtests und drei Skripttests. Kein eigener
Browser-, nativer Sim-, Maschinen- oder Gate-Lauf.
