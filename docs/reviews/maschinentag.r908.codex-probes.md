# R908 · Offene Blockfolgen · 31. Dezember 2026

Kopf `9ea2722210d2baea9ea1dfc7e08e304c849d224a`. In `lcnc-gateway` dieses Standes ausführen. Die Probe nutzt die Testbindung des Kopfes mit den Remap-Funktionen. Sie beobachtet die M68-E2-Aufrufe. Sie führt keine Bewegungen und keinen LinuxCNC-Abbruch aus.

## Ergebnisse

- **Kontrolle zur Dreipunktrechnung.** Alle 48 Kombinationen aus Task/Vorschau und Reihenfolge der vier Blöcke bestehen. Das Inkrement dreht um Y und verschiebt den Ursprung. Vor Abschluss bleibt die Elternmatrix gleich. Nach Abschluss stimmt die gesamte Matrix einschließlich Translation mit dem rechts multiplizierten Inkrement überein.
- **MT-I434.** Die drei frühen Ablehnungen jeweils für P2 und P3. Bei `clear=False` erscheint sechsmal eine neue Definition vorzeitig. Bei P2 ist das neue X gleich (0,1,0), bei P3 ist das neue Z gleich (0,1,0). Die noch nötigen Blöcke treffen auf den bereits veränderten Status und der nächste steigt aus. `clear=True` entfernt nach der Ablehnung im Test nur die unvollständige Serie. Dann erscheinen alle sechs Definitionen erst zum vorgesehenen Zeitpunkt mit der richtigen Rotation.
- **MT-I435.** Für einen mit Q2 begonnenen Entwurf von G68.2 und danach Q0,Q1,Q2,Q3 gibt `4b336905` den Status 1 und Ursprung (1,2,0), `9ea27222` den Status 0 und Ursprung (0,0,0). Beide melden für die neue Serie `ok`.
- **Systematisch für G68.4 P2.** 14 mögliche nichtleere, unvollständige Teilmengen × 24 Reihenfolgen im nächsten Anlauf. Bei fortbestehendem Modulzustand erfolgen 24 Veröffentlichungen nach je einem, zwei und drei neuen Blöcken, 168 nach vier und 96 gar nicht. Bei dieser Zählung haben alte und neue Punkte absichtlich dieselben Koordinaten. Das Kriterium ist der erste Statuswechsel. Das sind konstruierte Fälle, keine Schätzung der Häufigkeit auf einer Maschine.

## Probe

```bash
python3 -B - <<'PY'
from test_twp_transform import TestTheRemapsThreePoints as Test
import numpy as np
from itertools import permutations

test = Test()
# Non-commuting P2 increment (90 degrees around Y), plus translation.
turn = ((1,2,3), (0,0,0), (0,0,-1), (0,1,-1))
T = np.array([[0,0,1,1],[0,1,0,2],[-1,0,0,3],[0,0,0,1]])
for task in (0,1):
    for order in permutations(range(4)):
        m = test._machine(task)
        m.orient()
        parent = np.array(m.env["twp_matrix"])
        assert m.points("g684",turn,order[:3]) == "ok"
        assert m.status == 2
        np.testing.assert_array_equal(parent,m.env["twp_matrix"])
        assert m.points("g684",turn,order[3:]) == "ok"
        assert m.status == 1
        np.testing.assert_allclose(parent @ T, m.env["twp_matrix"], atol=1e-12)
print("48/48")

old = ((9,9,9),(0,0,0),(0,1,0),(0,1,1))
for clear in (False, True):
    for name, refused in [("g684","g682"),("g684","g683"),("g682","g684")]:
        for p in (2,3):
            m = test._machine(1)
            if name == "g684":
                assert m.call("g682",x=10,y=20,z=30) == m.call("g53x_core") == "ok"
            was = m.status
            before = m.defined
            if p == 2:
                assert m.points(name,old,(2,3)) == "ok"
            else:
                assert m.call(name,p=3,q=1,j=1) == "ok"
            assert m.call(refused) == "exit"
            assert m.status == was and m.defined == before
            if clear:
                # Discard only the unfinished series after refusal.
                m.env["twp_build_params"] = {}
                m.env["twp_flag"] = [0,"active"] if was == 2 else []
            if p == 2:
                assert m.points(name,test.GOOD,(0,1)) == "ok"
            else:
                assert m.call(name,p=3,q=0,i=1) == "ok"
            first = m.defined - before
            v = m.rotation()[:,0 if p == 2 else 2]
            last = (m.points(name,test.GOOD,(2,3)) if p == 2
                    else m.call(name,p=3,q=1,k=1))
            print(clear,name,refused,p,first,v,last)
            if clear:
                assert first == 0 and last == "ok" and m.defined == before+1
                np.testing.assert_allclose(m.rotation(),np.eye(3))

from unittest.mock import patch, mock_open
import subprocess
# Use the R908 fixture against both versions of remap.py (same transform).
for rev in ("4b336905","9ea27222"):
    src = subprocess.check_output(["git","show",rev+":examples/sim_config/twp/python/remap.py"], text=True)
    with patch("builtins.open", mock_open(read_data=src)):
        m = test._machine(1)
    assert m.points("g682",old,(2,)) == "ok"
    print(rev,m.points("g682",test.GOOD),m.env["twp_flag"],m.status,m.origin())

from itertools import combinations
from collections import Counter

# One task, surviving module state across a break in the command stream.
# The probe does not run a real LinuxCNC abort.
count = Counter()
for size in (1,2,3):
    for part in combinations(range(4),size):
        for order in permutations(range(4)):
            m = test._machine(1)
            assert m.call("g682", x=10, y=20, z=30) == m.call("g53x_core") == "ok"
            assert m.points("g684",test.GOOD,part)=="ok"
            before=m.defined
            for k,q in enumerate(order,1):
                assert m.points("g684",test.GOOD,(q,))=="ok"
                if m.defined != before:
                    count[k]+=1
                    break
            else:
                count[0]+=1
            if part in ((2,), (2,3)) and order == (0,1,2,3):
                print(part,order,m.env["twp_flag"],m.status,m.origin())
print("first publication after (0 = none)",sorted(count.items()))
PY
```
