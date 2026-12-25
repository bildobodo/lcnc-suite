#!/usr/bin/env python3
"""settings.json persistence (gateway modularization, issue #33).

Owns the per-INI settings file: the read-modify-write lock (#24), the
parse-failure refuse-to-clobber guard, and a `version` counter the status loop
watches to push settings_changed. The current-INI key is INJECTED (it derives
from STAT, which this module must not import), as is an optional load-error
callback — so the module stays linuxcnc/trace-free and unit-testable.

The cache only ever holds a WRITTEN state (review round 7, UI-I12 rest A):
every change is prepared on a deep copy and becomes the cache only after
the file write succeeded. A failed write (disk full, the refuse-to-clobber
guard) leaves the cache — and so the next settings_init/settings_changed
blob — at the last stored state: the WebUI reads an equal section in that
blob as the confirmation of a page-hide (sendBeacon) save, so an unwritten
value in the cache would have been reported "Saved".

Device profiles (settings split, operator 2026-11-07, plan Codex R334–R337).
A setting is either the MACHINE's — one value for every client, saved only by
an armed writer — or a DEVICE's: every browser profile (per origin) has its
own, saved by that device without arm, by another device only armed. The
file keeps the machine sections where schema 1 had them (an older gateway
still reads them) and adds `_v2` per INI:

  _v2.template   the device sections a NEW device starts with — made once
                 from the schema-1 display sections and the macro bar, then
                 changed only explicitly; its simulation is always off
                 (operator OP1: every new device starts without it)
  _v2.devices    public id → {token_sha256, name, created, last_seen,
                 last_address, sections, revs}
  _v2.revs       the machine sections' revisions

A device is known by a SECRET token (only its hash is stored) and shown by a
separate public id. A profile is made only by the device's own explicit
"Save device" (M8, operator 2026-12-06, plan Codex R622–R626): a connect with
a token the store does not know makes NOTHING — the device is UNSAVED, sees
the template and saves no device section until it is saved. Nothing removes a
profile on its own (R337): a profile leaves only by the explicit delete.
Every save names the revision it was made on (`base_rev`); a section another
writer changed since is refused as Stale with the current state — never
merged, never retried here.
"""
import copy
import hashlib
import json
import math
import secrets
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Callable, Deque, Dict, Iterable, List, Optional, Tuple, TypeGuard

from features import features_of, validate_features
from gateway_util import atomic_write_bytes
from json_types import JsonObject, JsonValue, to_int

# The machine's sections: one value for all clients, saved only by an armed
# writer (button gates Q2 / BG-19), acting in a client only once the server
# holds them. `macros` holds only the earlier MDI-line macros (kept as
# stored, never used again); the macro BAR is a device section (OP3).
# `features`: the switchable suite functions (package 3, features.py).
MACHINE_SECTIONS = frozenset({"machine", "toolsetter", "probe", "keyboard",
                              "gamepad", "mdi", "macros", "features", "probeCalibration"})

# The machine sections the GATEWAY alone writes (P5-1 c, plan v6): the active
# probe calibration — its value comes from a calibration's Apply or a Reset,
# never from a page's save. Every client save path is refused here.
GATEWAY_SECTIONS = frozenset({"probeCalibration"})
GATEWAY_SECTION_REFUSAL = "Set by Apply or Reset"
CALIBRATION_SECTION = "probeCalibration"
#: the offset's key in a probe section saved before P5: kept in the file until
#: the migration took it (save_section), never in a client's view of it
LEGACY_OFFSET = "calOffset"
#: the key the injected INI reader answers without a connection: no INI — the
#: calibration's own jobs never store under it (MT-I38)
NO_INI = "default"

# A device's sections: how THIS browser looks and what it runs for itself.
# Its own device saves them without arm (the former display sections, the
# macro bar — OP3 — and the simulation switch).
DEVICE_SECTIONS = frozenset({"display", "viewer", "panels", "camera",
                             "macroBar", "simulation"})

# The device sections a client acts on only once the server HOLDS them (the
# others apply at once in the tab that changed them): a simulation switched
# on by a refused or stale save must never start the check.
CONFIRMED_DEVICE_SECTIONS = frozenset({"simulation"})

