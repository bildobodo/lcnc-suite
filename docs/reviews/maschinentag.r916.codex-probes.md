# R916 · Die Flanke zwischen zwei Aufträgen

Geprüft am 1. Januar 2027 an `f0e010b30891e4933a53afd34dbdb25d608f14ff` und zum Vergleich an `ad0a015b325d2c0d21047854c17a7de5afaa242f`.

## MT-I445 · Zwei Pegelwechsel innerhalb eines Servotakts

Die Probe führt `gateway._heartbeat_loop`, `HeartbeatLife`, `HalChain` und die eingereihten Rückrufe aus. Die Schleifenuhr ist kontrolliert. Der Sender zeichnet nach `decide()` alle Nachrichten auf und meldet erfolgreiche Zustellung. Er simuliert weder Paketverlust noch eine Verzögerung auf dem Socket. Das Modell liest den letzten Pegel bei 0,5 ms und danach jede Millisekunde. In beiden Simulationsprofilen beträgt `SERVO_PERIOD` 1.000.000 ns. Die Datei `examples/sim_config/hallib/lcnc_webui.hal:28–39` bindet den Pin an den Servothread und setzt die Breite auf 0,5 s, nachtriggerbar auf beiden Flanken.

Nach der ersten steigenden Flanke folgen zehn gleiche Abschnitte von 68 ms. Der Auftrag öffnet jeweils bei +32 ms. Der Schlag bei +34 ms trifft ihn offen. Der Versuch variiert nur das Schließen und die Reihenfolge der dann bereiten Aufgaben.

| Reihenfolge am Kopf | Erste Pegel nach dem Start | Pegelmeldungen inkl. Start | Vom Modell erkannte Flanken inkl. Start | Größte beobachtete Lücke bis 680,5 ms |
|---|---|---:|---:|---:|
| Genügend Abstand | 55 ms aus, 68 ms ein | 21 | 21 | 55 ms |
| Nachholen vor dem regulären Schlag | 67,20 ms aus, 67,45 ms ein | 21 | 1 | 680 ms |
| Regulärer Schlag vor dem Nachholen | 68 ms aus, anschließend im selben Schleifendurchlauf wieder ein | 21 | 1 | 680 ms |

Im letzten Fall ist die Aufgabe des regulären Schlags bereits bereit, wenn `closes()` den Rückruf einreiht. Beide Aufrufe laufen nach dem Ende des Auftrags. Der reguläre Schlag hat die Lücke also bereits gefüllt. In der umgekehrten Reihenfolge beträgt der Abstand 0,25 ms. In beiden Fällen ist beim nächsten Abtasten der Ausgangspegel wiederhergestellt. Die True-Meldungen liegen höchstens 68 ms auseinander. Der Watchdog zählt sie nach dem Setzen des Pins (`hal_watchdog.py:331–333`). Ob der Servothread den Zwischenpegel gesehen hat, geht daraus nicht hervor.

Am Vorgänger erreichen in allen drei Abläufen 11 Pegelmeldungen den Sender. Das Modell erkennt alle 11, die größte Lücke beträgt 68 ms. Das ist ein Vergleich genau dieser Reihenfolgen. Er sagt nichts über die Häufigkeit auf der VM oder über die von Claude gemessenen Ausfälle bei anderen Takten aus.

## MT-I446 · E-Stop zwischen Einreihen und Ausführen

Beim Schlag nach 34 ms ist ein Auftrag offen. Bei 40 ms schließt er. Noch bevor der eingereihte Rückruf ausgeführt wird, ruft die Probe `_estop_holds_hal('receipt')` auf. Die erste Nachricht mit `connected=false` kommt an. Die zweite Nachricht stammt vom Rückruf, der nächste reguläre Schlag ist noch nicht fällig.

```text
 0 ms   heartbeat=True, connected=True
34 ms                   connected=True
40 ms                   connected=False
40 ms   heartbeat=False, connected=False
```

Die fallende Flanke ist zusätzlich. Die Freigabe bleibt unten. Die Kontrollen mit E-Stop vor dem Schließen, verlorenem Schreiber, beendetem Bildschirm und erneut offenem Auftrag zeigen bis zum Ende der Probe keine zusätzliche Flanke.

## Reproduktion

