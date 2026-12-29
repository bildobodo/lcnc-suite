# R891 · Plan v1 für einen eigenen LinuxCNC-Befehlsprozess

Stand `23aaccb5` vom 29. Dezember 2026. Pfade ohne Verzeichnis beziehen sich auf `lcnc-gateway/`. Die folgenden Proben verwenden nur Zeitrechnung, die bestehende reine Funktion `controller_done` und ein lokales Socketpaar. Der geplante Proxy existiert noch nicht. Keine Zeitmessung an der Maschine oder VM.

## MT891-01 · Was der Heartbeat zwischen zwei Takten übersieht

Bei 30 Hz (`gateway.py:280,857–927`) genügen ideale Takte. Annahme für den Vergleich ist eine letzte am HAL-Pin wirksame Flanke bei 0 ms und anschließend im bisherigen blockierenden Sendefall keine weitere Flanke bis zur Rückkehr. Im Plan läuft der Takt weiter und prüft den jeweils noch offenen Aufruf.

| Start und Dauer in ms | Ablauf bisher in diesem Beispiel | Sicht des geplanten Takts |
| --- | --- | --- |
| 5 + 522 | 500 liegt vor Rückkehr bei 527 | Bei 500 erst 495 alt. Frist 505. Bei 533⅓ ist der Aufruf weg. |
| 25 + 490 | 500 liegt vor Rückkehr bei 515 | Selbst bei Prüfung am Ende unter 500 ms ab Start. |
| 5 + 1100 | 500 | Erstmals überfällig bei 533⅓. Die Flanke bei 500 hat die Rückfallebene bereits bis etwa 1000 verlängert. |

Der erste Fall widerlegt die Behauptung zum 522-ms-Ausreißer für eine zulässige Taktlage. Der zweite trennt die Wahl des Fristbeginns vom Abtastfehler. Der dritte wird relevant, wenn der direkte Weg ausfällt, etwa wenn die Gateway-Schleife nach dem Takt bei 500 stehen bleibt. Die Werte beschreiben mögliche Abläufe, keine Rekonstruktion der historischen Messung.

