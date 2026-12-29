# R898 · Befehlsprozess · Gegenproben

29. Dezember 2026. Geprüft ist `9a9d6ab6..5f1df97eb19ce36f16ed565a6b61cfb58c43da75` aus einem separaten `git archive`. Alle Pfade im folgenden Text sind relativ zu `lcnc-gateway/`. Die WebSocket-Proben verwenden den Leser, die Warteschlange, den Handler und den Schreibthread der Anwendung mit der aufzeichnenden Testbindung. Wie in `TestAStickThatGoesOn` lässt `check_command` den Befehl durch. Die Prüfung der Felder durch `widen_stop` bleibt aktiv. Die Lease-Tabelle teilt sich wie im Betrieb das Tor mit dem Schreiber.

## MT-I416 · Ein fehlerhafter Wechsel hat zwei verschiedene Stoppziele

Y läuft unter Lease 1. X wartet im Schreibthread unmittelbar vor `Gate.passes`. Die Probe wartet mit dem Aufruf, bis der Leser den Wechsel in `client.stop_came` vermerkt hat. Bei der gültigen Nachricht bleibt Y in Fahrt und die Antwort auf X enthält `overtaken: [0]`. Bei den beiden anderen Nachrichten ist das Ergebnis reproduzierbar anders.

| Empfangener Wechsel mit `axes=[]` | Folge der aufgezeichneten Jog-Aufrufe ab dem Wechsel | Lease danach |
|---|---|---|
| `lease=1, stop=[0]` | keine | lebt |
| `lease=1, stop=["X"]` | X startet mit 5, X stoppt, Y stoppt | beendet |
| `lease=null, stop=[0]` | X startet mit 5, X stoppt, Y stoppt | beendet |

`gateway.py:5142–5154,5749–5757` lässt bei der ersten fehlerhaften Nachricht die Lease weiterleben und erfasst keine gültige Achse. Bei der zweiten fehlt der Schlüssel. In beiden Fällen sieht die letzte Frage keinen Stopp für X. Erst `gateway.py:10208–10228,8829–8853` behandelt den Fehler als Lease-Ende, bei unlesbarer ID für alle Leases dieser Verbindung. Beide Antworten lauten in der Probe `ok`.

**Kontrolle bei voller Warteschlange.** Jetzt steht X hinter einem angehaltenen Worker. 127 weitere, fremde Lease-Enden füllen die verbleibenden Plätze. Der Wechsel selbst erhält `Command queue full (128 pending)`. Mit gültiger ID beendet `_not_run` die Lease mit `refused` schon vor der Antwort. Der Timer stoppt Y noch bei angehaltenem Worker, X erhält danach eine Ablehnung. Die Probe schickt kein Ende als Reaktion auf die Ablehnung. Bei `lease=null` bleibt die bisherige Lease nach der Ablehnung `live`. Es gibt keinen späteren Handler mehr, der den Stopp erweitert (`gateway.py:4990–4996,5689–5696,14356–14373`).

**Korrektur.** Die Erweiterung aus `widen_stop` schon im Leser vor der Verlängerung und vor der Kapazitätsprüfung entscheiden und für den Handler festhalten. Bei einem fehlerhaften Wechsel die betroffene Lease wie beim Empfang von `jog_lease_end` beenden, bei unlesbarer ID alle Leases dieser Verbindung. Bereits gebuchte Stopps bleiben geschuldet. Nur gültige Wechsel dürfen einzelne ältere Starts verdrängen und dabei die Geste fortsetzen.

## MT-I417 · Rücknahme nach der Freigabe

Die drei Proben zeichnen das echte `Order` bei `passes` auf und spielen es separat in ein leeres `Gate` mit einer protokollierenden Rücknahmefunktion ein. Es geht um das Intervall nach `give` und vor `taken`. In diesem Stand ruft `gw_lane.py:729` noch kein `give` auf. Die Probe zeigt das Verhalten der implementierten Schnittstelle für den späteren Anschluss.

| Auftrag | Ereignis nach Freigabe | Rückruf | Erwartung |
|---|---|---|---|
| `jog_stop` | Disarm derselben Seite | `disarm` | keiner |
| `machine_off` | Disarm derselben Seite | `disarm` | keiner nach Freigabe |
| `estop_reset` | Jog-Stopp der Seite auf Y | `jog_stop` | keiner |

