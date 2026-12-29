# R897 · Befehlsprozess, Etappen 1 und 2

29. Dezember 2026. Basis `23aaccb5`, geprüft an `9a9d6ab635c99290598a4922cdef5683cdfad3d6`. Für die Prüfung habe ich den Commit mit `git archive` in ein temporäres Verzeichnis ausgepackt. Der parallele Arbeitsbaum enthielt bereits Änderungen für Etappe 3. Alle Python-Beispiele laufen aus `lcnc-gateway/` mit der Testumgebung des Projekts. Kein Anschluss an LinuxCNC oder den HAL-Watchdog.

## MT-I414 · Das zweite Bild kann das letzte bleiben

Die Rechnung in `command_channel.answer` stimmt für ein auswertbares Bild. Entscheidend ist, **welches** Bild die Anbindung überhaupt auswertet.

- [LinuxCNC 2.9.4, emcmodule.cc, Zeilen 212–250](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L212-L250) bestätigt die Reihenfolge aus Q897-1. Im regulären Erfolgsfall hat der Sendekanal nach dem ersten passenden Echo bereits ein weiteres Bild gesehen. Das Warten verlangt auf genau diesem Kanal wiederum ein erfolgreiches `peek() == EMC_STAT_TYPE`. Ein altes Bild ergibt 0. Siehe auch den lokalen Quellvergleich in `~/claude-work/lcnc-src-2.9.10/libnml/nml.cc:1322–1333,1373–1377`.
- [Die Implementierung von stat.poll()](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L288-L313) kopiert nur bei passendem Typ und lässt die vorigen Felder sonst stehen. Außerdem hat der eigene Kanal aus `gw_instance.py:337–346` eine eigene Lesehistorie. Für ihn kann das letzte Bild des Senders neu sein. `command_channel.py:52–80` prüft lediglich die verstrichene Zeit und die Felder. `_asked` merkt sich die Befehlsnummer. Beides belegt keine weitere Veröffentlichung durch Task.
- Das Ergebnis erreicht über `gw_lane.py:739–750` auch `answered`. Beispielsweise kann `gateway.py:9111–9129` das Laden als bestätigt buchen, obwohl die bisherige Wartefunktion weiter warten würde. Der Vergleich in `~/claude-work/status-truth/native/runs/29T103258` ist wertvoll. Die dortigen Sim-INI-Dateien haben unter `[TASK]` aber 0,010 s. Die zweite Angabe 0,100 s steht in einem anderen Abschnitt.

**Gegenprobe.** Bei Rückkehr aus dem Senden ist Bild 2 mit Echo 7 und DONE bereits verbraucht. Die nächste Veröffentlichung folge nach der angegebenen Zeit. Die rechte Spalte modelliert den ersten zulässigen Blick der Anbindung in einer 50-ms-Scheibe bei idealem 10-ms-Raster. Links läuft der neue Kanal mit seiner Testuhr. Der Wechsel zu ERROR ist eine eingesetzte Testfolge. Schon der Fall ohne weiteres Bild reicht als Gegenbeispiel.

```python
from test_command_channel import Clock, channel

def run(period_ms, next_state):
    clock = Clock()
    t0 = clock()
    class S:
        def poll(self):
            self.echo_serial_number = 7
            self.state = next_state if (clock()-t0)*1000 >= period_ms else 1
    ch, _ = channel(S(), 7, clock)
    result = ch.wait_complete(.05)
    ms = round((clock()-t0)*1000)
    first = next((t for t in range(0, 50, 10) if t >= period_ms), None)
    ref = (-1, 50) if first is None else (next_state, first)
    print(period_ms, "gateway", (result, ms), "new image", ref)

for period, state in ((9,1), (25,1), (25,3), (100,1), (float("inf"),1)):
    run(period, state)
```

```text
9 gateway (1, 10) new image (1, 10)
25 gateway (1, 10) new image (1, 30)
25 gateway (1, 10) new image (3, 30)
100 gateway (1, 10) new image (-1, 50)
inf gateway (1, 10) new image (-1, 50)
```

