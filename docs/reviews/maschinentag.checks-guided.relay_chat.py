#!/usr/bin/env python3
"""The chat mode's DRY RUN (2026-12-02): a relay stands in for the
coordinator AND the operator — it follows the session unit's journal, takes
every `PROMPT <step>: <text>` line the ChatOperator prints (not the
informational `…-end` ones), waits a human-like delay, and hands it to the
Playwright stand-in (operator_stand_in.mjs) exactly as the playwright mode
does. Proves the chat path end to end: the prompt lines, their order and the
chat timeouts. Run under xvfb-run (the stand-in's browser).
    python3 -I relay_chat.py --unit checks-guided --url http://127.0.0.1:8000/ --delay 20 --log <file>"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", default="checks-guided")
    ap.add_argument("--url", required=True)
    ap.add_argument("--delay", type=float, default=20.0, help="the person's reaction through the chat (s)")
    ap.add_argument("--log", required=True)
    a = ap.parse_args()
    log = open(a.log, "a", buffering=1)
    env = {**os.environ, "GUIDED_TREE": os.environ.get("GUIDED_TREE", "/home/cnc/lcnc-suite-checks")}
    stand = None          # started at the first prompt: the production page exists only after the take
    j = subprocess.Popen(["journalctl", "--user", "-u", a.unit, "-f", "-o", "cat", "--since", "now"],
                         stdout=subprocess.PIPE, text=True)
    pat = re.compile(r"^PROMPT (\S+): (.*)$")

    # the END is the unit's own state, polled — a journal line cannot be
    # relied on (a transient unit ends with "Consumed …", no "Deactivated";
    # the first relay of 2026-12-02 never ended and served the next session)
    def watch_end():
        seen = False
        while True:
            active = subprocess.run(["systemctl", "--user", "is-active", "-q", a.unit]).returncode == 0
            seen = seen or active
            if seen and not active:
                print(f"{time.strftime('%T')} unit ended (inactive)", file=log)
                j.terminate()
                return
            time.sleep(3)
    import threading
    threading.Thread(target=watch_end, daemon=True).start()
    try:
        for line in j.stdout:
            line = line.rstrip("\n")
            m = pat.match(line)
            if not m or m.group(1).endswith("-end"):
                continue
            print(f"{time.strftime('%T')} relay {m.group(1)} after {a.delay:g} s", file=log)
            time.sleep(a.delay)
            if stand is None:
                stand = subprocess.Popen(["node", str(HERE / "operator_stand_in.mjs"), a.url], stdin=subprocess.PIPE,
                                         stdout=log, stderr=log, text=True, env=env)
            stand.stdin.write(json.dumps({"step": m.group(1), "text": m.group(2)}) + "\n")
            stand.stdin.flush()
    finally:
        j.terminate()
        if stand is not None:
            try:
                stand.stdin.write(json.dumps({"quit": True}) + "\n")
                stand.stdin.flush()
            except OSError:
                pass
            stand.wait(timeout=60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
