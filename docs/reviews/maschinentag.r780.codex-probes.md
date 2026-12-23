# R780 · Gegenproben für das Modell in Plan v3

Stand `b81d67a5887b8572d4cd250b3dc6a6dee6169b76`. Geprüft sind
die Schnittstellen, die der Plan weiterverwenden will. Die Reihenfolge
der Aufrufe ist vorgegeben. Die Versuche messen keine Netzlaufzeit und
setzen keinen gebauten Stand von 5a oder 5b voraus.

## A · Tatsächliche Store-Regel

In `lcnc-gateway/` ausführen. Pro Fall ein eigener Store im temporären
Verzeichnis. Die Bezeichnungen WS und HTTP benennen die Herkunft der
modellierten Aufträge. Beide Pfade verwenden dieselbe Verbindung als
`writer` (`gateway.py:11447–11449,22636,22651–22653`). Die WS-Aufträge
laufen nacheinander (`:11166–11197`). Der HTTP-Pfad nimmt an dieser
Ordnung nicht teil. Die Ablehnung im vierten Fall ist über den echten
`admit`-Einstieg vorgegeben. Die Werte und Revisionen kommen aus dem Store.

```sh
python3 -B - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from settings_store import SettingsStore, Stale
from features import features_of

with TemporaryDirectory() as folder:
    path = Path(folder)
    def start(name):
        s = SettingsStore(path / name, lambda: 'review.ini')
        assert s.save_section('probe', {'fastFr': 200, 'diameterHint': 0},
                              writer='A', base_rev=0) == 1
        return s

    def put(base, feed, size=0, who='A', admit=None):
        try:
            return s.save_section('probe', {'fastFr': feed, 'diameterHint': size},
                                  writer=who, base_rev=base, admit=admit)
        except Stale as e:
            return ('stale', e.rev, e.data)
        except PermissionError:
            return 'refused'

    def deny():
        raise PermissionError('Not armed — press Arm')

    s = start('serial')
    print('WS, WS', put(1, 300), put(1, 400), s.load_section('probe'))
    s = start('opposite')
    print('WS, older HTTP', put(1, 400), put(1, 300), s.load_section('probe'))
    s = start('control')
    print('different writer', put(1, 400), put(1, 300, who='B'))
    s = start('refusal')
    print('answer delayed', put(1, 800, admit=deny), put(1, 800, 16),
          s.load_section('probe'))
    s = start('conflict')
    print('B, A1, A2', put(1, 50, who='B'), put(1, 50), put(2, 60),
          s.load_section('probe'))
    try:
        s.save_section('features', {'probing': False}, writer='A', base_rev=0)
    except ValueError as e:
        print('features partial', e)
    print('features full', s.save_section('features', features_of({'probing': False}),
                                          writer='A', base_rev=0))
PY
```

```text
WS, WS 2 3 {'fastFr': 400, 'diameterHint': 0}
WS, older HTTP 2 3 {'fastFr': 300, 'diameterHint': 0}
different writer 2 ('stale', 2, {'fastFr': 400, 'diameterHint': 0})
answer delayed refused 2 {'fastFr': 800, 'diameterHint': 16}
B, A1, A2 2 ('stale', 2, {'fastFr': 50, 'diameterHint': 0}) 3 {'fastFr': 60, 'diameterHint': 0}
features partial Features: toolsetter missing — reload the page
features full 1
```

- Beide Schreibaufträge von A nennen dieselbe Basis 1. Der zweite
  wird zugelassen, auch wenn er die ältere Eingabe transportiert.
  Von B käme bei derselben Basis ein Konflikt.
- Ein zweiter Auftrag, der vor Kenntnis der Absage aus allen offenen
  Feldern gebildet wurde, kann die abgelehnte 800 mitnehmen.
- Beim letzten Probe-Fall speichert B die 50. A1 mit 50 auf Basis 1
  erhält eine Absage. Wendet A schon vor deren Auswertung die
  Revision 2 auf die vorher eingegebene 60 an, akzeptiert der Store
  die 60. Dieser Fall trennt Anzeige und Versandfreigabe.
