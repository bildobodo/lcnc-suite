# R760 · Prüfbelege zu 3b-2 A und C · 22. Dezember 2026

Geprüft an `72663b604a7d064694ef0e3a6d07aaa93fb064c6`, Delta ab
`db042c55`, Basis `49dd6f0f`. `git diff --check` ist sauber.
`0af80397..72663b60` ergänzt nur eine Assertion zur Betriebsart in
`test_rfl_spindle_gateway.py`. Alle eigenen Proben liefen offline in
einem temporären Git-Auszug. Die Backend-Tests mit lokalen Sockets
liefen außerhalb der Sandbox mit der Fake-Bindung.

## Bestehende Fälle und frühere Gegenproben

Im Verzeichnis `lcnc-gateway` sind **906 Tests und 847 Untertests** in
89,32 s grün. Dazu kommen **16 bestandene Proben** in 4,12 s. Dafür
den ersten Python-Block aus [R758](maschinentag.r758.codex-probes.md)
mit den beiden in [R759](maschinentag.r759.codex-probes.md) beschriebenen
Anpassungen und den ersten Python-Block aus R759 unverändert verwenden.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_rest_gateway.py test_controller_rest.py test_rfl_guard.py \
  test_admission_fields.py test_stop_order.py test_command_policy.py \
  test_coord_gateway.py test_status_runtime.py test_toolsetter_sync.py \
  test_command_lock.py test_rfl_spindle.py test_rfl_spindle_gateway.py \
  test_write_right.py test_ws_fanout.py test_link_ownership.py
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_codex758.py test_codex759.py -k 'test_758_ or test_759_' -s
```

- Der Stopp stand vor dem ersten Poll und bei der Rechteprüfung an.
  Direkt und als Sequenz kamen jeweils `[1, 0]` ohne AUTO_RUN. Vor EIN
  kam nur `[0]`. Alle drei Stopps antworteten positiv.
- Beim Echo-Wechsel ergab die Probe `43, False, None`. Der Eintrag
  blieb offen. Die zwei Banner-Fälle belegen einen offenen Eintrag bei
  ungeklärter Schreibung und während eines gesunden Folgelaufs.
- Die vorhandenen Berichte unter `~/claude-work/live-tier/` für
  `a757-rfl-spindle-20261222T095757` und `a757-rest-20261222T095916`
  nennen beide `0af80397df666151ca95f7185ffe1b4697c24e66`, PASS und
  `restore.outcome=complete`. Kein eigener VM-, Browser- oder Gate-Lauf.

## MT-I230 · Zwei Threads am gemeinsamen Statuskanal

Als `test_codex760.py` in `lcnc-gateway` ausführen. Die Reihenfolge ist
erzwungen. Die Probe trifft keine Aussage über die Häufigkeit auf der
VM oder eine mechanische Wirkung.

```sh
R760_VIEW=shared "$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_codex760.py -s
R760_VIEW=fixed "$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short test_codex760.py -s
```

Der Auftrag verlangt vorwärts. Das Buch hat diese Richtung nie gesehen.
`GRACE_S=0` macht die Warnung sofort sichtbar. Im ersten vollständigen
Bild stehen Echo 41, Freigabe 1 und Richtung −1. Beim nächsten Poll
stehen Echo 42, Freigabe 0 und weiterhin Richtung −1. Der dritte Poll
meldet die Spindel aus, mit den unten angegebenen Varianten.

`separate` ruft den echten `on_poll` für jedes Bild getrennt auf.
`split` liest im Worker das zweite Bild, während der Hauptthread mit
`g.link().stat.poll()` das ganze Bild durch das dritte ersetzt.
Die beiden Haltepunkte sind direkt nach Entnahme der Freigabe und direkt
vor Entnahme des Spindelfelds. In der Kontrolle `fixed` behält der
Worker den Verweis auf das ursprüngliche Dictionary für diesen Aufruf.
Die Ereignisse und der zweite Thread bleiben aktiv. Das ist eine
Ursachenkontrolle für die Fake-Bindung, kein Vorschlag zum Kopieren
eines nativen Statusobjekts.

| Drittes Bild | Getrennt | Bildwechsel an beiden Haltepunkten | Feste Sicht an beiden Haltepunkten |
| --- | --- | --- | --- |
| Freigabe 0, Echo 42 | offen | `power off` | offen |
| Freigabe 0, Echo 43 | offen | `power off` | offen |
| Freigabe 1, Echo 43 | offen | `power off` | offen |

Mit gemeinsamem Kanal verschwindet die Warnung in allen sechs Fällen.
Mit fester Sicht bleibt sie sechsmal erhalten. Die positive Kontrolle
mit Freigabe 0 und stehender Spindel bereits im Bild der fallenden
Flanke beendet den Eintrag in beiden Läufen korrekt. Ein Vergleich
mit dem eingelesenen Modul `rfl_spindle.py` aus `db042c55` im sonst
gleichen Auszug ergab dieselben sechs Fehlentscheidungen.

```python
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from time import monotonic
import fake_linuxcnc
fake_linuxcnc.install()
import gateway as g
import rfl_spindle as rs
import os

SNAP = os.getenv('R760_VIEW') == 'fixed'
take = g._spindle_image

def image(st, *args):
    if SNAP:
        view = Shared()
        vars(view).update(vars(st))  # same interlock and same immutable dict until the read is done
        st = view
    return take(st, *args)

