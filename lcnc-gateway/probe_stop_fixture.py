"""An uncompleted real dispatcher stroke, released ONLY by its Abort."""
import asyncio
import json
import threading
import time

import gw_link
import gw_state
import gw_plane
import gw_points
import gw_local
import gateway
from link_fixture import current, use
from test_command_dispatch import _payload


def blocked_stroke(case, message, *, local=False, at='wait', cancel_twice=False, disconnect=False):
    async def scenario():
        gw_link._cmd_lock = None
        gw_state._shared_status = _payload(kins_type=2 if local else 0, g5x_index=6 if local else 1,
                                          twp_defined=local, twp_active=local, inpos=True, current_vel=0.,
                                          twp_pose_a=case.pins.get('twp_pose_a', 0.),
                                          twp_pose_b=case.pins.get('twp_pose_b', 0.),
                                          twp_pose_c=case.pins.get('twp_pose_c', 0.),
                                          rotary_abc=list(current().stat.position[3:6]), g92_offset=(0.,)*9)
        entered, released, write_return = threading.Event(), threading.Event(), threading.Event()
        old_mdi = case.cmd.mdi
        old_owner = gw_link.link()
        fake_stat = current().stat
        aborts = []

        def mdi(line):
            answer = old_mdi(line)
            if line.startswith('O<plane_'):
                current().stat.inpos = False
                entered.set()
                if at == 'write':
                    assert write_return.wait(2), 'test did not release the NML write'
            return answer

        def wait(*_):
            if entered.is_set() and at != 'idle' and not released.wait(.03):
                return -1
            return 1

        def abort():
            aborts.append((time.monotonic(), gw_plane._plane_measurement_claim.owner))
            case.cmd.calls.append(('abort', (), {}))
            fake_stat.inpos = True
            released.set()

        case.cmd.mdi, case.cmd.wait_complete, case.cmd.abort = mdi, wait, abort
        task = asyncio.create_task(gateway.handle_command(json.loads(json.dumps(message)), True))
        stop = None
        try:
            deadline = time.monotonic()+2
            while not entered.is_set() and not task.done() and time.monotonic() < deadline:
                case.publish()
                await asyncio.sleep(.005)
            case.assertTrue(entered.is_set(), task.result() if task.done() else 'no stroke')
            run = gw_local._local_book.running if local else gw_points._point_run
            assert run is not None
            flight = run.flight
            assert flight is not None
            case.assertTrue(flight.pending)
            if at == 'write':
                case.assertIsNone(flight.serial)
            began = time.monotonic()
            step = gw_local._local_step if local else gw_points._points_step
            case.assertTrue(step(old_owner, tool_geometry=(99, 80., 5.)))
            stop = asyncio.create_task(gateway._point_basis_stop(flight))
            if disconnect:
                use(case, cmd=case.cmd)
            if cancel_twice:
                # The FIRST stop requester, not just a second joining one.
                for _ in range(2):
                    await asyncio.sleep(.005)
                    task.cancel()
                    stop.cancel()
                    await asyncio.sleep(0)
                if at == 'write':
                    case.assertIs(gw_plane._plane_measurement_claim.owner, run)
                    case.assertEqual(aborts, [])
            write_return.set()
            while not task.done() and time.monotonic()-began < .4:
                case.publish()
                await asyncio.sleep(.005)
            case.assertTrue(task.done(), 'measurement must free its wait without an external completion')
            answer = await task
            await asyncio.wait_for(stop, .5)
            case.assertFalse(answer['ok'], answer)
            if disconnect:
                case.assertEqual(aborts, [])
                case.assertEqual(answer['motion_stop'], 'unavailable')
            else:
                case.assertEqual(len(aborts), 1)
                case.assertLess(aborts[0][0]-began, .3)
                case.assertIs(aborts[0][1], run)
                case.assertEqual(answer['motion_stop'], 'written')
            case.assertIsNone(gw_plane._plane_measurement_claim.owner)
        finally:
            write_return.set()
            released.set()
            fake_stat.inpos = True
            if not task.done():
                task.cancel()
            await asyncio.gather(task, *([stop] if stop else []), return_exceptions=True)
    asyncio.run(asyncio.wait_for(scenario(), 5))
