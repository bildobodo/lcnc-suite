# R893 · Einmalige Freigabe und Ende eines Auftrags

Plan v3 als Änderung an v2, Basis `23aaccb5` vom 29. Dezember 2026. Die Probe benutzt die vorhandene `LeaseTable`, zwei lokale Prozesse und eine echte Pipe. Sie gibt die Reihenfolge der Schritte mit einer zweiten Leitung vor. Die Zeiten sind Modellzeiten, keine Latenzmessungen. Die Probe ruft weder LinuxCNC noch HAL auf.

## MT892-01 · Recht beim Nehmen

Ein einziges Byte kann höchstens einer der beiden Leser verbrauchen. Die Gültigkeit des Auftrags kennt der Kernel dabei nicht. Selbst wenn der Schreibthread genau alle 2 ms läuft, reicht diese Reihenfolge aus.

| Zeitpunkt | Vorgang |
| --- | --- |
| 0 ms | Die Lease beginnt. Ihr Ende liegt bei 500 ms. |
| 481 ms | Die letzte Prüfung gelingt. Der Elternprozess legt das Byte in die Pipe. |
| 483 bis 499 ms | Alle neun Nachprüfungen gelingen. |
| 500 ms | Die Lease endet. |
| 500,5 ms | Das Kind nimmt das Byte. Die 100 ms seit Übergabe sind noch lange nicht erreicht. |
| 501 ms | Der Elternprozess findet kein Byte mehr vor. |

