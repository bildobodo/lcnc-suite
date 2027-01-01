"""Bounded measurements in an already aligned plane, with a separate commit."""
import asyncio
from dataclasses import asdict, replace
import os
import threading
from typing import Optional, cast
import uuid

import linuxcnc
from cal_runs import reserve_run
from command_policy import MachineLimits, validate_payload
from plane_setup import Plane, Vec3, definition_command
from plane_points import PointBasis, finite_vector
from plane_results import LocalResults, hole_from_centers, local_message
from plane_motion import commanded_joints, commanded_xyz, PARAMETER_FILE_TOL
import coord_basis
import gw_coords
import gw_link
import gw_state
import gw_facts
import gw_lane
import gw_settings
import gw_cal
import gw_plane
import gw_points

_LOCAL_ROUTINE = 'plane_local_stroke'
_LOCAL_BASIS = 'Measurement basis changed — start new results'
_LOCAL_CODES = {1: 'Probe already triggered — check clearance', 2: 'No contact — check search distance',
                3: 'Probe still triggered — check clearance', 4: 'Stroke direction changed — check position'}
_RESTORE_UNREAD = 'Restore not checked — wait for current status'
# The command may obtain its fresh parameter save before it has that save.
# The status may also offer that preparation when the stored G54 row is
# unconfirmed. It never admits the first plane-changing line: plane_began
# requires the command's completed fresh read.
_RESTORE_READING = object()


class _LocalKnownRefusal(ValueError):
    """An ended and proven stroke; restoring modals still needs admission."""


class _LocalBook:
    def __init__(self):
        self.results: Optional[LocalResults] = None
        self.running: Optional['_LocalRun'] = None
        self.committing = False
        self.recovery: Optional[dict] = None
        self.last_reserved = 0
        self.wire: Optional[dict] = None
        #: Booking a status picture, replacing the results and beginning our
        #: own plane change exclude one another; never held across a read or
        #: a write.
        self.lock = threading.Lock()

    def select(self, value: Optional[LocalResults]) -> None:
        with self.lock:
            if value is not self.results:
                self.recovery = None
            self.results = value
        self.refresh()

    def observed(self, results: LocalResults, basis: Optional[PointBasis], fixture: Optional[tuple[float, ...]]) -> bool:
        """Book one status picture; False when it has lapsed (R913)."""
        with self.lock:
            if self.committing or self.results is not results:
                return False
            results.observe(basis, fixture)
        self.refresh()
        return True

    def begin_change(self, results: LocalResults, revision: int, recovery: Optional[dict]) -> Optional[str]:
        """Our own plane line begins: ask for the accepted set, end the
        watch and publish the way back in ONE step. A loss booked first
        refuses with the set's reason, and publishes nothing (R913)."""
        with self.lock:
            if self.results is not results or results.revision != revision:
                return results.invalid_reason or _LOCAL_BASIS
            self.committing = True
            if recovery is not None:
                self.recovery = recovery
        self.refresh()
        return None

    def run(self, owner: Optional['_LocalRun']) -> None:
        self.running = owner
        self.refresh()

    def refresh(self, recovery_reason: Optional[str] = _RESTORE_UNREAD) -> None:
        wire = None if self.results is None else self.results.wire()
        if wire is not None:
            wire['measuring'] = None if self.running is None else {
                'run_id': self.running.run_id, 'step': self.running.step, 'phase': self.running.phase}
            saved = self.recovery
            wire['recovery'] = None if saved is None else {
                'restore_id': saved['restore_id'], 'possible': recovery_reason is None, 'reason': recovery_reason}
            wire['old_definition'] = None if saved is None else saved['old_definition']
        self.wire = wire

    def reserved(self, number: int) -> None:
        self.last_reserved = number

    def end_change(self) -> None:
        self.committing = False
        self.refresh()

    def restored(self) -> None:
        self.recovery = None


_local_book = _LocalBook()


def _restore_refusal(saved: Optional[dict], ident: str, results: Optional[LocalResults],
                     now: PointBasis, joints: tuple[float, ...], datum) -> Optional[str]:
    """ONE recovery-basis judgment for the display and command admission.

    No reads, polls, waits or effects. The page gets the judgment, not epochs.
    The command separately keeps its existing policy, expected-plane and
    fresh-save checks, and rechecks at each write. possible grants nothing.
    """
    if saved is None or saved['restore_id'] != ident or saved['results'] is not results:
        return 'Restore definition missing — review the saved result'
    before = saved['basis']
    normalized = replace(now, measurement=replace(now.measurement,
        plane=before.measurement.plane, frame=before.measurement.frame), plane_signature=before.plane_signature)
    if normalized != before:
        return _LOCAL_BASIS
    if max(abs(a-b) for a, b in zip(joints, saved['joints'])) > 2e-6:
        return 'Position changed — review before restoring the plane'
    if datum is not _RESTORE_READING:
        if datum is None:
            return gw_plane._PLANE_G54
        if max(abs(a-b) for a, b in zip(finite_vector(datum, 10), before.measurement.datum)) > PARAMETER_FILE_TOL:
            return gw_plane._PLANE_G54
    return None


