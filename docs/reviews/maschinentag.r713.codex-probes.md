# R713 · Gegenproben am gemeinsamen Kopf

17. Dezember 2026 · Produkt `2c0c6b77` · Bericht `91680e68`

## Gateway

In einer Archivkopie von `2c0c6b77` unter `lcnc-gateway/` ausführen.
Die [acht Proben aus R712](maschinentag.r712.codex-probes.md#test_r712py)
als `test_r713.py` übernehmen. Nur die zwei Wartebedingungen für die
entfallene Schlange `kept` ändern.

```diff
-                    self.until(ws, lambda: len(c.kept)==(2 if kind=="change_abort" else 1))
+                    self.until(ws, lambda: c.cmd_inflight=='jog_cont' and c.cmd_queue.qsize()==(1 if kind=='change_abort' else 0))
-                            self.until(ws, lambda: len(c.kept)==2 or not c.armed)
+                            self.until(ws, lambda: not c.armed)
```

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_r713.py test_stop_order.py test_last_screen.py::TestTheRule
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_extra713.py test_write_right.py::TestALoadRefusedBeforeItsOpen
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sv --tb=short test_last_screen.py::TestTheLastScreen test_last_screen.py::TestTheReceipt test_last_screen.py::TestTheLatchIsSecured test_jog_lease_gateway.py::TestTheReceiptAnchor
```

Der erste Aufruf ergab 59 grüne Tests mit 108 Unterfällen. Alle acht
R712-Proben bestehen. Der zweite ergab fünf rote und 16 grüne Tests
mit zehn grünen Unterfällen. Nur die fünf unten genannten Gegenproben
schlugen fehl. Der dritte Aufruf ergab 25 grüne Tests mit zehn
grünen Unterfällen und 41 Veraltungswarnungen aus dem WebSocket-Pfad.
Die lokale 48-s-Grenze des ersten Versuchs war zu kurz. Der vollständige
Lauf mit 150 s Grenze dauerte 66,41 s.

### Beobachtungen

`_Wire` betreibt Reader, Worker und Schreibfaden im ASGI-Testclient.
`slow_view` hält die Einstellungsansicht derselben Verbindung an.
`pump` schickt Lebenszeichen und, wo angegeben, Erneuerungen alle
100 ms. Die Tabelle nennt die Aufrufe an der Fake-Bindung für X.
Die Zeit beginnt beim Absenden des zweiten, stoppenden Rahmens nach
dem Einstellungsauftrag. Während der Messung blieb genau ein Befehl
in der Schlange. Erst nach dem Ablesen gibt der Test die Ansicht frei.

| Fall | Vor Freigabe | Zusätzlich nach Freigabe |
|---|---|---|
| Wechsel mit Erneuerung, hinter `get_comp_grid` | nach 873 ms nur +5 | Stopp, −5 |
| Wechsel mit Erneuerung, hinter Geschwindigkeitsupdate | nach 866 ms nur +5 | +6, Stopp, −5 |
| Handstopp eines Skripts ohne Lease | nach 857 ms nur +5 | Stopp |
| Kontrolle mit `jog_lease_end`, keine Erneuerung | nach 867 ms +5, Stopp | kein weiterer Jog-Aufruf |

Alle vier Stopprahmen bekamen schließlich `ok=True`. Die Kontrolle
prüft den bereits erfolgten Stopp bei wartender Antwort. Die Werte
sind Stichproben der Aufrufreihenfolge, keine Laufzeitmessung einer
Maschine und keine festgelegte neue Zeitgrenze.

- **Ohne Link** hält die Probe den Bildschirmtakt aktiv. E-Stop meldet
  `LinuxCNC not connected`. Die HAL-Aufrufliste bleibt leer,
  `_estop_hold=False`, `_hal_connected()=True`.
- **Öffnen** beginnt mit geladenem und protokolliertem A. Der Rekorder
  zählt für `program_open` keinen erfolgreichen Versand. Die Nummer
  bleibt 40, die Antwort lautet `NOT_SENT`. Trotzdem ist
  `change_pending=True`. Der nächste Status mit B genügt für
  `loaded=B`, `loaded_own=True`, eine eigene Programm-ID und
  den Eintrag `(B,)` im Ladeprotokoll der Instanz.

### test_extra713.py

```python
import time
from unittest import mock
from test_stop_order import _Wire, gateway as g, LEASED, CHANGE, STOP, JS
from test_write_right import _TwoPrograms, _Right
from test_sl_gateway import _SerialCmd
import test_stop_order as order
import link_fixture

class TestHeldStick(_Wire):
    slow_view = order.TestBesideSettingsWork.slow_view

    def held(self, change, renew, first=LEASED, preceding=None):
        with self.http() as http, self.page(http) as ws:
            c = self.client()
            ws.send_json({**first,"req_id":"x"})
            self.assertTrue(self.answer(ws,"x")[0]["ok"])
            with self.slow_view() as free:
                ws.send_json({"cmd":"get_settings"})
                self.until(ws,lambda: len(c.settings_work)==1)
                preceding = preceding or {"cmd":"get_comp_grid"}
                ws.send_json({**preceding,"req_id":"read"})
                self.until(ws,lambda: c.cmd_inflight==preceding["cmd"])
                t = time.monotonic()
                ws.send_json({**change,"req_id":"stop"})
                self.pump(ws,0.85,renew=renew)
                before = self.writes()
                print("CASE waiting",change["cmd"],round(time.monotonic()-t,3),
                      c.cmd_inflight,c.cmd_queue.qsize(),before,flush=True)
                free()
                replies = self.answer(ws,"stop")
                print("CASE after",change["cmd"],replies[0]["ok"],self.writes(),flush=True)
                self.assertTrue(any(a[0]==JS for a in before))

    def test_reverse(self):
        self.held(CHANGE,[3])
    def test_reverse_after_speed(self):
        self.held(CHANGE,[3],preceding={**LEASED,"vel":6.0})
    def test_release_control(self):
        self.held({"cmd":"jog_lease_end","lease":3},None)
    def test_hand_stop_script(self):
        self.held(STOP,None,first=order.JOG)

class TestOffline(_Right):
    def test_estop(self):
        self.enterContext(mock.patch.object(g,"_estop_hold",False))
        link_fixture.disconnect(self)
        hb = self.enterContext(mock.patch.object(g,"_hb_life",g.HeartbeatLife(3)))
        now=time.monotonic()
        hb.sign(now)
        hb.tick(now,False,now)
        self.assertTrue(g._hal_connected())
        r=self.act({"cmd":"estop"})
        print("CASE no link",r,self.hal,g._estop_hold,g._hal_connected(),flush=True)
        self.assertEqual((self.hal,g._estop_hold),([{"connected":False}],True))

class TestLoad(_TwoPrograms,_Right):
    def test_not_sent(self):
        self.cmd.__class__ = _SerialCmd
        self.cmd.serial,self.cmd.broken = 40,{"program_open"}
        r = self.act({"cmd":"load_file","path":self.b})
        self.assertEqual(r,{"ok":False,"error":g.NOT_SENT})
        pending=self.rt.program.change_pending
        self.tick(self.b)
        print("CASE open",r,self.cmd.serial,pending,self.rt.program.loaded,
              self.rt.program.loaded_own,g._active_program_id(),self.recorded(),flush=True)
        self.assertNotEqual(self.rt.program.loaded,self.b)
```

## M9 · Zwei Modellfälle

Die erste Probe setzt eine denkbare Lesereihenfolge ausdrücklich ein.
Sie misst keine CPU. Die Prüfzahl über die alten Daten allein stimmt
auch für ein altes Paar aus Daten und Prüfzahl neben Version 4.
Die Prüfzahl über Version und Daten entdeckt diese konkrete Mischung.
Der zweite Fall zeigt eine Lücke ohne langsamen Beobachter und ohne
verlorenen Takt.

```python
from zlib import crc32

# Gedankenprobe zur Reihenfolge, kein Lauf auf ARM
old = b"mdi:1:open"
new = b"mdi:1:done"
def crc(v, data):
    return crc32(v.to_bytes(8,"little") + data)
# Die Nutzdaten samt alter CRC wurden bereits vor der ersten
# Versionslesung geholt. Beide Versionslesungen sehen schon 4.
v1, data, check, v2 = 4, old, crc32(old), 4
print(v1 == v2 and v2 % 2 == 0, crc32(data) == check, data == new)
print(crc(4,data) == crc(2,old))

# ms, letzter Eintrag, kein Reset, zwei aufeinanderfolgende Aufrufe
pub = [(0,0,"end",0),(1,1,"open",None),(43,1,"end",42),
       (44,2,"open",None),(46,2,"end",2)]
seen = [max(row for row in pub if row[0]<=t) for t in (0,50)]
print(seen, [seq for _,seq,state,d in seen if state=="end" and d>40])
```

```text
True True False
False
[(0, 0, 'end', 0), (46, 2, 'end', 2)] []
```
