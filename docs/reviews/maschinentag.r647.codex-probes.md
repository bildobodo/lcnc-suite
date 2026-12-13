# R647 · Gegenproben zum Plan für die Leerlaufabfrage

Prüfstand `bb6259ae`. [Ergebnisse](maschinentag.r647.codex-evidence.json) der folgenden Offline-Proben. Der Plan v2 ist noch nicht implementiert. Die Proben zeigen die Eigenschaften der Hilfsfunktionen und der bestehenden Flanke, auf die sich der Plan stützt. Sämtliche Zeitreihen sind synthetisch.

Aus dem Repository-Stamm mit Python 3.13.5 geprüft. Das Archiv enthält die Quellen der Entwicklungsbasis. Der Python-Block läuft im Archiv und importiert den LinuxCNC-Fake. Aus `gateway.py` werden nur die genannten Funktionsdefinitionen und die bestehende Schlafentscheidung ausgewertet. Die Sonde ersetzt den Schreiber durch eine Liste. Sie startet weder Gateway noch Sim.

```sh
probe_dir=$(mktemp -d)
git archive bb6259ae -- lcnc-gateway scripts | tar -x -C "$probe_dir"
sed -n '/^```python$/,/^```$/p' docs/reviews/maschinentag.r647.codex-probes.md | sed '1d;$d' > "$probe_dir/probe.py"
(cd "$probe_dir" && python3 -B probe.py) | diff -u docs/reviews/maschinentag.r647.codex-evidence.json -
```

- Für die Kompensation prüft die Sonde die im Plan genannten Funktionen einzeln. Die Gegenwerte für Achswinkel und Eoffset kommen aus einer neueren Lesung. Ein laufender Interpreter dient als Kontrolle.
- Bei `go_to_zero` entscheiden das echte Dispatcher-Gate, der Handler und `set_mode`. STAT steht in MDI auf G55. Nur der veröffentlichte Index ändert sich. Für G54 und G55 liegen unterschiedliche, feste Einträge im Testcache.
- Der Poll-Vergleich setzt die Bearbeitungszeit auf 2 ms. Der Test für `settled_window` prüft nach jedem neuen Bild, ob das erste vollständige Fenster vorliegt. Die Zeit des Lesebeginns ist relativ zum letzten aktiven Zyklus.
- Für `controller_done` sind Link, Status DONE und Interpreter idle konstant. Die ersten beiden Aufrufe haben das passende Echo. Die Gegenprobe bei 45 ms hat ein zu kleines Echo. `null` bedeutet hier, dass die Funktion noch keinen Abschluss bestätigt.