def _restore_g54_now(owner: gw_link.Link):
    """G54 of this poll, a confirmed stored row, or a pending command read.

    A known difference still refuses. Only an unconfirmed stored row outside
    G54 defers this one comparison to the command's mandatory fresh read.
    """
    if getattr(owner.stat, 'g5x_index', None) == 1:
        return _local_fixture(owner)
    snap = gw_coords._coord_ledger.snapshot()
    if coord_basis.classify(snap, frozenset((coord_basis.row(1),)), owner.seq) != coord_basis.CONFIRMED:
        return _RESTORE_READING
    return None if snap.values is None else snap.values.rows.get(1)


def _local_recovery_step(owner: Optional[gw_link.Link], *, tool_geometry: Optional[tuple]) -> None:
    """Publish for every page, including one which never received the error.

    Only cached calibration and this poll's tool row: never settings, INI,
    tool-table, file or reader RPC reads. Only a pending stored G54 comparison
    may be completed by the command; all other unread basis terms stay closed.
    """
    saved, results = _local_book.recovery, _local_book.results
    if saved is None or results is None:
        return
    revision = results.revision
    reason: Optional[str] = _RESTORE_UNREAD
    try:
        if owner is not None and not _local_book.committing and tool_geometry is not None:
            key, record = gw_cal._cal_record_read
            if key == (gw_settings._settings_store.version, gw_facts._ini_of(owner)):
                now = gw_points._points_basis(owner, gw_state._reader_fresh_snapshot(), record,
                    local_plane=True, datum=saved['basis'].measurement.datum, commit_frame=True,
                    tool_geometry=tool_geometry)
                reason = _restore_refusal(saved, saved['restore_id'], results, now,
                                          commanded_joints(owner.stat), _restore_g54_now(owner))
    except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
        reason = str(exc)
    with _local_book.lock:
        if _local_book.recovery is saved and _local_book.results is results and results.revision == revision:
            _local_book.refresh(_RESTORE_UNREAD if _local_book.committing else reason)


def _local_fixture(owner: gw_link.Link) -> tuple[float, ...]:
    return (*finite_vector(tuple(getattr(owner.stat, 'g5x_offset', ()) or ()), 9),
            *finite_vector((getattr(owner.stat, 'rotation_xy', None),), 1))


def _local_context(owner: gw_link.Link) -> dict:
    return {'feature': gw_settings._feature_refusal('probing'), 'calibration': gw_points._points_context(owner)}


def _local_check_g54(values: tuple[float, ...], expected: tuple[float, ...], results: Optional[LocalResults]) -> None:
    """An observed file-basis loss is sticky, including under active G59.

    Both rows are interpreter saves (six decimals), not caller expectations.
    Restoring an old value cannot reopen measurements made across that loss.
    """
    if values != expected:
        if results is not None:
            results.observe(None, None)
            _local_book.refresh()
        raise ValueError(_LOCAL_BASIS)


def _local_current(owner: gw_link.Link, datum: tuple[float, ...], context: dict, *, commit=False,
                   tool_geometry: Optional[tuple] = None) -> PointBasis:
    if context['feature']:
        raise ValueError(context['feature'])
    return gw_points._points_basis(owner, gw_state._reader_fresh_snapshot(), context['calibration'],
                                    local_plane=True, datum=datum, commit_frame=commit, tool_geometry=tool_geometry)