# The sections that act only once stored: a save of one must name exactly the
# CURRENT revision, whoever wrote it — also the saving connection itself. Its
# page keeps ONE save of a section open at a time (WS or page hide), so an
# older revision is a save that was overtaken: a page-hide save landing after
# a newer one put the older value back (Codex R780 MT780-02). The free
# sections act at once and may have several on their way — see `_stale`.
STRICT_SECTIONS = MACHINE_SECTIONS | CONFIRMED_DEVICE_SECTIONS

# Sections the client may persist (the save routes reject anything else).
VALID_SECTIONS = MACHINE_SECTIONS | DEVICE_SECTIONS

# The sections a save needs no arm for — its own device's. The ONE
# classification every save path (WS, HTTP, the page-hide beacon) asks.
FREE_SECTIONS = DEVICE_SECTIONS
PROTECTED_SECTIONS = MACHINE_SECTIONS

SIMULATION_OFF: JsonObject = {"enabled": False}
DEVICE_NAME_MAX = 40
DEVICE_NAME_MISSING = "Device name missing — type a name"
_WRITES_KEPT = 32


def section_needs_arm(section: str) -> bool:
    """Does a save of `section` (on the writer's OWN device) need an armed
    writer? Unknown sections are refused before this by the VALID_SECTIONS
    check; treated as protected."""
    return section not in FREE_SECTIONS


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def valid_token(token: object) -> TypeGuard[str]:
    """A device token as the WebUI makes it: 32 hex digits (128 bits from
    crypto.getRandomValues)."""
    return (isinstance(token, str) and len(token) == 32
            and all(c in "0123456789abcdef" for c in token))


class UnknownDevice(LookupError):
    """No profile with that public id (or token)."""


class DeviceExists(LookupError):
    """A save of a device whose token already has a profile (M8): nothing is
    written — "Device already saved"."""


def device_name(name: object, *, required: bool) -> str:
    """A device's name as stored: trimmed, at most DEVICE_NAME_MAX
    characters; `required` (the save of a device, M8): at least one. Raises
    ValueError with the reason."""
    name = name.strip() if isinstance(name, str) else ""
    if required and not name:
        raise ValueError(DEVICE_NAME_MISSING)
    if len(name) > DEVICE_NAME_MAX:
        raise ValueError(f"A device name has at most {DEVICE_NAME_MAX} characters")
    return name


class CorruptSettings(RuntimeError):
    """settings.json parsed, but a part the store reads has the wrong shape
    (an object where it needs one, a hash that is no string). A server-side
    failure like the refuse-to-clobber guard's RuntimeError — before 2a the
    same file failed with whatever AttributeError / TypeError the access hit."""


def _without_offset(section: JsonObject) -> JsonObject:
    return {k: v for k, v in section.items() if k != LEGACY_OFFSET}


def _job_ini(ini: str) -> str:
    """The INI a calibration's storage job is for — refused without one."""
    if not ini or ini == NO_INI:
        raise ValueError("no machine INI — nothing stored")
    return ini


def _obj(value: JsonValue, where: str) -> JsonObject:
    """`value` as the JSON object the store needs, else CorruptSettings."""
    if isinstance(value, dict):
        return value
    raise CorruptSettings(f"settings.json: {where} is not an object")


