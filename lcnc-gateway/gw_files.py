"""Programs and macros as files: their folders (as the INI names them), what a
macro's name may be and what its file says, and the one way a new text gets
there (`_atomic_stream_write`: beside the old one, then in its place). The
routes that send and take them stand above.

Used as `gw_files.name`, never `from gw_files import` (gateway_source.py)."""
import asyncio
import errno
from stat import S_ISREG
import os
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import contextlib
from typing import Any, Dict, Optional, Tuple
from fastapi import UploadFile, HTTPException
import lcnc_trace as _trace
from side_read import SideRead
from gateway_util import canonical_path
from command_policy import mdi_line_refusal
import macro_files
import gw_facts
import gw_link
import gw_lane
import gw_sources
import gw_settings


def _forget_the_program_folder() -> None:
    global _nc_files_dir
    _nc_files_dir = None


# ---- NC files directory ----
# ALLOWED_EXTENSIONS now lives in gateway_util (imported at top).
MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50 MB (G-code can legitimately be this large)


_nc_files_dir: Optional[str] = None


_nc_files_ini: Optional[str] = None   # INI identity the _nc_files_dir cache is keyed to


def get_probe_macros() -> list:
    """List probe macro names from subroutine paths."""
    cfg = gw_facts.get_ini_config()
    paths = cfg.get("subroutine_paths", [])
    macros = []
    seen = set()
    for d in paths:
        try:
            for f in sorted(os.listdir(d)):
                if f.startswith("probe_") and f.endswith(".ngc") and f not in seen:
                    seen.add(f)
                    macros.append(f[:-4])  # strip .ngc
        except OSError:
            continue
    return macros


def get_nc_files_dir() -> str:
    """Return NC files directory from the LinuxCNC INI, fallback ~/linuxcnc/nc_files.

    Reads PROGRAM_PREFIX from LCNC_INI_FILE (exported by the launcher) — the same
    boot-independent source get_tool_tbl_path() uses — instead of STAT.ini_filename,
    so it never polls the NML status channel on the event loop and works before
    try_connect_lcnc succeeds (B4). Cached and keyed to the active INI so an INI
    change re-resolves; only a tiny INI parse on first use / INI change.
    """
    global _nc_files_dir, _nc_files_ini
    ini_path = os.environ.get("LCNC_INI_FILE")
    if _nc_files_dir is not None and ini_path == _nc_files_ini:
        return _nc_files_dir

    resolved = None
    if ini_path:
        try:
            ini = gw_facts._ini_open(ini_path)
            prefix = ini.find("DISPLAY", "PROGRAM_PREFIX")
            if prefix:
                prefix = os.path.expanduser(prefix)
                if not os.path.isabs(prefix):
                    prefix = os.path.join(os.path.dirname(ini_path), prefix)
                prefix = os.path.realpath(prefix)
                if os.path.isdir(prefix):
                    resolved = prefix
        except Exception as e:
            _trace.emit_exc("ini.nc_files_parse_failed", e, ini_path=ini_path)

    if resolved is None:
        resolved = os.path.expanduser("~/linuxcnc/nc_files")
        os.makedirs(resolved, exist_ok=True)

    _nc_files_dir = resolved
    _nc_files_ini = ini_path
    return resolved


def _file_publish_effect(dest_path: str) -> "contextlib.AbstractContextManager[None]":
    """A program or macro file's publish or delete (P2b-3), wrapped around
    the change in its thread: a macro is a subroutine-path input — of every
    program that calls it, simplified to always; a program is an input when
    it is the file the published or the running parse reads. Any other file
    reaches no parse (no effect booked). Its paths are resolved at the CALL —
    a commit calls it before its admission, so no read stands between that
    and the file (Codex R471 MT-I35) —; a parse that begins before the effect
    is ENTERED is taken for one of this file (a generation more, never one
    too few)."""
    cp = canonical_path(dest_path)
    mdir = _macro_folder_path()
    if mdir and canonical_path(os.path.dirname(dest_path)) == canonical_path(mdir):
        return gw_sources._file_effect("macro_file")
    names = gw_sources._parse_file_names()
    if cp in {canonical_path(f) for f in names if f}:
        return gw_sources._file_effect("program_file")
    return gw_sources._file_effect_if_another_parse(names)