**Korrektur.** Den Fortschritt gegenüber dem letzten vom Sender gesehenen Bild belegen. Für Etappe 1 wäre ein zu prüfender Weg der einzelne Blick über `wait_complete(0)` auf dem ursprünglichen Kanal mit Schlaf in Python. Die Schleife in der Bindung ist ein `do … while`. Vor dem Anschluss des Kindes die Bildgrenze auch für den getrennten Prozess festlegen. Eine längere feste Pause oder zwei identische Feldpaare lösen den Stillstandsfall nicht. Als Regression Task nach dem Senden anhalten, dann ein frisches Bild mit unveränderten Werten zulassen. Zusätzlich einen langsamen Task und einen bereits vor dem ersten Warten erschienenen Folge-Status prüfen.

## MT-I415 · Die zuletzt entschiedene Flanke kann den Empfänger verfehlen

Die Reihenfolge der Entscheidungen passt. `hal_bridge.py:403–445` entscheidet unter der Sendesperre nach dem Aufbau und dem Lesen der Antwort. Die Aufrufer in `gateway.py:834–845,907–912,7788–7810,11324` übergeben die Fragen. Auch das getrennte Beenden des E-Stop-Halts in `HalChain.release` ist richtig.

**Fehler nach der Entscheidung.** `hal_chain.py:71–85` dreht `_level` vor `sendall`. Nach Timeout setzt die Brücke `_wd_frame_open`, signalisiert aber dennoch das Ende der laufenden Flanke. Das ist als Abschluss richtig. Der nächste Takt wiederholt bei offenem Auftrag den zuletzt **entschiedenen** Pegel. Wenn der vorherige Rahmen ausblieb, entsteht dadurch am Empfänger erstmals eine Flanke. Der offene Auftrag wartet auf keine laufende Flanke mehr. Das betrifft den für Etappe 5 bereitgestellten Weg. Am geprüften Kopf ruft ihn noch kein Produktpfad auf.

**Gegenprobe mit privatem Unix-Socketpaar.** Ein erfolgreich übermittelter tiefer Pegel ist der Ausgangspunkt. Den Sendepuffer bis zum Timeout gefüllt halten. Vor dem nächsten Takt alle Füllbytes abholen und prüfen, dass keine Nutzdaten anstehen. Das Trennzeichen für den abgebrochenen Rahmen bleibt gemäß `hal_bridge.py:439–466` außerhalb des letzten JSON-Objekts.

```python
import json, socket, select
from hal_bridge import HalBridge, _WD_IO_TIMEOUT
from hal_chain import HalChain

chain = HalChain(lambda: True)
bridge = HalBridge(set_phase=lambda _s: None)
tx, rx = socket.socketpair()
with tx, rx:
    tx.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
    tx.settimeout(_WD_IO_TIMEOUT)
    rx.settimeout(1)
    bridge._wd_sock, bridge._wd_state = tx, "admitted"
    def read():
        data = b""
        while not data.endswith(b"\n"):
            chunk = rx.recv(4096)
            assert chunk
            data += chunk
        return json.loads(data.splitlines()[-1])
    def beat():
        assert bridge.watchdog_send(chain.beat()) is True
        return read()
    print("high", beat())
    low = beat()
    print("low", low)
    tx.setblocking(False)
    n = 0
    try:
        while True:
            n += tx.send(b" " * 1024)
    except BlockingIOError:
        pass
    tx.settimeout(_WD_IO_TIMEOUT)
    failed = bridge.watchdog_send(chain.beat())
    assert failed is None and bridge._wd_frame_open
    assert chain.opens(0.0)
    while n:
        n -= len(rx.recv(n))
    assert not select.select([rx], [], [], 0)[0]
    during = beat()
    print("timeout", failed, "while open", during,
          "new edge", low["heartbeat"] != during.get("heartbeat",low["heartbeat"]))
    chain.closes()
```

```text
high {'heartbeat': True, 'connected': True}
low {'heartbeat': False, 'connected': True}
timeout None while open {'heartbeat': True, 'connected': True} new edge True
```

