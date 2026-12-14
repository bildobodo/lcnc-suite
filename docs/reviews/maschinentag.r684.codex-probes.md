# R684 · Gegenproben zu Stufe 1

14. Dezember 2026. Gateway aus `c6ecb81d` in einer temporären Kopie,
Python des Gateway-venv, Fake-Bindung des Repos. Der Python-Block lief
als `lcnc-gateway/test_r684.py`. Fünf rote Soll-Assertions und zwei
grüne Kontrollen. Es gibt noch keinen Bau von v3. Die Modellfälle
ersetzen nur die jeweils genannten Stellen im Testprozess.

```sh
python3 -I -B -m pytest -q -p no:cacheprovider -s test_r684.py --tb=no
```

## Step und Reader

- `test_pause` am unveränderten Handler. Die Maschine ist bei der
  Zweigwahl eingeschaltet und pausiert. Vor dem ersten Executor-Aufruf
  wechselt nur `enabled` auf False. Der Fake erhält `auto(3)` und der
  Handler antwortet mit `ok=True`. Die Pause bleibt wahr. Sowohl
  `_controller_gate_refusal("step", True)` als auch die Klasse
  `resume` liefern auf diesem Zustand „Machine off — press Power on“.
- `test_controls` ist grün. `INTERP_PAUSED` mit `paused=False`
  genügt beiden Klassen bei eingeschalteter Maschine. Für `INTERP_IDLE`
  mit `paused=True` liefert `interp_terms` gleichzeitig `is_idle=True`
  und `is_paused=True`. Das prüft die darstellbaren Eingaben der Funktion.
- `test_reader` modelliert den Wechsel beider Fresh-Helfer auf
  `_reader_current_now`. Der alte Stand ist jung, Generation 2 hat
  noch kein Bild. Ergebnis bei `axis_mask=3` (XY) ist
  `current=None`, `stale=False`. Der unveränderte Aufrufer
  `require_no_eoffset()` lässt durch. Die reine Funktion
  `eoffset_state(None, False, 3)` ergibt wie erwartet `None`.
  Die Probe betrifft diesen Aufrufer, eine weitere Schranke im
  Gesamtbefehl kann noch ablehnen.

## Werkzeugbestätigung

Beide Verbindungen sind aktiv und scharf. Werkzeug 7, Anforderung 41,
Pin und Link bleiben unverändert. Der HAL-Fake verzeichnet die Sendung,
hält die Rückgabe von `True` aber zurück. Dann trifft
`_preempt_inflight("abort", 922)` den registrierten Handler. Nach einem
Schleifendurchlauf gibt der Test das Ergebnis frei. Nach dem Ende des
Handlers bestätigt der zweite Client dieselbe Nummer. Untersucht wird
die Unterbrechung des Handlers. Es läuft kein Abort am Controller.

| Variante | Sperre vor Rückgabe frei | Gebucht vor zweitem Versuch | Zweite Antwort | Sendungen |
| --- | --- | --- | --- | --- |
| `head` am Ausgangskopf | ja | 0 | ok | 2 |
| `thread` mit `to_thread` und erfüllten Prüfungen im Thread | ja | 0 | ok | 2 |
| `wait_only` zusätzlich mit `_thread_to_end` um den Thread allein | nein | 0 | ok | 2 |
| `section` mit `_thread_to_end` um Lieferung und Buchung | nein | 41 | Tool change already confirmed | 1 |

Die Modellvarianten setzen für diese eine Reihenfolge die Bedingungen
im Schreibthread als Assertions. Die grüne Kontrolle zeigt den Fall
einer bereits begonnenen und dann erfolgreich gelieferten Schreibung.
Für Abbruch vor Beginn und für `False` oder `None` als Lieferergebnis
bleiben eigene Fälle im Bau nötig. Kein nativer Lauf.

## Reproduktion

