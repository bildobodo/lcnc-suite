# R887 · Gehaltener Jog und Hinweise im Gate-Bericht

Verglichen wurden `8ade7c70` und `2164c121` auf Basis von `718e22f7`. Der einzelne Commit ändert die Browser-Spec, den Gate-Bericht, dessen Test und `docs/testing.md`. Beide Diffs gegen Vorgänger und Basis bestehen `git diff --check`.

## Grenzen beim Jog

Die Probe erweitert [R885](maschinentag.r885.codex-probes.md) um zwölf Fälle. Sie führt die Testkörper beider Stände mit simulierter Uhr aus. Timer, DOM-Meldungen, Befehlsfolge und Statuslieferungen sind vorgegeben. Die drei Fälle mit `snapshot` liefern absichtlich vor dem Loslassen eine abweichende Liste und danach ein korrektes Ende. Damit prüfen sie die neue Bedingung isoliert. Die Probe misst keine Browserlast.

| Eingabe in der ersten Runde, danach eine gültige Runde | Ergebnis an `2164c121` |
| --- | --- |
| Werte oder Seitentakt 300 ms unterbrochen, X steht 749 / 750 ms | Wiederholung / Fehler |
| Beide Lücken 300 und 600 ms in beiden Reihenfolgen, X steht 1049 / 1050 ms | Wiederholung / Fehler |
| Vor dem Loslassen leere Liste, nur Ende oder Start mit Fremdbefehl | Jeweils Fehler |
| X steht anfangs 480 / 750 ms, erst nach 4 s eine Taktlücke von 300 ms | Wiederholung / Fehler |

Acht der zwölf neuen Fälle scheitern nun schon in Runde 1. Die 29 bisherigen Fälle behalten ihre Ergebnisse. Die letzten beiden Beispiele zeigen die Grenze des Vergleichs der Maxima. Die Dauer wird geprüft, der zeitliche Zusammenhang bleibt offen.

## Bericht

Drei gezielte Tests in `scripts/test_select/test_selector.py` bestanden. Die 16 Varianten unten prüfen die Pfade für Voll- und Teilauswahl, jeweils mit und ohne die einschlägigen Hinweise. Die Probe verwendet `browser`, `judge`, `excused` und die aus `main` entnommene Funktion `finish`. Sie ersetzt externe Läufe, die Prüfung der Testliste, der Arbeiter und des Replays durch erfolgreiche Antworten.

Für `expected` ergaben sich PASS und Rückgabewert 0. Für `unexpected`, `flaky` und `skipped` ergaben sich FAIL und 1. Je zwei Runden, ein Hinweis ohne Beschreibung und ein Bildhinweis erschienen genau viermal insgesamt pro Ausgabe und in derselben Reihenfolge im JSON. Ein reiner Messwert ließ `excused` ganz entfallen. Bei den gespeicherten Berichten `mg-wish.logs/playwright.json` und `mg-wish-1.logs/playwright.json` ergab die Auswertung jeweils eine leere Liste.

## Wiederholen

Vom Repository aus die beiden folgenden Programme als `probe.cjs` und `check.py` in das durch `D` benannte temporäre Verzeichnis kopieren. Verwendet wurde Node 22.24.0.

```sh
D=$(mktemp -d)
git archive 2164c121 scripts lcnc-webui/e2e 'lcnc-webui/playwright*.ts' | tar -x -C "$D"
git show 8ade7c70:lcnc-webui/e2e/status-truth.spec.ts > "$D/8ade7c70.ts"
git show 2164c121:lcnc-webui/e2e/status-truth.spec.ts > "$D/2164c121.ts"
PY="$PWD/lcnc-gateway/.venv/bin/python"
cd "$D"
node --no-warnings probe.cjs
PYTHONPATH=scripts python3 -B check.py
"$PY" -B -m pytest -q -p no:cacheprovider scripts/test_select/test_selector.py \
  -k 'test_the_record_names_what_a_green_test_excused or test_every_listed_test_ran_once_and_nothing_else_ran or test_the_report_names_the_run_the_gate_started'
```

### probe.cjs

