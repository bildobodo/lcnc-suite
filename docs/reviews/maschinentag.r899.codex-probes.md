# R899 · Befehlsprozess · Protokoll und Gegenproben

29. Dezember 2026. Geprüft wurde `5f1df97e..85d970ea295da1cd4953dc0f8192ae98199822db` in einem getrennten `git archive`. Pfade und Zeilen beziehen sich auf `lcnc-gateway/` am Kopf. Der Schreiber ist noch nicht angeschlossen. Die Versuche laufen lokal mit dem echten Kindprozess über `fake_command_child.py`, privatem Socketpaar, Pipe und Testbindung. Sie bewegen keine Maschine.

## Ergebnis

`git diff --check` war sauber. Die sieben Testdateien und alle elf [Gegenproben aus R898](maschinentag.r898.codex-probes.md) bestanden zusammen mit 273 Tests und 624 Untertests. Von den 13 zusätzlichen Fällen unten bestanden zwei Kontrollen. Elf Fälle zeigen Abweichungen von den hier begründeten Erwartungen. Die Fälle mit absichtlich widersprüchlichen Aussagen prüfen die Grenzen der Schnittstelle. Sie sind kein Nachweis, dass das unveränderte Kind solche Nachrichten erzeugt.

## MT-I419 · Maschine Aus nach Freigabe

`test_off` hält das Kind nach seinem echten `ready` an. `Gate.passes` gibt `state(STATE_OFF)` frei. Dann nimmt `Gate.ending(link=…)` die Freigabe aus der Pipe zurück. Das Kind protokolliert keinen Aufruf. Das Ergebnis `TakenBack` ist richtig. Die Verlustmeldung fehlt, `lost=None` und `heard=[]`. Ein Link kann schon nach fünf fehlgeschlagenen Statusabfragen enden (`gateway.py:2106–2110`, `gw_link.py:429–436`). Daraus folgt weder ein Ende der Instanz noch die Ausführung von Maschine Aus.

`TakenBack` erbt von `Refused`. Dadurch setzt `command_writer.py:285–290` auch nach der Freigabe bei `owed=False` das interne `sent=True`. Gemäß v5 A6 den Beleg „nicht gesendet“ behalten und für diesen Stopp vor `closes()` den Verlust melden. Dafür `TakenBack` vor `Refused` behandeln und die Erwartung in `test_command_writer.py:357–386` für die Rücknahme nach Freigabe ändern. Die Kontrolle `test_reason_before` belegt die zulässige Ablehnung vor der Freigabe. Bei einem bereits geschuldeten Stopp gilt weiter die strengere Regel.

Ein zusätzlicher Schnittstellenfall ist `test_no_edge_after_begin`. Liefert erst das zweite `opens()` für einen geschuldeten Stopp `False`, läuft die Folge `opens, closes, begin, opens`. Es fehlt sowohl die Verlustmeldung als auch `over()`, weil der Zweig vor dem geschützten Abschnitt endet (`command_writer.py:273–292`). Das ist ein eingespritzter Fehler des Rückrufs. Beim Anschluss entweder diesen Ausgang ausschließen und absichern oder nach erfolgreichem `begin` auch hier aufräumen und den Verlust buchen. Nur tatsächlich geöffnete Abschnitte schließen.

## MT-I420 · Ein stummes Kind bleibt verfügbar

| Versuch mit 100 ms für einen normalen Auftrag und 500 ms für die Stille | Beobachtung |
|---|---|
| `test_silent_after_one` hält das Kind vor dem Auftrag an. Nach `NotSent` wartet die Probe weitere 800 ms ohne neuen Auftrag. | `lost=None`, keine Meldung, `_closed={1}` |
| `test_silent_after_drop` hält es nach `ready` an. Die letzte Frage lehnt ab, `drop` bleibt unbestätigt. | Mehr als 1,15 s lang nur `the writer is busy`, `_mute=None`, `_closed={1}`, kein Verlust |

`_read` wartet ohne Frist. Nur ein weiterer gewöhnlicher Auftrag prüft das Alter in `_asks`. Jedes empfangene Wort löscht `_mute`, und `_drop` beginnt keine neue Frist (`command_writer.py:207–231,300–320,407–410`). Die Bestätigung eines Abbruchs ist also auch nach einem späten `ready` noch offen. Die Frist für die jeweils geschuldete Antwort unabhängig von Folgeaufträgen überwachen. Vor der Verlustmeldung unter `_news` Generation, Auftrag und ausstehendes Wort erneut prüfen. Die Wartezeit des Aufrufs, eines Stopps oder der Zulassung ist keine solche Stille. Ein freies Kind ohne ausstehende Antwort braucht dafür keinen Timer.

## MT-I421 · Aussage und Auftrag müssen zusammenpassen

Die folgenden Gegenproben verändern gezielt einen Rückruf oder eine Nachricht. `test_taken_no_answer` ist die Kontrolle mit unverändertem Protokoll. Stirbt das Kind im Aufruf, kommt `Unknown` und der Verlust wird vor dem Schließen gemeldet.

