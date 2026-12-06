import asyncio
import json
import os
import sys
import time
from unittest.mock import patch
sys.path.insert(0, '/tmp/r587-review/tree/lcnc-gateway')
import fake_linuxcnc
fake_linuxcnc.install()
import gateway
from test_parse_witness import TestFailedAttempt
t=TestFailedAttempt()
t.setUp()
try:
    t.rc, t.err=0,b'__SCHEMA__\t8\n'
    t.refresh()
    version=t.b.preview_version
    with open(t.ngc,'w') as f: f.write('G0 X2\nM2\n')
    os.utime(t.ngc,(time.time()+5,time.time()+5))
    t.rc,t.err=3,b'failed\n'
    t.refresh()
    before={'failed':t.b.preview_failed_status(),'invalid':t.b.preview_invalid_status(),'refresh':t.b.preview_refresh_status(), 'version':t.b.preview_version}
    with patch.object(gateway,'_bulk',t.b):
        reply=asyncio.run(gateway._cmds_files_and_probing('reparse_preview',{'cmd':'reparse_preview'},True,None))
    after={'failed':t.b.preview_failed_status(),'invalid':t.b.preview_invalid_status(),'refresh':t.b.preview_refresh_status(),
           'version':t.b.preview_version,'reparse_pending':t.b.reparse_pending}
    print(json.dumps({'before':before,'reply':reply,'after':after,'old_version':version,'machine_commands':False},indent=2))
finally:
    t.tearDown()