- `gateway.py:831–851,911–927` und `hal_bridge.py:402–453` zeigen den Unterschied zwischen Sendeversuch und wirksamer Pinänderung. Die Brücke kann auch `False` oder `None` liefern. Die Sim benutzt `examples/sim_config/hallib/lcnc_webui.hal:95–114`. Im lokalen Fräsenstand `~/claude-work/machine-config/milling-machine` an `7c0f71f` gehen `connected`, Puls und Latch getrennt an `estop-logic` (`lcnc_webui.hal:16–41`, `cia402.hal:72,84,465–468`). Die tatsächlich geladene Verdrahtung bleibt zu prüfen.
- Ein zugestelltes `connected=false` nimmt direkt die Freigabe. Das Latch sieht nur den Puls. Bei hohem Pin startet selbst das Absenken auf FALSE die 500 ms erneut, weil beide Flanken nachtriggern. Siehe [oneshot](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html) und [estop_latch](https://linuxcnc.org/docs/2.9/html/man/man9/estop_latch.9.html). Empfang, Abfall von `motion.enable`, Einrasten und Stillstand separat erfassen.
- Die absolute Frist vor der Übergabe setzen. Beim Beenden jedes Aufrufs einschließlich Fehler und Abbruch sowie beim Takt denselben Auslösezustand prüfen und vor dem Löschen festhalten. Eine späte Antwort oder der nächste Aufruf darf ihn nicht aufheben. Für die bisherige Rückfallebene bietet sich an, während eines offenen Sendeaufrufs keine neue Flanke zu erzeugen, den letzten Pegel zu halten und den direkten Abschaltweg jederzeit zuzulassen. Dabei laufende HAL-Sendungen, unmittelbar aufeinanderfolgende Aufrufe und verspätetes Wiederanlaufen mitprüfen. Soll der Takt weiter Flanken liefern, braucht die Gleichwertigkeit eine unabhängig wirksame Frist am Empfänger oder eine ausdrücklich neu entschiedene Grenze.

## MT891-02 · Ein lebendes Kind kann unerreichbar sein

`gw_lane.py:740–782` sieht den Abbruch erst wieder, wenn die Scheibe zurückkehrt. Das Warten auf das Ende des Threads schützt die Befehlssperre. Steht das Kind nach dem Empfang von `wait_complete(0.05)` still, gibt es weder EOF noch einen offenen Sendeaufruf. Die Seite lebt, der Heartbeat schlägt, Abort und Jog-Stopp warten ohne zeitliche Grenze.

Für jedes Senden und Empfangen eine begrenzte Transportwartezeit vorsehen, auch für jede einzelne Scheibe. Beliebig viele rechtzeitige `-1` innerhalb des fachlichen Wartebudgets sind kein Schreiberausfall. Ausbleibende Antwort, Protokollbruch und unerwartetes Ende des aktiven Kindes auch zwischen Aufträgen müssen den HAL-Ausfallweg erreichen, ohne auf die Sperre zu warten. Einen laufenden Abbruch vor der ersten weiteren Scheibe prüfen. Die Sperre allein wegen Zeitablaufs freizugeben erlaubt parallele Schreiber.

`HeartbeatLife` (`gateway_util.py:263–313`) verwaltet Bildschirmzeichen. Es kann bei frischen Zeichen nach dem Latch-Nachweis wieder schlagen und kennt auch den Fall eines nie gelesenen Latch. Der Schreiberausfall braucht einen eigenen gehaltenen Grund in allen Freigabepfaden, einschließlich `gateway.py:7764–7818`. Einen bereits laufenden Reset über den Ausfall hinweg prüfen. Erst nach gesichertem Ausfallzustand und bereitem Schreiber darf die vorgesehene bewusste Rücksetzung wieder greifen.

## MT891-03 · Übergabe und Ende einer Schreibergeneration

`gw_lane.py:635–701` prüft Link, Lease, Schreibrecht und neuere Stopps unmittelbar vor der Wirkung. Bei einem im Socket wartenden Start kann das Kind erst nach Ablauf der Lease, Widerruf oder Stopp aufwachen. Vorarbeit und Bereitschaft vor die letzte Prüfung legen. Für die Übergabe festlegen, ab wann die Wirkung möglich ist und wie ein veralteter Auftrag vor dem Eintritt in die Bindung verworfen wird. Eine Übergabe an ein gestopptes Kind mit anschließendem Widerruf und Wiederanlauf ist der Gegenfall.

`gw_instance.py:304–382` kennt eine zunächst ungebundene Verbindung. Für den echten Schreiber vor Veröffentlichung die NML-Konfiguration und dieselbe nachgewiesene Instanz verlangen. `gw_link.py:390–440` tauscht einen Link aus, beendet aber keinen Prozess. Alte Generation vom Schreiben ausschließen und ihr Ende abwarten, bevor die neue schreiben darf. Ein spätes EOF darf nur den eigenen Link widerrufen. Start und Aufräumen dürfen die Ereignisschleife nicht blockieren.

Die Socketprobe unten liefert nach dem Schließen noch den Auftrag. EOF allein verwirft also keine Warteschlange. [PR_SET_PDEATHSIG](https://man7.org/linux/man-pages/man2/PR_SET_PDEATHSIG.2const.html) bezieht sich auf den erzeugenden Thread. Einen langlebigen Erzeuger wählen und nach Setzen des Signals die erwartete Elternidentität prüfen, weil der Elternprozess vorher gestorben sein kann. Vor dem ersten Auftrag und bei Elternverlust testen.

## MT891-04 · Schreiben, Echo und Abschluss getrennt buchen

- Die lokale Quelle `~/claude-work/bg/upstream-2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc:209–250,1202–1218,1383–1388` setzt die Seriennummer vor dem Warten auf das Echo. `program_open` ruft erst CLOSE und dann OPEN auf und ignoriert beide Rückgabecodes von `emcSendCommand`. Die Pfadlänge prüft das Gateway bereits vorab (`gw_lane.py:498–503`). Ein Ausfall zwischen CLOSE und OPEN bleibt möglich. Eine fehlende Prozessantwort beweist kein fehlendes LinuxCNC-Echo. In der Spur die beobachtete Ursache nennen.
- Im Protokoll fehlen der Ergebniswert von `wait_complete` und die Ausgangsserie beim Verbindungsaufbau. `serial` lokal lesen, die passende Antwort samt Serie vor den Buchungen übernehmen. Den Verlust der Antwort einer Wartescheibe nach bestätigtem Schreiben getrennt behandeln. Die Schreibbuchung bleibt dann erhalten.
- `gw_lane.py:695–738` und `gateway.py:8038–8049` müssen zusammenpassen. Bleibt der Makroanspruch bei einer verlorenen Schreibantwort auf `pending`, wandelt der äußere Ausnahmezweig ihn in `unsent` um. `gw_start.py:188–205` verwirft ihn. Ein eigener Zustand für unklare Wirkung muss vor Weitergabe der Ausnahme stehen. Im Laufbuch darf er keinen Start belegen (`gw_preview.py:552–553`). Die konservativen Fehlerbuchungen für Koordinaten, Aktionen und Jog einschließlich der Erreichbarkeit durch Stopps erhalten (`gateway.py:4424–4439,4623–4631`).
- `gateway_util.py:7230–7246` lässt nur `sent` zum Abschlussnachweis zu. Die Probe zeigt, warum weder dauerhaftes Offenlassen ohne Wiederherstellungsweg noch künstliches `sent` genügt. Freigabe erst mit ausgeschlossenem Nachschreiben und Nachweis, dass der Controller durch ist. Wo der Nachweis fehlt, eine ausdrückliche gesicherte Wiederherstellung festlegen. Kein automatisches Wiederholen.

## Ausgeführte Gegenproben

Im Gateway-Verzeichnis des Stands `23aaccb5` mit Python und `-B`, die Socketprobe separat lokal.

```python
from fractions import Fraction as F
import gateway_util as u
for start, duration in [(5, 522), (25, 490), (5, 1100)]:
    ticks = [F(1000*i,30) for i in range(45)]
    before = max(t for t in ticks if t < start)
    seen = next((float(t) for t in ticks if start+500 < t < start+duration), None)
    print(start, duration, 'old expires during call', before+500 < start+duration,
          'first overdue tick', seen)
import socket
a,b = socket.socketpair(type=socket.SOCK_SEQPACKET)
a.sendall(b'jog')
a.close()
with b:
    print('after close',b.recv(10), b.recv(10))
fields = dict(echo=1,state=u.CONTROLLER_RCS_DONE,interp_state=u.CONTROLLER_INTERP_IDLE,
              queued=0,exec_state=u.CONTROLLER_EXEC_DONE)
for state in ('pending','unknown','sent'):
    obs = dict(state=state,link_seq=1,sent_t=1.,serial=None)
    for t in (2.,2.03):
        out,(obs['err_since'],obs['err_proof']) = u.controller_done(fields, obs, t, 2, .02)
        print(state,t,out)
```

```text
5 522 old expires during call True first overdue tick None
25 490 old expires during call True first overdue tick None
5 1100 old expires during call True first overdue tick 533.3333333333334
after close b'jog' b''
pending 2.0 None
pending 2.03 None
unknown 2.0 None
unknown 2.03 None
sent 2.0 None
sent 2.03 relinked
```
