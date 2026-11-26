#!/usr/bin/env python3
"""Firing intervals of the coordinate term over the recorded frames."""
import json, sys
r = json.load(open(sys.argv[1]))
s = r['signal']
fr = s['frames']
starts = [(st['before'] and st.get('label')) for st in s['cases'].get('_starts', [])]
iv = []
cur = None
for f in fr:
    if 'sig' not in f:
        continue
    key = (f['sig'], f['interp'], f['mode'], f.get('paused'),
           (f.get('gcodes') or [None]*10)[8] if f.get('gcodes') else None,
           (f.get('gcodes') or [None]*10)[9] if f.get('gcodes') else None,
           f.get('g5x_index'), round(((f.get('tool_offset') or [0,0,0])[2] or 0), 3))
    if cur and cur['key'] == key:
        cur['t1'] = f['t']; cur['n'] += 1
    else:
        cur = {'key': key, 't0': f['t'], 't1': f['t'], 'n': 1, 'line': f.get('line')}
        iv.append(cur)
for c in iv:
    sig, interp, mode, paused, g8, g9, idx, tz = c['key']
    mark = 'FIRE' if sig else '    '
    print(f"{mark} t {c['t0']:7.2f}-{c['t1']:7.2f} n={c['n']:3d} interp={interp} mode={mode} paused={paused} code8={g8} code9={g9} idx={idx} tloZ={tz} line={c['line']}")