def _local_step(owner: Optional[gw_link.Link], *, tool_geometry: Optional[tuple] = None) -> bool:
    _local_recovery_step(owner, tool_geometry=tool_geometry)
    results = _local_book.results
    if results is None or results.applied or _local_book.committing:
        return False
    if results.invalid_reason:
        running = _local_book.running
        if running is not None and not running.stop_requested:
            running.request_stop()
            return True
        return False
    try:
        if owner is None or results.basis.measurement.datum is None:
            raise ValueError(_LOCAL_BASIS)
        # A deliberate full Read can reveal a changed stored G54 while
        # G59 remains active. Compare only a positively known row; an open
        # ledger suspends proof and must not discard unchanged contacts.
        datum = _restore_g54_now(owner)
        if datum is not None and datum is not _RESTORE_READING and max(abs(a-b) for a, b in zip(
                finite_vector(datum, 10), results.basis.measurement.datum)) > PARAMETER_FILE_TOL:
            raise ValueError(_LOCAL_BASIS)
        now = _local_current(owner, results.basis.measurement.datum, _local_context(owner), tool_geometry=tool_geometry)
        fixture = _local_fixture(owner)
    except (ValueError, TypeError, KeyError, gw_link.NotConnected):
        now, fixture = None, None
    if not _local_book.observed(results, now, fixture):
        return False  # our own plane line began, or another set was taken, while this picture was read
    running = _local_book.running
    if running is not None and results.invalid_reason and not running.stop_requested:
        running.request_stop()
        return True
    return False


def _local_consume(owner: Optional[gw_link.Link], messages: list) -> list:
    remaining = []
    try:
        for kind, text in messages:
            word = local_message(text)
            if word is None:
                remaining.append((kind, text))
                continue
            running = _local_book.running
            if running is not None and owner is running.owner and word['run'] == running.run_id:
                running.accept_word(word)
    except (ValueError, TypeError, KeyError) as exc:
        if _local_book.running is not None:
            _local_book.running.reject_word()
        gw_cal._err_consumer_failed('local probe', 'plane.local_consumer_failed', exc)
        return messages
    return remaining


