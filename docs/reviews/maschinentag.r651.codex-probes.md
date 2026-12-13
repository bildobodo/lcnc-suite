# R651 · Gegenproben zum Statusversand je Client

[Ergebnisse](maschinentag.r651.codex-evidence.json) zu Plan `bbf222a6` auf der Codebasis `bb6259ae`. Aus dem Hauptverzeichnis mit Python 3.13 wiederholbar. Keine Verbindung zu LinuxCNC, kein Gateway-Start und keine echte HAL-Schreibung.

```sh
probe_dir=$(mktemp -d)
git archive bb6259ae -- lcnc-gateway | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r651.codex-probes.md | sed '1d;$d' > "$probe_dir/probe.py"
(cd "$probe_dir" && python3 -B probe.py) | diff -u docs/reviews/maschinentag.r651.codex-evidence.json -
```

## Versuchsaufbau

- Die Sonde lädt ausgewählte Definitionen und die innere `status_loop` aus dem Syntaxbaum. Verbindung und Socket werden Parameter. Bibliothek, Uhr, Settings, Publikationen und Sendungen sind lokal ersetzt. Beim Aufruf von `_save_refreshed_metadata` laufen der Versionswechsel und das Setzen von `_tool_meta_dirty` aus der Quelle. Der Dateischreiber ändert nur ein Dictionary. Die Zahlen 6 und 8 markieren zwei Metadatenstände für dasselbe Werkzeug 7.
- `base` sendet jeden Status. Bei 2108 ms erhält A zusätzlich einen Makrohinweis. Während dessen Versand wird die Bibliothek erneuert und B baut sein erstes Bild. Anschließend setzt A seinen Durchlauf fort. `skip_one` lässt ausschließlich den Status von A bei 2108 ms aus, sofern dort kein `tool_meta` vorliegt. Das isoliert die Wirkung des Überspringens, unabhängig von der späteren Implementierung des Filters. Alle folgenden Takte bis 2800 ms dürfen senden. `bound` liest für den Tabellenhinweis die bei der Auswahl gesehene Version. `meta` und `ping` enthalten Paare aus Zeit in ms und Wert bzw. Version.
- Heartbeat 11 liegt vor dem betrachteten Takt vor. Während des Statusversands bei 2142 ms kommt Nummer 12 an. `timing` zeigt Zeit und beantwortete Nummer. Nur `late_clear` verschiebt das Leeren der beiden Felder hinter den Versand und löscht damit Nummer 12.
- `pulse` verwendet die Pause aus `_sim_trip_sequence` mit ersetztem Prozessaufruf und modelliert zwei Phasen relativ zum 30-Hz-Reader ohne Prozesslaufzeit. `fast_with_estop` ruft die heutige Methode `poll_is_active` mit synthetischen Modi 1, 2, 3 für MANUAL, AUTO und MDI auf. Die Fälle prüfen die Entscheidung bei vorgegebenen Feldern.
- `grid` rechnet B7 separat über 30 s einschließlich des ersten Versands bei 0. Die ersten beiden Reihen nehmen 34 ms bzw. eine periodisch variierende Taktlänge an. In der dritten Reihe setzt ein einziges Ereignis bei 340 ms den Nachlauf für diesen Client. `late_poll` und `one_hz` zeigen einen verspäteten Poll bzw. eine zulässige niedrigere Einstellung. `thresholds` enthält reine Umrechnungen und das Beispiel für die zwei Eoffset-Bezüge.

