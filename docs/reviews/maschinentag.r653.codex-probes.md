# R653 · Gegenproben zum Statusversand an `f4023dea`

[Ergebnisse](maschinentag.r653.codex-evidence.json) · [Review](maschinentag.review.md). Basis `bb6259ae`. Die Befehle laufen von der Wurzel des Review-Worktrees aus. Das Archiv enthält nur den geprüften Stand. Die Tests verwenden die lokale Python-Umgebung des Gateways.

```sh
probe_dir=$(mktemp -d)
git archive f4023dea -- lcnc-gateway scripts test-fixtures examples | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r653.codex-probes.md | sed '1d;$d' > "$probe_dir/lcnc-gateway/r653.py"
py="$PWD/lcnc-gateway/.venv/bin/python3"
(cd "$probe_dir/lcnc-gateway" && HOME="$probe_dir" "$py" -B r653.py)
diff -u docs/reviews/maschinentag.r653.codex-evidence.json "$probe_dir/actual.json"
```

Separat im selben Archiv liefen `"$py" -B -m pytest -p no:cacheprovider -q test_quiet_send.py test_trip_basis.py test_tool_refresh.py test_vis_epoch.py` aus `lcnc-gateway` mit temporärem HOME. Alle 75 Tests bestanden. Das vorliegende Round-Gate `rg-qf16-2.json` bezeichnet `f4023deaad92b0400b8c1bdf3fd11ace45e57abc`. Kein eigener Gate- oder Maschinenlauf.

## Aufbau und Grenzen

- `width_*`, `queue_*` und `nan_velocity_reason` verwenden den echten Poll- und Serialisierungspfad mit Fake-STAT. Für die Vektorbreite sind in der lokalen LinuxCNC-2.9.4-Quelle `src/emc/usr_intf/axis/extensions/emcmodule.cc` die Zeilen 486–502 und 758–759 maßgeblich. Beide Positionsgetter liefern `EMCMOT_MAX_JOINTS` Stellen. Der installierte Header `/usr/include/linuxcnc/emcmotcfg.h:25` definiert 16. Die Quelle nennt die MDI-Warteschlange in Zeile 353. SHA-256 der beiden Dateien in dieser Reihenfolge sind `ca6b677f75ec2cd999bec81e422220d2a2430c24d1d96e290b56c91cc5b3a413` und `26ce8b18ae3b53e001215bc92330f65301de8832cc8764b239672c0a30e9e6f3`.
- `loop_*` führt den unveränderten Funktionskörper von `status_loop` mit eingesetzten Umgebungswerten aus. Die Zeit schreitet je Veröffentlichung um 34 ms fort. Die Publikationen hier sind absichtlich schon P1-ruhig und der globale Nachlauf ist vorbei. Der Sendeersatz kodiert und dekodiert den Frame. `loop_both` verwendet einen kompakten Vektor, damit der Nachlauffehler unabhängig von der Breite ist. In `loop_envelope` ändert sich das schon kodierte Objekt während des ersten Sendens.
- Bei Werkzeug 7 steigt die Metadatenversion in Takt 6. `ok` liefert 70, `error` wirft einmal, `empty` entfernt den Eintrag. `cached` verwendet den echten toleranten `ToolLibraryStore` mit temporärer Datei. Im Lesetakt ist sie unlesbar, ab Takt 7 wieder gültig. `recovered` ist eine unabhängige Lesung nach Schleifenende. `reads` zählt nur die Leseaufrufe der Schleife.
- Für 610 Takte je Variante setzt die Probe in Takt 1 die Nebenmeldungen und künstlich die vorausgegangene Werkzeuganforderung. So wird die Rücknahme auch auf einem ausgelassenen Status erreichbar. Heartbeat 11 kommt vor diesem Skip, 12 während der nächsten Sendung. Die Prüfung zählt Aufrufe der Timeout-Prüfung. Sie misst keine Netzlaufzeit.
- `hal_delay` verschiebt die Ausführung des Auftrags im Executor um synthetische 2,5 s. Das zeigt den Bezugspunkt für den Nachlauf. Es sagt nichts über die beobachtete Wartezeit auf dem Host aus. Alle HAL-Aufrufe sind ersetzt.

