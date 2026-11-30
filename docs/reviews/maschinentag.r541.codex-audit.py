#!/usr/bin/env python3
"""R541 plan audit. No gateway import, live endpoint, or native motion.

Compiles two unchanged upstream binding functions in a small fake-channel
harness. The other traces are countermodels to the proposed contract only.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

repo = Path('/home/cnc/lcnc-suite')
up = Path('/home/cnc/claude-work/softlimit/upstream-2.9.4')
sha = lambda b: hashlib.sha256(b).hexdigest()
def git(*args):
    return subprocess.check_output(['git', '-C', str(repo), *args])
gateway = git('show', '784f8ecd:lcnc-gateway/gateway.py').decode()
binding = (up/'emcmodule.cc').read_text()
start = binding.index('#define EMC_COMMAND_TIMEOUT')
end = binding.index('static const char *get_nmlfile', start)
functions = binding[start:end]
assert 'emcSendCommand(s, abort);' in binding
assert functions.index('if (s->c->write(&cmd))') < functions.index('s->serial = cmd.serial_number;')
prefix = r'''
#include <cmath>
#include <iostream>
constexpr int EMC_STAT_TYPE=1, RCS_DONE=1, RCS_ERROR=3;
struct RCS_CMD_MSG { int serial_number; };
struct EMC_STAT { int echo_serial_number=40; int status=RCS_DONE; };
struct FakeCommand { int write(RCS_CMD_MSG*) { return -1; } };
struct FakeStatus { EMC_STAT value; int peek() { return EMC_STAT_TYPE; }
  void* get_address() { return &value; } };
struct pyCommandChannel { FakeCommand* c; FakeStatus* s; int serial; };
double etime() { return 0; }
void esleep(double) {}
'''
suffix = r'''
int main() {
 FakeCommand c; FakeStatus status; pyCommandChannel channel{&c,&status,40};
 RCS_CMD_MSG attempted{41};
 int sent=emcSendCommand(&channel, attempted);
 int complete=emcWaitCommandComplete(&channel, .1);
 std::cout << "{\"send_rc\":" << sent << ",\"serial_after\":" << channel.serial
           << ",\"wait_complete_rc\":" << complete << "}";
}
'''
with tempfile.TemporaryDirectory(prefix='r541-binding-', dir='/tmp') as td:
    td=Path(td); c=td/'probe.cc'; binary=td/'probe'
    c.write_text(prefix+functions+suffix)
    subprocess.run(['g++','-std=c++17','-O0',str(c),'-o',str(binary)],check=True,capture_output=True)
    result=json.loads(subprocess.check_output([str(binary)],text=True))
assert result == {'send_rc':-1,'serial_after':40,'wait_complete_rc':1}

samples=[{'elapsed_ms':t,'echo':41,'status':'DONE','p':-.4,'inpos':True,
          'current_vel':0,'controller_advances_since_echo':0} for t in range(0,121,20)]
dropped=next(s['elapsed_ms'] for s in samples if s['elapsed_ms']>=100
             and s['echo']==41 and s['status']=='DONE' and s['p']==-.4
             and s['inpos'] and abs(s['current_vel'])<=.001)
assert dropped==100 and all(s['controller_advances_since_echo']==0 for s in samples)

anchors={}
for name, text, needles in [
 ('gateway.py',gateway,['if began is not None:', 'getattr(conn.cmd, command.name)(*args)',
                      '_coord_write_ended(conn, getattr(conn.cmd, "serial", None), command.name)',
                      'if written is not None:']),
 ('command.c',(up/'command.c').read_text(),['emcmotStatus->commandNumEcho = emcmotCommand->commandNum;',
                                         'emcmotStatus->tail = emcmotStatus->head;']),
 ('control.c',(up/'control.c').read_text(),['get_pos_cmds(period);','update_status();','emcmotStatus->heartbeat++;']),
]:
    anchors[name]=[]
    for needle in needles:
        hits=[i for i,line in enumerate(text.splitlines(),1) if needle in line]
        assert hits,(name,needle)
        anchors[name].append({'needle':needle,'lines':hits})

plans=['maschinentag.r539.plan-sl-v1.md','maschinentag.r540.plan-sl-v2.md','maschinentag.r541.plan-sl-v3.md']
out={
 'review':'R541','base':git('rev-parse','784f8ecd').decode().strip(),
 'plan_sha256':{n:sha((repo/'docs/reviews'/n).read_bytes()) for n in plans},
 'source_sha256':{'gateway.py':sha(gateway.encode()),**{n:sha((up/n).read_bytes()) for n in
                  ['emcmodule.cc','usrmotintf.cc','command.c','control.c','simple_tp.h']}},
 'anchors':anchors,
 'binding_probe':{'result':result,'functions_sha256':sha(functions.encode()),
    'scope':'Actual emcSendCommand and emcWaitCommandComplete from v2.9.4, fake NML write failure and prior DONE status; no actual NML/controller.',
    'conclusion':'Capturing serial only after send can capture the previous command; jog ignores the send return code.'},
 'persistence_countermodel':{'samples':samples,'v3_dropped_at_ms':dropped,
    'next_event':{'elapsed_ms':150,'controller_advances_since_echo':1,'motion':'first movement begins'},
    'scope':'Permitted ordering between command-handler publication and controller progress, not a measured native stall.'},
 'creation_countermodel':{'events':['final admission succeeds','motion command reaches channel',
    'post-send observer raises before written callback','written callback not reached'],
    'v3_record_exists':False,'required':'unknown-outcome reservation must survive and close starts'},
 'gesture_countermodel':{'events':['held gesture alive','motion reaches T','motion record removed',
    'same-lease speed update'], 'required':'spent gesture/lease latch must still absorb/refuse update'},
 'limits':['No product test or import in live tree.','No live/native run.',
           'No SL implementation exists; all other sequences are plan countermodels.'],
}
print(json.dumps(out,indent=2,ensure_ascii=False))