```js
const assert = require("node:assert/strict");
const strip = require("node:module").stripTypeScriptTypes;
const show = rev => require("node:fs").readFileSync(__dirname+"/"+rev+".ts","utf8");
function testCode(rev) {
  const file = show(rev);
  const take = (a,b) => file.slice(file.indexOf(a), file.indexOf(b, file.indexOf(a)));
  const src = take("const NOISE =", "const strip =") +
    take("const move =", "/** Nothing changes") +
    take("const started =", 'test("silence under') +
    take("const stood =", "// Codex R808 MT-I291");
  return strip(src);
}
async function run(code, rounds) {
  let body, n=0, time=0, since, cmds, mutation, tick;
  const info={annotations:[]}, clock={now:()=>time};
  const test=(_,fn)=>{body=fn};
  test.setTimeout=()=>{};
  const expect=(v,msg)=>({toEqual:w=>assert.deepEqual(v,w,msg),
    toContainEqual:w=>assert.ok(v.some(x=>require("node:util").isDeepStrictEqual(x,w))),
    toBeLessThan:w=>assert.ok(v<w,msg)});
  expect.poll=f=>({toBe:async w=>assert.equal(await f(),w),
                   toEqual:async w=>assert.deepEqual(await f(),w)});
  const page={locator:()=>({evaluate:f=>f({})}),evaluate:f=>f(),
    mouse:{up:()=>{if (!rounds[n-1].lost && !cmds.includes("jog_lease_end")) cmds.push("jog_lease_end")}}};
  class Observer {constructor(f){mutation=f} observe(){}}
  function ctl({op,data}) {
    if(op==="lastCmds"){
      const snap=rounds[n-1].snapshot;
      const list=snap && time-since>=6000 && !cmds.includes("jog_lease_end")?snap:cmds;
      return {cmds:list.map(cmd=>({cmd}))};
    }
    if(op!=="status_delta") throw Error(op);
    const {feed=20,hud=0,pause=0,at=0,xTail=Infinity,tail=Infinity,extra=[]}=rounds[n-1];
    const first=data.work_pos[0]===0;
    if(first)cmds.push(...extra);
    const end=time+(first?feed:20);
    while(time<end) {
      const t=++time-since;
      if(t>tail || (t>at && t<at+pause))continue;
      const beat=t===at+pause || (t-(t<at?0:pause))%20===0;
      if(beat && tick)tick();
      if(t<=xTail && t>=hud && (t===hud || beat))mutation();
    }
  }
  const deps={test,expect,ctl,Date:clock,performance:clock,window:{},MutationObserver:Observer,
    setInterval:(cb,ms)=>{assert.equal(ms,20);tick=cb},
    open:()=>{n++;since=time;cmds=[];tick=null},
    press:()=>{if(!rounds[n-1].noStart)cmds.push("jog_cont")}};
  Function(...Object.keys(deps),code)(...Object.values(deps));
  let result="PASS";
  try {await body({page},info)}
  catch(e){if(e.code!=="ERR_ASSERTION")throw e;result="FAIL"}
  return [result,n,info.annotations.length].join("/");
}
(async()=>{
 const ok={}, gap={feed:920}, early={extra:["jog_lease_end"]}, both={...gap,...early};
 const cases={
   tick749:[{pause:300,hud:749},ok], tick750:[{pause:300,hud:750},ok],
   feed749:[{feed:300,hud:749},ok], feed750:[{feed:300,hud:750},ok],
   pageLarger:[{feed:300,pause:600,hud:1049},ok],
   feedLarger:[{feed:600,pause:300,hud:1049},ok],
   noSum:[{feed:600,pause:300,hud:1050},ok],
   noSumOther:[{feed:300,pause:600,hud:1050},ok],
   emptySent:[{pause:300,snapshot:[]},ok],
   skipStart:[{pause:300,snapshot:["jog_lease_end"]},ok],
   foreignSent:[{pause:300,snapshot:["jog_cont","other"]},ok],
   lateSeparate:[{hud:750,at:4000,pause:300},ok],
   clean:[ok], early:[early], retry:[both,ok], retry2:[gap,both,ok],
   stopped3:[both,both,both], noValidRound:[gap,gap,gap],
   secondStart:[{...gap,extra:["jog_lease_end","jog_cont"]},ok],
   extraEnd:[{...gap,extra:["jog_lease_end","jog_lease_end"]},ok],
   feed250:[{feed:250}], feed251:[{feed:251},ok],
   hud449:[{feed:49,hud:449},ok], hud450:[{feed:50,hud:450},ok],
   hud920:[{hud:920},ok],
   tick250:[{pause:250,hud:480},ok], tick251:[{pause:251,hud:480},ok],
   tick600:[{pause:600,...early},ok], tick3:Array(3).fill({pause:600}),
   mixed:[gap,{pause:600},ok], allBad:[{pause:600},gap,{pause:300}],
   secondAfterPause:[{pause:600,extra:["jog_cont"]},ok],
   endsTwice:[{pause:600,extra:["jog_lease_end","jog_lease_end"]},ok],
   missingEnd:[{pause:600,lost:true},ok], missingStart:[{noStart:true},ok],
   hud572:[{hud:572},ok], xTail:[{xTail:5500},ok],
   tickOnly3:Array(3).fill({pause:300}), earlyThenPause:[{...early,at:4000,pause:300},ok],
   tail:[{tail:5400},ok], separate:[{hud:480,at:4000,pause:300},ok]
 };
 const old=testCode("8ade7c70"), head=testCode("2164c121");
 for (const [name,steps] of Object.entries(cases))
     console.log(name,await run(old,steps),await run(head,steps));
})().catch(e=>{console.error(e);process.exitCode=1});
```

