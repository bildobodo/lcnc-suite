# R762 · Prüfbelege zu 3b-2 A und C · 22. Dezember 2026

Kopf `e7c0d79d43627f76bce42678fca50280046f2826`, Delta ab
`76c70938`, Basis `49dd6f0f`. `git diff --check` über das Gesamtpaket
ist sauber. Temporärer Git-Auszug, Fake-Bindung, lokale Sockets.
Die Python-Läufe nutzten außerhalb der Sandbox die Testumgebung aus
[R760](maschinentag.r760.codex-probes.md). Die neue UI-Probe lief
mit Node und Vue ohne DOM. Ich habe weder Maschine noch VM bedient.

## MT-I231 und Regressionen

In `lcnc-gateway` die 15 Dateien wie in R760 ausführen. **911 Tests
und 862 Untertests** bestanden in 98,24 s. Für die Gegenproben gelten
die Anpassungen aus [R761](maschinentag.r761.codex-probes.md).
Beide R761-Dateien blieben unverändert.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_wire761.py test_lastpage761.py test_codex758.py test_codex759.py test_codex760.py
```

Alle **21 Tests** bestanden in 11,84 s. Ohne Zusatzblick und mit
Zusatzblick registrierte die Fake-Bindung beim WebSocket-Abbruch
schon vor der Rückkehr `[1, 0]`, Auftrag `done`, kein AUTO_RUN. Die
Wiederverbindung fügte nichts hinzu. Die Socket-Probe lässt den
gemeldeten Lauf nach AUS absichtlich stehen. Der Hinweis blieb
erhalten. Beim direkten Handler quittiert die Fake-Bindung AUS mit
Stillstand. Nach der nächsten Beobachtung endete dort der Hinweis.
Die Tests belegen Aufrufe und gemeldete Zustände.

Der vorhandene Backend-Bericht `~/gate-tmp/bk-c762a/report.json` und
beide VM-Berichte unter `~/claude-work/live-tier/` nennen diesen Kopf
und PASS. `a757-rfl-spindle-20261222T105711` enthält sieben Fälle,
`a757-rest-20261222T105829` acht. Beide melden
`restore.outcome=complete`. Der letzte Bildschirm ist durch die
lokale WebSocket-Probe abgedeckt.

## MT-I232 · Fehlgeschlagenes AUS bei gleichzeitig unvollständiger Sicherheitskette

Als `lcnc-gateway/test_pair762.py` speichern. Die Probe übernimmt
die Startwege und den simulierten Fehler aus `test_the_stop_fails`.
Den zweiten Zustand erzeugt sie mit der Gateway-Auswertung für
einen fehlenden Watchdog nach dessen Anlaufzeit. Sie kombiniert
beide im echten Statusformat. Sie simuliert keinen HAL-Ausfall.

```python
from pathlib import Path
import json
import test_rfl_spindle_gateway as h
g = h.gateway
CONTROLLER_RESTS = True

class TestBoth(h._Spin):
    def test_both(self):
        for way in self.each():
            self.refuse_auto()
            real = self.cmd.spindle
            def spindle(d, *args):
                if d == h.OFF:
                    self.sent.append(d)
                    raise RuntimeError("OFF failed")
                real(d, *args)
            self.cmd.spindle = spindle
            self.go(way, after=2*self.GRACE)
            assert self.sent == [h.FWD,h.OFF] and self.st.spindle == h.RUNS
            assert self.book.shown() and not self.book.stopping()
            why = g._controller_gate_refusal("spindleStop", False)
            reason = g.evaluate_safety_chain(grace_expired=True, watchdog_connected=False,
                reader_fresh=True, trip_latched_present=True)
            msg = h.ws_fanout.build_status_envelope(
                status_data={"spindle_direction":self.st.spindle[0]["direction"],
                             "permissions":{"spindleStop":why is None}},
                errors=[], clients_list=[], armed=False,
                safety_chain=reason, rfl_spindle_open=self.book.shown())
            print("PAIR", way, why, msg)
            assert reason and why is None
            Path(way+".json").write_text(json.dumps(msg))
