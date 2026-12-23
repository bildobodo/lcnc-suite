# R781 · Speicherbasis während einer offenen Sendung und G30

Stand `b81d67a5887b8572d4cd250b3dc6a6dee6169b76`. Beide Proben laufen
in `lcnc-gateway/`. Die Reihenfolgen sind vorgegeben. Die erste Probe
spielt eine Regel des Plans am echten Store durch. Die zweite benutzt
die Fake-Bindung aus `test_g30.py` und den echten Gateway-Handler.
Es gibt noch keine Implementierung von v4.

## A · Eingang eines neuen Werts zwischen Senden und Antwort

A übergibt beim Ausblenden den Durchmesser 16. Der Store schreibt r2.
Die HTTP-Antwort wird modellhaft erst nach Rückkehr der Seite und den
folgenden WS-Bildern ausgewertet. Der zweite Tab B setzt den Vorschub
auf 300. A sieht 300, weil der Vorschub bis hierhin unberührt war.
A tippt 400. Wahlweise ändert B den Vorschub erneut. Jetzt erhält A
das `ok(2)`. Der Versuch benutzt nur die relevanten Probe-Felder.
Bei **jedem** Speichern ist die Basis gleich der aktuellen Revision.
Die heutige Ausnahme für denselben Schreiber ist damit unerheblich.
Die Reihenfolge der WS-Bilder bleibt erhalten. Die HTTP-Antwort läuft
unabhängig davon (`gateway.py:22615–22666`, `settings_reconcile.py:17–37`).

```sh
python3 -B - <<'PY'
from tempfile import TemporaryDirectory
from pathlib import Path
from settings_store import SettingsStore

with TemporaryDirectory() as td:
    def store(name):
        global s
        s = SettingsStore(Path(td) / name, lambda: "review.ini")
        return put("A", 0, fastFr=200, diameterHint=0)

    def put(who, base, **patch):
        view = s.view_for(None)
        assert view["revs"]["probe"] == base
        data = {**view["settings"].get("probe", {}), **patch}
        r = s.save_section("probe", data, writer=who, base_rev=base)
        assert r == base + 1
        return r, s.view_for(None)["settings"]["probe"]

    for back in (False, True):
        store(str(back))
        ok, sent = put("A", 1, diameterHint=16)   # HTTP reply delayed
        latest, image = put("B", ok, fastFr=300)
        seen, edit = image["fastFr"], 400          # edit in A at r3
        if back:
            latest, image = put("B", latest, fastFr=200)
        # Deliver ok(2). Apply 5a §4 to the latest image.
        now = image["fastFr"]
        print("edit on", seen, "sent", sent["fastFr"], "latest", latest, now,
              "conflict vs seen", now != seen, "vs sent", now != sent["fastFr"])
        if now == sent["fastFr"]:
            print("A2", put("A", latest, fastFr=edit))

    store("push")
    ok, sent = put("A", 1, fastFr=300)
    _, first = put("B", ok, fastFr=400)            # first delivered image >= r2
    _, last = put("B", 3, fastFr=300)
    print("match before ok(2): first", first == sent, "last", last == sent)
PY
```

```text
edit on 300 sent 200 latest 3 300 conflict vs seen False vs sent True
edit on 300 sent 200 latest 4 200 conflict vs seen True vs sent False
A2 (5, {'fastFr': 400, 'diameterHint': 16})
match before ok(2): first False last True
```

Ohne zweite Änderung durch B verwirft §4 die 400, obwohl A bereits auf
der 300 gearbeitet hat. Mit der Rückkehr auf 200 lässt §4 die 400 durch.
A benutzt für A2 die strikte Basis 4 und erhält Revision 5. Erst der
Vergleich mit den beim Tippen sichtbaren 300 erkennt beide Fälle richtig.

Im letzten Fall sendet A selbst 300. Das erste vor der HTTP-Antwort
gesehene Bild ab r2 zeigt bereits 400, das nächste 300. Dass ein Bild
ausgelassen wird, ist bei der Zusammenfassung durch den Statuslauf
vorgesehen. §7 lässt den Auftrag beim ersten abweichenden Bild erlöschen.
Mit dem letzten Bild allein ist dieser Fall von einer durchgehend
passenden Folge nicht mehr zu unterscheiden.

## B · Übernahme der ganzen Position und Schreiben einzelner Achsen

Python aus der Projektumgebung verwenden. Der Pfad unten verweist auf
die hier verwendete Umgebung. Ein eigener Eventloop mit periodischem
Weckruf lässt die Thread-Antworten auch in der Sandbox ablaufen.
Die Trace-Dateien und die Parameterdatei liegen in temporären Verzeichnissen.

```sh
/home/cnc/lcnc-suite/lcnc-gateway/.venv/bin/python -Bu - <<'PY'
import lcnc_trace, tempfile
tmp = tempfile.TemporaryDirectory()
lcnc_trace.init("probe", log_dir=tmp.name)
from test_g30 import _G30Case, gateway, current
from conftest import _DirectCall
import link_fixture
link_fixture.RESTS = True
gateway._read_ini_config = link_fixture.speeds_unbounded(gateway._read_ini_config)
gateway._stop_limits = link_fixture.stop_limits_unbounded(gateway._stop_limits)
gateway._message_source = link_fixture.source()
gateway._nml_connectable = lambda: False
gateway._write_right.set(_DirectCall())
import asyncio, test_g30
loop = asyncio.new_event_loop()
def beat():
    loop.call_later(.02, beat)
beat()
test_g30._run = loop.run_until_complete
for whole in (False, True):
    case = _G30Case()
    try:
        case.setUp()
        old = case.stored()
        current().stat.position = (120.,0.,-26.275,0.,0.,0.,0.,0.,0.)
        c = case.send({'cmd':'capture_g30'})
        assert c['ok'] and c['values'] == old, c
        p = c['current']
        assert p == {**old, 'X':120.}, p
        changes = {k:v for k,v in p.items() if v != old[k]}
        case.task.params[5182] = 25.
        case.task.calls.clear()
        r = case.send({'cmd':'set_g30','based_on':old, 'values':p if whole else changes})
        print('all' if whole else 'changed', case.task.names(), r['ok'],
              r.get('error','-'), 'X,Y:', r['values']['X'],r['values']['Y'])
    finally:
        case.doCleanups()
loop.close()
tmp.cleanup()
PY
```

Fachliche Ausgabe ohne Start- und Speicherbereinigungsmeldungen

```text
changed ['synch', 'mdi', 'synch'] True - X,Y: 120.0 25.0
all ['synch'] False G30 changed meanwhile — reload X,Y: 100.0 25.0
```

Bei der Aufnahme ist ausschließlich X verschieden. Die erste Variante
entspricht für diese Zahlen `savePayload` in `g30Form.ts:24–35`. Die zweite
stellt alle aufgenommenen Achsen zur Prüfung. In beiden Aufträgen nennt
`based_on` alle Achsen. Nach der Aufnahme wechselt Y im Testinterpreter
von 0 auf 25. Die erste Variante ist beim **Tippen nur von X** erwünscht.
Für eine als Ganzes geltende Aufnahme bestätigt sie eine Position, die
so nie aufgenommen wurde. Die zweite Variante dient als Kontrolle für
die Konflikterkennung vor dem ersten MDI.
