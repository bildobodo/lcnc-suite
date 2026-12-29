# R896 · Stoppeingang und laufende HAL-Flanke

Plan v2 bis v6, Basis `23aaccb5`, 29. Dezember 2026. Die Proben liefen lokal aus `lcnc-gateway/` mit Python und `-B`. Sie benutzen aus Claudes Versuch `~/claude-work/perf-step/race6.py` nur die angegebenen Klassendefinitionen (Datei mit SHA-256 `5f49ff2863ad477926107fd26944a4b8d0ae38515ce94656e4e362c26d470563`). Der Befehlsprozess ist noch nicht gebaut. Kein Zugriff auf einen laufenden Watchdog, LinuxCNC oder eine VM.

## MT895-01 · Zähler vor dem ersten Warten

Die [Probe aus R895](maschinentag.r895.codex-probes.md) an der Testbindung bestätigt weiterhin den Ausgangsfall. Bs Abort setzt As Abbruchzeichen und storniert die Task, ohne `_stop_came` aufzurufen. V6 erreicht beide Zweige in `gateway.py:14259–14286`. Die acht Stopps stehen in `command_policy.py:2031–2032`. `_stop_came` wird auch für die drei Abschaltungen gerufen. Dort den Befehl unterscheiden und die bisherige Wirkung von `client.stop_came` und `_settling_ends` behalten.

Der Versuch verwendet `Writer.send`, `arrives` und die echte Pipe. Die Antworten des Kindes sind vorgegeben. Der Leseversuch des Kindes folgt auf den Stoppeingang. In der Gegenprobe holt sich erst der Schreibthread den Vergleichsstand. Das übersieht einen inzwischen gezählten Stopp. Bei MDI liegt bereits in `gw_lane.py:533` ein `await`.

```python
import os, struct, contextlib, threading, time
from pathlib import Path
from unittest.mock import Mock
source = (Path.home() / "claude-work/perf-step/race6.py").read_text()
T = struct.Struct("=IId")
INF = float("inf")
exec(source[source.index("class Lost"):source.index("now=time.monotonic")])

def case(side, held, late=False):
    w = Writer.__new__(Writer)
    w.gen, w.came, w.owed_drop, w.open = 1, 0, 0, None
    w.lock = threading.Lock()
    w.s, w._say = Mock(), Mock()
    w.r, w.w = os.pipe()
    os.set_blocking(w.r, False)
    def get(words, n):
        if "ready" in words:
            return "ready", 0
        if side == "after":
            w.arrives()
        try:
            assert T.unpack(os.read(w.r, 16))[:2] == (1, n)
        except BlockingIOError:
            raise Lost("no answer")
        return "done", 0
    w._get = get
    mark = w.came
    if side == "before":
        w.arrives()
    try:
        return w.send(1, lambda: None, of={"held":held}, mark=None if late else mark)
    finally:
        os.close(w.r)
        os.close(w.w)

for held in (True, False):
    print("held", held, [case(t, held) for t in ("before","after")])
print("late snapshot", case("before", True, True))
```

```text
held True ['refused', 'back']
held False ['done', 'done']
late snapshot done
```

`held` ist hier vorgegeben. Beim Bau die Zuordnung selbst prüfen. Der Startteil von `jog_change` setzt `_stop_write` zurück (gateway.py:4453–4458), der geschuldete Jog-Stopp setzt es selbst (gw_lane.py:981–995). Für `follows` gibt es genau eine Aufrufstelle (gateway.py:8442–8449). Die Ausnahme gilt nur für die Längenkorrektur hinter dem eigenen M6, mit der Prüfung aus `gw_lane.py:320–334`. Sie garantiert keine Ausführung, wenn der Handler bereits vor dem Eintritt in die Folgeschreibung storniert wurde. Diesen Fall beim Bau getrennt testen.

## MT895-02 · Was die Sendesperre ordnet

Die ursprüngliche Probe aus R895 lieferte ohne Schlussprüfung erst `connected=false`, dann `true`. Mit erneuter Prüfung im Zug der Brücke blieb nur `false`. Das schließt den Fall der bereits **gesendeten** Abschaltung. Ist die Flanke schon reserviert, hat sie diesen Zug zuerst.

**Rest in C4.** `race6.py:129–149` wertet den Rückgabewert von `f.wait(.06)` nicht aus. Der Lastversuch ruft nur `opens()` auf, mit höchstens 0,2 ms angeforderter Verzögerung im Ziel. Er prüft weder `opens(stop=True)` noch einen erzwungenen Ablauf der Wartefrist. `hal_bridge.py:84–94,293–299,402–416,430–446` trennt 60 ms Warten auf die Sperre von 50 ms je Socketoperation. Verbindungsaufbau, Begrüßung und Rahmen können nacheinander anfallen.

