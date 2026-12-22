# R759 · Prüfbelege zu A und C · 22. Dezember 2026

Geprüft an `db042c55e03788ef28926b90f93b2d9ce9704f72`, Delta ab
`ff58eaa0c0ac1494bc5962efdc5f2df1c382c1db` auf Basis `49dd6f0f`.
`git diff --check` ist sauber. Gegenüber `6ad887b6` ändert der Kopf nur
`test_rfl_spindle_gateway.py`. Die eigenen Läufe verwenden einen
temporären Git-Auszug und die Fake-Bindung, für die lokalen Sockets und
Threads außerhalb der Sandbox. Sie prüfen die Aufrufreihenfolge. Sie
messen keine mechanische Wirkung und keine Eintrittswahrscheinlichkeit.

## Bestehende Prüfungen

In `lcnc-gateway` bestanden **903 Tests und 829 Untertests** in 86,25 s.

```sh
PY=/home/cnc/lcnc-suite-abort/lcnc-gateway/.venv/bin/python3
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_rest_gateway.py test_controller_rest.py test_rfl_guard.py \
  test_admission_fields.py test_stop_order.py test_command_policy.py \
  test_coord_gateway.py test_status_runtime.py test_toolsetter_sync.py \
  test_command_lock.py test_rfl_spindle.py test_rfl_spindle_gateway.py \
  test_write_right.py test_ws_fanout.py test_link_ownership.py
```

Alle zehn [C-Proben aus R758](maschinentag.r758.codex-probes.md)
bestanden in 3,01 s. In `test_codex758.py` nimmt `prep(ctx,stopped)`
jetzt den zweiten Parameter an und reicht ihn an `real(ctx,stopped)`
durch. In `test_758_error_old_off` entfällt der Aufruf des entfernten
`book.failed`. Das reale ERROR-Ergebnis deckt der umgekehrte Gateway-Test
ab. Die übrigen Eingaben und Erwartungen sind unverändert.

Die vorhandenen Berichte `~/claude-work/live-tier/a757-rfl-spindle-20261222T091803/report.json`
und `a757-rest-20261222T091931/report.json` nennen beide den vollständigen
Kopf, PASS und `restore.outcome=complete` (7 bzw. 8 Zeilen).
Kein eigener VM-, Browser- oder Gate-Lauf.

## Ergänzende Proben

Den folgenden Block als `test_codex759.py` im temporären
`lcnc-gateway` ablegen und dort ausführen.

```sh
"$PY" -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q \
  test_codex759.py -k test_759_ -s --tb=short
```

Am unveränderten Kopf **vier rote Gegenproben und zwei grüne
Beobachtungsfälle**. Letztere bestätigen, dass der Zustand für den
Hinweis tatsächlich ansteht. Die sichtbare Formulierung habe ich in
`App.vue` geprüft.

| Fall | Beobachtung |
| --- | --- |
| `auto`, `seq` | Der Stopp steht vor der ersten Lesung des Schreibfensters und noch bei `_write_refusal` in der Reihe. In beiden Fällen folgen `[1, 'auto']`, erfolgreicher Start, Stopp abgelehnt mit „Program owns the spindle — use Pause or Abort“. |
| `spindle` | Derselbe Ablauf vor EIN ergibt `[1, 0]`. Die Startantwort sagt „Not done — a stop came after it“. Die Bindung hatte EIN bereits erhalten. |
| `split` | Beide vollständigen Bilder lassen den alten Eintrag offen. Bei einem Poll zwischen Echo und Programmdaten bekommt das Buch `echo=43, program_runs=True` und beendet ihn als `program`. |
| `banner` | Ein früherer nicht übergebener Lauf bei schon laufender Spindel bleibt offen. Der neue Start antwortet positiv. Die Warnung bleibt aktiv und der Stopp wird abgelehnt. |
| `no_return` | Ein Versuch, keine protokollierte Schreibung, unklarer Ausgang. Die Warnung erscheint zu Recht. Sie kann also auch ohne belegten Versand erscheinen. |