```python
import asyncio
import inspect
import threading
from unittest.mock import patch
import test_jog_lease_gateway as j

g, lc = j.gateway, j.linuxcnc


class TestR684(j._Lease):
    def test_pause(self):
        p = dict(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=True)
        self.controller(**p)

        def lost():
            self.controller(**p, enabled=False)
        r = self.at_the_write(dict(cmd='auto_step'), lost, snapshot=j._payload(**p))
        print("pause", r, self.cmd.calls, g._status_runtime_mod.interp_terms(lc.INTERP_PAUSED, True),
              g._controller_gate_refusal("step", True), g._controller_gate_refusal("resume", True))
        assert "auto" not in self.cmd.names()

    def test_controls(self):
        terms = g._status_runtime_mod.interp_terms(lc.INTERP_IDLE, True)
        print("both", terms)
        assert terms["is_idle"] and terms["is_paused"]
        self.controller(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=False)
        g._shared_status = j._payload(task_mode=lc.MODE_AUTO, interp_state=lc.INTERP_PAUSED, paused=False)
        assert g._controller_gate_refusal("resume", True) is None
        assert g._controller_gate_refusal("step", True) is None

    def test_reader(self):
        self.controller(axis_mask=3)
        b = g._hal_bridge
        s = ({}, j.time.monotonic())

        def fresh(key):
            snap = g._reader_fresh_snapshot()
            return None if snap is None else snap.get(key)
        with patch.object(b, "_reader_state", s), patch.object(b, "_reader_current", (1, s)), \
             patch.object(b, "_reader_gen", 2), patch.object(b, "_reader_writer", object()), \
             patch.object(g, "_reader_state_now", g._reader_current_now), \
             patch.object(g, "_reader_fresh_get", fresh):
            print("reader", g._reader_current_now(), g._reader_is_stale(), g.safe_get("axis_mask", None))
            assert g._reader_current_now() is None
            assert g._status_runtime_mod.eoffset_state(None, False, 3) is None
            assert g._status_runtime_mod.eoffset_state(None, True, 3) is False
            with self.assertRaises(PermissionError):
                g.require_no_eoffset()

    def test_confirm_head(self):
        self.replay("head")

    def test_confirm_model(self):
        self.replay("thread")

    def test_confirm_section(self):
        self.replay("section")

    def test_confirm_wait_only(self):
        self.replay("wait_only")

    def replay(self, model):
        rt, b, writes = g._status_runtime, g._hal_bridge, []
        first = ({"tool_change": True, "tool_prep_number": 7}, j.time.monotonic())
        msg = dict(cmd="confirm_tool_change", request=41)
        sent, finish = threading.Event(), threading.Event()

        def deliver(payload):
            if model != "head":
                conn = g.link()
                assert g._link_is_current(conn)
                pins, t = g._reader_current_now()
                assert j.time.monotonic()-t < b._stale_sec
                assert pins["tool_change"] and pins["tool_prep_number"] == rt.tool_change_tool
                assert rt.tool_change_seq == 41 and g._tool_change_confirmed != 41
                assert g._link_is_current(conn)
            writes.append(payload)
            sent.set()
            assert finish.wait(3)
            return True
        groups = g._COMMAND_GROUPS
        if model != "head":
            old = g._cmds_files_and_probing
            src = inspect.getsource(old)
            needle = 'await _loop.run_in_executor(None, _hal_write, {"tool_changed": True})'
            assert src.count(needle)==1
            ns = {}
            job = 'asyncio.to_thread(_hal_write, {"tool_changed": True})'
            if model == "section":
                start = src.index("        delivered = " + needle)
                stop = src.index('        _trace.emit("toolchange.confirm_not_delivered"', start)
                src = src[:start] + f'''        async def section():
            result = await {job}
            if result is True:
                _book_tool_change_confirmed(request)
            return result
        delivered = await _thread_to_end(asyncio.ensure_future(section()))
        if delivered is True:
            return {{"ok": True}}
''' + src[stop:]
            else:
                if model == "wait_only":
                    job = f"_thread_to_end(asyncio.ensure_future({job}))"
                src = src.replace(needle, "await " + job)
            exec(src, vars(g), ns)
            groups = tuple(ns[old.__name__] if h is old else h for h in groups)
        async def go():
            other = self.second_connection()
            t = asyncio.create_task(g.handle_command(msg, True, self.ck))
            self.writer.cmd_inflight_task = t
            self.writer.cmd_inflight = msg["cmd"]
            self.writer.cmd_inflight_since_mono = j.time.monotonic()
            try:
                while not sent.is_set() and not t.done():
                    await asyncio.sleep(.001)
                if t.done():
                    raise AssertionError(t.result())
                assert g._preempt_inflight("abort", 922) == 1
                await asyncio.sleep(0)
                early = not g._get_cmd_lock().locked()
            finally:
                finish.set()
            with self.assertRaises(asyncio.CancelledError):
                await t
            before = g._tool_change_confirmed
            r = await g.handle_command(msg, True, other)
            print("confirm", model, "early_unlock", early, "booked", before, "retry", r, "writes", writes)
            assert len(writes) == 1 and before == 41 and not r["ok"] and not early
        with patch.object(rt, "tool_change_seq", 41), patch.object(rt, "tool_change_tool", 7), \
             patch.object(g, "_tool_change_confirmed", 0), \
             patch.object(b, "_reader_state", first), patch.object(b, "_reader_current", (1, first)), \
             patch.object(b, "_reader_gen", 1), patch.object(b, "_reader_writer", object()), \
             patch.object(g, "_COMMAND_GROUPS", groups), patch.object(g, "_hal_write", deliver):
            g._shared_status = j._payload(tool_change_requested=True, tool_change_tool=7,
                                         tool_change_seq=41, interp_state=lc.INTERP_WAITING)
            j._run(go())
```
