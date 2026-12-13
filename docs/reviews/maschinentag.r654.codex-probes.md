# R654 · Nachprüfung des Statusversands an `cf7698e5`

[Ergebnisse](maschinentag.r654.codex-evidence.json) · [Review](maschinentag.review.md) · [Ausgangsprobe R653](maschinentag.r653.codex-probes.md)

```sh
probe_dir=$(mktemp -d)
git archive cf7698e5 -- lcnc-gateway scripts test-fixtures examples | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r654.codex-probes.md | sed '1d;$d' > "$probe_dir/lcnc-gateway/r654.py"
py="$PWD/lcnc-gateway/.venv/bin/python3"
(cd "$probe_dir/lcnc-gateway" && HOME="$probe_dir" "$py" -B r654.py)
diff -u docs/reviews/maschinentag.r654.codex-evidence.json "$probe_dir/actual.json"
```

Zusätzlich im isolierten Archiv, aus `lcnc-gateway` mit temporärem HOME und der lokalen Gateway-Umgebung, liefen `python3 -B -m pytest -p no:cacheprovider -o addopts='' -q test_quiet_send.py test_trip_basis.py test_tool_refresh.py test_vis_epoch.py test_tool_store.py`. 111 Tests und 152 Untertests bestanden in 100,56 s. Für den TestClient waren lokale Socketpaare erforderlich. Keine VM, kein eigener Gate-Lauf.

## Was die Sonde prüft

Die R653-Sonde verwendet hier die neuen Signaturen. Die synthetischen Veröffentlichungen geben die Herkunft der Position an. Seit dem Auslagern der Klasse in `cf7698e5` müssen auch deren Modulvariablen für Uhr, Leser und Wiederholungszeit eingesetzt werden. Die Probe setzt sie in einem begrenzten Kontext. Bei 34 ms je Takt läuft der originale Funktionskörper von `status_loop`. Der Versand kodiert und dekodiert die Daten im Speicher. Die HAL-Gegenprobe verwendet einen simulierten Executor.