def _macro_now(mstate: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
    """The macro as its file says NOW (_macro_entry; in a thread), None
    without one; _MacroOutside as _macro_bytes."""
    got = _macro_bytes(mstate, os.path.join(mstate["dir"], name + ".ngc"))
    return None if got is None else _macro_entry(mstate, name, got[0], 0.0)


def _macro_call_precheck(mstate: Dict[str, Any], name: str, revision: str,
                         values: list) -> Tuple[Optional[str], Optional[str]]:
    """run_macro's refusal of its values, read before any write (package 3a
    A2, Codex R363): the file as the list admits it, its revision, its
    header's build with the operator's values — (refusal, the header's
    FRAME). (None, frame) = they build, and the class goes with that frame
    (3b-2 B, MT-I203); the binding build after _start_guard repeats it under
    the source lock and verifies the frame."""
    try:
        entry = _macro_now(mstate, name)
    except _MacroOutside as e:
        return str(e), None
    if entry is None:
        return "Macro not found — reload the macros", None
    if entry["revision"] != revision:
        return "Macro changed — hold again", None
    if not entry["runnable"]:
        return entry["reason"], None
    call = macro_files.build_call(entry, values)
    if call.get("error"):
        return call["error"], None
    return mdi_line_refusal(call["line"]), entry["frame"]      # the line LinuxCNC gets (Codex R366 VM-I11)


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass  # safe-silent: best-effort temp cleanup, already-gone is fine


# Injectable file opener for _atomic_stream_upload — tests substitute a blocking
# writer to exercise cancellation during an in-flight write (review #5).
_upload_file_opener = os.fdopen


# errno values that mean "this filesystem cannot hard-link" — the no-replace
# publish is then REFUSED rather than emulated (a copy fallback would expose a
# partial file under the final name, breaking the never-a-partial-file
# contract). ENOTSUP/EOPNOTSUPP alias on Linux; both spelled out for clarity.
_LINK_UNSUPPORTED_ERRNOS = frozenset(
    e for e in (
        getattr(errno, "EPERM", None), getattr(errno, "ENOTSUP", None),
        getattr(errno, "EOPNOTSUPP", None), getattr(errno, "EXDEV", None),
        getattr(errno, "EMLINK", None),
    ) if e is not None
)


def _publish_no_replace(tmp: str, dest_path: str) -> None:
    """Publish ``tmp`` as ``dest_path`` WITHOUT replacing an existing file.

    ``os.link`` is atomic and fails with EEXIST when the name is taken — so two
    concurrent uploads of the same name race to exactly one winner. The temp is
    unlinked by the caller either way. Raises HTTPException 409 on a name clash
    and 500 (traced ``upload.no_replace_unsupported``) when the filesystem
    cannot link; the destination never exists partially on either path.
    """
    try:
        os.link(tmp, dest_path)
    except FileExistsError:
        raise HTTPException(status_code=409, detail={
            "error": "exists", "filename": os.path.basename(dest_path),
        })
    except OSError as e:
        if e.errno in _LINK_UNSUPPORTED_ERRNOS:
            _trace.emit("upload.no_replace_unsupported", level="error",
                        dest=dest_path, errno=e.errno, msg=str(e))
            raise HTTPException(
                status_code=500,
                detail="filesystem does not support atomic no-replace publish",
            )
        raise


async def _atomic_stream_write(chunks, dest_path: str, max_bytes: int,
                               replace: bool = True, gate=None, after_publish=None) -> int:
    """Stream an async iterator of byte chunks to ``dest_path`` atomically and
    bounded, keeping the event loop free. Shared core for ``POST /upload``
    (multipart) and ``PUT /save`` (raw body) — one machinery, not two.

    Every blocking disk op (mkstemp/write/flush/fsync/close/replace/unlink) is
    offloaded via run_in_executor, so a slow disk, an fsync, or a large file
    can't stall the HAL heartbeat (#35). The body is never materialized whole —
    that also avoids the multi-MB allocation burst that feeds gen-2 GC (mmw#4).

    Bounded: rejects with 413 the instant the running byte count exceeds
    ``max_bytes`` (no oversized buffering). Atomic + durable: writes to a
    ``.part`` temp in the destination dir, fsyncs, then publishes — with
    ``os.replace`` when ``replace`` is set, else ``os.link`` which refuses an
    existing name with 409 (UI-09: an upload never silently overwrites) — and
    removes the temp on ANY failure, so LinuxCNC never sees a partial file.
    Returns the number of bytes written.

    ``gate`` (package 5, Codex VP69-02): a callable returning a refusal or
    None, run under _source_lock IMMEDIATELY before the publish, the publish
    still under the lock — the slow part (receiving, fsync) stays outside.
    A refusal answers 409 (``{"error": "refused", **refusal}`` for a dict,
    ``"reason"`` for a string) and drops the temp.

    ``after_publish`` (a macro rename, operator 2026-10-03): a blocking
    callable run right after the publish, still under _source_lock (it
    needs a ``gate``). When it fails, the published file leaves again —
    nothing was renamed — and the request answers 500.

    The publish, ``after_publish`` and that rollback are ONE blocking commit
    held to its END under the lock (`_thread_to_end`, Codex R70 VP-I29): a
    cancelled request — cancelled twice too — keeps the lock until the
    commit's thread has finished, so no start and no second writer gets in
    between a publish and its removal or rollback.
    """
    loop = asyncio.get_event_loop()
    dest_dir = os.path.dirname(dest_path) or "."
    # Dedicated single-thread executor so THIS request's file ops serialize on one
    # thread. If the coroutine is cancelled mid-write, the queued close/unlink run
    # AFTER the in-flight write finishes rather than racing it on another pool
    # thread (review #5). Uploads/saves are infrequent, so the thread is cheap.
    io_ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="upload-io")
    try:
        fd, tmp = await loop.run_in_executor(
            io_ex, lambda: tempfile.mkstemp(dir=dest_dir, suffix=".part")
        )
        written = 0
        try:
            f = _upload_file_opener(fd, "wb")
            try:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise HTTPException(status_code=413, detail="File too large (max 50 MB)")
                    await loop.run_in_executor(io_ex, f.write, chunk)
                await loop.run_in_executor(io_ex, lambda: (f.flush(), os.fsync(f.fileno())))
            finally:
                await loop.run_in_executor(io_ex, f.close)
            def _commit():
                nonlocal tmp
                # which parse reads this file (its paths resolved): before the
                # admission — no read between it and the file (R471 MT-I35)
                effect = _file_publish_effect(dest_path)
                if gate is not None:
                    # Admitted in the publish's own thread, under the
                    # _source_lock held around it (button gates BG-14 — the
                    # lesson of package A: after every wait, at the write).
                    refusal = gate()
                    if refusal:
                        raise HTTPException(status_code=409, detail={"error": "refused", **(
                            refusal if isinstance(refusal, dict) else {"reason": refusal})})
                # the publish, after_publish and any rollback are ONE held
                # commit to its last possible file effect (Codex R447 MT-I25 B)
                with effect:
                    if replace:
                        os.replace(tmp, dest_path)
                        tmp = None  # published — don't unlink in finally
                    else:
                        _publish_no_replace(tmp, dest_path)
                    # linked — the temp name is unlinked in finally; the data is
                    # already durable under dest_path.
                    if after_publish is not None:
                        try:
                            after_publish()
                        except OSError as e:
                            _safe_unlink(dest_path)
                            raise HTTPException(status_code=500, detail=f"Not renamed — {e.strerror or e}")
            if gate is None:
                await loop.run_in_executor(io_ex, _commit)
            else:
                async with gw_lane._get_source_lock():
                    await gw_link._thread_to_end(loop.run_in_executor(io_ex, _commit))
            return written
        finally:
            if tmp is not None:
                await loop.run_in_executor(io_ex, _safe_unlink, tmp)
    finally:
        io_ex.shutdown(wait=False)


