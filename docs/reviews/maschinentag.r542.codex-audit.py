#!/usr/bin/env python3
"""R542: read-only source audit and isolated source-fragment probes.

Not a native/LinuxCNC run. No product imports, server, or live connection.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

repo=Path('/home/cnc/lcnc-suite')
up=Path('/home/cnc/claude-work/softlimit/upstream-2.9.4')
sha=lambda b:hashlib.sha256(b).hexdigest()
def git(*args):
    return subprocess.check_output(['git','-C',str(repo),*args])
task=(up/'emctaskmain.cc').read_text()
intf=(up/'taskintf.cc').read_text()
gw=git('show','784f8ecd:lcnc-gateway/gateway.py').decode()
gesture=git('show','784f8ecd:lcnc-webui/src/jogGesture.ts').decode()

# Exact early-return path; the later successful read/copy is a fake control.
start=intf.index('int emcMotionUpdate(EMC_MOTION_STAT * stat)')
end=intf.index('    new_config = 0;',start)
read_prefix=intf[start:end]
start=task.index('// handle RCS_STAT_MSG base class members explicitly')
end=task.index('\n\t// write it',start)
status_block=task[start:end]
call='emcMotionUpdate(&emcStatus->motion);'
assert call in task
source=r'''
#include <iostream>
constexpr int RCS_DONE=1, RCS_EXEC=2, RCS_ERROR=3;
constexpr int EMC_TASK_EXEC_DONE=1, EMC_TASK_EXEC_ERROR=3, EMC_TASK_INTERP_IDLE=1;
struct EMC_MOTION_STAT {int status=RCS_DONE; double p=-.4, vel=0; bool inpos=true;};
struct Task {int command_type=0, echo_serial_number=0, execState=EMC_TASK_EXEC_DONE,
  interpState=EMC_TASK_INTERP_IDLE, status=RCS_DONE;};
struct Io {int status=RCS_DONE;};
struct All {Task task; EMC_MOTION_STAT motion; Io io; int command_type=0,echo_serial_number=40,status=RCS_DONE;};
struct Command {int type=99, serial_number=42;};
struct EmptyQueue {int len() {return 0;}} mdi_execute_queue, interp_list;
All value, *emcStatus=&value; Command command, *emcCommand=&command;
int taskPlanError=0,taskExecuteError=0,emcTaskCommand=0;
bool read_fail=true;
EMC_MOTION_STAT actual{RCS_EXEC,.2,2,false},emcmotStatus;
int usrmotReadEmcmotStatus(EMC_MOTION_STAT* out) {
 if(read_fail) return -1;
 *out=actual; return 0;
}
'''+read_prefix+r'''
 // Success control only; actual downstream copy code is not under test.
 *stat=emcmotStatus;
 return 0;
}
void cycle() {
'''+call+'\n'+status_block+r'''
}
void result(const char* name) {
 std::cout << "\"" << name << "\":{\"echo\":" << value.echo_serial_number
  << ",\"rcs_state\":" << value.status << ",\"published_position\":" << value.motion.p
  << ",\"published_velocity\":" << value.motion.vel << ",\"published_inpos\":"
  << (value.motion.inpos?"true":"false") << ",\"actual_velocity\":" << actual.vel << "}";
}
int main() {
 std::cout << "{";
 cycle(); result("read_failed"); std::cout << ",";
 read_fail=false; cycle(); result("read_succeeded_moving"); std::cout << ",";
 actual={RCS_DONE,.25,0,true}; cycle(); result("read_succeeded_stopped");
 std::cout << "}";
}
'''
with tempfile.TemporaryDirectory(prefix='r542-status-',dir='/tmp') as td:
    td=Path(td); c=td/'probe.cc'; binary=td/'probe'
    c.write_text(source)
    subprocess.run(['g++','-std=c++17','-O0',str(c),'-o',str(binary)],check=True,capture_output=True)
    result=json.loads(subprocess.check_output([str(binary)],text=True))
assert result['read_failed']['echo']==42
assert result['read_failed']['rcs_state']==1
assert result['read_failed']['published_velocity']==0
assert result['read_failed']['published_inpos'] and result['read_failed']['actual_velocity']==2
assert result['read_succeeded_moving']['rcs_state']==2
assert result['read_succeeded_moving']['published_velocity']==2
assert result['read_succeeded_stopped']['rcs_state']==1
assert result['read_succeeded_stopped']['published_velocity']==0

start=gesture.index('export function stopFor(')
end=gesture.index('\n}',start)+2
stop_for=gesture[start:end].replace('export function','function').replace(
    'g: JogGesture): JogStopCommand | null','g)').replace('g.axes[0]!','g.axes[0]')
js=stop_for+"\nconsole.log(JSON.stringify({step:stopFor({axes:[0],cont:false}),held:stopFor({axes:[0],cont:true})}));"
release=json.loads(subprocess.check_output(['node','-e',js],text=True))
assert release=={'step':None,'held':{'cmd':'jog_stop','axis':0}}

anchors={}
for name,text,needles in [
 ('taskintf.cc',intf,['int emcMotionUpdate(', 'if (0 != usrmotReadEmcmotStatus(&emcmotStatus))']),
 ('emctaskmain.cc',task,[call,'emcStatus->echo_serial_number = emcCommand->serial_number;',
                       'emcStatus->motion.status == RCS_DONE']),
 ('gateway.py',gw,['async def handle_command(', 'async with _get_cmd_lock():',
                  'async def _run_stop_job(', 'return await handle_command(job.msg, job.armed, job.conn_key)']),
 ('jogGesture.ts',gesture,['export function stopFor(', 'if (!g.cont || g.axes.length === 0 || g.end !== undefined) return null;']),
]:
    anchors[name]=[]
    for needle in needles:
        hits=[i for i,line in enumerate(text.splitlines(),1) if needle in line]
        assert hits,(name,needle)
        anchors[name].append({'needle':needle,'lines':hits})

out={
 'review':'R542','base':git('rev-parse','784f8ecd').decode().strip(),
 'plan_sha256':sha((repo/'docs/reviews/maschinentag.r542.plan-sl-v4.md').read_bytes()),
 'source_sha256':{**{n:sha((up/n).read_bytes()) for n in ['emctaskmain.cc','taskintf.cc','usrmotintf.cc']},
                  'gateway.py':sha(gw.encode()),'jogGesture.ts':sha(gesture.encode())},
 'anchors':anchors,
 'motion_update_probe':{'result':result,'read_prefix_sha256':sha(read_prefix.encode()),
    'status_block_sha256':sha(status_block.encode()),
    'scope':'Unchanged emcMotionUpdate early-return fragment, caller statement, and final task status expression; fake structs, failed read, and simplified successful-copy control. Not a complete native task executable.',
    'conclusion':'Exact new echo and DONE can coexist with retained old motion values after a failed subordinate read.'},
 'step_release_probe':{'result':release,'scope':'Copied stopFor body with TypeScript annotations erased; no browser.',
                       'conclusion':'An ordinary step release has no stop/lease-end frame.'},
 'record_truth_table':[{'motion_finished':m,'gesture_alive':g,'may_remove':m and not g}
                      for m in [False,True] for g in [False,True]],
 'lock_audit':'_run_stop_job goes through handle_command, which acquires the same _cmd_lock. Do not retain that lock across the new observation wait.',
 'limits':['No native run or live endpoint.','No product changes/imports/tests in live tree.','No SL implementation exists yet.'],
}
print(json.dumps(out,indent=2,ensure_ascii=False))
