# R648 · Gegenproben zu Plan v2.1

[Ergebnisse](maschinentag.r648.codex-evidence.json) aus einem Archiv von `bb6259ae`, mit Python 3.13.5. Das Modell verwendet Definitionen aus `gateway.py`, die Policy und die Jog-Leases der Basis. Es fügt ausschließlich in der Speicher-Kopie vor Zeile 13630 die vorgeschlagene Abfrage ein. Die Quellen bleiben unverändert. Kein Gateway-Start, kein Zugriff auf Maschine, Sim oder HAL.

```sh
probe_dir=$(mktemp -d)
git archive bb6259ae -- lcnc-gateway | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r648.codex-probes.md | sed '1d;$d' > "$probe_dir/probe.py"
(cd "$probe_dir" && python3 -B probe.py) | diff -u docs/reviews/maschinentag.r648.codex-evidence.json -
```

**Grenzen der Sonde.** `planned_wait` modelliert einen direkten Treffer oder das Warten auf eine kontrollierte Future. Die Steuerung der Future ersetzt Poller und Uhr. Die Auswertung misst Reihenfolgen. Sie enthält keine Laufzeitmessung. Die drei Sekunden im Skript sind nur der Abbruchschutz für die Sonde.

- **Stopps.** Während ein Methodenwechsel wartet, gehen ein Jog-Stopp eines zweiten Clients und der Ablauf einer anderen Lease an dieselbe Sperre. Die Listen zeigen, wann die abgefangenen Stoppfunktionen erreicht werden. Die beiden Kontrollen testen `_preempt_inflight` direkt mit den beiden dafür vorgesehenen Befehlen.
- **Freigabe und Link.** Während der Wartezeit wird jeweils nur eine Bedingung geändert. Der Client verliert die Freigabe oder der veröffentlichte Link wird ersetzt. Die Sonde liefert dann einen zulässigen neuen Status. Maschinenkonfiguration und Funktionsschalter sind fest vorgegeben. Der Executor führt die Testfunktionen direkt aus. `HAL` bezeichnet einen Aufruf der Attrappe.
- **Makro.** Auftragsannahme bei 5 ms mit einem Bild von 0 ms, aktueller Reader ab 50 ms in TCP, Abschluss der Dateiprüfung bei 90 ms. Die Probe berechnet das letzte verfügbare Bild für jede Rate bei 2 ms Zyklusarbeit. Die vorbereitenden Prüfungen und der Moduswechsel gelingen. Zwei spätere Veröffentlichungen zeigen TCP. Die Liste enthält die Kinematik vor der Rahmenprüfung und, sofern erreicht, beim abgefangenen MDI-Aufruf.
- **Softlimit.** Bei unveränderten STAT-Eingaben liegt die Gelenkposition innerhalb, die Weltposition außerhalb des Beispielsfensters. Nur die Kinematik im vorigen Bild ändert sich. Die Probe ruft den Rückruf zur Erzeugung von `limit_state` direkt auf. Bei `jog_change` endet sie am Eintritt in `_start_jogs`. Sie belegt den Weg dorthin, keine Ausführung eines Jogs.

