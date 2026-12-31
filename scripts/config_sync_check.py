#!/usr/bin/env python3
"""Deployed-config drift checker (W2 P7).

install.sh deploys the three profiles in profiles.json and links shared
code/models to the checkout. INI limits/settings and mutable state stay local.

This tool prints the EXACT drifted lines per file so that carry-over is a
copy-paste, not an investigation. It is warn-only by design: local edits
are legitimate (that is why install.sh keeps the copy), so the operator
decides what to merge. Expected local divergence never reports:

- whole runtime-artifact files (``*.var``, ``*.tbl``, probe results,
  backups, logs) — LinuxCNC mutates these;
- per-install ``[DISPLAY]``/camera settings lines (WEBUI_TOKEN,
  WEBUI_DEV/HOST/PORT/BROWSER, LOG_DIR, ALLOWED_ORIGINS, CAMERA_*);
- files symlinked back into the repo (in sync by construction — the
  lcnc_webui.hal safety glue).
- comment-only edits (migrated INIs can retain older documentation).

Exit code: 0 = no drift, 1 = drift reported, 2 = usage/environment error.
install.sh runs it warn-only (non-zero never aborts an install).
"""
import argparse
import difflib
import os
import json
import shutil
import shlex
from pathlib import Path

from install_examples import (render_ini, ini_line_problems, python_read_migration, PYTHON_MIGRATION_FILE,
                              PYTHON_TOPLEVEL_ASSET)
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_REPO = os.path.normpath(os.path.join(_HERE, "..", "examples", "sim_config"))
DEFAULT_DEPLOYED = os.path.expanduser("~/linuxcnc/configs/lcnc_suite_sim")

#: File types worth comparing: config templates and the preview-critical
#: code they reference (the TWP remap fork rides the config dir).
COMPARE_EXT = {".ini", ".hal", ".ngc", ".py", ".comp"}

#: Runtime artifacts LinuxCNC (or the operator) mutates — never compared.
ARTIFACT_RE = re.compile(
    r"(\.var(\.bak)?$|\.tbl$|\.bak(\.|$)|\.log$|^probe-(results|scan)|position.*\.txt$)",
    re.IGNORECASE)

#: Per-install settings lines whose divergence is expected and healthy.
LOCAL_LINE_RE = re.compile(
    r"^\s*(WEBUI_TOKEN|WEBUI_DEV|WEBUI_HOST|WEBUI_PORT|WEBUI_BROWSER|"
    r"WEBUI_ALLOWED_ORIGINS|LOG_DIR|CAMERA_\w+)\s*=",
    re.IGNORECASE)


def is_artifact(name):
    return bool(ARTIFACT_RE.search(name))


#: INI keys LinuxCNC reads IN ORDER (HAL files load one after the other):
#: such a line in another place is a real difference.
ORDERED_INI_KEYS = frozenset({"HALFILE", "HALCMD", "POSTGUI_HALFILE", "SHUTDOWN"})

#: Repeated keys whose ORDER LinuxCNC does not use: REMAP — rs274ngc reads
#: every line into a table keyed by its code (rs274ngc_pre.cc 1029,
#: interp_remap.cc 489: a second line for one code is an error, "already
#: remapped"). With every code once on each side the lines are a set; with a
#: code twice they are compared in order.
SET_INI_KEYS = frozenset({"REMAP"})


def _same_reading(key, a, b):
    """Whether LinuxCNC reads the same from a key's values `a` and `b` (in
    file order, None = absent)."""
    if a == b:
        return True
    if key in SET_INI_KEYS and a is not None and b is not None:
        codes = [[v.split()[0].upper() if v.split() else "" for v in vs] for vs in (a, b)]
        return all(len(set(c)) == len(c) for c in codes) and sorted(a) == sorted(b)
    return False


def _ini_sections(lines):
    """The [SECTION] each line belongs to ("" before the first)."""
    out, sec = [], ""
    for ln in lines:
        st = ln.strip()
        if st.startswith("[") and st.endswith("]"):
            sec = st[1:-1].strip().upper()
        out.append(sec)
    return out


def _ini_reading(lines, secs):
    """What LinuxCNC reads from one INI text, for the drift's order rule:
    how many blocks each section name heads, and each (section, key)'s
    values in file order."""
    blocks, values = {}, {}
    for ln, sec in zip(lines, secs):
        st = ln.strip()
        if st.startswith("[") and st.endswith("]"):
            blocks[sec] = blocks.get(sec, 0) + 1
        elif "=" in st and not st.startswith(("#", ";")):
            k, v = st.split("=", 1)
            values.setdefault((sec, k.strip().upper()), []).append(v.strip())
    return blocks, values


