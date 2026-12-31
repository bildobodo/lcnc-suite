"""R911 native counterexample in a disposable controller, never production.

At A=0 the table pivot cancels from the table transform. Changing its
unconnected input is observable by the gateway without moving the contact
body, issuing MDI during motion, or modifying the gateway under test.
"""
import json
import time


class BasisLoss:
    pin = 'xyzacb_trsrn_kins.y-rot-axis'

    def __init__(self, ctx, stat, name):
        self.ctx, self.stat, self.name = ctx, stat, name
        self.original = float(ctx['servo'].gate('getp', self.pin))
        self.changed = None
        self.stopped = None
        self.first = None
        self.previous = None
        self.stable_since = None
        self.samples = []

    def __enter__(self):
        self.stat.poll()
        if abs(self.stat.joint_position[3]) > 2e-6:
            raise RuntimeError('Basis-loss proof requires A=0: do not change a live table transform')
        return self

    def save(self):
        (self.ctx['run']/(self.name+'-basis-loss.json')).write_text(json.dumps({
            'pin': self.pin, 'old': self.original, 'new': self.original+1.,
            'changed_monotonic': self.changed, 'stopped_monotonic': self.stopped,
            'stop_seconds': self.seconds, 'samples': self.samples}, indent=2)+'\n')

    @property
    def seconds(self):
        return None if self.stopped is None or self.changed is None else self.stopped-self.changed

    def poll(self, active):
        self.stat.poll()
        now, pose = time.monotonic(), list(self.stat.joint_actual_position[:6])
        if self.changed is None:
            if not active:
                return
            if self.first is None:
                self.first = pose
            elif max(abs(a-b) for a, b in zip(pose, self.first)) > .01:
                self.changed = time.monotonic()
                self.ctx['servo'].gate('setp', self.pin, str(self.original+1.))
        if self.changed is None:
            return
        self.samples.append({'t': now, 'pose': pose, 'inpos': bool(self.stat.inpos)})
        if self.stat.inpos and self.previous is not None and max(abs(a-b) for a, b in zip(pose, self.previous)) <= .00002:
            self.stable_since = now if self.stable_since is None else self.stable_since
            if now-self.stable_since >= .05 and self.stopped is None:
                # Conservative: includes 50 ms of observed quiet feedback.
                self.stopped = now
                self.save()
        else:
            self.stable_since = None
        self.previous = pose
        if now-self.changed > 2 and self.stopped is None:
            self.save()
            raise RuntimeError('Basis loss did not stop motion in 2 s; native proof failed')

    def finish(self):
        if self.changed is None:
            raise RuntimeError('Basis loss did not meet a physically moving search')
        while self.stopped is None:
            self.poll(False)
            time.sleep(.005)
        self.save()

    def __exit__(self, *_):
        if self.changed is not None:
            self.stat.poll()
            if not self.stat.inpos:
                # Test failure cleanup, explicitly outside the proof. The
                # normal proof never sends an operator Abort.
                self.ctx['client'].request('abort')
                end = time.monotonic()+5
                while not self.stat.inpos and time.monotonic() < end:
                    time.sleep(.01)
                    self.stat.poll()
            self.save()
            if not self.stat.inpos:
                raise RuntimeError('Controller not still: leave pivot untouched for restore_lan')
            self.ctx['servo'].gate('setp', self.pin, str(self.original))
