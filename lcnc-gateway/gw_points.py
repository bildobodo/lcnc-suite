"""One face point at a time, with four separately admitted Z strokes.

The ordinary error reader owns result delivery. No STAT.probed_position,
second NML reader, implicit collection replacement or cleanup after Abort.
"""
import asyncio
from dataclasses import asdict, replace
import os
import threading
from typing import Any, Optional, cast
import uuid

import linuxcnc
import lcnc_trace as _trace
from cal_runs import reserve_run
from command_policy import MachineLimits, validate_payload
from plane_setup import Plane, MeasurementBasis, Vec3, Mat3
from plane_points import PointBasis, PointCollection, finite_vector, center_in_table, point_message
from plane_motion import commanded_joints, commanded_xyz
from gateway_util import TWP_POSE_EPS_DEG
from status_runtime import ROTARY_ZERO_TOL_DEG
import gw_link
import gw_facts
import gw_state
import gw_lane
import gw_settings
import gw_tools
import gw_scan
import gw_cal
import gw_plane

_points: Optional[PointCollection] = None
_point_run: Optional['_FacePointRun'] = None
_points_last_reserved = 0
_points_wire: Optional[dict] = None
_points_defining = False
#: Booking a status picture, replacing the collection and beginning our own
#: plane change exclude one another; never held across a read or a write.
_points_lock = threading.Lock()
_POINT_ROUTINE = 'plane_face_z'
_POINT_BASIS = 'Measurement basis changed — start a new collection'
_POINT_STOP = 'Face probing stopped — check position and retry'
_POINT_CODES = {1: 'Probe already triggered — check clearance', 2: 'No contact — check search distance',
                3: 'Probe still triggered — check clearance', 4: 'Z direction changed — check position'}
_POINT_IDENTITY = ((1., 0., 0.), (0., 1., 0.), (0., 0., 1.))


def _points_replace(collection: Optional[PointCollection]) -> None:
    global _points
    with _points_lock:
        _points = collection


def _points_own_change(row: Optional[PointCollection], revision: int = 0) -> Optional[str]:
    """From the FIRST begun plane line of our own define until its end (None).

    The status cycle watches the basis right up to there: a change it saw
    during the preparation stays seen, though the values came back (R912).
    Asking for the accepted collection and ending the watch is ONE step: a
    loss booked first refuses, one still being computed is dropped (R913).
    """
    global _points_defining
    with _points_lock:
        if row is not None and (row.revision != revision or not _points_defining and _points is not row):
            return row.invalid_reason or _POINT_BASIS
        _points_defining = row is not None
    return None


def _points_context(owner: gw_link.Link) -> Optional[dict]:
    """Possibly waiting reads BEFORE a write's controller poll."""
    return gw_cal._cal_record(gw_facts._ini_of(owner))