def drifted_lines(repo_text, deployed_text, ini=False):
    """Non-whitelisted drift between two file bodies.

    Returns (missing_from_deployed, local_only) — lists of (lineno_hint,
    line) where lineno_hint is the line number in the file the line came
    FROM (repo for missing, deployed for local-only). Pure.

    `ini`: a line that only MOVED inside its INI section (the same text on
    both sides, the same [SECTION]) is no drift — the installer adds a
    missing suite key at the section's start, the template has it further
    down, and LinuxCNC does not read a section's keys in order. Only where
    the order cannot matter (Codex R70 VP-I34, measured with linuxcnc.ini):
    the ORDERED sequence of the key's values in its section must be the same
    on both sides — `find` takes the first (two swapped MAX_VELOCITY lines
    read 20 instead of 10), `findall` the list — except a key whose lines
    LinuxCNC keys by their own content (SET_INI_KEYS: REMAP, one line per
    code); a section that occurs more than once is read in its FIRST block
    only (a key in the second [A] block reads nothing), so its lines are
    compared in order, like a key in ORDERED_INI_KEYS. A .hal file always is.
    """
    sm = difflib.SequenceMatcher(
        a=repo_text.splitlines(), b=deployed_text.splitlines(), autojunk=False)
    missing, local = [], []
    for tag, a0, a1, b0, b1 in sm.get_opcodes():
        if tag == "equal":
            continue
        for i in range(a0, a1):
            ln = sm.a[i]
            if ln.strip() and not ln.lstrip().startswith(("#", ";")) and not LOCAL_LINE_RE.match(ln):
                missing.append((i + 1, ln))
        for j in range(b0, b1):
            ln = sm.b[j]
            if ln.strip() and not ln.lstrip().startswith(("#", ";")) and not LOCAL_LINE_RE.match(ln):
                local.append((j + 1, ln))
    if ini and missing and local:
        a_sec, b_sec = _ini_sections(sm.a), _ini_sections(sm.b)
        a_blocks, a_values = _ini_reading(sm.a, a_sec)
        b_blocks, b_values = _ini_reading(sm.b, b_sec)

        def moved_key(sec, ln):
            key = ln.split("=", 1)[0].strip().upper() if "=" in ln else None
            if (key in ORDERED_INI_KEYS or a_blocks.get(sec, 0) > 1 or b_blocks.get(sec, 0) > 1
                    or not _same_reading(key, a_values.get((sec, key)), b_values.get((sec, key)))):
                return None
            return (sec, ln.strip())
        pool = {}
        for i, ln in local:
            k = moved_key(b_sec[i - 1], ln)
            if k:
                pool.setdefault(k, []).append(i)
        keep_missing, gone_local = [], set()
        for i, ln in missing:
            k = moved_key(a_sec[i - 1], ln)
            if k and pool.get(k):
                gone_local.add(pool[k].pop(0))   # the same line, moved within its section
            else:
                keep_missing.append((i, ln))
        missing = keep_missing
        local = [(j, ln) for j, ln in local if j not in gone_local]
    return missing, local


#: Realtime components the sim configs load, built by install.sh with
#: `sudo halcompile --install` — a missing one makes LinuxCNC refuse the
#: HAL file that loads it ("module not found").
SIM_COMPONENTS = {
    "sim_toolsetter": "sim_toolsetter/sim_toolsetter.comp",
    "xyzacb_trsrn": "twp/xyzacb_trsrn.comp",
    "sim_twp_contact": "sim_twp_contact/sim_twp_contact.comp",
}