async def _atomic_stream_upload(file: "UploadFile", dest_path: str,
                                max_bytes: int, chunk_size: int = 1 << 20,
                                replace: bool = True, gate=None) -> int:
    """Multipart-upload adapter over _atomic_stream_write: reads are async
    (Starlette's threadpool — yields to the loop between chunks)."""
    async def _chunks():
        while True:
            chunk = await file.read(chunk_size)
            if not chunk:
                return
            yield chunk
    return await _atomic_stream_write(_chunks(), dest_path, max_bytes, replace=replace, gate=gate)


# ---- Macros as files (package 5, stage B; docs/reviews/makros.plan.md) ----
# A macro is <name>.ngc in [DISPLAY] WEBUI_MACRO_DIR, a folder on
# [RS274NGC] SUBROUTINE_PATH, run by `o<name> call […]` (run_macro). The
# header grammar and every interpreter rule live in macro_files.py (pure).
MAX_MACRO_SIZE = 1 << 20


def _milltask_cwd(ini_path: str) -> Optional[str]:
    """The working directory of the milltask running this INI — the first
    place find_ngc_file looks (rs274ngc_pre.cc:2669-2683) and the base of
    every relative SUBROUTINE_PATH entry. None when there is not exactly one."""
    want = os.path.realpath(ini_path)
    found = []
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return None
    for pid in pids:
        try:
            with open(f"/proc/{pid}/comm") as f:
                if f.read().strip() != "milltask":
                    continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
            ini = next((argv[i + 1].decode() for i, a in enumerate(argv[:-1]) if a == b"-ini"), None)
            if ini and os.path.realpath(os.path.join(os.readlink(f"/proc/{pid}/cwd"), ini)) == want:
                found.append(os.readlink(f"/proc/{pid}/cwd"))
        except OSError:
            continue
    return found[0] if len(found) == 1 else None


