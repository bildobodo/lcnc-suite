# R685 · Step und der Laufdatensatz

14. Dezember 2026. Isolierte Kopie von `lcnc-gateway` aus `c6ecb81d`,
Gateway-venv und `StartAskBase` aus `test_start_ask_gateway.py` mit der
Fake-Bindung des Repos. Das Fixture gibt ein geladenes Programm, eine
Veröffentlichung und ein positives Prüfergebnis vor. Die Startfrage,
der Aufbau des Datensatzes und der Schreibpfad laufen im Gateway.
Die Probe setzt gezielt die STAT-Werte am Aufruf von `_begin_run_basis`.
Sie belegt mögliche Entscheidungen für diese Eingaben. Wie häufig
diese Reihenfolge nativ vorkommt, ist offen.

## Ergebnisse

Die Probe beginnt jeweils mit Lauf 60, Startzeile 2. Für den Start aus
dem Leerlauf meldet der Client eine abgeschlossene Prüfung von Version 10.

| Fall | Ausgangskopf und Modell mit den beiden Prüfungen | Kontrolle mit gebundenem Zweig |
| --- | --- | --- |
| `idle_ok` | Eine AUTO-Schreibung, ein Aufruf von `_start_write_term`, Lauf 61 ab Zeile 0 | ebenso |
| `idle_change` | Version 11 beim Datensatz. Rückfrage `publication_changed`, keine AUTO-Schreibung | ebenso |
| `idle_swap` | Derselbe Versionswechsel. Nur beim Datensatz ist STAT pausiert. `ok=True`, eine AUTO-Schreibung, null Aufrufe von `_start_write_term`, Lauf 60 bleibt stehen | Ablehnung, keine AUTO-Schreibung |
| `paused` | `INTERP_PAUSED` und gesetztes Flag. Ein Schritt, Lauf 60 bleibt | ebenso |
| `paused_flag` | `INTERP_IDLE` und gesetztes Pause-Flag. Ein Schritt ersetzt Lauf 60 durch Lauf 61 ab Zeile 0 | Ein Schritt, Lauf 60 bleibt |
| `paused_swap` | Aus Pause, nur beim Datensatz idle, danach wieder pausiert. Lauf 61 ab Zeile 0 | Ein Schritt, Lauf 60 bleibt |

Sechs Tests sind rot, zwölf grün. Pro Variante laufen
sechs Fälle. Die beiden ersten Varianten scheitern jeweils an
`idle_swap`, `paused_flag` und `paused_swap`.

- `base` belässt die Regeln des Ausgangskopfs. Die Wrapper protokollieren
  den Zweig, ändern die Testeingaben und zählen die Aufrufe.
- `gates` ergänzt im Schreibthread die Resume-Klasse bzw. die bestehende
  Startprüfung mit explizitem Leerlauf ohne Pause. Die Fixture hält für
  die letzte Prüfung den zur Zweigwahl passenden STAT-Zustand.
- `bound` modelliert zusätzlich die Bindung des Datensatzes an die
  Absicht des Aufrufers. Der Test unterscheidet die beiden konkreten
  Aufrufe in `gateway.py:12394,12427–12428` über deren `start_ctx`.
  Bei Fortsetzung bleibt der alte Datensatz erhalten. Bei Start führt
  ein fehlender Datensatz zur Ablehnung. Das ist eine Kontrolle der
  drei Gegenfälle. Für den Bau kann der Zweig explizit übergeben werden.

## Reproduktion

Den Python-Block als `lcnc-gateway/test_r685.py` in der Kopie ablegen.
Im Gateway-Verzeichnis mit dem Gateway-venv ausführen.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -s test_r685.py --tb=no
```

```python
from unittest.mock import patch
import test_start_ask_gateway as f

g, lc = f.gateway, f.linuxcnc


class Step(f.StartAskBase):
    def check_step(self, path, model):
        st = f.current().stat
        g._run_seq = 59
        old = f._run(g._begin_run_basis(2))
        old["state"] = "sent"
        paused = path.startswith("paused")
        st.paused = paused
        st.interp_state = lc.INTERP_PAUSED if path in ("paused", "paused_swap") else lc.INTERP_IDLE
        real_cmd, real_begin = g._cmd_blocking, g._begin_run_basis
        checks = []
        new_start = None

        async def with_gate(conn, command, *a, **kw):
            nonlocal new_start
            if command.name == "auto" and command.args[0] == lc.AUTO_STEP:
                new_start = kw.get("start_ctx") is not None
                assert new_start == (not paused)
                original = kw.get("admit")

                def admit():
                    if not new_start:
                        why = g._controller_gate_refusal("resume", True)
                    else:
                        why = original()
                        t = g._status_runtime_mod.interp_terms(st.interp_state, st.paused)
                        if not t["is_idle"] or t["is_paused"]:
                            why = "not an idle start"
                    checks.append(("admit", st.interp_state, st.paused, why))
                    return why
                if model != "base":
                    kw["admit"] = admit
            return await real_cmd(conn, command, *a, **kw)

        async def record(*a, **kw):
            assert new_start is not None
            if path in ("idle_change", "idle_swap"):
                self.publish(11)
            if path == "idle_swap":
                st.interp_state, st.paused = lc.INTERP_PAUSED, True
            if path == "paused_swap":
                st.interp_state, st.paused = lc.INTERP_IDLE, False
            try:
                if model == "bound" and not new_start:
                    return None
                rb = await real_begin(*a, **kw)
                checks.append(("record", st.interp_state, st.paused, rb is not None))
                if model == "bound" and new_start and rb is None:
                    raise g._WriteRefused("step start no longer idle")
                return rb
            finally:
                if path == "idle_swap":
                    st.interp_state, st.paused = lc.INTERP_IDLE, False
                if path == "paused_swap":
                    st.interp_state, st.paused = lc.INTERP_PAUSED, True

        msg = {"cmd": "auto_step"} if paused else self.start(
            cmd="auto_step", check={"calc": "ended", "result": "full-clear", "version": 10})
        with patch.object(g, "_cmd_blocking", with_gate), patch.object(g, "_begin_run_basis", record), \
             patch.object(g, "_start_write_term", wraps=g._start_write_term) as term:
            r = self.send(msg)
            rb = g._run_basis
            print(model, path, checks, r.get("ask", {}).get("reason") or r.get("error") or r["ok"],
                  "auto", self.autos(), "term", term.call_count,
                  "run", rb["run_id"], rb["start_line"], rb["state"])
            if paused:
                assert r["ok"] and len(self.autos()) == 1
                assert rb is old and rb["start_line"] == 2
            elif path == "idle_ok":
                assert r["ok"] and len(self.autos()) == 1 and term.call_count == 1
                assert rb is not old and rb["start_line"] == 0 and rb["state"] == "sent"
            else:
                assert not r["ok"] and not self.autos()
                if path == "idle_change":
                    assert r["ask"]["reason"] == "publication_changed"
                if path == "idle_swap" and model == "bound":
                    assert r["error"] == "step start no longer idle"


def case(path, model):
    return lambda self: self.check_step(path, model)


for model in ("base", "gates", "bound"):
    for path in ("paused", "paused_flag", "paused_swap", "idle_ok", "idle_change", "idle_swap"):
        setattr(Step, "test_" + model + "_" + path, case(path, model))
```
