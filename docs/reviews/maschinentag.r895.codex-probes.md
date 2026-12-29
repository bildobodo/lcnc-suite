# R895 · Freigabe, Stoppempfang und Heartbeat

Plan v2 mit v3 bis v5 auf `23aaccb5`, 29. Dezember 2026. Pfade relativ zu `lcnc-gateway/`. Die Reihenfolgen wurden lokal vorgegeben. Die Proben trennen den vorhandenen Gateway-Code von den modellierten Schritten des Plans. Es gibt noch keinen Befehlsprozess im Produkt.

## Q895-1 und Q895-2 · Nachprüfung von R894

**MT892-01 geschlossen für die bisherigen Entzüge.** Die Reihenfolge in A4.2 passt, wenn die Freigabe und der entziehende Setzer dieselbe Sperre benutzen. Die [Pipe-Probe aus R894](maschinentag.r894.codex-probes.md) lief nochmals mit `result = recheck()` unmittelbar vor `table.end(lease.key)` im Fall `before` und mit einem Rücklesen unmittelbar vor `gw_link._revoke_link("test")`. Das Kind lief bei der ersten sichtbaren Änderung. Der Test ordnet die Schritte gezielt und prüft noch keine eingebaute Sperre.

```text
before empty back
after taken gone
expired late gone
take before link change back
link already absent, child empty
after link lock gone
```

**MT894-01 geschlossen.** Die zweite Tabellenzeile nimmt die Ablehnung in A3 nach dem Beginn auf. `open_failed` erhält damit die Unterklasse von `_NotSent`. Wie in R894 ergaben sich für `opened=None` eine eigene Ladung und für `opened=False` keine. Für den Einbau zählt der Beginn der Buchungen in `gw_lane.py:677–695` auch ohne optionalen `began`-Callback. Ein Verlust nach möglicher Wirkung bleibt `unknown`.

**Prüfhinweis zur Freifahrt.** Den von Claude vorgesehenen Test beibehalten. `gateway.py:4432–4434` ruft derzeit bei sämtlichen Ausnahmen `write_raised()` auf. Bei `unclear` reicht ein anschließend belegter Jog-Stopp gemäß `soft_limit.py:508–522` nicht. Den bewiesen ausgebliebenen Schritt im Callback als `not_run` abschließen. Die konservative Behandlung einer unklaren Wirkung und die Pflicht zum Stopp bleiben bestehen.

## MT895-01 · Der Eingang eines Abort muss auch vor A3 wirksam bleiben

`gateway.py:14259–14271` leitet Abort und E-Stop nach `_stop_arrival` und verlässt den Durchlauf. Beide kommen nie nach `_stop_came` in Zeile 14286. Nur E-Stop setzt in `_stop_arrival` das in A4 genannte `_estop` (12973–12976). Abort setzt über `_preempt_inflight` das Abbruchzeichen und storniert die Task (12504–12537). Der Schreibthread läuft weiter. Das Zeichen gehört in der bisherigen Fassung nicht zur letzten Frage für NML (`gw_state.py:565–593`, `gw_lane.py:659–676,769–782`).

**Gegenfall.** A hält die Befehlssperre für ein MDI ohne Lease. Nach Beginn, unmittelbar vor A3, trifft der Abort von B ein. Selbst ein direkter Rückholversuch findet jetzt noch keine Freigabe. Bis zum nächsten Schritt des Schreibthreads ist die Task bereits storniert, der Abort hat noch keinen Zug an der Sperre. Die sechs benannten Prüfungen können weiter zulassen. Beim umgekehrten Ablauf, unmittelbar nach A3, muss schon der Abort-Eingang selbst zurückholen. Ein Setzer nur an `_estop` oder `stop_came` verfehlt ihn. Für normale Stopps von B ändert sich nur Bs `stop_came`.

