# R788 · 5b · Gegenproben am 23. Dezember 2026

Kandidat `a906aacc870d827f09dc12d8b89296e3bb436537`. Offline im
Kandidatenbaum, keine Verbindung zu einer Maschine oder LAN-Sim. Die
Gateway-Proben geben den Status vor. Sie zeigen, welche Reihenfolgen
der Code unterscheidet. Sie messen keine Häufigkeit.

## A · Wiederholung von R787

In der [Probe aus R787](maschinentag.r787.codex-probes.md) bekommt
`begin` das Argument `measures` und reicht es an `original` durch,
`_probe_turn_tick` bekommt allein `g.link()`. Zu Beginn ist
`st.g5x_offset=(5.,6.,7.)`. Nur bei `clean` wechselt es vor dem
Leerlaufpoll auf `(5.5,6.5,7.)`. Die letzte Spalte zählt die Meldungen.

```text
clean [(1, 'done'), (2, 'done'), (3, 'done')] done 0
abort [(1, 'aborted'), (2, 'aborted'), (3, 'aborted')] aborted 1
abort-early [(1, 'done'), (2, 'done'), (3, 'done')] done 1
estop [(1, 'aborted'), (2, 'aborted'), (3, 'aborted')] aborted 1
estop-early [(1, 'done'), (2, 'done'), (3, 'done')] done 1
machine_off [(1, 'done'), (2, 'done'), (3, 'done')] done 1
machine_off-error [(1, None), (2, None), (3, None)] None 1
error [(1, None), (2, None), (3, 'error')] None 1
error-seen [(1, 'done'), (2, 'done'), (3, 'error')] error 1
error-timeout [(1, 'unknown'), (2, 'unknown'), (3, 'error')] unknown 1
```

## B · Folgebefehl vor dem nächsten Status und Wartezeit vor dem nächsten CALL

`switch` schickt G55, `change` ändert über G10 die gerade aktive Zeile
G54. Beide gehen als eigener MDI-Befehl durch `handle_command`. Der
Zustand der Testbindung entspricht vor dem Folgebefehl bereits dem
Endstand des ersten Laufs. Nur die Varianten `-poll` lassen auch den
Statusleser diesen Endstand auswerten, bevor der Folgebefehl ihn ändert.
`both` ist der Auftrag mit beiden Schaltern an. Bei `both-clean` wird
allein der erfolgreiche Nullwinkel mit unveränderten X/Y eingespielt.

Für die letzten zwei Fälle geht nach einem Abort ein zweiter kompletter
Auftrag hinaus. Die Ereignisse legen den ersten Leerlaufpoll des alten
Auftrags in den Beginn des neuen CALL. Der Ersatz für die Logausgabe
beobachtet, ob das Schloss gehalten ist und ob die Testbindung den
CALL innerhalb von 150 ms sieht. Diese Frist ist eine Testvorgabe.
`deferred` ändert gegenüber `head` nur, wann der Statusleser seine
Trace-Ausgabe schreibt. Beide benutzen die unveränderte Produktsperre.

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
        job=jobs["angle" if how.startswith("both") else "angle_measure"]["job"]
        c.macros.append(job["routine"])
        c.var.write_text("".join(f"{k}\t0.0\n" for k in range(3014,3117)))
        g._actions=ActionLedger()
        g._probe_turn=None
        g._err_notices.clear()
        g._shared_status=tc.td._payload()
        st=c.stat
        st.rotation_xy=17.0
        st.g5x_offset=(5.,6.,7.)
        st.g5x_index=1
        st.task_state=lc.STATE_ON
        loop=asyncio.get_running_loop()
        def poll(state=lc.RCS_DONE,interp=lc.INTERP_IDLE):
            stamp=time.monotonic()
            st.state,st.interp_state=state,interp
            g._release_after_poll(stamp,g.link())
            g._note_poll(stamp,g.link())
            if how=="deferred":
                with g._trace.hold_output():g._probe_turn_tick(g.link())
            else:g._probe_turn_tick(g.link())
        a=g._actions.hold("probe_run")
        token=g._current_action.set(a)
        r=await g.handle_command(job,True,c.key)
        g._current_action.reset(token)
        assert r["ok"] and g._probe_turn is not None,r
        g._release_action(a,"ok")
        st.rotation_xy=0.0
        poll(lc.RCS_EXEC,lc.INTERP_READING)
        if how not in ("head","deferred"):
            stop="abort" in how
            if stop:
                r=await g.handle_command({"cmd":"abort"},True,c.key)
                assert r["ok"],r
            else:
                st.rotation_xy=0. if how.startswith("both") else 17.
            st.interp_state,st.state=lc.INTERP_IDLE,lc.RCS_DONE
            if how.endswith("-poll"):poll()
            if "switch" in how:
                r=await g.handle_command({"cmd":"mdi","text":"G55"},True,c.key)
                assert r["ok"],r
                st.g5x_index=2
                st.g5x_offset=(1.,2.,3.)
                st.rotation_xy=(8. if stop and not how.startswith("both") else 0.)
            if "change" in how:
                line="G10 L2 P1 X12" if stop else "G10 L2 P1 R0"
                r=await g.handle_command({"cmd":"mdi","text":line},True,c.key)
                assert r["ok"],r
                if stop:st.g5x_offset=(12.,6.,7.)
                else:st.rotation_xy=0.
            poll()
            poll()
            print(how,c.cmd.serial,st.g5x_index,st.rotation_xy,len(g._err_notices))
            return
        import threading
        from unittest.mock import patch
        r=await g.handle_command({"cmd":"abort"},True,c.key)
        assert r["ok"],r
        st.interp_state,st.state=lc.INTERP_IDLE,lc.RCS_DONE
        orig=g._probe_turn_begins
        inside,writing,sent=(threading.Event() for _ in range(3))
        events=[]
        def write_line(line,tag):
            if tag!="probe.stopped_turned":return
            inside.set()
            assert writing.wait(2)
            events.append(("log,lock,sent",g._probe_turn_lock.locked(),sent.wait(.15)))
        def begin(conn,measures):
            loop.call_soon_threadsafe(poll)
            assert inside.wait(2)
            writing.set()
            orig(conn,measures)
        def on_mdi(line):
            if line.startswith("O<"):
                events.append("CALL")
                sent.set()
        c.cmd.on_mdi=on_mdi
        with patch.object(g,"_probe_turn_begins",begin),patch.object(g._trace,"_write_line",write_line), \
             patch.object(g._trace,"_initialized",True),patch.object(g._trace,"_logger",object()):
            r=await g.handle_command(job,True,c.key)
        print(how,r["ok"],events)
    finally:c.doCleanups()