class _LocalRun(gw_plane._PlaneRun):
    def __init__(self, armed: bool, *, expected_plane: dict, kind: str, search_mm: float, lift_mm: float,
                 fast_mm_min: float, slow_mm_min: float, return_mm_min: float, result_id: Optional[str] = None,
                 expected_revision: Optional[int] = None, replace_point: bool = False,
                 corner: Optional[str] = None, edge: Optional[str] = None, slot: Optional[int] = None,
                 hole: Optional[int] = None, drawing_xy: Optional[list] = None,
                 diameter_min: Optional[float] = None, diameter_max: Optional[float] = None,
                 exit_z_mm: Optional[float] = None):
        super().__init__('twp_plane_measure', armed, asked_plane=expected_plane, fixed_joints=(3, 4, 5))
        self.kind, self.search, self.lift = kind, search_mm, lift_mm
        self.fast, self.slow, self.return_feed = fast_mm_min, slow_mm_min, return_mm_min
        self.result_id, self.revision, self.replace_point = result_id, expected_revision, replace_point
        self.corner, self.edge, self.slot = corner, edge, slot
        self.hole, self.drawing = hole, drawing_xy
        self.diameter_min, self.diameter_max, self.exit_z = diameter_min, diameter_max, exit_z_mm
        self.measured_basis: Optional[PointBasis] = None
        self.fixture: Optional[tuple[float, ...]] = None
        self.probe_tool: Optional[int] = None
        self.stop_requested, self.stroke_unconfirmed, self.allow_triggered = False, False, False
        self.run_id, self.step, self.action, self.axis = 0, 0, 0, 0
        self.phase = 'preparing'
        self.word: Optional[dict] = None
        self.word_error: Optional[str] = None
        self.retracted = False
        self.modal_feed: Optional[tuple[int, float]] = None

    def request_stop(self) -> None:
        self.stop_requested = True

    def reject_word(self) -> None:
        self.word_error = 'Local probe result malformed — repeat measurement'

    def accept_word(self, word: dict) -> None:
        if (word['step'], word['action'], word['axis']) != (self.step, self.action, self.axis) or self.word is not None:
            self.word_error = 'Local probe result out of order — repeat measurement'
        else:
            self.word = word

    def admit_plane(self) -> Optional[str]:
        context = _local_context(self.owner)
        why = super().admit_plane()
        if why:
            return why
        try:
            hal, st = gw_state._reader_fresh_snapshot(), self.owner.stat
            if self.stop_requested:
                return _LOCAL_BASIS
            # rotary_offsets_clean in the generic policy is the CAPTURE
            # rule: G54 only, deliberately closed in G59. Judge this active
            # G59 row directly, not by reinterpreting that older flag.
            fixture = _local_fixture(self.owner)
            g92 = finite_vector(tuple(getattr(st, 'g92_offset', ()) or ()), 9)
            if any(abs(fixture[i]) > 1e-9 for i in (3, 4, 5, 9)) or any(abs(v) > 1e-9 for v in g92):
                return 'Offset active — clear rotary offsets and G92'
            if self.g54 is not None:
                now = _local_current(self.owner, self.g54, context)
                if self.measured_basis is not None and now != self.measured_basis:
                    return _LOCAL_BASIS
                if self.probe_tool is not None and now.measurement.tool != self.probe_tool:
                    return 'Wrong tool — load the configured probe'
            if self.fixture is not None and _local_fixture(self.owner) != self.fixture:
                return _LOCAL_BASIS
            spindle = tuple(getattr(st, 'spindle', ()) or ())
            if not spindle or spindle[0].get('enabled') != 0 or spindle[0].get('speed') != 0:
                return 'Spindle not stopped — stop it before probing'
            if hal is None or hal.get('probe_input') not in (True, False, 0, 1):
                return 'Probe input unread — check probe setup'
            if not self.allow_triggered and bool(hal['probe_input']):
                return 'Probe already triggered — check clearance'
            if context['feature']:
                return context['feature']
            if self.measured_basis is not None and _local_book.results is not None and _local_book.results.invalid_reason:
                return _local_book.results.invalid_reason
        except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
            return str(exc)
        return None

    def position(self) -> Vec3:
        st = self.owner.stat
        command = commanded_xyz(st)
        fixture = _local_fixture(self.owner)
        tool = finite_vector(tuple(getattr(st, 'tool_offset', ()) or ()), 9)
        return cast(Vec3, tuple(command[i]-fixture[i]-tool[i] for i in range(3)))

    async def stroke(self, action: int, axis: int, target: float, feed: float, direction: int, phase: str) -> dict:
        self.step += 1
        self.action, self.axis, self.phase, self.word, self.word_error = action, axis, phase, None, None
        self.allow_triggered = action == 2
        began_at = self.position()
        before = began_at[axis-1]
        if action == 2 and (target-before)*direction > 2e-6 or action == 4 and (axis != 3 or target < before):
            raise ValueError('Retreat direction changed — check position')
        assert self.g54 is not None
        assert self.probe_tool is not None
        args = (self.run_id, self.step, action, axis, target, feed, self.probe_tool, direction,
                *self.g54, PARAMETER_FILE_TOL, *began_at)
        # Six decimals cost at most 0.5e-6 mm in the live start/target,
        # inside the exact 2e-6 start guard and 2e-5 end check. G54 already
        # comes from a six-decimal save; its half-quantum tolerance needs
        # nine. RS274 ignores spaces, including before CALL and arguments.
        line = 'O<plane_local_stroke>CALL'+''.join(
            '['+(format(v, '.9f' if i == 18 else '.6f').rstrip('0').rstrip('.').lstrip('0') or '0')+']'
            for i, v in enumerate(args))
        _local_book.refresh()
        errors = gw_state._err_notes.total
        self.flight = gw_plane._PlaneProbeFlight(self)
        await self.mdi(line, phase, probe_effect=frozenset(), began=self.flight.began,
                       written=self.flight.written, completed=self.flight.completed,
                       wait_timeout=max(120., abs(target-before)/feed*120.+30.))
        await self.settle_feedback(cartesian=True)
        self.stroke_unconfirmed = False
        why = await gw_cal._cal_drain_proof(self.owner)
        self.owned()
        if why or gw_state._err_notes.total != errors or self.word_error:
            raise ValueError(self.word_error or 'Probe result not confirmed — check messages')
        word = self.word
        ended_at = self.position()
        if (word is None or abs(word['start']-before) > 2e-5 or abs(word['end']-ended_at[axis-1]) > 2e-5
                or any(abs(ended_at[i]-began_at[i]) > 2e-5 for i in range(3) if i != axis-1)):
            raise ValueError('Local probe result missing or stale — repeat it')
        if word['code'] == 0 and not word['ok']:
            raise ValueError('Probe result inconsistent — check and repeat')
        self.hold_stroke_start()
        return word

    async def contact(self, axis: int, direction: int, name: str) -> Vec3:
        start = self.position()[axis-1]
        limit = start+direction*self.search
        fast = await self.stroke(1, axis, limit, self.fast, direction, name+'_fast')
        reason = _LOCAL_CODES.get(fast['code'])
        slow = None
        if reason is None:
            lifted = fast['point'][axis-1]-direction*self.lift
            lifted = max(start, lifted) if direction > 0 else min(start, lifted)
            word = await self.stroke(2, axis, lifted, self.return_feed, direction, name+'_lift')
            reason = _LOCAL_CODES.get(word['code'])
            if reason is None:
                target = fast['point'][axis-1]+direction*self.lift
                target = min(limit, target) if direction > 0 else max(limit, target)
                slow = await self.stroke(1, axis, target, self.slow, direction, name+'_slow')
                reason = _LOCAL_CODES.get(slow['code'])
        # Only an ended, understood stroke reaches this known retreat.
        returned = await self.stroke(2, axis, start, self.return_feed, direction, name+'_return')
        reason = reason or _LOCAL_CODES.get(returned['code'])
        if reason:
            raise _LocalKnownRefusal(reason)
        if abs(self.position()[axis-1]-start) > 2e-5:
            raise ValueError('Return position unconfirmed — check position')
        assert slow is not None and self.measured_basis is not None
        radius = self.measured_basis.measurement.ball_radius
        assert radius is not None
        # #506x names the axial lower reference; local +Z is the aligned
        # room tool axis, so this is the ball centre, including on a wall.
        point = slow['point']
        return (point[0], point[1], point[2]+radius)

    async def finish_modals(self) -> None:
        assert self.original_modal is not None and self.modal_feed is not None
        units, distance = self.original_modal
        feed_mode, feed_before = self.modal_feed
        await self.mdi(f'G{20 if units == 1 else 21} G{distance} G{feed_mode} F{feed_before:.9f}',
                       'local_modal_restored', modal=(units, distance))
        self.g54_unchanged = await self.read_g54() == self.g54
        if not self.g54_unchanged:
            if _local_book.results is not None:
                _local_book.results.observe(None, None)
            raise ValueError(_LOCAL_BASIS)
        why = self.admit_plane()
        if why:
            raise ValueError(why)

    async def measure(self, routine_facts, stop_point) -> dict:
        reason, value, key, claimed = None, None, '', False
        try:
            gw_plane._plane_measurement_claim.take(self)
            if self.kind == 'corner_contact':
                if self.corner is None or self.edge is None or self.slot is None:
                    raise ValueError('Corner, edge and slot required — choose a contact')
                key = f'corner_{self.edge}_{self.slot}'
            elif self.kind == 'hole':
                if (self.hole is None or self.drawing is None or self.exit_z is None or self.diameter_min is None
                        or self.diameter_max is None or self.diameter_min > self.diameter_max):
                    raise ValueError('Hole fields incomplete — check dimensions')
                key = f'hole_{self.hole}'
            else:
                key = 'z'
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            facts = await gw_state._beside(gw_plane._plane_facts)
            if facts['unit'] != 'mm' or facts['declaration']['module'] != 'xyzacb_trsrn':
                raise ValueError('Local probing needs the supported metric head')
            effects, _ = await gw_state._beside(routine_facts, _LOCAL_ROUTINE)
            if effects != frozenset():
                raise ValueError('Local routine not verified — check installation')
            self.basis = self.stat_basis()
            self.hold_stroke_start()
            self.original_modal = (self.basis['units'], self.basis['distance'])
            settings = tuple(getattr(self.owner.stat, 'settings', ()) or ())
            feed_before = finite_vector((settings[1] if len(settings) > 1 else None,), 1)[0]
            feed_mode = next((g//10 for g in (930, 940, 950) if g in tuple(self.owner.stat.gcodes)), None)
            if feed_mode is None or feed_before <= 0:
                raise ValueError('Feed mode unknown — set a valid feed first')
            self.modal_feed = (feed_mode, feed_before)
            self.expected = await self.snapshot(await self.idle_plane())
            if not self.expected['active'] or not gw_plane._plane_equal(self.asked_plane or {}, self.expected):
                raise ValueError('Plane changed — review it and try again')
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=self.admit_plane)
            params = await self.read_parameters([3014, *range(5221, 5231)])
            self.g54 = finite_vector(tuple(params[str(k)] for k in range(5221, 5231)), 10)
            previous = _local_book.results
            if previous is not None and previous.basis.measurement.datum is not None:
                _local_check_g54(self.g54, previous.basis.measurement.datum, previous)
            if params['3014'] < 1 or int(params['3014']) != params['3014']:
                raise ValueError('Probe tool not configured — check probe settings')
            self.probe_tool = int(params['3014'])
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            self.measured_basis = _local_current(self.owner, self.g54, _local_context(self.owner))
            self.fixture = _local_fixture(self.owner)
            results = _local_book.results
            if results is None:
                if self.result_id is not None or self.revision is not None:
                    raise ValueError('Plane results missing — start the first measurement')
                results = LocalResults(uuid.uuid4().hex, self.measured_basis, self.fixture)
                _local_book.select(results)
            else:
                results.observe(self.measured_basis, self.fixture)
                results.expect(self.result_id or '', self.revision if self.revision is not None else -1)
            results.begin(key, self.replace_point)
            claimed = True
            why = await gw_cal._cal_drain_proof(self.owner)
            if why:
                raise ValueError('Controller messages unsettled — check and retry')
            ini = gw_facts._ini_of(self.owner)
            path = await gw_state._beside(lambda: os.path.join(os.path.dirname(os.path.realpath(ini)), '.plane-local-runs.json'))
            self.run_id, _ = await gw_state._beside(reserve_run, path, os.path.basename(ini), _local_book.last_reserved)
            _local_book.reserved(self.run_id)
            _local_book.run(self)
            await self.mdi('G21 G90 G94', 'local_modal', modal=(2, 90))
            if self.kind == 'hole' and (self.exit_z is None or self.exit_z <= self.position()[2]):
                raise ValueError('Exit Z must be above the start — check clearance')
            if self.kind == 'z':
                center = await self.contact(3, -1, 'z')
                assert self.measured_basis.measurement.ball_radius is not None
                value = {'z_mm': center[2]-self.measured_basis.measurement.ball_radius}
            elif self.kind == 'corner_contact':
                assert self.corner is not None
                axis = 2 if self.edge == 'x' else 1
                direction = (1 if self.corner.startswith('front') else -1) if axis == 2 else (-1 if self.corner.endswith('right') else 1)
                center = await self.contact(axis, direction, key)
                value = {'center': center, 'corner': self.corner, 'edge': self.edge, 'slot': self.slot}
            else:
                points = [await self.contact(axis, direction, name) for axis, direction, name in
                          ((1, -1, 'hole_x_minus'), (1, 1, 'hole_x_plus'), (2, -1, 'hole_y_minus'), (2, 1, 'hole_y_plus'))]
                radius = self.measured_basis.measurement.ball_radius
                assert radius is not None and self.diameter_min is not None and self.diameter_max is not None and self.exit_z is not None
                try:
                    value = hole_from_centers(points, radius, self.diameter_min, self.diameter_max)
                except ValueError as exc:
                    raise _LocalKnownRefusal(str(exc)) from exc
                for axis in (1, 2):
                    word = await self.stroke(3, axis, value['center'][axis-1], self.return_feed, 1, 'hole_center_'+str(axis))
                    if not word['ok']:
                        raise ValueError(_LOCAL_CODES.get(word['code'], 'Hole centre unconfirmed — check position'))
                if max(abs(self.position()[i]-value['center'][i]) for i in (0, 1)) > 2e-5:
                    raise ValueError('Hole centre unconfirmed — check position')
                exited = await self.stroke(4, 3, self.exit_z, self.return_feed, 1, 'hole_exit')
                if not exited['ok']:
                    raise ValueError(_LOCAL_CODES.get(exited['code'], 'Hole exit unconfirmed — check position'))
                value.update(drawing_xy=self.drawing, contacts=points, exit_z_mm=self.exit_z)
            self.retracted = True
            await self.finish_modals()
        except _LocalKnownRefusal as exc:
            reason = str(exc)
            try:
                await self.finish_modals()
            except asyncio.CancelledError:
                reason = 'Local probing stopped — check position and retry'
            except (ValueError, TypeError, KeyError, OSError, RuntimeError, gw_link.NotConnected) as fault:
                reason = str(fault)
        except asyncio.CancelledError:
            reason = 'Local probing stopped — check position and retry'
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, gw_link.NotConnected) as exc:
            reason = str(exc)
        finally:
            try:
                if gw_plane._plane_measurement_claim.owns(self):
                    try:
                        if self.flight is not None and self.flight.pending:
                            self.request_stop()
                            await stop_point(self.flight)
                    finally:
                        gw_plane._plane_measurement_claim.release(self)
            finally:
                if _local_book.running is self:
                    _local_book.run(None)
        if claimed and _local_book.results is not None:
            _local_step(gw_link.current_link())
            reason = reason or _local_book.results.invalid_reason
            _local_book.results.end(key, value, self.run_id, reason)
        _local_book.refresh()
        return {**self.reply(reason), 'valid': reason is None and value is not None, 'value': value if reason is None else None,
                'run_id': self.run_id, 'step': self.step, 'phase': self.phase, 'retracted': self.retracted,
                'stop_requested': self.stop_requested, 'point_frame': 'local_plane', 'results': _local_book.wire,
                'motion_stop': self.flight.stop_state if self.flight is not None else 'not_needed'}


