# R840 · Codex · Vergleichsbilder, Backend-Verteiler und Stopps · 27. Dezember 2026

Geprüft im temporären Archiv von `efd38874ba1ae1490f56cc0e53bd87c7c41b16b5`. Basis `416ff644`. `git diff --check 416ff644..efd38874` sauber. Die Tests verwenden die Python-Umgebung des Gateways und dessen Fake-Bindung. Keine eigene Messung an LinuxCNC, kein CI- oder Merge-Gate-Lauf.

## Vergleichsbilder

Alle 25 geänderten PNGs aus `git diff --name-only 416ff644..efd38874 -- '*.png'` beiderseits dekodiert und die neuen Bilder einzeln angesehen. Unter `lcnc-webui/src` gibt es kein Delta. Die 15 Jog-Bilder zeigen die gewählte XYZ-Gruppe und die Wahl AC bzw. ABC. Auch bei gesperrten Richtungen bleibt Stop sichtbar. Auf der veralteten Ebene ist der Hinweis zum Orientieren lesbar. Bei den zehn Setup-Bildern sind Achsen, Status und Bedienfelder passend zum Profil sichtbar.

| Variante | Desktop 5 / 6 Achsen, Breite in px | Hochformat 5 / 6 Achsen, Höhe in px |
| --- | --- | --- |
| Jog Chromium | 551 → 456 / 624 → 472 | 608 → 559 / 630 → 579 |
| Jog Firefox | 550 → 457 / 621 → 470 | keine Änderung im Diff |
| Setup Chromium | 466 → 465 / 554 → 553 | 449 → 450 / 541 → 542 |

## Vorhandene Tests

Unter Lastsperre im Archiv. Bei der ersten Auswahl fehlte `node_modules/.bin/pyright`. Für die Wiederholung mit zwei zusätzlichen Dateien lag die lokal vorhandene, gepinnte Version 1.1.407 im Archiv. Die Läufe mit den nachstehenden Befehlen bestanden.

```sh
python3 -m pytest -q scripts/test_backend_pool.py
cd lcnc-gateway
python3 -m pytest -q -o addopts= test_status_age.py test_stop_order.py test_link_ownership.py test_suite_runner.py test_command_dispatch.py test_jog_admission.py test_button_gates.py test_button_gates_d.py test_rfl_spindle_gateway.py test_stall_observer.py test_no_stop_waits.py
```

30 Verteilertests, 641 Gateway-Tests und 1.334 Untertests bestanden. Die folgenden Zusatzproben laufen separat.

## A · MT-I345 und MT-I346

Als `a840.py` im Archiv ablegen und dort `python3 a840.py` aufrufen. Ein wirklicher pytest-Teil mit einem Test und eine unabhängige Sammlung. Der zusätzliche Hook läuft erst nach dem Schreiben des JSON-Protokolls. Die XML-Fälle ersetzen gezielt ausschließlich die Datei des Teils. Das sind Fehlerproben, keine Beobachtungen über den Inhalt des gemeldeten VM-Laufs.

| Fall | `wanted.json` exit | Exit des Verteilers | Vereintes JUnit unter `r840` | Kontrollkopie, Exit |
| --- | --- | --- | --- | --- |
| good | 0 | 0 | test_a | 0 |
| collector17 | 0 | **0** | test_a | 1 |
| collector_timeout | 0 | **0** | test_a | 1 |
| worker17 | 0 | 1 | test_a | 1 |
| empty_xml | 0 | **0** | kein Test | 1 |
| foreign_xml | 0 | **0** | test_other | 1 |

```python
from pathlib import Path
import json, subprocess, sys, tempfile
from xml.etree import ElementTree as ET
pool = Path(sys.argv[1] if len(sys.argv)>1 else "scripts/backend_pool.py").resolve()
for case in ("good", "collector17", "collector_timeout", "worker17", "empty_xml", "foreign_xml"):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        gw, out = root / "gw", root / "out"
        gw.mkdir()
        (gw / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts="-q"\n')
        (gw / "test_ok.py").write_text("def test_a(): pass\n")
        (gw / "conftest.py").write_text(f"""
import os, time
from pathlib import Path
def pytest_unconfigure(config):
    name = {case!r}
    record = Path(os.environ['BACKEND_POOL_RECORD'])
    assert record.exists()
    if config.option.collectonly:
        if name == 'collector17':
            os._exit(17)
        if name == 'collector_timeout':
            time.sleep(30)
    elif name == 'worker17':
        os._exit(17)
    elif name == 'foreign_xml':
        record.with_suffix('.xml').write_text('<testsuites><testsuite name="another-run" tests="1"><testcase classname="test_other" name="test_other"/></testsuite></testsuites>')
    elif name == 'empty_xml':
        record.with_suffix('.xml').write_text('<testsuites/>')
""")
        r = subprocess.run([sys.executable, str(pool), "--gateway", str(gw), "--out", str(out),
                            "--workers", "1", "--suite", "r840", "--timeout", "3"],
                           capture_output=True, text=True, timeout=15)
        wanted = json.loads((out / "backend-parts/wanted.json").read_text())
        dest = out / "backend.junit.xml"
        count = len(ET.parse(dest).findall(".//testcase")) if dest.exists() else None
        print(case, wanted, "pool", r.returncode, "cases", count, [(s.get("name"),[t.get("name") for t in s.iter("testcase")]) for s in ET.parse(dest).iter("testsuite")] if dest.exists() else None, r.stdout.splitlines()[-1], flush=True)
```

