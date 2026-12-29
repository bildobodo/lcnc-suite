# R894 · Freigabe, Widerruf und Buchung

Plan v2 mit v3 und v4, Basis `23aaccb5`, 29. Dezember 2026. Die Pfade im Gateway sind relativ zu `lcnc-gateway/`. Geprüft wurden die Planregeln, der vorhandene Code und die Versuchsanordnung in `~/claude-work/perf-step/`. Der Versuch unten verwendet eine echte Pipe, einen lokalen Kindprozess, die vorhandene `LeaseTable`, `gw_link` mit Testbindung und `LoadedProgram`. Das Kind protokolliert nur die Entscheidung. Keine LinuxCNC-Schreibung und keine Laufzeitmessung.

## MT892-01 · Wann der Widerruf sichtbar wird

**Geschlossen ist die absolute Zeitgrenze.** Das Kind prüft die Frist erst nach dem Lesen. Selbst wenn die Freigabe damit aus der Pipe verschwindet, liefert das Kind bei abgelaufener Lease „spät“. Die spätere Verlängerung der Lease ändert diese Freigabe nicht.

**Offen bleibt die Reihenfolge am Ereignis.** A4 schreibt zuerst den neuen Zustand und liest anschließend unter der kleinen Sperre zurück. Das Kind nimmt diese Sperre nicht. Zwischen beiden Schritten darf es lesen. Das gilt auch ohne jede Wartezeit im Quelltext. Insbesondere ist der Linkwechsel für andere Leser bereits sichtbar.

| Schritt | Beobachtung |
| --- | --- |
| 1 | Die Freigabe des alten Links liegt gültig in der Pipe. |
| 2 | `_revoke_link` setzt `_link = None`. `current_link()` liest dies bereits ohne `_link_lock`. |
| 3 | Während `_link_changed()` läuft, nimmt das Kind die Freigabe. Nummer, Uhr und Elternprozess passen. |
| 4 | Erst nach Verlassen von `_link_lock` soll A4 zurücklesen. Die Pipe ist leer. |

Das ist die Reihenfolge in `gw_link.py:257–265,384–440`. Die Probe hält den Ablauf mit einem Beobachter in `_link_changed` genau an dieser Stelle an. Bei der Lease wird die gleiche Reihenfolge zwischen `LeaseTable.end` und dem geplanten Rücklesen vorgegeben. Das Nehmen liegt **vor dem Rückholversuch, aber nach dem sichtbaren Widerruf**. Die Restlücke A8 beginnt erst nach dem Nehmen.

Die 60 000 Versuche sind damit vereinbar. `race4.py:86` speichert den Ereigniszeitpunkt nach `w.recheck()`. Die Auswertung in Zeilen 94–99 nimmt diesen späteren Zeitpunkt als Grenze. `child4.py:18–27` setzt den Zeitstempel nach dem Lesen. Das prüft, ob eine abgeschlossene Rücknahme noch überholt wird. Die Reihenfolge in Schritt 2 und 3 bleibt dabei unbeobachtet.

**Vorschlag für A4.** Bei einem entziehenden Ereignis unter derselben kleinen Sperre wie A3 gegen den bevorstehenden Zustand entscheiden, die passende Freigabe zurückholen oder als bereits genommen feststellen und erst dann die Änderung sichtbar machen. Beim Linkwechsel diesen kurzen Schritt innerhalb von `_link_lock` vor der Publikation vorsehen. Die kleine Sperre bleibt die zuletzt genommene. Benachrichtigungen und Warten gehören außerhalb. Für die Prüfung von einem fremden Thread müssen das Recht und die weiteren Bezüge des offenen Auftrags feststehen. `gw_state.py:415,575–593` liest heute das Recht des jeweiligen Ausführungskontexts. Der Ereignisthread darf dafür nicht sein eigenes Recht einsetzen.

Als Gegenprobe an jedem entziehenden Setzer das Kind erst nach der ersten von außen sichtbaren Änderung laufen lassen. Es darf keine alte Freigabe mehr bekommen. Ein reiner Quelltest auf den Aufruf von `recheck()` erkennt die falsche Reihenfolge nicht.

## MT893-01 · Abschluss nach „bereit“

A1 und A7 schließen den Befund. Das Kind wartet auch auf dem Socket. Wird ein Auftrag abgelehnt oder die Freigabe zurückgeholt, kann das Kind „verwirf n“ annehmen. Ein nachfolgender Stopp darf bereits geschickt werden, seine Freigabe verlangt aber erst „verworfen n“ und „bereit n+1“. `race4.py:11–19,32–49` und `child4.py:13–33` bilden diese Reihenfolge im Versuch ab. Im Bau die vorgesehene Prüfung von Nummer und Generation auch für das zurückgelesene Paket beibehalten.

## MT894-01 · Ablehnung nach Beginn und vor jeder Freigabe

A2 hat `began` ausgeführt, dann erlischt etwa das Recht oder der Link wechselt. A3 lehnt noch vor dem Schreiben des Pakets ab. Es gibt weder eine zurückgelesene Freigabe noch „spät n“. Die Tabellenzeile „abgelehnt vor began“ ist hier ebenfalls nicht anwendbar. A7 räumt den Auftrag des Kindes auf, während im Gateway bereits ein Vorgang begonnen wurde.