- Bei einem Stopp fragt `_last_word` nur nach dem Link. `gw_state.py:621–629` behält trotz `held=False` den Client. `write_gate.py:155–158` zieht die Freigabe bei passendem Client unabhängig von `held` zurück. Für Maschine Aus gilt die Prüfung des Schreibrechts bis zur Freigabe, anschließend v5 A6. Stopps und freigegebenes Maschine Aus brauchen einen expliziten Weg ohne solche Rücknahme. Ein pauschaler Ausschluss aller Aufträge mit `held=False` würde auch die eigene Werkzeuglängenkorrektur treffen, bei der Disarm weiterhin zählt.
- `gw_lane.py:534–535` macht aus jeder Funktion `stopped` ein `asks=True`. Der Reset fragt nur `_estop_since` (`gateway.py:7845–7848,7881–7882`), `Order.held_by` reagiert aber auch auf `asking=client` oder `ANY_PAGE` (`write_gate.py:86–91`). Für das Warten auf einen Stopp beim Start ab Zeile die beiden Beobachtungen aus `gateway.py:6682–6693` ausdrücklich abbilden. Nur der Start im eigenen Worker beobachtet zusätzlich den Eingang der eigenen Seite. Ein neuer E-Stop muss den Reset weiterhin zurückholen.

## MT-I418 · Der Quelltest übersieht die wartenden Stopps

`command_lock.py:59–65` schützt `self._line.append(mine)` derzeit korrekt. Genau dieser Eintrag kann `stop_waits()` von falsch auf wahr ändern. `TestEveryEndStandsInTheBlock` durchsucht die fünf benannten Dateien und die Teile aus `gateway_source.sources()`. `command_lock.py` fehlt. Selbst ausdrücklich übergeben liefert der Prüfcode für eine ungeschützte Einfügung `[]`, weil er nur Zuweisungen auswertet (`test_write_gate.py:196–266`). Die Probe nimmt den Block ausschließlich aus einer Zeichenkette heraus. Den Eintrag selbst und die Bedingung `asked` durch eine Gegenprobe schützen, etwa mit einer gegebenen Freigabe für den Start ab Zeile und einem wirklichen Aufruf von `CommandLock.stop()`. Ein eigener Botengang mit `errand=True` dient als Kontrolle.

## MT-I414 und MT-I415

- `command_channel.py:45–53` fragt die sendende Instanz mit `wait_complete(0)`. Im Modell ist Bild 1 mit DONE beim Senden verbraucht. Die erste 50-ms-Scheibe endet mit −1. Das nächste Bild mit identischen Worten nach 60 ms ergibt DONE. Die [LinuxCNC-Anbindung 2.9.4](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L212-L250) führt bei Zeitgrenze null einen Blick auf dem Statuskanal des Befehlsobjekts aus. Für Etappe 4 denselben Kanal und die Zuordnung zu Generation, Auftragsnummer und Sendeserial auch über mehrere Wartescheiben beibehalten. Eine zwischenzeitliche Stoppantwort darf keinen fremden Fehler buchen.
- `hal_chain.py:75–108` lässt im offenen Abschnitt den Schlüssel `heartbeat` weg. Geprüft ab beiden Pegeln, mit abgeschnittenem Takt, fehlgeschlagenem Absenken und anschließendem `last`. Der erste Takt nach dem Schließen wechselt den Pegel. Auch der Bestandstest mit vollem Socketpuffer und nachgeschalteten Testpins bestand.

## Ausführung

Im ausgepackten Stand die folgenden Befehle mit der Python-Umgebung des Projekts aus `lcnc-gateway/` aufrufen. Für die Gegenproben den Python-Block als `local_probe/test_r898.py` im Auszug ablegen.

```sh
python -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short \
  test_command_channel.py test_hal_chain.py test_write_gate.py \
  test_estop_receipt.py test_stop_order.py test_jog_lease_gateway.py test_write_right.py
python -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short \
  test_command_lock.py test_hal_bridge.py test_jog_lease.py test_link_ownership.py \
  test_no_stop_waits.py test_rfl_spindle_gateway.py test_sl_gateway.py test_stop_lane.py \
  test_calc_lifetime_gateway.py test_console_guard.py
python -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short --show-capture=no local_probe/test_r898.py
```

Die beiden Auswahlen ergaben 334 und 454 bestandene Tests mit 643 und 651 bestandenen Untertests. Die eigenen Proben prüfen den Sollzustand. Vier waren grün (`test_full`, `test_good`, `test_beat`, `test_image`), sieben rot (drei zu MT-I416, drei zu MT-I417, eine zu MT-I418). Kein eigener VM-, Maschinen- oder Gate-Lauf.