Kontrolle in einer separaten Kopie. `exits[-1] != 0` wurde als Fehler gezählt, einschließlich `None`. Jeder Teil bekam über `-o junit_suite_name=` seinen eigenen Namen aus Lauf und Teil. `one_junit` verlangte genau eine Suite mit diesem Namen. Damit wurden beide XML-Proben abgelehnt und es entstand jeweils keine gemeinsame Datei. Diese minimale Kontrolle prüft noch keinen gleich benannten Teil mit falschem Inhalt. Für die vollständige Prüfung die Fallnamen mit dem JSON-Protokoll abgleichen, dabei die pytest-Abbildung von Datei, Klasse und parametrisiertem Namen sowie Skips und Untertests berücksichtigen.

## B · MT-I347 und MT-I348

Als `lcnc-gateway/r840.py` ablegen und in `lcnc-gateway/` mit `python3 -m pytest -q -s -o addopts= r840.py` aufrufen. Die Gegenprobe setzt den Zustand direkt beim Poll der Fake-Bindung. `test_last_poll` erwartet für den einfachen Pause-Weg nur die zwei nötigen Polls. Der Fehler beim dritten ist am geprüften Kopf tatsächlich eingetreten. Eine Lösung, die einen dritten Poll nochmals vollständig auswertet, bräuchte eine entsprechend andere Erwartung.

| Variante | Ergebnis am Kopf |
| --- | --- |
| Lauf endet oder pausiert, Interpreter fehlt, zweiter Poll scheitert oder Link wechselt beim zweiten Poll | Pause verweigert, keine Schreibung |
| Programm läuft, INTERP_PAUSED, Interpreter fehlt, E-Stop, ausgeschaltet, zweiter Poll scheitert oder Link wechselt beim zweiten Poll | Spindle Stop verweigert, keine Schreibung |
| Altes Gegenbild, beide aktuellen Prüfungen erlauben | genau einmal AUTO_PAUSE bzw. SPINDLE_OFF |
| Pause, dritter Poll liest Idle, wirft oder veröffentlicht einen anderen Link | dreimal `ok=True`, je ein AUTO_PAUSE, beim Wechsel noch über den alten Kanal |
| INTERP_IDLE und `paused=True` schon im ersten oder erst im zweiten Poll | beide Male `ok=True` und SPINDLE_OFF |
| Zusätzliche Fehlerproben mit `estop=None` bzw. `paused=None` | SPINDLE_OFF bzw. AUTO_PAUSE trotz unbekanntem Einzelwert |
| Abort / E-Stop bei absichtlich fehlschlagendem Poll | beide geschrieben. Für Abort gab es einen Poll zur Koordinatenbuchung, für E-Stop keinen. |

Der beobachtete Weg bei Pause vor dem ersten Aufruf der Befehlsbindung war `MainThread → _controller_read`, `command_0 → _controller_read`, `command_0 → _coord_book_begin → _coord_op_context → poll`. Spindle Stop hatte nur die ersten beiden Abfragen. Auf `416ff644` mit derselben Testhilfe `test_status_age.py` verweigerte `test_ambiguous` alle drei Fälle schon wegen des zuletzt veröffentlichten Pausenbilds. Der alte Vorentscheid verdeckte damit die Fälle. Eine Rückkehr zu diesem Vorentscheid würde die eigentliche Korrektur aus R817 aufheben.

Am Kopf wurden sieben Unterfälle rot, 14 grün. In einer separaten Kontrollkopie bestanden alle 21. Für AUTO_PAUSE wurde der zusätzliche Kontextpoll weggelassen, `_R_SPINDLE_FREE` verlangte auch `not s.is_paused` und fehlende entscheidende Werte wurden vor Freigabe abgewiesen. Die `None`-Fälle zeigen das Verhalten bei gezielt unvollständigen Feldern. Sie belegen kein Auftreten solcher Werte in der echten Bindung.

