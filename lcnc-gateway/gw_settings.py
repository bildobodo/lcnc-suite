"""The settings as the gateway holds them: the one store on the disk
(`_settings_store`), what of it a page or the machine gets to see, which
section whom needs to save it, and whether a feature is switched on
(`_feature_refusal`). What a change of a switch does is said by who uses it.

Used as `gw_settings.name`, never `from gw_settings import` (gateway_source.py)."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextvars
from typing import Any, Callable, Dict, Optional
import lcnc_trace as _trace
from command_policy import MOTION_UNKNOWN, motion_still_of
from settings_store import SettingsStore, section_needs_arm
import features as _features
import arming as _arming
import gw_facts
import gw_state
import gw_link
import gw_lane
import gw_sources


#: the store's WRITES (a save, a device's binding): one after the other anyway
#: (its lock), and on a disk that does not answer they take no reader's thread
_settings_write_pool = ThreadPoolExecutor(1, "settings-write")


async def _in_settings_write(fn: Callable[..., Any], *args: Any) -> Any:
    """asyncio.to_thread for a page's writes into the settings store."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(_settings_write_pool, lambda: context.run(fn, *args))


# ---- Server-Side Settings ----
SETTINGS_PATH = gw_facts.BASE_DIR / "settings.json"


def _settings_load_error(e: Exception) -> None:
    _trace.emit("settings.load_failed", level="warn",
                path=str(SETTINGS_PATH), exc=type(e).__name__, msg=str(e))


# settings.json persistence lives in settings_store.py (issue #33). The store
# owns the cache, RMW lock, refuse-to-clobber guard and version counter; the
# current-INI key (_current_ini_path → STAT) is injected. Thin wrappers below
# keep the existing call sites stable.
_settings_store = SettingsStore(SETTINGS_PATH, gw_facts._current_ini_path,
                                on_load_error=_settings_load_error,
                                on_dropped=lambda section, key: _trace.emit(
                                    "settings.probe_cal_offset_dropped", level="warn", section=section, key=key))


def load_settings() -> dict:
    """The MACHINE's sections (what acts the same for every client)."""
    return _settings_store.load()


def save_settings_section(section: str, data, admit=None, *, device=None, base_rev=None,
                          writer=None) -> int:
    """`admit` decides inside the store's lock (button gates BG-24); the new
    revision. `device` None = a machine section: its machine-state admission
    too (_machine_state_admission — the switches, package 3)."""
    return _settings_store.save_section(section, data, device=device, base_rev=base_rev,
                                        writer=writer, admit=admit,
                                        admit_state=None if device is not None
                                        else _machine_state_admission(section, writer))


def _feature_refusal(feature: str) -> Optional[str]:
    """None while `feature` is on (the server's `features` section; the read
    waits for a save of the switches), else why its job is refused (OP2: the suite's
    operating function — free MDI and programs are not searched)."""
    try:
        on = _settings_store.features()
    except Exception as e:  # noqa: BLE001 - unread switches start nothing
        _trace.emit_exc("features.read_failed", e)
        return "Features not read — try again"
    return None if on[feature] else _features.off_reason(feature)


def _features_change_refusal(conn_key, old: Dict[str, bool], new: Dict[str, bool]) -> Optional[str]:
    """May the switches change NOW (SS334-02)? Inside the store's lock under
    _source_lock, on a current read: the whole sourceWrite rule (an armed
    writer, no start open, no run from line, no load, a KNOWN idle
    interpreter — _write_admission_refusal), no command in flight (a command
    checks its switch under _cmd_lock: one that takes the lock after this
    read waits for this save to read its switch), no jog booked, the machine
    standing; switching a function OFF also needs its own state known and
    ended — the compensation off (a fresh reader). Nothing here sends a
    machine command; switching ON switches nothing on."""
    why = gw_sources._write_admission_refusal(conn_key)
    if why:
        return why
    if gw_link._get_cmd_lock().locked():
        return "A command is running — try again"
    if gw_lane._jogs.rows:
        return "A jog is active — release it"
    still = motion_still_of(gw_link.safe_get("inpos", None), gw_link.safe_get("current_vel", None))
    if still is None:
        return MOTION_UNKNOWN
    if not still:
        return "Machine moving — switch once it stands"
    if old["surfaceMap"] and not new["surfaceMap"]:
        enabled = gw_state._reader_fresh_get("z_eoffset_enable")
        if enabled is None:
            return "Compensation state unknown — HAL reader stale"
        if enabled:
            return "Surface compensation is on — turn it off first"
    return None


def _machine_state_admission(section: str, conn_key):
    """A machine save's check of the machine's sections as they are and as
    they would be (settings_store `admit_state`): the one cross-section rule
    (features.conflict — toolsetter off with M600) for every machine save,
    and a change of the switches their own admission. Raises to refuse."""
    def admit_state(before: dict, after: dict) -> None:
        why = _features.conflict(after.get("machine"), after.get("features"), section)
        if not why and section == "features":
            why = _features_change_refusal(conn_key, _features.features_of(before.get("features")),
                                           _features.features_of(after.get("features")))
        if why:
            raise PermissionError(why)
    return admit_state


def settings_view(device_id: Optional[str]) -> dict:
    """What one connection sees: the machine's sections and its device's."""
    return _settings_store.view_for(device_id)


def connection_settings_view(client) -> dict:
    """What THIS connection sees (M8): its device's view, and for an UNSAVED
    device (its hello named a token the store does not know) the device part
    says so — `unsaved` and the hello's address, the own row of the device
    list. The ONE view of every settings frame of a connection — the hello's
    and a get_settings' settings_init and the reconcile's settings_changed —
    so no frame loses the state (a part without it reads as "no token")."""
    view = settings_view(client.device_id)
    if client.device_id is None and client.device_unsaved_hash is not None:
        view = {**view, "device": {**view["device"], "unsaved": True, "address": client.device_unsaved_address}}
    return view


def _beside_refusal(right: Any) -> Optional[str]:
    """What the reader handles beside the command queue, asked of the frame's
    own right (arming.CommandRight.beside_the_queue); no right — an HTTP
    request — asks nothing here."""
    if not isinstance(right, _arming.CommandRight):
        return None
    return right.beside_the_queue(gw_link._link_is_current, gw_link.LINK_CHANGED)


def _settings_admission(section: Optional[str], conn_key, *, foreign: bool = False):
    """settingsWrite(section) as the store's commit check (button gates
    BG-19, BG-24; settings split R335): a section of the writer's OWN device
    needs no arm; a machine section, every change of ANOTHER device's
    profile (`foreign`) and a machine reset (`section` None) need the
    writer's connection, registered and armed when the store's lock is held;
    no idle, no power. Raises a PermissionError to refuse. ONE rule for WS,
    HTTP, the beacon. A WS frame is handled beside the command queue: its
    connection was armed when it was RECEIVED (admission package stage 3a —
    an `arm` still queued then opens nothing here)."""
    right = gw_state._write_right.get()

    def admit():
        need = foreign or section is None or section_needs_arm(section)
        why = (_beside_refusal(right) or gw_state._writer_refusal(conn_key)) if need else None
        if why:
            raise PermissionError(why)
    return admit


def _settings_refusal(echo: Dict[str, Any], error: str, **extra) -> Dict[str, Any]:
    return {"type": "reply", "ok": False, "error": error, **extra, **echo}