**Kleine Ergänzung.** Vor der ersten Wartephase den Stand der für den Auftrag maßgeblichen Stoppeingänge erfassen. Bei beiden Varianten von `_stop_arrival` und bei `_stop_came` unter der kleinen Sperre die betroffene Freigabe zurückholen und denselben seitenübergreifenden Zähler fortschreiben. A3 vergleicht ihn für die unter F1 fallenden Aufträge. Alternativ den Abbruch am bereits vorgemerkten, noch nicht freigegebenen Auftrag speichern. Die Ausnahmen für Stopps, Abschaltungen und Folgeschreibungen beibehalten. Für den Test den echten Empfang auf Seite B jeweils vor und nach A3 auslösen. `~/claude-work/perf-step/race5.py:86–93` modelliert bereits ein bleibendes `st["off"]`. Der Versuch ersetzt damit gerade die im Gateway noch fehlende Verbindung zum Eingang.

**Probe am bestehenden Empfangspfad.** Die Aufnahme des Stopps in seine spätere Ausführung ist ersetzt. Damit bleibt er vor seinem Zug, wie bei belegter Sperre. Das Ergebnis betrifft die ausdrücklich genannten Felder und die bestehende Schreibrechtsprüfung. Es ist keine Messung des künftigen Proxys.

```python
from unittest.mock import patch, Mock
from types import SimpleNamespace
import threading
import fake_linuxcnc
fake_linuxcnc.install()
import lcnc_trace
with patch.object(lcnc_trace, "init"):
    import gateway as g, gw_link as link, gw_state as state
from ws_fanout import ClientState

conn = SimpleNamespace(seq=1)
link._link = conn
a, b = (ClientState(ip=who, ws=None, armed=True) for who in ("a","b"))
state._clients.update({1:a, 2:b})
a.armed_link = b.armed_link = conn
a.cmd_inflight = "mdi"
a.cmd_abort_sign = threading.Event()
a.cmd_inflight_task = Mock()
a.cmd_inflight_task.done.return_value = False
right = g._receipt_right(a, "mdi")
call = ("mdi", "M5")
state._write_right.set(right)
def snapshot():
    order = state._arrivals
    return (order._estop, order.passed, tuple(order._stopped.values()),
            tuple(order._jogs_stopped), a.stop_came, b.stop_came,
            a.ending, a.revocation, a.armed, a.armed_link is conn, link.current_link() is conn)
def check():
    return state._write_refusal(call)
prior = snapshot()
assert check() is None
with patch.object(g, "_stop_lane_admit", return_value=(object(), False)), \
     patch.object(g, "_stop_came", wraps=g._stop_came) as came, \
     patch.object(g._trace, "emit"):
    state._write_right.set(g._receipt_right(b, "abort"))
    assert g._stop_arrival("abort", 2, b, {"cmd":"abort"}) is not None
    state._write_right.set(right)
    print("abort sign, cancel, stop_came calls", a.cmd_abort_sign.is_set(),
          a.cmd_inflight_task.cancel.called, came.call_count)
    print("A3 fields unchanged, refusal", snapshot() == prior, check())
    state._write_right.set(g._receipt_right(b, "spindle_stop"))
    g._stop_came(b)
    state._write_right.set(right)
    print("newer stop A, B, refusal", a.stop_came > right.received,
          b.stop_came > right.received, check())
```

```text
abort sign, cancel, stop_came calls True True 0
A3 fields unchanged, refusal True None
newer stop A, B, refusal False True None
```

## MT895-02 · Zeit zwischen Flankenentscheidung und HAL-Sendung

A4.5 lässt die Schleife unter der kleinen Sperre entscheiden und außerhalb senden. Dabei muss die in v2 §1 geforderte Ordnung bis zur tatsächlichen Sendung reichen. Beispiel mit zwei Threads und ersetztem HAL-Ziel:

1. Ein Takt bereitet eine steigende Flanke mit `connected=true` vor und gibt die kleine Sperre ab.
2. Der Schreibweg stellt den Verlust fest und sendet `connected=false`.
3. Der Takt sendet die vorbereitete Flanke und hebt den Pin wieder an.

