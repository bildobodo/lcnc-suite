"""R548 plan mechanisms. Copied pure broker, no gateway or device import."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
from camera_broker import CameraBroker

async def early_cancel(own_token):
    broker=CameraBroker(lambda: None, lambda: True, lambda: None, lambda t: t)
    broker._subscribers=2  # two existing viewers; the third waits for admission
    await broker._lock.acquire()
    entered=asyncio.Event()
    async def proposed_response():
        acquired=False
        try:
            entered.set()
            acquired=await broker.subscribe(broker.epoch)
        finally:
            if not own_token or acquired:
                broker.unsubscribe(broker.epoch)
    task=asyncio.create_task(proposed_response())
    await entered.wait()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    broker._lock.release()
    return {'preexisting_viewers':2, 'new_viewer_acquired':False, 'remaining_viewers':broker._subscribers}

def thread_exit(daemon):
    code=f'import threading; threading.Thread(target=threading.Event().wait, daemon={daemon}).start(); print("main returned", flush=True)'
    p=subprocess.Popen([sys.executable,'-I','-c',code],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    killed=False
    try:
        out,err=p.communicate(timeout=1)
    except subprocess.TimeoutExpired:
        killed=True
        p.kill()
        out,err=p.communicate(timeout=2)
    return {'daemon':daemon,'main_returned':'main returned' in out,'process_ended_within_1s':not killed,'own_child_killed':killed,'stderr':err}

async def main():
    wrong=await early_cancel(False)
    control=await early_cancel(True)
    assert wrong['remaining_viewers']==1 and control['remaining_viewers']==2
    threads=[thread_exit(False),thread_exit(True)]
    assert threads[0]['own_child_killed'] and threads[1]['process_ended_within_1s']
    return {'unconditional_finally_model':wrong,'ownership_control':control,'thread_shutdown':threads}

if __name__=='__main__':
    Path('/tmp/codex-r548-review/mechanism-probe.json').write_text(json.dumps(asyncio.run(main()),indent=2)+'\n')