`1` und `0` stehen für die Spindelbefehle vorwärts und aus.
Die Fixture `_StartCoord` ersetzt normalerweise die Startzulassung.
Für die drei Stoppfälle speichert die Probe die Produktfunktionen vor
`setUp` und setzt sie beim Lauf wieder ein. Der Test lässt den
Schreibfaden vor seinem ersten Poll warten. Erst wenn der parallel
gestartete Stopp tatsächlich an der Sperre steht, setzt der Faden fort.
Der zweite Messpunkt protokolliert die letzte Rechteprüfung. Die
Aufrufe der Bindung selbst werden für diese Reihenfolge nicht angehalten.

`Shared` modelliert einen Feldwechsel auf dem gemeinsam benutzten
Statuskanal durch Ersetzen des ganzen Bildes nach dem Echo. Die
Reihenfolge ist vorgegeben. Der Versuch erzwingt keinen Threadwechsel
in der nativen Bindung.

```python
import asyncio
import threading
from unittest.mock import patch
from types import SimpleNamespace
import time
import test_rfl_spindle_gateway as w
g, l = w.gateway, w.linuxcnc
ADMIT, START = g._start_admit, g._program_start_refusal
CONTROLLER_RESTS = True

class InAdmission(w._Spin):
    def probe(self,way,where):
        here, free = threading.Event(), threading.Event()
        real, reply, ordering = g._WriteStatus.poll, {}, []
        write = g._write_refusal
        def poll(win):
            if (win._held and win._seen is None and not here.is_set()
                    and (self.st.task_mode, self.sent) == where):
                here.set()
                assert free.wait(3)
                ordering.append(("before poll",g._get_cmd_lock().stop_waits()))
            return real(win)
        def right(call=(), job=None):
            if here.is_set():
                ordering.append((call[0],g._get_cmd_lock().stop_waits()))
            return write(call, job)
        async def other(task):
            async with asyncio.timeout(3):
                while not here.is_set() and not task.done():
                    await asyncio.sleep(.001)
                if not here.is_set():
                    return
                stop = asyncio.create_task(g.handle_command({"cmd":"spindle_stop"}, True, self.key))
                while not g._get_cmd_lock().stop_waits():
                    await asyncio.sleep(.001)
                free.set()
                reply.update(await stop)
        with patch.object(g,"_start_admit",ADMIT), patch.object(g,"_program_start_refusal",START), \
                patch.object(g._WriteStatus,"poll",poll), patch.object(g,"_write_refusal",right):
            result = self.go(way,then=other)
        print("OBS", way, where, self.sent, ordering,result,reply,flush=True)
        self.assertTrue(here.is_set())
        self.assertNotIn("auto",self.sent)
        self.assertTrue(reply["ok"])
        if not where[1]:
            self.assertNotIn(w.FWD,self.sent)

    def test_759_auto(self):
        self.probe("direct",(l.MODE_AUTO,[w.FWD]))

    def test_759_seq(self):
        self.probe("sequence",(l.MODE_AUTO,[w.FWD]))

    def test_759_spindle(self):
        self.probe("direct",(l.MODE_MANUAL,[]))

    def test_759_banner(self):
        self.st.spindle=w.RUNS
        self.book.takeover(self.link.seq)
        old = self.book.begin(self.link.seq,w.FWD,1000,False)
        self.book.sent(old,self.cmd.serial)
        self.book.leave(old,"refused")
        reply={}
        async def later(task):
            await task
            await self.polls(2*self.GRACE)
            reply.update(await g.handle_command({"cmd":"spindle_stop"}, True, self.key))
        result = self.go("direct",then=later)
        print("OBS banner",self.sent,result,reply,old.ended,self.book.shown(),flush=True)
        self.assertTrue(result["ok"])
        self.assertIsNotNone(self.book.shown())
        self.assertFalse(reply["ok"])

    def test_759_split(self):
        link=self.link.seq
        book=self.book
        book.takeover(link)
        old=book.begin(link,1,1000,True)
        book.sent(old,41)
        book.takeover(link)
        book.auto_begin(old)
        book.auto_sent(old,43)
        book.takeover(link)
        frames=[dict(echo_serial_number=43,task_mode=l.MODE_AUTO,interp_state=l.INTERP_IDLE,
                     enabled=True,spindle=w.RUNS),
                dict(echo_serial_number=44,task_mode=l.MODE_AUTO,interp_state=l.INTERP_READING,
                     enabled=True,spindle=w.RUNS)]
        take=lambda stat: w.rfl_spindle.image_of(stat,link,time.monotonic(),l.MODE_AUTO,l.INTERP_IDLE)
        for frame in frames:
            self.assertEqual(book.observe(take(SimpleNamespace(**frame))),[])
        # Repeat with a fresh book, so the two whole frames are controls only.
        book=w.rfl_spindle.SpindleBook()
        book.takeover(link)
        old=book.begin(link,1,1000,True)
        book.sent(old,41)
        book.takeover(link)
        book.auto_begin(old)
        book.auto_sent(old,43)
        book.takeover(link)
        class Shared:
            snapshot=frames[0]
            def poll(self):
                self.snapshot=frames[1]
            def __getattr__(self,key):
                value=self.snapshot[key]
                if key=="echo_serial_number":
                    self.poll()
                return value
        img=take(Shared())
        book.observe(img)
        print("OBS split",img.echo,img.program_runs,old.ended,flush=True)
        self.assertIsNone(old.ended)

    def test_759_no_return(self):
        attempts=[]
        def interrupted(*args):
            attempts.append(args)
            raise RuntimeError("write outcome unknown")
        with patch.object(self.cmd,"spindle",interrupted):
            result=self.go("direct",after=2*self.GRACE)
        print("OBS no return",attempts,self.sent,result,self.book.shown(),flush=True)
        self.assertEqual(self.sent,[])
        self.assertEqual(len(attempts),1)
        self.assertIsNotNone(self.book.shown())
```

