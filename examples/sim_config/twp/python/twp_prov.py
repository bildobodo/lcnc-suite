"""Touch-off provenance parameter layout (W1) — the FORK-side twin.

The gateway stamps every touch-off it makes into the ten parameters per
fixture that the interpreter leaves undefined (G54 uses 5221..5230; the
next ten are free and persist via the var file, provided the rows exist
there). This module is the single fork-side authority for that layout;
`gateway_util.wcs_prov_params` is the gateway-side twin, and
`lcnc-gateway/test_twp_prov.py` imports BOTH and refuses to let them
drift. Change the layout in either place and that test names the other.

Deliberately linuxcnc-free (like twp_transform) so it is importable both
by remap.py on the machine and by the gateway test suite off-machine.

Layout, per fixture index n in 1..9 (G54=1 .. G59.3=9):

    base = 5231 + (n-1)*20
    base+0  stamped flag (1 = recorded; 0 — the value a fresh var file is
            full of — means never recorded. Deliberately a FLAG and not a
            sentinel in the data: kins type 0 is a legitimate value, and a
            -1e9 sentinel round-tripped through the var file as 0.0.)
    base+1  switchkins type at touch-off (0 identity / 1 TCP / 2 TOOL);
            -1: UNKNOWN — the offset was changed and its angle not recorded.
            Written in the SAME block as the G10, so the interpreter takes
            and saves both together; the stamp follows in a block of its own
    base+2  machine-frame A at touch-off, degrees
    base+3..5  the offset X/Y/Z as written (falsifiability: the stamp is
            believed only while these still match the live fixture row)
"""

PROV_BASE = 5231
PROV_STRIDE = 20
PROV_STAMPED = 1.0
PROV_UNKNOWN_KINS = -1.0
PROV_XYZ_EPS = 1e-6     # an offset further from its stamp's is another one


def prov_params(index):
    """Provenance parameter numbers for fixture `index` (1..9).

    Returns {"stamped", "kins", "a", "x", "y", "z"} -> parameter number.
    Raises ValueError outside 1..9 — there is no tenth fixture, and a
    silently-wrong base would alias another fixture's rows.
    """
    i = int(index)
    if not 1 <= i <= 9:
        raise ValueError("fixture index out of range 1..9: %r" % (index,))
    b = PROV_BASE + (i - 1) * PROV_STRIDE
    return {"stamped": b, "kins": b + 1, "a": b + 2,
            "x": b + 3, "y": b + 4, "z": b + 5}


def record_unknown(params, index):
    """Is fixture `index` changed without a recorded angle? `params`: the
    interpreter's parameters."""
    n = prov_params(index)
    return (abs(float(params[n["stamped"]]) - PROV_STAMPED) <= 1e-9
            and float(params[n["kins"]]) < 0.0)


def read_record(params, index, offsets):
    """(a_deg, kins, source) of fixture `index` whose offset is `offsets`:
    source 'unknown' — asked BEFORE the offset is compared: at the same XYZ an
    old angle would pass for the right one —, 'assumed' (never recorded: the
    A=0 rule), 'stale' (the offset changed underneath) or 'recorded'."""
    try:
        n = prov_params(index)
        if record_unknown(params, index):
            return 0.0, PROV_UNKNOWN_KINS, 'unknown'
        if abs(float(params[n["stamped"]]) - PROV_STAMPED) > 1e-9:
            return 0.0, 0.0, 'assumed'
        rec = [float(params[n[k]]) for k in ("x", "y", "z")]
        if any(abs(rec[i] - float(offsets[i])) > PROV_XYZ_EPS for i in range(3)):
            return 0.0, 0.0, 'stale'
        return float(params[n["a"]]), float(params[n["kins"]]), 'recorded'
    except (IndexError, KeyError, TypeError, ValueError):
        return 0.0, 0.0, 'assumed'


def record_holds(params, index, offsets):
    """May a touch-off that KEEPS axes of fixture `index` (its offset now:
    `offsets`) end with a record of the whole row? Not on an unknown one, nor
    on a stamp the offset itself refutes (Codex R765 MT-I237, R766)."""
    return read_record(params, index, offsets)[2] in ('recorded', 'assumed')


def write_unknown(params, index):
    """Before the offset is written."""
    n = prov_params(index)
    params[n["kins"]] = PROV_UNKNOWN_KINS
    params[n["stamped"]] = PROV_STAMPED


def write_record(params, index, xyz):
    """A table-frame datum (kins 0, A 0) at `xyz`. The kinematics LAST: until
    then the record reads unknown, never as an empty one."""
    n = prov_params(index)
    params[n["a"]] = 0.0
    for k, v in zip(("x", "y", "z"), xyz):
        params[n[k]] = v
    params[n["kins"]] = 0.0