Aus dem Review-Arbeitsbaum mit der Gateway-Testumgebung und lokalen asyncio-Sockets ausführen. Die Probe nutzt die Fake-Bindung. Drei Tests bestehen am Vorgänger und scheitern am Kopf.

```bash
py="$PWD/lcnc-gateway/.venv/bin/python"
proof="$PWD/docs/reviews/maschinentag.r916.codex-probes.md"
for head in ad0a015b f0e010b3; do
    scratch=$(mktemp -d)
    git archive "$head" lcnc-gateway examples/sim_config subroutines scripts install.sh .github/workflows/ci.yml | tar -x -C "$scratch"
    sed -n '/^```python$/,/^```$/p' "$proof" | sed '1d;$d' > "$scratch/lcnc-gateway/test_r916_gap.py"
    (cd "$scratch/lcnc-gateway" && "$py" -B -m pytest -o addopts= -q --tb=short -s test_r916_gap.py)
done
```

```python
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch
import fake_linuxcnc
fake_linuxcnc.install()
import gateway, gw_state
from hal_chain import HalChain

async def turns():
    for _ in range(4):
        await asyncio.sleep(0)

async def check(kind):
    loop = asyncio.get_running_loop()
    t0 = time.monotonic()
    ms = 0
    clock = lambda: t0 + ms / 1000
    life = gateway.HeartbeatLife(3)
    life.sign(t0)
    chain = HalChain(lambda: life.beating)
    frames = []
    def send(frame):
        pins = frame.decide()
        if pins is not None:
            frames.append((ms, pins))
            if 'heartbeat' in pins and 0 < ms < 70:
                print('sent', ms, 'scheduled' if asyncio.current_task() is task else 'callback', pins)
        frame.over(pins is not None)
        return pins is not None
    with patch.object(loop, 'time', clock), patch.object(gateway, 'time', SimpleNamespace(monotonic=clock, time=time.time)), \
            patch.object(gateway, '_hb_life', life), patch.object(gateway, '_chain', chain), \
            patch.object(gw_state, '_hal_send', send):
        task = asyncio.create_task(gateway._heartbeat_loop())
        try:
            await turns()
            assert frames == [(0, {'heartbeat': True, 'connected': True})]
            if kind in ('before_tick', 'after_tick', 'free'):
                for i in range(10):
                    ms = i*68 + 32
                    assert chain.opens(0.)
                    ms = i*68 + 34
                    await turns()
                    assert frames[-1] == (ms, {'connected': True})
                    if kind == 'after_tick':
                        ms = i*68 + 68
                        await asyncio.sleep(0)
                        await asyncio.sleep(0)  # normal task ready, has not run yet
                    else:
                        ms = i*68 + (55 if kind == 'free' else 67.2)
                    chain.closes()
                    await turns()
                    ms = i*68 + (67.45 if kind == 'before_tick' else 68)
                    await turns()
            else:
                assert chain.opens(0.)
                ms = 34
                await turns()
                ms = 40
                if kind == 'held_first':
                    gateway._estop_holds_hal('receipt')
                chain.closes()
                if kind == 'held_after':
                    gateway._estop_holds_hal('receipt')
                elif kind == 'lost':
                    chain.lose('writer gone')
                elif kind == 'gone':
                    life.beating = False
                elif kind == 'next':
                    assert chain.opens(0.)
                await turns()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    return frames

def test_estop_after_request():
    for kind in ('held_first', 'lost', 'gone', 'next', 'held_after'):
        frames = asyncio.run(check(kind))
        print(kind, frames)
        assert not any('heartbeat' in p for t,p in frames if t > 0)

def sample(kind):
    frames = asyncio.run(check(kind))
    changes = [(t,p['heartbeat']) for t,p in frames if 'heartbeat' in p]
    value = False
    edges = []
    for tick in range(681):
        level = [v for t,v in changes if t <= tick + .5][-1]
        if level != value:
            edges.append(tick + .5)
            value = level
    print(kind, 'sent', len(changes), 'first', changes[:5], 'sampled', edges)
    return max(b-a for a,b in zip(edges, edges[1:] + [680.5]))

def test_owed_then_tick():
    assert sample('free') < 500
    assert sample('before_tick') < 500

def test_tick_then_owed():
    assert sample('after_tick') < 500
```
