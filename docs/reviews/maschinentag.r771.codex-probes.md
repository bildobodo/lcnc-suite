# R771 · Welche Aufträge überleben Aus und erneutes Ein?

Geprüfter Stand `c7ce7fa6`, Basis `48793bad`. Die Proben laufen offline mit
der Fake-Bindung. Zwei TestClient-WebSockets benutzen die echten Leser,
Warteschlangen, Rechte und Schreiber des Gateways. Die Bindung zeichnet
Aufrufe auf. Nach jedem Zustandsaufruf folgt der simulierte Status bis zum
veröffentlichten Bild. Damit ist belegt, was das Gateway bei wieder erfüllten
Zulassungen schreibt. Ob eine konkrete Maschine diese Zustände erreicht
oder sich bewegt, wurde hier nicht gemessen.

## MT-I248 · Befehle in beiden Warteschlangen

A und B haben Bedienfreigabe. Die Sperre ist zunächst belegt. Auf A
wartet der erste Override an der Sperre, vier weitere stehen in der
Schlange. Erst wenn auch der Prüfauftrag dort liegt, schickt B Aus und
Ein. Beide sind vor Freigabe der Sperre empfangen. Beide antworten
erfolgreich. Der Kontrollfall `late` schickt den Prüfauftrag erst nach
beiden Antworten. Jeder Fall beginnt mit einem eigenen Gateway.

| Prüfauftrag von A vor dem Aus | Nach `state(3)` und `state(4)` an der Bindung, Overrides ausgelassen | Antwort an A |
|---|---|---|
| `mdi` | `mdi("M3 S100")` | ok |
| `spindle_forward` | `spindle(1, 200.0)` | ok |
| `jog_cont` ohne Lease | `jog(1, 0, 0, 5.0)` | ok |
| `jog_incr` | `jog(2, 0, 0, 5.0, 1.0)` | ok |
| `jog_incr_multi` | `jog(2, 0, 0, 5.0, 1.0)` und `jog(2, 0, 1, 5.0, 1.0)` | ok |
| `home_all` | `home(-1)` | ok |

**Original** · Sechs rote Fälle gegen die vorgeschlagene erweiterte Regel
und fünf grüne Kontrollen. Ein zusätzlicher `jog_stop` auf X verhindert
den alten Einzelschritt, ein zusätzlicher `spindle_stop` die alte M3-Zeile.
Frisches M3, frischer Einzelschritt und frisches `home_all` gehen durch.

**Versuchsvariante** · 11/11 grün. Im unveränderten Testaufbau ergänzt
ausschließlich ein Mock von `_stop_marks` die Marke `power` bei bereits
markierten Schreibungen sowie bei Jog-Starts und Referenzfahrten.
Alle sechs Altaufträge melden „Machine Off came first — press again“.
Die Kontrolle nach erneutem Ein trennt eine gezielte Ablehnung von
einer generell gesperrten Maschine. Beide Testmodule setzen dafür wie
`test_stop_order` die Fixture-Vorgabe `CONTROLLER_RESTS = True`.
Der Mock prüft die Richtung der Änderung. Er ersetzt weder eine explizite
Zuordnung im Produkt noch Tests der Startfolge, der Stopphälfte von
`jog_change` und eines verweigerten Aus.

## Vorbereitung einer MDI-Zeile

`Mode` verwendet die Empfangsrechte in der Reihenfolge des Lesers und
führt den Stopp zuerst aus. Der Fake bestätigt einen Moduswechsel.
Beobachtet wurden `spindle(0)`, `mode(3)` und die Ablehnung „A stop came
first — press again“. Die Bindung bekam keine MDI-Zeile. Das grenzt die
Aussage über die Wirkung der Ablehnung ein.

## Wiederholung

Die drei Blöcke unter ihren Dateinamen in einer Testkopie von
`lcnc-gateway/` anlegen und dort mit der Testumgebung des Projekts ausführen.
Der gemeinsame Lauf ergab `6 failed, 17 passed`. Die sechs Fehlschläge
gehören sämtlich zu `Power` am Original.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short -s \
  test_review771.py test_variant771.py::Variant test_mode771.py