```python
import threading
from unittest.mock import patch
import test_status_age as age

g, lc = age.gateway, age.linuxcnc
RUN = lc.INTERP_WAITING
IDLE = lc.INTERP_IDLE
P, S = "cycle_pause", "spindle_stop"

class Checks(age._Aged):
    def send(self, cmd):
        return age._run(g.handle_command({"cmd":cmd}, False))

    def test_second_read(self):
        self.assertEqual(g._STOPS_JUDGED_NOW, {P,S})
        cases = {
            P: ({"interp_state":IDLE}, {"paused":True}, {"interp_state":None}, "unread", "newlink", {}),
            S: ({"interp_state":RUN}, {"paused":True}, {"interp_state":lc.INTERP_PAUSED}, {"interp_state":None},
                {"estop":True}, {"enabled":False}, "unread", "newlink", {}),
        }
        for cmd, changes in cases.items():
            for change in changes:
                with self.subTest(cmd=cmd, change=change):
                    self.cmd.calls.clear()
                    st = age.current().stat
                    age.controller_reads(st, task_mode=lc.MODE_AUTO, interp_state=RUN if cmd==P else IDLE)
                    self.published(age=60, interp_state=IDLE if cmd==P else RUN, enabled=False, estop=True)
                    seen=[]
                    def poll():
                        seen.append(threading.current_thread().name)
                        if len(seen)==2:
                            if change=="unread":
                                raise RuntimeError("gone")
                            if change=="newlink":
                                age.publish(st, self.cmd)
                            else:
                                for k,v in change.items():
                                    setattr(st,k,v)
                    with patch.object(st,"poll",poll):
                        answer=self.send(cmd)
                    print(cmd,change,seen,answer,self.cmd.calls)
                    self.assertEqual(seen[0],"MainThread")
                    self.assertTrue(seen[1].startswith("command"))
                    self.assertEqual(answer["ok"],not change)
                    want = ("auto",lc.AUTO_PAUSE) if cmd==P else ("spindle",lc.SPINDLE_OFF)
                    self.assertEqual([(n,a[0]) for n,a,k in self.cmd.calls],[] if change else [want])

    def test_stops(self):
        import traceback
        for cmd in ["abort","estop",P,S]:
            age.controller_reads(age.current().stat,task_mode=lc.MODE_AUTO,interp_state=RUN if cmd==P else IDLE)
            self.cmd.calls.clear()
            def do_poll():
                print("ORDER",cmd,len(self.cmd.calls),[f.name for f in traceback.extract_stack() if 'gateway.py' in f.filename][-7:])
                if cmd in ("abort","estop"):
                    raise RuntimeError("gone")
            with patch.object(age.current().stat, "poll", do_poll):
                self.assertTrue(self.send(cmd)["ok"])
                print("DONE",cmd,self.cmd.calls)

    def test_last_poll(self):
        for change in ["idle","error","link"]:
            with self.subTest(change=change):
                self.cmd.calls.clear()
                st=age.current().stat
                age.controller_reads(st,task_mode=lc.MODE_AUTO,interp_state=RUN)
                self.published(interp_state=RUN)
                old = g.current_link()
                polls=[]
                def poll():
                    polls.append(threading.current_thread().name)
                    if len(polls)==3:
                        if change=="idle":
                            st.interp_state=IDLE
                        elif change=="error":
                            raise RuntimeError("poll failed")
                        else:
                            age.publish(st, age._RecordingCmd())
                with patch.object(st,"poll",poll):
                    answer=self.send(P)
                print("LAST",change,polls,answer,self.cmd.calls,g.current_link() is old)
                self.assertEqual(len(polls),2)
                self.assertEqual([c[0] for c in self.cmd.calls],["auto"])

    def test_ambiguous(self):
        for cmd,now in [(S,{"paused":True,"interp_state":IDLE}), (S,{"estop":None}), (P,{"interp_state":RUN,"paused":None})]:
            with self.subTest(cmd=cmd, now=now):
                self.cmd.calls.clear()
                age.controller_reads(age.current().stat,task_mode=lc.MODE_AUTO,**now)
                self.published(interp_state=lc.INTERP_PAUSED)
                answer=self.send(cmd)
                print("FIELD",cmd,now,answer,self.cmd.calls)
                self.assertFalse(answer["ok"])
                self.assertEqual(self.cmd.calls,[])
```
