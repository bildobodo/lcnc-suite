"""The writer's process as the tests start it: the real command_child.py on a
stand-in for LinuxCNC — `import linuxcnc` here would reach a LinuxCNC that
runs on this machine.

argv[1]: a file to which every call is appended, one JSON line (name, the
arguments' repr, the time). What an MDI line does is its text: `sleep S` (the
binding holds for so long), `error` (LinuxCNC answers with an error), `never`
(no answer), `no echo`, `late echo` (at the second look), `no status`, `die`, `value` (ValueError), else done
once `answer S` is over (0). `hang`: the binding holds the GIL and never comes
back. argv[2]: `fail` — no connection; `mute` — no hello; `nonsense` — a word
that is none after the hello; `short` — a call that hangs ends it after 0.5 s;
`wrap` — LinuxCNC's number is about to go round (an int of 32 bit); `{…}` —
these words in the place of the first `called`'s."""
import ctypes
import json
import os
import sys
import time

import command_child
import command_wire
import fake_linuxcnc


class Command(fake_linuxcnc._Command):
    def __init__(self, log):
        self._log, self.echo, self.late, self.answer, self.at = log, True, False, 1, 0.0
        self.number = 40

    @property
    def serial(self):
        return (self.number + 2 ** 31) % 2 ** 32 - 2 ** 31

    @serial.setter
    def serial(self, n):
        self.number = n

    def __getattribute__(self, name):
        real = object.__getattribute__(self, name)
        if name.startswith("_") or not callable(real) or name == "wait_complete":
            return real

        def call(*args):
            line = json.dumps([name, repr(args), time.monotonic()]) + "\n"
            os.write(self._log, line.encode())
            return real(*args)
        return call

    def mdi(self, command, /):
        word, _, rest = command.partition(" ")
        self.echo, self.answer, self.at = True, 1, 0.0
        if word == "die":
            os.kill(os.getpid(), 9)
        if word == "hang":
            ctypes.PyDLL(None).sleep(60)
        if word == "value":
            raise ValueError("MDI commands limited to 255 characters")
        super().mdi(command)
        if word == "sleep":
            time.sleep(float(rest))
        self.answer = {"error": 3, "never": -1}.get(word, 1)
        self.at = time.monotonic() + (float(rest) if word == "answer" else 0.0)
        self.echo, self.late = None if command == "no status" else word not in ("no", "late"), word == "late"

    def feedrate(self, scale, /):
        if scale != 77:                     # …else it returns, and nothing went out
            super().feedrate(scale)

    def program_open(self, path, /):
        self.serial += 1                    # PLAN_CLOSE goes out before the path is read  # pyright: ignore[reportIncompatibleVariableOverride]
        path.encode("utf-8")
        super().program_open(path)

    def wait_complete(self, timeout=5.0, /):
        assert timeout == 0
        return self.answer if time.monotonic() >= self.at else -1


class Status:
    def __init__(self, command):
        self._command = command

    def poll(self):
        if self._command.echo is None:
            raise RuntimeError("no status")
        self.echo_serial_number = self._command.serial - (0 if self._command.echo else 1)
        self._command.echo |= self._command.late


def main():
    log = os.open(sys.argv[1], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    how = sys.argv[2]

    def connect():
        if how == "fail":
            raise RuntimeError("no LinuxCNC")
        if how == "mute":
            time.sleep(60)
        command = Command(log)
        if how == "wrap":
            command.serial = 2 ** 31 - 2
        nml = how[3:] if how.startswith("at:") else "/etc/linuxcnc/linuxcnc.nml"
        return command_child.Channels(command, Status(command), nml, (4242, 99))
    if how == "short":
        command_child.CALL_S = 0.5
    real = command_child.say
    if how[:1] == "{":
        def instead(sock, what, gen, **more):
            if what == "called":
                more = {k: v for k, v in {**more, **json.loads(how)}.items() if v != "gone"}
            real(sock, what, gen, **more)
        command_child.say = instead
    if how == "nonsense":
        hello = real

        def say(sock, what, gen, **more):
            hello(sock, what, gen, **more)
            if what == "hello":
                command_wire.say(sock, "called", gen, n=1)
        command_child.say = say
    return command_child.main(sys.argv[3:], connect, frozenset({"mdi", "jog", "program_open", "state", "abort", "feedrate"}))


if __name__ == "__main__":
    sys.exit(main())