```

### `test_review771.py`

```python
import test_stop_order as s

g = s.gateway
lc = s.linuxcnc
CONTROLLER_RESTS = True
M3 = {"cmd":"mdi","text":"M3 S100"}
STEP = {"cmd":"jog_incr","axis":0,"vel":5.0,"distance":1.0}
BOTH = {"cmd":"jog_incr_multi","axes":[{"axis":i,"vel":5.0,"distance":1.0} for i in (0,1)]}
HOME = {"cmd":"home_all"}


class Power(s._Wire):
    def fresh_reader(self):
        super().fresh_reader()
        self.bridge._reader_state[0]["z_eoffset_enable"] = False

    def cycle(self, payload, action, *, late=False, stop=None):
        self.enterContext(s.mock.patch.object(self.bridge, "reader_current",
                                             lambda: self.bridge._reader_state))
        rows = [{"letter": k, "joint": j, "axis_span": 100., "joint_span": 100.}
                for j,k in enumerate("XYZ")]
        self.enterContext(s.mock.patch.object(g,"_axis_joint_map",return_value={"axes":rows}))
        self.enterContext(s.mock.patch.object(g,"_skip_flag_unknown",False))
        st = s.current().stat
        st.task_state = lc.STATE_ON
        st.task_mode = lc.MODE_MDI if action == "mdi" else lc.MODE_MANUAL
        with self.http() as http, self.page(http) as a, http.websocket_connect("/ws") as b:
            page = self.client()
            b.send_json({"cmd":"hello","session":"second","resume_armed":False})
            b.send_json({"cmd":"arm","armed":True,"req_id":"armedB"})
            self.assertTrue(self.answer(b, "armedB")[0]["armed"])
            self.until(a, lambda: g._shared_status.enabled)
            self.cmd.calls.clear()

            # As in TestTwoPagesAtTheLock.triple, let status follow each state write.
            real = g._cmd_blocking

            async def follow(conn, op, *args, **kw):
                ret = await real(conn, op, *args, **kw)
                if op.name == "state":
                    st.task_state = op.args[0]
                    st.enabled = st.task_state == lc.STATE_ON
                    async with s.asyncio.timeout(2):
                        while g._shared_status.enabled != st.enabled:
                            await s.asyncio.sleep(.002)
                return ret

            lock = g._get_cmd_lock()
            bpage = self.client("second")
            with s.mock.patch.object(g, "_cmd_blocking", follow):
                http.portal.call(lock.acquire)
                try:
                    for i in range(5):
                        a.send_json({"cmd":"set_feed_override","scale":.8,"req_id":"a"+str(i)})
                    self.until(a, lambda: len(lock._line)==1 and page.cmd_queue.qsize()==4)
                    if not late:
                        a.send_json({**payload,"req_id":"job"})
                        self.until(a, lambda: page.cmd_queue.qsize()==5)
                    if stop:
                        b.send_json({**stop,"req_id":"stop"})
                    b.send_json({"cmd":"machine_off","req_id":"off"})
                    b.send_json({"cmd":"machine_on","req_id":"on"})
                    self.until(b, lambda: len(lock._line)==2 and bpage.cmd_queue.qsize()==1+int(bool(stop)))
                finally:
                    http.portal.call(lock.release)
                answers = self.answer(b, "off","on", *(["stop"] if stop else []))
                self.assertTrue(all(ans["ok"] for ans in answers), answers)
                if late:
                    a.send_json({**payload,"req_id":"job"})
                ans = self.answer(a,"job")[0]
            calls = [(n,args) for n,args,_ in self.cmd.calls]
            print("WIRE", payload["cmd"], late, stop, ans.get("ok"), ans.get("error"), calls, flush=True)
            self.assertEqual([args for n,args in calls if n=="state"], [(lc.STATE_OFF,), (lc.STATE_ON,)])
            cut = calls.index(("state",(lc.STATE_ON,))) + 1
            self.assertFalse(any(n == action and (n != "spindle" or args[0] != lc.SPINDLE_OFF)
                                 for n,args in calls[:cut]))
            sent = any(n == action for n,args in calls[cut:])
            self.assertEqual((ans["ok"],sent),(late,late),ans)
            if not late and not stop:
                self.assertEqual(ans["error"], g.OFF_CAME_FIRST)

    def test_mdi(self):
        self.cycle(M3,"mdi")

    def test_spindle(self):
        self.cycle(s.FWD,"spindle")

    def test_home(self):
        self.cycle(HOME,"home")

    def test_step(self):
        self.cycle(STEP,"jog")

    def test_multi(self):
        self.cycle(BOTH,"jog")

    def test_cont(self):
        self.cycle(s.JOG,"jog")

    def test_stop_axis(self):
        self.cycle(STEP,"jog",stop=s.STOP)

    def test_stop_spindle(self):
        self.cycle(M3,"mdi",stop=s.OFF)

    def test_new_mdi(self):
        self.cycle(M3,"mdi",late=True)

    def test_new_home(self):
        self.cycle(HOME,"home",late=True)

    def test_new_step(self):
        self.cycle(STEP,"jog",late=True)
