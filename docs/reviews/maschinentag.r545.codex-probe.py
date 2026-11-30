"""R545 counterchecks. Fake LinuxCNC only; load with -p conftest."""
import gateway
import soft_limit as sl
from link_fixture import current
from test_sl_gateway import _SL, linuxcnc


def record(kind="held"):
    rec = sl.MoveOff(kind=kind, owner=("test", 1), link=object(), link_seq=1,
                     axis=0, letter="X", joint=0, sign=1, p0=-0.5, target=0.9,
                     lo=-0.1, hi=685, prev_serial=40)
    rec.written(41, 1.0)
    return rec


def sr(t, pos=-0.3, vel=0.0, inpos=True):
    return sl.ServoRead(r0=t, r1=t+0.0001, clock_a=t, clock_b=t, pos=pos, vel=vel, inpos=inpos)


def test_stop_proof_may_reach_rest_after_the_first_eligible_bracket():
    rec=record()
    rec.end_gesture("release")
    stop=rec.stop_began("stop", 41)
    rec.stop_written(stop, 42)
    rec.observe(2.0, 42, True, False, [], .001, 1e-6)
    rec.observe(2.02, 42, True, False,
                [sr(2.01, vel=5, inpos=False), sr(2.02, vel=3, inpos=False)], .001, 1e-6)
    assert not rec.finished
    rec.observe(2.04, 42, True, False, [sr(2.03), sr(2.04)], .001, 1e-6)
    assert rec.result == "stopped", (rec.result, rec.public_phase(), rec.evidence)


def test_unsent_serial_step_can_end_on_machine_off_without_a_release_packet():
    rec=record("step")
    # Fresh reservation, its channel write returned without a new serial.
    rec.gesture_alive=True
    rec.jog_serial=rec.booked_t=None
    rec.written(40, 1.0)
    assert rec.phase == "unclear"
    rec.observe(2.0, None, False, True, [], .001, 1e-6)
    assert rec.ended, (rec.result, rec.public_phase(), rec.gesture_alive)


class TestWriteBoundary(_SL):
    def setUp(self):
        super().setUp()
        self.at(-0.5, 0.0, -1.0)
        self.motion="free"
        self.controller()
        self.warm()

    def test_standstill_changed_in_executor_refuses_the_increment(self):
        msg=self.receive({"cmd":"jog_cont", "axis":0, "vel":5.0, "lease":1})
        def starts_moving():
            current().stat.inpos=False
            current().stat.current_vel=5.0
            self.hal=[[-0.5, 5.0, False], [0,0,True], [-1,0,True]]
        reply=self.at_the_write(msg, starts_moving)
        assert not self.incr_writes(), (reply, self.incr_writes())

    def test_reader_lost_in_executor_refuses_the_increment(self):
        msg=self.receive({"cmd":"jog_cont", "axis":0, "vel":5.0, "lease":1})
        def lost():
            self.reader_on=False
            gateway._servo_hist.clear()
        reply=self.at_the_write(msg, lost)
        assert not self.incr_writes(), (reply, self.incr_writes())

    def test_motion_proof_missing_in_new_snapshot_cannot_reuse_history(self):
        self.servo_on=False
        reply=self.jog(1)
        assert not self.incr_writes(), (reply, self.incr_writes())

    def test_old_beyond_status_cannot_select_unbounded_joint_jog_on_identity(self):
        # Current controller now inside; published status still says beyond.
        self.at(1.0,0.0,-1.0)
        self.warm()
        msg=self.receive({"cmd":"jog_cont", "axis":0, "vel":5.0, "lease":1})
        reply=self.send_as(msg, joints_beyond_limit=["X"])
        assert not [w for w in self.jog_writes() if w[0]==linuxcnc.JOG_CONTINUOUS and w[1]==1], (reply,self.jog_writes())

    def test_hal_motion_changed_with_stale_stat_refuses_the_increment(self):
        msg=self.receive({"cmd":"jog_cont", "axis":0, "vel":5.0, "lease":1})
        def starts_moving():
            self.hal=[[-0.5, 5.0, False], [0,0,True], [-1,0,True]]
        reply=self.at_the_write(msg, starts_moving)
        assert not self.incr_writes(), (reply, self.incr_writes())

    def test_step_with_broken_serial_is_released_by_off(self):
        self.cmd.broken.add("jog")
        self.send_as({"cmd":"jog_incr", "axis":0, "vel":5.0, "distance":1.0})
        rec=gateway._move_off
        assert rec.phase == "unclear"
        self.tick(task_state=linuxcnc.STATE_OFF)
        assert gateway._move_off is None, (rec.result, rec.public_phase(), rec.gesture_alive)
