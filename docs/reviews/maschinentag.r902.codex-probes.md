# R902 · Befehlsprozess · Nachprüfung des Rückwegs

29. Dezember 2026. Geprüft am Kopf `ede30178e3193de7a51ae1fd5be113ae5babb8ad` aus `23aaccb5..ede30178`, Schwerpunkt `900e1aae..ede30178`. Pfade relativ zu `lcnc-gateway/`. Getrennter Commit-Auszug, lokale Testbindung und echte private Kindprozesse. Kein eigener Lauf an der Maschine, auf der VM oder im Gate.

## MT-I423 · Wortgrenzen im Befehlspuffer

LinuxCNC 2.9.4 zerlegt die Zeile mit [`separate_words` in rcs_print.cc](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/rcs/rcs_print.cc#L267-L285). Die Trennzeichen sind Leerzeichen, LF, CR und horizontaler Tabulator. [CMS schaltet die Warteschlange beim exakten Wort `QUEUE` ein](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/libnml/cms/cms.cc#L344-L361). In `gateway_util.py:299,302–305` akzeptiert `bytes.split()` zusätzlich vertikalen Tabulator und Seitenvorschub. Damit kann in einer kurzen, eindeutigen Zeile ohne Fortsetzung ein Wort als Option gelten, das CMS zusammen mit seinem Nachbarn liest.

Ersetzt wurde jeweils ein einziges Byte zwischen `xdr` und `queue`. Die [Standarddatei von LinuxCNC](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/configs/common/linuxcnc.nml#L9) ging im Ganzen durch `no_command_queue`. Der Weg über `_one_attempt` verwendet die Testzeile `test_regain.QUEUED` mit denselben Wörtern. Das Testkind bestätigt den E-Stop unabhängig vom Inhalt der NML-Datei. Die Probe belegt, was der Gateway-Prüfer freigibt. Sie simuliert keine Ausführung durch den echten Task-Prozess.

| Trennbyte | Eigenes Wort nach CMS-Regel | Gateway erkennt Warteschlange | Testbindung nach Verlust |
|---|---|---|---|
| `0x20` Leerzeichen | ja | ja | einmal `state`, einmal `done` |
| `0x09` Tabulator | ja | ja | einmal `state`, einmal `done` |
| `0x0b` vertikaler Tabulator | nein | ja | einmal `state`, einmal `done` |
| `0x0c` Seitenvorschub | nein | ja | einmal `state`, einmal `done` |

Der Vergleich aller 254 möglichen Einzelbytes außer NUL und LF an dieser Stelle ergab genau die beiden falschen Zusagen. Die einfache Abhilfe für den bewusst engen Leser ist, Dateien mit einem der beiden Bytes vor der Zeilenauswahl als unbelegt zu behandeln. In einer zweiten, nur im Test vorgeschalteten Prüfung bestanden damit alle fünf Trennerproben. Die Produktdateien blieben unverändert.

## MT-I423 · Alter und Zuordnung der INI

`gw_instance.py:341–352` weist die in R901 geänderte INI und bestehende symbolische Links ab. Die Zeitstempel der Dateien können jedoch älter bleiben als die Zuordnung des Pfads. [Task übernimmt den beim Start gelesenen Eintrag](https://github.com/LinuxCNC/linuxcnc/blob/v2.9.4/src/emc/task/emctaskmain.cc#L3188-L3193).

1. Zwei Konfigurationsverzeichnisse mit je einer `machine.ini` vor dem Instanzstart anlegen. Die aktive nennt eine Datei ohne Warteschlange, die bereitgestellte eine mit Warteschlange.
2. Nach dem simulierten Start, vor der ersten Gateway-Verbindung, das aktive Verzeichnis umbenennen und das bereitgestellte an seine Stelle setzen. Keine Datei bearbeiten und keinen symbolischen Link verwenden.
3. Der Verzeichniseintrag ist neu, die nun gefundene INI hat weiterhin die alte Statuszeit. Die Testbindung liest am selben Pfad den zweiten Eintrag. Der Versuch erreicht `state` und `done`.

Die Probe ersetzt die in der Testbindung leere INI-Auskunft für genau einen Schlüssel und setzt den Zeitpunkt des Instanzstarts. Alle Zeitstempel und Umbenennungen stammen vom Dateisystem. Ein beim Start festgehaltener effektiver NML-Pfad beziehungsweise ein an die Instanz gebundener Konfigurationsstand könnte die beiden Fälle trennen. Falls die Betriebsregel einen stabilen Verzeichnisbaum voraussetzt, diese Grenze ausdrücklich festhalten und den Tausch nur zusammen mit einem LinuxCNC-Neustart vorsehen. Eine pauschale Prüfung der Änderungszeiten aller Eltern würde auch gewöhnliche Schreibvorgänge an Nachbardateien treffen.

## MT-I426 und MT-I428

Die bekannten Fälle mit fehlendem Echo oder nicht lesbarem Status melden die geänderte Drehung einmal. Auch die Probe mit einer 401-stelligen Zahl im Lesefenster besteht. Der Herzschlag läuft weiter.

Ein Hinweis zur Formulierung über Messergebnisse in R902 bleibt. Der Vergleich in `test_measured_zero` hält G54, Startwinkel 17°, Endwinkel 0° und die Änderung von X von 5 auf 5,5 fest. Mit beiden Messschaltern aktiv gilt die X-Änderung auf derselben Verbindung als Beleg für die letzte Zeile der Routine (`gw_lane.py:249–251`, `test_calc_lifetime_gateway.py:1091–1104`). Nach Linkwechsel meldet `gw_lane.py:238–244` die Änderung einmal neutral. Das kann bei unbekanntem Verlauf sinnvoll sein. Die unten geprüfte Gleichheit beider Fälle stammt aus der Aussage in R902. Die Meldung behauptet keinen Stopp.

## Wiederholung

670 Tests und 878 Untertests bestanden. Auswahl aus R901, dazu `test_calc_lifetime_gateway.py` und die zehn R901-Gegenproben. Die 14 aus R900 liefen mit dem bereits in R901 angepassten Drehungs-Hook.

Für die sieben zusätzlichen Fälle den Python-Block im separaten Auszug als `lcnc-gateway/local_probe/test_r902.py` ablegen und in `lcnc-gateway/` mit der Gateway-Testumgebung starten. Leerzeichen und horizontaler Tab bestehen. Die beiden anderen Trennzeichen, der Bytevergleich, der Verzeichniswechsel und der Vergleich der Nullmessung zeigen die Abweichungen.

```sh
python -B -m pytest -p no:cacheprovider -o addopts= -q --tb=short local_probe/test_r902.py
```

```python
import asyncio
import os
import re
import time
from types import SimpleNamespace
from unittest.mock import patch
import test_calc_lifetime_gateway as calc
from test_regain import _Regain, QUEUED, PLAIN
import gw_regain, gw_instance
from gateway_util import no_command_queue

CONTROLLER_RESTS = True


def option(line):
    # ASCII, one B emcCommand line, under 240 bytes.
    words = re.findall(rb"[^ \n\r\t]+", line.upper())
    return b"QUEUE" in words[8:32]


class TestCommandBuffer(_Regain):
    def check(self, sep):
        data = QUEUED.replace("xdr queue", "xdr" + sep + "queue")
        self.file(self.nml, data)
        self.connected()
        gw_regain.writer_lost("probe")
        why = asyncio.run(gw_regain._one_attempt())
        actual = (no_command_queue(data.encode()) is None, self.back(), self.names(), self.done)
        want = (True, True, ["state"], 1) if option(data.encode()) else (False, False, [], 0)
        assert actual == want, (sep, why, actual, want)

    def test_space(self):
        self.check(" ")

    def test_tab(self):
        self.check("\t")

    def test_vertical_tab(self):
        self.check("\v")

    def test_form_feed(self):
        self.check("\f")


def test_one_byte():
    cases = []
    for i in range(1, 256):
        if i == 10:
            continue
        line = QUEUED.encode().replace(b"xdr queue", b"xdr" + bytes([i]) + b"queue")
        if no_command_queue(line) is None and not option(line):
            cases.append(i)
    assert not cases, cases


class TestPath(_Regain):
    def test_directory_rollout(self):
        active, staged, backup = (os.path.join(self.dir, p) for p in ("active", "staged", "backup"))
        old = self.nml + ".old"
        self.file(old, PLAIN)
        for d, name in ((active, old), (staged, self.nml)):
            os.mkdir(d)
            self.file(os.path.join(d, "machine.ini"), "[EMC]\nNML_FILE = " + name + "\n")
        self.ini = os.path.join(active, "machine.ini")

        def ini(path):
            with open(path) as f:
                name = f.read().split("=", 1)[1].strip()
            return SimpleNamespace(find=lambda s, k: name if (s, k) == ("EMC", "NML_FILE") else None)

        time.sleep(0.04)
        start = time.time()
        assert ini(self.ini).find("EMC", "NML_FILE") == old
        time.sleep(0.04)
        os.rename(active, backup)
        os.rename(staged, active)
        assert os.stat(self.ini).st_ctime < start < os.stat(active).st_ctime
        assert ini(self.ini).find("EMC", "NML_FILE") == self.nml
        with patch.object(gw_instance.linuxcnc, "ini", ini), patch.object(gw_instance, "_wall_start", lambda _: start):
            self.connected()
            gw_regain.writer_lost("probe")
            why = asyncio.run(gw_regain._one_attempt())
            assert not self.back(), (why, self.names(), self.done)


def test_measured_zero():
    messages = []
    for replace in (False, True):
        case = calc.AProbeThatStoppedTurned()
        case.setUp()
        try:
            case.probe(True)
            if replace:
                calc.use(case, cmd=calc._Cmd())
            case.over(rotation_xy=0.0, g5x_index=1, g5x_offset=(5.5, 6.0, 7.0))
            messages.append(case.said())
        finally:
            case.tearDown()
            case.doCleanups()
    assert messages == [[], []], messages
```