```

### `test_variant771.py`

```python
import test_review771 as base

g = base.g
CONTROLLER_RESTS = True


class Variant(base.Power):
    def setUp(self):
        super().setUp()
        original = g._stop_marks

        def broaden(right, call, job):
            marks = original(right, call, job)
            if marks or right.cmd in g._JOG_STARTS or right.cmd in {"home", "home_all"}:
                return marks | {g._arming.POWER}
            return marks

        self.enterContext(base.s.mock.patch.object(g, "_stop_marks", broaden))
```

### `test_mode771.py`

```python
import test_stop_order as s

g = s.gateway
lc = s.linuxcnc
CONTROLLER_RESTS = True


class Mode(s._Arrived):
    def test_mode(self):
        s.controller_reads(s.current().stat, task_mode=lc.MODE_MANUAL)
        self.enterContext(s.mock.patch.object(g, "_skip_flag_unknown", False))

        def mode(v):
            self.cmd.calls.append(("mode", (v,), {}))
            s.current().stat.task_mode = v
            return 0

        self.enterContext(s.mock.patch.object(self.cmd, "mode", mode))
        job, stop = self.run_in((1,0), {"cmd":"mdi","text":"M3 S100"}, s.OFF, task_mode=lc.MODE_MANUAL)
        print("MODE", job, stop, self.cmd.calls)
        self.assertTrue(stop["ok"])
        self.assertEqual(job["error"], g.STOP_FIRST_PRESS)
        self.assertFalse(any(n == "mdi" for n, a, k in self.cmd.calls))
        self.assertTrue(any(n == "mode" and a == (lc.MODE_MDI,) for n, a, k in self.cmd.calls))
```

## Bestehende Tests und fremde Läufe

Am unveränderten Kopf liefen in einer separaten Ausführung die folgenden
477 Tests und 693 Untertests erfolgreich.

```sh
python3 -B -m pytest -p conftest -p no:cacheprovider -o addopts='' -q --tb=short \
  test_stop_order.py test_rfl_spindle_gateway.py test_write_right.py \
  test_admission_fields.py test_jog_admission.py test_jog_lease_gateway.py
```

Auch `scripts/test_native_stage.py::test_the_rest_cases_are_a_variant_and_say_the_gateways_words`
war grün. Für `rest-line-before-a-stop` habe ich die beiden vorliegenden
`report.json` unter `~/claude-work/live-tier/` gelesen. Im Lauf
`a757-rest-20261222T233041` wartete die Zeile, die Antwort lautete
„A stop came first — press again“ und die Spindel stand. In der Gegenprobe
`a757-rest-20261222T233214` wartete die Zeile ebenfalls, `said` war
`null` und die Spindel drehte. Das ist der Fall mit Spindel-Stopp.
Die Kombination Aus und erneutes Ein wurde oben ausschließlich mit der
Fake-Bindung geprüft.
