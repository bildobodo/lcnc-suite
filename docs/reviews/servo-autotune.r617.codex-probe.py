"""R617: real candidate CLI on temporary config files, and fake HAL/record state only."""
import argparse
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

CODE=Path('/tmp/r617-review/config/tuning')
sys.path[:0]=[str(CODE),str(CODE/'tests'),str(CODE/'bench')]
import drive_config as dc
import record
import record_plan as rp
import tune

# Same R616 mode/config cases, bound to this candidate; do not run the old bottom assertions.
file=Path(__file__).with_name('servo-autotune.r616.codex-probe.py')
src=file.read_text().split('\nresult =',1)[0].replace('/tmp/r616-review/config','/tmp/r617-review/config')
old={'__file__':str(file)}
exec(compile(src,'r616-functions-on-r617','exec'),old)

REPO='/home/cnc/claude-work/machine-config/milling-machine'
def xml_at(ref):
    return subprocess.check_output(['git','-C',REPO,'show',ref+':ethercat-conf.xml'],text=True)

def plain_expected(xml):
    return {name:{'%04X:%02X'%key:value for key,value in entry[2].items()} for name,entry in dc.expected(xml).items()}

def store_all_case(source, store_zero, use_report=False):
    xml=xml_at(source)
    if source=='fa7e7a6':
        xml=dc.apply(xml,{'y':{'P08.00':3100,'P08.15':105,'P08.21':500}},store_zero=True)
    before=plain_expected(xml)
    with tempfile.TemporaryDirectory(prefix='r617-config-') as out:
        target=Path(out)/'ethercat-conf.xml';target.write_text(xml)
        arg=Path(out)/'input.json'
        if use_report:
            report_path=next(Path('/home/cnc/claude-work/atb/tp7/01-drive/overlay/tune').glob('*/report.json'))
            arg.write_bytes(report_path.read_bytes())
            args=['--report',str(arg)]
        else:
            arg.write_text(json.dumps({'x':{'P08.21':500}}))
            args=['--values',str(arg)]
        with contextlib.redirect_stdout(io.StringIO()) as log:
            rc=dc.main(['apply','--xml',str(target),*args]+(['--store-zero'] if store_zero else []))
        after=plain_expected(target.read_text())
        return {'source':source,'store_zero':store_zero,'input':'actual tp7 report' if use_report else 'X values',
                'exit':rc,'before':before,'after':after,
                'removed_from_unselected':{n:{k:v for k,v in vals.items() if k not in after[n]}
                    for n,vals in before.items() if n!='JOINT0_X'},
                'messages':log.getvalue().splitlines()}

def report_admission():
    raw=next(Path('/home/cnc/claude-work/atb/tp7/01-drive/overlay/tune').glob('*/report.json'))
    base=json.loads(raw.read_text());result=[]
    with tempfile.TemporaryDirectory(prefix='r617-reports-') as out:
        for kind in ['valid','failed','running','no recommendation','ff','duplicate']:
            s=copy.deepcopy(base)
            if kind in ['failed','running']:s['status']=kind
            if kind=='no recommendation':s['verdict']['recommend']=None
            if kind=='ff':s['kind']='ff'
            p=Path(out)/'report.json';p.write_text(json.dumps(s))
            refusal=None;values=None
            try:values=dc.values_from_reports([str(p)]*(2 if kind=='duplicate' else 1))
            except dc.Refused as e:refusal=str(e)
            result.append({'case':kind,'values':values,'refusal':refusal})
    assert result[0]['values']=={'x':base['verdict']['recommend']}
    assert all(x['refusal'] for x in result[1:])
    return result

def after_restart():
    # Preserve the previous installed state on disk but model the plain servo thread after a restart.
    st={'status':'installed','site':'bench','recording':None,
        'thread_after':['atb-count','sim-x.read','motion-controller','sampler.0','sim-x.write']}
    plain=['sim-x.read','motion-controller','sim-x.write']
    snap=SimpleNamespace(threads={rp.SITES['bench'].thread:SimpleNamespace(functs=plain)})
    with patch.object(record,'load_state',return_value=st),patch.object(record.halsnap,'live',return_value=snap):
        sees_installed=tune.Recorder(lambda _:None).installed('/tmp/r617-unused') is not None
        refusal=None
        try:record.cmd_start(argparse.Namespace(out='/tmp/r617-unused',program=str(CODE/'profiles/x_standard.ngc'),hold=False,label='x'))
        except record.Refused as e:refusal=str(e)
    assert sees_installed and refusal=='servo thread changed since the install'
    return {'old_state_reports_installed':sees_installed,'new_recording_refused':refusal,
            'note':'Plain post-restart thread vs previous overlay state; no actual HAL queried or changed.'}

result={'r616_bank_timeout':[old['bench_timeout'](csp,fail) for csp in [False,True] for fail in [False,True]],
        'r616_config':old['config_cases'](),
        'store_zero_all':[store_all_case('fa7e7a6',False),store_all_case('fa7e7a6',True),
                          store_all_case('fa7e7a6',True,True),store_all_case('3864a98',True)],
        'report_admission':report_admission(),'recipe_restart':after_restart()}
assert all(not c['admitted'] for c in result['r616_bank_timeout'])
for c in result['r616_config']['cli']:
    if c['values']=={'s':{'P08.00':300}}:
        assert c['exit']==2 and not any('sdoConfig' in line for line in c['output'])
control,bad,report,csp=result['store_zero_all']
assert control['before']['JOINT1_Y']==control['after']['JOINT1_Y']
assert bad['after']['JOINT1_Y']=={'200C:0E':0}
assert report['after']['JOINT1_Y']=={'200C:0E':0}
assert csp['removed_from_unselected']['JOINT1_Y']['2008:14']==1000
print(json.dumps(result,ensure_ascii=False,indent=2))