class _ResultRun(gw_plane._PlaneRun):
    def __init__(self, armed: bool, *, target: Plane, measured_basis: PointBasis, asked_plane: dict,
                 results: LocalResults, recovery: Optional[dict] = None, source_fixture: Optional[tuple[float, ...]] = None):
        super().__init__('twp_result_commit', armed, definition=target, asked_plane=asked_plane,
                         fixed_joints=tuple(range(6)))
        self.measured_basis = measured_basis
        self.g54 = measured_basis.measurement.datum
        self.expected = asked_plane
        self.recovery = recovery
        self.source_fixture = source_fixture
        self.saved_recovery: Optional[dict] = None
        self.results, self.revision = results, results.revision
        self.restore_datum = None

    def plane_began(self) -> Optional[str]:
        # Only from here are changes our own: until then the status cycle
        # keeps watching the measurement basis (R912).
        if self.recovery is not None and self.restore_datum is None:
            return gw_plane._PLANE_G54
        return _local_book.begin_change(self.results, self.revision, self.saved_recovery)

    def admit_plane(self) -> Optional[str]:
        context = _local_context(self.owner)
        why = super().admit_plane()
        if why:
            return why
        try:
            assert self.g54 is not None
            if _local_book.results is not self.results:
                return _LOCAL_BASIS
            if self.results.revision != self.revision:
                return self.results.invalid_reason or _LOCAL_BASIS
            if (self.source_fixture is not None and self.last_confirmed in ('none', 'result_modal')
                    and getattr(self.owner.stat, 'g5x_index', None) == 6
                    and _local_fixture(self.owner) != self.source_fixture):
                return _LOCAL_BASIS
            changing_frame = self.plane_change_started or self.recovery is not None
            now = _local_current(self.owner, self.g54, context, commit=changing_frame)
            if not changing_frame and now != self.measured_basis:
                return _LOCAL_BASIS
            if self.recovery is not None:
                datum = _local_fixture(self.owner) if getattr(self.owner.stat, 'g5x_index', None) == 1 else self.restore_datum
                return _restore_refusal(_local_book.recovery, self.recovery['restore_id'], _local_book.results,
                    now, self.stat_basis()['joints'], _RESTORE_READING if datum is None else datum)
            # Only the definition/frame change owned by this exact turn is
            # permitted. _PlaneRun compares the complete expected snapshot.
            normalized = replace(now, measurement=replace(now.measurement,
                plane=self.measured_basis.measurement.plane, frame=self.measured_basis.measurement.frame),
                plane_signature=self.measured_basis.plane_signature)
            if normalized != self.measured_basis:
                return _LOCAL_BASIS
        except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
            return str(exc)
        return None

    async def run_result(self) -> dict:
        reason = None
        completed = False
        try:
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            self.basis = self.stat_basis()
            self.original_modal = (self.basis['units'], self.basis['distance'])
            view = await self.snapshot(await self.idle_plane())
            if not gw_plane._plane_equal(self.asked_plane or {}, view):
                raise ValueError('Plane changed — review it and try again')
            self.expected = view
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=self.admit_plane)
            assert self.g54 is not None
            read_datum = await self.read_g54()
            _local_check_g54(read_datum, self.g54, self.results)
            self.restore_datum = read_datum
            if self.recovery is None:
                if not view['active']:
                    raise ValueError('Plane not active — orient before result commit')
                old = Plane(view['origin'], view['rotation'])
                self.saved_recovery = {'restore_id': uuid.uuid4().hex, 'basis': self.measured_basis,
                    'results': self.results,
                    'joints': self.basis['joints'], 'old_definition': {**view, 'g54': self.g54,
                    'command': definition_command(old), 'convention': 'euler313'}}
            else:
                self.saved_recovery = self.recovery
            if self.original_modal != (2, 90):
                await self.mdi('G21 G90', 'result_modal', modal=(2, 90))
            # The SAME definition/readback kernel used for angles and face
            # points. It performs G69 only when a plane is currently there.
            await self.define()
            await self.activate_pose(cast(tuple[float, float, float], self.basis['joints'][3:6]))
            self.last_confirmed = 'restored' if self.recovery else 'committed'
            if self.original_modal != (2, 90):
                units, distance = self.original_modal
                await self.mdi(f'G{20 if units == 1 else 21} G{distance}', 'result_modal_restored', modal=(units, distance))
            self.g54_unchanged = await self.read_g54_final() == self.g54
            if not self.g54_unchanged:
                self.results.observe(None, None)
                raise ValueError('G54 changed — check the work offset')
            # Definition, active frame/G59 and unchanged numeric G54 are
            # positively read back. A failure of the remaining full ledger
            # proof cannot turn that completed effect into an old-plane
            # recovery (K261). Admission of the read remains just as strict.
            completed = True
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            await self.prove_g54()
        except asyncio.CancelledError:
            reason = 'Result commit stopped — review the remaining plane'
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, gw_link.NotConnected) as exc:
            reason = str(exc)
        if completed and reason is not None:
            if self.coord_read is None:
                self.coord_read = {'confirmed': False, 'reason': reason, 'seconds': 0.0}
            reason = 'Plane set — G54 not confirmed'
        if _local_book.results is self.results and (reason is None or self.plane_change_started):
            self.results.used(completed)
        if completed:
            _local_book.restored()
        _local_book.refresh()
        saved = self.saved_recovery if not completed and (self.plane_change_started or self.recovery is not None) else None
        return {**self.reply(reason), 'old_definition': saved['old_definition'] if saved else None,
                'restore_id': saved['restore_id'] if saved and reason is not None else None,
                'measurement_basis': asdict(self.measured_basis), 'results': _local_book.wire}


