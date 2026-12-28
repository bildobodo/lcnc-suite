"""What the gateway keeps of ONE connection: facts read through a Link that do
not change while LinuxCNC runs (the INI's settings, the kinematics, the axes'
joints), the viewer's start data, and the touch-off angles proven on it.

An owner of values, no rule of its own about WHEN: the gateway changes the
Link and takes over what was read through one under its `_link_lock` — `clear`
in the step that changes it, a take-over through `_owned_store`, which compares
the Link it was read through (Codex R360 VM-I08: an old reader published its
result into the new Link's caches). A proof that no longer holds is dropped
(`prove(…, None)`) without the lock. Read without the lock: one reference each, taken ONCE per
question (a Link change may clear it meanwhile); the exception is a question
of one certain Link (`_axis_joint_kept`, `_ini_config_of`).

Nothing here reads a file, says anything or takes a lock
(test_console_guard)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, FrozenSet, Optional, Set, Tuple

if TYPE_CHECKING:
    from command_policy import MachineLimits

#: a fleet of pages with host names of their own: the oldest entry goes
VIEWER_INITS_MAX = 16


class SessionCaches:
    #: one value each; None: not read through this Link (yet)
    ONE: FrozenSet[str] = frozenset({
        "ini_config", "machine_limits", "kins_decl", "kins_mode_commands", "linear_units", "coord_without_homing",
        "spindle_before_homing", "joint_jog", "axis_joint_map"})
    __slots__ = (*sorted(ONE), "viewer_init", "prov", "prov_rows_ensured")

    ini_config: Optional[Dict[str, Any]]
    machine_limits: Optional["MachineLimits"]
    kins_decl: Optional[Dict[str, Any]]                 # {}: the INI was read and declares none
    kins_mode_commands: Optional[Dict[int, str]]
    linear_units: Optional[Tuple[str, Optional[str]]]   # (INI path, the word)
    coord_without_homing: Optional[bool]
    spindle_before_homing: Optional[bool]
    joint_jog: Optional[Dict[str, Any]]
    axis_joint_map: Optional[Dict[str, Any]]

    def __init__(self) -> None:
        #: build_viewer_init's results by their key
        self.viewer_init: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        #: Fixture index -> its touch-off record, PROVEN on this Link: {} never
        #: recorded (the A=0 rule), WCS_REFUTED (the offset saved beside the
        #: stamp is another one), else the stamp {"kins","a","x","y","z"}; NO
        #: entry: unknown. Proven is what a fresh parameter file showed
        #: (_wcs_records_read) or a stamp line of the gateway's own that
        #: LinuxCNC took — each adopted only while its Link is the published
        #: one (R521 MT-I63). An entry goes the moment a write to its row
        #: begins (_wcs_row_began) and with the Link. Shown, and what a stamp
        #: decision was just told: whoever turns the table or keeps axes of a
        #: row reads it anew (_wcs_records_ready) — a program or a typed line
        #: writes these rows too, and the gateway does not see it.
        self.prov: Dict[int, Dict[str, float]] = {}
        #: parameter files whose record rows are all there, as THIS Link's
        #: controller read them: only then is what a line writes into them
        #: saved with the offset
        self.prov_rows_ensured: Set[str] = set()
        self.clear()

    def clear(self) -> None:
        """Another Link, or none. The containers stay the same objects: a
        reader that holds one sees it emptied, never an old Link's."""
        for name in self.ONE:
            setattr(self, name, None)
        self.viewer_init.clear()
        self.prov.clear()
        self.prov_rows_ensured.clear()

    def keep(self, what: str, value: Any) -> None:
        if what not in self.ONE:
            raise AttributeError(what)
        setattr(self, what, value)

    def keep_viewer_init(self, key: Tuple[Any, ...], init: Dict[str, Any]) -> None:
        self.viewer_init[key] = init
        if len(self.viewer_init) > VIEWER_INITS_MAX:
            self.viewer_init.pop(next(iter(self.viewer_init)))

    def prove(self, row: int, record: Optional[Dict[str, float]]) -> None:
        """What was shown of fixture `row`; None: unknown."""
        if record is None:
            self.prov.pop(row, None)
        else:
            self.prov[row] = record

    def rows_are_there(self, path: str) -> None:
        self.prov_rows_ensured.add(path)
