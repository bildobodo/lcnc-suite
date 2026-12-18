# R716 · Gegenproben zu Abschiedsmeldungen

18. Dezember 2026 · `fix/replay-unload-beacons` · `5a57c73a`

## Vorhandene Tests

Mit dem Python des Gateway-venv vom Wurzelverzeichnis des Produktstands
aus liefen 199 Tests erfolgreich, darunter die 47 aus `test_http_paths.py`.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short scripts/test_select/test_http_paths.py scripts/test_select/test_replay.py scripts/test_select/test_firefox.py
```

Die Browserberichte in `~/claude-work/beacon/run2-20261218T201449/`
habe ich gelesen. `summary` nennt den sauberen Kopf und Build rc 0.
`green.log` enthält 10 erfolgreiche Durchgänge, `red.log` die beiden
erwarteten Fehlschläge ohne Markierung. `httpRecord.orig` und
`lcnc-webui/e2e/httpRecord.ts` haben beide SHA-256
`e6517ba595cd165025e4bd689d0c5d23a7fee8674f1c968b33e3f2be3e5d6f25`.
Kein eigener Browser- oder Gate-Lauf.

## Zusammentreffen mit den früheren Deckungsregeln

Im selben Worktree unter `scripts/test_select/` mit `python3 -B -`
ausgeführt. Der Block baut synthetische Protokolle mit den vorhandenen
Testhilfen. Er prüft, dass der vollständige Replay dieselben Befunde
liefert wie die HTTP-Prüfung. Er misst keine Häufigkeit in Chromium.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from test_http_paths import Rec, N1, N2, KEY, RUN
from test_replay import Mock, attempt, write, replay
import json

path = "/telemetry"
q = ["e2e_beacon"]
def contact(r, mark, rid=None, method="POST", keys=q, **kw):
    return r.contact(path, rid, method=method, qkeys=keys, beacon=mark, served=None if kw.get("closed") else "fallback", **kw)
def late(keys=q, method="POST"):
    return Rec().closing(1, beacons=[N1]).req("a",path,method=method,qkeys=keys,t=2)
def probe(label, r):
    with TemporaryDirectory() as d:
        out = r.judge(Path(d))
        m = Mock()
        for _, row in r.mock:
            m.lines.append({**row, "t":m.tick()})
        logs, events = write(Path(d), [m], [attempt(KEY,title="a test")])
        lines = [json.loads(x) for x in events.read_text().splitlines()]
        lines[0].update(port=4500,workerIndex=0)
        events.write_text("".join(json.dumps(x)+"\n" for x in lines))
        result = replay.check(logs,events,RUN,[],Path(d)/"http",[])
        assert result["findings"] == out["findings"], result["findings"]
    print(label, result["verdict"], out["idless_covered_by_beacon_marks"],
          out["idless_covered_by_closing_requests"], out["classes"])
mark = N1 + ".1"
r = Rec().pageclosing(1,[N1]).req("a",path,method="POST",qkeys=q,t=2).act("a","catch-all")
probe("routed_and_idless", contact(contact(r,mark,"req:a").end("a"),mark))
probe("late_foreign",contact(late(), N2+".1"))
probe("late_zero",contact(late(), N1+".0"))
probe("late_get",contact(late(method="GET"), mark, method="GET"))
probe("late_unmarked", contact(late(keys=[]),None,keys=[]))
probe("late_spare", contact(contact(late(),mark),N2+".1"))
probe("late_closed",contact(late(),None,closed=True,status=None))
probe("closed_no_value",contact(Rec().pageclosing(1,[N1]),None,closed=True,status=None))
probe("nonce_dashes",contact(Rec().pageclosing(1,["-"*36]),"-"*36+".1"))
probe("mark_suffix",contact(Rec().pageclosing(1,[N1]),mark+"\n"))
probe("no_nonce_or_request",contact(Rec().pageclosing(1,[]),None,keys=[]))
probe("single",contact(Rec().pageclosing(1,[N1]),mark))
probe("double",contact(contact(Rec().pageclosing(1,[N1]),mark),mark))
```

Die Spalten zeigen Fall, Urteil von `replay.check`, Anzahl über
Beacons gedeckter Kontakte, Anzahl über die alte Schlussregel gedeckter
Kontakte und die Klassen der Request-Zeilen.

```text
routed_and_idless PASS 1 0 {'fallback': 1}
late_foreign PASS 0 1 {'closing': 1}
late_zero PASS 0 1 {'closing': 1}
late_get PASS 0 1 {'closing': 1}
late_unmarked PASS 0 1 {'closing': 1}
late_spare PASS 1 1 {'closing': 1}
late_closed PASS 0 1 {'closing': 1}
closed_no_value FAIL 0 0 {}
nonce_dashes PASS 1 0 {}
mark_suffix PASS 1 0 {}
no_nonce_or_request FAIL 0 0 {}
single PASS 1 0 {}
double FAIL 1 0 {}
```

- `routed_and_idless` hat zwei Mock-Kontakte mit exakt derselben
  Marke. Einer hat die Request-ID des Catch-all, der andere keine.
- `late_foreign`, `late_zero` und `late_get` reproduzieren drei
  Gegenfälle des Pakets mit einer zusätzlichen späten Request-Zeile.
  `late_spare` hat eine einzige späte Request-Zeile und zwei verschiedene
  Marken. Nur eine gehört zum Versuch.
- `late_unmarked` zeigt die bestehende Deckung eines unmarkierten
  POST, sobald es dazu eine ungeroutete Schlusszeile gibt.
  `no_nonce_or_request` zeigt die Gegenrichtung ohne diese Zeile.
- `late_closed` und `closed_no_value` bilden die Ausgabeform des
  Mocks beim Verbindungsabbruch vor Antwortende nach. Der Query-Schlüssel
  ist da, das Feld `beacon` fehlt.
- `nonce_dashes` verwendet 36 Bindestriche, `mark_suffix` ein zusätzliches
  Zeilenende. Beide Formen sind mit dem Generator unvereinbar.
- `single` und `double` sind die positiven und negativen Kontrollen für
  den reinen Fall ohne Request-ID.