`hal_watchdog.py:296–335` schreibt den Pin nur bei vorhandenem Schlüssel. Der empfangene Wechsel kann den [Oneshot erneut auslösen](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html). Die Sim aktiviert beide Flanken in `examples/sim_config/hallib/lcnc_webui.hal:35–39`. Gemessen wurde der Rahmen am Socket.

**Korrektur.** Während beider offenen Abschnitte den Schlüssel `heartbeat` weglassen, auch bei `end` und `last`. So bleibt der tatsächliche Pin unangetastet. Ein erforderliches `connected=false` weitergeben. Nach dem Schließen eine fällige Flanke nachholen. Bei unklarem Pegel und nach Reconnect die Wirkung der ersten Sendung gesondert prüfen. Die Aussage in `docs/architecture/safety-and-permissions.md` über nie gesendete Rahmen gilt bisher nur für Ausfälle vor `decide`.

### Ergänzung zur verfehlten Absenkung

Mit belegtem Stream geht der erste Absenkversuch verloren. Der nächste Takt sendet korrekt `connected=false`, dreht dabei aber den Pegel. Baugrundlage 1 verlangt für diesen Wiederholungsversuch einen unveränderten Pegel. Den ersten erfolgreichen Wiederholungsversuch auch ohne offenen Auftrag prüfen. Danach darf der bisherige Takt bei gehaltenem E-Stop weiterlaufen.

```python
from test_hal_chain import mock_busy
from hal_chain import HalChain
from hal_bridge import HalBridge
bridge = HalBridge(set_phase=lambda _: None)
chain = HalChain(lambda: True)
out = []
def record(frame):
    out.append(frame.decide())
    return True
bridge._watchdog_send_locked = record
bridge.watchdog_send(chain.beat())
chain.hold()
with mock_busy(bridge):
    print("low sent", bridge.watchdog_send(chain.now()))
bridge.watchdog_send(chain.beat())
print(out)
```

```text
low sent False
[{'heartbeat': True, 'connected': True}, {'heartbeat': False, 'connected': False}]
```

## Q897-3 · Zähler und gezielte Rücknahme

**Zustimmung** zu den getrennten Marken für Abort und E-Stop, Spindel, Programm und Jog-Achsen. Die Achsen des Auftrags sind die Drahtachsen aus `gateway.py:4494–4514`, auch vor dem Moduswechsel und bei der Freifahrt. Bei einem Mehrachsenstart fragt der bisherige Weg nach jeder beteiligten Achse. Alle Zähler am Eintritt vor dem ersten Warten sichern. Die bestehenden Prüfungen am Zug bleiben erhalten. Für die automatische Rückgabe reichen die zugehörigen Entzüge von Lease, Recht und Link. Ein `jog_lease_end` endet schon im Leser (`gateway.py:5094–5113`), bei einem ungültigen Schlüssel für alle Leases genau dieser Verbindung.

Die Bedeutung von „ohne Achsangabe“ an `command_policy.widen_stop` binden. `gateway.py:10122–10137` weitet einen fehlerhaften Achsbezug auf alle Achsen aus. Eine gültige leere Liste benennt keine Achse. Ein ungültiges `via` allein weitet das Ziel ebenfalls nicht aus.

```python
from command_policy import MachineLimits, widen_stop
for msg in ({}, {"axes":[]}, {"axes":[0,99]}, {"axes":[0,1]}, {"axes":[1], "via":"invalid"}):
    m, why, all_axes = widen_stop("jog_stop_multi", msg, MachineLimits(n_axes=3))
    print(msg, "->", "all" if all_axes else m["axes"])
```

```text
{} -> all
{'axes': []} -> []
{'axes': [0, 99]} -> all
{'axes': [0, 1]} -> [0, 1]
{'axes': [1], 'via': 'invalid'} -> [1]
```

**MT897-01 · Eine Achse verlässt den Stick.** `lcnc-webui/src/useGamepad.ts:241–311` kann bei weiterlaufendem Y einen Wechsel mit `stop=[0], axes=[]` senden. Der alte Start für X hat dann seine Freigabe noch nicht zwingend bekommen. `_receive_jog_lease` behandelt den Wechsel als Start oder Erneuerung, `_stop_came` beendet keine Lease. Der Leser und der Schreibthread können daher folgende Reihenfolge einhalten.