async def main():
    for what in ("abort-switch","clean-switch","both-abort-switch","both-abort-change","clean-change","both-clean"):
        for seq in ("","-poll"):await case(what+seq)
    await case("head")
    await case("deferred")
asyncio.run(main())
PY
```

Erste zwölf Zeilen mit Fall, letzter Seriennummer, aktivem System
(1 = G54, 2 = G55), Rotation und Meldungszahl. Danach folgen die
Antwort auf den zweiten Auftrag und die Ereignisse. Die beiden
Wahrheitswerte bei `log,lock,sent` stehen für Sperre gehalten und
CALL während der ausstehenden Ausgabe angekommen.

```text
abort-switch 5 2 8.0 0
abort-switch-poll 5 2 8.0 1
clean-switch 4 2 0.0 1
clean-switch-poll 4 2 0.0 0
both-abort-switch 5 2 0.0 0
both-abort-switch-poll 5 2 0.0 1
both-abort-change 5 1 0.0 0
both-abort-change-poll 5 1 0.0 1
clean-change 4 1 0.0 1
clean-change-poll 4 1 0.0 0
both-clean 3 1 0.0 1
both-clean-poll 3 1 0.0 1
head True [('log,lock,sent', True, False), 'CALL']
deferred True ['CALL', ('log,lock,sent', False, True)]
```

## C · Regulärer Nullwinkel ohne X/Y-Änderung

[Probe D aus R786](maschinentag.r786.codex-probes.md) im eigenständigen
`rs274` mit beiden Schaltern an (`mode=0, rotate=1`). Für G54 und G59.3
jeweils `step=0`, alle Messunterprogramme liefern 0 statt 33. Start mit
`G53 G0 X-300 Y-180` über den bereits eingetragenen X/Y. Alle 16 Aufrufe
enden regulär. Vorgegeben sind die Messwerte, geprüft werden die
gelieferten Winkelroutinen samt ihren tatsächlichen G10-Zeilen.

```text
G54 0 1 {(-300.0, -180.0, 0.0): 8}
G59.3 0 1 {(-300.0, -180.0, 0.0): 8}
```

## Testauswahl

- 271 Gateway-Tests und 109 Subtests bestanden. Auswahl wie in R787,
  ergänzt um `test_cal_gateway.py`.
- Vier Skripttests aus `scripts/test_native_stage.py` bestanden
  (`-k 'the_procedure_cases or the_g54_judge or the_stopped_angle_probes_judge or the_p5_variant'`).
- `git diff --check 0db91e7f..a906aacc` ohne Befund.