- `gw_lane.py:580–603,677–738` unterscheidet die frühe Ablehnung vom Fehlerpfad samt `raised`. Die neue Zeile muss jeden **nach erfolgreichem Beginn bewiesen unterbliebenen Versand** einschließen, auch die letzte Ablehnung oder einen nachweislich ausgebliebenen Pipe-Schreibvorgang. Dafür die vorgesehene Unterklasse von `_NotSent` und den Fehlerpfad genau einmal verwenden.
- `gateway.py:9094–9138` setzt bei `_NotSent` über `open_failed` den Wert `opened=False`. Ohne diesen Aufruf bliebe `None`. `gateway_util.py:561–601,646–706` lässt dann die Beobachtung entscheiden. Die Probe gibt danach denselben Pfad vor. Nur bei `None` wird er irrtümlich als eigener Ladevorgang übernommen. Das ist der Unterschied, den der fehlende Tabellenfall absichern muss.
- Ein Verlust **vor** jeder Freigabe ist ebenfalls beweisbar ungesendet. „Pipe leer“ bedeutet erst nach einem belegten Hinausgeben und ohne nachgewiesene Rücknahme eine mögliche Wirkung. Unzustellbare geschuldete Stopps lösen B unabhängig von dieser Buchung aus. Bei möglicher Wirkung ohne Bestätigung bleibt es bei `unknown`. Eine neue Nummer ohne den in C verlangten Echonachweis genügt nicht.
- Für den Bau den Widerruf direkt zwischen `open_begins` und A3 einfügen, danach denselben Pfad von außen zeigen. Kein eigener Ladevorgang, kein offener Auftrag beim Kind und der folgende Stopp erreicht seine eigene Nummer.

## Weitere Prüfpunkte

B bis E bleiben in der vorgesehenen Richtung tragfähig. Bei der Zuordnung von „Maschine Aus“ beachten, dass `machine_off` in `command_policy.py:2031–2032` außerhalb von `STOP_COMMANDS` steht und in `gateway.py:7833–7847` ein Schreibrecht verlangt. Den Ausfallweg B für diesen Stopp ausdrücklich testen und seine bisherige Zulassung erhalten. Für die Wiederherstellung stehen in der lokalen `/usr/share/linuxcnc/linuxcnc.nml:9` die geforderten Optionen. Im Betrieb zählt wie in D die tatsächlich gebundene Konfiguration.

## Ausgeführte Probe

Aus `lcnc-gateway/` an `23aaccb5` mit Python und `-B`. Die Standardeingabe steuert nur die Reihenfolge im Versuch. Die beiden ersten Fälle unterscheiden sich ausschließlich darin, auf welcher Seite des Rückholversuchs das Kind läuft. Der Beobachter im Linktest und der stumme Trace leben nur im Prüfprozess.

```python
import os, struct, subprocess, sys, time
import fake_linuxcnc
sys.modules["linuxcnc"] = fake_linuxcnc.build_module()
import gw_link
from jog_lease import LeaseTable, Shown
from gateway_util import LoadedProgram

child = """
import os, sys, time, struct
fd, parent = map(int, sys.argv[1:])
print("ready", flush=True)
sys.stdin.readline()
try:
    g, n, until = struct.unpack("=IId", os.read(fd, 16))
except BlockingIOError:
    print("empty")
else:
    assert (g,n) == (1,1) and os.getppid()==parent
    print("taken" if time.monotonic() < until else "late")
"""
def recheck():
    try:
        assert len(os.read(r, 16)) == 16
        return "back"
    except BlockingIOError:
        return "gone"

for case in ("before", "after", "expired"):
    r, w = os.pipe()
    os.set_blocking(r, False)
    p = subprocess.Popen([sys.executable, "-IB", "-c", child, str(r), str(os.getpid())],
                         pass_fds=(r,), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ready"
    t = time.monotonic()
    table = LeaseTable()
    began = t - .495 if case == "expired" else t
    lease, why = table.receive_start("p", 1, object(), began, Shown(1, began))
    assert not why
    until = min(t+.1, lease.deadline)
    assert os.write(w, struct.pack("=IId", 1, 1, until)) == 16
    if case == "expired":
        time.sleep(.01)
    else:
        table.end(lease.key)
    assert not table.is_live(lease.key, time.monotonic())
    if case == "before":
        result = recheck()
    p.stdin.close()
    answer = p.stdout.readline().strip()
    if case != "before":
        result = recheck()
    print(case, answer, result)
    assert p.wait(2) == 0
    os.close(r)
    os.close(w)

# A4: inspect the interval after _link was changed, before recheck.
r, w = os.pipe()
os.set_blocking(r, False)
p = subprocess.Popen([sys.executable, "-IB", "-c", child, str(r), str(os.getpid())],
                     pass_fds=(r,), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
assert p.stdout.readline().strip() == "ready"
from types import SimpleNamespace
gw_link._link = SimpleNamespace(seq=1)
gw_link._trace.emit = lambda *args, **kwargs: None
def observe_link_change():
    assert gw_link.current_link() is None
    p.stdin.close()
    print("link already absent, child", p.stdout.readline().strip())
gw_link._link_tells(observe_link_change)
os.write(w, struct.pack("=IId", 1, 1, time.monotonic()+.1))
gw_link._revoke_link("test")
print("after link lock", recheck())
assert p.wait(2) == 0
os.close(r)
os.close(w)

for outcome in (None, False):
    pg = LoadedProgram()
    path = "/example.ngc"
    pg.request_load(path, 1., gen=12, names={path:path})
    pg.open_answered(12, outcome, 1.1)
    pg.update_resolved(path, path, True, 1.2)
    print("opened", outcome, "loaded", pg.loaded, "own", pg.loaded_own)
```

```text
before empty back
after taken gone
expired late gone
link already absent, child taken
after link lock gone
opened None loaded /example.ngc own True
opened False loaded None own False
```
