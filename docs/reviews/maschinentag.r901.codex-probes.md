# R901 · Befehlsprozess · Rückweg, Gast-Stopps und Antasten

29. Dezember 2026. Geprüft ist `900e1aae411f4887d0e9c67ffde2182983bdc33e` aus `23aaccb5..900e1aae`, insbesondere die vier Commits seit `16d52508`. Pfade im Folgenden relativ zu `lcnc-gateway/`. Alle Läufe mit der Testbindung im getrennten Commit-Auszug. Kein Zugriff auf eine Maschine oder die VM.

## Q901-1 · MT-I423 · Wie Task seine Warteschlange findet

LinuxCNC 2.9.4 [liest beim Start die INI](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3312-L3349), übernimmt [`[EMC] NML_FILE`](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3188-L3193) und öffnet [damit `emcCommand`](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L2897-L2904). Im Status steht der INI-Pfad. Die Bindung [reicht diesen Pfad durch](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/usr_intf/axis/extensions/emcmodule.cc#L351). Bei derselben Warteschlange trägt die Begründung für die Lesereihenfolge. [CMS vergibt die Nummer beim Einreihen](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms_in.cc#L1484-L1523), Task [liest den Befehl vor der Planung](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3393-L3406) und [übernimmt seine Nummer ins Echo](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3536-L3545). Für die Freigabe bleiben das Ruhebild und die Verriegelung nötig.

Drei Fälle erreichen hier trotzdem `_one_attempt → done` mit `why=None`, genau einem `state` und aufgehobenem Verlust. Die Testbindung bestätigt den E-Stop unabhängig von der Datei. Das zeigt, welche Konfiguration der Prüfer akzeptiert. Ob ein echtes Task bei verschiedenen Puffern ein passendes Echo liefern würde, bleibt offen.

| Probe | Warum der Beleg fehlt |
|---|---|
| `test_ini` | Beide NML-Dateien sind älter als der Instanzstart. Beim Start nennt die INI eine Datei ohne `queue`. Vor dem ersten Gateway-Connect wechselt der Eintrag auf die Datei der Bindung mit `queue`. `gw_instance.py:335–347,477–486` prüft das Alter allein an der jetzt geöffneten NML-Datei. Beide Vergleiche beim Kindstart und der Vergleich mit dem vorigen Schreiber stimmen. Die Probe ersetzt das in der Testbindung stets leere `ini.find` für den einen Schlüssel durch das Lesen der geschriebenen Datei. |
| `test_b_prefix` | Zuerst `B2 emcCommand SHMEM …` ohne Warteschlange, dann `B emcCommand SHMEM … queue`. [CMS nimmt den ersten Treffer mit Anfangszeichen B](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms_cfg.cc#L592-L609). Der [Konstruktor liest den Namen aus dem zweiten Wort](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms.cc#L277-L291). `gateway_util.py:288` zählt nur das ganze erste Wort `B` und wählt die zweite Zeile. |
| `test_long_line` | Eine einzige ASCII-Zeile mit allen gewöhnlichen Feldern, dann Leerzeichen und ab Byte 255 das Wort `queue`. [`LINELEN` ist 255](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/linuxcnc.h#L16-L18). [`fgets` liest maximal 254 Bytes je Stück](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms_cfg.cc#L562-L585). Bei der [Auswertung der Optionen](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms.cc#L344-L361) fehlt das Wort im gewählten Stück. `gateway_util.py:285–294` liest es mit. |

Den beim Start wirksamen NML-Pfad an die Instanz binden. Bei einem nachträglich geänderten oder nicht nachvollziehbaren Ursprung den automatischen Rückweg verweigern. Für die einfache, unterstützte NML-Form nur eindeutig auswertbare Zeilen zulassen. Mehrdeutige B-Zeilen und überlange Zeilen vor der Auswahl ablehnen. Bei der Längengrenze zählen die Bytes der Datei.

## Q901-2 · MT-I424, MT-I425 und MT-I427

Im Test wird der Verbindungsfaden an zwei Stellen angehalten. Jeder Durchlauf beginnt mit einem alten Jog und einem ungeklärten MDI-Anspruch. Der Gast nutzt `_stop_turn` und den Abort-Handler aus `_cmds_machine_state`. Für `jog_change` prüfe ich separat das Schreibrecht eines absichtlich bereits auf dem neuen Link bewaffneten Clients. Vor dem Gastzug wäre das Recht gültig, im Gastzug greift `STOP_CAME_FIRST` für seine eigene Empfangsnummer (`arming.py:147–154`). Die Prüfung bezieht sich auf den Startanteil am Schreibweg.

| Haltepunkt | Beobachtung |
|---|---|
| Nach `_publish_link`, vor `regain()` | Der neue Link ist sichtbar, der Verlust steht. Der Anspruch bleibt bis zur Rückkehr bestehen. Abort wird vor seinem Beginn abgewiesen, der alte Jog bleibt zunächst gebucht. Nur das eigene `state` geht hinaus. |
| Nach `regain()`, vor dem Rücksprung aus `_regained` | Abort geht hinter `state` hinaus und räumt den Jog. Der ungeklärte Anspruch ist bereits durch den belegten E-Stop gelöst. Die Kette bleibt gehalten. |
| Dort zusätzlich ein zweiter Verlust nach Abort | Der Abschluss der ersten Rückkehr läuft noch einmalig. Er hebt den neuen Verlust nicht auf. Die Kette bleibt unten. |

In allen drei Proben kann der Verbindungsfaden schon während des Gastzugs zurückkehren. `CommandLock.lent` wartet auf das Ende des Gasts (`command_lock.py:149–167`), bevor `gw_regain.py:167–169` den Abschluss aufruft. Danach sind die alten Bücher leer. Nur den anschließenden Verbindungsaufbau zu HAL habe ich in `_machine_proven_at_rest` ausgesetzt. Für einen falsch gebuchten Start fand ich keinen Beleg.

## MT-I426 · Geänderte Drehung bei bekannter Nummer ohne Echo

`command_writer.py:408–411` kennt bei fehlendem Echo oder unlesbarem Status die Nummer des Aufrufs. In beiden Proben ist sie 41. Ein Poll mit Echo 40 und unveränderter Drehung lässt die Beobachtung korrekt offen. Der erste Poll der neuen Verbindung zeigt dieselbe G54 mit 0° anstelle von 12°. `gw_lane.py:232–236` löscht die Beobachtung und liefert bei vorhandener Nummer keine Meldung. Zwei Aufrufe von `_probe_turn_tick` ergeben insgesamt null Meldungen. Stirbt das Kind ohne Nummer, kommt bei identischer Drehungsänderung genau eine Meldung.

Die Probe verwendet die Hooks aus `gateway.py:7336–7337`. Der Fehler des Aufrufs und die Drehungsänderung sind im Test getrennt vorgegeben. Die Nummer belegt hier keinen abgeschlossenen Aufruf. Den ungeklärten Ausgang beim `raised`-Hook getrennt von der Nummer speichern. Auf demselben Link weiter die Nummer prüfen. Beim Wechsel im selben Werkstückbezug die Änderung einmal neutral melden, ohne einen Abbruch als Ursache zu behaupten.

## MT-I428 · Grenze des Zahlenbereichs

Die ungültigen Zeiten aus R900 werden abgefangen. Ein zusätzlich eingespeister JSON-Wert `[0, 10**400]` (zweites Element als ausgeschriebene ganze Zahl) erreicht `math.isfinite` in `gateway_util.py:273`. Die Konvertierung wirft `OverflowError`. `_regain` schützt jetzt seinen Versuch. `_heartbeat_loop` in `gateway.py:909–910` endet schon im ersten Durchlauf. Der reguläre HAL-Leser liefert monotone Zeitwerte als Gleitkommazahlen. Dies ist eine Robustheitsprobe mit absichtlich fehlerhaftem Snapshot. Außerhalb des darstellbaren Zahlenbereichs ebenfalls `None` liefern und den nächsten Takt weiter auswerten.

## Wiederholung

596 Tests und 864 Untertests bestanden. Auswahl aus `test_command_writer`, `test_writer_contract`, `test_writer_lane`, `test_regain`, `test_hal_chain`, `test_write_gate`, `test_serial_compare`, `test_stop_order`, `test_write_right`, `test_link_ownership`, `test_scan_run`, `test_console_guard` sowie den früheren Gegenproben R898 bis R900. Die 14 aus R900 bestanden mit dem an den jetzigen Produkt-Hook angepassten `test_turn`. Die folgenden zehn zusätzlichen Tests prüfen die Sollwerte. Sechs scheitern am Kopf, die drei Gastproben und die Kontrolle ohne Nummer bestehen.

Im separaten Auszug des Kopfes aus `lcnc-gateway/` mit der Python-Umgebung der Gateway-Tests ausführen. Den folgenden Python-Block als `local_probe/test_r901.py` ablegen.

```sh
python -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short local_probe/test_r901.py
```

```python
import asyncio
import json
import os
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_regain import _Regain, PLAIN, QUEUED
import gw_instance, gw_link, gw_lane, gw_start, gw_state, gw_regain, gateway
from gateway_util import HeartbeatLife

CONTROLLER_RESTS = True


class TestProof(_Regain):
    def proof(self):
        self.connected()
        gw_regain.writer_lost("probe")
        why = asyncio.run(gw_regain._one_attempt())
        assert not self.back() and not self.done, (why, self.names(), self.done)

    def test_b_prefix(self):
        self.file(self.nml, "B2" + PLAIN[1:] + QUEUED)
        self.proof()

    def test_long_line(self):
        line = PLAIN.rstrip().ljust(254) + "queue\n"
        assert len(line.encode()) == 260
        self.file(self.nml, line)
        self.proof()

    def test_ini(self):
        old = os.path.join(self.dir, "old.nml")
        self.file(old, PLAIN)
        self.file(self.ini, "[EMC]\nNML_FILE = " + old + "\n")
        time.sleep(0.03)
        start = time.time()
        time.sleep(0.03)
        self.file(self.ini, "[EMC]\nNML_FILE = " + self.nml + "\n")
        assert os.stat(self.nml).st_ctime < start < os.stat(self.ini).st_mtime

        def ini(path):
            with open(path) as f:
                name = f.read().split("=", 1)[1].strip()
            return SimpleNamespace(find=lambda section, key: name if (section, key) == ("EMC", "NML_FILE") else None)

        with patch.object(gw_instance, "_wall_start", lambda _: start), patch.object(gw_instance.linuxcnc, "ini", ini):
            self.proof()

    def test_heartbeat(self):
        frame = json.loads(json.dumps(dict(type="snapshot", trip_latched=True, latch_read=[0, 10**400])))

        async def go():
            t = asyncio.create_task(gateway._heartbeat_loop())
            await asyncio.sleep(0.01)
            try:
                assert not t.done(), t.exception()
            finally:
                t.cancel()
                await asyncio.gather(t, return_exceptions=True)
        with patch.object(gateway, "_reader_state_now", lambda: (frame, time.monotonic())), \
                patch.object(gateway, "_hb_life", HeartbeatLife(2.0)):
            asyncio.run(go())

    def turn(self, call, expected_serial):
        self.fields.update(rotation_xy=12.0, g5x_index=1, g5x_offset=(0, 0, 0))
        self.enterContext(patch.object(gw_lane, "_probe_turn", None))
        old = self.connected()

        async def go():
            async with gw_link._get_cmd_lock():
                with self.assertRaises(gw_lane._Unproven):
                    await gw_lane._cmd_blocking(old, gw_link.CmdOp("mdi", (call,)), wait=None,
                        began=lambda: gw_lane._probe_turn_begins(old, False), written=gw_lane._probe_turn_written,
                        raised=lambda e: gw_lane._probe_turn_written(gw_lane._number_behind(e, old)))
            self.assertEqual(gw_lane._probe_turn.serial, expected_serial)
            self.fields.update(echo_serial_number=40)
            old.stat.poll()
            gw_lane._probe_turn_tick(old)
            assert gw_lane._probe_turn is not None
            self.fields.pop("echo_serial_number")
            self.fields["rotation_xy"] = 0.0
            await gw_regain._one_attempt()
            assert self.back()
            new = gw_link.link()
            new.stat.poll()
            message = Mock()
            with patch.object(gw_state, "_err_notes", SimpleNamespace(message=message)):
                gw_lane._probe_turn_tick(new)
                gw_lane._probe_turn_tick(new)
            assert message.call_count == 1, (call, expected_serial, self.names(), gw_lane._probe_turn)
        asyncio.run(go())

    def test_turn_number(self):
        self.turn("no echo", 41)

    def test_turn_unread(self):
        self.turn("no status", 41)

    def test_turn_missing(self):
        self.turn("die", None)

    def guest(self, before, loss=False):
        self.enterContext(patch.object(gw_start, "_source_claims", []))
        self.enterContext(patch.object(gateway, "_connection_made", lambda: None))
        self.enterContext(patch.object(gw_lane, "_jogs", type(gw_lane._jogs)()))
        old = self.connected()
        gw_lane._jogs.book(1, 0, 1, None, old)
        claim = gw_start._claim_start("mdi")
        claim.state = "unknown"
        gw_regain.writer_lost("probe")
        ready, release = threading.Event(), threading.Event()
        target, name = (gw_link, "_publish_link") if before else (gw_regain, "_regained")
        original = getattr(target, name)

        def paused(*a, **kw):
            result = original(*a, **kw)
            ready.set()
            assert release.wait(5)
            return result

        def finish():
            gateway._machine_proven_at_rest()
            self.is_done()

        async def go():
            attempt = asyncio.create_task(gw_regain._one_attempt())
            assert await asyncio.to_thread(ready.wait, 3)
            try:
                client = gateway.ClientState(ip="local", ws=None)
                assert gateway._arm(client, gw_link.link())
                right = gateway._receipt_right(client, "jog_change")
                assert not gw_state._right_word(right, ("jog",), None, gw_link._is_link)
                async with gateway._stop_turn(right.received):
                    assert gw_state._right_word(right, ("jog",), None, gw_link._is_link) == gw_state.STOP_CAME_FIRST
                async with gateway._stop_turn():
                    assert gw_link.link() is not old and self.done == 0
                    assert (claim in gw_start._source_claims) == before
                    token = gw_state._stop_write.set(True)
                    try:
                        stop = gateway._cmds_machine_state("abort", {"cmd": "abort"}, False, None)
                        if before:
                            with self.assertRaises(gw_state._WriteRefused):
                                await stop
                            assert 1 in gw_lane._jogs.rows
                        else:
                            assert (await stop)["ok"]
                            assert not gw_lane._jogs.rows
                            if loss:
                                gw_link.link().cmd._lose("second loss")
                    finally:
                        gw_state._stop_write.reset(token)
                    release.set()
                    await asyncio.sleep(0.03)
                    assert self.done == 0
            finally:
                release.set()
            await attempt
            assert self.done == 1 and not gw_lane._jogs.rows and not gw_start._source_claims
            assert self.names() == (["state"] if before else ["state", "abort"])
            assert self.chain.held and not self.chain.connected and self.back() == (not loss)

        with patch.object(target, name, paused), patch.object(gw_regain, "_regain_told",
                gw_regain._regain_told._replace(done=finish)):
            asyncio.run(asyncio.wait_for(go(), 9))

    def test_before(self):
        self.guest(True)

    def test_after(self):
        self.guest(False)

    def test_lost_again(self):
        self.guest(False, True)
```