Der lokale Test nutzt die Testbindung, den echten Lease-Empfang und die Handler. `at_the_write` schiebt den Eingang des zweiten Rahmens auf der Schleife zwischen Einreihung und Ausführung des ersten Schreibvorgangs. Die Probe bildet diesen Ausschnitt des Lesers nach. Sie misst keine Netzlaufzeit. Ausführbar als temporäre pytest-Datei unter `lcnc-gateway/`.

```python
from test_jog_lease_gateway import _Lease, JC, JS
CONTROLLER_RESTS = True

class TestReceipt(_Lease):
    def check_case(self, second):
        self.assertTrue(self.jog(71, axis=1)["ok"])
        earlier = self.receive(dict(cmd="jog_cont", lease=71, axis=0, vel=5.0))
        at_receipt = []
        def arrived():
            self.receive(second)
            at_receipt.extend(self.writes())
        r = self.at_the_write(earlier, lambda: self.on_the_loop(arrived))
        after = list(self.writes())
        s = self.send_as(second)
        print(second["cmd"], "at receipt", at_receipt, "after", after, "final", self.writes(), r, s)
        assert at_receipt == [(JC, 0, 1, 5.0)]
        assert (len(after) == 2 and after[-1] == (JC, 0, 0, 5.0)) == (second["cmd"] == "jog_change")
        assert s["ok"]
    def test_leaving_x(self):
        self.check_case(dict(cmd="jog_change", lease=71, stop=[0], axes=[]))
    def test_lease_end(self):
        self.check_case(dict(cmd="jog_lease_end", lease=71))
```

| Eingang nach Einreihung von X | Bei Eingang | Nach dem älteren Handler | Nach beiden Handlern |
| --- | --- | --- | --- |
| `jog_lease_end` | Y läuft | Y gestoppt, X abgelehnt | kein X-Start |
| `jog_change`, X verlässt die Geste | Y läuft | X zusätzlich gestartet | X wieder gestoppt, Y läuft |

Damit ist der Unterschied am bisherigen Code belegt. Die vorgeschlagene vollständige Ausnahme würde ihn auch für die zusätzliche Übergabe an das Kind erhalten. Ein globaler Achszähler für den Wechsel würde wiederum eine fremde Lease treffen. Den Stoppteil für die eigene Verbindung, Lease und die konkret verlassenen oder umkehrenden Achsen merken. Ältere, noch rückholbare Starts dafür als überholt behandeln. Den eigenen Neustart des Wechsels über seine Empfangsnummer unterscheiden. Ist die Freigabe bereits genommen, bleibt der Stopp geschuldet.

Eine normale Ablehnung würde in `gateway.py:4960–4978` alle Achsen der Geste stoppen und in `lcnc-webui/src/jogLease.ts:152–180` die Seite zum Beenden bringen. Deshalb den nachgewiesen überholten Teil gesondert quittieren. Echte Ablehnung, Stoppfehler und unklare Wirkung behalten die bisherige Behandlung. Beim Bau zusätzlich Umkehr, fremde Lease auf derselben Achse und einen Wechsel ohne Stoppteil prüfen.

## Testumfang

Zwei abgeschlossene Läufe auf dem ausgepackten Kopf mit Testbindung, zusammen 433 verschiedene bestandene Tests. Der erste Lauf umfasst 97 Tests, davon 67 in `test_command_channel.py`, `test_hal_chain.py`, `test_estop_receipt.py` und `test_last_screen.py`. Die übrigen 30 sind auch im zweiten Lauf mit 366 Tests aus `test_stop_order.py`, `test_link_ownership.py`, `test_jog_lease_gateway.py` und `test_write_right.py` enthalten. Die beiden eigenen Lease-Proben kommen hinzu. Die Zeitrechnung zu Q897-1 nutzt Modellzeiten. Die Tests mit Socketpaar und Ereignisschleife liefen lokal außerhalb der Socketbeschränkung der Sandbox. Keine eigene VM-, Maschinen- oder Gate-Prüfung.