```python
from unittest.mock import patch
import test_write_gate as t
from test_write_right import _Wire
import gateway, gw_link, gw_lane, gw_state, jog_lease
from write_gate import Gate

CONTROLLER_RESTS = True


class TestReceipt(_Wire):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(gateway, "check_command", lambda *_: None))
        self.enterContext(patch.object(gw_state, "_jog_leases", jog_lease.LeaseTable(gate=gw_link._gate)))

    def test_full(self):
        self.full(1)

    def test_full_bad_id(self):
        self.full(None)

    def full(self, change_id):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            ws.send_json(dict(cmd="jog_cont", lease=1, axis=1, vel=6, req_id="y"))
            assert self.answer(ws, "y")[0]["ok"]
            self.slow(ws)
            try:
                ws.send_json(dict(cmd="jog_cont", lease=1, axis=0, vel=5, req_id="x"))
                for i in range(4 * gateway._WS_CMD_QUEUE_MAX - 1):
                    ws.send_json(dict(cmd="jog_lease_end", lease=100 + i))
                ws.send_json(dict(cmd="jog_change", lease=change_id, stop=[0], axes=[], req_id="change"))
                (bad,) = self.answer(ws, "change")
                assert "queue full (128 pending)" in bad["error"]
                key = (c.conn_key, 1)
                lease = gw_state._jog_leases.get(key)
                assert lease.state == "ended"
                if change_id == 1:
                    assert lease.ended_by == "refused"
                assert not gw_link._gate.left(key, 0)
                self.until(ws, lambda: 1 not in gw_lane._jogs.rows)
            finally:
                self.let.set()
            assert not self.answer(ws, "x")[0]["ok"]
            assert [(args[2], args[0] == t.JS) for name, args, _ in self.cmd.calls if name == "jog"] == [
                (1, False),
                (1, True),
            ]

    def test_grant(self):
        self.grant("jog_stop")

    def test_off(self):
        self.grant("machine_off")

    def test_reset(self):
        async def ok(*_):
            return {"ok": True}

        with patch.object(gateway, "_estop_reset_outcome", ok):
            self.grant("estop_reset")

    def grant(self, cmd):
        seen = []
        real = gw_link._gate.passes

        def note(order, word):
            seen.append(order)
            return real(order, word)

        with self.http() as http, self.page(http) as ws:
            ws.send_json(dict(cmd="jog_cont", axis=0, vel=5, req_id="x"))
            assert self.answer(ws, "x")[0]["ok"]
            with patch.object(gw_link._gate, "passes", note):
                ws.send_json({"cmd": cmd, "req_id": "stop", **({"axis": 0} if cmd == "jog_stop" else {})})
                assert self.answer(ws, "stop")[0]["ok"]
            client = self.client()
            (order,) = seen
            assert order.held == (cmd == "estop_reset")
            gate, recalls = Gate(), []
            assert gate.passes(order, lambda: None, lambda: recalls.append) is None
            if cmd == "estop_reset":
                with gate.arriving("jog_stop", t.Stop(asking=client, axes=frozenset({1}))):
                    pass
            else:
                with gate.ending("disarm", client=client):
                    pass
            assert recalls == []


class TestChange(t._Arriving, _Wire):
    X = t.TestAStickThatGoesOn.X
    play = t.TestAStickThatGoesOn.play
    jogs = t.TestAStickThatGoesOn.jogs

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(gateway, "check_command", lambda *_: None))
        self.enterContext(patch.object(gw_state, "_jog_leases", jog_lease.LeaseTable(gate=gw_link._gate)))

    def test_bad_stop(self):
        result = self.play(self.X, dict(cmd="jog_change", stop=["X"], axes=[]))
        assert result[2] is False and (0, 5.0) not in result[1], result

    def test_bad_id(self):
        result = self.play(self.X, dict(cmd="jog_change", lease=None, stop=[0], axes=[]))
        assert result[2] is False and (0, 5.0) not in result[1], result

    def test_good(self):
        result = self.play(self.X, dict(cmd="jog_change", stop=[0], axes=[]))
        assert result[2] is True and result[1] == [] and result[0][0]["overtaken"] == [0]


def test_guard():
    from pathlib import Path

    guard = t.TestEveryEndStandsInTheBlock()
    src = Path("command_lock.py").read_text()
    start = src.index("        with self._gate.ending(")
    end = src.index("        self._next()", start)
    mutant = src[:start] + "        self._line.append(mine)\n" + src[end:]
    assert src != mutant
    assert guard.outside("command_lock.py", mutant)


def test_beat():
    from hal_chain import HalChain
    from test_hal_chain import leaves

    for first in (False, True):
        chain = HalChain(lambda: True)
        if first:
            leaves(chain.beat())
        leaves(chain.beat(), False)
        assert chain.opens(0)
        assert leaves(chain.beat()) == {"connected": True}
        chain.hold()
        assert leaves(chain.end(), False) == {"connected": False}
        assert leaves(chain.last()) == {"connected": False}
        chain.closes()
        assert leaves(chain.beat()) == {"connected": False, "heartbeat": not first}


def test_image():
    from command_channel import CommandChannel
    from test_command_channel import Clock, Binding

    clock = Clock()
    b = Binding(clock, 7, (0, 7, 1), (0.06, 7, 1), seen=1)
    cmd = CommandChannel(b, clock, clock.sleep)
    assert cmd.wait_complete(0.05) == -1
    assert cmd.wait_complete(0.05) == 1
```
