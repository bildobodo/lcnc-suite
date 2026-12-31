# R907 · Gegenproben zur Dreipunktdefinition · 31. Dezember 2026

Kopf `4b336905e8d20d99aafe1548ca180b8d84271456`. Im Verzeichnis `lcnc-gateway` dieses Standes mit Python und NumPy ausführen. Keine Verbindung zu einer Maschine. Die Probe ergänzt die vorhandene Testumgebung um die Originalfunktionen `g53x_core`, `reset_twp_params` und die beiden Matrixkonverter. Der Kopf steht senkrecht, die Gelenklösung ist vorgegeben. Der Ersatz für HAL und `execute` zeichnet die Statuswechsel auf. Er fährt weder Achsen noch emuliert er einen Interpreterabbruch.

## Beobachtungen

- **MT-I431.** Bei `init=False` läuft der unveränderte Code. Für beide Werte von `task` sind nach dem Ausrichten E2 gleich 2 und `twp_flag == [0, 'active']`. Die erste Q0-Zeile scheitert in `remap.py:2294` mit `IndexError: list assignment index out of range`.
- **MT-I432.** Bei `init=True` wird nur im Speicher der Beginn der neuen Serie ermöglicht. Die neue Ablehnung ergibt bei Q3 `exit`. E2 bleibt 2, die Matrix hat jetzt den Ursprung (0, 0, 0), der Posestempel ist leer. Ein gültiger Neuversuch landet bei (1, 2, 0). Mit `keep=True` verwirft der Fehlerpfad zusätzlich nur den Entwurf. Der Ursprung bleibt (10, 20, 30), der Stempel 0 und der Neuversuch landet bei (11, 22, 30). Beide Zweige liefern dieselben Ursprünge. Die beiden Ersetzungen sind Kontrollen und kein Produktpatch.
- **MT-I433.** Wieder unveränderter Code. Die zweite Vorschaufolge veröffentlicht bereits bei Q0 eine Definition und endet bei Q1 mit `exit`. Für sich allein wird sie bei Q3 korrekt fertig.
- **Q907-2.** P3 weist auf diesem Rechner die orthogonalen Vektoren (1, 1, 0) und (1, −1, 0) zurück. Der numerische Rest hängt vom Skalarprodukt der NumPy-Installation ab. Die Verschiebung um Y1 ändert bei gleichem IJK die X-Richtung von (1, 0, 0) auf (0,7071, −0,7071, 0). Die P2-Normale wechselt mit R90 von (0, −0,7071, 0,7071) auf (0,7071, 0, 0,7071).
- **Kontrollen.** Eine neue G68.2-P2-Definition für jede der 24 Q-Reihenfolgen in beiden Zweigen veröffentlicht genau einmal. Bei 5.000 Dreiecken betrug die größte absolute Abweichung eines Eintrags von der Einheitsmatrix bei der Multiplikation mit der Transponierten 7,8e−16 und die der Determinante von 1 höchstens 6,7e−16.

## Probe

