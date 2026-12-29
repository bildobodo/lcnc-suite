# R892 · Eigener Befehlsprozess, Plan v2

Geprüft am 29. Dezember 2026 gegen `23aaccb5`. Gateway-Pfade relativ zu `lcnc-gateway/`. Der Plan ersetzt v1. Die Proben unten benutzen vorhandene Funktionen und künstliche Zeiten. Es gibt noch keinen Proxy, an dem sich reale Laufzeiten oder die Wiederherstellung messen ließen.

## Q892-1 · Zeitgeber

Die beiden Taktlagen aus [R891](maschinentag.r891.codex-probes.md) sind mit gehaltenem Pegel abgedeckt. In beiden Fällen verstreichen 500 ms ab der letzten wirksamen Flanke, bevor die Antwort kommt. Das setzt dieselbe Verdrahtung und dieselben wirksamen Flanken voraus. [LinuxCNC oneshot](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html) kann auf beide Flanken reagieren. Auch ein Wechsel von hoch auf niedrig wäre bei der Fräse ein neuer Impuls.

Für die Umsetzung von §1 und §6 gehören diese Übergänge zusammen.

- Beginn und letzte Prüfung des taktgesteuerten Sendens gegeneinander ordnen. Während des offenen Aufrufs darf ein E-Stop weiterhin ausschließlich `connected=false` durchstellen. Das gilt ebenso bei verlorenem Bildschirm. Eine laufende HAL-Übertragung hat einen eigenen Zustellweg, eine Gateway-Sperre bestätigt keine Flanke am Pin.
- Vor der Freigabe des Takts Antwort, Nummer und erforderlichen Echonachweis bewerten. Bei Verlust ohne Zwischenflanke vom offenen in den gehaltenen Zustand wechseln. Die Nummer für die Leser darf nie als alt und zugleich frei erscheinen. Einen sofortigen neuen Aufruf und eine verspätet abgearbeitete Nachholflanke gegen eine neue Sperre testen. `call_soon_threadsafe` reiht den Rückruf ein. Für das versprochene „vor dem nächsten Aufruf“ braucht es dessen bestätigte Ausführung oder eine gleichwertige Ordnung, ohne dass die Schleife auf den Schreibthread wartet.
- Messpunkte bleiben der letzte wirksame Impuls, der Abfall von `motion.enable`, das Einrasten und der Stillstand. Besonders die Fälle hoch/niedrig, ein bereits versandter Rahmen und eine liegen gebliebene Nachholflanke prüfen. Siehe `gateway.py:831–851,910–927`, `hal_watchdog.py:318–349`.

## MT892-01 · Ein noch junger Auftrag kann bereits widerrufen sein

Die Probe ergibt für eine echte `LeaseTable` eine Frist von 500 ms. Bei Übergabe nach 480 ms gilt sie noch. Das Kind liest nach 530 ms. Generation und Elternprozess sind unverändert, `not_after` liegt bei 580 ms. Der Start wäre zugelassen, obwohl seine Lease abgelaufen ist. Ein `jog_lease_end` oder Entwaffnen während der Übergabe braucht nicht einmal den Fristablauf. Die Lücke liegt **vor** der Prüfung des Kindes. §3 benennt nur die Lücke danach.

`gw_lane.py:657–677,997–1008` verlangt die lebende Lease, Schreibrecht und die Prüfung jüngerer Stopps. Ein Generationseintrag im Auftrag ändert sich bei einem Widerruf im Elternprozess nicht von selbst. Auch nach Schließen des Elternendes kann ein Auftrag vor EOF eintreffen, wie die [Socketprobe aus R891](maschinentag.r891.codex-probes.md) zeigt.

**Für v3** die letzte unwiderrufliche Übergabe benennen. Beispielsweise erst Bereitschaft des Kindes herstellen, dann am Übergabepunkt die aktuelle Zulassung prüfen und eine einmalige Freigabe erteilen. Die Frist höchstens bis zum frühesten Ende des Rechts setzen. Das Kind braucht für Widerrufe bis zu diesem Punkt eine tatsächlich aktuelle Information. Davor widerrufene Aufträge verwerfen, danach mögliche Wirkung buchen und den Stopp sichern. Gegenprobe mit gepuffertem Start, Lease-Ende, Disarm, neuerem Stopp und Linkwechsel jeweils vor der Freigabe.