Das Kind braucht dazu keine Unterbrechung **nach** dem Lesen. Ein neuerer Stopp, Disarm oder Linkwechsel zwischen zwei Prüfungen führt zum selben Rennen. Das Schließen des Schreibendes entfernt ein eingereihtes Byte ebenfalls nicht. Das zeigen die letzte Probe und die [Semantik von Pipes unter Linux](https://man7.org/linux/man-pages/man7/pipe.7.html). Ein späterer Stopp begrenzt eine mögliche Wirkung, verhindert diesen Start aber nicht.

Für den in A5 beanspruchten Übergabepunkt müssen Nehmen und Widerruf gemeinsam geordnet werden. Eine Möglichkeit ist ein gemeinsamer Zustand je `(gen,n)` mit genau einem Übergang von offen nach genommen oder widerrufen. Der Widerruf muss am auslösenden Ereignis wirksam werden. Die periodische Prüfung kann ergänzend aufräumen. Den absoluten Endzeitpunkt für Nicht-Stopps spätestens beim Nehmen auch im Kind prüfen, begrenzt durch die Lease und die Obergrenze der Freigabe. Ebenso die Elternidentität an dieser Stelle prüfen. Das Signal in der Pipe kann das Kind wecken. Der Übergang muss bei Prozessverlust auflösbar bleiben, ohne dass die Ereignisschleife auf das Kind wartet.

Bezug im Gateway sind `jog_lease.py:55,152–181,203–217`, `gw_lane.py:659–677,999–1008` und `gw_state.py:565–597`. Ein früherer unwiderruflicher Punkt schon beim Erteilen wäre eine andere Zusage als A5.

## MT893-01 · Was „bereit n“ beendet

Nach „bereit n“ kann A2 regulär ablehnen oder eine Ausnahme auslösen. Nach A3 kann der Elternprozess in A4 das Byte nachweislich zurückholen. In beiden Fällen wartet das Kind weiter auf seinem blockierenden Leseaufruf. Ein neuer Auftrag auf dem Socket befreit es daraus nicht. Das nächste Freigabebyte darf nie dem alten Auftrag gehören. Die 50 ms in der Probe zeigen nur die ausbleibende Antwort im Beobachtungsfenster. Das Warten ergibt sich aus dem offenen, leeren Kanal.

- Für diese Fälle einen ausdrücklichen Abschluss vorsehen, etwa ein Ablehnungssignal mit bestätigtem Ende von `n`. Erst danach darf derselbe Schreiber den nächsten Auftrag annehmen. Bei fehlender Bestätigung greift der begrenzte Ausfallweg. Der Rückholversuch selbst darf nicht blockieren, wenn das Kind gerade gewonnen hat.
- Vor A3 abgelehnt oder sicher zurückgenommen bedeutet nachweislich ungesendet. Nach `began` müssen die schon vorgenommenen Buchungen den dazu passenden Fehlerpfad erreichen. Beispiel ist die Zuordnung beim Laden in `gateway.py:9094–9130`. Den Unterschied zwischen Ablehnung vor Beginn und dem Aufräumen nach Beginn zeigt `gw_lane.py:580–603,677–738`.
- Fehlendes Byte oder „genommen n“ beweist keine NML-Schreibung. Falls das Kind unmittelbar danach stirbt, müssen der geschuldete Stopp und die konservative Jog-Buchung erhalten bleiben. Anspruch und Laufbuch bleiben nach v2 §5 `unknown`, bis der jeweilige Nachweis gelingt. `sent` mit der alten Nummer wäre falsch.
- Als Regression nach beiden Abbrucharten auf demselben Kanal sofort einen geschuldeten Stopp folgen lassen. Seine Antwort muss zu seiner Nummer gehören. Den Kindverlust nach dem Nehmen vor dem Aufruf gesondert testen.

## B bis E · Rückmeldung und Wiederherstellung

B schließt die frühere Lücke beim ausdrücklich verworfenen Stopp. „Kein bereit“ fällt bereits in A1 vor A2 an und muss darum unabhängig vom Erreichen von A2 wirken. Die geänderte Zusage für ein zwischen Aufträgen angehaltenes Kind ist eindeutig.

D trennt die eigene E-Stop-Nummer von der normalen Warteregel. In der hiesigen `/usr/share/linuxcnc/linuxcnc.nml:9` steht für `emcCommand` tatsächlich `queue confirm_write serial`. Den Nachweis an die tatsächlich gebundene Konfiguration knüpfen. Die tatsächliche Maschine wurde hier nicht geprüft. D4 verlangt zusätzlich zu `controller_rest_refusal` die exakte Nummer und den E-Stop-Zustand. D5 braucht die frische Latch-Lesung. Damit sind die beiden schwachen Nachweise aus [R892](maschinentag.r892.codex-probes.md) ersetzt.

Für den vorgesehenen Test mit zweitem Verlust muss der abgebrochene Nachweis verworfen werden. Die ungeklärten Ansprüche des ursprünglich ausgefallenen Schreibers bleiben bis zur erfolgreichen Wiederherstellung zugeordnet, auch wenn das erste Ersatzkind zwischendurch stirbt. Die alte Epoche darf keinen neuen Link freigeben. In `gw_start.py:190–205` hat ein unbekannter Anspruch keinen gewöhnlichen Abschlussnachweis. Eine einmal verlorene Zuordnung bliebe dort stehen.

## Ausgeführte Probe

Im Verzeichnis `lcnc-gateway/` an `23aaccb5` mit Python und `-B`. Der Kindprozess meldet nur das Ergebnis des Lesens. Das Schließen seiner Standardeingabe lässt ihn den nächsten Schritt ausführen.

```python
import os, select, subprocess, sys
from jog_lease import LeaseTable, Shown

def readable(fd):
    return bool(select.select([fd], [], [], 0)[0])

def ready():
    r, w = os.pipe()
    program = """
import os, sys
r = int(sys.argv[1])
print('ready', flush=True)
sys.stdin.readline()
token = os.read(r, 1)
print('taken' if token else 'eof', flush=True)
"""
    p = subprocess.Popen([sys.executable, "-IB", "-c", program, str(r)],
                         pass_fds=(r,), stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "ready"
    return r, w, p

def release(p):
    p.stdin.close()

leases = LeaseTable()
lease, why = leases.receive_start("p", 1, object(), 0., Shown(1, 0.))
assert not why
r, w, p = ready()
assert leases.is_live(lease.key, .481)
os.write(w, b"G")
for us in range(483000, 500000, 2000):
    assert leases.is_live(lease.key, us / 1e6)
print("end", lease.deadline, "last check", us / 1e6)
assert not leases.is_live(lease.key, .5005)
release(p)
print("child at 500.5 ms", p.stdout.readline().strip())
print("parent at 501 ms, byte available", readable(r))
os.close(w)
os.close(r)
assert p.wait(2) == 0

for mode in ["refused", "reclaimed", "closed"]:
    r, w, p = ready()
    if mode != "refused":
        os.write(w, b"G")
    if mode == "reclaimed":
        assert os.read(r, 1) == b"G"
    if mode == "closed":
        os.close(w)
    release(p)
    if mode != "closed":
        print(mode, "no response before EOF", not select.select([p.stdout], [], [], .05)[0])
        os.close(w)
    print(mode, p.stdout.readline().strip())
    os.close(r)
    assert p.wait(2) == 0
```

```text
end 0.5 last check 0.499
child at 500.5 ms taken
parent at 501 ms, byte available False
refused no response before EOF True
refused eof
reclaimed no response before EOF True
reclaimed eof
closed taken
```