```python
from __future__ import annotations
import ast, re, asyncio, collections, hmac, json, os, secrets, sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace as NS
sys.path[:0] = ["lcnc-gateway","scripts"]
import copy

def source(name):
    return ast.parse(Path("lcnc-gateway",name+".py").read_text())

gw, ws_src = source("gateway"), source("ws_fanout")
def load(tree, defs, constants=()):
    selected=[n for n in tree.body if getattr(n,"name",None) in defs or
              isinstance(n,(ast.Assign,ast.AnnAssign)) and
              getattr(n.targets[0] if isinstance(n,ast.Assign) else n.target,"id",None) in constants]
    assert len(selected)==len(defs)+len(constants)
    exec(compile(ast.Module(selected,[]),"from-archive","exec"),globals())

load(ws_src, {"ClientState","StatusPublication","build_status_envelope","diff_status_data"},
     {"DELTA_FULL_INTERVAL"})
load(gw, {"_hb_stalled","_writer_refusal","_get_cmd_lock","_drift_decision_status",
          "_ConnectionEnded","_ts_booking_for","_probe_state_for","_preview_wait_status",
          "_run_basis_status"}, {"_HB_STALL_SEC","_drift_decision"})


load(gw, {"_save_refreshed_metadata"})
# Parameterise the two closures over their own client and socket.
fn=next(n for n in ast.walk(gw) if isinstance(n,ast.AsyncFunctionDef) and n.name=="status_loop")
fn.args=ast.parse("def f(client,client_id,ws): pass").body[0].args
loop_node=next(n for n in fn.body if isinstance(n,ast.While))
b=loop_node.body[0].body
i,j,k=[next(t for t,n in enumerate(b) if n.lineno==line) for line in (18286,18381,18484)]
# Select a single quiet slot after the initial hold. Force a send on a new booking.
guard=ast.parse("if take(client_id,status_msg): pass").body[0]
guard.body=b[j:k]
b[j:k]=[guard]
b[i:i]=ast.parse("selected_table = _tool_table_version").body
# Control: in the ping block use the version seen at selection, never a later one.
class BoundPing(ast.NodeTransformer):
    def visit_Name(self,n):
        if n.id=="_tool_table_version" and 18577<=n.lineno<=18583:
            return ast.parse("selected_table if freeze else _tool_table_version",mode="eval").body
        return n
BoundPing().visit(fn)
# Negative control: clear the captured heartbeat AFTER the send.
late=copy.deepcopy(fn)
late.name="late_loop"
take_block=next(n for n in ast.walk(late) if isinstance(n,ast.If) and
                isinstance(n.test,ast.Call) and getattr(n.test.func,"id",None)=="take")
branch=next(n for n in ast.walk(take_block) if isinstance(n,ast.If) and n.lineno==18424)
assert [n.lineno for n in branch.body[-2:]]==[18428,18429]
clear=ast.parse("if hb_mono > 0: pass").body[0]
clear.body=branch.body[-2:]
take_block.body.append(clear)
del branch.body[-2:]
exec(compile(ast.fix_missing_locations(ast.Module([fn,late],[])),"status_loop","exec"))

def noop(*a,**kw): pass
def unexpected(*a,**kw): raise AssertionError((a,kw))
def clock(): return now_ms/1000
time=NS(monotonic=clock,time=clock)
_trace=NS(emit=noop,emit_exc=unexpected)
load_settings=lambda:{}
_set_phase=_reader_is_stale=_safety_chain_reason=_consume_armed_resume_hold=noop
_tell_leases_ended=_end_client_leases=_settle_leases_ended_by=noop
_client_reply=lambda *a:True
_cmd_lock=_preview_wait=_run_basis=_rfl_status=_last_trip_ack=_unacked_trip=None
_config_warning_active=_units_fallback_active=_viewer_config_warning=_reserved_fixture_warning=False
_tool_meta_dirty=_timing_log_enabled=False
_macros_version=_tool_table_version=_devices_presence=_init_preview_ver=0
_DELTA_FULL_INTERVAL=DELTA_FULL_INTERVAL
_WIRE_FORMAT="json"
_HAL_PIN_RE=re.compile("a")
_STATUS_DELTA_ENABLED=True
_ws_fanout_mod=NS(build_status_envelope=build_status_envelope)
_diff_status_data=diff_status_data
_status_tick_stats={"gen":-1}
_settings_store=NS(version=1,devices_version=1)
_bulk=NS(preview_refresh_status=noop,preview_failed_status=noop,preview_invalid_status=noop,
         preview_revalidated_status=noop,table_stale=None,tool_basis_status=noop,
         preview_origin_status=noop,grid_version=0,surface_version=0,preview_version=0)
_coord_wire_now={"v":{"state":"confirmed"}}
_ts_basis={"1":{}}
TOOLSETTER_BASIS_KEYS=set()
_ts_basis_version=1
_ini_of=lambda c:"a"
current_link=lambda:NS(seq=1)
_cal_wire=lambda *a:{"state":"active"}
_cal=NS(version=1,wire=noop)
_probe_book=NS(version=1,wire=lambda seq:{"version":1})
_cal_writing=False
NOT_ARMED="disarmed"
_shared_timing={}


async def direct(executor,fn,*args): return fn(*args)
async def _thread_to_end(task): return await task
_write_admission_refusal=noop
def save_tool_library(lib,**kw):
    global library
    library=lib
load_tool_library=lambda:library
tool_visual_metadata=lambda meta:meta

def take(peer,msg):
    return (peer!=1 or now_ms!=2108 or scenario=="base" or "tool_meta" in msg)

async def ws_send_measured(ws,msg):
    if "tool_meta" in msg:
        rows["meta"][ws].append([now_ms,msg["tool_meta"]["d"]])
    if msg["type"]=="tool_table_changed":
        rows["ping"][ws].append([now_ms,msg["version"]])
    if ws=="A" and msg["type"]=="macros_changed":
        # While A yields, refresh the same tool's metadata. B runs before A resumes.
        assert now_ms==2108
        await _save_refreshed_metadata({"library":{"7":{"d":8}},"ini_key":"ini"})
        assert _tool_meta_dirty and _tool_table_version==1
        await status_loop(_clients[2],2,"B")
        assert not _tool_meta_dirty
    if ws=="A" and "timing" in msg:
        rows["timing"].append([now_ms,msg["timing"]["hb_seq"]])
    if ws=="A" and now_ms==2142 and msg["type"].startswith("status"):
        _clients[1].hb_seq,_clients[1].hb_mono=12,clock()
    if ws=="A" and msg["type"].startswith("status") and 2074<=now_ms<=2176:
        rows["status_ms"].append(now_ms)
    return (0.0,1)

async def settings_reconcile(client,**kw):
    global now_ms,_published,_macros_version
    if client is _clients[2]:
        if client.prev_tool_num is not None: return "closed"
        return
    try: now_ms=next(timeline)
    except StopIteration: return "closed"
    if now_ms==2108:
        _macros_version=1
        client.hb_seq,client.hb_mono=11,clock()
    data=dict(ts=clock(),tool_number=7,tool_change_requested=False)
    gen=1+now_ms//34
    _published=StatusPublication(gen,NS(**data),data,None,[],[dict(ip=x,armed=True) for x in ("A","B")],
                                 {},dict(gen=gen,t_pub=clock()),gen)

async def exercise(mode):
    global _clients,timeline,scenario,freeze,rows,library,_tool_table_version,_macros_version
    _clients={i:ClientState(x,None,armed=True,conn_key=x,viewer_init_sent=True)
              for i,x in enumerate(("A","B"),1)}
    scenario,freeze=mode,mode=="bound"
    _tool_table_version=_macros_version=0
    library={"7":{"d":6}}
    timeline=iter(range(0,2800,34))
    rows=dict(status_ms=[],timing=[],meta=dict(A=[],B=[]),ping=dict(A=[],B=[]))
    await (late_loop if mode=="late_clear" else status_loop)(_clients[1],1,"A")
    return rows

out={"basis":"bb6259ae","plan":"bbf222a6","kind":"offline model"}
async def main():
    asyncio.get_running_loop().run_in_executor=direct
    for mode in ("base","skip_one","bound","late_clear"):
        out[mode]=await exercise(mode)
asyncio.run(asyncio.wait_for(main(),2))


assert out["base"]["meta"]["A"]==out["skip_one"]["meta"]["A"]==[[0,6]]
assert out["bound"]["meta"]["A"]==[[0,6],[2142,8]]
assert out["skip_one"]["timing"]==[[2142,11],[2176,12]]
assert out["late_clear"]["timing"]==[[2142,11]]
out["late_clear"]={"timing":out["late_clear"]["timing"]}

def hz(tree):
    return next(n.value.value for n in tree.body if isinstance(n,ast.Assign)
                and getattr(n.targets[0],"id",None)=="POLL_HZ")
poll=hz(gw)
reader=hz(source("hal_reader"))
assert poll==reader==30
load(gw, {"_sim_trip_sequence"},{"_SIM_TRIP_RESETS"})
delays=[]
time.sleep=delays.append
assert _sim_trip_sequence(run=lambda *a,**kw:NS(returncode=0,stderr=""))["set"]=="ok"
width=delays[0]*1000
def pulse(start):
    seen=[]
    for pt in (0,1000/reader,2000/reader):
        if start<=pt<start+width: seen.append(round(pt,3))
    return {"start_ms":start,"end_ms":start+width,"reader_high_ms":seen}
out["pulse"]=[pulse(5),pulse(25)]
assert not out["pulse"][0]["reader_high_ms"] and out["pulse"][1]["reader_high_ms"]==[33.333]

# One chosen display step for the threshold examples and one physical eoffset.
out["thresholds"]=dict(inch_as_mm=0.00005*25.4,half_micron_inch=0.0005/25.4,
                       deviation_from_reference_um=0.49,delta_between_sends_um=0.49-(-0.49))
def grid(ticks,period=200,event_at=None):
    due=period
    hold=0
    sent=[0]
    for t in ticks:
        if t==event_at: hold=t+2000
        if t<hold:
            due=t+period
        elif t>=due-500/poll:
            due+=period
            if due<t: due=t+period
        else: continue
        sent.append(t)
    return sent
def stats(steps,event=None):
    ticks=[]
    t=0
    while (t:=t+steps[len(ticks)%len(steps)])<30000: ticks.append(t)
    sends=grid(ticks,event_at=event)
    return dict(count=len(sends),first_ms=sends[:7],
                intervals_ms=sorted(set(b-a for a,b in zip(sends,sends[1:]))),
                until_2500=sum(1 for n in sends if n<2500),last_ms=sends[-1])
out["grid"]=[stats([34]),stats([34,36,34,35,34,34,34]),stats([34],340)]
out["late_poll"]=grid([395,429,463])
out["one_hz"]=dict(heartbeat_ms=[5,1005],sends_ms=grid(range(35,1051,35),1000))
assert out["grid"][0]["count"]==151 and out["one_hz"]["sends_ms"]==[0,1015]

active=next(n for n in ast.walk(source("status_runtime")) if isinstance(n,ast.FunctionDef) and n.name=="poll_is_active")
exec(compile(ast.Module([active],[]),"status_runtime","exec"))
linuxcnc=NS(MODE_MANUAL=1,MODE_AUTO=2,MODE_MDI=3,INTERP_IDLE=1)
out["fast_with_estop"]={str(mode):poll_is_active(None,NS(estop=True,is_estop=True,
                                task_mode=mode,current_vel=0.0,interp_state=1,
                                tool_change_requested=False,inpos=True),False) for mode in (1,2,3)}
assert list(out["fast_with_estop"].values())==[False,True,True]
print(json.dumps(out,indent=2))
```
