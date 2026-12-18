# R715 · Gegenproben zu M9 Teil 1 und 3b-2

18. Dezember 2026 · Plan `068d0fad` · Produkt `72aa56be`

## M9 · Ein Stand kann ausfallen, während Daten ankommen

Kleine lokale Linux-Pipe, ein Schreiber, kein Gateway. Die Pipe
ist zunächst voll. Je Runde liest der Beobachter sein Budget,
dann sendet der Schreiber acht volle Bündel und zuletzt den Stand.
Das ist eine zulässige Reihenfolge im Stresstest, keine gemessene
Last im Betrieb. Für den Versuch reicht die Transportsemantik
einer anonymen Pipe.

```python
import os, fcntl
r,w = os.pipe2(os.O_NONBLOCK)
try:
    size = fcntl.fcntl(w,fcntl.F_SETPIPE_SZ,65536)
    batch = bytes(4096)
    for i in range(size//4096):
        os.write(w,batch)
    for i in range(4):
        taken = len(os.read(r,512*64))
        sent = sum(os.write(w,batch) for _ in range(taken//4096))
        try:
            os.write(w,bytes(64))
        except BlockingIOError:
            print(i+1, taken, sent, "stand lost")
finally:
    os.close(r)
    os.close(w)
```

```text
1 32768 32768 stand lost
2 32768 32768 stand lost
3 32768 32768 stand lost
4 32768 32768 stand lost
```

Auch mit einem pünktlichen Leser bekommt der Stand so keine eigene
Gelegenheit. Ein Schlag unter den gelieferten Daten verhindert
zugleich den Zustand „weder Schlag noch Stand“. Bei 50 ms je Runde
ist die erste Lücke bereits länger als der Sendeabstand. Die Runde
kann sich beliebig wiederholen.

## 3b-2 · Altes Echo und erfolgreich gestempelter Winkel

Temporäre Archivkopie von `git archive 72aa56be lcnc-gateway scripts
examples test-fixtures subroutines`. Die folgende Datei als
`lcnc-gateway/test_r715.py` ablegen. Aus diesem Verzeichnis mit dem
Gateway-venv und der Fake-Bindung aus `conftest.py` ausführen.

```sh
python3 -I -B -m pytest -p no:cacheprovider -o addopts= -sq --tb=short test_r715.py::Test715::test_reload test_r715.py::Test715::test_old_echo test_macros_gateway.py -k 'test_reload or test_old_echo or test_only_a_positive_completion_releases_a_claim'
```

```python
from pathlib import Path
from unittest.mock import patch
import test_coord_gateway as c

g, lc = c.gateway, c.linuxcnc

class Test715(c.TestR521RealStamp):
    def test_reload(self):
        c.TestR518NamedRows._detector_file(self, "fresh", 0.)
        p = Path(g._status_runtime.resolve_var_file_path())
        old = dict(self.BEFORE, x=0.)
        g._prov_cache[1] = old
        g._wcs_cache[0]["x"] = 0.
        cmd = self.ctl.conn.cmd
        orig = cmd.task_plan_synch
        history = []
        def sync():
            history.append(("sync",len(self.ctl.calls)))
            orig()
            values = dict(g._prov_cache[1], stamped=g.PROV_STAMPED)
            keys = g.wcs_prov_params(1)
            data = {n:0. for i in range(1,10) for n in g.wcs_prov_params(i).values()}
            data.update({n:values[k] for k,n in keys.items()})
            with p.open("a") as f:
                for n,v in sorted(data.items()):
                    print(n, v, file=f)
        cmd.task_plan_synch = sync
        send = c.TestR518NamedRows._send
        r = send(self, {"cmd":"clear_wcs","target":"G54"})
        print("CLEAR", r["ok"], history, self.ctl.calls, g._prov_cache[1])
        assert r["ok"] and g._prov_cache[1]["a"] == 0.
        assert all(g._prov_cache[1][k] == old[k] for k in ("x","y","z"))
        g._prov_cache.clear()
        with patch.object(g,"_resolve_var_file_path",return_value=str(p)), patch.object(g,"_prov_rows_ensured",set()), patch.object(g,"_prov_rows_ok",True):
            c._run(g._ensure_prov_var_rows())
        assert g._prov_cache[1] == old
        z = send(self, {"cmd":"go_to_zero"})
        print("RELOAD", g._prov_cache[1], z)
        assert not (z.get("ok") and z.get("lines")==["O<go_to_zero> CALL [30.0000]"])

    def test_old_echo(self):
        st,cmd = self.ctl.conn.stat, self.ctl.conn.cmd
        st.queued_mdi_commands = 0
        old = st.echo_serial_number
        mdi = cmd.mdi
        def no_echo(line):
            mdi(line)
            st.echo_serial_number = old
        cmd.mdi = no_echo
        c._run(g._cmd_blocking(self.link, g.op(lc.command.mdi,"G90"), wait=None))
        rule = st.interp_state == lc.INTERP_IDLE and st.queued_mdi_commands == 0 and st.state == lc.RCS_DONE
        print("MDI",cmd.serial,st.echo_serial_number,rule)
        assert cmd.serial > st.echo_serial_number
        assert not rule
```

**Zwei rote Sollprüfungen und eine grüne Kontrolle.** 59 abgewählt.
Ausgabe gekürzt.

```text
CLEAR True [('sync', 1)]
mdi G10 L2 P1 X0 Y0 Z0 A0 R0
mdi #5232=0.000000 #5233=0.000000 #5234=0.000000 #5235=0.000000 #5236=0.000000 #5231=1.000000
Cache a=0.0, x=y=z=0.0
RELOAD a=30.0, x=y=z=0.0, {'ok': True, 'lines': ['O<go_to_zero> CALL [30.0000]']}
MDI 1 0 True
```

- `test_old_echo` gibt gezielt den alten Status vor und wertet das
  Prädikat aus Plan A aus. Die erste Zeile ist über den echten
  Gateway-Schreibweg in der Fake-Bindung angekommen. Die zweite
  wird nur auf Zulässigkeit geprüft. Die Probe simuliert die
  fehlende Spiegelung ohne fünf Sekunden Wartezeit.
- `test_reload` führt die Löschfolge einschließlich Stempel aus.
  Die Synch der DETECTOR-Fixture schreibt in eine temporäre Datei.
  Der Zusatz schreibt dazu die damals noch geltenden Stempelwerte.
  Die Probe simuliert einen Gateway-Neustart durch Leeren und
  erneutes Einlesen des Caches über den Produktleser. LinuxCNC
  läuft in diesem Szenario weiter. Die nächste Synch steht noch aus.
  Geprüft ist die gewählte Zeile im Fake, keine reale Bewegung.
- `test_only_a_positive_completion_releases_a_claim` ist die
  vorhandene Kontrolle für eine ausstehende MDI-Zeile. Sie bleibt grün.

Es gibt noch keine Implementierung der beiden Pläne. Die Proben
belegen Grenzfälle, die der Bau abdecken muss.