def _points_basis(owner: gw_link.Link, hal: Any, context: Optional[dict], *,
                  local_plane: bool = False, datum: Optional[tuple[float, ...]] = None,
                  commit_frame: bool = False, tool_geometry: Optional[tuple] = None) -> PointBasis:
    """Only fields of the current poll and ONE fresh reader frame.

    Writes read the live tool table. A status observer may instead use the
    spindle row already read in THIS poll's payload; no inter-poll cache or
    library/page radius stands in for the controller's tool.
    """
    if not gw_link._link_is_current(owner) or not isinstance(hal, dict):
        raise ValueError(_POINT_BASIS)
    st = owner.stat
    in_plane = local_plane and hal.get('kins_type') == 2
    if (getattr(st, 'g5x_index', None) != (6 if in_plane else 1)
            or hal.get('kins_type') not in ((0, 2) if commit_frame else (2,) if local_plane else (0,))
            or getattr(st, 'joints', None) != 6 or getattr(st, 'axis_mask', None) != 63
            or getattr(st, 'task_state', None) != linuxcnc.STATE_ON
            or tuple(getattr(st, 'homed', ()) or ())[:6] != (1,)*6
            or hal.get('z_eoffset_enable') not in (False, 0)
            or finite_vector((hal.get('z_eoffset'),), 1)[0] != 0.):
        raise ValueError(_POINT_BASIS)
    # XYZ is intentionally moving during contact; its following error is
    # not a basis revision. Admissions check all joints at standstill.
    joints = commanded_joints(st, feedback_indices=(3, 4, 5))
    tool = getattr(st, 'tool_in_spindle', None)
    offset = finite_vector(tuple(getattr(st, 'tool_offset', ()) or ()), 9)
    zero = (*finite_vector(tuple(getattr(st, 'g5x_offset', ()) or ()), 9),
            *finite_vector((getattr(st, 'rotation_xy', None),), 1))
    g92 = finite_vector(tuple(getattr(st, 'g92_offset', ()) or ()), 9)
    codes = tuple(getattr(st, 'gcodes', ()) or ())
    if ((not local_plane and (abs(joints[4]) > ROTARY_ZERO_TOL_DEG or abs(joints[5]) > ROTARY_ZERO_TOL_DEG)) or any(abs(g92[i]) > 1e-9 for i in range(9))
            or any(abs(zero[i]) > 1e-9 for i in (3, 4, 5, 9))
            or 430 not in codes or any(v in codes for v in (431, 432, 410, 420))
            or any(abs(offset[i]) > 1e-9 for i in range(9) if i != 2)):
        raise ValueError(_POINT_BASIS)
    rec = context
    if tool_geometry is None:
        rows = gw_tools._stat_tool_table(owner)
        row = next((r for r in rows or () if getattr(r, 'id', None) == tool), None)
        tool_geometry = (getattr(row, 'id', None), getattr(row, 'zoffset', None), getattr(row, 'diameter', None))
    if len(tool_geometry) != 3 or tool_geometry[0] != tool:
        raise ValueError('Probe geometry unknown — check tool and length')
    length, diameter = finite_vector(tool_geometry[1:], 2)
    if diameter <= 0 or length < 0 or abs(length-offset[2]) > 2e-6 or not isinstance(tool, int) or tool < 1:
        raise ValueError('Probe geometry unknown — check tool and length')
    if rec is None or rec.get('state') != 'active' or rec.get('unit') != 'mm':
        raise ValueError('Probe calibration unknown — calibrate or Reset')
    view = gw_plane._plane_view(hal)
    signature: tuple = (view['defined'], view['active'], view.get('origin'), view.get('rotation'), view.get('datum'))
    if local_plane and ((not view['active'] and not commit_frame) or datum is None):
        raise ValueError('Plane not active — orient before local probing')
    if not local_plane and view['active']:
        raise ValueError('Plane still active — clear it before face probing')
    if local_plane and datum is not None:
        if any(abs(datum[i]) > 1e-9 for i in (3, 4, 5, 9)):
            raise ValueError('G54 is rotated — clear rotary offsets and R')
        if view['defined'] and max(abs(a-b) for a, b in zip(datum[:3], view['datum'])) > 2e-6:
            raise ValueError('G54 changed since Define — define the plane again')
    if local_plane and not commit_frame:
        pose = finite_vector(tuple(hal.get('twp_pose_'+a) for a in 'abc'), 3)
        if max(abs(a-b) for a, b in zip(pose, joints[3:6])) > TWP_POSE_EPS_DEG:
            raise ValueError('Head no longer aligned — orient before probing')
        signature = (*signature, pose)
    frame = 'plane/G59' if in_plane else 'identity/G54'
    plane = Plane(view['origin'], view['rotation']) if local_plane and view['defined'] else Plane((0., 0., 0.), _POINT_IDENTITY)
    return PointBasis(MeasurementBasis(tool=tool, length=length, ball_radius=diameter/2,
        table_pose=cast(Vec3, joints[3:6]), datum=datum if local_plane else zero, reference_epoch=gw_scan._map_session(),
        connection_epoch=str(owner.seq), frame=frame, plane=plane),
        offset, rec['rev'], rec['value'], cast(tuple[float, float], finite_vector(
            (hal.get('twp_table_y'), hal.get('twp_table_z')), 2)),
        finite_vector((hal.get('twp_nutation'),), 1)[0], str(gw_state._hal_bridge.reader_connection), signature,
        cast(tuple[float, float, float, float], finite_vector(tuple(hal.get(k) for k in
            ('twp_head_y', 'twp_head_z', 'twp_head_x_offset', 'twp_head_y_offset')), 4)))


def _points_refresh() -> None:
    global _points_wire
    _points_wire = None if _points is None else _points.wire()
    if _points_wire is not None:
        running = _point_run
        _points_wire['measuring'] = None if running is None else {'run_id': running.run_id, 'phase': running.phase}