def macro_dir_state() -> Dict[str, Any]:
    """The macro folder and every reason macros cannot run from it.

    {dir, problems, prefix, subroutine_dirs, cwd}: `dir` None without a
    configured, existing folder; any problem makes every macro not runnable
    (a folder problem names itself, never a silent default). Reads the INI
    through LinuxCNC's own reader — the one that truncates a 255-character
    line exactly as the interpreter sees it."""
    out: Dict[str, Any] = {"dir": None, "problems": [], "prefix": "", "subroutine_dirs": [], "cwd": None}
    ini_path = os.environ.get("LCNC_INI_FILE")
    if not ini_path:
        out["problems"].append("No machine configuration (LCNC_INI_FILE)")
        return out
    try:
        ini = gw_facts._ini_open(ini_path)
        raw_dir = ini.find("DISPLAY", "WEBUI_MACRO_DIR")
        raw_prefix = ini.find("DISPLAY", "PROGRAM_PREFIX") or ""
        raw_sub = ini.find("RS274NGC", "SUBROUTINE_PATH") or ""
    except Exception as e:  # noqa: BLE001 - an unreadable INI is a named problem
        _trace.emit_exc("macros.ini_failed", e, ini_path=ini_path)
        out["problems"].append("Machine configuration not readable")
        return out
    if not raw_dir:
        out["problems"].append("No macro folder — set [DISPLAY] WEBUI_MACRO_DIR")
        return out
    mdir = gw_facts._ini_dir_path(ini_path, raw_dir)
    if not os.path.isdir(mdir):
        out["problems"].append(f"Macro folder {mdir} does not exist")
        return out
    out["dir"] = mdir
    out["prefix"] = gw_facts._ini_dir_path(ini_path, raw_prefix) if raw_prefix else ""
    if out["prefix"] and macro_files.folders_overlap(mdir, out["prefix"]):
        out["problems"].append("Macro folder and PROGRAM_PREFIX overlap — keep them apart")
    # the interpreter takes the first MAX_SUB_DIRS (10) entries; one that does
    # not exist is dropped by its realpath (rs274ngc_pre.cc:973-1001)
    subdirs = []
    for e in [x for x in raw_sub.split(":") if x.strip()][:10]:
        d = gw_facts._ini_dir_path(ini_path, e)
        if os.path.isdir(d):
            subdirs.append(d)
    out["subroutine_dirs"] = subdirs
    if os.path.realpath(mdir) not in subdirs:
        out["problems"].append("Macro folder not on [RS274NGC] SUBROUTINE_PATH")
    cwd = _milltask_cwd(ini_path)
    out["cwd"] = cwd
    if cwd is None:
        out["problems"].append("LinuxCNC not running — macros run once it is")
    elif os.path.realpath(cwd) != os.path.dirname(os.path.realpath(ini_path)):
        out["problems"].append("LinuxCNC runs outside the configuration folder — relative paths differ")
    return out


