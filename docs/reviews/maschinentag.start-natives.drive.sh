#!/bin/bash
# start-message step 0: ONE native-run unit at <commit> (restore_lan.py as its
# ExecStopPost: the LAN sim back with proof). Waits for the Codex review flag
# and for no native-run unit. The driver takes the heavy lock itself.
#
# A FAILED native-run is reset only when its ExecStart names THIS driver's run
# dir (coordinator 2026-11-28): another package's failed unit is its evidence —
# it is left alone and this driver stops with exit 3 (said, never cleared).
set -uo pipefail
C=$1; TAG=${2:-nrsrc}; SCRIPT=${3:-nrsrc_native.py}; shift 3; EXTRA="$*"
WT=/home/cnc/lcnc-suite-start; PY=$WT/lcnc-gateway/.venv/bin/python3
FLAG=/home/cnc/claude-work/live-tier/codex-review.flag
RUNS=/home/cnc/claude-work/start/natives/runs/
# the failed native-run's ExecStart names the run dir `$1` (a prefix)
failed_names() { systemctl --user is-failed -q native-run \
  && systemctl --user show native-run -p ExecStart --value 2>/dev/null | grep -qF -- "--run-dir $1"; }
while [ -e "$FLAG" ]; do echo "$(date -Is) codex flag present — waiting"; sleep 60; done
while systemctl --user is-active -q native-run; do echo "$(date -Is) a native-run unit is active — waiting"; sleep 10; done
if systemctl --user is-failed -q native-run; then
  if failed_names "$RUNS"; then
    echo "$(date -Is) native-run failed — one of this driver's runs: reset-failed"
    systemctl --user reset-failed native-run
  else
    echo "$(date -Is) native-run FAILED and is not this driver's: left alone — stop (exit 3)"
    systemctl --user show native-run -p ExecStart --value 2>/dev/null | head -c 400; echo
    exit 3
  fi
fi
RUN=/home/cnc/claude-work/start/natives/runs/$(date +%Y%m%dT%H%M%S)-$TAG
mkdir -p "$(dirname "$RUN")"
echo "$(date -Is) start $RUN at $C"
systemd-run --user --unit=native-run -p WorkingDirectory=$WT \
  -p "ExecStopPost=$PY -I $WT/scripts/test_support/restore_lan.py --from $RUN/pre.json --out $RUN/restore-post.json" \
  $PY -I /home/cnc/claude-work/start/natives/$SCRIPT --scripts $WT --run-dir $RUN --commit $C $EXTRA
sleep 5
while systemctl --user is-active -q native-run; do sleep 10; done
sleep 3
echo "$(date -Is) end $RUN: $(python3 -I -c "import json,sys; r=json.load(open('$RUN/report.json')); print('error=',r.get('error'),'restore=',r['restore']['outcome'], 'case_errors=', list((r.get('start') or {}).get('case_errors',{}).keys()))" 2>&1) post=$(python3 -I -c "import json; print(json.load(open('$RUN/restore-post.json'))['outcome'])" 2>&1)"
failed_names "$RUN" && { echo "own unit failed ($RUN) — reset-failed"; systemctl --user reset-failed native-run; }
echo "RUN=$RUN"