class Stale(Exception):
    """The section changed since the save's base revision, by another writer.
    Carries the current state, so the client shows it at once."""
    def __init__(self, section: str, data: JsonValue, rev: int):
        super().__init__(f"{section} changed elsewhere — reloaded")
        self.section = section
        self.data = data
        self.rev = rev


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class SettingsStore:
    def __init__(self, path: Path, ini_key: Callable[[], str],
                 on_load_error: Optional[Callable[[Exception], None]] = None,
                 on_dropped: Optional[Callable[[str, str], None]] = None):
        self._path = path
        self._ini_key = ini_key
        self._on_load_error = on_load_error
        # a key a save carried that its section no longer has (section, key)
        self._on_dropped = on_dropped
        # Serializes RMW from BOTH the WS save path and the REST save/reset
        # routes (the latter not under _cmd_lock) — threading.Lock because the
        # guarded methods run in executor threads (#24). The READS take none:
        # a write is prepared on a copy and `_cache` is REPLACED once it is on
        # the disk, never changed in place — what a read finds there is one
        # state, from before a write or after it, and a disk that does not
        # answer holds up no reader (Codex R819 MT-I304). A write bumps
        # `version` last: read BEFORE the value, it never names a newer one.
        self._lock = threading.Lock()
        self._cache: Optional[Dict[str, JsonValue]] = None
        #: a save of the switches is under way, from before its admission
        #: (features)
        self.switching = False
        self._load_failed = False
        self.version = 0
        # Bumped when the device LIST changes (a new, renamed, deleted or
        # changed profile, a connect's last_seen) — the device views refresh.
        self.devices_version = 0
        # The writers of each section's recent revisions (this process only):
        # a FREE section's save made on revision r passes when every write
        # after r was the saving writer's own (its own earlier save still in
        # flight) — never a STRICT section's.
        self._writes: Dict[Tuple[str, str], Deque[Tuple[int, Optional[str]]]] = {}

    # ---- file ---------------------------------------------------------

    def _load_all(self) -> Dict[str, JsonValue]:
        """The full settings.json (all INI configs). A file that parses to
        anything but an object is a load failure like an unparsable one
        (the refuse-to-clobber guard below) — before 2a it was cached and
        every read failed on it."""
        if self._cache is not None:
            return self._cache
        if self._path.exists():
            try:
                with open(self._path, "r") as f:
                    data: JsonValue = json.load(f)
                    if not isinstance(data, dict):
                        raise CorruptSettings("settings.json: the file is not an object")
                    self._cache = data
                    self._load_failed = False
                    return data
            except Exception as e:
                # Parse failure: cache {} so reads degrade gracefully, but flag
                # it so WRITES are blocked — overwriting a corrupt file with one
                # section would wipe every other INI's settings, and the file may
                # be hand-recoverable.
                self._load_failed = True
                if self._on_load_error is not None:
                    self._on_load_error(e)
        self._cache = {}
        return self._cache

    def _save_all(self, all_data: Dict[str, JsonValue]) -> None:
        if self._load_failed and self._path.exists():
            raise RuntimeError(
                "settings.json failed to parse and was not overwritten; "
                "fix or remove the file and restart the gateway"
            )
        atomic_write_bytes(str(self._path), json.dumps(all_data, indent=2).encode("utf-8"))
        self._cache = all_data

    # ---- schema 2 -----------------------------------------------------

    @staticmethod
    def _v2(entry: JsonObject) -> JsonObject:
        """The INI entry's device part, made from schema 1 on first use (on
        the copy being prepared — it reaches the file with the next write).
        Idempotent: an entry that has it is left alone."""
        found = entry.get("_v2")
        if isinstance(found, dict) and found.get("schema") == 2:
            return found
        template: JsonObject = {}
        for s in ("display", "viewer", "panels", "camera"):
            if s in entry:
                template[s] = copy.deepcopy(entry[s])
        macros = entry.get("macros")
        bar = macros.get("bar") if isinstance(macros, dict) else None
        if isinstance(bar, list):
            template["macroBar"] = {"bar": copy.deepcopy(bar)}
        template["simulation"] = dict(SIMULATION_OFF)
        v2: JsonObject = {"schema": 2, "template": template, "devices": {}, "revs": {}}
        entry["_v2"] = v2
        return v2

    def _entry(self, all_data: Dict[str, JsonValue], ini: Optional[str] = None) -> JsonObject:
        """The entry of `ini` — a job's own INI — or of the current one."""
        return _obj(all_data.setdefault(self._ini_key() if ini is None else ini, {}), "this INI's entry")

    def _stored(self) -> Dict[str, JsonValue]:
        """What a READ stands on, taken without the lock: the stored state as
        it is now. Only the process' first read takes it (the file)."""
        stored = self._cache
        if stored is None:
            with self._lock:
                stored = self._load_all()
        return stored

    def _current(self, all_data: Dict[str, JsonValue], ini: Optional[str] = None) -> JsonObject:
        """The entry of `ini`, else of the current INI, in `all_data` (not a
        copy — never changed in place)."""
        return _obj(all_data.get(self._ini_key() if ini is None else ini, {}), "this INI's entry")

    def _read_entry(self) -> JsonObject:
        """The current INI's entry with its device part — a COPY (a read
        never writes; the migration lands with the next write)."""
        entry = copy.deepcopy(self._current(self._stored()))
        self._v2(entry)
        return entry

    @staticmethod
    def _devices(v2: JsonObject) -> JsonObject:
        return _obj(v2.get("devices"), "the device profiles")

    @staticmethod
    def _profile(v2: JsonObject, pid: str) -> Optional[JsonObject]:
        """The profile `pid`, None when there is none."""
        p = SettingsStore._devices(v2).get(pid)
        return None if p is None else _obj(p, f"device profile {pid}")

    @staticmethod
    def _fresh_device_sections(v2: JsonObject) -> JsonObject:
        """The device sections a device starts with: the template's, EVERY
        device section present — `{}` where the template has none (M8, Codex
        R625: a section missing on the server is what the page's one-time
        migration uploads its old local copy into; `{}` reads as the client's
        defaults, the same as missing) — and the simulation off (OP1, whatever
        the template says). The save of a device, its reset and the view of a
        device without a profile."""
        sections = copy.deepcopy(_obj(v2.get("template"), "the device template"))
        for s in DEVICE_SECTIONS:
            if s not in sections:
                sections[s] = {}
        sections["simulation"] = dict(SIMULATION_OFF)   # OP1, whatever the template says
        return sections

    @staticmethod
    def _profile_by_token(v2: JsonObject, token: str) -> Optional[str]:
        return SettingsStore._profile_by_hash(v2, token_hash(token))

    @staticmethod
    def _profile_by_hash(v2: JsonObject, h: str) -> Optional[str]:
        for pid, p in SettingsStore._devices(v2).items():
            stored = _obj(p, f"device profile {pid}").get("token_sha256", "")
            if not isinstance(stored, str):
                raise CorruptSettings(f"settings.json: device profile {pid}'s token hash is not a string")
            if secrets.compare_digest(stored, h):
                return pid
        return None

    # ---- reads --------------------------------------------------------

    def load(self) -> Dict[str, JsonObject]:
        """The machine's sections of the current INI (what acts the same for
        every client — the spindle feedback, the toolsetter …): every section
        that is an object. One that is not (a save took any JSON value before
        2a — `machine: null` stopped the status loop of every client that
        connected) is left out, as if never saved."""
        entry = self._current(self._stored())
        out: Dict[str, JsonObject] = {}
        for s in MACHINE_SECTIONS:
            value = entry.get(s)
            if isinstance(value, dict):
                out[s] = copy.deepcopy(value)
        return out

    def load_section(self, section: str) -> JsonValue:
        """One MACHINE section of the current INI config — a copy (P2: what a
        program start chooses and binds; a save in another thread lands before
        or after it, never half)."""
        return copy.deepcopy(self._current(self._stored()).get(section))

    def features(self) -> Dict[str, bool]:
        """The switches as they act now (features.features_of). The one read
        that WAITS — for a save of the switches: its admission asks whether a
        command runs, so a command that began after it must read what it
        stores (`switching` stands before that question; a command holds
        _cmd_lock before it looks here)."""
        if self.switching:
            with self._lock:
                return features_of(self._current(self._load_all()).get("features"))
        return features_of(self._current(self._stored()).get("features"))

    def view_for(self, device_id: Optional[str]) -> JsonObject:
        """What one client sees, flat as schema 1 (the client's sections keep
        their names): the machine's sections and its device's — the
        template's (every device section present, simulation off) for a
        client without a profile. `revs` names each section's revision,
        `device` the profile ({"id": None} = no profile)."""
        entry = self._read_entry()
        v2 = _obj(entry["_v2"], "the device part")
        settings: JsonObject = {s: entry[s] for s in MACHINE_SECTIONS if s in entry}
        macros = settings.get("macros")
        if isinstance(macros, dict):
            settings["macros"] = {k: v for k, v in macros.items() if k != "bar"}
        probe = settings.get("probe")
        if isinstance(probe, dict):
            # what a page saved, not what the file keeps for the migration:
            # a beacon save is confirmed by an EQUAL section in the view
            settings["probe"] = _without_offset(probe)
        machine_revs = _obj(v2.get("revs"), "the machine revisions")
        revs: JsonObject = {s: to_int(machine_revs.get(s, 0)) for s in MACHINE_SECTIONS}
        profile = self._profile(v2, device_id) if device_id else None
        device: JsonObject
        if profile is not None:
            settings.update(_obj(profile.get("sections"), f"device {device_id}'s sections"))
            profile_revs = _obj(profile.get("revs", {}), f"device {device_id}'s revisions")
            revs.update({s: to_int(profile_revs.get(s, 0)) for s in DEVICE_SECTIONS})
            device = {"id": device_id, "name": profile.get("name", "")}
        else:
            settings.update(self._fresh_device_sections(v2))
            revs.update({s: 0 for s in DEVICE_SECTIONS})
            device = {"id": None, "name": ""}
        return {"settings": settings, "revs": revs, "device": device}

    def find_device(self, token: object) -> Optional[str]:
        """The public id of the profile this token belongs to — None for an
        unknown or malformed token. Never creates one."""
        if not valid_token(token):
            return None
        return self._profile_by_token(_obj(self._read_entry()["_v2"], "the device part"), token)

    def list_devices(self) -> List[JsonObject]:
        """Every profile of this INI as the device list shows it — never the
        token's hash. A simulation section that is not an object reads as
        OFF: a device saves its own sections without arm and the save takes
        any JSON value, so `null` there is a state a client can make (it
        failed the whole list before 2a). Every profile is a SAVED device —
        one from the time of the automatic profiles too (M8): no "never
        changed" any more."""
        v2 = _obj(self._read_entry()["_v2"], "the device part")
        out: List[JsonObject] = []
        for pid, raw in self._devices(v2).items():
            p = _obj(raw, f"device profile {pid}")
            sim = _obj(p.get("sections", {}), f"device {pid}'s sections").get("simulation")
            revs = _obj(p.get("revs", {}), f"device {pid}'s revisions")
            out.append({"id": pid, "name": p.get("name", ""), "created": p.get("created"),
                        "last_seen": p.get("last_seen"), "last_address": p.get("last_address"),
                        "simulation": isinstance(sim, dict) and bool(sim.get("enabled")),
                        "simulation_rev": to_int(revs.get("simulation", 0))})
        return out

    # ---- writes -------------------------------------------------------

    def bind(self, token: str, address: Optional[str],
             claim: Optional[Callable[[str], None]] = None,
             claim_unsaved: Optional[Callable[[str], None]] = None) -> Optional[str]:
        """The profile of a connecting device: its public id — or None when
        the store does not know the token (M8): then NOTHING is made or
        written; `claim_unsaved(the token's hash)` runs under this lock right
        after the lookup — the connection is UNSAVED from then on, and a
        device save (its own or a sibling tab's, under the same lock) finds
        it. A known token records the connect (last seen, last address) and
        `claim(pid)` runs under this lock right after the write — the
        connection holds the profile from then on, and a delete (whose
        admission asks who holds it, under the same lock) sees it (Codex
        R338 SS-I04: the binding used to land after the lock, and a delete in
        the gap left a bound connection without a profile). Raises ValueError
        for a malformed token, the write's error when the file cannot be
        written (the client then stays unbound)."""
        if not valid_token(token):
            raise ValueError("malformed device token")
        with self._lock:
            all_data = copy.deepcopy(self._load_all())
            v2 = self._v2(self._entry(all_data))
            devices = self._devices(v2)
            pid = self._profile_by_token(v2, token)
            if pid is None:
                if claim_unsaved is not None:
                    claim_unsaved(token_hash(token))
                return None
            p = _obj(devices[pid], f"device profile {pid}")
            p["last_seen"] = _now()
            p["last_address"] = address if isinstance(address, str) else None
            self._save_all(all_data)
            if claim is not None:
                claim(pid)
            self.devices_version += 1
            return pid

    def save_device(self, token_sha256: str, name: object, address: Optional[str],
                    admit: Optional[Callable[[], None]] = None,
                    claim: Optional[Callable[[str], None]] = None) -> str:
        """The explicit "Save device" of an UNSAVED device (M8, plan Codex
        R622–R626): ONE step under this lock. `admit()` decides first and
        raises to refuse (the gateway: the sender still connected and still
        unsaved) — nothing is written then. A token that has a profile
        already raises DeviceExists, nothing written. Else a NEW profile:
        the name (1–40 characters, trimmed), the template's sections (every
        device section present, simulation off — `_fresh_device_sections`),
        last seen now, last address `address` (the sender's hello, never a
        payload's). `claim(pid)` runs under this lock only after the write
        succeeded — the bindings are published then (a failed write binds
        nothing). Returns the public id."""
        name = device_name(name, required=True)
        if not (len(token_sha256) == 64 and all(c in "0123456789abcdef" for c in token_sha256)):
            raise ValueError("malformed device token hash")
        with self._lock:
            if admit is not None:
                admit()
            all_data = copy.deepcopy(self._load_all())
            entry = self._entry(all_data)
            v2 = self._v2(entry)
            devices = self._devices(v2)
            if self._profile_by_hash(v2, token_sha256) is not None:
                raise DeviceExists(token_sha256)
            pid = secrets.token_hex(8)
            while pid in devices:
                pid = secrets.token_hex(8)
            now = _now()
            devices[pid] = {
                "token_sha256": token_sha256, "name": name, "created": now,
                "last_seen": now, "last_address": address if isinstance(address, str) else None,
                "sections": self._fresh_device_sections(v2), "revs": {},
            }
            self._save_all(all_data)
            if claim is not None:
                claim(pid)
            # the connections' views changed (their device): the settings
            # reconcile is the backstop of the gateway's own settings_init
            self.version += 1
            self.devices_version += 1
            return pid

    def _stale(self, key: Tuple[str, str], current: int, base_rev: int,
               writer: Optional[str]) -> bool:
        if current == base_rev:
            return False
        if base_rev > current or key[1] in STRICT_SECTIONS:
            return True
        writes = self._writes.get(key)
        if not writes or writes[0][0] > base_rev + 1:
            return True          # the writes since base are not all known here
        return any(rev > base_rev and (writer is None or w != writer) for rev, w in writes)

    def _book(self, key: Tuple[str, str], rev: int, writer: Optional[str]) -> None:
        q = self._writes.setdefault(key, deque(maxlen=_WRITES_KEPT))
        q.append((rev, writer))

    def save_section(self, section: str, data: JsonValue, *, device: Optional[str] = None,
                     base_rev: object = None, writer: Optional[str] = None,
                     admit: Optional[Callable[[], None]] = None,
                     admit_state: Optional[Callable[[JsonObject, JsonObject], None]] = None) -> int:
        """Persist one section; returns its new revision. `device` None = a
        MACHINE section, else that profile's DEVICE section. `base_rev`: the
        revision the change was made on — a section changed since by another
        writer raises Stale with its current state (`writer`: the saving
        connection's key; a FREE section's save after its own earlier one
        passes, a STRICT section's never — STRICT_SECTIONS). Prepared
        on a copy: the cache changes only once the write succeeded. `admit`:
        the write's admission, called under the lock right before the write —
        it raises to refuse, and a refusal writes and bumps nothing (button
        gates BG-24, Codex R211: a check before the lock is stale by the time
        a preceding writer lets go). `admit_state(before, after)`: a machine
        save's check of the machine's sections as they are and as they would
        be (package 3: the switches' transitions and the one cross-section
        rule), called right after `admit`, raising to refuse. A probe section
        from before P5 holds the offset the migration reads: until this INI
        has its calibration record, a save carries the STORED one over —
        never the client's (MT-I39)."""
        if section in GATEWAY_SECTIONS:
            raise PermissionError(GATEWAY_SECTION_REFUSAL)
        if device is None and section not in MACHINE_SECTIONS:
            raise ValueError(f"{section} is a device section")
        if device is not None and section not in DEVICE_SECTIONS:
            raise ValueError(f"{section} is a machine section")
        if not isinstance(base_rev, int) or isinstance(base_rev, bool) or base_rev < 0:
            raise ValueError("save without its base revision — reload the page")
        if not isinstance(data, dict):
            # every section the WebUI saves is an object; a null or a list
            # stored here failed its readers (the device list, the status loop)
            raise ValueError(f"{section}: settings are an object — reload the page")
        if section == "features":
            validate_features(data)
        if section == "probe" and LEGACY_OFFSET in data:
            # an older page's form still carries the offset: it has its own
            # record now — saved without it, and no second migration (P5)
            data = _without_offset(data)
            if self._on_dropped is not None:
                self._on_dropped(section, LEGACY_OFFSET)
        with self._lock:
            all_data = copy.deepcopy(self._load_all())
            entry = self._entry(all_data)
            v2 = self._v2(entry)
            profile: Optional[JsonObject] = None
            if device is None:
                revs, scope = _obj(v2.get("revs"), "the machine revisions"), "machine"
            else:
                profile = self._profile(v2, device)
                if profile is None:
                    raise UnknownDevice(device)
                revs, scope = _obj(profile.setdefault("revs", {}), f"device {device}'s revisions"), device
            key = (scope, section)
            current = to_int(revs.get(section, 0))
            if self._stale(key, current, base_rev, writer):
                now = (entry.get(section) if profile is None
                       else _obj(profile.get("sections"), f"device {device}'s sections").get(section))
                if section == "probe" and isinstance(now, dict):
                    now = _without_offset(now)      # as the view shows it
                raise Stale(section, copy.deepcopy(now), current)
            listed = False          # does the device LIST show the change?
            before: Optional[JsonObject] = None
            if profile is None:
                before = {s: copy.deepcopy(entry[s]) for s in MACHINE_SECTIONS if s in entry}
                stored = entry.get(section)
                if (section == "probe" and not isinstance(entry.get(CALIBRATION_SECTION), dict)
                        and isinstance(stored, dict) and LEGACY_OFFSET in stored):
                    data = {**data, LEGACY_OFFSET: stored[LEGACY_OFFSET]}   # the migration's only source
                entry[section] = data
            else:
                _obj(profile.get("sections"), f"device {device}'s sections")[section] = data
                listed = section == "simulation"   # the list's Simulation column
            revs[section] = current + 1
            try:
                self.switching = section == "features"      # before the admission's questions
                if admit is not None:
                    admit()
                if admit_state is not None and before is not None:   # a machine save (device None)
                    admit_state(before, {s: entry[s] for s in MACHINE_SECTIONS if s in entry})
                self._save_all(all_data)
            finally:
                self.switching = False
            self._book(key, current + 1, writer)
            self.version += 1
            if listed:
                self.devices_version += 1
            return current + 1

    # ---- the active probe calibration (P5-1 c) ------------------------

    def calibration(self, ini: Optional[str] = None) -> Optional[JsonObject]:
        """The stored record of `ini`, else of the current INI (a copy), None
        before its migration."""
        found = self._current(self._stored(), ini).get(CALIBRATION_SECTION)
        return copy.deepcopy(found) if isinstance(found, dict) else None

    def migrate_calibration(self, unit: Optional[str], admit: Callable[[], None],
                            *, ini: str) -> Tuple[JsonObject, bool]:
        """(the record, made now). ONCE per INI, in one write under the lock —
        of exactly `ini`, the INI the job read its unit from (never resolved
        again here, MT-I38), admitted right before the write (`admit` raises:
        nothing is stored, and the try is open again):
        the value the probe form held (`probe.calOffset`) with its DECLARED
        legacy unit — the machine unit its form showed it in (`unit`; None:
        not readable, the unit stays unknown and the value goes nowhere until
        Calibrate or Reset), named as such, no measurement. No finite old
        value: {value: null, state: "none"}. The probe section loses the key.
        A record that exists is never migrated again."""
        key = _job_ini(ini)
        with self._lock:
            found = self._current(self._load_all(), key).get(CALIBRATION_SECTION)
            if isinstance(found, dict):
                return copy.deepcopy(found), False
            all_data = copy.deepcopy(self._load_all())
            entry = self._entry(all_data, key)
            revs = _obj(self._v2(entry).get("revs"), "the machine revisions")
            probe = entry.get("probe")
            old = probe.get(LEGACY_OFFSET) if isinstance(probe, dict) else None
            at = _now()
            migrated: JsonObject = {"from_rev": to_int(revs.get("probe", 0)), "at": at}
            rec: JsonObject
            if isinstance(old, (int, float)) and not isinstance(old, bool) and math.isfinite(old):
                rec = {"value": round(float(old), 6), "unit": unit, "state": "active",
                       "unit_basis": "declared_legacy" if unit else "unknown", "at": at, "migrated": migrated}
            else:
                rec = {"value": None, "unit": None, "state": "none", "at": at, "migrated": migrated}
            rec["rev"] = to_int(revs.get(CALIBRATION_SECTION, 0)) + 1
            entry[CALIBRATION_SECTION] = rec
            bumped = [CALIBRATION_SECTION]
            if isinstance(probe, dict) and LEGACY_OFFSET in probe:
                entry["probe"] = _without_offset(probe)
                bumped.append("probe")
            self._bump_all(revs, bumped)
            admit()
            self._save_all(all_data)
            self._book_all(revs, "machine", bumped)
            self.version += 1
            return copy.deepcopy(rec), True

    def write_calibration(self, record: JsonObject,
                          admit: Callable[[Optional[JsonObject], Dict[str, bool]], None],
                          *, ini: str) -> JsonObject:
        """The gateway's own write (Apply, Reset) into exactly `ini`, the INI
        its job was decided for (never resolved again here, MT-I38):
        `admit(the record as it is, the switches)` decides inside the lock,
        right before the write, and raises to refuse — a refusal writes and
        bumps nothing. It must not call back into this store (one lock).
        Returns the stored record."""
        key = _job_ini(ini)
        with self._lock:
            all_data = copy.deepcopy(self._load_all())
            entry = self._entry(all_data, key)
            revs = _obj(self._v2(entry).get("revs"), "the machine revisions")
            found = entry.get(CALIBRATION_SECTION)
            admit(copy.deepcopy(found) if isinstance(found, dict) else None, features_of(entry.get("features")))
            rec: JsonObject = {**record, "rev": to_int(revs.get(CALIBRATION_SECTION, 0)) + 1, "at": _now()}
            entry[CALIBRATION_SECTION] = rec
            self._bump_all(revs, [CALIBRATION_SECTION])
            self._save_all(all_data)
            self._book_all(revs, "machine", [CALIBRATION_SECTION])
            self.version += 1
            return copy.deepcopy(rec)

    @staticmethod
    def _bump_all(revs: JsonObject, sections: Iterable[str]) -> None:
        """Every section's next revision — on the copy, BEFORE the write (the
        file holds them); booked as an anonymous write after it."""
        for s in sections:
            revs[s] = to_int(revs.get(s, 0)) + 1

    def _book_all(self, revs: JsonObject, scope: str, sections: Iterable[str]) -> None:
        for s in sections:
            self._book((scope, s), to_int(revs[s]), None)

    def reset_device(self, device: str, admit: Optional[Callable[[], None]] = None) -> None:
        """A device's sections back to the template (every device section
        present, simulation off — M8); its name stays."""
        with self._lock:
            all_data = copy.deepcopy(self._load_all())
            v2 = self._v2(self._entry(all_data))
            profile = self._profile(v2, device)
            if profile is None:
                raise UnknownDevice(device)
            profile["sections"] = self._fresh_device_sections(v2)
            revs = _obj(profile.setdefault("revs", {}), f"device {device}'s revisions")
            self._bump_all(revs, DEVICE_SECTIONS)
            if admit is not None:
                admit()
            self._save_all(all_data)
            self._book_all(revs, device, DEVICE_SECTIONS)
            self.version += 1
            self.devices_version += 1

    def rename_device(self, device: str, name: object, admit: Optional[Callable[[], None]] = None) -> None:
        name = device_name(name, required=False)
        with self._lock:
            all_data = copy.deepcopy(self._load_all())
            v2 = self._v2(self._entry(all_data))
            profile = self._profile(v2, device)
            if profile is None:
                raise UnknownDevice(device)
            profile["name"] = name
            if admit is not None:
                admit()
            self._save_all(all_data)
            self.version += 1
            self.devices_version += 1

    def delete_device(self, device: str, admit: Optional[Callable[[], None]] = None) -> None:
        """The ONE way a profile leaves (R337: never on its own). `admit`
        refuses a profile that is connected — decided under this lock, so a
        save racing the delete lands before it or is refused after it."""
        with self._lock:
            all_data = copy.deepcopy(self._load_all())
            v2 = self._v2(self._entry(all_data))
            devices = self._devices(v2)
            if device not in devices:
                raise UnknownDevice(device)
            del devices[device]
            if admit is not None:
                admit()
            self._save_all(all_data)
            for key in [k for k in self._writes if k[0] == device]:
                del self._writes[key]
            self.version += 1
            self.devices_version += 1