- `width_*` und `source_*` verwenden den Poll-Pfad und Fake-STAT. Die zweite Gruppe hat fünf Gelenke auf vier Achsen, davon eine Drehachse. Die Ergebnislisten nennen die linearen Plätze ab Index 0. `queue_*` prüft die Übernahme des Zählers aus demselben Poll. In `unknown_units` ist `tol` die frühere Rechnung mit der Anzeigeeinheit und `quiet_tol` die neue Rechnung mit der erkannten Deklaration.
- `loop_error` und `loop_cached` lassen 0,1 s bis zur Wiederholung vergehen. Der Fehler fällt auf den regulären Sendetakt 6. In `loop_offgrid` fällt er in Takt 3 ohne Sendepflicht. `loop_empty` zeigt den bekannten Fall des gelöschten Eintrags.
- `loop_root` und `loop_section` lesen eine echte temporäre Bibliothek. Takt 6 enthält einmal eine Liste auf oberster Ebene und einmal eine Liste als INI-Abschnitt. Im ersten Fall ist ab Takt 7 wieder der Wert 70 lesbar. Im zweiten bleibt der Abschnitt unbrauchbar. Die Probe zählt die aufeinanderfolgenden Ausnahmen und überspringt nur die Wartezeit der Ausnahmebehandlung. Sie misst keine Abbruchzeit.
- `tools_*` nutzt die unveränderte Wiederholungsfrist von 5 s und den echten `ToolLibraryStore`. Eine unlesbare Datei im Umschalttakt liefert die zuvor geladenen Zeilen. `control` liest immer erfolgreich. `return` wechselt von 7 über 8 zu 7, `equal` verwendet identische Geometrien. In `stale` beginnt 8 mit 45, mit dem Wechsel auf 7 steigt die Version und die Bibliothek enthält für **beide** 60. Im Takt 60 ist sie kurz unlesbar. Der Gateway hat für 8 bereits 60 im Cache.
- `wire` steht für das tatsächlich mitgesendete `tool_meta.oal`. `status` und `with_viewer_cache` modellieren die zwei Empfängerschritte aus `ws/statusStore.ts:613–624,680–683` und `ThreeViewer.vue:2867–2869,2894–2908,6230–6246` bei verarbeitetem Werkzeugwechsel. Das ist eine Ableitung aus dem Quelltext ohne Browserlauf. `True` und `False` bezeichnen den Delta-Schalter.
- `held_on` und `held_off` führen den originalen Trace-Block im Poller aus. Der erste monotone Zeitwert beträgt 3600 s, die Gründe wechseln in jedem Takt.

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
        return g._quiet_masks(d,rt.joint_linear,rt.axis_linear,rt.pos_origin)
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
    # A gantry with a separate rotary axis. Check the origin where
    # status_runtime builds each vector, including the canonical fallback.
    stat.joints=5
    stat.axis_mask=15
    stat.actual_position=stat.dtg=(0.,)*9
    stat.joint=tuple(dict(jointType=t,homing=False,min_position_limit=-10.,max_position_limit=10.)
                     for t in [1,1,1,1,2]+[1]*11)
    stat.joint_position=(0.,)*16
    for name,kins in (("joint",0),("world",1),("fallback",0)):
        stat.joint_actual_position=None if name=="fallback" else (0.,)*16
        rt._reader_get={"tool_change":False,"z_eoffset":0.0,"kins_type":kins}.get
        _,sample=g._poll_and_serialize()
        out["source_"+name]=dict(origin=rt.pos_origin,
                     linear={k:[i for i,lin in enumerate(m or ()) if lin] for k,m in masks(sample).items()})
    stat.joints,stat.axis_mask=3,7
    for queued in (0,1,None,False,0.0):
        stat.queued_mdi_commands=queued
        st,d=poll(16,0.)
        out[f"queue_{queued}"]=dict(quiet_reason=sr.quiet_reason(st,False,0.,mm,rt.queued_mdi)[0],
                 on_wire="queued_mdi_commands" in d)
    stat.queued_mdi_commands=0
    stat.current_vel=float("nan")
    st,_=poll(16,0.)
    out["nan_velocity_reason"]=sr.quiet_reason(st,False,0.,mm,rt.queued_mdi)[0]

    stat.ini_filename="probe.ini"
    with patch.object(lc,"ini",lambda path:NS(find=lambda *_:"unrecognised")):
        normalized=g.get_machine_units()
        out["unknown_units"]=dict(declared=g._declared_linear_unit(stat.ini_filename),
           normalized=normalized,fallback=g._units_fallback_active,
           tol=0. if g._units_fallback_active else wf.length_tolerance(normalized),
           quiet_tol=(wf.length_tolerance(g._declared_linear_unit(stat.ini_filename)) if g._declared_linear_unit(stat.ini_filename) else 0.))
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
    loop_faults=[]
    async def no_delay(*args): pass
    def event(tag,**kw):
        if tag=="status.loop_exception":
            if mode!="section": raise AssertionError(kw)
            loop_faults.append(kw["exc"])
        trace.append(tag)
    def clock(): return i*.034
    def stalled(last,now):
        stalls.append(i)
        return g._hb_stalled(last,now)
    errors = []
    tools=mode.startswith("tools_")
    if tools:
        path=Path("../r654-tools.json")
        tool8=60 if mode=="tools_equal" else 80
        good=json.dumps({"/ini":{"7":{"oal":60},"8":{"oal":tool8}}})
        if mode=="tools_stale":
            good=json.dumps({"/ini":{"7":{"oal":60},"8":{"oal":60}}})
            path.write_text('{"/ini":{"7":{"oal":60},"8":{"oal":45}}}')
        else: path.write_text(good)
        store=ToolLibraryStore(path,lambda:"/ini",lambda tag,*a: errors.append(tag))
    if mode in ("cached","root","section"):
        path=Path("../r654-library.json")
        path.write_text('{"/ini":{"7":{"oal":60}}}')
        store=ToolLibraryStore(path,lambda:"/ini",lambda tag,*a: errors.append(tag))
    def library():
        reads.append(i)
        if mode=="offgrid" and i==3: raise OSError("temporary")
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
        if i>=(610 if mode=="stream" else (240 if tools else 24)): return "closed"
        stats["gen"]=i+1
        client.last_hb_mono=clock()
        if mode=="stream" and i==1:
            state["_macros_version"]=bulk.surface_version=bulk.grid_version=1
            client.prev_tc_req=True
            client.hb_mono,client.hb_seq=clock(),11
        if mode=="offgrid" and i==3: state["_tool_meta_version"]+=1
        if mode=="root" and i==6: path.write_text("[]")
        if mode=="section" and i==6: path.write_text('{"/ini":[]}')
        if mode=="cached" and i==6: path.write_text('invalid')
        if mode in ("cached","root") and i==7: path.write_text('{"/ini":{"7":{"oal":70.0}}}')
        if mode in ("error","empty","ok","cached","root","section") and i==6: state["_tool_meta_version"]+=1
        if tools and i==6 and mode not in ("tools_control","tools_stale"):
            path.write_text("invalid")
        if tools and i==7 and mode not in ("tools_control","tools_stale"):
            path.write_text(good+" ")
        tool=8 if tools and 6<=i<60 else 7
        if mode=="tools_stale":
            if i==6:
                path.write_text(good)
                state["_tool_meta_version"]+=1
            if i==60: path.write_text("invalid")
            if i==61: path.write_text(good+"  ")
            tool=7 if 6<=i<60 else 8
        d=dict(ts=clock(),tool_number=tool,tool_change_requested=False,
               joint_pos=[0.0003 if i>0 else 0.0,0.,0.])
        if mode=="both" and i>=1: d.update(joint_pos=[0.0008,0.,0.])
        d["feed_override"]=.9 if i>=1 and mode in ("both","override") else 1.0
        state["_published"]=wf.StatusPublication(i+1,NS(**d),d,wf.msgpack_encoder.encode(d),
                 [],[],{},dict(epoch="a",gen=i+1),poll_cycle=i+1,
                 p1_quiet=True,hold_over=True,joint_linear=(True,)*3,axis_linear=(True,)*3,
                 pos_origin={"joint_pos":"joint"})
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
        asyncio=NS(get_event_loop=asyncio.get_event_loop,to_thread=direct,sleep=no_delay,CancelledError=asyncio.CancelledError),
        load_tool_library=library,settings_reconcile=source,ws_send_measured=send,
        load_tool_library_marked=((lambda: (reads.append(i), store.load_marked())[1]) if tools or mode in ("cached","section","root") else (lambda: (library(), False))),
        _TOOL_META_RETRY_S=g._TOOL_META_RETRY_S if tools else 0.1)
    exec(code,state)
    # _ToolMetaRead runs in gateway's own globals at cf7698e5.
    with patch.multiple(g, **{key:state[key] for key in
             ("time","asyncio","_trace","load_tool_library_marked","_TOOL_META_RETRY_S")}):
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
    if tools:
        # Rebase the data part of deltas (statusStore.ts:614ff) and retain
        # the last metadata only for its own tool number (680-683).
        data={}
        last=None
        transitions=[]
        by_tool={}
        for k,f in frames:
            data.update(f["data"])
            number=data["tool_number"]
            meta=f.get("tool_meta")
            if meta: last=(number,meta)
            elif last and last[0]==number: meta=last[1]
            if meta: by_tool[number]=meta["oal"]
            if k in (0,6,60) or "tool_meta" in f:
                transitions.append(dict(tick=k,tool=number,wire=f.get("tool_meta",{}).get("oal"),
                                        status=(meta or {}).get("oal"),with_viewer_cache=by_tool.get(number)))
        return dict(reads=reads,mark=client.tool_meta_sent,changes=transitions,
                    faults=errors,last_tick=frames[-1][0],last_tool=number,
                    last_oal=(meta or {}).get("oal"),on_disk=store.load()[str(number)]["oal"])
    result=dict(ticks=[k for k,_ in frames])
    if mode=="section":
        return dict(reads=reads,faults=loop_faults,aborted="status.loop_abort" in trace,stall_checks=len(stalls))
    if mode in ("cached","root"):
        result.update(recovered=store.load()["7"]["oal"],library_trace=errors)
    if mode in ("ok","error","empty","cached","root","offgrid"):
        result.update(reads=reads,mark=client.tool_meta_sent,values=[m["tool_meta"]["oal"] for _,m in frames
                     if "tool_meta" in m],errors=trace.count("status.tool_meta_failed"))
    return result