def _points_step(owner: Optional[gw_link.Link], *, tool_geometry: Optional[tuple] = None) -> bool:
    """Status-cycle invalidation, sticky even if a value is later restored.

    True asks the root's existing independent abort lane to stop this run.
    That stop is sent only to this run's Link, never its replacement.
    """
    row = _points
    if row is None or row.applied or _points_defining:
        return False
    try:
        context = None if owner is None else _points_context(owner)
        now = None if owner is None or context is None else _points_basis(owner, gw_state._reader_fresh_snapshot(), context,
                                                                        tool_geometry=tool_geometry)
    except (ValueError, TypeError, KeyError, gw_link.NotConnected):
        now = None
    with _points_lock:
        if _points_defining or _points is not row:
            return False  # our own plane line began, or another set was taken, while this picture was read
        row.observe(now)
    _points_refresh()
    running = _point_run
    if running is not None and row.invalid_reason and not running.stop_requested:
        running.stop_requested = True
        return True
    return False


def _points_consume(owner: Optional[gw_link.Link], messages: list) -> list:
    remaining = []
    try:
        for kind, text in messages:
            word = point_message(text)
            if word is None:
                remaining.append((kind, text))
                continue
            running = _point_run
            if running is None or owner is not running.owner or word['run'] != running.run_id:
                _trace.emit('plane.point_old_word', run=word['run'], phase=word['phase'])
                continue
            if word['phase'] != running.phase or running.result is not None or 'code' not in word:
                running.result_error = 'Probe result out of order — repeat the point'
            else:
                running.result = word
    except (ValueError, TypeError, KeyError) as exc:
        if _point_run is not None:
            _point_run.reject_result()
        gw_cal._err_consumer_failed('plane point', 'plane.point_consumer_failed', exc)
        return messages
    return remaining


async def _points_before_queue(msg: dict, armed: bool) -> Optional[dict]:
    # Same fresh pre-queue policy read as the other plane commands.
    return await gw_plane._plane_before_queue(msg, armed)


class _FaceDefinition(gw_plane._PlaneRun):
    def __init__(self, armed: bool, row: PointCollection, **kw):
        super().__init__('twp_define_angles', armed, **kw)
        self.row, self.revision = row, row.revision

    def plane_began(self) -> Optional[str]:
        return _points_own_change(self.row, self.revision)


