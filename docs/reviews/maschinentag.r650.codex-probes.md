# R650 · Gegenproben zum Senden im Leerlauf

[Ergebnisse](maschinentag.r650.codex-evidence.json) zur Basis `bb6259ae` und zum Plan `5d3205e8`. Die Sonde verwendet Python 3.13.5 und Node 22.23.2. Der Ablauf arbeitet mit Testdaten und synthetischen Zeitachsen. Kein Start von Gateway, Simulation oder Maschine.

```sh
probe_dir=$(mktemp -d)
git archive bb6259ae -- lcnc-gateway scripts/test_support lcnc-webui/src/twpPose.ts | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r650.codex-probes.md | sed '1d;$d' > "$probe_dir/probe.py"
(cd "$probe_dir" && python3 -B probe.py) | diff -u docs/reviews/maschinentag.r650.codex-evidence.json -
cd "$probe_dir"
{ sed '/^import /,$d' lcnc-webui/src/twpPose.ts
  printf '%s\n' 'const states=[0.009,0.011].map(a=>!!fixtureOffDatum(0,0,a)); if (states.join()!=="false,true") throw Error("fixture"); console.log(states);'
} | node --experimental-strip-types --input-type=module-typescript
```

Die letzte Zeile ergibt `[ false, true ]`. Der Ausschnitt bis zum ersten Import enthält die Originalfunktion `fixtureOffDatum` und ihre Konstanten. Beide Winkel gelten laut `rotary_at_zero` als Null. Die Prüfung zeigt die unterschiedlichen Schwellen der beiden Anzeigen.

**Was die Python-Sonde prüft**

- `base`, `thin`, `force_due` führen die Client-Schleife der Basis aus. Lediglich der Aufruf von `skip_this_tick` ist in der Speicherkopie vor Zeile 18251 eingefügt. Sichtbarer, freigegebener Client, sonst ruhige Publikationen alle 34 ms. Nach dem ersten Bild und einer Änderung der Client-Liste läuft der Versand 2 s durch. Der letzte Heartbeat liegt bei 0 ms, der nächste bei 3050 ms. Die Rechnung verwendet keine reale Wartezeit. Die Quelle der Bilder, der Socket, die Zeit, HAL und die Stoppfunktion sind ersetzt. Die Freigabeänderung, `_hb_stalled`, `_writer_refusal`, der Bau der Nachrichten und das Delta laufen mit dem Code der Basis. Die Ausgabe zeigt den Ausschnitt ab 2960 ms. `force_due` nimmt einen fälligen Heartbeat-Timeout vom Überspringen aus.
- `quiet_envelopes` vergleicht zwei Umschläge mit gleichem Inhalt und verschiedenen Erfassungszeiten. Die Koordinatenbasis ist konstant vorgegeben. Die Driftentscheidung ist der Initialwert aus der Quelle. `first_then_repeat` ruft die beiden Buchungsfunktionen zweimal auf demselben Client auf, ohne zwischen den Aufrufen zu senden. `same_version_envelope` setzt den Ungültigkeitsvermerk einer Vorschau und nimmt ihn zurück. Das zeigt die Drahtform bei gleicher Version. Es simuliert keinen Parserlauf.
- `trip_generations` und `settled_window` verwenden die Auswerter der nativen Stufe auf geordneten synthetischen Bildern. `from_completion` ist eine eigene Rechnung über 30 s. Sie setzt den Abstand zwischen der Auswahl des neuen Bildes und dem Abschluss des letzten Versands an. Die 201-ms-Reihe zeigt den Fall, dass man auch MANUAL nochmals drosselt.

