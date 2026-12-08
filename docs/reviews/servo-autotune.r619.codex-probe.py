"""R619: R617 CLI cases plus independent XML assertions, temporary files only."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET

oldfile=Path(__file__).with_name('servo-autotune.r617.codex-probe.py')
src=oldfile.read_text().split('\nresult=',1)[0].replace('/tmp/r617-review/config','/tmp/r619-review/config')
old={'__file__':str(oldfile)}
exec(compile(src,'r617-functions-on-r619','exec'),old)
dc=old['dc']

def xml_values(text):
    out={}
    for sl in ET.fromstring(text).iter('slave'):
        vals=[]
        for sc in sl.findall('sdoConfig'):
            k=(int(sc.get('idx'),16),int(sc.get('subIdx'),16))
            v=int.from_bytes(bytes.fromhex(sc.find('sdoDataRaw').get('data')),'little')
            vals.append((k,v))
        if sl.get('name') in dc.SLAVE_OF_AXIS.values():out[sl.get('name')]=vals
    return out

def printable(values):
    return {name:[{'address':'%04X:%02X'%key,'value':value} for key,value in items] for name,items in values.items()}

def cli(text, values, store):
    with tempfile.TemporaryDirectory(prefix='r619-xml-') as d:
        p=Path(d)/'ethercat-conf.xml';p.write_text(text)
        v=Path(d)/'values.json';v.write_text(json.dumps(values))
        with contextlib.redirect_stdout(io.StringIO()) as log:
            rc=dc.main(['apply','--xml',str(p),'--values',str(v)]+(['--store-zero'] if store else []))
        return rc,p.read_text(),log.getvalue()

old_cases=[old['store_all_case']('fa7e7a6',s,r) for s,r in [(False,False),(True,False),(True,True)]]
old_cases.append(old['store_all_case']('3864a98',True))
for c in old_cases:
    assert c['exit']==0
    assert not any(c['removed_from_unselected'].values())
    for n,prior in c['before'].items():
        if n!='JOINT0_X':
            assert all(c['after'][n][k]==v for k,v in prior.items())

text=old['xml_at']('c4f814f')
initial=dc.apply(text,{'x':{'P08.00':3100,'P08.15':105,'P08.21':500},
                     'y':{'P08.00':3200,'P08.15':110,'P08.21':600},
                     'z':{'P08.00':3300,'P08.15':115,'P08.21':700}},store_zero=True)
patches=[]
for store in (False,True):
    rc,result,log=cli(initial,{'x':{'P08.15':120}},store)
    assert rc==0
    before=xml_values(initial);after=xml_values(result)
    expected={n:list(v) for n,v in before.items()}
    expected['JOINT0_X']=[(k,120 if k==(0x2008,0x10) else v) for k,v in expected['JOINT0_X']]
    if store and not expected['SPINDLE0']:expected['SPINDLE0']=[((0x2005,3),0)]
    assert after==expected
    rc2,again,_=cli(result,{'x':{'P08.15':120}},store)
    assert rc2==0 and again==result
    for n,vs in after.items():
        if vs:
            assert vs[0][0]==((0x2005,3) if n=='SPINDLE0' else (0x200C,0x0E))
            assert len(vs)==len(dict(vs))
    patches.append({'store_zero':store,'before':printable(before),'after':printable(after),'repeat_byte_identical':True})

# Late insertion and an existing switch after the gains: only the switch moves.
late=dc.apply(text,{'y':{'P08.00':3100,'P08.15':105}})
rc,late_result,_=cli(late,{'x':{'P08.21':500}},True)
assert rc==0 and xml_values(late_result)['JOINT1_Y']==[((0x200C,0x0E),0),((0x2008,1),3100),((0x2008,0x10),105)]
late_switch=late.replace(dc.MARK_END,dc.entry_line(*dc.entries({},'lce')[0])+'\n      '+dc.MARK_END,1)
rc,moved,_=cli(late_switch,{'y':{'P08.15':120}},False)
assert rc==0 and xml_values(moved)['JOINT1_Y']==[((0x200C,0x0E),0),((0x2008,1),3100),((0x2008,0x10),120)]

# Refused duplicate/unreadable old entries must leave the CLI target byte-identical.
line=next(ln for ln in initial.splitlines() if 'idx="2008" subIdx="01"' in ln)
refused=[]
for label,bad in [('duplicate',initial.replace(line,line+'\n'+line,1)),('unreadable',initial.replace(line,line+'\n      <foo/>',1))]:
    rc,after,log=cli(bad,{'x':{'P08.15':120}},True)
    assert rc==2 and after==bad
    refused.append({'case':label,'exit':rc,'unchanged':after==bad,'message':log.strip()})

# CSP: selected X and unselected Y/Z keep their velocity feed-forward.
csp=old['xml_at']('3864a98')
rc,csp_after,_=cli(csp,{'x':{'P08.02':780}},True)
assert rc==0
cv=xml_values(csp_after)
for n in ['JOINT0_X','JOINT1_Y','JOINT2_Z']:
    assert dict(cv[n])[(0x2008,0x14)]==1000 and cv[n][0]==((0x200C,0x0E),0)
assert dict(cv['JOINT0_X'])[(0x2008,3)]==780
assert cv['SPINDLE0']==[((0x2005,3),0)]
recipe=(Path('/tmp/r619-review/config/tuning/MASCHINENTAG.md')).read_text()
assert 'Nach JEDEM LinuxCNC-Start' in recipe and '--out $R' in recipe and 'ln -sfn $R ~/atb-runs/current' in recipe
assert 'Neustart, Overlay neu' in recipe
result={'repeated_R617_cases':old_cases,'partial_updates':patches,
        'late_switch_added_first':printable(xml_values(late_result)),
        'existing_switch_moved_first':printable(xml_values(moved)),
        'refused_input_is_unchanged':refused,'csp_partial_update':printable(cv),
        'report_admission':old['report_admission'](),
        'restart_rule':'Explicit after every LinuxCNC start, before FF2 and on both CSV/CSP directions; new run folder and current updated. Read against record.py, no live invocation.'}
print(json.dumps(result,ensure_ascii=False,indent=2))