## Kontrolle im temporären Auszug

Für den Ursachentest wurden ausschließlich im Auszug zwei Änderungen
kombiniert. Der folgende Block ist die dort verwendete Kontrolländerung,
kein Produktpatch. Die zusätzliche Stoppabfrage kontrolliert exemplarisch
EIN und AUTO_RUN. Für die Umsetzung alle vier Schreibstellen beachten.

```python
from pathlib import Path
p=Path("gateway.py")
s=p.read_text()
def swap(a,b):
    assert s.count(a)==1, a
    return s.replace(a,b)
s=swap("            # the BEGIN: the last check passed, the effect is next (P2b-3)", """            if until is not None and until():
                _refused_before()
                raise _WriteRefused(STOP_CAME_BEHIND)
            # the BEGIN: the last check passed, the effect is next (P2b-3)""")
s=swap('**({"began": spin.auto_began, "raised": spin.auto_raised,','**({"until": stopped, "began": spin.auto_began, "raised": spin.auto_raised,')
p.write_text(s)
p=Path("rfl_spindle.py")
s=p.read_text()
s=swap('    spindles = read("spindle")','    same = echo == read("echo_serial_number")\n    spindles = read("spindle")')
s=swap('program_runs=mode == auto_mode','program_runs=same and mode == auto_mode')
p.write_text(s)
```

Mit denselben pytest-Optionen und
`test_codex759.py test_codex758.py test_rfl_spindle.py test_rfl_spindle_gateway.py -s`
bestanden **81 Tests und 87 Untertests** in 23,53 s. Bei beiden
AUTO-Proben zeigte das Protokoll `[1, 0]`, bei der EIN-Probe nur
`[0]`. Alle drei Stopps antworteten positiv. Der Bildwechsel ergab
`43, False`, der Eintrag blieb offen. Die beiden Beobachtungsfälle für
das Banner blieben unverändert. Der Produkt-Worktree blieb unberührt.