async def main():
    for mode in ("both","override","envelope","ok","error","empty","cached","root","section","offgrid"):
        out["loop_"+mode]=await run(mode)
    for mode in ("tools_control","tools_return","tools_equal","tools_stale"):
        for delta in (True,False):
            out[f"{mode}_{delta}"]=await run(mode,delta=delta)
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
# Exercise the poller's unchanged trace window with a monotonic clock
# whose first value is already greater than 30 seconds.
import collections
tree=ast.parse(Path("gateway.py").read_text())
window=next(n for n in ast.walk(tree) if isinstance(n,ast.If)
        and isinstance(n.test,ast.Name) and n.test.id=="_ADAPTIVE_POLL_ENABLED"
        and "_quiet_held_counts" in ast.unparse(n))
window_code=compile(ast.Module([window],[]),"gateway.py","exec")
def held(adaptive):
    events=[]
    state=dict(vars(g),_ADAPTIVE_POLL_ENABLED=adaptive,_quiet_held_counts=collections.Counter(),
               _trace=NS(emit=lambda name,**kw:events.append(dict(t=state["_qnow"],**kw))))
    for step in range(901):
        now=3600.+step/30
        state.update(_qnow=now,_quiet_from=now+2,
                     _qreason="unknown" if step%2==0 else "mdi_queue_unknown")
        exec(window_code,state)
    return events
out["held_on"],out["held_off"]=held(True),held(False)
Path("../actual.json").write_text(json.dumps(out,indent=2)+"\n")
```