| Fall | Eingriff und Ergebnis am Kopf |
|---|---|
| `test_contradictory_last` | Der Rückruf ruft `give()`, wartet auf das echte `called` und gibt dann einen Ablehnungsgrund zurück. Der Schreiber wirft `Refused`, also ein falsches `NotSent` trotz Aufruf. |
| `test_wrong_base` | Das Kind beginnt mit 40 und sendet 41. Ein verändertes `called` mit `before=41, after=41, echo=None` wird als unveränderte Nummer übernommen. |
| `test_same_after_echo` | Ein verändertes `called` für Abort mit `before=after=40, echo=True` wird angenommen. Das Kind bildet bei gleicher Nummer immer `echo=None`. |
| `test_answer` | Der einzige Auftrag 41 wartet ohne Antwort. Ein eingeschobenes `answer(42, ERROR)` lässt `wait_complete(41)` sofort DONE liefern. Auftrag 42 existiert nicht. |
| `test_prior_dropped` | Die Probe unterdrückt nur `dropped(1)`. Schon `ready(2)` reicht dem Schreiber, um den folgenden Abort freizugeben. |

`command_writer.py:341–351` erkennt eine Ausnahme hinter `give`, übersieht aber den widersprüchlichen Rückgabewert. Die letzte Frage darf genau einmal freigeben oder ohne Freigabe ablehnen. Bei Vertragsbruch hinter der Freigabe ist `Unknown` mit Verlust die konservative Erwartung der Probe. Ein schon bezeugter Aufruf darf jedenfalls niemals zu `NotSent` werden.

`_reads` und `_heard` müssen vor einer Änderung von `serial`, `_answer` oder `_stage` die Beziehung zum Auftrag prüfen (`command_writer.py:93–103,222–239,374–382,420–431`). `before` muss zur letzten eigenen Nummer passen. Für `echo` nur echte boolesche Werte oder `None` zulassen, bei gleicher Nummer nur `None`. Kein starres Inkrement fordern, denn `program_open` kann zweimal senden. Eine Antwort muss die tatsächlich vorhandene eigene Nummer des Kindes und einen gültigen Endzustand tragen (`command_child.py:105–118,137–144`). Ein wirklich dazwischen gesendeter Stopp bleibt zulässig. Gemäß v4 A7 darf der nächste Stopp sofort bestellt werden. Erhält er sein `ready` vor dem noch ausstehenden `dropped`, ist die Reihenfolge gebrochen. Dann vor der Freigabe den Schreiber verlieren.

## MT-I422 · Fehlstart räumt den Prozess nicht zuverlässig ab

`test_high_fd` dupliziert den Elternsocket auf einen freien Deskriptor ab 1100. `select.select` wirft `ValueError: filedescriptor out of range in select()`. Vor dem Aufräumen durch die Probe zeigt `poll() == None` ein noch laufendes Kind und `_pipe == (11, 13)` die offenen Enden. Das kann auch bei einem gültigen hohen Deskriptor passieren. Beide Seiten verwenden `select.select` (`command_writer.py:147`, `command_child.py:60`). Hier eignet sich etwa `poll`.

`test_bad_hello` entfernt gezielt `serial` aus dem empfangenen `hello`. Es entweicht `KeyError` aus Zeile 156. Erzeugung der Ressourcen, Prüfung aller Felder und Start des Lesers in einen gemeinsamen Fehlerpfad nehmen (`command_writer.py:136–159`). Bei Fehlschlag Socket und Pipe schließen, Kind beenden und abholen, `Lost` melden. Beim erfolgreichen Start Prozess-ID, Seriennummer, NML-Datei und Form der Instanz prüfen. Eine unbekannte Instanz ist kein Gleichheitsnachweis für den Rückweg.

## Wiederholung

Den Python-Block unten als `local_probe/test_r899.py` im ausgepackten `lcnc-gateway/` ablegen. Den Testblock aus R898 entsprechend als `local_probe/test_r898.py` ablegen. Unter Linux mit der Projektumgebung und freien lokalen Unix-Sockets aus diesem Verzeichnis ausführen.

```sh
python3 -B -m pytest -p no:cacheprovider -o addopts= -q \
  test_command_writer.py test_command_channel.py test_write_gate.py test_serial_compare.py \
  test_command_lock.py test_jog_lease_gateway.py test_stop_order.py local_probe/test_r898.py
python3 -B -m pytest -p no:cacheprovider -o addopts= -q local_probe/test_r899.py
```

