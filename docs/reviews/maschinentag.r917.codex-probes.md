# R917 · Nachgeholte Flanken im Heartbeat-Task

Am 1. Januar 2027 gegen `65e5f2dc4d49129823310ff7c6b0d2da17d4f381` geprüft. Die [drei Proben aus R916](maschinentag.r916.codex-probes.md) bestehen jetzt unverändert. Bei der 1-ms-Abtastung sieht das Modell in beiden zuvor roten Zeitfolgen alle elf Flanken und höchstens 68 ms Abstand. Der nach dem Schließen empfangene und zugestellte E-Stop lässt bis zum nächsten regulären Schlag nur `connected=false` hinaus.

## Fünf weitere Kontrollen

Der erste Schlag geht bei 0 ms hinaus. Bei 34 ms ist ein Auftrag offen. Nach dem Schließen arbeitet die Schleife bei 45 ms die Wecksignale ab. Die folgenden Zeiten stammen von der kontrollierten Schleifenuhr. Der Sender protokolliert die im Test als zugestellt behandelten Pegel.

| Fall | Erwartung und Beobachtung nach dem Start |
|---|---|
| Vor dem Aufwachen wieder offen | Keine Flanke bei 45 ms. Nach dem zweiten Schließen aus bei 52 ms und wieder ein bei 86 ms. |
| 50 weitere Aufträge vor dem Aufwachen | Nur eine Flanke bei 45 ms. Der nächste Schlag kommt bei 79 ms. |
| Brücke belegt, kein Aufruf von `decide` | Die Flanke bleibt geschuldet. Bei 68 ms aus und bei 102 ms wieder ein. |
| Nach der Entscheidung sicher verworfen, `over(False)` | Derselbe Verlauf wie bei der belegten Brücke. |
| E-Stop nach Erstellen des Frames vor `decide`, Halt bereits zugestellt | Keine nachgeholte Flanke. Die regulären Schläge bei 68 und 102 ms melden weiterhin `connected=false`. |

## Reproduktion

```bash
py="$PWD/lcnc-gateway/.venv/bin/python"
reviews="$PWD/docs/reviews"
scratch=$(mktemp -d)
git archive 65e5f2dc lcnc-gateway examples/sim_config subroutines scripts install.sh .github/workflows/ci.yml | tar -x -C "$scratch"
cd "$scratch/lcnc-gateway"
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r916.codex-probes.md" | sed '1d;$d' > test_r916_gap.py
sed -n '/^```python$/,/^```$/p' "$reviews/maschinentag.r917.codex-probes.md" | sed '1d;$d' > test_extra_917.py
"$py" -B -m pytest -o addopts= -q -s test_r916_gap.py test_extra_917.py
"$py" -B -m pytest -o addopts= -q test_hal_chain.py test_hb_open_orders.py test_hb_budget.py test_last_screen.py test_hal_hb_gap.py test_estop_receipt.py test_estop_chain_hal.py test_writer_lane.py test_write_right.py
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

async def run(mode):
    loop = asyncio.get_running_loop()
    t0 = time.monotonic()
    now = 0
    clock = lambda: t0 + now/1000.
    life = gateway.HeartbeatLife(3)
    life.sign(t0)
    chain = HalChain(lambda: life.beating)
    seen, edges = [], []
    def send(frame):
        if now == 45 and mode == 'busy':
            return False
        if now == 45 and mode == 'estop':
            chain.hold()
            stop = chain.now()
            assert stop.decide() == {"connected":False}
            stop.over(True)
        msg = frame.decide()
        seen.append((now, msg))
        ok = not (now == 45 and mode == 'drop')
        frame.over(ok if msg else None)
        if ok and msg and 'heartbeat' in msg:
            edges.append((now,msg['heartbeat'],msg['connected']))
        return ok
    async def at(ms):
        nonlocal now
        now = ms
        for _ in range(6):
            await asyncio.sleep(0)
    with patch.object(loop,'time',clock), patch.object(gateway,'time',SimpleNamespace(monotonic=clock,time=time.time)), \
         patch.object(gateway,'_hb_life',life), patch.object(gateway,'_chain',chain), patch.object(gw_state,'_hal_send',send):
        task = asyncio.create_task(gateway._heartbeat_loop())
        try:
            await at(0)
            assert chain.opens(0)
            await at(34)
            assert chain.owed
            chain.closes()
            if mode == 'reopen':
                assert chain.opens(0)
            if mode == 'burst':
                for _ in range(50):
                    assert chain.opens(0)
                    chain.closes()
            await at(45)
            if mode in ('busy','drop','estop','reopen'):
                assert chain.owed
                assert len(edges) == 1
            if mode == 'reopen':
                chain.closes()
            for t in (52,67,68,79,86,102):
                await at(t)
            print(mode,edges)
            expected = {'reopen':52,'burst':45,'drop':68,'busy':68,'estop':68}[mode]
            assert edges[:2]==[(0,True,True),(expected,False,mode!='estop')]
            assert not chain.owed
            assert all(b[0]-a[0]>=33 for a,b in zip(edges,edges[1:]))
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)

def test_r917():
    for mode in ('reopen','burst','drop','busy','estop'):
        asyncio.run(run(mode))
```