Je Fall stehen links die Ergebnisse für `8ade7c70`, rechts für `2164c121`. Die drei Angaben bedeuten Urteil, letzte Runde und Zahl der Anmerkungen.

```text
tick749 PASS/2/1 PASS/2/1
tick750 PASS/2/1 FAIL/1/1
feed749 PASS/2/1 PASS/2/1
feed750 PASS/2/1 FAIL/1/1
pageLarger PASS/2/1 PASS/2/1
feedLarger PASS/2/1 PASS/2/1
noSum PASS/2/1 FAIL/1/1
noSumOther PASS/2/1 FAIL/1/1
emptySent PASS/2/1 FAIL/1/1
skipStart PASS/2/1 FAIL/1/1
foreignSent PASS/2/1 FAIL/1/1
lateSeparate PASS/2/1 FAIL/1/1
clean PASS/1/0 PASS/1/0
early FAIL/1/0 FAIL/1/0
retry PASS/2/1 PASS/2/1
retry2 PASS/3/2 PASS/3/2
stopped3 FAIL/3/3 FAIL/3/3
noValidRound FAIL/3/3 FAIL/3/3
secondStart FAIL/1/0 FAIL/1/0
extraEnd FAIL/1/0 FAIL/1/0
feed250 PASS/1/0 PASS/1/0
feed251 PASS/2/1 PASS/2/1
hud449 PASS/1/0 PASS/1/0
hud450 FAIL/1/0 FAIL/1/0
hud920 FAIL/1/0 FAIL/1/0
tick250 FAIL/1/0 FAIL/1/0
tick251 PASS/2/1 PASS/2/1
tick600 PASS/2/1 PASS/2/1
tick3 FAIL/3/3 FAIL/3/3
mixed PASS/3/2 PASS/3/2
allBad FAIL/3/3 FAIL/3/3
secondAfterPause FAIL/1/0 FAIL/1/0
endsTwice FAIL/1/0 FAIL/1/0
missingEnd FAIL/1/0 FAIL/1/0
missingStart FAIL/1/0 FAIL/1/0
hud572 FAIL/1/0 FAIL/1/0
xTail FAIL/1/0 FAIL/1/0
tickOnly3 FAIL/3/3 FAIL/3/3
earlyThenPause PASS/2/1 PASS/2/1
tail PASS/2/1 PASS/2/1
separate PASS/2/1 PASS/2/1
```

### check.py

```python
import ast, inspect, contextlib, io, json, tempfile
from pathlib import Path
from unittest.mock import patch
from test_select import round_gate as g
fn=next(n for n in ast.walk(ast.parse(inspect.getsource(g.main))) if isinstance(n,ast.FunctionDef) and n.name=="finish")
def case(state, names, marked):
    with tempfile.TemporaryDirectory() as td:
        logs=Path(td)
        notes=[dict(type="measure",description="x")]
        if marked:
            notes.extend([dict(type="round without a live display",description="1"),dict(type="round without a live display",description="2"), dict(type="retry"),dict(type="images not compared",description="arch")])
        t=dict(status=state,annotations=notes,results=[dict(annotations=notes)])
        report={"stats":{k:int(k==state) for k in ["expected","unexpected","flaky","skipped"]},"suites":[{"suites":[{"specs":[{"file":"j.spec.ts","title":"j","tests":[t]}]}]}]}
        def simulated(name,*a):
            (logs/"playwright.json").write_text(json.dumps(report))
            (logs/"mock-events.jsonl").write_text('{}\n')
            return dict(name=name,status="PASS")
        with patch.multiple(g,run=simulated,listing=lambda *a:({},None),replay_check=lambda *a:dict(status="PASS")),patch.multiple(g.proof,**{k:lambda *a:[] for k in ("check_listing","check_executed","check_report_run","check_workers","playwright_tests")}):
            checks=g.browser({"browser":{"run":names}},logs)
        c=next(c for c in checks if c.get("name") in ("browser-full","browser-selected"))
        lines=["j.spec.ts: j: "+a["type"]+": "+a.get("description","") for a in notes[1:]]
        assert ("excused" in c)==marked and c.get("excused",[])==lines
        assert (c["status"]=="PASS")==(state=="expected")
        out=logs/"gate.json"
        ns=dict(record={},resources=lambda:{},out=out,json=json)
        exec(compile(ast.Module([fn],[]),"<finish>","exec"),ns)
        with contextlib.redirect_stdout(io.StringIO()) as tape:
            rc=ns["finish"](c["status"],checks=checks)
        assert rc==int(state!="expected") and json.loads(out.read_text())["checks"]==checks
        assert tape.getvalue().splitlines()[1:]==["  excused: "+l for l in lines]
        return c["status"],len(lines)
for names in (g.FULL,["j.spec.ts"]):
    for state in ("expected","unexpected","flaky","skipped"):
        print(names,state,case(state,names,True),case(state,names,False))
```