```python
import asyncio, ast, json, msgspec
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import fake_linuxcnc
lc=fake_linuxcnc.install()
import gateway as g, ws_fanout as wf, status_runtime as sr, link_fixture
from tool_store import ToolLibraryStore
from test_ws_command_worker import _Harness
mm=wf.length_tolerance("mm")
out={}
def decide(last,cur,masks):
    delta=wf.diff_status_data(last,cur)
    result=wf.quiet_decision(p1_quiet=True,hold_over=True,duty=None,event=False,booking=False,
        have_base=True,env_key=lambda:None,
        data_key=lambda:wf.data_change(last,cur,delta.keys(),masks,mm),
        client_hold=False,due=False)
    return dict(delta=list(delta),reason=result[0],hold=result[1])

with _Harness():
    stat=link_fixture.current().stat
    for k,v in dict(task_mode=lc.MODE_MDI,interp_state=lc.INTERP_IDLE,paused=False,current_vel=0.,
                    inpos=True,axis_mask=7,joints=3,queued_mdi_commands=0,feedrate=1.,
                    joint=tuple(dict(jointType=1,homing=False,min_position_limit=-10.,
                                     max_position_limit=10.) for _ in range(16))).items():
        setattr(stat,k,v)
    rt=g._status_runtime
    rt._reader_get={"tool_change":False,"z_eoffset":0.0}.get
    rt._get_reader_fresh=lambda:True
    def poll(n,x,feed=1.):
        stat.joint_actual_position=(x,)+(0.,)*(n-1)
        stat.feedrate=feed
        return g._poll_and_serialize()
    def masks(d):
        return g._quiet_masks(d,rt.joint_linear,rt.axis_linear)
    for n in (3,16):
        _,last=poll(n,0.)
        _,cur=poll(n,0.0003)
        mask=masks(cur)
        out[f"width_{n}"]=dict(mask=mask["joint_pos"],**decide(last,cur,mask))
        if n==16:
            for title,x,feed in [("position",.0006,1.),("override",0.,.9),("both",.0006,.9)]:
                _,d=poll(n,x,feed)
                out[title]=decide(last,d,masks(d))
            out["both_reordered"]=decide(last,dict(reversed(list(d.items()))),masks(d))
    for queued in (0,1,None):
        stat.queued_mdi_commands=queued
        st,d=poll(16,0.)
        out[f"queue_{queued}"]=dict(quiet_reason=sr.quiet_reason(st,False,0.,mm)[0],
                 on_wire="queued_mdi_commands" in d)
    stat.queued_mdi_commands=0
    stat.current_vel=float("nan")
    st,_=poll(16,0.)
    out["nan_velocity_reason"]=sr.quiet_reason(st,False,0.,mm)[0]

    stat.ini_filename="probe.ini"
    with patch.object(lc,"ini",lambda path:NS(find=lambda *_:"unrecognised")):
        normalized=g.get_machine_units()
        out["unknown_units"]=dict(declared=g._declared_linear_unit(stat.ini_filename),
           normalized=normalized,fallback=g._units_fallback_active,
           tol=0. if g._units_fallback_active else wf.length_tolerance(normalized))
assert wf.length_tolerance("in")==.0005/25.4

# Execute the original nested status_loop with deterministic inputs. The
# closure variables are globals here. No socket, real clock, HAL or product files.
fn=next(n for n in ast.walk(ast.parse(Path("gateway.py").read_text()))
        if isinstance(n,ast.AsyncFunctionDef) and n.name=="status_loop")
code=compile(ast.Module([fn],[]),"gateway.py","exec")
def noop(*a,**kw): pass
async def direct(f,*args): return f(*args)
async def run(mode,wire="msgpack",delta=True):
    state=dict(vars(g))
    client=wf.ClientState("local",None,conn_key="x",viewer_init_sent=True)
    bulk=NS(preview_refresh_status=noop,preview_failed_status=noop,preview_invalid_status=noop,
            preview_revalidated_status=noop,table_stale=None,tool_basis_status=noop,
            preview_origin_status=noop,grid_version=0,surface_version=0,preview_version=0,
            surface_bytes=b"x",grid_bytes=b"x")
    trace,frames,aux,reads,stalls,hal=[],[],[],[],[],[]
    def event(tag,**kw):
        if tag=="status.loop_exception": raise AssertionError(kw)
        trace.append(tag)
    def clock(): return i*.034
    def stalled(last,now):
        stalls.append(i)
        return g._hb_stalled(last,now)
    errors = []
    if mode=="cached":
        path=Path("../r653-library.json")
        path.write_text('{"/ini":{"7":{"oal":60}}}')
        store=ToolLibraryStore(path,lambda:"/ini",lambda tag,*a: errors.append(tag))
    def library():
        reads.append(i)
        if mode=="cached": return store.load()
        if mode=="error" and i==6: raise OSError("temporary")
        if mode=="empty" and i>=6: return {}
        return {"7":{"oal":60 if i<6 else 70}}
    i=-1
    stats=dict(gen=0,done=0,encode_sum=0,send_sum=0,send_max=0,
               bytes_sum=0,bytes_max=0,tool_meta_count=0,skipped=0)
    coord={"state":"A"}
    async def source(*args,**kw):
        nonlocal i
        i+=1
        if i>=(610 if mode=="stream" else 24): return "closed"
        stats["gen"]=i+1
        client.last_hb_mono=clock()
        if mode=="stream" and i==1:
            state["_macros_version"]=bulk.surface_version=bulk.grid_version=1
            client.prev_tc_req=True
            client.hb_mono,client.hb_seq=clock(),11
        if mode=="cached" and i==6: path.write_text('invalid')
        if mode=="cached" and i==7: path.write_text('{"/ini":{"7":{"oal":70.0}}}')
        if mode in ("error","empty","ok","cached") and i==6: state["_tool_meta_version"]+=1
        d=dict(ts=clock(),tool_number=7,tool_change_requested=False,
               joint_pos=[0.0003 if i>0 else 0.0,0.,0.])
        if mode=="both" and i>=1: d.update(joint_pos=[0.0008,0.,0.])
        d["feed_override"]=.9 if i>=1 and mode in ("both","override") else 1.0
        state["_published"]=wf.StatusPublication(i+1,NS(**d),d,wf.msgpack_encoder.encode(d),
                 [],[],{},dict(epoch="a",gen=i+1),poll_cycle=i+1,
                 p1_quiet=True,hold_over=True,joint_linear=(True,)*3,axis_linear=(True,)*3)
    async def send(ws,m):
        codec=msgspec.msgpack if wire=="msgpack" else msgspec.json
        decoded=codec.decode(codec.encode(m))
        if m["type"].startswith("status"):
            frames.append((i,decoded))
            if mode=="stream" and len(frames)==2:
                client.hb_mono,client.hb_seq=clock(),12
            if mode=="envelope" and i==0: coord["state"]="B"
        else: aux.append([i,m["type"]])
        return 0.,1
    state.update(client=client,ws=None,client_id=1,_clients={1:client},_init_preview_ver=0,
        _tool_table_version=0,_tool_meta_version=0,_macros_version=0,_coord_wire_now={"v":coord},
        _trace=NS(emit=event),_reader_is_stale=noop,_safety_chain_reason=noop,
        _ts_booking_for=noop,_probe_state_for=noop,_drift_decision_status=noop,
        _run_basis_status=noop,_preview_wait_status=noop,_bulk=bulk,
        current_link=lambda:True,_set_phase=noop,load_settings=lambda:{},
        _timing_log_enabled=False,_quiet_tol=(1,mm),_status_tick_stats=stats,
        _hb_stalled=stalled,_hal_send=hal.append,_note_write=noop,
        _WIRE_FORMAT=wire,_STATUS_DELTA_ENABLED=delta,time=NS(monotonic=clock),
        asyncio=NS(get_event_loop=asyncio.get_event_loop,to_thread=direct,CancelledError=asyncio.CancelledError),
        load_tool_library=library,settings_reconcile=source,ws_send_measured=send)
    exec(code,state)
    await state["status_loop"]()
    if mode=="stream":
        full=[j for j,(_,m) in enumerate(frames) if m["type"]=="status"]
        assert len(stalls)==stats["done"]==610 and stats["skipped"]==610-len(frames)
        assert frames[1][1]["data"]["joint_pos"][0]==.0003
        replies=[m["timing"]["hb_seq"] for _,m in frames if "timing" in m]
        assert replies==[11,12] and hal==[dict(tool_changed=False)]
        if delta: assert full==[0,101]
        else: assert len(full)==len(frames)
        return dict(n=len(frames),skips=stats["skipped"],full_indices=full if delta else "all",
                    hb=replies,aux=aux,hal=hal,stall_checks=len(stalls))
    result=dict(ticks=[k for k,_ in frames])
    if mode=="cached":
        result.update(recovered=store.load()["7"]["oal"],library_trace=errors)
    if mode in ("ok","error","empty","cached"):
        result.update(reads=reads,mark=client.tool_meta_sent,values=[m["tool_meta"]["oal"] for _,m in frames
                     if "tool_meta" in m],errors=trace.count("status.tool_meta_failed"))
    return result
async def main():
    for mode in ("both","override","envelope","ok","error","empty","cached"):
        out["loop_"+mode]=await run(mode)
    for wire in ("msgpack","json"):
        for delta in (True,False): out[f"{wire}_{delta}"]=await run("stream",wire,delta)
asyncio.run(main())

async def delayed_hal():
    now = 10.
    writes = []
    async def delayed(pool, fn, arg):
        nonlocal now
        now += 2.5
        return fn(arg)
    def mock_send(arg):
        writes.append(now)
        return True
    loop = NS(run_in_executor=delayed)
    with patch.multiple(g, _quiet_from=0., _hal_send=mock_send, _trace=NS(emit=noop),
                        time=NS(monotonic=lambda: now), asyncio=NS(get_event_loop=lambda: loop)):
        result=await g._cmds_files_and_probing("set_compensation_method", {"method":1}, True, None)
        out["hal_delay"]=dict(ok=result["ok"],writes=writes,hold_until=g._quiet_from)
asyncio.run(delayed_hal())
Path("../actual.json").write_text(json.dumps(out,indent=2)+"\n")
```
