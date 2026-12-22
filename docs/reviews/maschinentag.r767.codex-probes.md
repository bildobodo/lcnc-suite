# R767 · Gegenproben an 0956a5ec · 22. Dezember 2026

Temporärer Auszug aus `0956a5ecf36d93a612f7af3d16ad20bedc0b897d`.
Im Backend-venv den Block unten als `lcnc-gateway/test_review767.py`
neben die Tests dieses Standes legen. Aus `lcnc-gateway/` aufrufen.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
    test_review767.py::Review test_review767.py::Remap::test_boundary test_review767.py::After
```

**7 rot, 6 grün.** Die Soll-Aussagen prüfen das Ausbleiben eines
unbelegten Auftrags, die Anzeige oder die Abbruchfolge. Das Ergebnis
kommt von der Fake-Bindung mit den Fixtures dieses Kopfes. Der Versuch
zeigt erreichbare Zustände unter den jeweils gesetzten Voraussetzungen.
Er misst keine native Verzögerung und keine Häufigkeit. Kein Zugriff auf
eine Steuerung. Die beiden letzten Fälle prüfen den Zeitpunkt aus Plan v2
am bestehenden Verhalten von C.

| Fall | Beobachtung |
|---|---|
| `test_zero` | G55 einmal mit A42 gelesen, dann #5252 im Interpreter −1. Während der Synch für G54 wechselt STAT nach G55. Es geht `O<go_to_zero> CALL [42.0000]` hinaus. |
| `test_stat_behind` | Aktueller Dateiinhalt X7, Stempel X0, STAT noch X0. `CALL [30.0000]`. |
| `test_zero_current` | Mit STAT X7 folgt die Verweigerung wegen geändertem Offset und kein Aufruf. |
| `test_touch` | Vorheriger Stempel A30 für X0, tatsächlich X7. Z allein bei A30 lässt X7 stehen und stempelt neu. Danach `CALL [30.0000]`. |
| `test_typed` | Derselbe Widerspruch bei A0, Z als Tabellenwert. Danach `CALL [0.0000]`. |
| `test_inactive` | Tabelle für das inaktive G55 bei aktivem G54. X7 bleibt stehen, #5252 wird 0. Nach Auswahl von G55 folgt `CALL [0.0000]`. |
| `test_touch_poll`, `test_typed_poll` | Nur die Tabellenkopie vorab auf X7 nachgeführt. Beide Male „record not confirmed“, #5232 bleibt −1, kein Aufruf. |
| `test_failed_read` | Gültiges A30, Synch scheitert. Antwort „Work offset record not read — try again“, Anzeige (None, True). Nach erneuter Synch wieder A30 ohne Clear. |
| `test_reconnect` | Derselbe Parameterpfad, neuer Link, #5232 fehlt. Clear geht hinaus, seine Schlusszeile scheitert. Nach dem nächsten LinuxCNC-Start liest die ausgelieferte Remap-Funktion (30.0, 0.0, 'recorded'). Geprüft ist der Leser, kein nativer G68-Lauf. |
| `test_boundary` | X weicht um 0.000002 ab. Z durch die Plane. Interpreter #5232 = −1, Antwort ohne `record`, Anzeige (0.0, False). Das nächste → Zero verweigert. |
| `After` direkt und als Folge | Pause erst nach dem Start der Spindel. Jeweils [1, 0], kein AUTO, Pause „No program running“, Start „Not done — a stop came after it“. |

`_Machine` modelliert die gespeicherte Schlüsselmenge, den neuen Inode
und den G10-Block. Bei der Teiländerung bleibt die Tabellenkopie bis
zur Auswertung unverändert. Die zwei Kontrollfälle tragen X7 in genau
diese Kopie ein. Im Plane-Fall benutzt das Fixture die Funktionen von
`twp_prov.py`. Der Linkwechsel folgt dem Modell in
`test_another_link_forgets_what_was_read`. Der letzte Versuch setzt
den zweiten Auftrag am vorhandenen Haken nach dem Spindelaufruf ab,
wie in `test_a_spindle_stop_meanwhile_waits_for_no_answer`.

## test_review767.py

```python
from unittest.mock import patch
import test_wcs_records_gateway as h
import gateway as g
import asyncio, time
import test_rfl_spindle_gateway as spin
CONTROLLER_RESTS = True

