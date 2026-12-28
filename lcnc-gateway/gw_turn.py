"""A turn of the command lock: what every command reads of the installation before
its own work (`_command_facts`, once per connection), and the turn of a write
that is no command's own (`_errand_turn`).

Used as `gw_turn.name`, never `from gw_turn import` (gateway_source.py)."""
import os
import contextlib
from typing import AsyncIterator
import gw_facts
import gw_state
import gw_link
import gw_coords
import gw_sources
import gw_settings
import gw_files


def _facts_in_memory() -> bool:
    """What _command_facts reads, all of it kept?"""
    seq = gw_link._link.seq if gw_link._link is not None else None
    configured = os.environ.get("LCNC_INI_FILE")
    return (None not in (gw_facts._session.machine_limits, gw_facts._session.ini_config, gw_facts._session.kins_decl, gw_facts._session.coord_without_homing,
                         gw_facts._session.spindle_before_homing, gw_facts._session.joint_jog, gw_facts._session.axis_joint_map, gw_coords._coord_inst,
                         gw_facts._session.linear_units, gw_facts._session.kins_mode_commands)
            and gw_state._coord_cfg is not None and gw_state._coord_cfg["seq"] == seq
            and (not configured or (gw_sources._tool_scope_cache is not None and gw_sources._tool_scope_cache[0] == configured
                                    and gw_files._macro_dir_cache[0] == configured)))


def _command_facts() -> None:
    """Before a command's own work, in a thread with the lock's door open
    (3b-3, Codex R827: `_hal_pin_vars` read the INI on the event loop with an
    empty cache): what commands read of the installation once per Link — the
    INI's facts, the parameter file's numbers, the start record, the settings.
    Kept, a command's decision finds them in memory; unreadable, it is asked
    for again before the next command — for THIS one it stays unread, answered
    from memory (_command_inis): asked again in its gate or its write, a disk
    that does not answer held up the stop behind it (a stop that comes in
    meanwhile finds it unread too). A stop asks for none of it."""
    conn = gw_link.current_link()
    if conn is None:
        return
    with gw_link._write_status(conn, files=True):
        gw_state._write_prework(conn)
        gw_facts.get_ini_config()
        gw_facts.get_machine_limits()
        gw_coords._coord_instance()
        gw_facts._declared_linear_unit()
        gw_facts._kins_mode_commands()
        gw_sources._tool_table_scope()
        gw_files._macro_folder_path()
        gw_sources.get_tool_tbl_path()
        gw_settings._settings_store.features()
        if not _facts_in_memory():
            gw_facts._keep_command_inis(True)


@contextlib.asynccontextmanager
async def _errand_turn() -> AsyncIterator[None]:
    """The command lock for a write that is no command's own: a step of run
    from line, a follow-up planned by the poller, a tool import. A sequence
    outlives its command, and so what that one had read or not: each turn has
    its facts before its work, as a command has them — asked for with the
    door open, and one that stays unread stays so for this turn (Codex R837
    MT-I341). A stop that comes in meanwhile holds back what follows where a
    command's right came along (run from line); a follow-up and an import are
    held by their own admission."""
    async with gw_link._get_cmd_lock():
        try:
            if not _facts_in_memory():
                await gw_state._beside(_command_facts)
            yield
        finally:
            gw_facts._keep_command_inis(False)