def _macro_entry(state: Dict[str, Any], name: str, data: bytes, mtime: float) -> Dict[str, Any]:
    """One macro as the client sees it: metadata, revision, runnable/why."""
    try:
        text = data.decode("utf-8")
        meta = macro_files.parse_macro(name, text)
    except UnicodeDecodeError:
        meta = {"name": name, "title": None, "units": None, "frame": None, "params": [],
                "description": [], "warnings": [],
                "errors": [{"line": 0, "message": "Not UTF-8 text"}]}
    path = os.path.join(state["dir"], name + ".ngc")
    if state["problems"]:
        reason = state["problems"][0]
    else:
        resolved = macro_files.resolve_oword(name, state["cwd"], state["prefix"], state["subroutine_dirs"])
        reason = macro_files.runnable_reason(meta, path, resolved)
    return {**meta, "revision": macro_files.revision_of(data), "mtime": mtime,
            "runnable": reason is None, "reason": reason}


class _MacroOutside(Exception):
    """A macro name whose file leads out of the macro folder or to no file."""


def _macro_bytes(state: Dict[str, Any], path: str,
                 limit: Optional[int] = MAX_MACRO_SIZE + 1) -> Optional[Tuple[bytes, float]]:
    """The ONE admission of a macro FILE (Codex R70 VP-I33) — the list, a
    read, a start and every write's base check go through it: `<name>.ngc`
    resolved must be a regular file inside the macro folder (a link within
    the folder is followed, as the interpreter follows it), read through a
    descriptor that follows no further link. (bytes, mtime); None when the
    name has no file; _MacroOutside when it leads out of the folder or to
    no regular file — a correctly formed name proves neither. The open never
    waits (O_NONBLOCK: a named pipe opens at once instead of waiting for a
    writer) and the type is checked on the DESCRIPTOR before anything reads
    from it (Codex R71 VP-I33 rest: a FIFO blocked the open, a directory
    raised from fdopen)."""
    if not os.path.lexists(path):
        return None
    name = os.path.basename(path)
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(state["dir"]) + os.sep):
        raise _MacroOutside(f"{name} leads out of the macro folder")
    try:
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        if os.path.lexists(path):
            raise _MacroOutside(f"{name} leads to no file")
        return None
    except OSError as e:   # ELOOP: a link put there after the check
        raise _MacroOutside(f"{name} leads out of the macro folder") from e
    try:
        st = os.fstat(fd)
        if not S_ISREG(st.st_mode):
            raise _MacroOutside(f"{name} leads to no file")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as f:
        return (f.read() if limit is None else f.read(limit)), st.st_mtime


def _list_macros() -> Dict[str, Any]:
    state = macro_dir_state()
    macros = []
    if state["dir"]:
        for fn in sorted(os.listdir(state["dir"])):
            if not fn.endswith(".ngc") or fn.startswith("."):
                continue
            try:
                got = _macro_bytes(state, os.path.join(state["dir"], fn))
            except (_MacroOutside, OSError):
                continue   # no macro: a read, the writers and a start refuse it alike
            if got is not None:
                macros.append(_macro_entry(state, fn[:-4], *got))
    return {"ok": True, "dir": state["dir"], "problems": state["problems"], "macros": macros}