def frame(power, direction, echo):
    return dict(echo_serial_number=echo, task_mode=1, interp_state=1,
                enabled=power, spindle=({"enabled": direction != 0, "direction": direction},))

class Shared:
    def __init__(self):
        self.image = frame(True,-1,41)
        self.next_image = None
        self.block = False
        self.waiting, self.ready = Event(), Event()
    def poll(self):
        self.image = self.next_image
    def __getattr__(self, name):
        value = self.image[name] if name == "enabled" else None
        if name == self.block:
            self.block = False
            self.waiting.set()
            assert self.ready.wait(3)
        return value if name == "enabled" else self.image[name]

def run(kind, power2=False, echo2=42):
    st, book = Shared(), rs.SpindleBook()
    link = g.Link(st, None, None, None, None, 7)
    with patch.object(g,"_link",link), patch.object(g,"_rfl_spindles",book), \
            patch.object(rs,"GRACE_S",0), ThreadPoolExecutor(1) as worker:
        book.takeover(7)
        rec = book.begin(7, 1, 1000, False)
        book.sent(rec, 41)
        book.leave(rec,"refused")
        def see():
            g._status_runtime.on_poll(st, monotonic())
        worker.submit(see).result()
        assert rec.powered and not rec.seen and book.shown()
        st.next_image = frame(False,0 if kind == "positive" else -1,42)
        st.poll()
        st.next_image = frame(power2,0,echo2)
        st.block = kind
        future = worker.submit(see)
        if kind in ("enabled", "spindle"):
            assert st.waiting.wait(3)
            g.link().stat.poll()
            st.ready.set()
        future.result()
        if kind == "separate":
            g.link().stat.poll()
            worker.submit(see).result()
        return rec.ended, book.shown() is not None

def test_760_power():
    cases = []
    with patch.object(g, "_spindle_image", image):
        assert run("positive") == ("power off", False)
        for power,echo in [(False,42),(False,43),(True,43)]:
            separate = run("separate",power,echo)
            assert separate == (None,True)
            for point in ("enabled","spindle"):
                split = run(point,power,echo)
                print(point,"power2",power,"echo2",echo,"separate",separate,"split",split)
                cases.append(split)
    assert cases == [(None,True)] * 6
```

## Anzeige und Detailtext

Im Verzeichnis `lcnc-webui` mit auflösbaren Abhängigkeiten als
Node-Skript ausführen. Die Probe benutzt die berechneten Werte aus
`App.vue`, die echten Konstanten und `applyClientOverlay`. Sie prüft
den Text und die Handlungsempfehlung ohne DOM. Der Backend-Zustand
`rfl_spindle_open` bleibt während des Wechsels gesetzt.

```js
const ts = require("typescript"), fs = require("node:fs"), assert = require("node:assert/strict");
const {computed, ref} = require("vue");
const source = name => fs.readFileSync("src/"+name, "utf8");
function load(tsSource) {
  const js = ts.transpileModule(tsSource, { compilerOptions: {
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022 }}).outputText;
  const exports = {};
  new Function("require", "exports", js)(require,exports);
  return exports;
}
const app = source("App.vue").split("\n");
const take = (a,b) => app.slice(a-1,b).join("\n");
const {test} = load([
  'import {computed,ref} from "vue";',
  source("lcnc.ts").split("\n").slice(17,19).join("\n"),
  'export function test(applyClientOverlay) {',
  'const st=ref({}), statusFresh=ref(false), armed=ref(false), busy=ref(true), simMode=ref(true);',
  'const safetyTrip=ref(null), safetyChainIncomplete=ref(null), serverShuttingDown=ref(false),',
  ' rflSpindleOpen=ref(true), readerStale=ref(true);',
  take(237,254), 'return null; });', take(1049,1064), take(1443,1450),
  'return {st,statusFresh,rflSpindleOpen,bannerLine}; }'
].join("\n"));
const {st,statusFresh,rflSpindleOpen,bannerLine}=test(load(source("permissions.ts")).applyClientOverlay);
let n=0, stop=0;
for (const fresh of [true,false]) for (const gate of [true,false,undefined])
  for (const d of [1,0,-1,null,undefined]) {
    st.value={permissions:{spindleStop:gate},spindle_direction:d}; statusFresh.value=fresh;
    const want=!!(fresh && gate && (d===1 || d===-1));
    const {key,text,detail}=bannerLine.value;
    assert.equal(key,"spindle-open"); assert.match(detail,/^Run from line requested a spindle start\./);
    assert.equal(text,want?"Spindle may still be running — stop it":"Spindle state unconfirmed — check the spindle");
    assert.equal(detail.includes("press Spindle Stop"),want);
    n++; if (want) stop++;
  }
rflSpindleOpen.value=false;
assert.equal(bannerLine.value.key,"reader-stale");
console.log({n,stop,neutral:n-stop,next:bannerLine.value.key});
```

Ergebnis bei 30 Kombinationen aus Statusfrische, Klasse und Richtung
sind 2 Stoppaufforderungen und 28 neutrale Hinweise. Nach dem Ende
des Eintrags erscheint wieder `reader-stale`. Im bestehenden
`~/claude-work/admission/r760/e2e.log` sind 25 Playwright-Fälle grün.