def rtlib_dir(launcher=None):
    """LinuxCNC's realtime module directory, as its `linuxcnc` launcher
    script sets LINUXCNC_RTLIB_DIR (a package or a run-in-place build).
    None when the launcher or the line is not found — no claim then."""
    launcher = launcher or shutil.which("linuxcnc")
    if not launcher:
        return None
    try:
        with open(launcher, errors="replace") as f:
            for line in f:
                if line.startswith("LINUXCNC_RTLIB_DIR="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        return None
    return None


def component_problem(repo_dir, name, modules=None):
    """The actionable diagnostic shared by the drift check and HAL startup.
    An unknown module directory is unconfirmed, not a successful preflight.
    This only reads paths: it never installs or loads a component.
    """
    source = Path(repo_dir).resolve() / SIM_COMPONENTS[name]
    command = "sudo halcompile --install " + shlex.quote(str(source))
    modules = modules if modules is not None else os.environ.get("LINUXCNC_RTLIB_DIR") or rtlib_dir()
    if not modules:
        return f"{name}: LinuxCNC module directory unknown — check LinuxCNC. Install if needed:\n  {command}"
    if (Path(modules) / (name + ".so")).is_file():
        return None
    return f"{name} is not installed in {modules} — configs that load it will not start. Run:\n  {command}"


def check_components(repo_dir, out=sys.stdout, modules=None):
    """Report every sim component whose module is not installed. Returns the
    number missing (0 = all present, or the module dir is unknown)."""
    modules = modules if modules is not None else rtlib_dir()
    if not modules:
        print("\n[COMPONENT] LinuxCNC's module directory not found — "
              "sim components not checked", file=out)
        return 0
    missing = 0
    for name in SIM_COMPONENTS:
        problem = component_problem(repo_dir, name, modules)
        if problem:
            missing += 1
            print("\n[COMPONENT] " + problem, file=out)
    return missing


def check_ini_lines(deployed_dir, out=sys.stdout):
    """Every deployed INI as LinuxCNC's reader sees it: a line over its
    LINELEN is cut silently (the installed TWP SUBROUTINE_PATH lost its last
    folder this way). Returns the number of INIs with a problem."""
    bad = 0
    for path in sorted(Path(deployed_dir).glob("*.ini")):
        problems = ini_line_problems(path.read_text(errors="replace"))
        if problems:
            bad += 1
            print(f"\n[TRUNCATED] {path.name} — LinuxCNC reads it differently than written:", file=out)
            for p in problems:
                print(f"  {p}", file=out)
    return bad


def check(repo_dir, deployed_dir, out=sys.stdout):
    """Compare every comparable repo file against its deployed twin.

    Returns the number of drifted/missing files (0 = clean)."""
    if not os.path.isdir(repo_dir):
        print(f"repo config dir not found: {repo_dir}", file=sys.stderr)
        return -1
    if not os.path.isdir(deployed_dir):
        print(f"deployed config dir not found: {deployed_dir} "
              f"(nothing installed — nothing to check)", file=out)
        return 0
    drift_files = 0
    manifest = Path(repo_dir) / "profiles.json"
    catalog = json.loads(manifest.read_text()) if manifest.is_file() else None
    selected = ({p["ini"] for p in catalog["profiles"]}
                | {f for p in catalog["profiles"] for f in p["programs"]}) if catalog else None
    # the installer's own [PYTHON] lines (F-G5X step 1) are no drift: the
    # expected INI carries what its ownership record says it inserted
    try:
        owned = json.loads((Path(deployed_dir) / PYTHON_MIGRATION_FILE).read_text())
    except (OSError, ValueError):
        owned = {}
    for root, _dirs, files in os.walk(repo_dir):
        for name in sorted(files):
            ext = os.path.splitext(name)[1].lower()
            if ext not in COMPARE_EXT or is_artifact(name):
                continue
            rpath = os.path.join(root, name)
            rel = os.path.relpath(rpath, repo_dir)
            if selected is not None and rel not in selected and not any(
                    rel.startswith(folder + os.sep) for folder in catalog["shared"]):
                continue
            dpath = os.path.join(deployed_dir, rel)
            if not os.path.exists(dpath):
                drift_files += 1
                print(f"\n[MISSING] {rel} — in the repo template but not "
                      f"deployed (new file since install?)", file=out)
                continue
            # Symlinked back into the repo = in sync by construction.
            if os.path.islink(dpath) and \
                    os.path.realpath(dpath) == os.path.realpath(rpath):
                continue
            try:
                with open(rpath, errors="replace") as f:
                    rtext = f.read()
                    if catalog and ext == ".ini":
                        suite = Path(repo_dir).resolve().parents[1]
                        rtext = render_ini(rtext, rtext, suite)
                        if isinstance(owned, dict) and owned.get(rel):
                            rtext, _own = python_read_migration(rtext, rel, owned[rel].get("profile"),
                                                                str(suite / PYTHON_TOPLEVEL_ASSET), None, False, [])
                with open(dpath, errors="replace") as f:
                    dtext = f.read()
            except OSError as e:
                drift_files += 1
                print(f"\n[UNREADABLE] {rel}: {e}", file=out)
                continue
            missing, local = drifted_lines(rtext, dtext, ini=ext == ".ini")
            if not missing and not local:
                continue
            drift_files += 1
            print(f"\n[DRIFT] {rel}", file=out)
            for lineno, ln in missing[:40]:
                print(f"  repo-only    (repo L{lineno}): {ln}", file=out)
            if len(missing) > 40:
                print(f"  … {len(missing) - 40} more repo-only lines", file=out)
            for lineno, ln in local[:40]:
                print(f"  local-only   (deployed L{lineno}): {ln}", file=out)
            if len(local) > 40:
                print(f"  … {len(local) - 40} more local-only lines", file=out)
    return drift_files


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=DEFAULT_REPO,
                    help=f"repo template dir (default {DEFAULT_REPO})")
    ap.add_argument("--deployed", default=DEFAULT_DEPLOYED,
                    help=f"deployed config dir (default {DEFAULT_DEPLOYED})")
    a = ap.parse_args()
    n = check(a.repo, a.deployed)
    if n < 0:
        return 2
    if os.path.isdir(a.deployed):
        n += check_ini_lines(a.deployed)
    n += check_components(a.repo)
    if n == 0:
        print("config sync: deployed config matches the repo templates "
              "(per-install settings lines and runtime artifacts excluded)")
        return 0
    print(f"\nconfig sync: {n} file(s) drifted from the repo templates. "
          f"Local edits are legitimate — carry over the repo-only lines you "
          f"want (the P0 class: a template gained a line your copy lacks).")
    return 1


if __name__ == "__main__":
    sys.exit(main())