def _macro_path(name: str) -> Tuple[Dict[str, Any], str]:
    """The folder state and `<name>.ngc` in it; 400/409 when there is none,
    403 when the name's file leads out of the folder (`_macro_bytes`)."""
    if not isinstance(name, str) or not macro_files.NAME_RE.match(name):
        raise HTTPException(status_code=400, detail="File name: lower-case letters, digits and _ only, at most 63")
    state = macro_dir_state()
    if not state["dir"]:
        raise HTTPException(status_code=409, detail=state["problems"][0])
    path = os.path.join(state["dir"], name + ".ngc")
    try:
        _macro_bytes(state, path, 0)
    except _MacroOutside as e:
        raise HTTPException(status_code=403, detail=str(e))
    return state, path


def _file_revision(state: Dict[str, Any], path: str) -> Optional[str]:
    """The revision of the macro file on disk (None: no file); raises
    _MacroOutside like `_macro_bytes`."""
    got = _macro_bytes(state, path, None)
    return macro_files.revision_of(got[0]) if got else None


def _macro_write_gate(state: Dict[str, Any], path: str, base: str, conn_key):
    """The refusal check a macro write runs under _source_lock right before
    it publishes: the whole sourceWrite rule (_write_admission_refusal — an
    armed writer, no start open, no run from line, no load in progress, a
    known idle interpreter; Codex R211 BG-25), the name's file inside the
    folder, the base revision still the file on disk (`new` =
    the name free), and no program of the same name in PROGRAM_PREFIX (it
    would win the interpreter's lookup). A refusal is the 409 body's
    `kind` with its fields — scripts/test_fixtures/macro_refusals.json;
    `revision` is the file read HERE, under the same lock (Codex R70
    VP-I31: Keep editing rebases on exactly it; null = the file is gone).
    `conn_key`: the writer's connection — armed at this moment, or the write
    is refused like a busy folder (button gates BG-14)."""
    name = os.path.basename(path)[:-len(".ngc")]

    def gate():
        # asked first (no file read for a writer already refused) and again
        # after the gate's own reads below, right before the publish (Codex
        # R471 MT-I35)
        why = gw_sources._write_admission_refusal(conn_key) or gw_settings._feature_refusal("macros")
        if why:
            return {"kind": "busy", "reason": why}
        try:
            current = _file_revision(state, path)
        except _MacroOutside as e:
            return {"kind": "outside", "reason": str(e), "name": name}
        if base == "new":
            if current is not None:
                return {"kind": "exists", "reason": "A macro of that name exists — reload",
                        "name": name, "revision": current}
        elif current != base:
            return {"kind": "conflict", "name": name, "revision": current,
                    "reason": ("Changed on disk — reload or keep editing" if current is not None
                               else "Deleted on disk — reload or keep editing")}
        taken = bool(state["prefix"]) and os.path.exists(os.path.join(state["prefix"], name + ".ngc"))
        # before `taken`: a delete and a rename's old name go on past it
        why = gw_sources._write_admission_refusal(conn_key)
        if why:
            return {"kind": "busy", "reason": why}
        if taken:
            return {"kind": "taken", "reason": f"Name taken by a program in {state['prefix']}", "name": name}
        return None
    return gate


def _program_write_refusal(dest_path: str, conn_key) -> Optional[str]:
    """A program write's admission at its publish (button gates BG-14): the
    sourceWrite rule with the writer's connection, then the macro-name rule —
    which reads the macro folder, so the sourceWrite rule again after it,
    right before the publish (Codex R471 MT-I35)."""
    return (gw_sources._write_admission_refusal(conn_key) or _program_name_refusal(dest_path)
            or gw_sources._write_admission_refusal(conn_key))