## MT892-02 · Ein verworfener Stopp liefert eine gültige Antwort

Ein laufender Jog schuldet einen Stopp. Das Kind wird vor Empfang kurz angehalten, verwirft bei 120 ms den auf 100 ms befristeten Stopp und meldet die Ablehnung korrekt. Kein EOF, kein Protokollbruch, kein Antworttimeout und kein erwartbares Echo. §5 nennt das „nicht gesendet“. Keiner der in §4 genannten Auslöser greift. Bei einer unveränderten Nummer nach fehlgeschlagenem Schreiben besteht dieselbe Lücke. Auf den 500-ms-Puls ist bei rechtzeitiger Rückkehr ebenfalls kein Verlass.

**Für v3** einen geschuldeten, nicht zugestellten Stopp selbst als Auslöser definieren, auch beim Verwerfen vor dem Schreiben. Das gilt über alle Zugänge einschließlich automatischem Jog-Stopp und Maschine Aus. Die vorhandene Unterscheidung zwischen fehlgeschlagenem Stopp, nachweislich beendetem Jog und fremdem Lease-Inhaber erhalten (`gw_lane.py:933–1008`). Den Ausfall vor dem Nachholen einer Flanke setzen.

**Grenze des Tests aus §8.** Ein angehaltenes Kind zwischen zwei Aufträgen erzeugt kein EOF. Bei weiterlaufendem STAT und neueren Bildschirmbildern verlängert `gateway.py:5135–5147` die Lease ohne Schreiber. Die Probe unten zeigt 25 solche Erneuerungen. Soll bereits dieser Stillstand ohne weiteren Auftrag auslösen, braucht es eine überwachte Bereitschaft des untätigen Kindes. Andernfalls den zugesagten Zeitpunkt ausdrücklich auf den ersten geschuldeten Auftrag beziehen. Kind beendet, Kind im Aufruf angehalten und Kind zwischen Aufrufen angehalten getrennt prüfen.

## MT892-03 · Der E-Stop als Grenze für die Freigabe

`waitpid` für das alte Kind und ein nachweislich neuer Auftrag derselben Instanz grenzen die alten Schreibvorgänge ein. Ein erreichtes Echo und `INTERP_IDLE` beweisen für sich keine abgearbeiteten Aufträge. Die lokale LinuxCNC-Quelle unter `~/claude-work/bg/upstream-2.9.4/src/emc/task/` stimmt für beide Dateien per SHA-256 mit dem dortigen `sources.json` im Verzeichnis `upstream-2.9.4` überein.

