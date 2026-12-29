# R900 · Befehlsprozess · Rückweg und Buchungen

29. Dezember 2026. Paket `23aaccb5..16d525088a2b220b898ae0c45a5e3306586672b7`, seit R899 `85d970ea..16d52508`. Getrennte Auszüge mit `git archive`. Pfade und Zeilennummern gelten für `lcnc-gateway/` am Paketkopf. Die Proben verwenden die Testbindung aus `test_regain._Regain` mit dem echten Prozess und dessen privater Pipe und Socketverbindung. Sie schicken nichts an eine Maschine. Der Status der Testbindung folgt der zuletzt gemeldeten Nummer. Ihre simulierte Verriegelung gilt in den normalen Fällen wie im Bestandstest als bereits bestätigt. Die beiden Fehlerfälle zur Zeitklammer ersetzen diese Vorgabe ausdrücklich.

## MT-I423 · Die gelesene Pufferzeile kann eine andere sein

`gw_regain.py:173–192` sucht in der gesamten Datei nach einem Treffer. Bei LinuxCNC 2.9.4 überspringt [die Auswahl des Puffers](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms_cfg.cc#L592-L609) eingerückte Zeilen und merkt sich die erste passende Definition. [Der CMS-Konstruktor](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms.cc#L344-L361) erkennt die Option als ganzes Wort im dafür ausgewerteten Teil der Zeile, nach Umwandlung in Großbuchstaben. Eine Wortgrenze im regulären Ausdruck genügt dafür nicht.

| Inhalt für `emcCommand` | Ergebnis der Probe |
|---|---|
| Eine gewöhnliche Zeile ohne Warteschlange | Rückweg verweigert, wie erwartet |
| Erste Zeile ohne Warteschlange, zweite mit `queue` | Rückweg erfolgreich |
| Eingerückte Zeile mit `queue`, reguläre Zeile ohne | Rückweg erfolgreich |
| Nur `no-queue` als Option | Rückweg erfolgreich |
| Ohne Warteschlange verbunden, Datei erst nach dem Verlust auf `queue` geändert | Rückweg erfolgreich |

Bei jedem falschen Ja lief `_one_attempt` bis einschließlich `done`. Die Testbindung bestätigt den E-Stop. Damit ist die Annahme der Konfiguration nachgewiesen. Was eine reale Task bei unterschiedlichen Konfigurationen tun würde, ist damit offen.

Für Q900-4 die von Task und beiden Schreibern verwendete Konfiguration an die Instanz binden. Die heute unter einem Pfad gelesenen Bytes belegen rückwirkend keine Eigenschaft des alten Puffers. Nur eindeutig unterstützte Konfigurationen akzeptieren, bei Änderungen oder unbekannter Zuordnung gesperrt bleiben. Die Gegenprobe muss auch eine Änderung der INI oder NML-Datei im laufenden Betrieb erfassen. Der Nachweis für E, die identische Instanz und das gemeinsame Ruhebild bleiben nötig.

## MT-I424 · Ein schon begonnener Verbindungsaufbau übergeht den Verlust

`test_loss_while_connecting` widerruft den Link wie nach fünf misslungenen Statusabfragen. Das bisherige Kind lebt noch. Die normale Neuverbindung prüft `is_lost()` in `gw_instance.py:361–370`. Während der folgenden Erreichbarkeitsprüfung beendet die Probe genau dieses Testkind und wartet auf dessen Verlustmeldung. Danach kehrt die Erreichbarkeitsprüfung erfolgreich zurück. Die Instanz ist dieselbe.

`_try_connect_lcnc` veröffentlicht den Ersatz über `gw_instance.py:439–445` ohne `proven`. Ergebnis der Probe ist `(True, 'the writer process ended', ['mdi'])`. Ein neuer Client erhält über `_receipt_right`, `_arm_refusal` und `_arm` ein Recht am neuen Link. Mit diesem Recht nimmt `_cmd_blocking` den ersten MDI-Befehl an. Die Probe setzt wie ein bereits quittierter Client hinter dem Dispatcher an, ohne WebSocket oder vollständige Bedienfolge. Das Befehlsprotokoll enthält keinen vorherigen E-Stop. Der HAL-Rahmen bleibt dabei korrekt auf `connected=False`.

Die normale Veröffentlichung mit der Verlustmeldung synchronisieren. Hat sich die Epoche seit Beginn geändert oder gilt der Verlust, den Kandidaten schließen. Erst die geprüfte Rückkehr darf einen verwendbaren Schreiber bereitstellen. Den Schutz auch an der letzten Schreibentscheidung prüfen. Ein erneuter ungeschützter Blick vor dem Veröffentlichen lässt wieder eine Lücke.

## MT-I425 · Ein Poll kann einen gelösten Anspruch wieder einsetzen

`test_second` beendet das Ersatzkind unmittelbar nach der Veröffentlichung im Rückweg. Der zweite Verlust hält den ungeklärten Anspruch, `done` bleibt aus. Weder `release` noch ein Herzschlag noch der Reset-Impuls heben die Sperre. `test_good` bestätigt den Normalfall mit Freigabe des Anspruchs und weiterhin gehaltenem E-Stop.

`test_claim` erzwingt eine andere Reihenfolge mit zwei Threads. Der neue Link ist veröffentlicht. Der Poller liest darauf einen noch ungeklärten Anspruch und ermittelt sein Ergebnis. Während der Poller vor dem Eintragen wartet, entfernt der erfolgreiche Rückweg diesen Anspruch unter `_link_lock` (`gw_regain.py:199–212`). Der Poller hat denselben, weiterhin gültigen Link. Deshalb ersetzt er die Liste durch seine alte Auswahl (`gw_start.py:192–208`). Der Anspruch steht wieder auf der Liste, auch nach `_machine_proven_at_rest` und drei weiteren Ruhepolls. Die Probe ersetzt beim Aufräumen allein `_connection_made`, um keine HAL-Verbindung herzustellen.

Ein `unknown` wird vom normalen Ruhebeweis nie aufgelöst. Das kann etwa die Zuschaltung der Kompensation dauerhaft sperren (`gateway.py:10786`). Beim Anwenden unter der Sperre nur die nachgewiesenen Einträge aus der aktuellen Liste entfernen und Markierungen ausschließlich auf noch vorhandene Einträge anwenden. Alternativ die Berechnung mit einer Version der Anspruchsliste absichern. Der Linkvergleich allein reicht hier nicht.

## MT-I426 · Die Fehlerpfade von Scan und Antasten übernehmen die vorige Nummer

Die erfolgreichen Buchungen und `wait_complete` bekommen `called.after` (`gw_lane.py:819–856`). Die Ausnahme liegt in `gw_scan.py:125–149` und `gateway.py:7335–7336`. Der Fehlerpfad ruft `raised(e)` auch für `_Unproven` auf (`gw_lane.py:669–687`). Nach dem Verlust bleibt der bisherige Link bis zum Wechsel lesbar.

Beide Proben schreiben zuerst eine MDI-Zeile mit Nummer 41. Beim nächsten Aufruf beendet sich das Kind in der Testanbindung, vor der Meldung seiner Nummer. Der aufrufende Code bekommt korrekt `_Unproven`. Beim Scan verbucht der echte Hook trotzdem 41. Ein Ruhebild mit Echo 41 stellt den Scan auf `ended`. Beim Antasten verwendet die Probe die Hooks aus dem Handler mit 12° Ausgangsdrehung. Derselbe alte Beleg löscht die Beobachtung (`gw_lane.py:225–246`). Dieser Fall betrifft die Beobachtung des Vorgangs. Er belegt keine fälschlich aktivierte Kompensation.

Das belegte Ausbleiben einer Schreibung und einen ungeklärten Ausgang getrennt behandeln. Bei ungeklärter Schreibung ohne eigene Nummer darf das vorige Echo keine Beendigung beweisen. Beim Wechsel der Verbindung die verbleibende Ungewissheit kenntlich machen.

## MT-I427 · Der Stopp wartet auf die NML-Datei

`gw_regain.py:149–156,176–192` führt die Dateiprüfung im Verbindungspool aus. Dabei hält `_errand_turn` die Befehlssperre (`gw_turn.py:58–74`). `test_file` hält ausschließlich das Öffnen der temporären NML-Datei an. Nach 150 ms meldet `stop_waits()` einen wartenden Stopp. Erst nach dem Öffnen kommt `gateway._stop_turn` hinein. Der Versuch prüft die Reihenfolge an der Befehlssperre. Die HAL-Kette ist hier bereits gefallen.

Den Dateiteil außerhalb der gesperrten Phase ausführen oder die Sperre dafür nach 3b-3 an Stopps verleihen. Vor dem E-Stop Verlustepoche, Verbindung und Bindung an den gelesenen Stand nochmals prüfen. Ebenso die vorbereitenden Lesezugriffe im Verbindungsaufbau berücksichtigen.

## MT-I428 · Ein ungültiger Zeitstempel kann die Suche beenden

Diese beiden Fälle sind gezielte Fehler der Eingabedaten. Der reguläre Leser liefert eine monotone Zeitklammer (`hal_reader.py:246–260`). Die Bridge nimmt Snapshot-Werte als solche entgegen (`hal_bridge.py:521–528`). `gateway.py:2523–2527` gibt das erste Element der Klammer weiter. `gw_regain.py:136` fragt es vor dem geschützten Versuch ab.

Mit `latch_read=["bad","read"]` endet der einzige Suchtask durch `TypeError`. Mit einer zehn Sekunden in der Zukunft liegenden Klammer bestätigt `_tripped()` bereits unmittelbar nach Verlust die Sekunde Wartezeit. Nur zwei endliche, geordnete Messzeiten bis höchstens zum Empfang akzeptieren. Ungültige Lesungen als fehlenden Beleg behandeln und die Suche auch nach einem Lesefehler fortsetzen.

## Wiederholung und Umfang

Am Reparatur-Commit `5c7888fc` liefen alle 24 Gegenproben aus [R898](maschinentag.r898.codex-probes.md) und [R899](maschinentag.r899.codex-probes.md) unverändert grün. Am Paketkopf brauchen drei der früheren Fälle einen dritten Parameter für `Gate.passes`. Der alte Test `test_image` importiert den entfernten `CommandChannel`. Für die Wiederholung am Kopf enthält `test_r898ported.py` die zehn anderen Fälle, mit `def note(order, word, give=None)` und `return real(order, word, give)`. Die Antwortzuordnung des neuen Schreibers prüft unter anderem `TestLinuxCNCsAnswer`. Die 13 Fälle aus R899 sind unverändert.

Im separaten Auszug die Blöcke unter `lcnc-gateway/local_probe/` ablegen und in `lcnc-gateway/` mit der Projektumgebung ausführen. Der erste Lauf bestand mit 526 Tests und 911 Untertests. Beim zweiten bestanden die drei Kontrollen `plain`, `good` und `second`. Elf weitere Fälle zeigten die sechs Befunde. Kein eigener VM-, Maschinen- oder Gate-Lauf.

```sh
python3 -B -m pytest -p no:cacheprovider -o addopts= -q \
  test_command_writer.py test_writer_contract.py test_writer_lane.py test_regain.py \
  test_hal_chain.py test_write_gate.py test_serial_compare.py test_stop_order.py \
  test_write_right.py test_link_ownership.py test_path_kinds_worker.py \
  local_probe/test_r898ported.py local_probe/test_r899.py
python3 -B -m pytest -p no:cacheprovider -o addopts= -q local_probe/test_r900.py
```

### test_r900.py

```python
import asyncio
import os
import signal
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch
from test_regain import _Regain
import gw_regain, gw_start, gw_instance, gw_link, gw_lane, gw_scan, gw_state, gateway

CONTROLLER_RESTS = True
BUF = "B emcCommand SHMEM localhost 8192 0 0 1 16 1001 TCP=5005 xdr "
PLAIN = BUF + "confirm_write serial\n"
QUEUED = BUF + "queue confirm_write serial\n"


class TestProbe(_Regain):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(gw_start, "_source_claims", []))

    def queue(self, text):
        self.file(self.nml, text)
        self.connected()
        gw_regain.writer_lost("probe")
        why = asyncio.run(gw_regain._one_attempt())
        assert why and not self.back() and self.done == 0, (why, self.back(), self.done, self.names())

    def test_plain(self):
        self.queue(PLAIN)

    def test_duplicate(self):
        self.queue(PLAIN + QUEUED)

    def test_indented(self):
        self.queue("  " + QUEUED + PLAIN)

    def test_part(self):
        self.queue(BUF + "no-queue confirm_write serial\n")

    def test_claim(self):
        self.connected()
        claim = gw_start._claim_start("mdi")
        claim.state = "unknown"
        gw_regain.writer_lost("probe")
        ready, reading, finished = (threading.Event() for _ in range(3))
        publish, done = gw_link._publish_link, gw_start.controller_done

        def published(*args):
            link = publish(*args)
            ready.set()
            assert reading.wait(3)
            return link

        def deciding(*args):
            result = done(*args)
            reading.set()
            assert finished.wait(3)
            return result

        def recover():
            try:
                return gw_regain._regained()
            finally:
                finished.set()

        async def both():
            worker = asyncio.create_task(asyncio.to_thread(recover))
            assert await asyncio.to_thread(ready.wait, 3)
            link = gw_link.link()
            link.stat.poll()
            gateway._release_after_poll(time.monotonic(), link)
            assert await worker and self.back()
            with patch.object(gateway, "_connection_made", lambda: None):
                gateway._machine_proven_at_rest()
            for _ in range(3):
                link.stat.poll()
                gateway._release_after_poll(time.monotonic(), link)
            self.assertNotIn(claim, gw_start._source_claims)

        with patch.object(gw_link, "_publish_link", published), patch.object(gw_start, "controller_done", deciding):
            asyncio.run(both())

    def test_loss_while_connecting(self):
        old = self.connected()
        gw_link._revoke_link("5 status polls failed")

        def reachable():
            os.kill(old.cmd.pid, signal.SIGKILL)
            until = time.monotonic() + 2
            while self.back() and time.monotonic() < until:
                time.sleep(0.002)
            assert not self.back()
            return True

        with patch.object(gw_instance, "_nml_connectable", reachable):
            ok = gw_instance.try_connect_lcnc()
        if ok:
            client = gateway.ClientState(ip="local", ws=None)
            arm = gateway._receipt_right(client, "arm")
            assert gateway._arm_refusal(client, arm) is None
            assert gateway._arm(client, arm.link)
            mark = gw_state._write_right.set(gateway._receipt_right(client, "mdi"))
            try:
                asyncio.run(self.write("G0 X1"))
            finally:
                gw_state._write_right.reset(mark)
        assert self.chain.beat().decide() == {"connected": False}
        assert not self.back() and not self.names() and not ok, (ok, self.chain.lost, self.names())

    def test_scan(self):
        conn = self.connected()
        self.enterContext(patch.object(gw_scan, "_scan_run", None))
        self.enterContext(patch.object(gw_state, "_look", lambda *_: SimpleNamespace(ready=False)))
        grid = {str(3050 + k): x for k, x in enumerate([0, 20, 0, 20, 3, 3])}

        async def both():
            await self.write("G0 X1")
            previous = conn.cmd.serial
            async with gw_link._get_cmd_lock():
                with self.assertRaises(gw_lane._Unproven):
                    await gw_lane._cmd_blocking(conn, gw_link.CmdOp("mdi", ("die",)), wait=None,
                                                **gw_scan._scan_run_watch(conn, grid))
            run = gw_scan._scan_run
            conn.stat.poll()
            gw_scan._scan_run_step(time.monotonic(), conn)
            assert not self.back()
            assert run is None or run.serial is None, (previous, run.serial, run.state)

        asyncio.run(both())

    def test_turn(self):
        self.fields.update(rotation_xy=12.0, g5x_index=1, g5x_offset=(0, 0, 0))
        self.enterContext(patch.object(gw_lane, "_probe_turn", None))
        conn = self.connected()

        async def both():
            await self.write("G0 X1")
            previous = conn.cmd.serial
            async with gw_link._get_cmd_lock():
                with self.assertRaises(gw_lane._Unproven):
                    await gw_lane._cmd_blocking(
                        conn, gw_link.CmdOp("mdi", ("die",)), wait=None,
                        began=lambda: gw_lane._probe_turn_begins(conn, False),
                        written=gw_lane._probe_turn_written,
                        raised=lambda _e: gw_lane._probe_turn_written(gw_link._cmd_serial(conn.cmd)))
            p = gw_lane._probe_turn
            conn.stat.poll()
            gw_lane._probe_turn_tick(conn)
            assert not self.back()
            assert p and p.serial is None and gw_lane._probe_turn is p, (
                previous, p.serial, gw_lane._probe_turn)

        asyncio.run(both())

    def test_good(self):
        self.connected()
        gw_regain.writer_lost("probe")
        claim = gw_start._claim_start("mdi")
        claim.state = "unknown"
        assert not self.chain.connected
        assert asyncio.run(gw_regain._one_attempt()) is None
        assert self.back() and self.done == 1 and self.chain.held
        assert not self.chain.connected and not gw_start._source_claims
        assert self.names() == ["state"]

    def test_changed_file(self):
        self.file(self.nml, PLAIN)
        self.connected()
        gw_regain.writer_lost("probe")
        self.file(self.nml, QUEUED)
        why = asyncio.run(gw_regain._one_attempt())
        assert why and not self.back(), (why, self.back(), self.done, self.names())

    def test_file(self):
        self.connected()
        gw_regain.writer_lost("probe")
        entered, released = threading.Event(), threading.Event()
        real = open

        def slow(path, *args, **kw):
            if path == self.nml and not released.is_set():
                entered.set()
                assert released.wait(4)
            return real(path, *args, **kw)

        async def go():
            attempt = asyncio.create_task(gw_regain._one_attempt())
            assert await asyncio.to_thread(entered.wait, 3)

            async def stop():
                async with gateway._stop_turn():
                    return not released.is_set()

            waiting = asyncio.create_task(stop())
            try:
                await asyncio.sleep(0.15)
                stuck = gw_link._get_cmd_lock().stop_waits()
            finally:
                released.set()
            early = await waiting
            await attempt
            assert early, (early, stuck)

        with patch("builtins.open", slow):
            asyncio.run(go())

    def test_bad_read(self):
        self.connected()
        gw_regain.writer_lost("probe")
        self.enterContext(patch.object(gw_regain, "_regain_told",
                                       gw_regain._regain_told._replace(latch=gateway._latch_read)))
        bad = {"type": "snapshot", "trip_latched": True, "latch_read": ["bad", "read"]}
        self.enterContext(patch.object(gateway, "_reader_state_now", lambda: (bad, time.monotonic())))

        async def go():
            task = asyncio.create_task(gw_regain._regain())
            await asyncio.sleep(0.05)
            try:
                assert not task.done(), task.exception()
                assert not self.back()
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        asyncio.run(go())

    def test_future(self):
        self.connected()
        gw_regain.writer_lost("probe")
        now = time.monotonic()
        bad = {"type": "snapshot", "trip_latched": True, "latch_read": [now + 10, now + 11]}
        with patch.object(gateway, "_reader_state_now", lambda: (bad, now)), \
                patch.object(gw_regain, "_regain_told", gw_regain._regain_told._replace(latch=gateway._latch_read)):
            assert not gw_regain._tripped()

    def test_second(self):
        self.connected()
        gw_regain.writer_lost("probe")
        claim = gw_start._claim_start("mdi")
        claim.state = "unknown"
        publish = gw_link._publish_link

        def again(*args):
            link = publish(*args)
            link.cmd._lose("again")
            return link

        with patch.object(gw_link, "_publish_link", again):
            asyncio.run(gw_regain._one_attempt())
        assert not self.back() and self.done == 0
        assert gw_start._source_claims == [claim]
        self.chain.release(lambda: False)
        assert self.chain.beat().decide() == {"connected": False}
        assert self.chain.pulse(lambda: False).decide() is None
```

### Unabhängiger Vergleich der Bögen

Im Repository mit NumPy ausführen. Die behaltenen Indizes stimmten in allen 1.200 Fällen überein. Die gemeldete Beschleunigung habe ich nicht nachgemessen.

```python
import subprocess
from typing import List
import numpy as np

def read(rev):
    src = subprocess.check_output(["git", "show", rev+":lcnc-gateway/gcode_parse_worker.py"], text=True)
    scope = {"np": np, "List": List}
    exec(src[src.index("def _turning_points("):src.index("_WCS_CODES =")], scope)
    return scope["_rdp_keep"]

old, new = map(read, ("23aaccb5", "16d52508"))
rng = np.random.default_rng(900)
for i in range(1200):
    n, d = int(rng.integers(4, 37)), (3 if i%2 else 6)
    p = rng.normal(size=(n,d)).cumsum(axis=0)
    if i%5 == 0:
        p[-1] = p[0]
    if i%7 == 0:
        p[2] = p[1]
    if i%11 == 0:
        p[1,0] = np.nan
    t = rng.random(n).cumsum() if i%3 else None
    args = p, [n//2], 10.0**rng.uniform(-6,3), t, p.astype("f"), rng.random(d)
    assert old(*args) == new(*args), i
print("1200/1200")
```
