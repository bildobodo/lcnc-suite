# R649 · Gegenproben zu Plan v2.2

[Ergebnisse](maschinentag.r649.codex-evidence.json) aus `bb6259ae` mit Python 3.13.5. Der Plan an `ca9b321a` enthält noch keinen Produktcode. Die Sonde lädt ausgewählte Funktionen der Basis, die echte Policy und die Lease-Tabelle. Nur in der Speicherkopie ergänzt sie die Zulassung vor `handle_command`, die Prüfung unter der Sperre beim Methodenwechsel und die zweite Rahmenprüfung beim Makro. Ein Gateway wird nie gestartet. Alle Schreibziele sind Attrappen.

```sh
probe_dir=$(mktemp -d)
git archive bb6259ae -- lcnc-gateway | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r649.codex-probes.md | sed '1d;$d' > "$probe_dir/probe.py"
(cd "$probe_dir" && python3 -B probe.py) | diff -u docs/reviews/maschinentag.r649.codex-evidence.json -
```

**Aussagebereich.** Die Sonde prüft erreichbare Reihenfolgen für die ausgewählten Pfade. Die Uhrzeiten sind gesetzte Testwerte. Die beiden Sekunden im `wait_for` begrenzen nur den Testlauf. Die Events ersetzen Publikation und Weckruf. Abfragen von Client-FIFO und Sperre modellieren die im Plan genannten Prüfpunkte. Der Executor führt Testfunktionen direkt aus. Keine Last- oder Latenzmessung.

- **`already` bis `guard`.** Ein Disarm desselben Clients steht schon an, kommt beim Warten auf das Bild oder erst beim Warten auf die Sperre. `lost_arm` entzieht die Freigabe direkt. Nur `guard` prüft zusätzlich unter der Sperre auf einen wartenden Stopp oder ein Disarm. `HAL` bedeutet Eintritt in die Attrappe. Die Sonde endet jeweils mit der Antwort auf den Methodenwechsel.
- **`long`, `failure`, `baseline`.** Die erste Anforderung wartet auf eine passende Publikation. Der zweite Client prüft `set_compensation_method` nach der nächsten Schlafentscheidung. Die Sollrate folgt dem Nachlauf. Im langen Zyklus wechselt das Eoffset-Bit bei 220 ms, im Fehlerfall und seinem 30-Hz-Vergleich bei 50 ms. Der Fehler verwirft den Zyklus vor Veröffentlichung, der Link bleibt erhalten. Die Vergleichsreihe verwendet dieselbe fehlgeschlagene Abfrage bei 200 ms. `current_refusal` ist die echte Policy-Antwort mit aktualisiertem Bit. Der erste Wartende wird nach der zweiten Entscheidung abgeräumt.
- **`change_first`, `end_first`.** Die Eingaben entsprechen der Stick-Umkehr aus `useGamepad.ts`. Das vom Browser nach einer Ablehnung gesendete Lease-Ende wird vor oder nach der Bearbeitung der Umkehr eingelesen. Die Stoppseite und die Prüfung der Lease laufen mit der Basis. `start_entries` endet am Eingang von `_start_jogs`. Alle späteren Prüfungen und eine tatsächliche Bewegung liegen außerhalb der Probe.
- **`old_timeline`, `late_frame`, `expired`, `pinned_rate`.** Der Handler beginnt bei 5 ms mit einem passenden Bild. Die erste Veröffentlichung benötigt 2 ms, die folgenden je 8 ms. Für die kurze Vorprüfung bis 90 ms wechselt der Reader bei 50 bzw. 95 ms. Für die lange bis 2100 ms wechselt er bei 2050 ms. Der Vergleich hält die volle Rate bis zur Entscheidung. Die zwei Veröffentlichungen nach dem Moduswechsel zeigen jeweils TCP. `poll_ms_then_calls` enthält den Zyklusbeginn der ersten Rahmenentscheidung und danach alle erreichten Schreibattrappen. Die vorgeschalteten Prüfungen gelingen ohne Schreibung.