- [emctask.cc, emcTaskAbort](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L225-L261) setzt IDLE und reiht dabei noch eine Synchronisierung ein. Auch [STATE_ESTOP](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctask.cc#L350-L365) ruft diese Funktion. Das explizite Leeren der gesonderten MDI-Warteschlange steht in [mdi_execute_abort](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L634-L653). Der Aufruf beim externen E-Stop hängt unter anderem von `traj.enabled` ab (Zeilen 3413–3423). Aus IDLE allein folgt kein solcher Nachweis.
- [emctaskmain.cc, Statusbildung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3535-L3565) veröffentlicht das Echo auch bei laufender Arbeit oder Fehler. Für den Gesamtzustand DONE prüft Task zusätzlich die internen Warteschlangen. Die Probe zeigt zwei IDLE-Bilder, die schon `controller_rest_refusal` an `gateway_util.py:7138–7159` zu Recht zurückweist.
- `trip_latch_input` an `gateway_util.py:242–260` liefert ausdrücklich auch ein altes TRUE. Für das Feststellen einer Störung ist das konservativ. Zur Wiederfreigabe wäre ein alter Wert unzureichend.

**Für v3** die eigene geänderte E-Stop-Nummer auf der geprüften Instanz bestätigen. Ein beliebiges späteres Echo beweist den eigenen E-Stop nicht. Auf einem danach aktuellen Bild E-Stop und vollständige Ruhe einschließlich DONE, IDLE und leerer MDI-Warteschlange verlangen. Bei fehlendem Nachweis gesperrt bleiben. Einen frischen Latch-Beleg aus dieser Ausfallphase und die abgeschlossenen Fehlerbuchungen des alten Schreibthreads verlangen, bevor genau die betroffenen Ansprüche freigegeben werden. Auch den Fall prüfen, dass die Verlustmeldung den Ausnahmezweig des alten Aufrufs überholt oder ein zweiter Verlust während der Wiederherstellung eintritt. Eine unklare Laufhistorie bleibt unbestätigt.

## Q892-3 · Warten am eigenen STAT-Kanal

Die [Python-Schnittstelle](https://linuxcnc.org/docs/2.9/html/config/python-interface.html) beschreibt die Rückgabewerte. Die genaue Regel steht in [emcmodule.cc:212–231](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L212-L231). Mit dem ursprünglichen Link im Schreibthread nach Freigabe des Zulassungsbilds explizit neu pollen. `gw_link.py:114–160` lässt beim Freigeben das zuletzt gelesene Bild stehen. Nummer und Status aus einem Bild lesen, `serial_diff` mit vorzeichenbehaftetem 32-Bit-Überlauf verwenden. Bei späterer Nummer liefert die Bindung DONE, bei Gleichheit zählt DONE oder ERROR. Den normalen Wartevertrag getrennt vom Beweis des eigenen Wiederherstellungsbefehls testen.

Bei ausbleibendem aktuellen Bild kein erfundenes Ergebnis. Abbruch und Restfrist bei jedem Blick beachten. Ein nachträglicher Fehler im Warten entfernt keine bestätigte Schreibbuchung. Für `program_open` bleibt die Aussage auf die beobachtete letzte Nummer begrenzt. [Die Bindung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L1202-L1218) sendet CLOSE und OPEN und prüft den Ausgang beider Aufrufe nicht einzeln. Einen Teilerfolg in den Vertragstest aufnehmen.

## Ausgeführte lokale Proben

Im Gateway-Verzeichnis von `23aaccb5` mit Python und `-B`. Die Verlängerungen bilden einen separaten Verlauf mit rechtzeitigen Erneuerungen ab.

```python
from jog_lease import LeaseTable, Shown
from gateway_util import (controller_rest_refusal, serial_diff, serial_reached,
                          trip_latch_input, CONTROLLER_INTERP_IDLE, CONTROLLER_RCS_DONE)
leases = LeaseTable()
lease, why = leases.receive_start("p", 1, object(), 0., Shown(1, 0.))
assert not why
print("lease", lease.deadline, leases.is_live(lease.key, .480),
      leases.is_live(lease.key, .530), "in_time", .530 < .480 + .100)
for i in range(1, 26):
    assert not leases.renew("p", [1], i/10, Shown(i+1, i/10))
print("renewed without writer", lease.renewals, leases.is_live(lease.key, 2.55))
for q, state in [(1,2), (0,2), (0,CONTROLLER_RCS_DONE)]:
    f = dict(echo=42, state=state, interp_state=CONTROLLER_INTERP_IDLE, queued=q)
    print("q, state, refusal", q, state, controller_rest_refusal(f, 42))
print("wrap", serial_diff(-2147483648, 2147483647))
print("advanced", serial_reached(43, 42), 43 == 42)
value, meta = trip_latch_input((dict(trip_latched=True, latch_read=[1.,1.1]), 1.2), 5., .5)
print("latch, stale", value, meta["stale"])
```

```text
lease 0.5 True False in_time True
renewed without writer 25 True
q, state, refusal 1 2 Controller busy — try again
q, state, refusal 0 2 Controller busy — try again
q, state, refusal 0 1 None
wrap 1
advanced True False
latch, stale True True
```
