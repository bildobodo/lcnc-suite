import os, sys, json, time
from pathlib import Path
# Offline gcode interpreter only; no linuxcnc.stat/command, HAL, or gateway.
for key in ('INI_FILE_NAME','LINUXCNC_CONFIG_DIR','RS274NGC_INI'):
    os.environ.pop(key, None)
import gcode
class Canon:
    parameter_file = '/tmp/r583-review/parser-probe.var'
    def __init__(self): self.lines=[]; self.segments=0; self.aborts=0
    def next_line(self, st): self.lines.append(st.sequence_number)
    def check_abort(self): self.aborts+=1; return 0
    def get_tool(self, pocket): return (-1,)+(0.0,)*12+(0,)
    def get_axis_mask(self): return 7
    def get_block_delete(self): return False
    def get_external_angular_units(self): return 1.0
    def get_external_length_units(self): return 1.0
    def straight_traverse(self,*args): self.segments+=1
    def straight_feed(self,*args): self.segments+=1
    def __getattr__(self,name): return lambda *args: None
rows=[]
for n in (1,10000):
    p=Path('/tmp/r583-review/assignments.ngc')
    p.write_text('G21 G90 G0 X0\n#1=0\n'+('#1=[#1+1]\n'*n)+'G0 X1\nM2\n')
    c=Canon(); t=time.monotonic(); result=gcode.parse(str(p),c,[], '')
    rows.append(dict(assignment_executions=n,return_value=result,next_line_calls=len(c.lines),line_numbers=c.lines,segments=c.segments,check_abort_calls=c.aborts,seconds=time.monotonic()-t))
report=dict(module=gcode.__file__,rows=rows)
assert all(row['return_value'][0] < gcode.MIN_ERROR for row in rows)
assert rows[0]['next_line_calls'] == rows[1]['next_line_calls']
Path('/tmp/r583-review/parser.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