async def _local_command(cmd: str, msg: dict, armed: bool, routine_facts, stop_point) -> dict:
    validate_payload(cmd, msg, MachineLimits())
    if gw_plane._plane_measurement_claim.owner is not None:
        return gw_plane._plane_error('A plane measurement is running — stop it or wait')
    if cmd == 'twp_plane_measure':
        return await _LocalRun(armed, expected_plane=msg['expected_plane'], kind=msg['kind'],
            search_mm=msg['search_mm'], lift_mm=msg['lift_mm'], fast_mm_min=msg['fast_mm_min'],
            slow_mm_min=msg['slow_mm_min'], return_mm_min=msg['return_mm_min'], result_id=msg.get('result_id'),
            expected_revision=msg.get('expected_revision'), replace_point=msg.get('replace', False),
            corner=msg.get('corner'), edge=msg.get('edge'), slot=msg.get('slot'), hole=msg.get('hole'),
            drawing_xy=msg.get('drawing_xy'), diameter_min=msg.get('diameter_min_mm'),
            diameter_max=msg.get('diameter_max_mm'), exit_z_mm=msg.get('exit_z_mm')).measure(routine_facts, stop_point)
    if cmd == 'twp_results_reset':
        results = _local_book.results
        if results is None or msg['result_id'] != results.ident or msg['expected_revision'] != results.revision:
            return gw_plane._plane_error('Plane results changed — read them again')
        _local_book.select(None)
        return {'ok': True, 'results': None}
    if cmd == 'twp_result_commit':
        return await _local_commit(armed, msg['result_id'], msg['expected_revision'], msg['source'], msg['choices'], msg['expected_plane'])
    if cmd == 'twp_restore_plane':
        return await _local_restore(armed, msg['restore_id'], msg['expected_state'], msg.get('expected_plane'))
    return gw_plane._plane_error('Unknown result command — reload and retry')