```python
from __future__ import annotations
import ast, asyncio, contextlib, contextvars, json, os, re, sys, time
from pathlib import Path
from types import SimpleNamespace as NS
from dataclasses import dataclass
sys.path.insert(0, "lcnc-gateway")
import fake_linuxcnc
linuxcnc = fake_linuxcnc.install()
import command_policy as cp, status_runtime as sr, gateway_util as gu, jog_lease

source = Path("lcnc-gateway/gateway.py").read_text()
tree = ast.parse(source)
import hmac
names = set("""handle_command _handle_command_impl _cmds_files_and_probing _execute_client_command
_get_cmd_lock _pinned_link _Pin current_link link NotConnected _req_echo _live_policy_state
_compensation_reply require_armed _cmds_motion_and_overrides _cmds_mdi_and_frames _writer_refusal
reject_if_auto_running _receive_jog_lease _lease_key _lease_write_refusal _stop_owned_axes _jog_row_owner""".split())
nodes = [n for n in tree.body if getattr(n,"name",None) in names]
assert len(nodes) == len(names)
def insert_before(line,code):
    for n in ast.walk(ast.Module(nodes,[])):
        body=getattr(n,"body",None)
        if isinstance(body,list):
            for i,item in enumerate(body):
                if item.lineno==line:
                    body[i:i]=ast.parse(code).body
                    return
    raise AssertionError(line)

# Planned additions, only for the paths exercised here.
insert_before(17952, """
if msg["cmd"] not in _WS_STOP_CMDS and COMMAND_GATES[msg["cmd"]] not in STATELESS_GATES:
    if not await outside(client):
        _client_reply(client,dict(ok=False,error="superseded"))
        return
""")
insert_before(13630, """
if cmd=="set_compensation_method":
    why=under_lock(conn_key)
    if why:
        return dict(ok=False,error=why)
""")
insert_before(11868, """
if entry["frame"]=="machine":
    why=permission_reasons(_live_policy_state(armed)).get("machineFrame")
    if why:
        claim.state="unsent"
        return dict(ok=False,error=why)
""")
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
evidence = {"basis":"bb6259ae", "kind":"offline v2.2 model"}

NOT_ARMED, CONN_UNKNOWN = cp.NOT_ARMED, "unknown"
_active_jogs, _shutting_down = {},False
_auto_running = lambda:False
_jog_leases = jog_lease.LeaseTable()
def _hal_send(msg):
    log.append("HAL")
    return True
def _client_reply(c, msg):
    replies.append(msg)
_UNHANDLED = object()
_COMMAND_GROUPS = (_cmds_files_and_probing, _cmds_motion_and_overrides)
async def immediate(executor, fn, *a):
    return fn(*a)
def client(key):
    return NS(conn_key=key, armed=True, cmd_queue=asyncio.Queue())
def queued_stop(c):
    return any(m["cmd"] in _WS_STOP_CMDS or (m["cmd"]=="arm" and m.get("armed") is not True)
               for m,_,_ in c.cmd_queue._queue)
T = 1000/30
def needs_image(last_sleep, taken, image):
    return last_sleep>T and image<taken-T

async def outside(c):
    global hold_until
    request_ms=taken
    hold_until=max(hold_until, request_ms+2000)
    if needs_image(last_sleep, request_ms, image):
        if queued_stop(c): return False
        waiting.set()
        await resume.wait()
        if queued_stop(c): return False
        assert image >= request_ms-T
    assert current_link() is initial is published_link
    return True
def under_lock(key):
    assert _get_cmd_lock().locked()
    assert current_link() is initial is published_link
    why=_writer_refusal(key)
    pending=queued_stop(_clients[1])
    checks.append(dict(writer_refusal=why,queued=pending))
    if guard and pending: return "superseded"
    if needs_image(last_sleep,taken,image): return "stale"
    return why

async def disarm(case):
    global _clients, _shared_status, _link, initial, published_link, image, last_sleep
    global log, replies, checks, hold_until, taken, waiting, resume, guard
    log,replies,checks=[],[],[]
    _link=initial=published_link=object()
    _shared_status=frame()
    _clients={1:client("operator")}
    c=_clients[1]
    hold_until,image,last_sleep,taken=0,0,198,140
    waiting,resume=asyncio.Event(),asyncio.Event()
    guard=case=="guard"
    msg=dict(cmd="set_compensation_method",method=1)
    def enqueue():
        c.cmd_queue.put_nowait((dict(cmd="arm",armed=False),time.monotonic(),None))
    async with _get_cmd_lock():
        if case=="already": enqueue()
        task=asyncio.create_task(_execute_client_command(1,c,None,msg))
        if case!="already":
            await waiting.wait()
            if case=="during_image": enqueue()
            image,last_sleep=141,T-2
            _shared_status=frame()
            resume.set()
            await asyncio.sleep(0)
            if case not in ("during_image",):
                assert not task.done() and not checks
                if case=="lost_arm": c.armed=False
                else: enqueue()
    await task
    assert (log==["HAL"]) == (case=="during_lock")
    assert replies[-1]["ok"] == (case=="during_lock")
    return dict(checks=checks,writes=log,ok=replies[-1]["ok"])


async def crossover(case):
    global _link, initial, published_link, _clients, _shared_status, image, last_sleep, taken
    global log, replies, checks, hold_until, guard, waiting, resume
    _link=initial=published_link=object()
    _clients={1:client("second"),2:client("first")}
    log,replies,checks=[],[],[]
    guard=False
    start=200
    # Idle sleep was selected at t=2. First command arrives mid-poll.
    first,end,success,field_change=(240,248,True,220) if case=="long" else (201,202,False,50)
    msg=dict(cmd="set_compensation_method",method=1)
    taken,last_sleep,image,hold_until=first,198,0,0
    _shared_status=frame()
    first_task=None
    if case!="baseline":
        waiting,resume=asyncio.Event(),asyncio.Event()
        first_task=asyncio.create_task(_execute_client_command(2,_clients[2],None,msg))
        await waiting.wait()
    else:
        # Full-rate comparison. No first waiter required.
        hold_until=first+2000
    # The hold makes the next selected sleep short, also on a single failure.
    assert hold_until>end
    last_sleep=max(0,T-(end-start))
    image=start if success else 0
    if first_task is not None:
        assert image<first-T and not first_task.done()
    taken=end+1
    if case=="baseline":
        # Same failed attempt at t=200, previous publication on the 30-Hz schedule.
        image=start-T
    _shared_status=frame()
    _shared_status.eoffset_enabled=image>=field_change
    delayed=needs_image(last_sleep,taken,image)
    assert not delayed
    await _execute_client_command(1,_clients[1],None,msg)
    if first_task is not None:
        assert not first_task.done()
        first_task.cancel()
        await asyncio.gather(first_task,return_exceptions=True)
    _shared_status.eoffset_enabled=True
    now=cp.check_command("set_compensation_method",_live_policy_state(True))
    assert now and bool(log)==(case!="baseline")
    return dict(first_waiting_at_end=first_task is not None,
                second_ms=taken,image_ms=round(image,1),wait=delayed,
                last_sleep_ms=round(last_sleep,1),writes=log,current_refusal=now)


_jog_lease_mod=jog_lease
_arm_lease_timer=noop
_link_is_current=lambda lk:lk is _link
finite_float=gu.finite_float
JOG_LEASE_DEAD="dead"
_lease_refused=lambda why:dict(ok=False,error=why)
async def _start_jogs(cmd,armed,entries,lease_key):
    assert _lease_write_refusal(lease_key) is None
    log.append([cmd,entries[0][1]])
    return dict(ok=True)

async def reversal(end_before_change):
    global _link,initial,published_link,_shared_status,_clients,log,replies,taken,image,last_sleep
    global waiting,resume,hold_until
    _link=initial=published_link=NS(stat=NS(poll=noop,task_mode=linuxcnc.MODE_MDI,interp_state=linuxcnc.INTERP_IDLE))
    _clients={1:client("operator")}
    c=_clients[1]
    _shared_status=frame()
    hold_until,image,last_sleep,taken=0,0,198,140
    log,replies=[],[]
    waiting,resume=asyncio.Event(),asyncio.Event()
    lease=102 if end_before_change else 101
    start=dict(cmd="jog_cont",via="gamepad",axis=0,vel=1,lease=lease)
    change=dict(cmd="jog_change",via="gamepad",stop=[0],axes=[dict(axis=0,vel=-1)],lease=lease)
    end=dict(cmd="jog_lease_end",lease=lease)
    _receive_jog_lease(c.conn_key,start)
    task=asyncio.create_task(_execute_client_command(1,c,None,start))
    await waiting.wait()
    _receive_jog_lease(c.conn_key,change)
    c.cmd_queue.put_nowait((change,time.monotonic(),None))
    resume.set()
    await task
    assert not replies[0]["ok"] and not log
    if end_before_change: _receive_jog_lease(c.conn_key,end)
    await _execute_client_command(1,c,None,(await c.cmd_queue.get())[0])
    assert bool(log)!=end_before_change and bool(replies[-1]["ok"])==bool(log),(log,replies)
    if end_before_change: assert replies[-1]["error"]=="dead"
    if not end_before_change: _receive_jog_lease(c.conn_key,end)
    return dict(first_ok=replies[0]["ok"],change_ok=replies[-1]["ok"],start_entries=log)

async def macro(early=False,keep_active=False,late=False):
    global _link, _shared_status, _COMMAND_GROUPS, _mode_ignored_seq
    global _get_source_lock, _start_guard, _cmd_blocking, _status_cycles
    global _macro_call_precheck, set_mode, macro_files, _source_claims
    stat=NS(poll=noop, task_mode=linuxcnc.MODE_MDI, interp_state=linuxcnc.INTERP_IDLE)
    _link=NS(stat=stat)
    _shared_status = frame()
    _COMMAND_GROUPS=(_cmds_mdi_and_frames,)
    _source_claims, _mode_ignored_seq=[],0
    _get_source_lock = asyncio.Lock
    revision="1"*64
    macro_files=NS(NAME_RE=re.compile("abc"), revision_of=lambda _:revision,
                   build_call=lambda *a:dict(line="model"))
    seen=[]
    def _macro_call_precheck(*args):
        global _shared_status
        # First image at 2 ms, admission at 5 ms. Subsequent polls take 8 ms.
        # Last forced 30 Hz poll starts at 2000 ms and ends after the 2005 ms expiry.
        ready=90 if early else 2100
        change=(95 if late else 50) if early else 2050
        start_ms=0.
        while True:
            published=start_ms+(2 if start_ms==0 else 8)
            step=T if keep_active or published<2005 else 200
            if start_ms+step+8>ready: break
            start_ms+=step
        _shared_status=frame(int(start_ms>=change))
        seen.append(round(start_ms,1))
    async def _start_guard(*a): pass
    async def set_mode(mode,force):
        assert force and mode==linuxcnc.MODE_MDI
        seen.append('force_MDI')
    async def _status_cycles(n):
        global _shared_status
        assert n==2
        _shared_status=frame(1)
        return True
    async def _cmd_blocking(*args,**kw):
        seen.append('macro_call')
    msg=dict(cmd="run_macro",name="abc",args=[],revision=revision)
    reply=await handle_command(msg,True,"operator")
    return dict(ok=reply["ok"],reason=reply.get("error"),poll_ms_then_calls=seen)
safe_get=lambda k,d:getattr(_link.stat,k,d)
permission_reasons=cp.permission_reasons
macro_dir_state=lambda:dict(problems=[],dir="/fake")
_macro_bytes=lambda *a:(b"model",)
_macro_entry=lambda *a:dict(runnable=True,frame="machine")
_reader_is_stale=lambda:False
_reader_get=lambda k:False
_StartClaim=lambda name:NS(state="pending",serial=None)
op=lambda fn, line:line
async def main():
    asyncio.get_running_loop().run_in_executor=immediate
    for case in ("already","during_image","during_lock","lost_arm","guard"):
        evidence[case]=await disarm(case)
    for case in ("long","failure","baseline"):
        evidence[case]=await crossover(case)
    evidence["change_first"]=await reversal(False)
    evidence["end_first"]=await reversal(True)
    for name,args in (("old_timeline",dict(early=True)),("late_frame",dict(early=True,late=True)),
                      ("expired",{}),("pinned_rate",dict(keep_active=True))):
        reply=await macro(**args)
        assert reply["reason"]=="Machine frame only" and "macro_call" not in reply["poll_ms_then_calls"]
        assert ("force_MDI" in reply["poll_ms_then_calls"]) == (name in ("expired","late_frame"))
        evidence[name]=reply
asyncio.run(asyncio.wait_for(main(),timeout=2))
print(json.dumps(evidence,ensure_ascii=False,indent=2))
```