**Lokale Gegenprobe.** Die Klasse `Beat` stammt unverändert aus Zeilen 110–135. Statt im Speicher endet der Rahmen über die wirkliche Sendemethode an einem privaten Unix-Socketpaar. Beim gewöhnlichen Auftrag halte ich die Flanke nach der Entscheidung bis zur Rückkehr von `opens` fest. Beim Stopp ist der Sendepuffer zunächst voll. Die Gegenseite liest nach 15 ms wieder. Die Zeiten beziehen sich auf den Empfang des Rahmens ab der Rückkehr von `opens`. Die gewöhnliche Variante hat dann bereits die 60 ms abgewartet.

```python
import time, threading, socket, json
from hal_bridge import HalBridge, _WD_IO_TIMEOUT
now = time.monotonic
from pathlib import Path
source = (Path.home() / "claude-work/perf-step/race6.py").read_text()
exec(source[source.index("class Beat:"):source.index("def stress(")])

def trial(stop):
    b = Beat()
    tx, rx = socket.socketpair()
    tx.settimeout(_WD_IO_TIMEOUT)
    rx.settimeout(1)
    b.br._wd_sock = tx
    b.br._wd_state = "admitted"
    start, resume = threading.Event(), threading.Event()
    result = []
    def send(m):
        start.set()
        if not stop:
            assert resume.wait(1)
        result.append(HalBridge._watchdog_send_locked(b.br, m))
    b.br._watchdog_send_locked = send
    n = 0
    if stop:
        tx.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        tx.setblocking(False)
        try:
            while True:
                n += tx.send(b" " * 1024)
        except BlockingIOError:
            pass
        tx.settimeout(_WD_IO_TIMEOUT)
    task = threading.Thread(target=b.edge)
    task.start()
    assert start.wait(1)
    opened = b.opens(stop=stop)
    assert not b.flying.is_set()
    if stop:
        time.sleep(.015)
    resume.set()
    while n:
        n -= len(rx.recv(n))
    data = b""
    while not data.endswith(b"\n"):
        part = rx.recv(1024)
        assert part, result
        data += part
    msg = json.loads(data)
    elapsed = (now() - opened) * 1000
    task.join(1)
    assert result == [True] and b.open
    print("stop" if stop else "ordinary", "ms after open", round(elapsed, 2),
          "heartbeat", msg["heartbeat"], "connected", msg["connected"])
    tx.close()
    rx.close()

for stop in (False, True):
    trial(stop)
```

```text
ordinary ms after open 0.29 heartbeat True connected True
stop ms after open 16.41 heartbeat True connected True
```

Beide Male meldete die Brücke Erfolg. Die Probe belegt die späte Zustellung am Socket. Die Änderung am Pin erfolgt erst beim Verarbeiten in `hal_watchdog.py:296–335`. Für die Zeitrechnung genügt ein möglicher Verlauf. Letzte wirksame Flanke bei 0 ms, Jog-Stopp öffnet bei 33 ms, die laufende Flanke wird bei 49 ms wirksam. Ohne weitere Flanke verschiebt sich das rechnerische Ende des Pulses von 500 auf 549 ms. Die Sim und die lokale Fräsenkonfiguration lösen auf beiden Flanken aus (`examples/sim_config/hallib/lcnc_webui.hal:35–39`, Config `7c0f71f`, `lcnc_webui.hal:16–22`). Siehe [LinuxCNC zu den Flanken des nachtriggerbaren Oneshot](https://linuxcnc.org/docs/2.9/html/man/man9/oneshot.9.html). Das Beispiel setzt weiter hohes `connected` voraus und ist keine Messung der Abschaltzeit.

**Prüffall für den Bau.** Eine Sendesperre kann auch den ersten Versuch der Abschaltung scheitern lassen. Fortsetzung mit derselben Klasse, jetzt wieder mit Speicherziel. Das Setzen von `lost` und der Versuch über die zeitbegrenzte Produktmethode ersetzen hier bewusst das unbegrenzt wartende `Beat.is_lost`.

```python
start, resume = threading.Event(), threading.Event()
def late():
    start.set()
    assert resume.wait(1)
b = Beat(late)
tick = threading.Thread(target=b.edge)
tick.start()
assert start.wait(1)
with b.small:
    b.lost = True
first = b.br.watchdog_send({"connected": False})
resume.set()
tick.join(1)
assert not tick.is_alive()
print("low delivered", first, "frames", [m["connected"] for _,m in b.frames])
b.edge()
print("after tick", [m["connected"] for _,m in b.frames])
assert first is False and [m["connected"] for _,m in b.frames] == [True,False]
```

```text
low delivered False frames [True]
after tick [True, False]
```

Im Verlustzustand daher das Absenken ohne Heartbeat-Wechsel erneut versuchen, auch wenn der erste Versuch die Sperre verfehlt hat. Eine erfolgreiche Absenkung darf kein älterer Rahmen überholen. Beim Einbau getrennt prüfen, ob die laufende Flanke im ersten Abschnitt vor A1 oder während der erlaubten Takte in A2 vor A3 begann. Den Abschluss auch im Fehlerpfad signalisieren, die letzte Frage nach jedem Warten neu stellen und die kleine Sperre frei von HAL-I/O halten.
