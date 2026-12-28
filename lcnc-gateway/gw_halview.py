"""What the diagnostics' HAL view shows: pins, signals and parameters as
`halcmd` lists them, read once per gateway (the HAL graph is fixed after the
boot). Who gets it and how often its values follow is the gateway's
(`_halshow_loop`)."""
import asyncio
import subprocess
from typing import Optional
import lcnc_trace as _trace


_halshow_topology_cache: Optional[dict] = None  # built-once HAL graph (P5); HAL graph is static post-boot


def _parse_hal_pins() -> list:
    """Parse `halcmd -s show pin` into list of dicts."""
    try:
        result = subprocess.run(
            ["halcmd", "-s", "show", "pin"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            _trace.emit("halcmd.show_pin_failed", level="warn",
                        rc=result.returncode, stderr=result.stderr.strip())
            return []
    except Exception as e:
        _trace.emit("halcmd.show_pin_raised", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return []
    pins = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        entry = {
            "comp": parts[0],
            "type": parts[1],
            "dir": parts[2],
            "value": parts[3],
            "name": parts[4],
        }
        if len(parts) >= 7 and parts[5] in ("<==", "==>"):
            entry["signal"] = parts[6]
            entry["arrow"] = parts[5]
        pins.append(entry)
    return pins


def _parse_hal_signals() -> list:
    """Parse `halcmd -s show sig` into list of dicts."""
    try:
        result = subprocess.run(
            ["halcmd", "-s", "show", "sig"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            _trace.emit("halcmd.show_sig_failed", level="warn",
                        rc=result.returncode, stderr=result.stderr.strip())
            return []
    except Exception as e:
        _trace.emit("halcmd.show_sig_raised", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return []
    signals = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        sig = {
            "type": parts[0],
            "value": parts[1],
            "name": parts[2],
            "pins": [],
        }
        i = 3
        while i < len(parts) - 1:
            if parts[i] in ("<==", "==>"):
                sig["pins"].append({"arrow": parts[i], "pin": parts[i + 1]})
                i += 2
            else:
                i += 1
        signals.append(sig)
    return signals


def _parse_hal_params() -> list:
    """Parse `halcmd -s show param` into list of dicts."""
    try:
        result = subprocess.run(
            ["halcmd", "-s", "show", "param"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode != 0:
            _trace.emit("halcmd.show_param_failed", level="warn",
                        rc=result.returncode, stderr=result.stderr.strip())
            return []
    except Exception as e:
        _trace.emit("halcmd.show_param_raised", level="warn",
                    exc=type(e).__name__, msg=str(e))
        return []
    params = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5:
            continue
        params.append({
            "comp": parts[0],
            "type": parts[1],
            "dir": parts[2],
            "value": parts[3],
            "name": parts[4],
        })
    return params


async def _halshow_topology() -> dict:
    """Full HAL topology (pin/sig/param structure with links) via halcmd subprocess.

    Cached for the gateway lifetime (P5): the HAL graph is fixed at config load, so
    we build it ONCE (3 halcmd subprocesses) and reuse it for every subscriber —
    previously each new subscriber re-ran all three subprocesses. `_halshow_loop`
    processes subscribers sequentially, so the first cache-miss build completes
    before the next subscriber is served (no double-build). Force a rebuild via
    `_invalidate_halshow_topology()` (the `halshow_refresh` command), e.g. after an
    external HAL reload."""
    global _halshow_topology_cache
    if _halshow_topology_cache is not None:
        return _halshow_topology_cache
    loop = asyncio.get_event_loop()
    pins, signals, params = await asyncio.gather(
        loop.run_in_executor(None, _parse_hal_pins),
        loop.run_in_executor(None, _parse_hal_signals),
        loop.run_in_executor(None, _parse_hal_params),
    )
    _halshow_topology_cache = {"pins": pins, "signals": signals, "params": params}
    return _halshow_topology_cache


def _invalidate_halshow_topology() -> None:
    """Drop the cached HAL topology so the next subscriber rebuilds it (P5)."""
    global _halshow_topology_cache
    _halshow_topology_cache = None