```

Als `lcnc-gateway/pair762.cjs` speichern. Der Ausschnitt liest die
zwei Felder aus dem Status und wertet die relevanten berechneten
Werte des geprüften `App.vue` aus. Die erste Kontrolle entfernt nur
das Spindelfeld, die zweite nur den Fehler der Sicherheitskette.

```js
const fs=require("node:fs"), ts=require("typescript"), assert=require("node:assert/strict");
const src=(name,a,b)=>fs.readFileSync("src/"+name,"utf8").split("\n").slice(a-1,b).join("\n");
const app=(a,b)=>src("App.vue",a,b);
const body=[
  'import {computed,ref} from "vue";',src("lcnc.ts",18,19),
  'const safetyTrip=ref(null), safetyTripReasonLabel=ref("trip"), serverShuttingDown=ref(false);',
  'const safetyChainIncomplete=ref(null), rflSpindleOpen=ref(false), readerStale=ref(true);',
  'const st=ref(pair.data), statusFresh=ref(true), armed=ref(false), busy=ref(false), simMode=ref(false);',
  app(237,254),'return null; });',app(1049,1064),app(1443,1450),
  'function read(msg){',src("ws/statusStore.ts",870,874),
  'return [rflSpindleOpen.value, bannerLine.value.key, bannerLine.value.text, bannerLine.value.detail];}',
  'const before=read({...pair,rfl_spindle_open:null}), both=read(pair);',
  'assert.equal(before[0],false); assert.equal(both[0],true); assert.equal(both[1],"safety-chain");',
  'assert.deepEqual(before.slice(1),both.slice(1));',
  'const clear=read({...pair,safety_chain_incomplete:null});',
  'assert.equal(clear[1],"spindle-open"); assert.match(clear[2], /stop it/);',
  'console.log(both,clear.slice(0,3));'
].join("\n");
function run(source,...args) {
  const exports={};
  const js=ts.transpileModule(source,{compilerOptions:{
    module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
  new Function("require","exports","assert","pair","applyClientOverlay",js)(require,exports,assert,...args);
  return exports;
}
const overlay=run(fs.readFileSync("src/permissions.ts","utf8")).applyClientOverlay;
for (const file of process.argv.slice(2)) run(body,JSON.parse(fs.readFileSync(file,"utf8")),overlay);
```

```sh
# aus lcnc-gateway, mit PY wie oben
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s test_pair762.py
cd ../lcnc-webui
NODE_PATH=/home/cnc/lcnc-suite-3b2c/lcnc-webui/node_modules \
  node ../lcnc-gateway/pair762.cjs ../lcnc-gateway/{direct,sequence}.json
```

Auf beiden Wegen meldet die Bindung nach dem Fehler weiterhin
Richtung 1 und die Klasse `spindleStop` ist offen. Das Paket enthält
`rfl_spindle_open={direction:1,speed:1000}` und
`safety_chain_incomplete`. In beiden Fällen ist der Schlüssel
`safety-chain`. Text und Detail sind bytegleich zur Kontrolle ohne
Spindelfeld. Erst die zweite Kontrolle liefert `spindle-open` und
„Spindle may still be running — stop it“. Die Gleichheitsprüfung
dokumentiert den Fehler am alten Stand. Ein Regressionstest sollte bei
gleichzeitigen Zuständen die Sichtbarkeit beider Anliegen verlangen.

## Ausnahme zwischen Buchung und Aufruf

In `lcnc-gateway` als `test_fault762.py` speichern. Der Fehler sitzt
an der ersten `_note_write`-Stelle nach `on_began`.

```python
from unittest.mock import patch
import test_rfl_spindle_gateway as h
g = h.gateway
CONTROLLER_RESTS = True

class TestBeforeBinding(h._Spin):
    def test_booked_without_call(self):
        for way in self.each():
            real = g._note_write
            def fail():
                if any(r.state == "begun" for r in self.book._s.records):
                    raise RuntimeError("fault just after began")
                real()
            with patch.object(g, "_note_write", fail):
                out = self.go(way, after=2*self.GRACE)
            rec, = self.book._s.records
            print("FAULT", way, out, self.sent, rec.state, rec.job, self.book.shown())
            assert out["ok"] is False and not self.sent
            assert (rec.state, rec.job) == ("unclear", "declined")
            assert self.book.shown() and not self.book.stopping()
```

Direkt und als Sequenz blieb `sent=[]`. Der Versuch meldete einen
Fehler. Der Eintrag stand nach zwei Testfristen auf `unclear`,
der Auftrag auf `declined` und der Hinweis war vorhanden.

## Jog-Stopp und seine Buchung

Als `test_jdelay762.py` speichern. Nur die Rückkehr des geschriebenen
Jog-Stopps wird um 200 ms verzögert. Die alte und die neue Testfunktion
laufen gegen dasselbe Produkt an `e7c0d79d`.

```python
import time
import test_write_right as w
CONTROLLER_RESTS = True

class TestDelay(w.TestAJogWhoseWriteMayHaveGoneOut):
    def setUp(self):
        super().setUp()
        real = self.cmd.jog
        def delayed(*a):
            real(*a)
            if a[0] == w.JS:
                time.sleep(0.2)
        self.cmd.jog = delayed
```

```sh
git -C /home/cnc/lcnc-suite show 76c70938:lcnc-gateway/test_write_right.py > old_write_762.py
sed 's/import test_write_right as w/import old_write_762 as w/' test_jdelay762.py > test_old762.py
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_fault762.py test_jdelay762.py test_old762.py
```

In der alten Fassung scheiterten alle sechs Jog-Untertests mit noch
belegtem `_active_jogs`. Alle sechs der neuen Fassung und beide Fälle
der Ausnahmeprobe bestanden. Gesamtergebnis einschließlich der
absichtlich roten Kontrolle in 4,95 s.
