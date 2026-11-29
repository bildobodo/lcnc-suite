"""R522: own start preparation followed by a genuine record-time question.
Fake NML only; real dispatch/start guard/parameter write/record/ask. A fake
MDI produces the controller's busy/idle observations; no live status poller.
The parameter-file path is explicitly absent, so no machine file is written.
"""
import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import patch
import conftest  # noqa: F401 -- install host-isolated fake before gateway
from test_start_ask_gateway import StartAskBase, _Cmd, current, use, gateway, linuxcnc


def one(action, prepare, change):
    c = StartAskBase()
    c.setUp()
    observations = []

    class Cmd(_Cmd):
        def mdi(self, line):
            self.calls.append(("mdi", (line,), {}))
            current().stat.interp_state = linuxcnc.INTERP_READING
            observations.append({"task_mode": current().stat.task_mode,
                                 "interp_state": current().stat.interp_state,
                                 "by": "this request's skip-flag preparation"})
            return 0

        def wait_complete(self, *_):
            if current().stat.interp_state != linuxcnc.INTERP_IDLE:
                current().stat.interp_state = linuxcnc.INTERP_IDLE
                observations.append({"task_mode": current().stat.task_mode,
                                     "interp_state": current().stat.interp_state,
                                     "by": "this request's preparation finished"})
            return 1

    try:
        c.cmd = Cmd()
        use(c, cmd=c.cmd)
        current().stat.task_mode = linuxcnc.MODE_MANUAL
        gateway._skip_flag_unknown = prepare
        real = gateway._begin_run_basis

        async def begin(*a, **k):
            if change:
                c.publish(11)
            return await real(*a, **k)

        msg = c.start(check={"calc": "ended", "result": "full-clear", "version": 10})
        if action == "step":
            msg["cmd"] = "auto_step"
        with patch.object(gateway, "_resolve_var_file_path", return_value=None), \
             patch.object(gateway, "_begin_run_basis", begin):
            reply = c.send(msg)
        out = {"action": action, "prepare": prepare, "change": change,
               "program_id": c.pid, "observations": observations,
               "reply": reply, "writes": c.cmd.calls}
        if change:
            assert reply["ask"]["at"] == "record", out
            assert reply["ask"]["reason"] == "publication_changed", out
            assert c.autos() == [], out
        else:
            assert reply["ok"] and len(c.autos()) == 1, out
        return out
    finally:
        c.doCleanups()


cases = [one(a, p, ch) for a in ("start", "step")
         for p, ch in ((False, True), (True, True), (True, False))]
Path(sys.argv[1]).write_text(json.dumps({"cases": cases}, indent=2, default=str) + "\n")
print("6 gateway controls passed: record asks after own MDI; unchanged starts once")