```python
import fcntl
import json
import socket
import sys
import test_command_writer as tw
import time
from unittest.mock import patch
import command_writer as cw
from write_gate import Gate, Order
from test_command_writer import _Writer


class TestProbe(_Writer):
    def test_silent_after_one(self):
        w = self.writer(limits=(0.1, 5, 0.5))
        self.stopped(w)
        self.why(cw.NotSent, w)
        time.sleep(0.8)
        assert w.lost and len(self.heard) == 1, (w.lost, self.heard, w._closed)

    def test_silent_after_drop(self):
        w = self.writer(limits=(0.1, 5, 0.5))
        self.why(cw.Refused, w, begin=lambda: self.stopped(w), last=lambda _g: "no")
        t0 = time.monotonic()
        replies = []
        while time.monotonic() - t0 < 1.15 and w.lost is None:
            replies.append(self.why(cw.NotSent, w))
        assert w.lost and len(self.heard) == 1, (replies, w._mute, w._closed)

    def test_contradictory_last(self):
        w = self.writer()

        def last(give):
            give()
            end = time.monotonic() + 1
            while w._result is None and time.monotonic() < end:
                time.sleep(0.001)
            assert w._result and w._result["w"] == "called"
            return "no"

        with self.assertRaises(cw.Unknown):
            self.write(w, last=last)
        assert w.lost and len(self.names()) == 1

    def test_same_after_echo(self):
        w = self.writer(json.dumps({"after": 40}))
        with self.assertRaises(cw.Unknown):
            self.write(w, "abort", (), stop=True)
        assert w.lost and len(self.names()) == 1

    def test_wrong_base(self):
        w = self.writer(json.dumps({"before": 41, "echo": None}))
        with self.assertRaises(cw.Unknown):
            self.write(w)
        assert w.lost and len(self.names()) == 1

    def test_no_edge_after_begin(self):
        w = self.writer()
        events = []

        def opens():
            events.append("opens")
            return "begin" not in events

        with self.assertRaises(cw.NotSent):
            w.write(
                "abort",
                (),
                stop=True,
                owed=True,
                begin=lambda: events.append("begin"),
                last=lambda give: give() and None,
                over=lambda: events.append("over"),
                opens=opens,
                closes=lambda: events.append("closes"),
            )
        assert w.lost and self.heard, (events, w.lost, self.heard)

    def test_high_fd(self):
        real = socket.socketpair

        def higher(*args):
            a, b = real(*args)
            with a:
                return socket.socket(fileno=fcntl.fcntl(a, fcntl.F_DUPFD_CLOEXEC, 1100)), b

        w = cw.CommandWriter(1, [sys.executable, "-B", tw.CHILD, self.log, ""])
        try:
            with patch.object(socket, "socketpair", higher):
                try:
                    w.start()
                except Exception as exc:
                    assert isinstance(exc, cw.Lost) and w._proc.poll() is not None, (
                        exc,
                        w._proc.poll(),
                        w._pipe,
                    )
        finally:
            w.close()

    def test_bad_hello(self):
        hear = cw.hear

        def incomplete(*args):
            msg = hear(*args)
            if msg["w"] == "hello":
                del msg["serial"]
            return msg

        w = cw.CommandWriter(1, [sys.executable, "-B", tw.CHILD, self.log, ""])
        try:
            with patch.object(cw, "hear", incomplete):
                with self.assertRaises(cw.Lost):
                    w.start()
                assert w._proc.poll() is not None and w._pipe == (-1, -1)
        finally:
            w.close()

    def test_answer(self):
        w = self.writer()
        n = self.write(w, args=("never",), wait=0.5).after
        with w._news:
            try:
                w._heard({"w": "answer", "g": w.gen, "serial": n + 1, "rc": 3})
            except cw.Broken:
                return
        assert w.wait_complete(n, 0.01) == cw.NO_ANSWER

    def test_prior_dropped(self):
        w = self.writer()
        original = w._heard

        def filtered(msg):
            if msg["w"] != "dropped":
                original(msg)

        with patch.object(w, "_heard", filtered):
            self.why(cw.Refused, w, last=lambda _: "no")
            with self.assertRaises(cw.NotSent):
                self.write(w, "abort", (), stop=True)
            assert w.lost and not self.names()

    def test_off(self):
        w, gate, link = self.writer(), Gate(), object()
        order = Order(link=link, final=True)

        def last(give):
            why = gate.passes(order, lambda: None, give)
            with gate.ending("5 status polls failed", link=link):
                pass
            return why

        def opens():
            self.open += 1
            return True

        def closes():
            self.open -= 1

        with self.assertRaises(cw.TakenBack):
            w.write(
                "state",
                (3,),
                stop=True,
                begin=lambda: self.stopped(w),
                last=last,
                opens=opens,
                closes=closes,
                over=gate.taken,
            )
        assert self.calls() == []
        assert w.lost and self.heard == [(w.lost, True)], (w.lost, self.heard)

    def test_reason_before(self):
        w = self.writer()
        self.why(cw.Refused, w, "state", (3,), stop=True, last=lambda g: "changed")
        assert not w.lost and not self.calls()

    def test_taken_no_answer(self):
        w = self.writer()
        self.why(cw.Unknown, w, args=("die",))
        assert w.lost and self.heard == [(w.lost, True)]
```
