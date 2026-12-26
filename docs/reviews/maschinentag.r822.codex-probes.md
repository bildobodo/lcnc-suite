# R822 · Gegenproben zur Wartepause · 26. Dezember 2026

Geprüft an `b2f42751` in einer temporären Kopie mit der Fake-Bindung aus
`test_ws_command_worker.py`. Kein Maschinenzugriff. Die Kontrolländerung weiter
unten lag ausschließlich in einer zweiten Kopie.

## MT-I307

Die Probe nimmt die echte Befehlssperre und lässt den ersten Aufruf mit
`-1` zurückkehren. In der Pause fordert die Ereignisschleife entweder den
Abbruch der Task an oder setzt die Bedingung für `until`. Bei Task-Abbruch
wird das Signal erst **nach** dem echten `on_cancel()` vermerkt. Jedes Paar
zeigt die angeforderte Wartezeit in Sekunden und den Signalzustand bei
Eintritt in `wait_complete`. Im letzten Fall verbraucht die erste Scheibe
die Frist von 20 ms. Die Schreibbestätigung zählt in allen Fällen genau einmal.

| Fall | Aufrufe am Kandidaten | Pausen am Kandidaten | Aufrufe in der Kontrolle | Pausen in der Kontrolle | Ergebnis beider Varianten |
|---|---|---|---|---|---|
| Task-Abbruch | (0,05, False), (0,05, True) | 5 ms | (0,05, False) | 5 ms | CancelledError |
| Stopp über until | (0,05, False), (0,05, True) | 5 ms | (0,05, False) | 5 ms | −2 |
| Frist verbraucht | (0,02, False) | 5 ms | (0,02, False) | keine | −1 |

Alle drei Proben waren am Kandidaten rot. Mit der Kontrolländerung bestanden
die drei Proben und die drei Fälle von `TestCmdBlockingSlicedWait`. Die Probe
weist die zusätzliche Warteanforderung nach. Die wirkliche Laufzeit der
nativen Bindung und der Bremsweg wurden hier nicht gemessen.

## Reproduktion

In der Kopie unter `lcnc-gateway/test_r822.py` ablegen und in diesem
Verzeichnis `python3 -m pytest -q -s -o addopts= test_r822.py test_ws_command_worker.py::TestCmdBlockingSlicedWait`
mit der Gateway-Testumgebung aufrufen.

```python
import asyncio
import threading
import time
from unittest.mock import patch
import pytest
import test_ws_command_worker as w

g = w.gateway

@pytest.mark.parametrize('kind', ['cancel', 'until', 'last'])
def test_breath(kind):
    async def body(cmd):
        loop = asyncio.get_running_loop()
        signalled = threading.Event()
        calls, sleeps, writes = [], [], []
        real_run = g._in_write_status
        async def observe(*args, on_cancel=None, **kw):
            def mark():
                on_cancel()
                signalled.set()
            return await real_run(*args, on_cancel=mark, **kw)

        class Clock:
            def __getattr__(self, name):
                return getattr(time, name)
            def sleep(self, dt):
                sleeps.append(dt)
                if kind == 'cancel':
                    loop.call_soon_threadsafe(task.cancel)
                elif kind == 'until':
                    loop.call_soon_threadsafe(signalled.set)
                time.sleep(dt)

        def wait(t):
            calls.append((round(t, 4), signalled.is_set()))
            if len(calls)>1 or kind=='last':
                time.sleep(t)
            return -1
        cmd.wait_complete = wait
        async def holder():
            async with g._get_cmd_lock():
                return await g._cmd_blocking(g.link(),g.op(w.linuxcnc.command.abort),
                    wait=.02 if kind=='last' else 1., written=lambda: writes.append(1),
                    until=signalled.is_set if kind=='until' else None)
        with patch.object(g,'time',Clock()),patch.object(g,'_in_write_status',observe):
            task=asyncio.create_task(holder())
            try:
                result=await task
            except asyncio.CancelledError:
                result='cancelled'
        print(kind,'wait_complete(duration, signal)',calls,'sleep',sleeps,'writes',writes,'rc',result)
        assert writes == [1] and not g._get_cmd_lock().locked()
        assert len(calls)==1 and (kind!='last' or not sleeps)
    w.TestCmdBlockingSlicedWait()._run(body)
```

## Kontrolländerung in _cmd_blocking

```diff
-            time.sleep(_CMD_WAIT_BREATH)
+            left = deadline - time.monotonic()
+            if left <= 0:
+                return -1
+            time.sleep(min(_CMD_WAIT_BREATH, left))
+            if cancel.is_set() or (until is not None and until()):
+                return _RC_WAIT_CANCELLED
```

## Weitere Prüfungen am unveränderten Kandidaten

- 45 Tests und 38 Unterfälle grün mit `test_jog_lease.py`, `TestTheReceiptAnchor`,
  `TestTheDeadline`, `TestTheWriteLink` aus `test_jog_lease_gateway.py` und
  `TestCmdBlockingSlicedWait` aus `test_ws_command_worker.py`.
- 163 Vitest-Fälle grün in `jogLease`, `useGamepad`, `ws/statusValid`,
  `ws/statusStore` und `jogEvidence`.
- Kleiner Typfall in `jog_lease.py`. Nach `s = ShownStatuses()`, `link = object()`
  und `s.sent(1, 1, 3, link)` ergab `s.named(True, 3, link)` den Wert
  `Shown(gen=True, t_poll=1)`. Der bisherige Test speichert nur Nummer 5.
  Die Probe betrifft die Hilfsfunktion und zeigt keine Verlängerung einer laufenden Lease.
