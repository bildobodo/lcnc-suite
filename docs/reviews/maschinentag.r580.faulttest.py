import asyncio, sys, time, os, signal, subprocess
sys.path.insert(0, "/home/cnc/lcnc-suite-gates/scripts")
import perf_matrix as pm
def p(*a): print(time.strftime("%H:%M:%S"), *a, flush=True)
async def step(v, msg, wait, label):
    v.last_reply_error = None; p("send", label); await v.send(msg); await asyncio.sleep(wait); p("   err:", v.last_reply_error)
async def main():
    task = int(subprocess.run(["pgrep", "-x", "milltask"], capture_output=True, text=True).stdout.split()[0])
    mon = subprocess.Popen([os.path.expanduser("~/claude-work/shots/halmon.sh"), sys.argv[1], "75"])
    v = pm.Viewer("faulttest"); await v.connect()
    try:
        for _ in range(40):
            if isinstance(v.safety_trip, dict) and v.safety_trip.get("id"): break
            await asyncio.sleep(0.05)
        tid = (v.safety_trip or {}).get("id") if isinstance(v.safety_trip, dict) else None
        if tid: await step(v, {"cmd": "safety_trip_ack", "id": tid}, 0.5, "ack")
        await step(v, {"cmd": "arm", "armed": True}, 1.0, "arm")
        await step(v, {"cmd": "estop_reset"}, 2.0, "reset")
        await step(v, {"cmd": "machine_on"}, 2.0, "on")
        await step(v, {"cmd": "home_all"}, 6.0, "home")
        await step(v, {"cmd": "mdi", "text": "G53 G1 X300 F600"}, 4.0, "slow move X300 at 10 mm/s")
        os.kill(task, signal.SIGSTOP); p("milltask SIGSTOP", task)
        await asyncio.sleep(2.0)
        await step(v, {"cmd": "estop"}, 12.0, "UI estop while task stopped")
        os.kill(task, signal.SIGCONT); p("milltask SIGCONT")
        await asyncio.sleep(8.0)
        await step(v, {"cmd": "arm", "armed": False}, 0.5, "disarm")
    finally:
        try: os.kill(task, signal.SIGCONT)
        except Exception: pass
        await v.close()
    mon.wait()
asyncio.run(main())
