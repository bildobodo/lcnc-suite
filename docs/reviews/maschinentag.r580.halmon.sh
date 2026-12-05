#!/bin/bash
# independent HAL observer: every 100 ms, the chain and the X axis
end=$(( $(date +%s) + $2 ))
while [ $(date +%s) -lt $end ]; do
  printf "%s " "$(date +%H:%M:%S.%N | cut -c1-12)"
  for p in webui-hb-latch.fault-out iocontrol.0.emc-enable-in motion.enable motion.motion-enabled joint.0.amp-enable-out joint.0.pos-fb joint.0.vel-cmd; do printf "%s=%s " "${p##*.}" "$(halcmd getp $p 2>/dev/null)"; done
  echo
  sleep 0.1
done > "$1"
