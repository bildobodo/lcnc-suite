"""R562: synthetic inputs to the existing pure visible_page evaluator.
No browser, gateway, LinuxCNC, lock mutation, or live measurement.
"""
from pathlib import Path
import importlib.util,json,copy
root=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location('checks_report',root/'docs/reviews/maschinentag.checks-natives.checks_report.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
phase={'wall_entry':100000,'wall_exit':120000}
def rows(start=99000,age=10,page='operator',busy=True):
 return [{'win_start':t,'win_end':t+3000,'win_ms':3000,'vis':'visible','vis_changes':0,
          'age_h':{str(age):90},'age_max_ms':age,'frames':90,'raf_ticks':180,'renders':180,
          'cid':page,'page':page,'sweep_busy':busy,'sweep_pct':30 if busy else None}
         for t in range(start,start+24000,3000)]
def result(data):return m.visible_page(phase,data,[],[])
out={'candidate':'180c3938','kind':'synthetic evaluator counterexamples, not measured runs'}
out['control']=result(rows())
out['no_check_running']=result(rows(busy=False))
out['another_page_only']=result(rows(page='another-tab',busy=False))
# A Mac clock ahead by 60 seconds: old/light Mac windows have the numeric
# timestamps of the VM phase; true/heavy windows are 60 seconds later.
data=rows()+rows(start=159000,age=100)
out['remote_clock_plus_60s_unmapped']=result(data)
mapped=copy.deepcopy(data)
for r in mapped:r['win_start']-=60000;r['win_end']-=60000
out['remote_clock_plus_60s_mapped']=result(mapped)
assert out['control']['status_age_ms']['target_p95_lt_50']=='met'
assert out['no_check_running']['status_age_ms']['target_p95_lt_50']=='met'
assert out['another_page_only']['status_age_ms']['target_p95_lt_50']=='met'
assert out['remote_clock_plus_60s_unmapped']['status_age_ms']['target_p95_lt_50']=='met'
assert out['remote_clock_plus_60s_mapped']['status_age_ms']['target_p95_lt_50']=='NOT MET'
(root/'probe.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps({k:v['status_age_ms']['target_p95_lt_50'] for k,v in out.items()if isinstance(v,dict)},indent=2))
