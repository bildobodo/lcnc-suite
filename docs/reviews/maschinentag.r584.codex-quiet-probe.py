import os, sys, json, time
from pathlib import Path
# Offline gcode interpreter only; no linuxcnc.stat/command, HAL, or gateway.
for key in ('INI_FILE_NAME','LINUXCNC_CONFIG_DIR','RS274NGC_INI'):
    os.environ.pop(key, None)
import gcode
class Canon:
    parameter_file = '/tmp/r584-review/parser-probe.var'
    def __init__(self):
        self.canon=0; self.segments=0; self.feed_calls=0; self.next_calls=0
        self.previous=0; self.quiet=0; self.ticks=[]; self.start=time.monotonic()
    def next_line(self, st): self.next_calls+=1; self.canon+=1
    def set_feed_rate(self, *args): self.feed_calls+=1; self.canon+=1
    def check_abort(self):
        delta=self.canon-self.previous; self.previous=self.canon
        self.quiet=self.quiet+1 if delta==0 else 0
        self.ticks.append(dict(elapsed_s=time.monotonic()-self.start,canon_calls_since_previous=delta,segments=self.segments,quiet_ticks_if_any_canon_resets=self.quiet))
        # Harness stop after three read-loop ticks; not the proposed product limit.
        return len(self.ticks)>=3
    def get_tool(self, pocket): return (-1,)+(0.0,)*12+(0,)
    def get_axis_mask(self): return 7
    def get_block_delete(self): return False
    def get_external_angular_units(self): return 1.0
    def get_external_length_units(self): return 1.0
    def straight_traverse(self,*args): self.segments+=1;self.canon+=1
    def straight_feed(self,*args): self.segments+=1;self.canon+=1
    def __getattr__(self,name): return lambda *args: None
rows=[]
for name,body in [('assignments','#1=[#1+1]'),('feed_rates','F100\nF101')]:
    p=Path('/tmp/r584-review/'+name+'.ngc')
    p.write_text('G21 G90\n#1=0\no100 while [1]\n'+body+'\no100 endwhile\nM2\n')
    Path(Canon.parameter_file).touch(exist_ok=True)
    c=Canon()
    try: result=gcode.parse(str(p),c,[], '')
    except KeyboardInterrupt: result='harness stopped at third check_abort'
    assert len(c.ticks)==3 and c.segments==0
    rows.append(dict(case=name,result=result,ticks=c.ticks,next_line_calls=c.next_calls,set_feed_rate_calls=c.feed_calls,segments=c.segments))
assert rows[0]['ticks'][-1]['quiet_ticks_if_any_canon_resets']>0
assert rows[1]['ticks'][-1]['quiet_ticks_if_any_canon_resets']==0
report=dict(scope='Offline native interpreter, artificial nonmoving programs; no controller connection; literal plan quiet counter model, not built product code',module=gcode.__file__,rows=rows)
Path('/tmp/r584-review/quiet-probe.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