- Ein erstes Speichern von Features erfordert die vollständige Sektion.

## B · G30, Pflichtfelder und Zuordnung der Antworten

In `lcnc-webui/src/` mit installierten Projektabhängigkeiten ausführen.
Die G30-Funktion bekommt zuerst die ursprüngliche Basis, dann eine neue
mit verändertem Y. Die zweite Variante modelliert das Behalten der
gesamten alten Eingabe mit der neu gelesenen Basis. Bei der Feldprobe
soll A2 nur den Durchmesser speichern. Die heutige Buchungsfunktion
erfährt allein den Sektionsnamen und die Auftragsnummer.

```sh
node <<'JS'
const src = `
import "./testGlobals"
import * as d from "./defaults"
import * as f from "./fieldState"
import {savePayload,contextChanged} from "./g30Form"
import {toolsetterSetup,TOOLSETTER_FALLBACK} from "./toolsetterSetup"
const old={X:10,Y:15,Z:-20}, edit={...old,X:12}, fresh={...old,Y:25}
const axes=Object.keys(old)
console.log("G30 original",JSON.stringify(savePayload(edit,old,axes)))
console.log("G30 rebased",JSON.stringify(savePayload(edit,fresh,axes)))
const ctx={units:"mm",kinsType:0,epoch:1}
console.log("epoch change",contextChanged(ctx,{...ctx,epoch:2}))
const saved={fastFeed:200,traverseFeed:300,maxZTravel:2,retractDist:1,spindleZeroHeight:10}
console.log("missing",toolsetterSetup(saved).missing)
console.log("merged",toolsetterSetup({...TOOLSETTER_FALLBACK,...saved}).ok)
d.initServerDefaults({toolsetter:saved},true,{toolsetter:1})
console.log("raw X",d.confirmedSection("toolsetter").touchX,"with fallback",d.loadToolsetterDefaults().touchX)
const states=()=>f.fieldStates("probe",{fastFr:800,diameterHint:16},{fastFr:200,diameterHint:0})
f.noteFieldsEdited("probe",["fastFr"])
f.noteFieldsSent("probe","A1")
f.noteFieldsReply("A1",{ok:false,error:"refused"})
console.log("refusal",states().fastFr)
f.noteFieldsEdited("probe",["diameterHint"])
f.noteFieldsSent("probe","A2")
f.noteFieldsReply("A2",{ok:true})
console.log("after ok on another field",states().fastFr)
console.log("macroBar",d.isProtectedSection("macroBar"),d.actsWhenConfirmed("macroBar"))
console.log("simulation",d.isProtectedSection("simulation"),d.actsWhenConfirmed("simulation"))
`
const code=require("esbuild").buildSync({stdin:{contents:src,loader:"ts",resolveDir:process.cwd()},
    format:"cjs",platform:"node",bundle:true,packages:"external",write:false,
    define:{"import.meta":"{}"}}).outputFiles[0].text
new Function("require",code)(require)
JS
```

```text
G30 original {"values":{"X":12},"based_on":{"X":10,"Y":15,"Z":-20}}
G30 rebased {"values":{"X":12,"Y":15},"based_on":{"X":10,"Y":25,"Z":-20}}
epoch change true
missing [ 'touchX', 'touchY', 'touchZ', 'slowFeed' ]
merged true
raw X undefined with fallback 0
refusal refused
after ok on another field draft
macroBar false false
simulation false true
```

Der neue G30-Auftrag enthielte Y=15 und würde Y=25 als Basis angeben.
Die fehlenden Werkzeugsetzerwerte würden durch Beimischen der Vorgaben
zu gültigen Nullen. Die Absage an Fast Feed verliert beim Erfolg von A2
ihre Kennzeichnung. Das sind gezielte Gegenfälle für die Übernahme
der heutigen Hilfsfunktionen. Es wurden keine Befehle an eine Maschine
geschickt.