```python
from __future__ import annotations
import ast, asyncio, contextlib, contextvars, dataclasses, json, os, re, sys, time
from pathlib import Path
from types import SimpleNamespace as NS
from dataclasses import dataclass
sys.path.insert(0, "lcnc-gateway")
import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import command_policy as cp, status_runtime as sr, gateway_util as gu, jog_lease
import soft_limit as _sl

source = Path("lcnc-gateway/gateway.py").read_text()
tree = ast.parse(source)
names = set("""handle_command _handle_command_impl _cmds_files_and_probing _execute_client_command
_get_cmd_lock _pinned_link _Pin current_link link NotConnected _req_echo _live_policy_state
_compensation_reply require_armed _cmds_motion_and_overrides _preempt_inflight _expire_jog_lease _cmds_mdi_and_frames
reject_if_auto_running _sl_kins_class _sl_status_now _sl_states _sl_pairs _receive_jog_lease _lease_key _lease_write_refusal""".split())
nodes = [n for n in tree.body if getattr(n,"name",None) in names]
assert len(nodes) == len(names)
dispatch = next(n for n in nodes if n.name=="_handle_command_impl")
at = next(i for i,n in enumerate(dispatch.body) if n.lineno==13630)
dispatch.body[at:at] = ast.parse("""
if cmd not in _WS_STOP_CMDS and COMMAND_GATES[cmd] not in STATELESS_GATES:
    if not await planned_wait():
        return {"ok":False, "error":"timeout"}
""").body
exec(compile(ast.Module(nodes,[]), "gateway-subset", "exec"))
_WS_STOP_CMDS, STATELESS_GATES, COMMAND_GATES = cp.STOP_COMMANDS, cp.STATELESS_GATES, cp.COMMAND_GATES
_WS_NO_PREEMPT, _START_ASK_CMDS = _WS_STOP_CMDS | {"arm"}, set()
_cmd_lock = _rfl_task = _ts_readback_task = _reserved_heal_task = _unacked_trip = None
_tool_jobs_of_command, _command_link, _stop_write = [contextvars.ContextVar(k,default=None) for k in "abc"]
def noop(*a,**kw): pass
_trace = NS(emit=noop)
_set_phase = _command_feature_refusal = noop
get_machine_limits = lambda:cp.MachineLimits(n_axes=3,max_jog_velocity=20)
check_command, validate_payload, widen_stop = cp.check_command, cp.validate_payload, cp.widen_stop
finite_int = gu.finite_int
_policy_state_from_payload = sr.policy_state_from_payload
_kins_is_switchable = _twp_capable = lambda:True
_identity_first = _coord_without_homing = _spindle_before_homing = lambda:False
_joint_jog_facts = lambda:dict(enabled=False)
def frame(k=0):
    return NS(reader_fresh=True, emc_enable_in=True, estop=False, enabled=True, homed=True,
              interp_state=linuxcnc.INTERP_IDLE, paused=False, task_mode=linuxcnc.MODE_MDI,
              axis_mask=15, rotary_at_zero=True, kins_type=k, eoffset_enabled=False,
              g5x_index=1, inpos=True, current_vel=0., homing_active=False)
evidence = {"basis":"bb6259ae", "kind":"offline plan model"}

async def planned_wait():
    if fresh:
        return True
    entered.set()
    return await release

_active_jogs, _shutting_down = {0:object()},False
_auto_running = lambda:False
_jog_leases = jog_lease.LeaseTable()
async def _send_jog_stop(axis):
    log.append("jog_stop")
async def _stop_owned_axes(key):
    log.append("expiry")
    return dict(stopped=[1],failed=[],not_owned=[])
async def _notify_lease_owner(*a): pass
def _hal_send(msg):
    log.append("HAL")
    return True
def _client_reply(c, msg):
    replies.append(msg)
_UNHANDLED = object()
_COMMAND_GROUPS = (_cmds_files_and_probing, _cmds_motion_and_overrides)
async def dispatch_case(case):
    global _link, _clients, _shared_status, fresh, release, entered, log, replies
    log, replies = [], []
    _link, _shared_status = object(), frame()
    c = NS(conn_key="operator",armed=True,cmd_inflight="set_compensation_method",
           cmd_inflight_since_mono=time.monotonic())
    _clients = {1:c}
    fresh = False
    release, entered = asyncio.get_running_loop().create_future(), asyncio.Event()
    c.cmd_inflight_task = task = asyncio.create_task(_execute_client_command(
        1,c,None,dict(cmd=c.cmd_inflight,method=1)))
    await asyncio.wait_for(entered.wait(),1)
    assert _get_cmd_lock().locked()
    if case in ("abort","estop"):
        assert _preempt_inflight(case,2)==1
        await asyncio.gather(task,return_exceptions=True)
        assert task.cancelled() and not _get_cmd_lock().locked() and not log
        return "cancelled"
    if case=="stop":
        lease,_ = _jog_leases.receive_start("other",1,_link,time.monotonic()-1)
        _jog_leases.due(lease.key,time.monotonic())
        stop = asyncio.create_task(handle_command(dict(cmd="jog_stop",axis=0),False,"other"))
        expiry = asyncio.create_task(_expire_jog_lease(lease))
        await asyncio.sleep(0)
        assert not log and not stop.done() and not expiry.done()
        before = list(log)
        release.set_result(False)
        await asyncio.gather(task,stop,expiry)
        assert log==["jog_stop","expiry"] and replies[-1]["error"]=="timeout"
        return dict(while_waiting=before,after_refusal=log)
    if case=="disarm":
        c.armed=False
    if case=="relink":
        _link=object()
    _shared_status=frame()
    release.set_result(True)
    await task
    assert replies[-1]["ok"] and log==["HAL"], (replies,log)
    return dict(writes=log,armed=c.armed,ok=replies[-1]["ok"])
async def immediate(executor, fn, *a):
    return fn(*a)
async def main():
    asyncio.get_running_loop().run_in_executor=immediate
    for case in ("stop","abort","estop","disarm","relink"):
        evidence[case]=await dispatch_case(case)
asyncio.run(asyncio.wait_for(main(), timeout=3))

# The gate takes the fresh frame at t=5 ms. During macro checks a different
# client finishes a frame change. Model the two publication schedules.
async def macro(rate):
    global _link, fresh, _shared_status, _COMMAND_GROUPS, _mode_ignored_seq
    global _get_source_lock, _start_guard, _cmd_blocking, _status_cycles
    global _macro_call_precheck, set_mode, macro_files, _source_claims
    stat=NS(poll=noop, task_mode=linuxcnc.MODE_MDI, interp_state=linuxcnc.INTERP_IDLE)
    _link=NS(stat=stat)
    fresh, _shared_status = (5 <= 1000/30), frame()
    _COMMAND_GROUPS=(_cmds_mdi_and_frames,)
    _source_claims, _mode_ignored_seq=[],0
    _get_source_lock = asyncio.Lock
    revision="1"*64
    macro_files=NS(NAME_RE=re.compile("abc"), revision_of=lambda _:revision,
                   build_call=lambda *a:dict(line="model"))
    seen=[]
    def _macro_call_precheck(*args):
        global _shared_status
        # At 90 ms the handler gets the result of its file checks. The reader
        # shows TCP since 50 ms. Idle cycles start at multiples of T, duration 2 ms.
        start_ms = int((90-2)*rate/1000)*1000/rate
        _shared_status=frame(int(start_ms>=50))
        seen.append(_shared_status.kins_type)
    async def _start_guard(*a): pass
    async def set_mode(mode,force):
        assert force and mode==linuxcnc.MODE_MDI
    async def _status_cycles(n):
        global _shared_status
        assert n==2
        _shared_status=frame(1)
        return True
    async def _cmd_blocking(*args,**kw):
        seen.append(_shared_status.kins_type)
    msg=dict(cmd="run_macro",name="abc",args=[],revision=revision)
    reply=await handle_command(msg,True,"operator")
    return dict(ok=reply["ok"],reason=reply.get("error"),frame_at_decision_then_call=seen)
safe_get=lambda k,d:getattr(_link.stat,k,d)
permission_reasons=cp.permission_reasons
macro_dir_state=lambda:dict(problems=[],dir="/fake")
_macro_bytes=lambda *a:(b"model",)
_macro_entry=lambda *a:dict(runnable=True,frame="machine")
_reader_is_stale=lambda:False
_reader_get=lambda k:False
_StartClaim=lambda name:NS(state="pending",serial=None)
op=lambda fn, line:line
async def compare():
    asyncio.get_running_loop().run_in_executor=immediate
    for rate in (30,5):
        evidence[f"macro_{rate}"]=await macro(rate)
asyncio.run(compare())
assert not evidence["macro_30"]["ok"] and evidence["macro_30"]["reason"]=="Machine frame only"
assert evidence["macro_5"]["ok"] and evidence["macro_5"]["frame_at_decision_then_call"]==[0,1]

# Same current inputs in each call. Only the already published kinematics differ.
_status_runtime_mod=sr
_AXIS_LETTERS="XYZABCUVW"
_sl_mapping=lambda:[dict(letter="X",joint=0)]
bounds=dict(min_position_limit=-100,max_position_limit=100)
_link=NS(stat=NS(joints=1,homed=[1],joint_position=[0],joint=[bounds],axis=[bounds],position=[101]))
for prev in (0,1):
    _shared_status=frame(prev)
    rows, beyond=_sl_status_now()
    evidence[f"sl_previous_{prev}"]=dict(classes=[r["class"] for r in rows],joint_override=beyond)
assert evidence["sl_previous_0"]["classes"]==[] and evidence["sl_previous_1"]["classes"]==["other"]

# A fresh lease id is legal even in a jog_change. Stop at _start_jogs entry.
_jog_lease_mod=jog_lease
_arm_lease_timer=noop
_link_is_current=lambda lk:lk is _link
finite_float=gu.finite_float
async def planned_wait():
    raise AssertionError("unexpected wait on stop class")
async def _start_jogs(cmd,armed,entries,lease_key):
    assert _lease_write_refusal(lease_key) is None
    return dict(reached="_start_jogs",kins_from_snapshot=_sl_kins_class())
_link=NS(stat=NS(poll=noop,task_mode=linuxcnc.MODE_MDI,interp_state=linuxcnc.INTERP_IDLE))
_COMMAND_GROUPS=(_cmds_motion_and_overrides,)
_shared_status=frame(0)
change=dict(cmd="jog_change",stop=[],axes=[dict(axis=0,vel=1)],lease=101)
_receive_jog_lease("operator",change)
evidence["change"]=asyncio.run(handle_command(change,True,"operator"))
assert evidence["change"].get("reached")=="_start_jogs"
print(json.dumps(evidence,ensure_ascii=False,indent=2))
```
