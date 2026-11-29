"""R524: actual run record still projected after a short fake AUTO run.
The fake is installed before gateway, no host LinuxCNC or network access.
"""
import json
import conftest  # noqa: F401 -- host isolation first
from test_start_ask_gateway import StartAskBase, gateway, current, linuxcnc

c = StartAskBase()
c.setUp()
try:
    reply = c.send(c.start(check={'calc': 'ended', 'result': 'full-clear', 'version': 10}))
    assert reply['ok'] and len(c.autos()) == 1
    sent = gateway._run_basis_status()
    assert sent['state'] == 'sent'
    # Next observed controller state after the short run is idle.
    current().stat.task_mode = linuxcnc.MODE_AUTO
    current().stat.interp_state = linuxcnc.INTERP_IDLE
    current().stat.poll()
    after = gateway._run_basis_status()
    assert after['run_id'] == sent['run_id'] and after['state'] == 'sent'
    print('R524 ' + json.dumps({'reply': reply,
        'task_mode': current().stat.task_mode, 'interp_state': current().stat.interp_state,
        'wire_after_idle': {k: after[k] for k in ('run_id','state','program_id','start_line','verified')},
        'auto_writes': c.autos()}, default=str))
finally:
    c.doCleanups()