async def _local_commit(armed: bool, ident: str, revision: int, source: str, choices: dict, expected: dict) -> dict:
    _local_step(gw_link.current_link())
    results = _local_book.results
    try:
        if results is None:
            raise ValueError('Plane results missing — measure first')
        results.expect(ident, revision)
        target = results.target(source, choices)
        with gw_state._plane_orient_turn(gw_link.link()):
            try:
                answer = await _ResultRun(armed, target=target, measured_basis=results.basis,
                                         asked_plane=expected, results=results, source_fixture=results.fixture).run_result()
            finally:
                _local_book.end_change()
                _local_step(gw_link.current_link())
            return {**answer, 'results': _local_book.wire}
    except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
        return {**gw_plane._plane_error(str(exc)), 'results': _local_book.wire}


async def _local_restore(armed: bool, ident: str, state: str, expected: Optional[dict]) -> dict:
    recovery = _local_book.recovery
    try:
        if recovery is None or ident != recovery['restore_id'] or recovery['results'] is not _local_book.results:
            raise ValueError('Restore definition missing — review the saved result')
        if state == 'none':
            if expected is not None:
                raise ValueError('Restore expectation changed — read the plane again')
            expected = {'defined': False, 'active': False}
        elif expected is None or expected.get('active') is not (state == 'active') or not expected.get('defined'):
            raise ValueError('Restore needs the current plane — read it again')
        saved = recovery['old_definition']
        target = Plane(saved['origin'], saved['rotation'])
        with gw_state._plane_orient_turn(gw_link.link()):
            try:
                return await _ResultRun(armed, target=target, measured_basis=recovery['basis'],
                                        asked_plane=expected, results=recovery['results'], recovery=recovery).run_result()
            finally:
                _local_book.end_change()
    except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
        return gw_plane._plane_error(str(exc))
