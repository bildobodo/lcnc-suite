#!/usr/bin/env python3
"""The start tool state of a parse (VP-I20, Codex R51–R57) against the REAL
worker and LinuxCNC's native offline interpreter: ONE case per process — the
interpreter keeps state between parses in one process (M2 does not end a
G43), exactly what the seed is about.

    python3 native_start_probe.py <case>

Prints one JSON line: {"skip": reason} without the native modules, else the
payload fields the case is judged on. Synthetic STAT, a temporary INI / var
file / tool table; `linuxcnc.command` raises. Run by test_start_tlo_worker.py.
"""
import atexit
import contextlib
import ctypes
import io
import json
import os
import shutil
import sys
import tempfile
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

try:
    import gcode  # noqa: F401 — the native interpreter
    import linuxcnc
except ImportError as e:
    print(json.dumps({"skip": f"no native LinuxCNC modules: {e}"}))
    sys.exit(0)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
work = Path(tempfile.mkdtemp(prefix="start-probe-"))
atexit.register(shutil.rmtree, work, True)   # one per case: 10 000 were left in /tmp
os.environ["LCNC_LOG_DIR"] = str(work / "logs")

CASES = {
    # name: (program, units, STAT tool_offset Z, STAT gcodes, extra ctx)
    # Codex R51's VP-I20 case: Z max 50, no G43 of its own, started under G43 Z10.
    "inherit_g43": ("G21 G90\nG0 X0 Y0 Z40\nG1 X10 Z45 F100\nM2\n", "mm", 10.0, (430,), {}),
    "inherit_g49": ("G21 G90\nG0 X0 Y0 Z40\nG1 X10 Z45 F100\nM2\n", "mm", 0.0, (490,), {}),
    "unknown": ("G21 G90\nG0 X0 Y0 Z40\nG1 X10 Z45 F100\nM2\n", "mm", 10.0, None, {}),
    "a_w_component": ("G21 G90\nG0 X0 Y0 Z40\nM2\n", "mm", 10.0, (430,), {"a_offset": 0.5}),
    "g53_prefix": ("G21 G90\nG53 G0 Z0\nG0 X0 Y0 Z-60\nM2\n", "mm", 10.0, (430,), {}),
    "percent": ("%\nG21 G90\nG53 G0 Z0\nG0 X1\nM2\n%\n", "mm", 10.0, (430,), {}),
    # a rotary machine: the initcodes carry the rotary sync move, run on the
    # `%` line — it used to be recorded as a phantom point at program 0,0,0
    "percent_rotary": ("%\nG21 G90\nG53 G0 Z0\nG0 X1\nM2\n%\n", "mm", 10.0, (430,), {"rotary": True}),
    # Codex R58 VP-I22: a subroutine's own G43.1 on its line 2 after the
    # init phase, with `%` on text line 1 and after a blank line (the `%`
    # line is sequence 1 either way); a blank line before `%` on a rotary
    # machine (the phantom point must not come back)
    "percent_sub": ("%\nG21 G90\nG0 X0 Y0 Z0\no<r58_child> call\nG0 X10 Z0\nM2\n%\n", "mm", 10.0, (430,),
                    {"subs": {"r58_child.ngc": "o<r58_child> sub\nG43.1 Z20\nG0 X5 Y0 Z0\no<r58_child> endsub\n"}}),
    "percent_sub_blank": ("\n%\nG21 G90\nG0 X0 Y0 Z0\no<r58_child> call\nG0 X10 Z0\nM2\n%\n", "mm", 10.0, (430,),
                          {"subs": {"r58_child.ngc": "o<r58_child> sub\nG43.1 Z20\nG0 X5 Y0 Z0\no<r58_child> endsub\n"}}),
    "percent_rotary_blank": ("\n%\nG21 G90\nG53 G0 Z0\nG0 X1\nM2\n%\n", "mm", 10.0, (430,), {"rotary": True}),
    "percent_then_g43_1": ("%\nG21 G90\nG43.1 Z10\nG0 X0 Y0 Z0\nM2\n%\n", "mm", 10.0, (430,), {}),
    "codex_r56": ("G21 G90\nG49\nG43.1 Z10\nG0 X0 Y0 Z0\nG0 X10 Y0 Z0\nM2\n", "mm", 10.0, (430,), {}),
    "pinned_seed": ("G21 G90\nG0 X0 Y0 Z40\nM2\n", "mm", 10.0, (430,),
                    {"ctx": {"seed_tool": {"applied_tlo": [0, 0, 20], "start_mode": 430, "loaded_tool": 1}}}),
    "pinned_legacy": ("G21 G90\nG0 X0 Y0 Z40\nM2\n", "mm", 10.0, (430,),
                      {"ctx": {"seed_tool": {"applied_tlo": [0, 0, 20], "loaded_tool": 1}}}),
    "gate_override": ("G21 G90\nG0 X0 Y0 Z40\nM2\n", "mm", 99.0, (430,),
                      {"ctx": {"applied_tlo": {"xyz": [0, 0, 30], "mode": 430}}}),
    "no_prefix_10": ("G21 G90\nG49\nG0 X0 Y0 Z40\nG1 X10 Z45 F100\nM2\n", "mm", 10.0, (430,), {}),
    "no_prefix_80": ("G21 G90\nG49\nG0 X0 Y0 Z40\nG1 X10 Z45 F100\nM2\n", "mm", 80.0, (430,), {}),
    # inch machine: Z max 1.2 in, start 0.5 in → Z1 runs at 1.5 in
    "inch": ("G20 G90\nG0 X0 Y0 Z0.5\nG1 Z1 F10\nM2\n", "in", 0.5, (430,), {}),
    # The move after a G43 / an M6 (operator 2026-10-07, haus.ngc L18
    # `G43 Z15. H13`: 0 s, swept at its end only). Started under G49. The
    # offset change is a G43.1 — the same tool_offset callback as a G43 H —
    # because this harness has no tool database: an H or a T other than the
    # seeded spindle tool is a lookup the native interpreter crashes on. The
    # move after it starts where the machine stands — tip Z40 under no
    # offset is Z30 under Z10 — and runs to Z15.
    "g43_mid": ("G21 G90\nG0 X0 Y0 Z40\nG0 X10\nG43.1 Z10\nG0 Z15\nG1 Z5 F100\nM2\n", "mm", 0.0, (490,), {}),
    # An M6 the controller moves nothing at (no TOOL_CHANGE_POSITION): the
    # next move starts where the machine stands. (A bare M6: the spindle
    # tool, no lookup — see above.)
    "m6_in_place": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5\nM2\n", "mm", 0.0, (490,), {}),
    # An M6 names the tool's ROW to the canon (CHANGE_TOOL(slot)), and a row
    # is no tool number once the table is not T1, T2 … in order — a library
    # tool ahead of T1 (the XYZAC sim's table, live 2026-10-09: T1 read as 37)
    # A random toolchanger swaps pocket 0 with the selected pocket: pocket 0
    # (index 0) is the tool already loaded, never "no tool" (Codex R118 VP-I72)
    "m6_random_loaded": ("G21 G90\nG0 X0 Y0 Z-100\nT7 M6\nG43\nG0 X10\nM2\n", "mm", 0.0, (490,),
                         {"emcio": "RANDOM_TOOLCHANGER = 1", "random": True, "tools": [(7, 66), (1, 10), (2, 20)]}),
    "m6_random_swap": ("G21 G90\nG0 X0 Y0 Z-100\nT2 M6\nG43\nG0 X10\nM2\n", "mm", 0.0, (490,),
                       {"emcio": "RANDOM_TOOLCHANGER = 1", "random": True, "tools": [(7, 66), (1, 10), (2, 20)]}),
    # A non-random toolchanger's T0 M6 empties the spindle: tool 0
    "m6_unload": ("G21 G90\nG0 X0 Y0 Z-100\nT1 M6\nG43\nG0 X10\nT0 M6\nG49\nG0 X20\nM2\n", "mm", 0.0, (490,),
                  {"tools": [(1001, 30), (1, 10)]}),
    "m6_row_not_number": ("G21 G90\nG0 X0 Y0 Z-100\nT7 M6\nG43\nG0 X10\nT1 M6\nG43\nG0 X20\nM2\n",
                          "mm", 0.0, (490,), {"tools": [(1001, 30), (1, 10), (7, 66)]}),
    # ...and one it moves the machine at: the next move's start is unknown.
    "m6_tc_position": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5\nM2\n", "mm", 0.0, (490,),
                       {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    # Codex R91 on R92: the G43 in the block of the move (G43 without H takes
    # the spindle tool, T1 Z10 — no lookup), with a feed, before an arc, and
    # alone at the end.
    "g43_g0_block": ("G21 G90\nG0 X0 Y0 Z40\nG0 X10\nG43 G0 Z15\nM2\n", "mm", 0.0, (490,), {}),
    "g43_g1_block": ("G21 G90\nG0 X0 Y0 Z40\nG0 X10\nG43 G1 Z5 F100\nM2\n", "mm", 0.0, (490,), {}),
    "g43_arc": ("G21 G90\nG0 X0 Y0 Z40\nG43\nG2 X10 Y0 I5 J0 F100\nM2\n", "mm", 0.0, (490,), {}),
    "g43_alone": ("G21 G90\nG0 X0 Y0 Z40\nG43\nM2\n", "mm", 0.0, (490,), {}),
    # An unknown start does not become known through a G43 after it.
    "m6_tc_then_g43": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG43\nG0 X10 Z15\nM2\n", "mm", 0.0, (490,),
                       {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    # Codex R92 VP-I51: after an M6 at a tool change position every motion
    # kind stays an unknown start while an axis is stale (feed, arc, G43 then
    # feed, and a rapid after the feed); an absolute move re-establishes the
    # axes it moves, G91 none — also when the G91 is in the block itself.
    "r92_m6_feed": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG1 X10 Y5 Z15 F100\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r92_m6_feed_then_rapid": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG1 X10 Y5 Z15 F100\nG0 Z20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r92_m6_arc": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG2 X10 Y0 I5 J0 F100\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r92_m6_g43_feed": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG43\nG1 X10 Y5 Z15 F100\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "m6_tc_partial": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5\nG0 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "m6_tc_g91": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91\nG0 X10 Y5 Z-5\nG90\nG0 X20 Y5 Z15\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "m6_tc_g91_block": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91 G0 X10 Y5 Z-5\nG0 X5\nG90 G0 X20 Y5 Z15\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    # A G91 block with several motions (a drilling cycle): no axis may come
    # back INSIDE it — the correction at the next line comes too late there.
    "m6_tc_g91_cycle": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91\nG81 X10 Y5 Z-5 R2 F100\nG80\nG90\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    # Codex R93's VP-I51 rests: a G91 / G90 in the move's own block (the mode
    # a block runs in is known only at the next line) and a rotated G54 (an
    # X move changes machine X and Y; Y was never commanded).
    "r93_inline_g91_cycle": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91 G81 X10 Y5 Z-5 R2 F100\nG80\nG0 X5\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r93_separate_g91_cycle": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91\nG81 X10 Y5 Z-5 R2 F100\nG80\nG0 X5\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r93_inline_g91_g28": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91 G28 X10 Y5 Z-5\nG0 X5\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r93_rotated_partial": ("G21 G90\nG10 L2 P1 R45\nG54\nG0 X0 Y0 Z40\nM6\nG0 X10 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r93_unrotated_partial": ("G21 G90\nG10 L2 P1 R0\nG54\nG0 X0 Y0 Z40\nM6\nG0 X10 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r93_rotated_complete": ("G21 G90\nG10 L2 P1 R45\nG54\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r93_g90_same_block": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91\nG0 X1 Y2 Z3\nG90 G0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r93_g90_separate_block": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG91\nG0 X1 Y2 Z3\nG90\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    # Codex R94's VP-I51 rests: a G98 cycle retracts to the height before it —
    # a stale one — G99 to R; a later rotation mixes a stale Y into X. The
    # position controls reach the tool change position by a visible move.
    "r94_g98_cycle": ("G21 G90 G98\nG0 X0 Y0 Z40\nM6\nG81 X10 Y5 Z-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r94_g99_cycle": ("G21 G90 G99\nG0 X0 Y0 Z40\nM6\nG81 X10 Y5 Z-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r94_rotated_after_partial": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10\nG10 L2 P1 R45\nG0 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r94_unrotated_after_partial": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10\nG10 L2 P1 R0\nG0 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r94_rotated_complete": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10\nG10 L2 P1 R45\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r94_g98_cycle_position_control": ("G21 G90 G98\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG81 X10 Y5 Z-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r94_rotated_after_partial_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z0\nG0 X10\nG10 L2 P1 R45\nG0 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    # Own: the believed height BELOW R — the preview retracts to R and its
    # block ends away from where it began, the machine retracts to its real
    # height; the same in the XZ plane (G18: Y is the cycle's axis — Z known
    # before it, so only the cycle's own axis can keep the next move unknown).
    "r94_g98_below_r": ("G21 G90 G98\nG0 X0 Y0 Z0\nM6\nG81 X10 Y5 Z-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r94_g99_below_r": ("G21 G90 G99\nG0 X0 Y0 Z0\nM6\nG81 X10 Y5 Z-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r94_g98_g18_below_r": ("G21 G90 G98 G18\nG0 X0 Y0 Z0\nM6\nG0 Z5\nG81 X10 Z5 Y-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 30 20"}),
    "r94_g99_g18_below_r": ("G21 G90 G99 G18\nG0 X0 Y0 Z0\nM6\nG0 Z5\nG81 X10 Z5 Y-5 R2 F100\nG80\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 30 20"}),
    # Codex R96 VP-I53 rest: any spelling of the number, an expression; VP-I54:
    # a branch that never runs writes nothing.
    "r96_g92_decimal": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG92.0 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_g92_expression": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG[90+2] Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_g10_decimal": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10.0 L20 P1 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_g92_standard": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG92 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_l2_decimal": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10.0 L2 P1 Z30\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_store_decimal": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG28.10\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_branch_not_run": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [0]\nG92 Z10\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_branch_run": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [1]\nG92 Z10\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r96_branch_inactive_l20": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [1]\nG10 L20 P2 Z10\no100 endif\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    # Codex R97 VP-I53 rest: a sign on a number; a write the preview computes
    # equal to the old value inside a branch that runs (G92 Z40 at a believed
    # Z40) — the event is the evidence; G54 again inside a branch, no call.
    # Codex R107 VP-I64: a sign before an expression or a parameter —
    # `G-[-10]` is G10, `G-[-28.1]` G28.1 (natively); the controls spell
    # the codes plainly; `G--10` reads as 10 (a unary sign before a number)
    "r107_inactive_negative": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG-[-10] L20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n",
                               "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r107_inactive_plain": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n",
                            "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r107_inactive_double_minus": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG--10 L20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\n"
                                   "G0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r107_inactive_param": ("G21 G90\nG0 X0 Y0 Z40\nM6\n#1=-10\nG-#1 L20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\n"
                            "G0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r107_store_negative": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG-[-28.1]\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n",
                            "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r107_store_plain": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG28.1\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n",
                         "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    # the refusals: a negative G code (`G-ABS[-10]`, `G-10`)
    "r107_negative_function": ("G21 G90\nG0 X5 Y0 Z0\nG-ABS[-10] L2 P1 X5\nG0 X11\nM2\n", "mm", 0.0, (490,), {}),
    "r107_negative_literal": ("G21 G90\nG0 X5 Y0 Z0\nG-10 L2 P1 X5\nG0 X11\nM2\n", "mm", 0.0, (490,), {}),
    # Codex R107 (the root of VP-I61, in the position-write walk): a remap
    # body numbered past a main line made the walk take that line as run
    # before it ran — with the body's M6 after it, the L20 of L5 from the
    # unknown position was never counted
    # a remap body's G92 (its line 2) from the unknown position — the main
    # file's line 2 is an explicit G10 L2: by number it was taken for that
    # line's and never counted
    "r107_body_g92_numbered_like_explicit": ("G21 G90\nG10 L2 P1 X0\nG0 X0 Y0 Z40\nM6\nM200\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                                             "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                                                 "rs274ngc": "REMAP=M200 modalgroup=10 ngc=bodyg92",
                                                                 "subs": {"bodyg92.ngc": "o<bodyg92> sub\nG92 Z10\no<bodyg92> endsub\nM2\n"}}),
    # a write that runs BEFORE a remap body in its block (G28.1 at the
    # settings step, a motion-group G remap after it) while XYZ are unknown;
    # the body's absolute move makes them known again, its next block runs
    # with none unknown — the write counts under the stale set it ran with
    "r107_write_before_body": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG28.1 G88.1\nG28\nG0 X20\nM2\n",
                               "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                                   "rs274ngc": "REMAP=G88.1 modalgroup=1 ngc=g881",
                                                   "subs": {"g881.ngc": "o<g881> sub\nG0 X1 Y2 Z3\nG0 X4\no<g881> endsub\nM2\n"}}),
    # Codex R108 VP-I65: an explicit write and a remap in ONE block — the
    # body's G92 from the unknown position is a write the line does not show;
    # the same on two lines, M200 alone, and a listed write that is not the
    # body's (an inactive fixture's L20 beside M200: the body's G92 hits the
    # active frame)
    "r108_explicit_and_remap": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 X0 M200\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                                "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                                    "rs274ngc": "REMAP=M200 modalgroup=10 ngc=writer",
                                                    "subs": {"writer.ngc": "o<writer> sub\nG92 Z10\no<writer> endsub\nM2\n"}}),
    "r108_explicit_then_remap": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 X0\nM200\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                                 "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                                     "rs274ngc": "REMAP=M200 modalgroup=10 ngc=writer",
                                                     "subs": {"writer.ngc": "o<writer> sub\nG92 Z10\no<writer> endsub\nM2\n"}}),
    "r108_remap_alone": ("G21 G90\nG0 X0 Y0 Z40\nM6\nM200\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                         "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                             "rs274ngc": "REMAP=M200 modalgroup=10 ngc=writer",
                                             "subs": {"writer.ngc": "o<writer> sub\nG92 Z10\no<writer> endsub\nM2\n"}}),
    "r108_listed_and_remap": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P2 X0 M200\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                              "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                                  "rs274ngc": "REMAP=M200 modalgroup=10 ngc=writer",
                                                  "subs": {"writer.ngc": "o<writer> sub\nG92 Z10\no<writer> endsub\nM2\n"}}),
    # the controls: the main text's own explicit write stays no cause
    "r108_explicit_alone": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 X0\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                            "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    # Codex R109 VP-I65 rest: the same with a PYTHON remap — its execute()
    # keeps the main file's name, with a line number of its own (4) or 0
    **{f"r109_py{'_line4' if arg else ''}_{name}": (prog, "mm", 0.0, (490,), {
        "emcio": "TOOL_CHANGE_POSITION = 0 20 30",
        "rs274ngc": "REMAP=M200 modalgroup=10 python=writer\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
        "subs": {"toplevel.py": "import remap\n",
                 "remap.py": "from interpreter import INTERP_OK\n\ndef writer(self, **words):\n"
                             f"    self.execute('G92 Z10'{', 4' if arg else ''})\n    return INTERP_OK\n"}})
       for arg in (False, True)
       for name, prog in (("explicit_and_remap", "G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 X0 M200\nG0 X10 Y5 Z15\nG0 X20\nM2\n"),
                          ("explicit_then_remap", "G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 X0\nM200\nG0 X10 Y5 Z15\nG0 X20\nM2\n"),
                          ("remap_alone", "G21 G90\nG0 X0 Y0 Z40\nM6\nM200\nG0 X10 Y5 Z15\nG0 X20\nM2\n"),
                          ("listed_and_remap", "G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P2 X0 M200\nG0 X10 Y5 Z15\nG0 X20\nM2\n"),
                          ("explicit_alone", "G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 X0\nG0 X10 Y5 Z15\nG0 X20\nM2\n"))},
    # Codex R110 VP-I65 rest: a program OPENING with the Python remap — the
    # program's start is before its first positive callback (plain, `%`,
    # after modal lines only); its M6 + G92 and its G43.1
    **{f"r110_first_{what}_{frame}": (wrap(prog), "mm", 0.0, (490,), {
        "emcio": "TOOL_CHANGE_POSITION = 0 20 30",
        "rs274ngc": "REMAP=M200 modalgroup=10 python=writer\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
        "subs": {"toplevel.py": "import remap\n",
                 "remap.py": "from interpreter import INTERP_OK\n\ndef writer(self, **words):\n" + body
                             + "    return INTERP_OK\n"}})
       for what, prog, body in (("tc_g92", "M200\nG0 X10 Y5 Z15\nG0 X20\nM2\n",
                                 "    self.execute('M6')\n    self.execute('G92 Z10')\n"),
                                ("g43", "M200\nG0 X0 Y0 Z40\nG0 X10\nM2\n", "    self.execute('G43.1 Z10')\n"))
       for frame, wrap in (("plain", lambda p: p), ("modal", lambda p: "G21 G90\n" + p),
                           ("percent", lambda p: "%\n" + p + "%\n"),
                           ("percent_modal", lambda p: "%\nG21 G90\n" + p + "%\n"))},
    # the start state is taken before the program's first command: a Python
    # remap's G92 first is the same program as a G92 first
    "r110_first_g92_python": ("M200\nG0 X0 Y0 Z0\nG0 X10\nM2\n", "mm", 0.0, (490,), {
        "rs274ngc": "REMAP=M200 modalgroup=10 python=writer\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
        "subs": {"toplevel.py": "import remap\n",
                 "remap.py": "from interpreter import INTERP_OK\n\ndef writer(self, **words):\n"
                             "    self.execute('G92 Z10')\n    return INTERP_OK\n"}}),
    "r110_first_g92_plain": ("G92 Z10\nG0 X0 Y0 Z0\nG0 X10\nM2\n", "mm", 0.0, (490,), {}),
    # Codex R110 VP-I66: a Python remap's execute("M6") (line 0) with the
    # interpreter's own tool-change moves (line −1): kept, at a line of the
    # program — never −1 on the wire
    **{f"r110_py_m6_{name}": ("G21 G90\nG0 X0 Y0 Z40\nM200\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {
        "emcio": emcio, "var": {5181: 10, 5182: 20, 5183: 30},
        "rs274ngc": "REMAP=M200 modalgroup=10 python=writer\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
        "subs": {"toplevel.py": "import remap\n",
                 "remap.py": "from interpreter import INTERP_OK\n\ndef writer(self, **words):\n"
                             "    self.execute('M6')\n    return INTERP_OK\n"}})
       for name, emcio in (("g30", "TOOL_CHANGE_AT_G30 = 1"), ("quill", "TOOL_CHANGE_QUILL_UP = 1"),
                           ("both", "TOOL_CHANGE_AT_G30 = 1\nTOOL_CHANGE_QUILL_UP = 1"))},
    # a Python remap's G43.1 without a line number is the program's tool
    # offset (a row), not the initcodes'
    "r109_py_g43": ("G21 G90\nG0 X0 Y0 Z40\nM200\nG0 X10 Z30\nM2\n", "mm", 0.0, (490,), {
        "rs274ngc": "REMAP=M200 modalgroup=10 python=offset\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
        "subs": {"toplevel.py": "import remap\n",
                 "remap.py": "from interpreter import INTERP_OK\n\ndef offset(self, **words):\n"
                             "    self.execute('G43.1 Z10')\n    return INTERP_OK\n"}}),
    "r107_body_numbers_walk": ("G21 G90\nG0 X0 Y0 Z40\nM200\n\nG10 L20 P2 X0\nG55 G0 X10 Y5 Z15\nG0 X20\nM2\n",
                               "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30",
                                                   "rs274ngc": "REMAP=M200 modalgroup=10 ngc=bodyrun",
                                                   "subs": {"bodyrun.ngc": "o<bodyrun> sub\n(1)\n(2)\n(3)\n(4)\n(5)\n(6)\n"
                                                                           "(seven)\nM6\no<bodyrun> endsub\nM2\n"}}),
    "r97_l_plus_active": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L+20 P1 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_l_plain_active": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P1 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_g_plus_active": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG+92 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_l_plus_explicit": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L+2 P1 Z30\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_l_plus_inactive": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L+20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_store_plus": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG+28.1\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_branch_same_g92": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [1]\nG92 Z40\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_branch_same_l20": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [1]\nG10 L20 P1 Z40\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_branch_different_g92": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [1]\nG92 Z10\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_branch_reselect": ("G21 G90\nG0 X0 Y0 Z40\nM6\no100 if [1]\nG54\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_l_plus_active_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG10 L+20 P1 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_l_plus_inactive_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG10 L+20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_store_plus_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG+28.1\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_branch_same_g92_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\no100 if [1]\nG92 Z40\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r97_branch_same_l20_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\no100 if [1]\nG10 L20 P1 Z40\no100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    # Codex R97 VP-I55 rest: the same arc at F300 — the crossing is no stop
    "r97_arc_braking": ("G21 G90 G18\nG0 X0 Y0 Z40\nG2 X0 Z40 I0 K10 F300\nM2\n", "mm", 0.0, (490,), {}),
    # Codex R96 VP-I55: an arc whose ends lie inside the window (max Z 50)
    # crosses it in its middle — the run stops there, not at its start.
    "r96_arc_interior_limit": ("G21 G90 G18\nG0 X0 Y0 Z40\nG2 X0 Z40 I0 K10 F100\nM2\n", "mm", 0.0, (490,), {}),
    # Own: G76 returns X to its drive line — the start, a stale one — while
    # Z ends at its commanded depth: the end decides, not "moved in the block".
    "r94_g76_returns_x": ("G21 G90 G18\nG0 X0 Y0 Z40\nM6\nS500 M3\nG0 Y3\nG76 $0 P1.5 Z-10 I-1 J0.2 K1\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 10 0 30"}),
    # Codex R95 VP-I53: an offset written from the unknown position after
    # the change (G92, G10 L20 on the active and on an inactive fixture)
    # stays wrong — an absolute move does not repair it; L2 is explicit, but
    # no canon call tells it from an L20 (kept unknown, conservatively); the
    # position controls reach the tool change position by a visible move.
    "r95_g92_from_stale": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG92 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_l20_from_stale": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P1 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_l20_inactive": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_l2_constant": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L2 P1 Z30\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_g92_from_stale_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG92 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_l20_from_stale_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG10 L20 P1 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_l20_inactive_position_control": ("G21 G90\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\nG10 L20 P2 Z10\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    # Own: a comment line after the G10 (its code still reaches the next
    # line), the stored positions G28.1 / G30.1, an offset written BEFORE the
    # change (known), G92.1 (an explicit zero), a G90 after the write (it
    # hides the block's code from the state — the text still sees it), and
    # a main file with an o-word loop (text order lost: callbacks + the note).
    "r95_l20_inactive_comment": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P2 Z10\n(the setup sheet)\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_g28_1_from_stale": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG28.1\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_g30_1_from_stale": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG30.1\nG0 X10 Y5 Z15\nG30\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_g92_before_change": ("G21 G90\nG0 X0 Y0 Z40\nG92 Z10\nM6\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_g92_1_from_stale": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG92.1\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_l20_inactive_hidden": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG10 L20 P2 Z10\nG90\nG0 X10 Y5 Z15\nG55\nG0 X20 Z25\nG0 X30\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_g28_1_hidden": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG28.1\nG90\nG0 X10 Y5 Z15\nG28\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_oword_g92": ("G21 G90\nG0 X0 Y0 Z40\no100 repeat [1]\nM6\no100 endrepeat\nG92 Z10\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_sub_g92": ("G21 G90\nG0 X0 Y0 Z40\nM6\no<setz> call\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                    {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"setz.ngc": "o<setz> sub\nG92 Z10\no<setz> endsub\nM2\n"}}),
    # Codex R98 VP-I53 rest / VP-I56: a call into another file spelled with
    # spaces (whitespace counts nowhere outside a comment) is a call; its
    # G92 is the sub file's line 2 — never the main file's explicit L2.
    "r98_foreign_plain": ("G21 G90\nG10 L2 P1 Z0\nG0 X0 Y0 Z40\nM6\no<touch> call\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                          {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"touch.ngc": "o<touch> sub\nG92 Z40\no<touch> endsub\n"}}),
    "r98_foreign_spaced": ("G21 G90\nG10 L2 P1 Z0\nG0 X0 Y0 Z40\nM6\no<touch> c a l l\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                           {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"touch.ngc": "o<touch> sub\nG92 Z40\no<touch> endsub\n"}}),
    "r98_foreign_spaced_position_control": ("G21 G90\nG10 L2 P1 Z0\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\no<touch> c a l l\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                                            {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"touch.ngc": "o<touch> sub\nG92 Z40\no<touch> endsub\n"}}),
    # Codex R99 VP-I53 rest: an o-word name that is no literal (a sign, a
    # function) — the same sub file `100.ngc` runs natively; and the R97
    # branch with `o+100` numbers (L5 never runs / runs).
    "r99_o_plus": ("G21 G90\nG10 L2 P1 Z0\nG0 X0 Y0 Z40\nM6\no+100 call\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                   {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"100.ngc": "o100 sub\nG92 Z40\no100 endsub\n"}}),
    "r99_o_function": ("G21 G90\nG10 L2 P1 Z0\nG0 X0 Y0 Z40\nM6\noABS[-100] call\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                       {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"100.ngc": "o100 sub\nG92 Z40\no100 endsub\n"}}),
    "r99_o_plus_position_control": ("G21 G90\nG10 L2 P1 Z0\nG0 X0 Y0 Z40\nG0 X0 Y20 Z30\no+100 call\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,),
                                    {"emcio": "TOOL_CHANGE_POSITION = 0 20 30", "subs": {"100.ngc": "o100 sub\nG92 Z40\no100 endsub\n"}}),
    "r99_plus_skip": ("G21 G90\nG0 X0 Y0 Z40\nM6\no+100 if [0]\nG92 Z40\no+100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r99_plus_run": ("G21 G90\nG0 X0 Y0 Z40\nM6\no+100 if [1]\nG92 Z40\no+100 endif\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    "r95_oword_no_write": ("G21 G90\nG0 X0 Y0 Z40\no100 repeat [1]\nM6\no100 endrepeat\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 30"}),
    # Own: a fixture switch to a ROTATED fixture is a rotation change too.
    "r94_fixture_rotated_after_partial": ("G21 G90\nG10 L2 P2 R45\nG0 X0 Y0 Z40\nM6\nG0 X10 Z15\nG55\nG0 Y5 Z20\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    "r94_fixture_rotated_complete": ("G21 G90\nG10 L2 P2 R45\nG0 X0 Y0 Z40\nM6\nG0 X10 Z15\nG55\nG0 X10 Y5 Z20\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 20 0"}),
    # Own: slot 0 of the state's G codes is the LINE NUMBER — the move at
    # line 910 is no G91 block, the one at line 810 under G98 no G81.
    "r94_line_910": ("G21 G90\nG0 X0 Y0 Z40\nM6\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    "r94_line_810_g98": ("G21 G90 G98\nG0 X0 Y0 Z40\nM6\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\nG0 X10 Y5 Z15\nG0 X20\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_POSITION = 0 0 0"}),
    # Codex R92's green controls: the interpreter's own tool-change moves
    "r92_m6_quill": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_QUILL_UP = 1"}),
    "r92_m6_g30_twice": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 Z20\nM6\nG0 X10 Y5\nM2\n", "mm", 0.0, (490,), {"emcio": "TOOL_CHANGE_AT_G30 = 1"}),
    "r92_m6_quill_g30": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5\nM2\n", "mm", 0.0, (490,),
                         {"emcio": "TOOL_CHANGE_QUILL_UP = 1\nTOOL_CHANGE_AT_G30 = 1"}),
    # The interpreter's own G30 move at an M6 (TOOL_CHANGE_AT_G30) is a canon
    # traverse: recorded, and the move after the change starts there.
    "m6_at_g30": ("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10 Y5\nM2\n", "mm", 0.0, (490,),
                  {"emcio": "TOOL_CHANGE_AT_G30 = 1"}),
}

# Codex R177 VP-I130: a limit record is bound to the motion that made it and
# to where it ran. X max 500. The main program's L5 and the subroutine's L5
# share a raw number; the subroutine runs from L3 (its own line 5 is the
# third of its body).
_LIM_SAFE = "G1 X0 F100\nG1 X10\nG1 X20\nG1 X10\n"
_LIM_OUT = "G1 X0 F100\nG1 X10\nG1 X600\nG1 X10\n"


# M1 (machine day 2026-12-05): the work bounds against the native read loop.
# `m1`: the probe reports the bound reached, the witnesses and the stored
# path instead of the payload. The endless programs end ONLY by a bound.
def _m1(prog, **bounds):
    return (prog, "mm", 0.0, (490,), {"m1": True, "ctx": {"work_bounds": bounds}})


CASES.update({
    # an endless loop that moves: the stored-segment bound
    "m1_moving_endless": _m1("G21 G90\nG0 X0 Y0 Z0\n#1=0\no100 while [1]\nG1 X[#1 MOD 50] F100\n"
                             "#1=[#1+1]\no100 endwhile\nM2\n", seg_cap=2000, quiet_ticks=30),
    # endless pure arithmetic, no canon call at all: the quiet bound
    "m1_quiet_pure": _m1("G21 G90\nG0 X0 Y0 Z0\n#1=0\no100 while [1]\n#1=[#1+1]\no100 endwhile\nM2\n",
                         seg_cap=2000, quiet_ticks=3),
    # endless F100 / F101 (Codex R584): millions of canon calls, no stored
    # segment — the quiet bound still ends it
    "m1_quiet_feed": _m1("G21 G90\nG0 X0 Y0 Z0\no100 while [1]\nF100\nF101\no100 endwhile\nM2\n",
                         seg_cap=2000, quiet_ticks=3),
    # finite pure arithmetic over several read checks, then a move: runs
    # through under a bound it does not reach
    "m1_finite_pure": _m1("G21 G90\nG0 X0 Y0 Z0\n#1=0\no100 while [#1 LT 3000000]\n#1=[#1+1]\n"
                          "o100 endwhile\nG1 X10 F100\nM2\n", seg_cap=2000, quiet_ticks=1000),
})


def _lim_child(body, mark=True):
    return ("o<lim_child> sub\n" + ("(WEBUI_SUB=lim_child)\n" if mark else "(no marker)\n") + body
            + ("(WEBUI_SUB_END)\n" if mark else "(no marker)\n") + "o<lim_child> endsub\n")


CASES.update({
    # Codex's case: the subroutine's L5 leaves the window, the main L5 is safe
    "lim_sub": ("G21 G90\nG0 X0 Y0 Z0\no<lim_child> call\nG1 X20 F100\nG1 X30\nG1 X40\nM2\n", "mm", 0.0, (490,),
                {"subs": {"lim_child.ngc": _lim_child(_LIM_OUT)}}),
    # the main program's L5 leaves it, the subroutine's L5 is safe (haus.ngc's case)
    "lim_main": ("G21 G90\nG0 X0 Y0 Z0\no<lim_child> call\nG1 X20 F100\nG1 X600\nG1 X40\nM2\n", "mm", 0.0, (490,),
                 {"subs": {"lim_child.ngc": _lim_child(_LIM_SAFE)}}),
    # both at the one raw number
    "lim_both": ("G21 G90\nG0 X0 Y0 Z0\no<lim_child> call\nG1 X20 F100\nG1 X700\nG1 X40\nM2\n", "mm", 0.0, (490,),
                 {"subs": {"lim_child.ngc": _lim_child(_LIM_OUT)}}),
    # an UNMARKED subroutine: no span names it; the main L5 is a comment, so no
    # line of the program shows the move (its place is known, its line is not)
    "lim_unmarked": ("G21 G90\nG0 X0 Y0 Z0\no<lim_child> call\nG1 X20 F100\n(a comment)\nG1 X40\nM2\n", "mm", 0.0, (490,),
                     {"subs": {"lim_child.ngc": _lim_child(_LIM_OUT, mark=False)}}),
    # two call sites, L3 and L5: two records
    "lim_two_sites": ("G21 G90\nG0 X0 Y0 Z0\no<lim_child> call\nG1 X20 F100\no<lim_child> call\nG1 X40\nM2\n", "mm", 0.0, (490,),
                      {"subs": {"lim_child.ngc": _lim_child(_LIM_OUT)}}),
    # one site run twice (a loop): one record, two stretches
    "lim_loop_site": ("G21 G90\nG0 X0 Y0 Z0\n#1=0\no100 while [#1 LT 2]\no<lim_child> call\nG0 Z1\n#1=[#1+1]\no100 endwhile\nM2\n",
                      "mm", 0.0, (490,), {"subs": {"lim_child.ngc": _lim_child(_LIM_OUT)}}),
    # one site run 40 times: more stretches than a record carries (LIMIT_RUN_CAP)
    "lim_loop_cap": ("G21 G90\nG0 X0 Y0 Z0\n#1=0\no100 while [#1 LT 40]\no<lim_child> call\nG0 Z1\n#1=[#1+1]\no100 endwhile\nM2\n",
                     "mm", 0.0, (490,), {"subs": {"lim_child.ngc": _lim_child(_LIM_OUT)}}),
    # Codex R179: 80 calls, one body line out in X or in Y by turns — two
    # records at the call, 40 stretches each, 32 sent each
    "lim_two_axes_cap": ("G21 G90\nG0 X0 Y0 Z0\n#100=0\no100 while [#100 LT 80]\no<lim_child> call\n#100=[#100+1]\no100 endwhile\nM2\n",
                         "mm", 0.0, (490,), {"subs": {"lim_child.ngc": _lim_child(
                             "G1 X0 Y0 F100\nG1 X[600 * [#100 MOD 2]] Y[600 * [1 - [#100 MOD 2]]]\nG1 X0 Y0\n")}}),
    # a run inside an arc of many segments: its ends survive the decimation
    "lim_arc": ("G21 G90\nG0 X0 Y0 Z0\nG1 X300 F100\nG2 X300 Y0 I200 J0\nG1 X0\nM2\n", "mm", 0.0, (490,), {}),
    # one line run four times in a loop, collinear X400 → X700: the decimation
    # keeps its first and its last point only — and both ends of the stretch
    # that leaves the window (X500 → X600 → X700)
    "lim_collinear": ("G21 G90\nG0 X0 Y0 Z0\nG1 X300 F100\n#1=0\no100 while [#1 LT 4]\nG1 X[400 + #1 * 100]\n"
                      "#1=[#1 + 1]\no100 endwhile\nG1 X0 Y10\nM2\n", "mm", 0.0, (490,), {}),
    # the same with traverses (the stream's own anchors: the ends of a limit stretch)
    "lim_collinear_rapid": ("G21 G90\nG0 X0 Y0 Z0\nG0 X300\n#1=0\no100 while [#1 LT 4]\nG0 X[400 + #1 * 100]\n"
                            "#1=[#1 + 1]\no100 endwhile\nG0 X0 Y10\nG1 X5 F100\nM2\n", "mm", 0.0, (490,), {}),
})

# Verify pairs (plan Fassungen 4–6): the same program at two start offsets;
# test_start_tlo_worker compares the two encoded payloads.
_PAIRS = {
    # Codex R55: equal machine points, different tip — the normalisation
    "r55": "G21 G90\nG53 G0 X0 Y0 Z0\nG53 G0 X10 Y0 Z0\nG49\nG0 Z-40\nG0 Z40\nM2\n",
    # Codex R54: a quadratic dependence through #5422 after G49
    "r54_quadratic": "G21 G90\nG0 X0 Y0 Z0\nG49\n#1=[#5422-10]\nG1 Z[49.999 + #1 * [1-#1]] F100\nM2\n",
    # Codex R53 rest B: G91 after G49 from a start-dependent position
    "r53_rest_b": "G21 G90\nG0 X0 Y0 Z39.990\nG49\nG91\nG1 Z0.009 F100\nM2\n",
    # heavy_test's shape: `%`, a G53 retract, X/Y without Z, then the
    # program's own G43 (the table row) and absolute moves
    "heavy_like": "%\nG21 G90\nG53 G0 Z0\nG0 X5 Y5\nG43\nG0 Z15\nG1 Z-5 F100\nM2\n%\n",
}
for _name, _prog in _PAIRS.items():
    for _z in ("10", "10.005", "20"):
        CASES[f"{_name}@{_z}"] = (_prog, "mm", float(_z), (430,), {})

# M600 in the preview (Codex R102–R104, plan docs/reviews/m600-preview.plan.md):
# the bundled tool_touch_off.ngc through the M600 remap, the toolsetter values
# in the parameter file (the 3-axis sim profile's: setter X10 Y10 at machine
# Z −180, G30 X10), T2 80 mm long in the table. The fast probe starts at
# −180 + 80 + 5 = −95; the trip point is −100.
_TS_VARS = {3004: 2000, 3005: 200, 3006: 3000, 3007: 60, 3009: 3, 3010: 150, 3013: 0, 3014: 0,
            3100: 10, 3101: 10, 3102: -180, 3103: 1, 3104: 5, 3105: 0, 3106: 1, 3107: 5, 3108: 0,
            3109: 0, 3110: 0, 3111: 0, 3112: 0, 3113: 0, 3114: 0, 3115: 0, 3116: 0}
_M600_SUBS = ("tool_length_probe/m600.ngc", "tool_length_probe/tool_touch_off.ngc")
_M600_PROG = "G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG0 X60 Y60\nM2\n"


def _m600(var=None, prog=_M600_PROG, **extra):
    # var={} (an empty dict): the parameter file holds no toolsetter key
    return (prog, "mm", 0.0, (490,), {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=m600",
                                     "bundled": _M600_SUBS,
                                     "var": {} if var == {} else {**_TS_VARS, **(var or {})},
                                     **extra})


CASES.update({
    "m600_known": _m600(),
    # the tool's row is not its number: a library tool ahead of T1 and T2
    # (the XYZAC sim's table, measured live 2026-10-09)
    "m600_row_not_number": _m600(tools=[(1001, 30), (1, 10), (2, 80)]),
    "m600_length_unknown": _m600(tools=[(1, 10), (2, 0)]),
    "m600_setter_above": _m600({3102: 10}),
    # Codex R102: a 1 mm travel from −95 never reaches −100
    "m600_trip_outside": _m600({3007: 1}),
    # the Z limit clamps the travel: to 4 mm (ends at −99) / to 13 mm (−108)
    "m600_clamp_out": _m600(zmin=-101),
    "m600_clamp_in": _m600(zmin=-110),
    # the fast probe reaches −100.5; the slow one would end at −103, past −102.5
    "m600_slow_limit": _m600(zmin=-102.5),
    "m600_single": _m600({3005: 0}),
    "m600_retract_zero": _m600({3009: 0}),
    "m600_feed_zero": _m600({3004: 0}),
    # T2 is the edge finder: its own X/Y, the reference 5 mm higher
    "m600_finder": _m600({3014: 2, 3113: 30, 3114: 40, 3115: 5}),
    "m600_no_back": _m600({3106: 0}),
    # #3106 = 1 from the top of travel with no tool, then T2 (80 mm): the return
    # to the start's X/Y stays at the top — it used to put the new TIP back at
    # the start Z, the nose 80 mm above Z0 (MAX_LIMIT 50): "would exceed Z's
    # positive limit" (operator decision 2026-11-05, Codex Q306-1)
    "m600_top_longer": _m600(prog="G21 G90\nG53 G0 X50 Y50\nG53 G0 Z0\nT2 M600\nG0 X60 Y60\nM2\n"),
    "m600_no_prepos": _m600({3108: 1}),
    # T2 is 6 mm across: 50 % of it, towards X+
    "m600_diameter": _m600({3111: 5, 3112: 50, 3013: 1}),
    # M601: the same routine in manual mode (#2000 = 0) — no G30, no way back
    "m601_known": ("G21 G90\nG0 X50 Y50 Z-100\nT2 M601\nG0 X60 Y60\nM2\n", "mm", 0.0, (490,),
                   {"rs274ngc": "REMAP=M601 modalgroup=6 ngc=m601",
                    "bundled": ("tool_length_probe/m601.ngc", "tool_length_probe/tool_touch_off.ngc"),
                    "var": _TS_VARS}),
    # two M600 lines: no unique call site — the routine's M6 names no line
    # (the text scan finds both)
    "m600_twice": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG0 X60\nT1 M600\nG0 X70\nM2\n"),
    # the gateway's word that the toolsetter values are unknown: nothing from
    # the routine's start on
    "m600_basis_unknown": _m600(ctx={"toolsetter_unpredictable": "toolsetter_unknown"}),
    # the gateway's basis (plan section 2): confirmed values patched over a
    # parameter file whose own lines differ (the gateway wrote them, the
    # interpreter never took them) — the preview reads the booked ones
    "m600_basis_patched": _m600({3102: -150, 3007: 1}, ctx={"toolsetter": {
        "version": 3, "patches": {"3102": "-180.000000", "3007": "60.000000", "3116": "0.000000"},
        "unpredictable": None, "view": {"state": "confirmed", "unknown": [], "assumed": [], "origin": "applied", "t": 5.0}}}),
    # the file lacks every key and no basis says otherwise: never stored
    "m600_not_set_up": _m600(var={}, ctx={"toolsetter": {
        "version": 1, "patches": {"3116": "0.000000"}, "unpredictable": "toolsetter_not_set_up",
        "view": {"state": "not_set_up", "unknown": [], "assumed": []}}}),
    # an M600 remap that is NOT the suite's (M600 plan, section 4): the
    # preview cannot know what the call does — nothing from it on
    "m600_foreign": ("G21 G90\nG0 X50 Y50 Z-100\nG1 X55 F100\nT2 M600\nG0 X60 Y60\nM2\n", "mm", 0.0, (490,),
                     {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc",
                      "subs": {"othertc.ngc": "o<othertc> sub\nG53 G0 Z0\nM6\no<othertc> endsub\nM2\n"}}),
    # ...in a program with o-words: its lines need not run in text order —
    # from the program's start
    "m600_foreign_oword": ("G21 G90\nG0 X50 Y50 Z-100\no100 if [1]\nT2 M600\no100 endif\nG0 X60 Y60\nM2\n",
                           "mm", 0.0, (490,),
                           {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc",
                            "subs": {"othertc.ngc": "o<othertc> sub\nM6\no<othertc> endsub\nM2\n"}}),
    # Codex R105 (found with VP-I61): the call site read the interpreter's way
    # — `T2M600` is the M600 line; beside a second M600 line neither is
    # unique, so neither call gets a line (the regex missed `T2M600` and put
    # both calls on the other line)
    "m600_compact": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2M600\nG0 X60 Y60\nM2\n"),
    "m600_compact_pair": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2M600\nG0 X60\nT1 M600\nG0 X70\nM2\n"),
    # Codex R106: a literal that reads as 600 needs no "600" (M599.99999):
    # beside T1 M600 neither call is unique; alone it is the site
    "m600_near_pair": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M599.99999\nG0 X60\nT1 M600\nG0 X70\nM2\n"),
    "m600_near_single": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M599.99999\nG0 X60\nM2\n"),
    # Codex R106, the rests of VP-I59 / VP-I61: a remap whose body writes
    # #3009, and one whose body calls a foreign M600 — the text says M200
    "remap_write": ("G21 G90\nG0 X0 Y0 Z0\nM200\nG0 X#3009\nM2\n", "mm", 0.0, (490,),
                    {"var": {3009: 3}, "rs274ngc": "REMAP=M200 modalgroup=10 ngc=setter_write",
                     "subs": {"setter_write.ngc": "o<setter_write> sub\n#3009=4\no<setter_write> endsub\nM2\n"}}),
    "foreign_remap_nested": ("G21 G90\nG0 X50 Y50 Z-100\nM200\nG0 X60 Y60\nM2\n", "mm", 0.0, (490,),
                             {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc\nREMAP=M200 modalgroup=10 ngc=wrapper",
                              "subs": {"othertc.ngc": "o<othertc> sub\nG53 G0 Z0\no<othertc> endsub\nM2\n",
                                       "wrapper.ngc": "o<wrapper> sub\nT2 M600\no<wrapper> endsub\nM2\n"}}),
    # an M whose value the text does not settle is no M98 without a P word:
    # the interpreter refuses it (RemapEnv.word_keys relies on it)
    "m98_param_no_p": ("G21 G90\n#1=98\nM#1\nG0 X1 Y0 Z0\nM2\n", "mm", 0.0, (490,), {}),
    # Codex R105 VP-I63: the same tool measured twice — predicted, then (#3007
    # = 1) not; VP-I62: the routine before the first drawn point, unknown
    "m600_repeat": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG0 X60\n#3007=1\nT2 M600\nG0 X70\nM2\n"),
    # The braking range (docs/reviews/parity-ef.plan.md F2): the XYZAC sim's Z
    # (100 mm/s, 500 mm/s², OFFSET_AV_RATIO 0.2) and a 1 ms servo period — the
    # fast probe (F2000) brakes up to 2.911 mm past the trip point, the slow one
    # (F200) 0.041 mm. Without these INI values (every other case) the range has
    # no brake leg and says so.
    "m600_band": _m600(zvmax=100, axis_z="MAX_ACCELERATION = 500\nOFFSET_AV_RATIO = 0.2",
                       ini="[EMCMOT]\nSERVO_PERIOD = 1000000"),
    "m600_band_no_rho": _m600(zvmax=100, axis_z="MAX_ACCELERATION = 500",
                              ini="[EMCMOT]\nSERVO_PERIOD = 1000000"),
    # [TRAJ] caps both: 20 mm/s, 250 mm/s² (in the first TRAJ block — LinuxCNC
    # reads a section that occurs twice in its first block only)
    "m600_band_traj": _m600(zvmax=100, axis_z="MAX_ACCELERATION = 500\nOFFSET_AV_RATIO = 0.2",
                            ini="[EMCMOT]\nSERVO_PERIOD = 1000000",
                            traj="MAX_LINEAR_VELOCITY = 20\nMAX_LINEAR_ACCELERATION = 250"),
    # the "slow" probe faster than the fast one: its leg is the longer
    "m600_band_slow_faster": _m600({3005: 3000}, zvmax=100,
                                   axis_z="MAX_ACCELERATION = 500\nOFFSET_AV_RATIO = 0.2",
                                   ini="[EMCMOT]\nSERVO_PERIOD = 1000000"),
    # a 2 mm retract inside the 2.844 mm range: the slow probe may start tripped
    "m600_band_retract_short": _m600({3009: 2}, zvmax=100,
                                     axis_z="MAX_ACCELERATION = 500\nOFFSET_AV_RATIO = 0.2",
                                     ini="[EMCMOT]\nSERVO_PERIOD = 1000000"),
    # Z limit −104: the slow probe ends at −103 from a stop at the trip point,
    # at −105.91 from the deepest stop — it may be refused; the fast probe's
    # travel is clamped to 7 mm (end −102), so its leg stops there
    "m600_band_limit": _m600(zmin=-104, zvmax=100,
                             axis_z="MAX_ACCELERATION = 500\nOFFSET_AV_RATIO = 0.2",
                             ini="[EMCMOT]\nSERVO_PERIOD = 1000000"),
    # Codex R124's follow-ups: a sentence that computes with the measured
    # value, and a branch on it — the path after the measurement depends on it
    "m600_band_computed": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG1 X[150 + 100 * [#5063 + 100]] F100\n"
                                     "o1 if [#5063 LT -100.05]\nG1 X50 F100\no1 else\nG1 X150 F100\no1 endif\nM2\n",
                                zvmax=100, axis_z="MAX_ACCELERATION = 500\nOFFSET_AV_RATIO = 0.2",
                                ini="[EMCMOT]\nSERVO_PERIOD = 1000000"),
    "m600_unknown_first": _m600(prog="G21 G90\nT2 M600\nG0 X60 Y60 Z-100\nG0 X70\nM2\n",
                                ctx={"toolsetter_unpredictable": "toolsetter_unknown"}),
    # a move past Z max (50) after the call: a violation where the measurement
    # is predicted, no verdict where it is not
    "m600_known_then_high": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG0 X60 Y60 Z200\nM2\n"),
    "m600_unknown_then_high": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG0 X60 Y60 Z200\nM2\n",
                                    tools=[(1, 10), (2, 0)]),
    # a G92 after the stop: every axis is unknown already, for the probe's
    # reason — no offset line of its own
    "m600_unknown_then_g92": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG92 Z5\nG0 X70\nM2\n",
                                   tools=[(1, 10), (2, 0)]),
    # the canon's pairing rule on a synthetic call: the marker pairs with the
    # FIRST G43 of the call only, and one left open dies with the call
    "toollen_pairing": ("G21 G90\nG0 X0 Y0 Z0\no<tl_pair> call\nG43 H2\nG0 X5\no<tl_open> call\nG43 H1\nG0 X6\nM2\n",
                        "mm", 0.0, (490,), {"subs": {
                            "tl_pair.ngc": "o<tl_pair> sub\n(WEBUI_SUB=tl_pair)\n(WEBUI_TOOLLEN_TABLE)\n"
                                           "T2 M6\nG43 H2\nG0 X1\nG43 H1\nG0 X2\n(WEBUI_SUB_END)\no<tl_pair> endsub\nM2\n",
                            "tl_open.ngc": "o<tl_open> sub\n(WEBUI_SUB=tl_open)\n(WEBUI_TOOLLEN_TABLE)\n"
                                           "G0 X3\n(WEBUI_SUB_END)\no<tl_open> endsub\nM2\n"}}),
    # a G43 after the call is no table-length claim of the routine's
    "m600_g43_after": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M600\nG43 H2\nG0 X60 Y60\nM2\n"),
    "m600_t0": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT0 M600\nG0 X60 Y60\nM2\n"),
    # Codex R107: the interpreter names the main-file line it runs
    # (gcode_canon.main_line) — a call from another remap's body (Codex's
    # `sequence_named_body`: M200 → `o<m600> call`, a T2 M600 after M2 never
    # runs), from a called file, a loop, an inline sub, an M98 sub, and a `%`
    # file with CRLF and a UTF-8 comment (a frame's position is a byte offset)
    "m600_via_other_remap": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nT2 M200\nG0 X60\nM2\nT2 M600\n",
                                  rs274ngc="REMAP=M600 modalgroup=6 ngc=m600\nREMAP=M200 modalgroup=10 ngc=wrapper",
                                  subs={"wrapper.ngc": "o<wrapper> sub\no<m600> call\no<wrapper> endsub\nM2\n"}),
    "m600_ext_call": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\no<ext> call\nG0 X60\nM2\n",
                           subs={"ext.ngc": "o<ext> sub\nT2 M600\no<ext> endsub\nM2\n"}),
    "m600_loop": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\n#1=0\no10 while [#1 LT 2]\nT2 M600\nG0 X60\n"
                            "#1=[#1+1]\no10 endwhile\nM2\n"),
    "m600_inline_sub": _m600(prog="o<s> sub\nT2 M600\no<s> endsub\nG21 G90\nG0 X50 Y50 Z-100\no<s> call\n"
                                  "G0 X60\nM2\n"),
    "m600_m98": _m600(prog="G21 G90\nG0 X50 Y50 Z-100\nM98 P100\nG0 X60\nM2\nO100\nT2 M600\nM99\n"),
    "m600_pct_crlf": _m600(prog="%\r\n(\u00e4\u00f6\u00fc \u00fcn\u00efc\u00f6d\u00e9)\r\nG21 G90\r\n"
                                "G0 X50 Y50 Z-100\r\nT2 M600\r\nG0 X60\r\nM2\r\n%\r\n"),
    # a foreign M600 whose body moves nothing the preview sees: the next main
    # line is the boundary (text order); one called in a body's branch the
    # preview does not take — the run may (#5399 is a run's input)
    "foreign_silent_body": ("G21 G90\nG0 X50 Y50 Z-100\nM600\nG0 X60 Y60\nM2\n", "mm", 0.0, (490,),
                            {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc",
                             "subs": {"othertc.ngc": "o<othertc> sub\n#1=5\no<othertc> endsub\nM2\n"}}),
    "foreign_in_branch": ("G21 G90\nG0 X50 Y50 Z-100\nM200\nG0 X60 Y60\nM2\n", "mm", 0.0, (490,),
                          {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc\nREMAP=M200 modalgroup=10 ngc=wrapper",
                           "subs": {"othertc.ngc": "o<othertc> sub\nG53 G0 Z0\no<othertc> endsub\nM2\n",
                                    "wrapper.ngc": "o<wrapper> sub\no1 if [#5399 EQ 1]\nM600\no1 endif\n"
                                                   "o<wrapper> endsub\nM2\n"}}),
    # Codex R107: a foreign M600 called from a body numbered like the main
    # line before it (no next_line at all) — and later: a main line with
    # motion first, the body's G53 move at its line 2
    "foreign_remap_late": ("G21 G90\nG0 X50 Y50 Z-100\nG0 X55\n\nM200\nG0 X60 Y60\nM2\n", "mm", 0.0, (490,),
                           {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc\nREMAP=M200 modalgroup=10 ngc=wrapper",
                            "subs": {"othertc.ngc": "o<othertc> sub\nG53 G0 Z0\no<othertc> endsub\nM2\n",
                                     "wrapper.ngc": "o<wrapper> sub\nG0 X57\nM600\no<wrapper> endsub\nM2\n"}}),
    # Codex VP103-01: the program reads the probe result after the call, in
    # G54 Z10 and G92 Z−5; earlier results must not count
    "m600_result": _m600(ctx={"var_patches": {**{str(b + j): "0" for b in range(5220, 5381, 20)
                                                  for j in range(1, 11)}, "5223": "10"}}, prog=(
        "G21 G90\n#5063 = -999\n#5070 = 0\nG0 X50 Y50 Z-100\nG92 Z-95\nT2 M600\n"
        "o100 if [#5070 EQ 1]\n  G0 X5\no100 else\n  G0 X7\no100 endif\n"
        "G0 Y[#5063]\nM2\n")),
})

# Codex R105 VP-I59 / VP-I61: which spellings of a parameter setting and of
# an M word the interpreter takes (scripts/test_fixtures/nc_spellings.json) —
# a setting of #3009 (3 before it) read back by `G0 X#3009`; an M word with a
# foreign M600 remap (no suite marker), whose call the preview must name.
_SPELL = json.loads((HERE.parent / "scripts" / "test_fixtures" / "nc_spellings.json").read_text())
for _n, _a in _SPELL["assign"].items():
    CASES["assign_" + _n] = ("G21 G90\n#3009 = 3\n" + _a + "\nG0 X#3009 Y0 Z0\nM2\n", "mm", 0.0, (490,), {})
for _n, _c in _SPELL["mword"].items():
    CASES["mword_" + _n] = ("G21 G90\nG0 X50 Y50 Z-100\nG1 X55 F100\n" + _c + "\nG0 X60 Y60\nM2\n",
                            "mm", 0.0, (490,),
                            {"rs274ngc": "REMAP=M600 modalgroup=6 ngc=othertc",
                             "subs": {"othertc.ngc": "o<othertc> sub\nG53 G0 Z0\no<othertc> endsub\nM2\n",
                                      "child.ngc": "o<child> sub\nT2 M600\no<child> endsub\nM2\n"}})

# parity-ef plan E (the program's start-dependent beginning, E10): started
# under G49 from the believed start, program zero.
_E = lambda prog, **extra: (prog, "mm", 0.0, (490,), extra)
_PY683 = ("from interpreter import INTERP_OK\n\n"
          "def g683(self, **words):\n    a = self.AA_current\n    return INTERP_OK\n")
_SUITE_PY = {"rs274ngc": "REMAP=M683 modalgroup=10 python=g683\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
             "subs": {"toplevel.py": "import remap\n", "remap.py": _PY683},
             "suite_py": {"g683": [3, 4, 5]}, "rotary": True}
CASES.update({
    # 1 / 15: Codex's RDP counterexample (VP122-01)
    "e_g53_rdp": _E("G21 G90\nG53 G0 Z0\nG0 X0\nG0 Y0\nG0 X10\nM2\n"),
    # 2
    "e_single": _E("G21 G90\nG0 X10\nG0 Y20\nG1 Z-5 F100\nM2\n"),
    # Codex R133's counterexamples (VP-I83..VP-I89), verbatim
    "r133_first_g1_xyz": _E("G21 G90\nG1 X0 Y0 Z0 F100\nG1 X10\nM2\n"),
    "r133_first_g1_x_control": _E("G21 G90\nG1 X0 F100\nG1 Y0 Z0\nG1 X10\nM2\n"),
    "r133_g43_before_first": _E("G21 G90\nG43.1 Z10\nG0 X10\nG0 Y0 Z0\nM2\n"),
    "r133_g43_after_first_control": _E("G21 G90\nG0 X10\nG43.1 Z10\nG0 Y0 Z0\nM2\n"),
    "r133_g55_before_first": _E("G21 G90\nG10 L2 P2 X5 Y6 Z7\nG55\nG0 X10\nG0 Y0 Z0\nM2\n"),
    "r133_m6_before_first": ("G21 G90\nM6\nG91 G0 X10\nG0 Y10\nM2\n", "mm", 0.0, (490,),
                             {"emcio": "TOOL_CHANGE_POSITION = 50 50 50"}),
    "r133_world_before_first": ("G21 G90\nG0 X10\nG0 Y10\nM2\n", "mm", 0.0, (490,), {"ctx": {"kins_type": 1}}),
    # Codex R134 (VP-I84/I86 at K = 0): the first move after a tool change at
    # a position no parse sees, its XYZ end commanded whole — nothing after
    # it depends on the start, the move itself starts from the unknown
    "r134_m6_first_absolute": ("G21 G90\nM6\nG0 X10 Y20 Z30\nG0 X20\nM2\n", "mm", 0.0, (490,),
                               {"emcio": "TOOL_CHANGE_POSITION = 50 50 50"}),
    "r134_m6_only_absolute": ("G21 G90\nM6\nG0 X10 Y20 Z30\nM2\n", "mm", 0.0, (490,),
                              {"emcio": "TOOL_CHANGE_POSITION = 50 50 50"}),
    "r133_g93_no_limits": _E("G21 G90 G93\nG1 X10 F2\nG1 Y10 F2\nM2\n"),
    "r133_store_before_first_absolute": _E("G21 G90\no100 sub\nG30.1\no100 endsub\no100 call\nG0 X0 Y0 Z0\nG30\nM2\n"),
    "r133_store_after_known_control": _E("G21 G90\no100 sub\nG30.1\no100 endsub\nG0 X0 Y0 Z0\no100 call\nG30\nM2\n"),
    "r133_untracked_writes": _E("G21 G90\nG0 Z0\no100 sub\nG30.1\no100 endsub\no100 call\nG0 X10 Y0 Z0\nG0 X20\nM2\n"),
    # a range that starts after K (VP-I87): moves enough after the beginning
    "r133_range_after_k": _E("G21 G90\nG0 X10\nG0 Y0 Z0\nG0 X20\nG0 X30\nG0 X40\nM2\n"),
    # a called file and a remap body that store the position: the flag, the
    # file followed; the same file storing nothing: none
    "r133_foreign_write": _E("G21 G90 G54\nG0 X0 Y0 Z100\no<sq> call\nM2\n",
                             subs={"sq.ngc": "o<sq> sub\nG30.1\no<sq> endsub\nM2\n"}),
    "r133_remap_write": _E("G21 G90\nG0 Z5\nM200\nG0 X0 Y0 Z0\nG28\nM2\n",
                           rs274ngc="REMAP=M200 modalgroup=10 ngc=writer",
                           subs={"writer.ngc": "o<writer> sub\nG28.1\no<writer> endsub\nM2\n"}),
    "r133_remap_no_write": _E("G21 G90\nG0 Z5\nM200\nG0 X0 Y0 Z0\nM2\n",
                              rs274ngc="REMAP=M200 modalgroup=10 ngc=mover",
                              subs={"mover.ngc": "o<mover> sub\nG0 Z7\no<mover> endsub\nM2\n"}),
    # an inline sub that writes nothing, and one that writes explicitly: no flag
    "r133_inline_no_write": _E("G21 G90\no100 sub\nG0 Z5\no100 endsub\no100 call\nG0 X0 Y0 Z0\nM2\n"),
    "r133_inline_explicit_write": _E("G21 G90\no100 sub\nG10 L2 P1 X1 Y2 Z3\no100 endsub\no100 call\nG0 X0 Y0 Z0\nM2\n"),
    # the base sweep's first pose: K, a move after it
    "e_base_first": _E("G21 G90\nG0 X10\nG0 Y20 Z-5\nG0 Y0 Z0\nM2\n"),
    # 3: a turned fixture — X/Y unknown at the first move, Z still dependent
    "e_rotated": _E("G21 G90\nG10 L2 P1 R30\nG0 X5 Y5\nG0 Z5\nM2\n"),
    # 4
    "e_g91": _E("G21 G90\nG91 G0 X10\nG90 G0 Y5\nM2\n"),
    # 5: G28 / G30 legs (G28 at 1 2 3, G30 at 10 20 30)
    "e_g28_none": _E("G21 G90\nG28\nM2\n", var={5161: 1, 5162: 2, 5163: 3}),
    "e_g28_z": _E("G21 G90\nG28 Z10\nM2\n", var={5161: 1, 5162: 2, 5163: 3}),
    "e_g28_g91_z0": _E("G21 G91\nG28 Z0\nG90\nM2\n", var={5161: 1, 5162: 2, 5163: 3}),
    "e_g30_xy": _E("G21 G90\nG30 X5 Y5\nM2\n", var={5181: 10, 5182: 20, 5183: 30}),
    # 6: an M6 at a tool change position after the beginning — unknown, never dependent
    "e_m6_tc": _E("G21 G90\nG0 X0 Y0 Z40\nM6\nG0 X10\nM2\n", emcio="TOOL_CHANGE_POSITION = 50 50 50"),
    # 7: the word, never the value
    "e_g0x0": _E("G21 G90\nG0 X0\nM2\n"),
    # 8: a G43 and a fixture switch carry the mask
    "e_g43_fixture": _E("G21 G90\nG0 X0\nG43.1 Z10\nG55\nG0 X5\nG0 Y0\nM2\n"),
    # 9: G92 from a dependent X
    "e_g92": _E("G21 G90\nG0 Z10\nG92 X0\nG0 Y5\nG0 X3\nM2\n"),
    # 10: position reads
    "e_read_dep": _E("G21 G90\nG0 Z10\n#1 = #5420\nG0 X[#1+5]\nM2\n"),
    "e_read_known": _E("G21 G90\nG0 X0 Y0 Z10\n#1 = #5420\nG0 X[#1+5]\nM2\n"),
    "e_read_same_line": _E("G21 G90\nG0 Z10\nG0 X[#5420+5]\nM2\n"),
    "e_read_named": _E("G21 G90\nG0 X0 Z10\n#1 = #<_y>\nG0 X5\nM2\n"),
    "e_read_inline": _E("G21 G90\no100 sub\n#1 = #5421\no100 endsub\nG0 X0 Y0 Z10\no100 call\nG0 X5\nM2\n"),
    # 12: a remap body that reads (ordered), the axis dependent / known
    "e_remap_read": _E("G21 G90\nG0 Z10\nM200\nG0 X5\nM2\n", rs274ngc="REMAP=M200 modalgroup=10 ngc=reader",
                       subs={"reader.ngc": "o<reader> sub\n#1 = #5420\no<reader> endsub\nM2\n"}),
    "e_remap_read_known": _E("G21 G90\nG0 X0 Y0 Z10\nM200\nG0 X5\nM2\n",
                             rs274ngc="REMAP=M200 modalgroup=10 ngc=reader",
                             subs={"reader.ngc": "o<reader> sub\n#1 = #5420\no<reader> endsub\nM2\n"}),
    # 12a–12d: a bound Python reader of the rotaries (a synthetic suite)
    "e_py_rotary_known": _E("G21 G90\nG0 X0 Y0 Z10\nM683\nG0 X5\nM2\n", **_SUITE_PY),
    "e_py_rotary_tc6": _E("G21 G90\nG0 X0 Y0 Z10\nM6\nG0 X10 Y10 Z20\nM683\nG0 X5\nG0 A0\nG0 X6\nM2\n",
                          emcio="TOOL_CHANGE_POSITION = 50 50 50 0 0 0", **_SUITE_PY),
    "e_py_rotary_tc3": _E("G21 G90\nG0 X0 Y0 Z10\nM6\nG0 X10 Y10 Z20\nM683\nG0 X5\nM2\n",
                          emcio="TOOL_CHANGE_POSITION = 50 50 50", **_SUITE_PY),
    "e_py_rotary_inline_tc3": _E("G21 G90\no100 sub\nM683\no100 endsub\nG0 X0 Y0 Z10\no100 call\nG0 X5\nM2\n",
                                 emcio="TOOL_CHANGE_POSITION = 50 50 50", **_SUITE_PY),
    "e_py_rotary_inline_tc6": _E("G21 G90\no100 sub\nM683\no100 endsub\nG0 X0 Y0 Z10\no100 call\nG0 X5\nM2\n",
                                 emcio="TOOL_CHANGE_POSITION = 50 50 50 0 0 0", **_SUITE_PY),
    "e_py_unbound": _E("G21 G90\nG0 Z10\nM683\nG0 X5\nM2\n",
                       **{**_SUITE_PY, "suite_py": None}),
    # E4a, the REAL suite remaps: loaded by the interpreter from the
    # repository's twp/python (no remap called — the binding at the first
    # callback is the point)
    "e_twp_real_bind": _E("G21 G90\nG0 X0 Y0 Z10\nM2\n", rotary=True,
                          rs274ngc="\n".join(f"REMAP={c} modalgroup={g} python={fn}" for c, g, fn in (
                              ("M530", 10, "g53x_core"), ("G68.2", 1, "g682"), ("G68.3", 1, "g683"),
                              ("G68.4", 1, "g684"), ("M469", 10, "g69_core"), ("M535", 10, "twp_touchoff"))),
                          ini=(f"[TWP]\nPRIMARY = C\nSECONDARY = B\n[KINS]\nKINEMATICS = xyzacb_trsrn\n"
                               f"[AXIS_B]\nMIN_LIMIT = -120\nMAX_LIMIT = 120\n"
                               f"[AXIS_C]\nMIN_LIMIT = -320\nMAX_LIMIT = 320\n"
                               f"[PYTHON]\nPATH_APPEND = {HERE.parent}/examples/sim_config/twp/python\n"
                               f"TOPLEVEL = {HERE.parent}/examples/sim_config/twp/python/toplevel.py\n")),
    # Codex R132 VP-I78: a read BEFORE the program's first callback
    "e_read_first": _E("#1=#5420\nG0 X[#1+5] Y0 Z0\nG0 X10\nM2\n"),
    "e_read_first_named": _E("#1=#<_x>\nG0 X[#1+5] Y0 Z0\nG0 X10\nM2\n"),
    "e_read_first_modal": _E("G21 G90\n#1=#5420\nG0 X[#1+5] Y0 Z0\nG0 X10\nM2\n"),
    "e_read_first_same": _E("G21 G90 #1=#5420\nG0 X[#1+5] Y0 Z0\nG0 X10\nM2\n"),
    "e_read_first_blank": _E("\n#1=#5420\nG0 X[#1+5] Y0 Z0\nG0 X10\nM2\n"),
    "e_read_first_pct": _E("%\n#1=#5420\nG0 X[#1+5] Y0 Z0\nG0 X10\nM2\n%\n"),
    "e_read_first_motion": _E("G0 X[#5420+5] Y0 Z0\nG0 X10\nM2\n"),
    # Codex R132 VP-I79: an M6 at a tool change position while X/Y depend on
    # the start, and before the first move
    "e_m6_early": _E("G21 G90\nG53 G0 Z0\nM6\nG91 G0 X10\nG0 Y10\nM2\n", emcio="TOOL_CHANGE_POSITION = 50 50 50"),
    "e_m6_first": _E("G21 G90\nM6\nG91 G0 X10\nG0 Y10\nM2\n", emcio="TOOL_CHANGE_POSITION = 50 50 50"),
    # Codex R132 VP-I80: the interpreter's words unavailable (injected)
    "e_no_interp": _E("G21 G90\nG53 G0 Z0\nG0 X10\nM2\n", no_interp=True),
    "e_with_interp": _E("G21 G90\nG53 G0 Z0\nG0 X10\nM2\n"),
    # Codex R132 VP-I81: a switchable kinematics, its live type not read
    "e_kins_unknown": _E("G21 G90\nG53 G0 Z0\nG0 X10\nM2\n", ctx={"kins_type": None},
                         ini="[KINS]\nKINEMATICS = xyzac-trt-kins sparm=identityfirst\n"),
    "e_kins_zero": _E("G21 G90\nG53 G0 Z0\nG0 X10\nM2\n", ctx={"kins_type": 0},
                      ini="[KINS]\nKINEMATICS = xyzac-trt-kins sparm=identityfirst\n"),
    "e_kins_fixed": _E("G21 G90\nG53 G0 Z0\nG0 X10\nM2\n", ctx={"kins_type": None}),
    # Codex R132 point 8: writes in the beginning a text out of order cannot
    # place — named only where a beginning exists (the TWP corpus commands
    # X, Y, Z first: none)
    "e_foreign_known_start": _E("G21 G90 G54\nG0 X0 Y0 Z100\no<sq> call\nM2\n",
                                subs={"sq.ngc": "o<sq> sub\nG1 X10 F100\no<sq> endsub\nM2\n"}),
    "e_foreign_dep_start": _E("G21 G90 G54\nG0 Z100\no<sq> call\nM2\n",
                              subs={"sq.ngc": "o<sq> sub\nG1 X10 F100\no<sq> endsub\nM2\n"}),
    # 13: a world labeling at the start
    "e_world_start": _E("G21 G90\nG0 X5 Y5\nG0 Z5\nM2\n", ctx={"kins_type": 1}),
    # 15 (b): one mask over a run — an arc in XY with Z dependent (outside
    # its plane: in scope) — decimates exactly as with Z known
    "e_arc_dep": _E("G21 G90\nG0 X10 Y0\nG3 X-10 Y0 I-10 J0 F100\nG3 X10 Y0 I10 J0\nM2\n"),
    "e_arc_known": _E("G21 G90\nG0 X10 Y0 Z0\nG3 X-10 Y0 I-10 J0 F100\nG3 X10 Y0 I10 J0\nM2\n"),
    # an arc whose plane holds a dependent axis: unknown, never shifted
    "e_arc_plane_dep": _E("G21 G90\nG0 X10 Z5\nG3 X-10 Y0 I-10 J0 F100\nG0 X0 Y0\nM2\n"),
    # 16: the time basis
    "e_time_a": _E("G21 G90\nG1 X0 F100\nG1 Y0 F200\nM2\n"),
    "e_time_b": _E("G21 G90\nG1 X0 F200\nG1 Y0 F100\nM2\n"),
    "e_first_g1": _E("G21 G90\nG1 X0 F100\nM2\n"),
    "e_g93": _E("G21 G90 G93\nG1 X10 F2\nM2\n"),
    "e_g93_limits": _E("G21 G90 G93\nG1 X10 F2\nM2\n", traj="MAX_LINEAR_VELOCITY = 20"),
    "e_g95": _E("G21 G90 G95 S1000 M3\nG1 X10 F0.1\nM2\n"),
    # 18: dependent to the end
    "e_all_dep": _E("G21 G90\nG91 G0 X10\nG0 Y10\nM2\n"),
    # the limits: a dependent axis gives no verdict, a known one does
    "e_limit_dep": _E("G21 G90\nG91 G0 X600\nM2\n"),
    "e_limit_known": _E("G21 G90\nG0 X600\nM2\n"),
    # 11: the routine's return takes the saved state (#3106 1 / 0)
    "e_m600_return": _m600(prog="G21 G90\nG53 G0 Z0\nT2 M600\nG0 Z5\nM2\n"),
    "e_m600_no_return": _m600(prog="G21 G90\nG53 G0 Z0\nT2 M600\nG0 Z5\nM2\n", var={3106: 0}),
})

# The believed start (P6-a, machine-day F9; plan docs/reviews/maschinentag.r457
# .p6a-plan-v3.md, Codex R456/R457): every case above zeroes every fixture —
# the frame in which the canon's initial `lo` (machine zero) and the
# interpreter's start (program zero) coincide. These run with fixtures that
# are NOT zero: Codex's frame G54 (100, 200, −30), G55 (300, 400, −60); the
# machine day's G54 (238.525, 379.696, −96.75); an inch machine's G54
# (2, 3, −1), G55 (4, 5, −2). `_rot`: the same program on an XYZA machine,
# whose rotary sync initcode is a motion (the config that was right before).
_F0 = {str(b + j): "0" for b in range(5220, 5381, 20) for j in range(1, 11)}
_F9P = {**_F0, "5221": "100", "5222": "200", "5223": "-30", "5241": "300", "5242": "400", "5243": "-60"}
_F9_IN = {**_F0, "5221": "2.0", "5222": "3.0", "5223": "-1.0", "5241": "4.0", "5242": "5.0", "5243": "-2.0"}
# a ROTATED G54 (R30) with a stored G92 (7, 9, 0) as the init frame
_F9_TURN = {**_F9P, "5230": "30", "5210": "1", "5211": "7", "5212": "9"}


def _f9(prog, patch=_F9P, units="mm", T=0.0, **extra):
    """A case under the fixtures `patch`, started under G43 Z`T` (else G49)."""
    return (prog, units, T, (430,) if T else (490,), {"ctx": {"var_patches": patch}, **extra})


def _f9both(name, prog, **kw):
    CASES[name] = _f9(prog, **kw)
    CASES[name + "_rot"] = _f9(prog, rotary=True, **kw)


# The machine day's head in its shape (anonymized: `G53 G0 Z0`, the routine
# through `T13 M600` with the bundled tool_touch_off.ngc, then moves of its
# own) under the day's limits, toolsetter values and tools; G30 at machine
# 0/0/0 (the day's, confirmed by the trace's time) or far away.
_MDAY_HEAD = ("G90 G94 G17 G91.1\nG21\nG53 G0 Z0.\nT13 M600\nS3000 M3\nG17 G90 G94\nG54\nG64 P0.01 Q0.01\n"
              "G0 X120. Y80.\nG43 Z15. H13\nG1 Z-3. F1000.\nG1 X140. F560.\nG1 Y95.\nG53 G0 Z0.\nM5\nM30\n")
_MDAY_TS = {3004: 500, 3005: 50, 3006: 6000, 3007: 180, 3009: 2, 3010: 180, 3013: 3, 3014: 0,
            3100: 0, 3101: 0, 3102: -180, 3103: 0, 3104: 0, 3105: 0, 3106: 0, 3107: 5, 3108: 0,
            3109: 0, 3110: 0, 3111: 25, 3112: 50, 3113: 0, 3114: 0, 3115: 0, 3116: 0}
_MDAY_FIX = {**_F0, "5221": "238.525", "5222": "379.696", "5223": "-96.75"}


def _mday(prog, g30=(0, 0, 0), patch=_MDAY_FIX, **kw):
    return _f9(prog, patch=patch, var={**_MDAY_TS, 5181: g30[0], 5182: g30[1], 5183: g30[2]},
               rs274ngc="REMAP=M600 modalgroup=6 ngc=m600", bundled=_M600_SUBS,
               tools=[(1, 10), (13, 63.192), (99, 67.2175)], xmin=-0.1, xmax=685, ymin=-0.1, ymax=705,
               zmin=-190, zmax=0.1, xvmax=100, yvmax=100, zvmax=80, traj="MAX_LINEAR_VELOCITY = 100", **kw)


# a Python remap whose motion is the program's FIRST callback (line 0: the
# begin is decided in the handler's _enter); `_bound` = a suite-pinned body
# that reads nothing (suite_py {mover: []})
_PY_MOVER = {"rs274ngc": "REMAP=M200 modalgroup=10 python=mover\n[PYTHON]\nPATH_PREPEND={work}\nTOPLEVEL={work}/toplevel.py",
             "subs": {"toplevel.py": "import remap\n",
                      "remap.py": "from interpreter import INTERP_OK\n\ndef mover(self, **words):\n"
                                  "    self.execute('G0 X10')\n    return INTERP_OK\n"}}
CASES.update({
    # Codex R456's cases (the same programs, the same frames)
    "plain": _f9("G53 G0 Z0\nG0 X10 Y10\nM2\n"),
    "g55_first": _f9("G55\nG0 X10\nG0 Y20 Z0\nM2\n"),
    "g55_first_rot": _f9("G55\nG0 X10\nG0 Y20 Z0\nM2\n", rotary=True),
    "g55_with_move": _f9("G55 G0 X10\nG0 Y20 Z0\nM2\n"),
    "g92_first": _f9("G92 X7\nG0 Y10\nG0 X20 Z0\nM2\n"),
    "g20_first": _f9("G20 G91 G0 X1\nG90 G0 Y1 Z0\nM2\n"),
    "g43_first": _f9("G43.1 Z10\nG53 G0 Z0\nG0 X10 Y10\nM2\n"),
    "rotated": _f9("G53 G0 Z0\nG0 X10 Y10\nM2\n", patch=_F9_TURN),
    "g55_zero": _f9("G55\nG0 X10\nG0 Y20 Z0\nM2\n", patch=_F0),
    "g55_preamble": _f9("G90\nG55\nG0 X10\nG0 Y20 Z0\nM2\n"),
    # the machine day's head (live at the G54 origin: X/Y stay, Z to 0)
    "mday_head": _mday(_MDAY_HEAD),
    "mday_head_g30_far": _mday(_MDAY_HEAD, g30=(600, 650, 0)),
    "f9_g53z_only": _mday("G21 G90\nG53 G0 Z0\nG54\nG0 X10 Y10\nG1 Z-1 F100\nM2\n"),
    "f9_g53z_rotary": _f9("G21 G90\nG53 G0 Z0\nG54\nG0 X10 Y10\nG1 Z-1 F100\nM2\n", patch=_MDAY_FIX, rotary=True),
    "f9_g53z_zero": _f9("G21 G90\nG53 G0 Z0\nG54\nG0 X10 Y10\nG1 Z-1 F100\nM2\n", patch=_F0),
    "f9_g91_first": _f9("G21 G90\nG91 G0 X5\nG90 G0 Y10\nG0 X10 Z-1\nM2\n", patch=_MDAY_FIX),
    "f9_g91_bare": _f9("G91 G0 X5\nG90 G0 Y10\nM2\n", patch=_MDAY_FIX),
    "f9_inch_g54": _f9("G20 G90\nG53 G0 Z0\nG0 X1 Y1\nM2\n", patch=_F9_IN, units="in"),
    "f9_g43_start": _f9("G21 G90\nG53 G0 Z0\nG0 X10 Y10\nM2\n", patch=_MDAY_FIX, T=10.0),
    "f9_m600_first": _mday("G21 G90\nT13 M600\nG0 X10 Y10\nM2\n"),
    "g55_with_move_rot": _f9("G55 G0 X10\nG0 Y20 Z0\nM2\n", rotary=True),
    "g55_preamble_rot": _f9("G90\nG55\nG0 X10\nG0 Y20 Z0\nM2\n", rotary=True),
    "g92_first_rot": _f9("G92 X7\nG0 Y10\nG0 X20 Z0\nM2\n", rotary=True),
    "m6tc_first_partial_zero": _f9("T2 M6\nG0 X10\nG0 Z0\nG0 Y20\nM2\n", patch=_F0,
                                   emcio="TOOL_CHANGE_POSITION = 50 50 50"),
    # F9-R (a resync AFTER the first point — open): M6 and G43 in ONE block
    # (the G43 converts after the M6, the resync comes at the next read) vs two
    "m6_g43_one_block": _f9("G53 G0 Z0\nT1 M6 G43 H1\nG0 X10 Y10\nM2\n", patch=_F0),
    "m6_g43_two_blocks": _f9("G53 G0 Z0\nT1 M6\nG43 H1\nG0 X10 Y10\nM2\n", patch=_F0),
    # the TWP parity heads' shape (G10 L2 P0 on the active fixture, then M6
    # and G43 in ONE block, then a full XYZ(A) move) — the A word needs XYZA
    "twp_head_shape_rot": _f9("G21 G90 G54\nG10 L2 P0 X100 Y-200 Z-140 A0\nM6 T2 G43 H2\nG0 X0 Y0 Z100\nG0 X10\nM2\n",
                              rotary=True),
    # Codex R457's own combinations: a feed first, a G10 on the active
    # fixture, M61 then G91, M6 and G43 in one block, G49 from a G43 start,
    # G40 as the queue's end, a canned cycle
    "cx_feed_g55": _f9("G55 G1 X10 F100\nM2\n"),
    "cx_g10_active": _f9("G10 L2 P1 X50 Y70 Z-9\nG0 X10\nM2\n"),
    "cx_m61_g91": _f9("G55 M61 Q2\nG91 G0 Y4\nM2\n", tools=[(1, 10), (2, 20)]),
    "cx_m6_g43": _f9("G55 T2 M6 G43 H2\nG0 X10\nM2\n", tools=[(1, 10), (2, 20)]),
    "cx_g49_before": _f9("G55 G49 G0 X10\nM2\n", T=10.0),
    "cx_comp_g40": _f9("G55\nG41 D1 G1 X10 Y10 F100\nG40 G1 X50 Y50 Z-1\nM2\n", tools=[(1, 10)]),
    "cx_cycle_g55": _f9("G55 G99 G81 X10 Y10 Z-20 R35 F100\nG80\nM2\n"),
})
# frame, unit and offset changes before the first motion, each with and
# without the rotary sync
_f9both("g20_g55", "G20 G55 G0 X1\nG90 G0 Y1 Z0\nM2\n")
_f9both("g43h_g55_move", "G55 G43 H1 G0 X10\nG0 Y20 Z0\nM2\n")
_f9both("g43_start_g55", "G55\nG0 X10\nG0 Y20 Z0\nM2\n", T=10.0)
_f9both("inch_g43_start", "G20 G90\nG53 G0 Z0\nG0 X1 Y1\nM2\n", patch=_F9_IN, units="in", T=0.5)
_f9both("inch_g43_g55", "G55\nG0 X1\nG0 Y1 Z0\nM2\n", patch=_F9_IN, units="in", T=0.5)
_f9both("rot_g92_to_g55", "G55\nG0 X10\nG0 Y20 Z0\nM2\n", patch=_F9_TURN)
_f9both("ocall_g55", "o100 sub\nG55\no100 endsub\no100 call\nG0 X10\nG0 Y20 Z0\nM2\n")
# the offline interpreter's RESYNC (read_inputs → refresh_actual_position:
# current_* := gcodemodule's _pos_*, the last STRAIGHT_* endpoint as passed,
# zero before any) between the program's begin and its first motion
_f9both("m6_after_g55", "G55\nT2 M6\nG0 X10\nG0 Y20 Z0\nM2\n")
_f9both("m61_after_g55", "G55\nM61 Q2\nG0 X10\nG0 Y20 Z0\nM2\n")
_f9both("m6_first_g43", "T2 M6\nG0 X10 Y10\nG0 Z0\nM2\n", T=10.0)
_f9both("m6_first_g43_zero", "T2 M6\nG0 X10 Y10\nG0 Z0\nM2\n", patch=_F0, T=10.0)
_f9both("inch_m6_first_g43", "T2 M6\nG0 X1 Y1\nG0 Z0\nM2\n", patch=_F9_IN, units="in", T=0.5)
_f9both("m6_first_plain", "T2 M6\nG0 X10\nG0 Y20 Z0\nM2\n")
_f9both("m6_after_motion_g55", "G53 G0 Z0\nG55\nT2 M6\nG0 X10\nG0 Y20 Z5\nM2\n")
# cutter compensation: the first recorded motion comes from the comp queue
# (its callback runs inside the NEXT block) — no read; the next block
# commanding X, Y and Z must not make it look start-free
_f9both("comp_first_g55", "G55\nG41\nG1 X10 Y10 F100\nG1 X50\nG40\nG0 Z0\nM2\n")
_f9both("comp_first", "G41\nG1 X10 Y10 F100\nG1 X50\nG40\nG0 Z0\nM2\n")
_f9both("comp_next_xyz_g55", "G55\nG41\nG1 X10 Y10 F100\nG1 X50 Y50 Z-1\nG40\nG0 Z0\nM2\n")
_f9both("no_motion_g55", "G55\nM2\n")
# a tool change at a position no parse sees; the interpreter's own quill-up
# and G30 moves (line −1, recorded) before the first motion
_f9both("m6tc_first_partial", "T2 M6\nG0 X10\nG0 Z0\nG0 Y20\nM2\n", emcio="TOOL_CHANGE_POSITION = 50 50 50")
_f9both("m6tc_after_g55", "G55\nT2 M6\nG0 X10\nG0 Y20 Z0\nM2\n", emcio="TOOL_CHANGE_POSITION = 50 50 0")
_f9both("m6_quill_first_g55", "G55\nT2 M6\nG0 X10\nG0 Y20 Z0\nM2\n", emcio="TOOL_CHANGE_QUILL_UP = 1")
_f9both("m6_g30_first_g55", "G55\nT2 M6\nG0 X10\nG0 Y20 Z0\nM2\n", emcio="TOOL_CHANGE_AT_G30 = 1",
        var={5181: 10, 5182: 20, 5183: 0})
# G28 (two legs), an arc and a rigid tap as the first motion after a switch
_f9both("g28_first_g55", "G55\nG91 G28 Z0\nG90\nG0 X10\nM2\n", var={5161: 0, 5162: 0, 5163: 0})
_f9both("arc_first_g55", "G55\nG91 G2 X10 Y0 I5 J0 F100\nG90\nG0 Z0\nM2\n")
_f9both("tap_first_g55", "G55\nM3 S1000\nG33.1 $0 Z-5 K1\nG0 X10\nM2\n")
# an offset change on its own line before an X-only first block
_f9both("g43_line_then_x", "G43.1 Z10\nG0 X10\nG0 Y20 Z0\nM2\n")
# a Python remap's motion first: unbound for its reads / bound (reads nothing)
_f9both("py_motion_first", "M200\nG0 Y20 Z0\nM2\n", **_PY_MOVER)
_f9both("py_motion_first_bound", "M200\nG0 Y20 Z0\nM2\n", **_PY_MOVER, suite_py={"mover": []})

# The changes between feed and rapid survive the decimation (2026-11-25,
# test_path_kinds_worker.py): programs whose rapid vertices lie on a chord of
# the rapid stream although feeds run between.
def _patched_rows(**rows):
    return {**{str(b + j): "0" for b in range(5220, 5381, 20) for j in range(1, 11)}, **rows}


def _pk(body, pre="G21 ", units="mm", **extra):
    return (pre + "G54 G17 G40 G49 G80 G90 G94\nG0 X0 Y0 Z40\n" + body + "G80\nG0 Z40\nM2\n", units, 0.0, (490,), extra)


# the canned cycles: pecks whose first feed touches the plane, and one whose
# first feed ends above it (the payload then plunged by rapid from there)
for _name, _cyc in (("g81", "G81 X12.345 Y-6.789 Z-10 R2.3"), ("g82", "G82 X12.345 Y-6.789 Z-10 R2.3 P0.1"),
                    ("g83", "G83 X12.345 Y-6.789 Z-18 R2.3 Q3.1"), ("g83_high", "G83 X12.345 Y-6.789 Z-18 R10 Q3"),
                    ("g73", "G73 X12.345 Y-6.789 Z-18 R2.3 Q3.1"), ("g85", "G85 X12.345 Y-6.789 Z-10 R2.3"),
                    ("g89", "G89 X12.345 Y-6.789 Z-10 R2.3 P0.1")):
    for _ret in ("98", "99"):
        CASES[f"pk_{_name}_{_ret}"] = _pk(f"G{_ret} {_cyc} F100\nX-33.333 Y41.007\nG91 X5 Y0 L3\nG90\n")
CASES.update({
    # a rapid into the block (Z-2), then a feed: it arrived as one feed from Z40
    "pk_hidden_rapid": _pk("G0 X50 Y30\nG0 Z15\nG0 Z-2\nG1 Z-5 F100\nG0 Z15\nG0 Z-4.5\nG1 Z-8\nG0 Z15\nG0 X80\n"),
    # a ramp from Z3, the next level entered by rapid at the same X/Y: the ramp
    # was driven from Z40, 15.6 mm off its corner
    "pk_ramp_levels": _pk("G0 X6 Y6\nG0 Z15\nG0 Z3\nG1 X26 Z-3 F100\nG1 Y30\nG1 X6 Y6\nG0 Z5\nG0 Z-2.5\n"
                          "G1 X26 Z-6\nG1 Y30\nG1 X6 Y6\nG0 Z15\nG0 X80\n"),
    # closed contours re-entered at one X/Y: retract and plunge on one line
    "pk_levels": _pk("".join(f"G0 X10 Y10\nG0 Z{r}\nG1 Z{z} F100\nG1 X40\nG1 Y30\nG1 X10\nG1 Y10\nG0 Z{up}\n"
                             for z, r, up in ((-2, 3, 5), (-4, -1.5, 4), (-6, -3.5, 3), (-8, -5.5, 15)))),
    # levels entered by rapids of ONE line that only go DOWN, at one X/Y: an
    # evenly driven chord of the rapid list with the contours between (nothing
    # but the change of stream keeps them)
    "pk_steps_down": _pk("G0 X10 Y10\n#1=0\no100 while [#1 LT 5]\nG0 Z[30-#1*9]\nG1 X40 F300\nG1 X10\n#1=[#1+1]\no100 endwhile\n"),
    # the same pecks written out, one line each; with an arc between; in a subroutine's loop
    "pk_expanded": _pk("G0 X12.345 Y-6.789\nG0 Z2.3\nG1 Z-.8 F100\nG0 Z2.3\nG0 Z-.6\nG1 Z-3.9\nG0 Z2.3\nG0 Z-3.7\nG1 Z-7\n"),
    "pk_helix": _pk("G0 X12 Y-6\nG0 Z2.3\nG1 Z-.8 F100\nG3 X12 Y-6 I-3 J0 Z-2\nG0 Z2.3\nG0 Z-1.5\nG1 Z-3\nG0 Z2.3\nG0 Z-2.5\nG1 Z-4\n"),
    "pk_sub": _pk("o<pk_child> call [12.345] [-6.789]\no<pk_child> call [-33.333] [41.007]\n",
                  subs={"pk_child.ngc": "o<pk_child> sub\nG0 X#1 Y#2\nG0 Z2.3\n#3 = 2.3\no101 while [#3 GT -9]\n"
                                        "#3 = [#3 - 3.1]\nG1 Z#3 F100\nG0 Z2.3\nG0 Z[#3 + 0.254]\no101 endwhile\n"
                                        "G0 Z2.3\no<pk_child> endsub\n"}),
    # changes that make a vertex of their own between the moves: G43, a fixture, G92; an XY rotation
    "pk_g43": _pk("G0 X10 Y10\nG0 Z5\nG1 Z-2 F100\nG0 Z5\nG43 H1\nG0 Z4\nG0 Z-1\nG1 Z-4\nG0 Z8\nG49\nG0 Z5\nG1 Z-1\nG0 Z20\n"),
    "pk_fixtures": _pk("G0 X10 Y10\nG0 Z5\nG1 Z-2 F100\nG0 Z5\nG55\nG0 X7 Y8\nG0 Z-4\nG1 Z-6\nG0 Z5\nG54\nG0 X10 Y10\nG1 Z-1\n",
                       var={5241: 3, 5242: 2, 5243: 1}, ctx={"var_patches": _patched_rows(**{"5241": "3", "5242": "2", "5243": "1"})}),
    "pk_g92": _pk("G0 X10 Y10\nG0 Z5\nG1 Z-2 F100\nG0 Z5\nG92 Z0\nG0 Z-3\nG1 Z-9\nG0 Z3\nG92.1\nG0 Z-1\nG1 Z-3\n"),
    "pk_rotated": _pk("G98 G83 X12.345 Y-6.789 Z-18 R2.3 Q3.1 F100\nX-33.333 Y41.007\n",
                      var={5221: 10, 5222: 20, 5230: 33.3},
                      ctx={"var_patches": _patched_rows(**{"5221": "10", "5222": "20", "5230": "33.3"})}),
    # inch machine, inch program on it, an inch program on a mm machine
    "pk_inch": _pk("G98 G83 X.4861 Y-.2673 Z-.7126 R.0906 Q.122 F4\nX-1.3123 Y1.6144\n", pre="G20 ", units="in", zmax=50),
    "pk_inch_on_mm": _pk("G98 G83 X.4861 Y-.2673 Z-.7126 R.0906 Q.122 F4\nX-1.3123 Y1.6144\n", pre="G20 "),
    # a rotary machine: pecks at a tilt, and rapids turning on one spot (the 6D form)
    "pk_rotary": _pk("G0 A30\nG98 G83 X12.345 Y-6.789 Z-18 R2.3 Q3.1 F100\nG80\nG0 Z20\nG0 A10\nG1 A20 F500\nG0 A40\nG0 A0\n"
                     "G1 A5\nG0 A-5\nG0 A90\n", rotary=True),
    # kinematics markers on a switchable machine, pecks on both sides
    "pk_kins": _pk("G0 X10 Y10\nG0 Z5\nG1 Z-2 F100\nG0 Z5\n(WEBUI_KINSTYPE=1)\nG0 Z4\nG0 Z-1\nG1 Z-4\nG0 Z4\nG0 Z-3\nG1 Z-6\n"
                   "(WEBUI_KINSTYPE=0)\nG0 Z4\nG0 Z-5\nG1 Z-8\nG0 Z10\n", rotary=True,
                   ini="[KINS]\nKINEMATICS = xyzac-trt-kins sparm=identityfirst\n"),
})
# The course inside a run of one kind (Codex R487 H1): a way to and fro whose
# turns lie on the chord of its ends, as one line per move (rapids keep no
# line anchor) and as feeds on ONE line (a feed keeps one per line): Codex's
# program, its two controls (their turns lie outside the chords), repetitions.
_REV = "#1=0\no100 while [#1 LT {n}]\n{motion} {axis}[-10+25*[#1 MOD 2]+5*[[#1 MOD 4] GE 2]]{f}\n#1=[#1+1]\no100 endwhile\n"
CASES.update({
    **{f"pk_rev{_n}": ("G21 G54 G17 G40 G49 G80 G90 G94\nG0 X50 Y30 Z40\n" + _moves + "M2\n", "mm", 0.0, (490,), {})
       for _n, _moves in (("", "G0 Z-10\nG0 Z15\nG0 Z-5\nG0 Z20\n"), ("_one", "G0 Z-2\nG0 Z15\n"),
                          ("_two", "G0 Z-2\nG0 Z15\nG0 Z-10\nG0 Z20\n"))},
    "pk_rev_many": _pk("G0 X50 Y30\n" + "G0 Z-10\nG0 Z15\nG0 Z-5\nG0 Z20\n" * 4 + "G0 Z-12\nG0 Z-11\nG0 Z-11.5\nG0 Z25\n"),
    "pk_rev_small": _pk("G0 X0 Y400\n#1=0\no100 while [#1 LT 3]\n#1=[#1+1]\n"
                        "#2=[[#1 EQ 1]*1+[#1 EQ 2]*0.9998779296875+[#1 EQ 3]*2]\nG0 X#2\no100 endwhile\n"),
    "pk_rev_rapid": _pk("G0 X50 Y30\n" + _REV.format(n=12, motion="G0", axis="Z", f="")),
    "pk_rev_feed": _pk("G0 X50 Y30\n" + _REV.format(n=12, motion="G1", axis="Z", f=" F600")),
    "pk_rev_feed_x": _pk("G0 X20 Y30\nG0 Z-.5\n" + _REV.format(n=7, motion="G1", axis="X", f=" F900") + "G1 X80\n"),
    "pk_rev_sub": _pk("G0 X50 Y30\no<pk_rev_child> call [-10] [15]\no<pk_rev_child> call [-5] [20]\n",
                      subs={"pk_rev_child.ngc": "o<pk_rev_child> sub\n(WEBUI_SUB=pk_rev_child)\nG0 Z#1\nG0 Z#2\n"
                                                "(WEBUI_SUB_END)\no<pk_rev_child> endsub\n"}),
    "pk_rev_inch": _pk("G0 X2 Y1\nG0 Z-.4\nG0 Z.6\nG0 Z-.2\nG0 Z.8\n", pre="G20 ", units="in", zmax=50),
    # the 6D form: a rotary to and fro on one spot, by rapid and by feed on one
    # line, and together with X (the turns on a 6D chord)
    "pk_rev_rotary": _pk("G0 X50 Y30 Z5\nG0 A0\nG0 A50\nG0 A10\nG0 A40\nG0 A20\nG0 A60\n"
                         + _REV.format(n=8, motion="G1", axis="A", f=" F1200")
                         + _REV.format(n=8, motion="G0", axis="A", f="").replace("o100", "o200"), rotary=True),
    "pk_rev_rotary_x": _pk("G0 X0 Y30 Z5\nG0 X50 A50\nG0 X10 A10\nG0 X40 A40\nG0 X20 A20\nG0 X60 A60\n", rotary=True),
    # straight and even, the moves of ONE line: still thinned
    "pk_even": _pk("G0 X50 Y30\n#1=0\no99 while [#1 LT 7]\nG0 Z[30-#1*5]\n#1=[#1+1]\no99 endwhile\n"
                   "#1=0\no100 while [#1 LT 9]\nG1 X[50-#1*4] F300\n#1=[#1+1]\no100 endwhile\n"),
    # an even run of rapids of one line out of the window: thinned, its flags not
    "pk_rapid_outside": _pk("G0 X0 Y30\n#1=0\no99 while [#1 LT 14]\nG0 X[#1*50]\n#1=[#1+1]\no99 endwhile\n"),
    # rapids straight on over several lines, and over two calls of a subroutine
    "pk_rapid_lines": ("G21 G54 G17 G40 G49 G80 G90 G94\nG0 X50 Y30 Z40\nG0 Z20\nG0 Z5\nG0 Z-5\nM2\n", "mm", 0.0, (490,), {}),
    "pk_rapid_subs": _pk("G0 X50 Y30\no<pk_down> call\no<pk_down> call\n",
                         subs={"pk_down.ngc": "o<pk_down> sub\n(WEBUI_SUB=pk_down)\nG91\no101 repeat [3]\nG0 Z-4\n"
                                              "o101 endrepeat\nG90\n(WEBUI_SUB_END)\no<pk_down> endsub\n"}),
    # the same line at two speeds; the end of a line of several moves before
    # another line; two calls of a one-line subroutine on one straight line
    "pk_speeds": _pk("G0 X50 Y30\n#1=0\no100 while [#1 LT 8]\n#1=[#1+1]\nG1 X[50+#1*5] F[100+900*[#1 MOD 2]]\no100 endwhile\n"),
    "pk_line_tail": _pk("G0 X50 Y30\nG91\no100 repeat [3]\nG1 X1 F100\no100 endrepeat\nG1 X10\nG90\n"),
    "pk_line_subs": _pk("G0 X50 Y30\no<pk_line_child> call\no<pk_line_child> call\nG0 Z50\n",
                        subs={"pk_line_child.ngc": "o<pk_line_child> sub\n(WEBUI_SUB=pk_line_child)\nG91\no101 repeat [3]\nG1 X4 F200\n"
                                                   "o101 endrepeat\nG90\n(WEBUI_SUB_END)\no<pk_line_child> endsub\n"}),
})

if sys.argv[1] == "--list":
    # every case's name (the metamorphic run, test_start_dep_worker)
    print(json.dumps(sorted(CASES)))
    sys.exit(0)
if sys.argv[1].startswith("@"):
    # a caller's own program (test_path_kinds_worker's random ones), as a case's
    # tuple in a JSON file
    CASES[sys.argv[1]] = tuple(json.loads(Path(sys.argv[1][1:]).read_text()))
program, units, z_off, gcodes_live, extra = CASES[sys.argv[1]]
inch = units == "in"
ini = work / "machine.ini"
ini.write_text(f"""[EMC]
MACHINE = START_PROBE
[TRAJ]
COORDINATES = {"XYZA" if extra.get("rotary") else "XYZ"}
LINEAR_UNITS = {"inch" if inch else "mm"}
ANGULAR_UNITS = degree
{extra.get("traj", "")}
[RS274NGC]
PARAMETER_FILE = machine.var
SUBROUTINE_PATH = {work}
{extra.get("rs274ngc", "").replace("{work}", str(work))}
[EMCIO]
TOOL_TABLE = tool.tbl
{extra.get("emcio", "")}
[AXIS_X]
MIN_LIMIT = {extra.get("xmin", -500)}
MAX_LIMIT = {extra.get("xmax", 500)}
MAX_VELOCITY = {extra.get("xvmax", 10)}
[AXIS_Y]
MIN_LIMIT = {extra.get("ymin", -500)}
MAX_LIMIT = {extra.get("ymax", 500)}
MAX_VELOCITY = {extra.get("yvmax", 10)}
[AXIS_Z]
MIN_LIMIT = {extra.get("zmin", -500)}
MAX_LIMIT = {extra.get("zmax", 1.2 if inch else 50)}
MAX_VELOCITY = {extra.get("zvmax", 10)}
{extra.get("axis_z", "")}
{extra.get("ini", "")}
""")
if os.environ.get("START_PROBE_NO_TIME"):
    # a machine whose INI names no velocity: the payload has no time axis
    ini.write_text("".join(ln for ln in ini.read_text().splitlines(True) if not ln.startswith(("MAX_VELOCITY", "MAX_LINEAR_VELOCITY"))))
os.environ["INI_FILE_NAME"] = str(ini)
# (tool, Z): the table file and STAT's — the preview reads tools through the
# canon (get_tool → STAT.tool_table), the mmap only keeps it from crashing
_tools = extra.get("tools", [(1, 10), (2, 80)])
# A random toolchanger (`random`): pocket i holds the i-th tool, pocket 0 the
# loaded one — the table LinuxCNC keeps for it (Codex R118 VP-I72's case)
_random = bool(extra.get("random"))
(work / "tool.tbl").write_text("".join(
    f"T{n} P{i if _random else n} Z{z} D6\n" for i, (n, z) in enumerate(_tools)))
_var = {5161: 0, 5181: 10, 5210: 1, 5211: 0, 5212: 0, 5213: 0, 5220: 1, 5221: 0, 5222: 0, 5223: 0,
        **extra.get("var", {})}
# LinuxCNC reads the parameter file in ascending order only
(work / "machine.var").write_text("".join(f"{k} {_var[k]}\n" for k in sorted(_var)))
# The suite's own subroutines, as shipped (a copy, the way the INI's
# SUBROUTINE_PATH reaches them)
for _rel in extra.get("bundled", ()):
    shutil.copy(HERE.parent / "subroutines" / _rel, work / Path(_rel).name)
# The interpreter reads tools from the tool data mmap a running LinuxCNC's
# iocontrol creates ($HOME/.tool.mmap); offline there is none and every tool
# lookup (Tn M6, G43 Hn, #5403) segfaults. Create one in THIS process under a
# private HOME (the work dir) - never the user's, where a live instance's
# lives - and load the same table, the way iocontrol does
# (tool_mmap_creator, tooldata_init, tooldata_load; libtooldata 2.9).
os.environ["HOME"] = str(work)
_td = ctypes.CDLL("libtooldata.so.0")
_tool_stat = ctypes.create_string_buffer(1 << 20)   # kept alive: the library keeps the pointer
_td["_Z17tool_mmap_creatorPK13EMC_TOOL_STATi"](_tool_stat, 0)
_td["_Z13tooldata_initb"].argtypes = [ctypes.c_bool]
_td["_Z13tooldata_initb"](_random)
_load = _td["_Z13tooldata_loadPKcPPc"]
_load.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_char_p)]
# tooldata_load clears CANON_POCKETS_MAX (1001) comment strings before it
# reads: 1000 pointers let it write through whatever followed the array
_comments = [ctypes.create_string_buffer(256) for _ in range(1001)]
_ptrs = (ctypes.c_char_p * 1001)(*[ctypes.cast(b, ctypes.c_char_p) for b in _comments])
if _load(str(work / "tool.tbl").encode(), _ptrs) != 0:
    print(json.dumps({"error": "tool table not loaded"}))
    sys.exit(1)
ngc = work / "program.ngc"
ngc.write_text(program)
for _name, _text in extra.get("subs", {}).items():
    (work / _name).write_text(_text)

Tool = namedtuple("Tool", "id xoffset yoffset zoffset aoffset boffset coffset "
                          "uoffset voffset woffset diameter frontangle backangle orientation")


def tool(n, z):
    return Tool(n, 0, 0, z, 0, 0, 0, 0, 0, 0, 6, 0, 0, 0)


s = SimpleNamespace(poll=lambda: None, axis_mask=(15 if extra.get("rotary") else 7), angular_units=1.0,
                    linear_units=(1.0 / 25.4 if inch else 1.0), block_delete=False,
                    actual_position=[0] * 9, g92_offset=[0] * 9,
                    tool_offset=[0, 0, z_off, extra.get("a_offset", 0)] + [0] * 5,
                    tool_in_spindle=_tools[0][0] if _random else 1,
                    tool_table=([tool(n, z) for n, z in _tools] if _random
                                else [tool(*_tools[0])] + [tool(n, z) for n, z in _tools]),
                    joint=None)
if gcodes_live is not None:
    s.gcodes = gcodes_live
linuxcnc.stat = lambda: s


def no_command(*a, **kw):
    raise AssertionError("machine commands prohibited")


linuxcnc.command = no_command

import numpy as np  # noqa: E402
import gcode_parse_worker as worker  # noqa: E402

ctx = {"file": str(ngc), "ini_path": str(ini), "units": units, "g5x_index": 1,
       "var_patches": {str(b + j): "0" for b in range(5220, 5381, 20) for j in range(1, 11)},
       "kins_type": 0, "kins_frame": None, **extra.get("ctx", {})}
if os.environ.get("START_PROBE_SHIFT"):
    # The metamorphic run (P6-a guard 10): EVERY fixture row G54…G59.3 moved by
    # the same D = "dx,dy,dz" — the interpreter's start (program zero of the
    # fixture in effect) moves with it; a program-frame answer must not.
    _D = [float(v) for v in os.environ["START_PROBE_SHIFT"].split(",")]
    _vp = dict(ctx.get("var_patches") or {})
    for _k in range(9):
        for _j, _dv in enumerate(_D):
            _key = str(5221 + 20 * _k + _j)
            _vp[_key] = repr(float(_vp.get(_key, _var.get(int(_key), 0))) + _dv)
    ctx["var_patches"] = _vp
if os.environ.get("START_PROBE_UNTHINNED"):
    # The same parse with nothing thinned (test_path_kinds_worker): every
    # vertex the canon recorded, through the same extraction and encoding.
    worker._rdp_keep = lambda points, *_a, **_k: list(range(len(points)))
if extra.get("no_interp"):
    # Codex R132 VP-I80's injection: the interpreter's state unavailable
    import gcode_canon  # noqa: E402
    gcode_canon.PreviewCanon.interp = staticmethod(lambda: None)
    gcode_canon.interp_this = lambda: None
if extra.get("suite_py") is not None:
    # a synthetic suite module standing in for the TWP remaps (plan E4a):
    # bound by its own bytes, read set from the case
    import hashlib  # noqa: E402
    import gateway_util  # noqa: E402
    gateway_util.SUITE_PY_MODULES = ("remap",)
    gateway_util.SUITE_PY_SHA256 = {"remap": hashlib.sha256((work / "remap.py").read_bytes()).hexdigest()}
    gateway_util.SUITE_PY_READS = {k: frozenset(v) for k, v in extra["suite_py"].items()}
err = io.StringIO()
_mmap = (work / ".tool.mmap").read_bytes()
if extra.get("m1"):
    import time as _time  # noqa: E402
    import gcode_canon  # noqa: E402
    _witnesses = []
    gcode_canon.witness = _witnesses.append
    _t0 = _time.monotonic()
    _exc = None
    with contextlib.redirect_stderr(err):
        try:
            _out = worker.parse(ctx)
        except BaseException as e:          # the quiet bound: KeyboardInterrupt "Load aborted"
            _exc, _out = type(e).__name__, None
    print(json.dumps({
        "exc": _exc, "ran_s": round(_time.monotonic() - _t0, 2),
        "caps": [ln for ln in err.getvalue().splitlines() if ln.startswith("__CAP__")],
        "ticks": [w for w in _witnesses if w.startswith("TICK")],
        "phases": [w.split("\t")[1] for w in _witnesses if w.startswith("PHASE")],
        "feed_points": (len(np.frombuffer(_out["feed"], dtype=np.float32)) // 3
                        if _out is not None and isinstance(_out.get("feed"), bytes) else None),
    }))
    sys.exit(0)
with contextlib.redirect_stderr(err):
    out = worker.parse(ctx)
# the preview never writes the tool data a live LinuxCNC shares (a G10 L1 / M6
# in it changes the interpreter's own copy only)
_mmap_unchanged = (work / ".tool.mmap").read_bytes() == _mmap
meta = {}
ts_meta = None
for ln in err.getvalue().splitlines():
    if ln.startswith("__TLO__"):
        meta = json.loads(ln.split("\t", 1)[1])
    elif ln.startswith("__TOOLSETTER__"):
        ts_meta = json.loads(ln.split("\t", 1)[1])


def u(key, dtype):
    b = out.get(key)
    return np.frombuffer(b, dtype=dtype).tolist() if isinstance(b, bytes) else b


def pts(key):
    b = out.get(key)
    return np.frombuffer(b, dtype=np.float32).reshape(-1, 3).tolist() if isinstance(b, bytes) else b


# the start basis: tlo_start, and the start the parse assumed in its frame
comparable = {k: v for k, v in out.items() if k not in ("file", "tlo_start", "start_believed")}
if len(sys.argv) > 2:
    # the encoded payload, as the gateway would publish it
    out["file"] = "/program.ngc"
    with open(sys.argv[2], "wb") as f:
        f.write(__import__("msgspec").msgpack.encode(out))
print(json.dumps({
    "mmap_unchanged": _mmap_unchanged,
    "probe_unpredicted": out.get("probe_unpredicted"), "toollen_table": out.get("toollen_table"),
    "feed_sub": u("feed_sub", "<u1"), "rapid_sub": u("rapid_sub", "<u1"), "sub_names": out.get("sub_names"),
    "feed_lineok": u("feed_lineok", "<u1"), "feed_cline": u("feed_cline", "<u2"),
    "rapid_lineok": u("rapid_lineok", "<u1"), "rapid_cline": u("rapid_cline", "<u2"),
    "toolsetter_basis": out.get("toolsetter_basis"), "toolsetter_meta": ts_meta,
    "feed_lines": u("feed_lines", "<u4"), "tool_change_lines": out.get("tool_change_lines"),
    "parse_error": out.get("parse_error"), "feed": pts("feed"), "rapid": pts("rapid"),
    "tlo_events": out.get("tlo_events"), "parse_tlos": out.get("parse_tlos"), "violations": out.get("violations"),
    "violations_total": out.get("violations_total"), "violations_reason": out.get("violations_reason"),
    "feed_outside": list(out.get("feed_outside") or b"") if "feed_outside" in out else None,
    "rapid_outside": list(out.get("rapid_outside") or b"") if "rapid_outside" in out else None,
    "start_known": out.get("start_known"), "tlo_start": out.get("tlo_start"),
    "start_reason": out.get("start_reason"),
    "rapid_lines": u("rapid_lines", "<u4"), "rapid_seq": u("rapid_seq", "<u4"),
    "rapid_tcum": u("rapid_tcum", "<f4"), "rapid_brk": u("rapid_brk", "<u1"),
    "rapid_ustart": u("rapid_ustart", "<u1"), "feed_seq": u("feed_seq", "<u4"),
    "stale_offset_lines": out.get("stale_offset_lines"),
    "probe_bands": out.get("probe_bands"), "probe_notes": out.get("probe_notes"),
    "stale_offset_untracked": out.get("stale_offset_untracked"),
    "feed_tcum": u("feed_tcum", "<f4"),
    "feed_dep": u("feed_dep", "<u1"), "rapid_dep": u("rapid_dep", "<u1"),
    "feed_dep_basis": u("feed_dep_basis", "<u1"), "rapid_dep_basis": u("rapid_dep_basis", "<u1"),
    "feed_dep_f": u("feed_dep_f", "<f4"), "rapid_dep_f": u("rapid_dep_f", "<f4"),
    "start_believed": out.get("start_believed"), "position_read_lines": out.get("position_read_lines"),
    "start_dep_unavailable": out.get("start_dep_unavailable"),
    "start_writes_untracked": out.get("start_writes_untracked"),
    "start_unbound": out.get("start_unbound"),
    "feed_lines_all": u("feed_lines", "<u4"), "python_reads": [ln for ln in err.getvalue().splitlines()
                                                              if ln.startswith("python remap reads")],
    "meta": {k: meta.get(k) for k in ("start_known", "tlo_start", "start_mode", "start_reason")},
    "digest_without_start": __import__("hashlib").sha256(
        __import__("msgspec").msgpack.encode(comparable)).hexdigest(),
    # the same without the stats (a program's text size is in them)
    "digest_without_stats": __import__("hashlib").sha256(__import__("msgspec").msgpack.encode(
        {k: v for k, v in comparable.items() if k != "stats"})).hexdigest(),
}))