```bash
python3 -B - <<'PY'
import ast
import traceback
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from test_twp_transform import TestTheRemapsThreePoints, twp_file

path = Path(twp_file).with_name("remap.py")
tree = ast.parse(path.read_text())
tree.body = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name in {
    "g53x_core", "reset_twp_params", "_clear_pose_stamp", "matrix_to_point", "point_to_matrix"}]

class Machine:
    remap_level = 0
    def __init__(self, task):
        self.task = task
        self.status = 0
        self.writes = []
    def execute(self, line, *args):
        if line.startswith("M68 E2 Q"):
            self.status = int(line[-1])
            self.writes.append(line)
    def get_value(self, pin):
        return self.status == 2 if pin == "active" else self.status >= 1
    def set_p(self, *args):
        pass

def create(task, init=False, keep=False):
    me = Machine(task)
    case = TestTheRemapsThreePoints()
    env = case._commands()
    env.update(hal=me, twp_is_defined="defined", twp_is_active="active",
               kins_pre_rotation="pr", kins_primary_rotation="p", kins_secondary_rotation="s",
               _g92_rotary_nonzero=lambda _:False, reserved_rows_dirty=lambda _: {},
               get_current_work_offset=lambda _: (1, [0,0,0]), get_machine_a=lambda _:0,
               kins_calc_jnt_angles=lambda *_:[(0,0)], calc_optimal_joint_move=lambda *_:(0,0),
               kins_calc_pre_rot=lambda *_:0, kins_calc_tool_transformation=lambda _,p,*a:p,
               joint_letter_primary="C", joint_letter_secondary="B",
               lineno=lambda:0, get_current_rotary_positions=lambda _:(0,0))
    exec(compile(tree, str(path), "exec"), env)
    if init:
        # Change only the start of the P2 series behind G53.x in this copy.
        src = path.read_text().split("def g684(", 1)[1]
        src = src.replace("if not twp_flag:", "if not twp_flag or twp_flag == [0, 'active']:", 1)
        if keep:
            src = src.replace("if axes is None:\n                reset_twp_params(self)",
                              "if axes is None:\n                twp_flag, twp_build_params = [0, 'active'], {}")
        exec(compile("def g684(" + src, str(path), "exec"), env)
    def call(name, **words):
        b = SimpleNamespace()
        for k in "pqxyzijkr":
            setattr(b, k+"_flag", k in words)
            setattr(b, k+"_number", words.get(k,0))
        me.blocks = [b]
        g = env[name](me)
        while True:
            try:
                if next(g)=="exit": return "exit"
            except StopIteration as stop:
                return stop.value
    return me, env, call, case.errors

def series(call, name, xyz, r=0):
    for q,(x,y,z) in enumerate(xyz):
        res = call(name, p=2, q=q, x=x, y=y, z=z, r=r if q==0 else 0)
        if res != "ok": break
    return q, res

good = [(1,2,0),(0,0,0),(2,0,0),(1,1,0)]
bad = [(1,2,0),(0,0,0),(2,0,0),(4,0,0)]
for task in (0,1):
    for init,keep in ((False,False),(True,False),(True,True)):
        me,e,call,errors = create(task, init, keep)
        assert call("g682",p=0,x=10,y=20,z=30) == "ok"
        assert call("g53x_core") == "ok"
        print("task",task,"init",init,"keep",keep,"status",me.status,"flag",e["twp_flag"])
        if not init:
            try: series(call,"g684",good)
            except IndexError as exc:
                print(traceback.extract_tb(exc.__traceback__)[-1],str(exc))
            continue
        print("bad",series(call,"g684",bad),errors,"E2",me.writes,"preview",e["_preview_twp_state"],
              "origin",np.asarray(e["twp_matrix"])[:3,3],"pose",e["twp_pose_a"])
        print("retry",series(call,"g684",good),"origin",np.asarray(e["twp_matrix"])[:3,3])

me,e,call,errors = create(0)
print("old", series(call, "g682",good))
print("overwrite",series(call,"g682",[(1,2,0),(2,0,0),(4,0,0),(3,1,0)]),errors,me.writes)
me,e,call,errors = create(0)
print("fresh",series(call,"g682",[(1,2,0),(2,0,0),(4,0,0),(3,1,0)]),errors,me.writes)

for origin, x, z in [((0,0,0),(1,1,0),(1,-1,0)),((0,0,0),(1,0,0),(0,0,1)),((0,1,0),(1,0,0),(0,0,1))]:
    me,e,call,errors = create(0)
    print("P3",origin,x,z,call("g682",p=3,q=0,x=origin[0],y=origin[1],z=origin[2],i=x[0],j=x[1],k=x[2]),
          call("g682",p=3,q=1,i=z[0],j=z[1],k=z[2]), errors, np.asarray(e["twp_matrix"])[:3,0])
for r in (0,90):
    me,e,call,errors=create(0)
    print("R",r,series(call,"g682",[(0,0,0),(0,0,0),(1,0,0),(0,1,1)],r), np.asarray(e["twp_matrix"])[:3,2])
from twp_transform import plane_axes_from_points
for val in (1e-7,1.1e-6):
    print("y",val,plane_axes_from_points((0,0,0),(1,0,0),(1,val,0)))

from itertools import permutations
rng=np.random.default_rng(907)
pts=rng.uniform(-200,200,(5000,3,3))
axes=np.array([e["plane_axes_from_points"](*t) for t in pts])
print("max orth",np.max(np.abs(axes @ axes.transpose(0,2,1)-np.eye(3))),"max det",np.max(np.abs(np.linalg.det(axes)-1)))
for task in (0,1):
    for order in permutations(range(4)):
        me,e,call,errors=create(task)
        for q in order:
            x,y,z=good[q]
            assert call("g682", p=2,q=q,x=x,y=y,z=z)=="ok"
        assert me.writes==["M68 E2 Q1"]
        np.testing.assert_allclose(e["twp_matrix"][:3,:3],np.eye(3))
print("48/48")
PY
```