`gateway.py:831–851,910–919` entscheidet über den Inhalt vor `watchdog_send`. `hal_bridge.py:402–416` serialisiert die Ausgaben, kennt aber das Alter des Inhalts nicht. Auch ohne Verlust kann eine inzwischen offene Sendung von einer vorher entschiedenen Flanke getroffen werden. Eine weitere wirksame Flanke startet den [nachtriggerbaren Oneshot](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html) neu. Die ursprüngliche 500-ms-Rechnung setzt voraus, dass diese Flanke ausbleibt.

**Ordnung für v5.** Die tatsächliche Ausgabe aller freigebenden Rahmen einschließlich Nachholflanke und Reset ordnen. Beispielsweise die Sendereihenfolge sichern, unmittelbar darin unter der kleinen Sperre den aktuellen Zustand prüfen und den Rahmen als laufend reservieren. Anschließend ohne kleine Sperre senden. Der Übergang zu „offen“ muss eine schon reservierte Flanke berücksichtigen. Eine gültige Abschaltung darf von keinem früher vorbereiteten Rahmen überholt werden. Keine HAL-I/O unter der kleinen Sperre. Für den Test den Takt zwischen Vorbereitung und Ausgabe anhalten, dann einmal den Verlust und einmal „offen“ einsetzen.

**Probe.** Die bestehende Brücke bekommt nur einen Speicher als Ziel. Der zweite Durchlauf veranschaulicht die Schlussprüfung für den konkreten Verlustfall. Er ist kein vollständiger Entwurf für die Ordnung laufender Sendungen.

```python
import threading
from hal_bridge import HalBridge

def trial(ordered):
    bridge = HalBridge(set_phase=lambda _s: None)
    small = threading.Lock()
    state = {"lost":False, "open":False}
    frames = []
    def sink(frame):
        frames.append(dict(frame))
        return True
    bridge._watchdog_send_locked = sink
    decided, resume = threading.Event(), threading.Event()
    def beat():
        with small:
            assert not state["lost"] and not state["open"]
            frame = {"heartbeat": True, "connected": True}
        decided.set()
        assert resume.wait(1)
        if ordered:
            with bridge._wd_lock:
                with small:
                    if state["lost"] or state["open"]:
                        return
                bridge.watchdog_send(frame)
        else:
            bridge.watchdog_send(frame)
    thread = threading.Thread(target=beat)
    thread.start()
    assert decided.wait(1)
    with small:
        state["lost"] = True
    bridge.watchdog_send({"connected":False})
    resume.set()
    thread.join()
    return frames

print("split", trial(False))
print("checked again", trial(True))
```

```text
split [{'connected': False}, {'heartbeat': True, 'connected': True}]
checked again [{'connected': False}]
```

## Probe zum Freifahrtest

Der zweite Zweig bildet den bewiesen ungesendeten Einzelschritt ab. Der erste zeigt den bisherigen pauschalen Ausnahmeweg mit anschließendem normalem Stopp.

```python
from test_soft_limit import rec, R, Record
obs = Record().obs
for known in (False, True):
    r = rec("step")
    if known:
        r.finish("not_run")
    else:
        r.write_raised()
    s = r.stop_began("stop", 40)
    r.stop_written(s, 41)
    obs(r, 1.2, echo=41, done=True)
    obs(r, 1.4, reads=[R(1.3, 2.2, pos=-.5), R(1.38, 2.28, pos=-.5)])
    print("known unsent", known, r.public_phase(), r.ended)
```

```text
known unsent False unclear False
known unsent True ended True
```

Die Python-Blöcke wurden mit `-B` separat im Gateway-Verzeichnis ausgeführt. Der erste verwendet die Testbindung. Alle HAL-Ausgaben der zweiten Probe enden im Speicher. Keine Maschinen-, VM- oder Gate-Läufe.