```python
import ast, asyncio, dataclasses, json, pathlib, sys
from types import SimpleNamespace as NS

sys.path[:0] = ["lcnc-gateway", "scripts"]
import fake_linuxcnc
lc = fake_linuxcnc.install()
import command_policy as cp, status_runtime as sr, gateway_util as gu
from test_support import native_cases as nc

tree = ast.parse(pathlib.Path("lcnc-gateway/gateway.py").read_text())
names = {"_controller_gate_refusal", "require_no_rotary_tilt", "_interp_idle_refusal",
         "_live_policy_state", "reject_if_auto_running", "set_mode", "_cmds_mdi_and_frames", "require_armed"}
nodes = [n for n in tree.body if getattr(n, "name", None) in names]
assert len(nodes) == len(names)
p = NS(reader_fresh=True, emc_enable_in=True, estop=False, enabled=True, homed=True,
       interp_state=lc.INTERP_IDLE, paused=False, task_mode=lc.MODE_MDI,
       axis_mask=15, rotary_at_zero=True, kins_type=0, eoffset_enabled=False,
       g5x_index=1, inpos=True, current_vel=0., homing_active=False)
stat = NS(poll=lambda: None, joints=4, homed=[1]*4, joint=[dict(homing=0)]*4,
          enabled=True, estop=False, interp_state=lc.INTERP_IDLE, paused=False,
          task_mode=lc.MODE_MDI, inpos=True, current_vel=0., g5x_index=1,
          axis_mask=15, actual_position=[0., 0., 0., 5., 0., 0., 0., 0., 0.])
conn = NS(stat=stat)
stamps = {1:dict(kins=0, a=10), 2:dict(kins=0, a=20)}
writes = []
async def capture(c, line, **kw):
    assert c is conn and "admit" not in kw
    writes.append(line)
env = dict(linuxcnc=lc, _shared_status=p, link=lambda:conn,
           _policy_state_from_payload=sr.policy_state_from_payload, _unacked_trip=None,
           _kins_is_switchable=lambda:True, _twp_capable=lambda:True, _identity_first=lambda:False,
           _coord_without_homing=lambda:False, _spindle_before_homing=lambda:False,
           _joint_jog_facts=lambda:{"enabled":False},
           safe_get=lambda k,d:getattr(stat,k,d), _status_runtime_mod=sr,
           _dc_replace=dataclasses.replace, motion_still_of=cp.motion_still_of,
           gate_refusal=cp.gate_refusal, _trace=NS(emit=lambda *a,**k:None),
           get_machine_units=lambda:"mm", finite_int=lambda n,**kw:int(n),
           _prov_cache=stamps, goto_zero_plan=cp.goto_zero_plan, _active_jogs={},
           _jog_stop_failed={}, _link_is_current=lambda c:c is conn, op=lambda fn,line:line,
           _cmd_blocking=capture, MACHINE_BUSY="busy", STATE_UNKNOWN="unknown")
exec(compile("from __future__ import annotations\n" + ast.unparse(ast.Module(nodes, [])),
             "gateway-subset", "exec"), env)
policy = env["_live_policy_state"]
gate = env["_controller_gate_refusal"]
assert env["require_no_rotary_tilt"]() is None and gate("ready", True) is None
assert sr.rotary_at_zero(stat.actual_position, stat.axis_mask) is False
assert gate("probe", True) is None
actual = dataclasses.replace(policy(True), eoffset_enabled=sr.eoffset_state(1, True, 15))
assert cp.gate_refusal("probe", actual)
assert cp.gate_refusal("probe", dataclasses.replace(policy(True), eoffset_enabled=None))
assert cp.gate_refusal("machineFrame", policy(True)) is None
tcp = dataclasses.replace(policy(True), kins_type=1)
assert cp.gate_refusal("machineFrame", tcp) and env["_interp_idle_refusal"]() is None
stat.inpos, stat.current_vel = False, 1.
assert gate("ready", True) is None and gate("probe", True) is None
stat.inpos, stat.current_vel = True, 0.
stat.interp_state = lc.INTERP_READING
assert gate("ready", True) and gate("probe", True) and env["_interp_idle_refusal"]()
stat.interp_state = lc.INTERP_IDLE
stat.actual_position[3] = 0.
stat.g5x_index = 2
for p.g5x_index in (1, 2):
    assert cp.check_command("go_to_zero", policy(True)) is None
    assert asyncio.run(env["_cmds_mdi_and_frames"]("go_to_zero", {}, True, None))["ok"]
assert len(writes) == 2 and writes[0] != writes[1]
evidence = dict(commit="bb6259ae8a92476299f00d748736cf3f7736a571",
    policy=dict(tilt_snapshot_allowed=True, current_rotary_at_zero=False,
        probe_snapshot_allowed=True, probe_current_refusal=cp.gate_refusal("probe", actual),
        tcp_machine_frame_refusal=cp.gate_refusal("machineFrame", tcp),
        idle_interpreter_with_motion_allowed=["ready","probe"],
        reading_refused_by=["ready","probe","_interp_idle_refusal"]),
    go_to_zero=dict(controller_g5x_index=2, published_indices=[1,2], captured_lines=writes))

paused = sr.interp_terms(lc.INTERP_IDLE, True)
assert paused["is_idle"] and paused["is_paused"]
assert cp.check_command("cycle_resume", dataclasses.replace(policy(True), **paused)) is None
evidence["paused_terms"] = paused

# Exercise the existing edge exactly once, with a 2 ms poll and virtual sleep.
source = pathlib.Path("lcnc-gateway/gateway.py").read_text().splitlines()
edge = next(n for n in ast.walk(tree) if isinstance(n, ast.If)
            and ast.unparse(n.test) == "_ADAPTIVE_POLL_ENABLED" and n.lineno == 2718)
sleeps = []
async def sleep(s):
    sleeps.append(s)
env.update(_ADAPTIVE_POLL_ENABLED=True, _reader_is_stale=lambda:False,
           _poll_is_active=lambda *_:True, _IDLE_POLL_HZ=5, POLL_HZ=30, asyncio=NS(sleep=sleep))
exec("async def edge_once(_was_active, elapsed):\n    for _ in range(1):\n" +
     "\n".join(source[edge.lineno-1:2729]), env)
for previous in (False, True):
    asyncio.run(env["edge_once"](previous, 0.002))
    if not previous:
        assert not sleeps
assert len(sleeps)==1 and abs(sleeps[0]+.002-1/30)<1e-9
evidence["modeled_cycle_ms"] = {"duration":2, "idle_to_active":2,
                                "active_to_active":round(2+sleeps[0]*1000,4)}

st = dict(joint_pos=[0.,0.,0.], comp_grid_version=1, eoffset_z=0.001,
          eoffset_enabled=True, comp_method=0)
def first_window(times, start=0):
    frames = []
    for t in times:
        if t <= start:
            continue
        frames.append((t,st))
        w = nc.settled_window(frames,lambda s:s["eoffset_enabled"] and s["comp_method"]==0)
        if w:
            return [round(w[k],4) for k in ("t_from","t_to")]
idle = [i*.201 for i in range(1,110)]
hold = [i/30 for i in range(1,61)] + [2+t for t in idle]
win = dict(idle_201ms=first_window(idle), hold_2s=first_window(hold),
           hold_2s_read_from_1_4s=first_window(hold,1.4),
           hold_2s_read_from_1_6s=first_window(hold,1.6))
assert not win["idle_201ms"] and win["hold_2s"] and win["hold_2s_read_from_1_4s"]
assert not win["hold_2s_read_from_1_6s"]
evidence["synthetic_settled_windows_s"] = win

obs = dict(state="sent", sent_t=.012, serial=3, link_seq=1)
def proof(t,echo=3):
    fields = dict(echo=echo, state=gu.CONTROLLER_RCS_DONE, interp_state=lc.INTERP_IDLE)
    return gu.controller_done(fields, obs, t, 1, .1)[0]
outcomes = [proof(.011), proof(.045), proof(.045,2)]
assert outcomes == [None,"done",None]
evidence["synthetic_claim_ms"] = dict(write_end=10, sent_t=12, serial=3,
    polls=[11,45], echo=[3,3], outcomes=outcomes[:2], alternate_echo_2_at_45=outcomes[2])
hooks = sorted(n.lineno for n in ast.walk(tree) if isinstance(n,ast.Call)
               and isinstance(n.func,ast.Attribute) and n.func.attr=="run_in_executor"
               and any(isinstance(a,ast.Name) and a.id=="_hal_send" for a in n.args))
assert hooks == [12971,12980,12991]
evidence["hal_send_executor_lines"] = hooks
calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
evidence["nml"] = {
    "cmd_blocking_calls":sum(ast.unparse(n.func) == "_cmd_blocking" for n in calls),
    "binding_invoke":[n.lineno for n in calls if ast.unparse(n.func)=="getattr(conn.cmd, command.name)"]}
evidence["reader"] = {n.args[0].value:n.lineno for n in calls if ast.unparse(n.func)=="_reader_request"}
print(json.dumps(evidence, ensure_ascii=False, indent=2))
```