class _FacePointRun(gw_plane._PlaneRun):
    def __init__(self, armed: bool, *, slot: int, search_mm: float, lift_mm: float, fast_mm_min: float,
                 slow_mm_min: float, return_mm_min: float, collection_id: Optional[str] = None,
                 expected_revision: Optional[int] = None, replace: bool = False):
        super().__init__('twp_face_point', armed, fixed_joints=(0, 1, 3, 4, 5))
        # A closed set of validated scalar fields; no raw payload crosses
        # into this long-running owner or escapes the payload contract scan.
        self.slot, self.search_mm, self.lift_mm = slot, search_mm, lift_mm
        self.fast_mm_min, self.slow_mm_min, self.return_mm_min = fast_mm_min, slow_mm_min, return_mm_min
        self.collection_id, self.expected_revision, self.replace_point = collection_id, expected_revision, replace
        self.measured_basis: Optional[PointBasis] = None
        self.run_id = 0
        self.phase = 0
        self.result: Optional[dict] = None
        self.result_error: Optional[str] = None
        self.stop_requested = False
        self.stroke_unconfirmed = False
        self.probe_tool: Optional[int] = None
        self.allow_triggered = False
        self.start_z: Optional[float] = None
        self.retracted = False
        self.modal_before: Optional[tuple[int, int, int, float]] = None

    def reject_result(self) -> None:
        self.result_error = 'Probe result malformed — repeat the point'

    def admit_plane(self) -> Optional[str]:
        feature = gw_settings._feature_refusal('probing')
        context = _points_context(self.owner)
        why = super().admit_plane()
        if why:
            return why
        try:
            if feature:
                return feature
            st = self.owner.stat
            hal = gw_state._reader_fresh_snapshot()
            measured = _points_basis(self.owner, hal, context)
            if self.stop_requested or (self.measured_basis is not None and measured != self.measured_basis):
                return _POINT_BASIS
            if self.probe_tool is not None and measured.measurement.tool != self.probe_tool:
                return 'Wrong tool — load the configured probe'
            spindle = tuple(getattr(st, 'spindle', ()) or ())
            if not spindle or spindle[0].get('enabled') != 0 or spindle[0].get('speed') != 0:
                return 'Spindle not stopped — stop it before probing'
            if hal is None or hal.get('probe_input') not in (True, False, 0, 1):
                return 'Probe input unread — check probe setup'
            if not self.allow_triggered and bool(hal['probe_input']):
                return 'Probe already triggered — check clearance'
            if self.measured_basis is not None and _points is not None and _points.invalid_reason:
                return _points.invalid_reason
        except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
            return str(exc)
        return None

    def position_z(self) -> float:
        st = self.owner.stat
        command = commanded_xyz(st)
        zero = finite_vector(tuple(getattr(st, 'g5x_offset', ()) or ()), 9)
        tool = finite_vector(tuple(getattr(st, 'tool_offset', ()) or ()), 9)
        return command[2]-zero[2]-tool[2]

    async def stroke(self, phase: int, target: float, feed: float) -> dict:
        self.phase, self.result, self.result_error = phase, None, None
        _points_refresh()
        self.allow_triggered = phase in (2, 4)
        before = self.position_z()
        # A lift/return can never lower, including after a no-contact result.
        if phase in (2, 4) and target < before-2e-6:
            raise ValueError('Return would lower Z — check position')
        errors = gw_state._err_notes.total
        line = f'O<plane_face_z> CALL [{self.run_id}] [{phase}] [{target:.9f}] [{feed:.6f}] [{self.probe_tool}]'
        xyz = commanded_xyz(self.owner.stat)
        zero, tool = self.owner.stat.g5x_offset, self.owner.stat.tool_offset
        line += ''.join(f'[{xyz[i]-zero[i]-tool[i]:.9f}]' for i in range(3))
        self.flight = gw_plane._PlaneProbeFlight(self)
        # A deliberately slow, bounded search may take more than the plane
        # definition's fixed wait. Still stoppable throughout, with the
        # basis observer alive until this exact stroke has ended.
        await self.mdi(line, f'point_phase_{phase}', probe_effect=frozenset(), began=self.flight.began,
                       written=self.flight.written, completed=self.flight.completed,
                       wait_timeout=max(120., abs(target-before)/feed*120.+30.))
        await self.settle_feedback(cartesian=True)
        self.stroke_unconfirmed = False
        why = await gw_cal._cal_drain_proof(self.owner)
        self.owned()
        if why or gw_state._err_notes.total != errors or self.result_error:
            raise ValueError(self.result_error or 'Probe result not confirmed — check messages')
        result = self.result
        if result is None or abs(result['start_z']-before) > 2e-5:
            raise ValueError('Probe result missing or stale — repeat the point')
        if result['code'] == 0 and not result['ok']:
            raise ValueError('Probe result inconsistent — check and repeat')
        if abs(result['end_z']-self.position_z()) > 2e-5:
            raise ValueError('Probe end position unknown — check position')
        assert self.stroke_xyz is not None
        after = commanded_xyz(self.owner.stat)
        if any(abs(after[i]-self.stroke_xyz[i]) > 2e-6 for i in (0, 1)):
            raise ValueError(_POINT_BASIS)
        self.hold_stroke_start()
        return result

    async def measure(self, routine_facts, stop_point) -> dict:
        global _point_run, _points_last_reserved
        slot = self.slot
        claimed = False
        reason: Optional[str] = None
        center = None
        try:
            gw_plane._plane_measurement_claim.take(self)
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            facts = await gw_state._beside(gw_plane._plane_facts)
            if facts['unit'] != 'mm' or facts['declaration']['module'] != 'xyzacb_trsrn':
                raise ValueError('Face probing needs the supported metric head')
            order = dict(zip('XYZABC', range(6)))
            if any(row['joint'] is not None and order.get(row['letter']) != row['joint'] for row in facts['mapping']['axes']):
                raise ValueError('Head joints unknown — check machine setup')
            effects, _ = await gw_state._beside(routine_facts, _POINT_ROUTINE)
            if effects != frozenset():
                raise ValueError('Face routine not verified — check installation')
            self.basis = self.stat_basis()
            self.hold_stroke_start()
            st = self.owner.stat
            feed_mode = next((v//10 for v in (930, 940, 950) if v in tuple(st.gcodes)), None)
            settings = tuple(getattr(st, 'settings', ()) or ())
            feed_before = finite_vector((settings[1] if len(settings) > 1 else None,), 1)[0]
            if feed_mode is None or feed_before <= 0:
                raise ValueError('Feed mode unknown — set a valid feed first')
            self.modal_before = (self.basis['units'], self.basis['distance'], feed_mode, feed_before)
            self.expected = await self.snapshot(await self.idle_plane())
            await gw_lane.set_mode(linuxcnc.MODE_MDI, admit=self.admit_plane)
            # Configured probe and all ten datum values from ONE freshly
            # saved interpreter image, not two independent parameter saves.
            params = await self.read_parameters([3014, *range(5221, 5231)])
            self.g54 = finite_vector(tuple(params[str(k)] for k in range(5221, 5231)), 10)
            probe = params['3014']
            if int(probe) != probe or probe < 1:
                raise ValueError('Probe tool not configured — check probe settings')
            self.probe_tool = int(probe)
            why = self.admit_plane()
            if why:
                raise ValueError(why)
            self.measured_basis = _points_basis(self.owner, gw_state._reader_fresh_snapshot(), _points_context(self.owner))
            if _points is None:
                if self.collection_id is not None or self.expected_revision is not None:
                    raise ValueError('Face collection missing — start the first point')
                _points_replace(PointCollection(uuid.uuid4().hex, self.measured_basis))
            else:
                _points.observe(self.measured_basis)
                _points.expect(self.collection_id or '', self.expected_revision if self.expected_revision is not None else -1)
            assert _points is not None
            _points.begin(slot, self.replace_point)
            claimed = True
            _points_refresh()
            why = await gw_cal._cal_drain_proof(self.owner)
            if why:
                raise ValueError('Controller messages unsettled — check and retry')
            ini = gw_facts._ini_of(self.owner)
            path = await gw_state._beside(lambda: os.path.join(os.path.dirname(os.path.realpath(ini)), '.plane-point-runs.json'))
            self.run_id, _ = await gw_state._beside(reserve_run, path, os.path.basename(ini), _points_last_reserved)
            _points_last_reserved = self.run_id
            _point_run = self
            await self.mdi('G21 G90 G94', 'point_modal', modal=(2, 90))
            self.start_z = self.position_z()
            search, lift = self.search_mm, self.lift_mm
            fast = await self.stroke(1, self.start_z-search, self.fast_mm_min)
            reason = _POINT_CODES.get(fast['code'])
            if reason is None:
                lifted = await self.stroke(2, min(self.start_z, self.position_z()+lift), self.return_mm_min)
                reason = _POINT_CODES.get(lifted['code'])
                if reason is None:
                    slow = await self.stroke(3, max(self.start_z-search, fast['point'][2]-lift), self.slow_mm_min)
                    reason = _POINT_CODES.get(slow['code'])
                    if reason is None:
                        m = self.measured_basis.measurement
                        assert m.ball_radius is not None and m.datum is not None and m.table_pose is not None
                        center = center_in_table(slow['point'], (0., 0., 1.), m.ball_radius, m.datum,
                                                 m.table_pose[0], self.measured_basis.pivot)
            # An ordinary no-hit/stuck result is known. No exception/abort
            # path gets here, and the stroke admits its basis again.
            returned = await self.stroke(4, self.start_z, self.return_mm_min)
            self.retracted = returned['ok'] and abs(returned['end_z']-self.start_z) <= 2e-5
            reason = reason or _POINT_CODES.get(returned['code'])
            if not self.retracted:
                reason = reason or 'Return height unconfirmed — check position'
            units, distance, mode, feed = self.modal_before
            await self.mdi(f'G{20 if units == 1 else 21} G{distance} G{mode} F{feed:.9f}',
                           'point_modal_restored', modal=(units, distance))
            after = await self.read_g54()
            if after != self.g54:
                raise ValueError(_POINT_BASIS)
            self.g54_unchanged = True
            why = self.admit_plane()
            if why:
                raise ValueError(why)
        except asyncio.CancelledError:
            reason = _POINT_STOP
        except (ValueError, TypeError, KeyError, OSError, RuntimeError, gw_link.NotConnected) as exc:
            reason = str(exc)
        finally:
            try:
                if gw_plane._plane_measurement_claim.owns(self):
                    try:
                        if self.flight is not None and self.flight.pending:
                            self.stop_requested = True
                            await stop_point(self.flight)
                    finally:
                        gw_plane._plane_measurement_claim.release(self)
            finally:
                if _point_run is self:
                    _point_run = None
        if claimed and _points is not None:
            _points_step(gw_link.current_link())
            reason = reason or _points.invalid_reason
            _points.end(slot, center, self.run_id, reason)
        _points_refresh()
        return {**self.reply(reason), 'run_id': self.run_id, 'phase': self.phase, 'valid': reason is None and center is not None,
                'point': center if reason is None else None, 'point_reference': 'ball_center',
                'point_frame': 'table_relative_G54', 'retracted': self.retracted, 'stop_requested': self.stop_requested,
                'basis': asdict(self.measured_basis) if self.measured_basis is not None else None, 'collection': _points_wire,
                'motion_stop': self.flight.stop_state if self.flight is not None else 'not_needed'}


async def _points_command(cmd: str, msg: dict, armed: bool, routine_facts, stop_point) -> dict:
    validate_payload(cmd, msg, MachineLimits())
    if gw_plane._plane_measurement_claim.owner is not None:
        return gw_plane._plane_error('A plane measurement is running — stop it or wait')
    if cmd == 'twp_face_point':
        return await _FacePointRun(armed, slot=msg['slot'], search_mm=msg['search_mm'], lift_mm=msg['lift_mm'],
            fast_mm_min=msg['fast_mm_min'], slow_mm_min=msg['slow_mm_min'], return_mm_min=msg['return_mm_min'],
            collection_id=msg.get('collection_id'), expected_revision=msg.get('expected_revision'),
            replace=msg.get('replace', False)).measure(routine_facts, stop_point)
    if _points is None:
        return {'ok': False, 'error': 'Face collection missing — measure the first point'}
    if cmd == 'twp_points_reset':
        # Reset also accepts an invalid collection; stale clients cannot
        # discard points measured since their screen's revision.
        if msg['collection_id'] != _points.ident or msg['expected_revision'] != _points.revision:
            return gw_plane._plane_error('Face points changed — read the collection again')
        _points_replace(None)
        _points_refresh()
        return {'ok': True, 'collection': None}
    if cmd == 'twp_define_points':
        return await _points_define(armed, collection_id=msg['collection_id'], expected_revision=msg['expected_revision'],
                                    replace_existing=msg.get('replace', False), expected_plane=msg.get('expected_plane'))
    return gw_plane._plane_error('Unknown point command — reload and retry')


async def _points_define(armed: bool, *, collection_id: str, expected_revision: int,
                         replace_existing: bool, expected_plane: Optional[dict]) -> dict:
    assert _points is not None
    _points_step(gw_link.current_link())
    try:
        _points.expect(collection_id, expected_revision)
        candidate = _points.candidate()
        if candidate is None or not candidate['ok']:
            raise ValueError((candidate or {}).get('error', 'Three face points needed — measure another point'))
        definition = candidate['plane']
        plane = Plane(cast(Vec3, definition['origin']), cast(Mat3, definition['rotation']))
        expected_basis = _points.basis
        # This very collection, whatever another client selects meanwhile.
        row, revision = _points, _points.revision
        point_context = {}

        def points_before_read():
            point_context['feature'] = gw_settings._feature_refusal('probing')
            point_context['basis'] = _points_context(gw_link.link())

        def points_admit():
            try:
                if row.revision != revision or not _points_defining and _points is not row:
                    return row.invalid_reason or _POINT_BASIS
                # The define kernel owns the intentional plane-state change.
                # Everything else must remain the measured basis.
                now = _points_basis(gw_link.link(), gw_state._reader_fresh_snapshot(), point_context['basis'])
                return point_context['feature'] or (None if replace(now, plane_signature=expected_basis.plane_signature) == expected_basis else _POINT_BASIS)
            except (ValueError, TypeError, KeyError, gw_link.NotConnected):
                return _POINT_BASIS

        try:
            result = await _FaceDefinition(armed, row, definition=plane,
                replace=replace_existing, asked_plane=expected_plane,
                extra_admit=points_admit, before_read=points_before_read).run_plane()
            row.definition_ended(result['ok'] is True)
        finally:
            _points_own_change(None)
            _points_refresh()
        return {**result, 'collection': _points_wire}
    except (ValueError, TypeError, KeyError, gw_link.NotConnected) as exc:
        return {**gw_plane._plane_error(str(exc)), 'collection': _points_wire}
