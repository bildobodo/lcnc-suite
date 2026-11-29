#!/bin/bash
# checks-through VM measurement: ONE native-run unit at <commit> (restore_lan.py
# as its ExecStopPost: the LAN sim back with proof). Waits for the Codex review
# flag and for no native-run unit. The driver takes the heavy lock itself.
set -uo pipefail
C=$1; TAG=${2:-checks}; shift 2; EXTRA="$*"
WT=/home/cnc/lcnc-suite-checks; PY=$WT/lcnc-gateway/.venv/bin/python3
FLAG=/home/cnc/claude-work/live-tier/codex-review.flag
# the default display is a private Xvfb (checks_native --display xvfb): refused here, before any unit, without xvfb-run
case " $EXTRA " in *" --display screen "*|*" --display headless "*) ;; *)
  command -v xvfb-run >/dev/null || { echo "$(date -Is) xvfb-run not installed — pass --display screen or headless"; exit 2; } ;; esac
while [ -e "$FLAG" ]; do echo "$(date -Is) codex flag present — waiting"; sleep 60; done
while systemctl --user is-active -q native-run; do echo "$(date -Is) a native-run unit is active — waiting"; sleep 10; done
RUN=/home/cnc/claude-work/checks/natives/runs/$(date +%Y%m%dT%H%M%S)-$TAG
mkdir -p "$(dirname "$RUN")"
echo "$(date -Is) start $RUN at $C"
systemctl --user reset-failed native-run 2>/dev/null
systemd-run --user --unit=native-run -p WorkingDirectory=$WT -E DISPLAY=:0 -E XAUTHORITY=/home/cnc/.Xauthority \
  -p "ExecStopPost=$PY -I $WT/scripts/test_support/restore_lan.py --from $RUN/pre.json --out $RUN/restore-post.json" \
  $PY -I /home/cnc/claude-work/checks/natives/checks_native.py --scripts $WT --run-dir $RUN --commit $C $EXTRA
sleep 5
while systemctl --user is-active -q native-run; do sleep 10; done
sleep 3
echo "$(date -Is) end $RUN: $(python3 -I -c "import json; r=json.load(open('$RUN/report.json')); print('error=',r.get('error'),'restore=',r['restore']['outcome'])" 2>&1) post=$(python3 -I -c "import json; print(json.load(open('$RUN/restore-post.json'))['outcome'])" 2>&1)"
systemctl --user is-failed -q native-run && { echo "unit failed — reset-failed"; systemctl --user reset-failed native-run; }
echo "RUN=$RUN"