class Review(h._Machine):
    def test_zero(self):
        st = h.current().stat
        self.stamp(2, dict(h.AT30, a=42.0))
        st.g5x_index = 2
        self._show()
        self.assertReturnsTo(42.0)
        h.twp_prov["write_unknown"](self.params, 2)
        st.g5x_index = 1
        self._show()
        synch = self.cmd.task_plan_synch
        def change():
            st.g5x_index = 2
            self._show()
            return synch()
        with patch.object(self.cmd, "task_plan_synch", change):
            r, lines = self.zero()
        print("OBS fixture",r,lines,self.params[5252])
        self.assertFalse(lines)

    def test_stat_behind(self):
        self.params[5221]=7.0       # file will have X7, STAT still shows X0
        r,lines = self.zero()
        print("OBS stat",r,lines)
        self.assertFalse(lines)

    def test_zero_current(self):
        self.params[5221]=7.0
        self._show()
        r,lines = self.zero()
        print("OBS current",r,lines)
        self.assertFalse(lines)

    def test_failed_read(self):
        self.assertReturnsTo(30.0)
        self.synchs=False
        r,lines = self.zero()
        print("OBS no_read",r,self.shown())
        self.assertFalse(lines)
        self.assertEqual(self.shown(),(None,True))
        self.synchs=True
        self.assertReturnsTo(30.0)

    def partial(self,typed,stale=True):
        if typed:
            self.stamp(1,dict(h.AT30,a=0.0))
        else:
            self.table(30.0)
        self.params[5221]=7.0
        self._show()
        if not stale:
            g._wcs_cache[0]["x"]=7.0
        r = self._send({"cmd":"set_wcs","target":"G54","z":1.0} if typed else h.Z_ALONE)
        out = self.zero()
        print("OBS partial",typed,stale,r.get("ok"),r.get("record"),self.params[5221],self.params[5232],out)
        self.assertTrue(r["ok"])
        self.assertFalse(out[0]["ok"])

    def test_typed(self):
        self.partial(True)
    def test_touch(self):
        self.partial(False)
    def test_typed_poll(self):
        self.partial(True,False)
    def test_touch_poll(self):
        self.partial(False,False)

    def test_inactive(self):
        self.stamp(2,dict(h.AT30,a=0.0))
        self.params[5241]=7.0
        self._show()                   # STAT shows G54, not the affected G55
        r=self._send({"cmd":"set_wcs","target":"G55","z":1.0})
        h.current().stat.g5x_index=2
        self._show()
        out=self.zero()
        print("OBS inactive",r.get("ok"),r.get("record"),self.params[5241],self.params[5252],out)
        self.assertTrue(r["ok"])
        self.assertFalse(out[0]["ok"])

    def test_reconnect(self):
        self.assertReturnsTo(30.0)
        self.lose("kins")
        self.linuxcnc_ends_and_starts()
        conn = h.current()
        h.link_fixture.publish(conn.stat,conn.cmd,h.link_fixture.source(conn.err))
        with g._link_lock:
            g._clear_session_caches()
        h._run(g._ensure_prov_var_rows())
        self.refused = lambda line: line.startswith(h.STAMP)
        r = self._send(h.CLEAR)
        self.linuxcnc_ends_and_starts()
        record = h.twp_prov["read_record"](self.params,1,(0.,0.,0.))
        print("OBS reopen",r.get("ok"),r.get("record"),self.params[5232],record)
        self.assertFalse(r["ok"] and record[2] == "recorded")

class Remap(h.TestPlane):
    def test_boundary(self):
        self.params[5221]=0.000002
        self._show()
        r = self._touch_off(Z=0.0)
        print("OBS plane",r.get("ok"),r.get("record"),self.params[5232],self.shown(),self.zero())
        self.assertIn("record",r)

class After(spin._Spin):
    def test_direct(self):
        self.do("direct")
    def test_sequence(self):
        self.do("sequence")
    def do(self, way):
        async def stop(_task):
            loop=asyncio.get_running_loop()
            came=asyncio.Event()
            self.at_spindle=lambda: (loop.call_soon_threadsafe(came.set),time.sleep(0.10))
            await asyncio.wait_for(came.wait(), 2)
            self.reply=await g.handle_command({"cmd":"cycle_pause"}, True, self.key)
        result=self.go(way,then=stop,after=2*self.GRACE)
        print("OBS after",way,self.sent,self.reply,result)
        self.assertEqual(self.sent,[spin.FWD,spin.OFF])
        self.assertFalse(result["ok"])
```

## Bestehende Tests

Im ersten Auszug fehlten Beispielkonfigurationen und Unterprogramme.
Nach Ergänzung von `examples/sim_config` und `subroutines` aus demselben
Commit lief der komplette gewählte Satz grün.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_wcs_records_gateway.py test_twp_prov.py test_twp_settle.py test_admission_fields.py \
  test_gateway_util.py test_coord_basis.py test_coord_gateway.py test_rfl_spindle_gateway.py test_write_right.py
# 984 passed, 2372 subtests passed
cd ../lcnc-webui
node node_modules/vitest/vitest.mjs run --maxWorkers=1 --no-cache \
  src/twpPose.test.ts src/viewer/programZero.test.ts src/ws/statusStore.test.ts src/lcncWs.exports.test.ts
# 144 passed
```
