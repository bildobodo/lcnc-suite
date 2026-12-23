# R789 · Einstellungen 5b · Gegenproben am 24. Dezember 2026

Kandidat `ae8ef322eceb8fdfc1046df94be7edc72f07c9b9`. Alle Proben
liefen offline. Die Testbindung liefert den Status. Die Reihenfolge der
Ereignisse wird vorgegeben, ihre Häufigkeit im Betrieb ist unbekannt.

## A · Abbrüche und Folgebefehle

Wiederholung der [Proben A und B aus R788](maschinentag.r788.codex-probes.md)
mit `g5x_index=1` beim Start und `_probe_turn_tick(g.link(),stamp)`.
Bei B steht rechts die Liste der Meldungsanfänge. Jede Zeile mit
`-poll` hat denselben Ausgang wie die entsprechende Zeile ohne
Zwischenpoll. Die getrennte Sperrenprobe folgt unter B.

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
abort-switch 5 2 8.0 ['Probe stopped']
abort-switch-poll 5 2 8.0 ['Probe stopped']
clean-switch 4 2 0.0 []
clean-switch-poll 4 2 0.0 []
both-abort-switch 5 2 0.0 ['After the probe']
both-abort-switch-poll 5 2 0.0 ['After the probe']
both-abort-change 5 1 0.0 ['After the probe']
both-abort-change-poll 5 1 0.0 ['After the probe']
clean-change 4 1 0.0 []
clean-change-poll 4 1 0.0 []
both-clean 3 1 0.0 ['After the probe']
both-clean-poll 3 1 0.0 ['After the probe']
```

## B · Ausgabe und Sperre

Nach dem ersten Auftrag und dem Abort ist die Steuerung im Leerlauf.
Der nächste Befehl ist G55, weil jetzt schon dessen Zulassung den
vorigen Auftrag auswertet. In `poll-first` übernimmt der Statusleser
die Meldung und wartet in der simulierten Logausgabe auf den Aufruf
der Bindung. In `writer-first` entscheidet der Schreibfaden und hält
die Ausgabe bis nach der Schreibung zurück. In beiden Fällen ist die
Sperre bei der Ausgabe frei, G55 ist angekommen und es gibt eine Meldung.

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
            g._probe_turn_tick(g.link(),stamp)
        a=g._actions.hold("probe_run")
        token=g._current_action.set(a)
        r=await g.handle_command(job,True,c.key)
        g._current_action.reset(token)
        assert r["ok"] and g._probe_turn is not None,r
        g._release_action(a,"ok")
        st.rotation_xy=0.0
        poll(lc.RCS_EXEC,lc.INTERP_READING)
        import threading
        from unittest.mock import patch
        r=await g.handle_command({"cmd":"abort"},True,c.key)
        assert r["ok"],r
        st.interp_state,st.state=lc.INTERP_IDLE,lc.RCS_DONE
        orig=g._probe_turn_tick
        inside,writing,sent=(threading.Event() for _ in range(3))
        events=[]
        def write_line(line,tag):
            if tag!="probe.stopped_turned":return
            if how=="poll-first":
                inside.set()
                assert writing.wait(2)
            events.append(("log,lock,sent",g._probe_turn_lock.locked(),sent.wait(.35)))
        def tick(conn,began=None):
            if how=="poll-first" and began is None and not writing.is_set():
                loop.call_soon_threadsafe(poll)
                assert inside.wait(2)
                writing.set()
            orig(conn,began)
        def on_mdi(line):
            if line=="G55":
                events.append("G55")
                sent.set()
        c.cmd.on_mdi=on_mdi
        with patch.object(g,"_probe_turn_tick",tick),patch.object(g._trace,"_write_line",write_line), \
             patch.object(g._trace,"_initialized",True),patch.object(g._trace,"_logger",object()):
            r=await g.handle_command({"cmd":"mdi","text":"G55"},True,c.key)
        print(how,r["ok"],events,len(g._err_notices))
    finally:c.doCleanups()
asyncio.run(case("poll-first"))
asyncio.run(case("writer-first"))
PY
```

```text
poll-first True ['G55', ('log,lock,sent', False, True)] 1
writer-first True ['G55', ('log,lock,sent', False, True)] 1
```

## C · Ausstehender Status einer früheren Verbindung

Die Probe verwendet `_status_poller` bis einschließlich des Aufrufs von
`_probe_turn_tick`. Die Testfunktion für `_poll_and_serialize` hält die
Rückgabe nach dem Lesen zurück. Der unmittelbar folgende Spindelschritt
beendet die Probekoroutine. Die zwei Verbindungen werden über
`_publish_link` mit getrennten Status- und Befehlskanälen veröffentlicht.
Die Probe gibt den Wechsel direkt vor und simuliert keine Wiederverbindung
über das Netz. Der vollständige Winkelauftrag und Abort laufen beide auf
der neuen Verbindung über `handle_command`.

