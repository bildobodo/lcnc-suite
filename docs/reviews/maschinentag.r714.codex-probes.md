# R714 · Nachprüfung und Gegenproben

18. Dezember 2026 · Produkt `72aa56be` · Bericht `bbfd1089`

## A und B · Gateway

Archivkopie mit Fake-Bindung, ASGI-Testclient und lokalen Testsockets.
Die [Datei test_extra713.py](maschinentag.r713.codex-probes.md#test_extra713py)
unverändert unter `lcnc-gateway/` ablegen.

```sh
cd lcnc-gateway
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sv --tb=short test_extra713.py test_stop_order.py test_write_right.py::TestALoadRefusedBeforeItsOpen test_last_screen.py test_ws_backpressure_end.py test_tool_load_gateway.py test_tool_commit_gateway.py
```

221 Tests, 430 Unterfälle grün, 48 Warnungen. Die sechs Fälle von R713
lieferten vor der Freigabe der Einstellungen bzw. nach der Statusprobe
folgende Ergebnisse.

| Fall | Beobachtung |
|---|---|
| Handstopp hinter Leseauftrag | +5, Stopp |
| Ende der Lease | +5, Stopp |
| Richtungswechsel hinter Leseauftrag | +5, Stopp, −5 |
| Wechsel hinter wartendem +6 | +5, Stopp. Die abgelehnte Aktualisierung beendet die Geste. |
| E-Stop ohne Link | HAL-Aufruf mit `connected=False`, Hold gesetzt, NML-Fehler bleibt sichtbar |
| Ungesendetes Öffnen, danach fremdes B | Seriennummer 40, kein geladenes Programm, keine eigene ID, Eintrag `unsettled` |

## Replay · zwei POSTs beim zweiten Schließen

Lokal unter `~/gate-tmp/g-r714.logs`, Versuch 0 von
`1f1785dee40219527314-d93726ffaf220b86fcec`, Kontext `1.c115`.
Abgleich von `http/*w1.jsonl` mit `replay/*742bdcaf*.jsonl` am
Mock der Instanz `742bdcaf-292d-46df-a8b2-56caf37576b4`.
Zeit in ms relativ zu 1797550495000.

| Zeit | Beobachtung |
|---:|---|
| 1403 | Reload, Dokument 1.5756 |
| 1405 / 1408 | Browser-Ping 1.5757 mit catch-all, Mock mit Kennung |
| 1422 | Ping 1.5758, beide Pings `net::ERR_ABORTED`, WebSocket 242 geschlossen |
| 2388 / 2390 | Je ein POST /telemetry am Mock mit `req_id=null`, Status 200 fallback, Ursprung des Versuchs |
| 2395 | WebSocket 243 geschlossen |
| 2494 | `closing` des Testkontexts |

Das zweite Paar hat keine eigenen passenden Browserzeilen. Die beiden
Fehler in `replay.json` entsprechen zwei Kontakten. In
`~/gate-tmp/mg-r714.json` stehen für denselben vollständigen Kopf
und dieselbe Basis `browser-replay` und Gesamturteil auf PASS.

## C · FIFO auf Linux

```python
import os, fcntl, tempfile
with tempfile.TemporaryDirectory() as d:
    path=d+"/trace"
    os.mkfifo(path,0o600)
    w=os.open(path,os.O_RDWR|os.O_NONBLOCK)
    r=os.open(path,os.O_RDONLY|os.O_NONBLOCK)
    size=fcntl.fcntl(w,fcntl.F_GETPIPE_SZ)
    def put(label):
        return os.write(w,label.encode().ljust(64))
    put("begin 1")
    print("read", len(os.read(r,7)), len(os.read(r,size)))
    put("end 2 duration 42")
    for i in range(size//64-1):
        put(f"beat {i}")
    try:
        put("begin 3")
    except BlockingIOError:
        print("begin lost")
    print("drained", len(os.read(r,size)))
    put(f"beat {size//64}")
    print("later",os.read(r,size).strip())
    os.close(r)
    os.close(w)
```

```text
read 7 57
begin lost
drained 65536
later b'beat 1024'
```

Der erste Leseaufruf ist absichtlich klein. Die Probe demonstriert
die Stromsemantik. Sie behauptet keinen kurzen Lesevorgang bei jeder
Puffergröße. Der verworfene Beginn ist im nächsten Schlagzähler
unsichtbar. Die Vollmarke muss für den Schreibfaden erhalten bleiben.

## D · Ausgangszustand für 3b-2

Die [R683-Proben](maschinentag.r683.codex-probes.md#ausgeführter-block)
als `test_r683.py` und Claudes lokale Datei
`~/lcnc-suite-names2/lcnc-gateway/test_sequences.py` in derselben
Archivkopie unter `lcnc-gateway/`. Die zweite Datei ist im dortigen
Worktree unversioniert, SHA-256
`b74250c7778eed87a9b2160bc42303f0a958df8a56733d67034206b5a7348f32`.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sv --tb=short test_r683.py::TestStages::test_synch test_r683.py::TestStages::test_spindle test_r683.py::TestRows::test_first_row test_r683.py::TestRows::test_interim_order test_sequences.py
```

Fünf rote Prüfungen am bisherigen Produkt. Die Synch geht trotz Busy
hinaus, ebenso Spindel AUS nach Wechsel auf READING. Nach dem Fehler
bei G55 bleibt G54 mit A=30° im Cache. Beide RFL-Wege schreiben
Spindel EIN, dann weder AUTO noch AUS. Die Fehlermeldung nennt nur
die Kinematik. Die sechste Probe `test_interim_order` ist eine
Beobachtung ohne Soll-Assertion. Sie ist grün und zeigt erst
`switch` ohne Zulassung und danach `coord`.

### Gleiche XYZ, anderer Winkel

Zusätzlich `test_r714.py` unter `lcnc-gateway/` ablegen und mit
`python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_r714.py::TestSameXYZ::test_same_xyz`
ausführen. Der Test setzt für das Wiedereinlesen voraus, dass der
fehlgeschlagene Stempel die alten Parameter hinterließ. Die Dateilesung
ist simuliert. Der Test prüft die Gleichheit von XYZ ausdrücklich.

```python
from unittest.mock import patch
import test_coord_gateway as c
g, lc = c.gateway, c.linuxcnc

class TestSameXYZ(c.TestR521RealStamp):
    def test_same_xyz(self):
        c.TestR518NamedRows._detector_file(self, "fresh", 0.)
        old = dict(self.BEFORE, x=0.)
        g._prov_cache[1] = old
        g._wcs_cache[0]["x"] = 0.
        wait = self.ctl.conn.cmd.wait_complete
        def fail_stamp(t=5.0):
            n, args = self.ctl.calls[-1][:2]
            if n == "mdi" and args[0].startswith("#"):
                return lc.RCS_ERROR
            return wait(t)
        self.ctl.conn.cmd.wait_complete = fail_stamp
        r = c.TestR518NamedRows._send(self, {"cmd":"clear_wcs", "target":"G54"})
        print("CASE clear", r.get("ok"), self.ctl.calls, g._prov_cache.get(1))
        # Der alte Stempel blieb in der Datei. Nur den Cache entwerten.
        g._prov_drop_stale(1, old)
        xyz = [g._wcs_cache[0][k] for k in ("x","y","z")]
        assert xyz == [old[k] for k in ("x","y","z")]
        async def rows(fn, path, keys):
            data = dict.fromkeys(keys, 0.)
            for k,v in g.wcs_prov_params(1).items():
                data[str(v)] = dict(old, stamped=g.PROV_STAMPED)[k]
            return data
        with patch.object(g,"_resolve_var_file_path",return_value="sim.var"), \
             patch.object(g,"_var_file_thread",rows), patch.object(g,"_prov_rows_ensured",set()), patch.object(g,"_prov_rows_ok", True):
            c._run(g._ensure_prov_var_rows())
        self.assertEqual(g._prov_cache[1],old)
        z = c.TestR518NamedRows._send(self, {"cmd":"go_to_zero"})
        print("CASE reload", xyz, g._prov_cache.get(1), z)
        self.assertFalse(z.get("ok") and z.get("lines")==["O<go_to_zero> CALL [30.0000]"])
```

Rot. Der Gateway beantwortet das Löschen mit Erfolg, obwohl
`wait_complete` für den Stempel mit A=0 einen Fehler meldet.
Nach Entfernen des alten Cacheeintrags und Lesen des alten gültig
markierten Stempels ergibt sich wieder `a=30` bei XYZ = (0,0,0).
`go_to_zero` liefert `O<go_to_zero> CALL [30.0000]`. Die Probe
belegt die Wahl der Zeile, keine reale Bewegung.