```python
from __future__ import annotations
import ast, re, asyncio, collections, hmac, json, os, secrets, sys
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace as NS
sys.path[:0] = ["lcnc-gateway","scripts"]
from gateway_util import trip_latch_input
from test_support.native_cases import settled_window
from test_support.servo_cases import latch_frame_validity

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

# Keep the status loop, including its real heartbeat decision and sends to a stub.
# Only insert the proposed branch in memory, after hidden/pending (18249).
fn=next(n for n in ast.walk(gw) if isinstance(n,ast.AsyncFunctionDef) and n.name=="status_loop")
loop_node=next(n for n in fn.body if isinstance(n,ast.While))
b=loop_node.body[0].body
i=next(k for k,n in enumerate(b) if n.lineno==18251)
b[i:i]=ast.parse("if skip_this_tick(pub): continue").body
exec(compile(ast.Module([fn],[]),"status_loop","exec"))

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
client_id=1
ws=None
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

async def _jog_stop_for_client():
    stop_calls.append(now_ms)

async def ws_send_measured(ws,msg):
    sent.append((now_ms,msg))
    return (0.0,1)

async def direct(executor,fn,*args): return fn(*args)

def skip_this_tick(pub):
    # Give the connection two seconds at full rate before the idle band.
    global active_until
    if not sent or sent[-1][1]["clients"]!=pub.clients_list: active_until=now_ms+2000
    if now_ms<active_until: return False
    if policy=="base" or not sent or now_ms-sent[-1][0]>=200: return False
    if policy=="force_due" and _hb_stalled(client.last_hb_mono,clock()): return False
    return True

async def settings_reconcile(*a,**kw):
    global now_ms,_published
    try: now_ms=next(timeline)
    except StopIteration: return "closed"
    if now_ms>=3050 and client.last_hb_mono==0:
        # Last heartbeat at 0. Reader took the next one at 3050 ms.
        client.last_hb_mono=client.hb_mono=3.05
    data=dict(ts=clock(),tool_number=None,tool_change_requested=False)
    gen=1+(now_ms-2)//34
    _published=StatusPublication(gen,NS(**data),data,None,[],[dict(ip="a",armed=client.armed)],
                                 {},dict(gen=gen,t_pub=clock()),gen)

async def exercise(mode):
    global client,_clients,timeline,policy,sent,stop_calls
    client=ClientState("a",ws,armed=True,conn_key="a",viewer_init_sent=True)
    _clients={client_id:client}
    policy,sent,stop_calls=mode,[],[]
    timeline=iter(range(2,3199,34))
    await status_loop()
    assert now_ms==3198 and sent
    return dict(sent_from_2960_ms=[t for t,_ in sent if t>=2960],stop_calls_ms=stop_calls,
                writer_permitted=_writer_refusal(client.conn_key) is None)

out={"basis":"bb6259ae","plan":"5d3205e8","kind":"offline model"}
async def main():
    asyncio.get_running_loop().run_in_executor=direct
    for policy in ("base","thin","force_due"):
        out[policy]=await exercise(policy)
asyncio.run(asyncio.wait_for(main(),2))
assert out["base"]["stop_calls_ms"]==out["force_due"]["stop_calls_ms"]==[3028]
assert out["thin"]["writer_permitted"] and not out["base"]["writer_permitted"]
assert not out["force_due"]["writer_permitted"] and not out["thin"]["stop_calls_ms"]

# Persistent envelope components, per-client one-shots and provenance.
load(source("status_runtime"), {"rotary_at_zero"}, {"ROTARY_ZERO_TOL_DEG","_ROTARY_SLOTS"})
def basis(i):
    t=i*0.034
    _,tb=trip_latch_input((dict(trip_latched=False,seq=i,latch_read=[t-0.003,t-0.002]),t-0.001),t,2)
    return dict(epoch="A",gen=i,t_pub=t,**tb)
def envelope(i):
    msg=build_status_envelope(status_data={"ts":i},errors=[],clients_list=[],armed=True,
                              trip_basis=basis(i),drift_decision=_drift_decision_status())
    msg["coord_basis"]=_coord_wire_now["v"]
    return msg
a,b=envelope(1),envelope(2)
both=[key for key in ("coord_basis","drift_decision") if a[key] and a[key]==b[key]]
assert len(both)==2
changed=sorted(diff_status_data(a["trip_basis"],b["trip_basis"]))
assert changed==["arrival","gen","read","reader_seq","t_pub"]
out["quiet_envelopes"]=dict(always_present=both,changed_provenance=changed)
c=ClientState("b",None)
assert c.ts_booking_sent is None and c.probe_state_sent is None
first=[_ts_booking_for(c),_probe_state_for(c)]
again=[_ts_booking_for(c),_probe_state_for(c)]
assert all(first) and again==[None,None] and first[1]["cal_candidate"] is None
out["first_then_repeat"]=dict(first_probe_fields=sorted(first[1]),candidate=first[1]["cal_candidate"],
                              first_ts_version=first[0]["version"],second_calls=again)

bf=source("bulk_pipeline")
load(ast.Module([n for n in ast.walk(bf) if getattr(n,"name",None)=="preview_invalid_status"],[]),
     {"preview_invalid_status"})
model=NS(generation=NS(snapshot=noop),program_id_of=lambda _: "g.2",invalid_publication=None)
def ver():
    msg=build_status_envelope(status_data={},errors=[],clients_list=[],armed=True,
                              preview_invalid=preview_invalid_status(model))
    return msg.get("preview_invalid")
v1=ver()
model.invalid_publication={"version":17,"program_id":"g.2"}
v2=ver()
model.invalid_publication=None
v3=ver()
assert v1 is None and v2 and v3 is None
out["same_version_envelope"]=[v1,v2,v3]

# Stable rate, fresh samples with legitimate gaps in publication numbers.
frames=[(i*.034+.001,basis(i),None) for i in (1,7,13,19)]
verdicts=latch_frame_validity(frames,"A")
assert not any(verdicts)
out["trip_generations"]=dict(gen=[f[1]["gen"] for f in frames],issues=verdicts)
def settle(seq):
    data=dict(joint_pos=[0.,0.,0.],eoffset_z=0.,comp_grid_version=1)
    return bool(settled_window([(i*.034,data) for i in seq],lambda _:True))
assert settle(range(20)) and not settle((1,7,13,19))
out["settled_window"]={"34ms":True,"204ms":False}

def gaps(poll_ms,send_ms):
    sends=[0]
    for now in range(poll_ms,30000,poll_ms):
        if now-(sends[-1]+send_ms)>=200:
            sends.append(now)
    return dict(poll_ms=poll_ms,send_ms=send_ms,frames_30s=len(sends),gap_ms=sends[1],hz=round(len(sends)/30,3))
out["from_completion"]=[gaps(*args) for args in ((34,0),(34,5),(201,2))]
assert [row["gap_ms"] for row in out["from_completion"]]==[204,238,402]
out["zero_gate"]=[rotary_at_zero([0,0,0,x,0,0],15) for x in (0.009,0.011)]
assert out["zero_gate"]==[True,True]
print(json.dumps(out,indent=2))
```