def _program_name_refusal(dest_path: str) -> Optional[str]:
    """A program file would shadow a macro: `<name>.ngc` directly in
    PROGRAM_PREFIX, the name a macro has (the interpreter lower-cases the
    o-word and appends `.ngc` — only that exact name shadows)."""
    try:
        state = macro_dir_state()
    except Exception:  # noqa: BLE001 - no macro state, nothing to shadow
        return None
    if not state["dir"] or not state["prefix"]:
        return None
    if os.path.dirname(os.path.realpath(dest_path)) != state["prefix"]:
        return None
    if os.path.isfile(os.path.join(state["dir"], os.path.basename(dest_path))):
        return "Name taken by a macro — choose another name"
    return None


_macros_version = 0          # bumped on every change of the macro folder


#: the folder as it was first seen after that change: (version, signature)
_macro_seen: Tuple[int, Optional[tuple]] = (-1, None)


_macro_dir_cache: Tuple[Optional[str], Optional[str]] = (None, None)   # (ini, dir)


def _macro_folder_path() -> Optional[str]:
    """WEBUI_MACRO_DIR resolved, cached per INI — the poller's cheap view."""
    global _macro_dir_cache
    ini_path = os.environ.get("LCNC_INI_FILE")
    if _macro_dir_cache[0] == ini_path:
        return _macro_dir_cache[1]
    d = None
    if ini_path:
        try:
            raw = gw_facts._ini_open(ini_path).find("DISPLAY", "WEBUI_MACRO_DIR")
            d = gw_facts._ini_dir_path(ini_path, raw) if raw else None
        except Exception as e:  # noqa: BLE001 - no folder, no signature
            _trace.emit_exc("macros.folder_path_failed", e)
    _macro_dir_cache = (ini_path, d)
    return d


def _macro_folder_sig() -> Optional[tuple]:
    d = _macro_folder_path()
    if not d:
        return None
    try:
        out = []
        with os.scandir(d) as it:
            for e in it:
                if e.name.endswith(".ngc") and not e.name.startswith("."):
                    st = e.stat()
                    out.append((e.name, st.st_mtime_ns, st.st_size))
        return tuple(sorted(out))
    except OSError:
        return ()


def _macros_changed(reason: str) -> None:
    """Clients reload the list: every client status loop sends
    `macros_changed` when the version moved (its own writes and the
    poller's folder check, which also catches an editor outside the suite)."""
    global _macros_version
    _macros_version += 1
    _trace.emit("macros.changed", reason=reason, version=_macros_version)


_macro_folder = SideRead("macro folder", lambda _version: _macro_folder_sig(), refresh_s=1.0)


def _check_macro_folder() -> None:
    """Status poller: the folder's (name, mtime, size) signature, read beside
    it once a second; a change made outside the suite bumps the version."""
    global _macro_seen
    now = _macro_folder.ask(_macros_version)
    if not now.ready:
        return
    version, sig = _macro_seen
    if version == _macros_version and sig is not None and now.value != sig:
        _macros_changed("folder")
    _macro_seen = (_macros_version, now.value)


async def _macro_read_or_raise(state: Dict[str, Any], path: str) -> Tuple[bytes, float]:
    """`_macro_bytes` for a route: 404 without a file, 403 out of the folder."""
    try:
        got = await asyncio.to_thread(_macro_bytes, state, path)
    except _MacroOutside as e:
        raise HTTPException(status_code=403, detail=str(e))
    if got is None:
        raise HTTPException(status_code=404, detail="Macro not found")
    return got


def _unlink_renamed(path: str) -> None:
    """The old name of a renamed macro leaves (its own seam for the tests)."""
    with _file_publish_effect(path):   # a macro name gone: a subroutine-path input (P2b-3)
        os.unlink(path)


def get_tool_library_dir():
    ini_path = os.environ.get('LCNC_INI_FILE')
    if ini_path:
        configured = gw_facts._ini_open(ini_path).find('DISPLAY', 'TOOL_LIBRARY_DIR')
        if configured:
            path = Path(configured).expanduser()
            return path if path.is_absolute() else Path(ini_path).parent / path
    return Path(get_nc_files_dir())