- `before` lässt den alten Durchlauf vor dem neuen CALL zurückkehren.
- `same` lässt einen vor dem CALL begonnenen Durchlauf derselben neuen
  Verbindung erst nach dem CALL zurückkehren.
- `late` lässt den alten Durchlauf nach dem neuen CALL zurückkehren.

`retained` zeigt unmittelbar danach, ob der Eintrag noch da ist.
`notices` zählt die Meldungen nach dem Abort bei R0 und zwei
Leerlaufbildern. Die zweite Runde vertauscht nur im Testprozess die
beiden Abfragen nach Zeit und Verbindung in `_probe_turn_decide`.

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

async def case(how):
    c=tc.TestAStoppedAngleProbe()
    c.setUp()
    loop=asyncio.get_running_loop()
    waiting,release=asyncio.Event(),threading.Event()
    def read():
        g.link().stat.poll()
        loop.call_soon_threadsafe(waiting.set)
        assert release.wait(4)
        return None,{}
    def end_cycle():
        raise asyncio.CancelledError()
    def publish():
        return link_fixture.publish(c.stat,c.cmd,link_fixture.source(c.err))
    try:
        g._actions=ActionLedger()
        g._shared_status=tc.td._payload()
        c.stat.task_state=lc.STATE_ON
        job=jobs["angle_measure"]["job"]
        c.macros.append(job["routine"])
        old=link_fixture.publish(lc.stat(),tc._Cmd(),link_fixture.source())
        if how=="same":publish()
        with ExitStack() as s:
            s.enter_context(patch.object(g,"check_lcnc_instance",lambda:False))
            s.enter_context(patch.object(g,"_poll_and_serialize",read))
            s.enter_context(patch.object(g,"_rfl_spindle_tick",end_cycle))
            worker=asyncio.create_task(g._status_poller())
            await asyncio.wait_for(waiting.wait(),2)
            if how!="same":publish()
            new=g.link()
            assert old.seq<new.seq and old.status.raw is not new.status.raw
            async def completed():
                release.set()
                with suppress(asyncio.CancelledError):
                    await worker
            if how=="before":await completed()
            r=await g.handle_command(job,True,c.key)
            assert r["ok"] and g._probe_turn.link==new.seq,r
            if how!="before":await completed()
            retained=g._probe_turn is not None
        c.poll(rotation_xy=0.,interp_state=lc.INTERP_READING,state=lc.RCS_EXEC)
        r=await g.handle_command({"cmd":"abort"},True,c.key)
        assert r["ok"],r
        c.poll(**c.IDLE)
        c.poll(**c.IDLE)
        print(how,"retained",retained,"notices",len(g._err_notices))
    finally:
        release.set()
        c.doCleanups()
async def main():
    for how in ("before","same","late"):await case(how)
import inspect
decide=g._probe_turn_decide
code=inspect.getsource(decide)
i,j,k=map(code.index,["    if seen.seq != p.link:","    if p.sent_t is None","    now, xy ="])
print("head")
asyncio.run(main())
print("time first")
exec(code[:i]+code[j:k]+code[i:j]+code[k:],vars(g))
asyncio.run(main())
PY
```

```text
head
before retained True notices 1
same retained True notices 1
late retained False notices 0
time first
before retained True notices 1
same retained True notices 1
late retained True notices 1
```

## D · Zählt die native Auswertung beide Meldungstexte?

Die erste Ergebnisspalte gehört zum Abbruch mit einer zusätzlichen
Meldung, die zweite zur Werkzeugablehnung mit einer unerwarteten
Meldung. Alle vier Kombinationen müssten fehlschlagen. Die zusätzlichen
Meldungen werden der Auswertung direkt übergeben. Die Probe hat keine
doppelte Meldung im laufenden Gateway beobachtet.

```sh
cd scripts && /home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -B - <<'PY'
from test_support import native_cases as nc
want={"X":3.0,"Y":-4.0,"Z":2.0,"R":0.0}
read={5221:3.0,5222:-4.0,5223:2.0,5230:0.0,5210:0.0}
extra=nc.PROBE_TURNED.replace("Probe stopped","After the probe")
for t in [nc.PROBE_TURNED,extra]:
    print(t.split(":")[0],
          nc.eval_angle_stopped("abort",read,want,0.0,[nc.PROBE_TURNED,t],True)["status"],
          nc.eval_angle_stopped("tool",{**read,5230:3.0,5210:1.0},{**want,"R":3.0},1.0,
                                ["Specified probe tool 98 not in spindle, aborting",t],False)["status"])
PY
```

```text
Probe stopped FAIL FAIL
After the probe PASS PASS
```

## Testauswahl

Die Auswahl aus R788 bestand mit 275 Gateway-Tests, 114 Subtests und
vier Skripttests. `git diff --check 0db91e7f..ae8ef322` war sauber.
